"""Backtest on the March 2025 tj-actions incident.

The 2025-03-10 snapshot holds workflow files committed before 10 March 2025.
The first known malicious tag change was on 11 March.
The question: starting at reviewdog/action-setup, does the graph reach
tj-actions/changed-files and the repositories that ran it by a moving tag?

What happened, from public reports: tj-actions/changed-files (CVE-2025-30066) was
compromised. CISA says this was potentially enabled by the compromise of
reviewdog/action-setup (CVE-2025-30154). Wiz wrote that the reviewdog compromise
is likely how a tj-actions access token was taken, and that Coinbase confirmed an
unsuccessful attempt to compromise coinbase/agentkit.

Limits of the backtest, stated in the output as well:
  * The repository list is the 2026 most-starred list (read at March 2025 commits).
  * The five repositories named in incident reports were added by hand.
  * Git keeps no tag history, so an action referenced by a tag is read as the tag
    is today. The chain below does not depend on that: each link is a line in a
    dated workflow file or in a file pinned to a commit.
"""
from __future__ import annotations

from typing import Any

from . import queries as Q

START = "reviewdog/action-setup"
MIDDLE = "tj-actions/eslint-changed-files"
TARGET = "tj-actions/changed-files"
REPORTED_TARGET = "coinbase/agentkit"


def run(db) -> dict[str, Any]:
    chain = Q.rows(db, """
        MATCH p = SHORTEST 1 (a:Action {name: $a})-[:CAN_REACH]->{1,3}(b:Action {name: $b})
        RETURN [n IN nodes(p) | n.name] AS chain
    """, {"a": START, "b": TARGET})
    links = [
        Q.one(db, Q.PROOF_IN_REPO, {"repo": MIDDLE, "action": START}),
        Q.one(db, Q.PROOF_IN_REPO, {"repo": TARGET, "action": MIDDLE}),
        Q.one(db, Q.PROOF_IN_REPO, {"repo": REPORTED_TARGET, "action": TARGET}),
    ]
    flat = Q.one(db, """
        MATCH (:Repo {name: $repo})-[:HAS_WORKFLOW]->(:Workflow)-[:HAS_JOB]->(:Job)-[:USES]->(v:Version)
        WHERE v.name = $start
        RETURN count(*) AS c
    """, {"repo": TARGET, "start": START})
    return {
        "snapshot": Q.one(db, Q.SNAPSHOT),
        "chain": chain[0]["chain"] if chain else None,
        "links": links,
        "downstream": Q.one(db, Q.TAKEOVER_DIRECT, {"action": TARGET}),
        "start_named_in_target_workflows": flat["c"],
    }


def passed(result: dict[str, Any]) -> bool:
    return result["chain"] == [START, MIDDLE, TARGET] and all(result["links"])
