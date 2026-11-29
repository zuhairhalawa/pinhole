"""Add one repository to a graph that is already loaded.

The web page uses this after it has read a repository from GitHub in the
browser: `pinhole export-web` writes these statements to web/data/live.json and
the page runs them with Relate in the tab. add_repo() runs the same statements
here, and tests/test_live.py checks that the result is the same graph as a full
build that had the repository from the start.

A snapshot load can CREATE everything. Here a publisher, an action or a version
may already be in the graph, so those are MERGEd. The derived links are worked
out for the jobs of the new repository only; nothing else in the graph changes.
"""
from __future__ import annotations

from typing import Any

from . import build

# Which of these references does the graph already hold?
KNOWN = "UNWIND $keys AS key MATCH (v:Version {id: key}) RETURN v.id AS id"

EXISTS = "MATCH (r:Repo) WHERE toLower(r.name) = toLower($repo) RETURN r.name AS name"

# What a repository that was read live has on top of a snapshot repository.
REPO_EXTRA = ("live", "read_at", "unreadable_files")

JOBS = "(repo:Repo {name: $repo})-[:HAS_WORKFLOW]->(:Workflow)-[:HAS_JOB]->(j:Job)"

# (rows to send, statement). "repo" means: no rows, only the parameter $repo.
LOAD = [
    ("publishers", "UNWIND $rows AS row MERGE (:Publisher {name: row.name})"),
    ("repos", """
        UNWIND $rows AS row
        CREATE (r:Repo {name: row.name, stars: row.stars, commit: row.commit, committed: row.committed,
                        live: true, read_at: row.read_at, unreadable_files: row.unreadable_files})
        WITH r, row MATCH (p:Publisher {name: row.publisher}) CREATE (p)-[:OWNS]->(r)
    """),
    ("workflows", build.LOAD_WORKFLOWS),
    ("jobs", build.load_jobs(False)),
    ("secrets", build.LOAD_SECRETS),
    ("reads", build.LOAD_READS),
    ("actions", """
        UNWIND $rows AS row
        MERGE (a:Action {name: row.name})
        ON CREATE SET a.kind = row.kind, a.runtime = row.runtime
        WITH a, row WHERE row.publisher IS NOT NULL
        MATCH (p:Publisher {name: row.publisher}) MERGE (a)-[:PUBLISHED_BY]->(p)
    """),
    ("versions", """
        UNWIND $rows AS row
        MERGE (v:Version {id: row.id})
        ON CREATE SET v.name = row.name, v.ref = row.ref, v.pinned = row.pinned, v.runtime = row.runtime,
                      v.kind = row.kind, v.found = row.found, v.local = row.local, v.resolved = row.resolved,
                      v.owner = row.owner, v.home = row.home, v.unresolved = row.unresolved
        WITH v, row MATCH (a:Action {name: row.name}) MERGE (v)-[:VERSION_OF]->(a)
    """),
    # Actions kept in this repository, also the ones other repositories already call.
    ("repo", """
        MATCH (r:Repo {name: $repo}), (v:Version {home: toLower($repo)})-[:VERSION_OF]->(a:Action)
        WITH DISTINCT r, a MERGE (a)-[:HOSTED_IN]->(r)
    """),
    ("uses", build.LOAD_USES),
    ("nested", build.LOAD_NESTED),
]

# build.DERIVE for the jobs of one repository.
DERIVE = [
    f"MATCH {JOBS}-[:USES]->(v:Version {{pinned: false}}) MERGE (j)-[r:RUNS_MOVING]->(v) SET r.depth = 1",
    f"""
    MATCH {JOBS}
    MATCH p = (j)-[:USES]->(:Version)-[:USES]->+(m:Version {{pinned: false}})
    WITH j, m, min(length(p)) AS depth
    MERGE (j)-[r:RUNS_MOVING]->(m)
    ON CREATE SET r.depth = depth
    """,
    f"MATCH {JOBS}-[r:RUNS_MOVING]->() SET r.in_own_files = false, r.in_other_files = false",
    f"""
    MATCH {JOBS}-[:USES]->(m:Version {{pinned: false}})
    WITH DISTINCT j, m
    MATCH (j)-[r:RUNS_MOVING]->(m)
    SET r.in_own_files = true
    """,
    f"""
    MATCH {JOBS}-[:USES]->+(f:Version)-[:USES]->(m:Version {{pinned: false}})
    WITH j, m, collect(DISTINCT f.home = toLower(repo.name)) AS own
    MATCH (j)-[r:RUNS_MOVING]->(m)
    SET r.in_own_files = r.in_own_files OR true IN own, r.in_other_files = false IN own
    """,
    f"MATCH {JOBS} SET j.privileged = (j.secret_count > 0 OR j.inherits_secrets OR j.token = 'write')",
    """
    MATCH (a:Action)<-[:VERSION_OF]-(:Version)<-[:RUNS_MOVING]-(j:Job {privileged: true})
          <-[:HAS_JOB]-(:Workflow)<-[:HAS_WORKFLOW]-(r:Repo {name: $repo})<-[:HOSTED_IN]-(b:Action)
    WHERE a <> b AND NOT (a)-[:HOSTED_IN]->(r)
      AND EXISTS { (b)<-[:VERSION_OF]-(:Version {local: false}) }
    WITH a, b, count(DISTINCT j) AS jobs
    MERGE (a)-[c:CAN_REACH]->(b) SET c.jobs = jobs
    """,
    f"""
    MATCH {JOBS}
    SET j.uses_count = COUNT {{ (j)-[:USES]->() }},
        j.direct_moving = COUNT {{ (j)-[:USES]->(:Version {{pinned: false}}) }},
        j.own_deep = COUNT {{ (j)-[r:RUNS_MOVING]->() WHERE r.depth > 1 AND r.in_own_files }},
        j.other_deep = COUNT {{ (j)-[r:RUNS_MOVING]->() WHERE r.depth > 1 AND NOT r.in_own_files }}
    """,
    """
    MATCH (r:Repo {name: $repo})
    OPTIONAL MATCH (r)-[:HAS_WORKFLOW]->(:Workflow)-[:HAS_JOB]->(j:Job)
    WITH r, sum(j.uses_count) AS uses, sum(j.direct_moving) AS direct, sum(j.own_deep) AS own,
         sum(j.other_deep) AS other
    SET r.uses_count = uses, r.direct_moving = direct, r.own_deep = own, r.other_deep = other,
        r.deep_moving = own + other
    """,
]


def known(db, keys: list[str]) -> list[str]:
    return [row["id"] for row in db.execute(KNOWN, {"keys": keys})]


def rows_for(repo: dict[str, Any], actions: list[dict[str, Any]], read_at: str) -> dict[str, list[dict[str, Any]]]:
    """The load rows for one repository and the definitions that were read for it."""
    got = build.rows([repo], actions)
    got["repos"][0].update(read_at=read_at, unreadable_files=repo.get("unreadable", 0))
    del got["hosted"]   # worked out in the graph, so that actions already there are found too
    return got


def add_repo(db, repo: dict[str, Any], actions: list[dict[str, Any]], read_at: str) -> None:
    """Load one repository (a snapshot record) and what was read for it, then derive its links.

    `actions` holds the records of the definitions the graph did not have yet.
    A record for a version that is already there is ignored: the graph keeps its own.
    """
    if list(db.execute(EXISTS, {"repo": repo["repo"]})):
        raise ValueError(f"{repo['repo']} is already in the graph")
    held = set(known(db, [a["key"] for a in actions]))
    got = rows_for(repo, [a for a in actions if a["key"] not in held], read_at)
    name = {"repo": repo["repo"]}
    for wanted, statement in LOAD:
        if wanted == "repo":
            db.execute(statement, name)
        elif got[wanted]:
            db.execute(statement, {"rows": got[wanted]})
    for statement in DERIVE:
        db.execute(statement, name)


def for_web() -> dict[str, Any]:
    """The statements as the page loads them (web/data/live.json)."""
    flat = lambda text: " ".join(text.split())  # noqa: E731
    return {
        "known": flat(KNOWN),
        "exists": flat(EXISTS),
        "load": [{"rows": wanted, "cypher": flat(statement)} for wanted, statement in LOAD],
        "derive": [flat(statement) for statement in DERIVE],
    }
