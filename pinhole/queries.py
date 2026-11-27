"""The named Cypher queries. Each feature of Pinhole is one query in this file.

No model writes or chooses these queries. The CLI, the MCP server and the web
page all run the same text.
"""
from __future__ import annotations

from typing import Any

# ---------------------------------------------------------------- headline numbers

SUMMARY = """
MATCH (r:Repo) WHERE r.uses_count > 0
RETURN count(r) AS repos,
       sum(r.uses_count) AS uses,
       sum(r.direct_moving) AS moving_uses,
       count(CASE WHEN r.direct_moving = 0 THEN 1 END) AS workflows_pinned_repos,
       count(CASE WHEN r.direct_moving = 0 AND r.deep_moving > 0 THEN 1 END) AS workflows_pinned_but_exposed_repos,
       count(CASE WHEN r.direct_moving = 0 AND r.own_deep = 0 THEN 1 END) AS all_own_files_pinned_repos,
       count(CASE WHEN r.direct_moving = 0 AND r.own_deep = 0 AND r.third_deep > 0 THEN 1 END)
         AS all_own_files_pinned_but_exposed_repos
"""

JOB_SUMMARY = """
MATCH (j:Job) WHERE j.uses_count > 0
RETURN count(j) AS jobs,
       count(CASE WHEN j.direct_moving = 0 THEN 1 END) AS pinned_jobs,
       count(CASE WHEN j.direct_moving = 0 AND j.own_deep + j.third_deep > 0 THEN 1 END) AS pinned_but_exposed_jobs,
       count(CASE WHEN j.direct_moving = 0 AND j.third_deep > 0 THEN 1 END) AS pinned_but_exposed_third_party_jobs,
       count(CASE WHEN j.direct_moving = 0 AND j.third_deep > 0 AND j.privileged THEN 1 END)
         AS pinned_but_exposed_third_party_privileged_jobs
"""

# What a flat check of the workflow file sees, against what the graph sees.
FLAT_VS_GRAPH = """
MATCH (j:Job)-[r:RUNS_MOVING]->(v:Version)
RETURN count(CASE WHEN r.depth = 1 THEN 1 END) AS seen_by_flat_check,
       count(CASE WHEN r.depth > 1 THEN 1 END) AS seen_only_by_graph,
       count(CASE WHEN r.depth > 1 AND r.third_party THEN 1 END) AS inside_third_party_actions,
       max(r.depth) AS deepest
"""

# The repositories of headline B, split by what kind of moving reference they run.
EXPOSED_BY_KIND = """
MATCH (r:Repo) WHERE r.direct_moving = 0 AND r.own_deep = 0 AND r.third_deep > 0
OPTIONAL MATCH (r)-[:HAS_WORKFLOW]->(:Workflow)-[:HAS_JOB]->(:Job)-[m:RUNS_MOVING]->(v:Version)
WHERE m.third_party
WITH r, count(DISTINCT CASE WHEN v.kind = 'image' THEN v END) AS images,
        count(DISTINCT CASE WHEN v.kind <> 'image' THEN v END) AS actions
RETURN count(r) AS repos,
       count(CASE WHEN actions > 0 THEN 1 END) AS through_an_action_tag,
       count(CASE WHEN images > 0 THEN 1 END) AS through_a_container_image_tag,
       count(CASE WHEN actions > 0 AND images > 0 THEN 1 END) AS through_both
"""

# Who controls the hidden moving code in the repositories of headline B?
EXPOSED_BY_OWNER = """
MATCH (p:Publisher)-[:OWNS]->(r:Repo)
WHERE r.direct_moving = 0 AND r.own_deep = 0 AND r.third_deep > 0
MATCH (r)-[:HAS_WORKFLOW]->(:Workflow)-[:HAS_JOB]->(:Job)-[m:RUNS_MOVING]->(v:Version)
WHERE m.third_party
WITH r, collect(DISTINCT v.owner) AS owners, toLower(p.name) AS me
RETURN count(CASE WHEN any(o IN owners WHERE o <> me) THEN 1 END) AS controlled_by_another_owner,
       count(CASE WHEN any(o IN owners WHERE o <> me AND NOT o IN ['actions', 'github']) THEN 1 END)
         AS controlled_by_another_owner_not_github
"""

SNAPSHOT = "MATCH (s:Snapshot) RETURN s.name AS name, s.as_of AS as_of, s.collected_at AS collected_at"

COUNTS = """
MATCH (n) RETURN labels(n)[0] AS label, count(*) AS count ORDER BY count DESC
"""

# ---------------------------------------------------------------- one repository

REPO = """
MATCH (r:Repo) WHERE toLower(r.name) = toLower($repo)
RETURN r.name AS repo, r.stars AS stars, r.commit AS commit, r.uses_count AS uses,
       r.direct_moving AS direct_moving, r.deep_moving AS deep_moving,
       r.own_deep AS own_deep, r.third_deep AS third_deep
"""

# Every moving reference a repository runs, with the shortest path that proves it.
SCAN = """
MATCH (r:Repo)-[:HAS_WORKFLOW]->(w:Workflow)-[:HAS_JOB]->(j:Job)-[m:RUNS_MOVING]->(v:Version)
WHERE toLower(r.name) = toLower($repo) AND m.depth >= $min_depth
MATCH p = SHORTEST 1 (j)-[:USES]->+(v)
RETURN w.path AS workflow, j.name AS job, j.privileged AS privileged, j.secret_count AS secrets,
       j.token AS token, v.id AS moving, m.depth AS depth, coalesce(m.third_party, false) AS third_party,
       [n IN nodes(p)[1..] | n.id] AS path,
       relationships(p)[0].line AS line
ORDER BY depth DESC, workflow, job, moving
"""

# Lines the repository owner can fix alone: direct moving references, with the
# commit the tag pointed to when the snapshot was taken.
FIXES = """
MATCH (r:Repo)-[:HAS_WORKFLOW]->(w:Workflow)-[:HAS_JOB]->(j:Job)-[u:USES]->(v:Version {pinned: false})
WHERE toLower(r.name) = toLower($repo) AND v.kind <> 'image'
RETURN w.path AS workflow, u.line AS line, u.raw AS now_written,
       CASE WHEN v.resolved IS NULL THEN NULL ELSE v.name + '@' + v.resolved + ' # ' + v.ref END AS pin_to,
       count(DISTINCT j) AS jobs
ORDER BY workflow, line
"""

# References the owner cannot fix alone: they sit inside someone else's action.
UPSTREAM = """
MATCH (r:Repo)-[:HAS_WORKFLOW]->(:Workflow)-[:HAS_JOB]->(j:Job)-[m:RUNS_MOVING]->(v:Version)
WHERE toLower(r.name) = toLower($repo) AND m.depth > 1
MATCH (parent:Version)-[u:USES]->(v)
WHERE (j)-[:USES]->(parent) OR (j)-[:USES]->(:Version)-[:USES]->+(parent)
RETURN parent.id AS inside, v.id AS moving, u.line AS line, count(DISTINCT j) AS jobs
ORDER BY jobs DESC, inside, moving
"""

# ---------------------------------------------------------------- one action

ACTION = """
MATCH (a:Action) WHERE toLower(a.name) = toLower($action)
OPTIONAL MATCH (a)-[:PUBLISHED_BY]->(p:Publisher)
RETURN a.name AS action, a.runtime AS runtime, p.name AS publisher,
       COUNT { (a)<-[:VERSION_OF]-(:Version) } AS versions_seen,
       COUNT { (a)<-[:VERSION_OF]-(:Version {pinned: false}) } AS moving_versions_seen
"""

# What does one exact reference bring with it? (Ask before adding it.)
BRINGS = """
MATCH (v:Version) WHERE toLower(v.id) = toLower($uses)
OPTIONAL MATCH p = SHORTEST 1 (v)-[:USES]->+(m:Version {pinned: false})
RETURN v.id AS uses, v.pinned AS pinned, v.runtime AS runtime, v.found AS definition_found,
       m.id AS moving, length(p) AS hops, [n IN nodes(p) | n.id] AS path
ORDER BY hops, moving
"""

# Wave 1 of a takeover: jobs that run a moving version of this action.
TAKEOVER_DIRECT = """
MATCH (a:Action)<-[:VERSION_OF]-(v:Version {pinned: false})<-[m:RUNS_MOVING]-(j:Job)
      <-[:HAS_JOB]-(w:Workflow)<-[:HAS_WORKFLOW]-(r:Repo)
WHERE toLower(a.name) = toLower($action)
RETURN count(DISTINCT r) AS repos, count(DISTINCT j) AS jobs,
       count(DISTINCT CASE WHEN j.privileged THEN j END) AS privileged_jobs,
       count(DISTINCT CASE WHEN m.depth > 1 THEN j END) AS jobs_reached_only_through_another_action,
       sum(j.secret_count) AS secret_reads
"""

TAKEOVER_REPOS = """
MATCH (a:Action)<-[:VERSION_OF]-(v:Version {pinned: false})<-[m:RUNS_MOVING]-(j:Job)
      <-[:HAS_JOB]-(w:Workflow)<-[:HAS_WORKFLOW]-(r:Repo)
WHERE toLower(a.name) = toLower($action)
RETURN r.name AS repo, r.stars AS stars, count(DISTINCT j) AS jobs,
       count(DISTINCT CASE WHEN j.privileged THEN j END) AS privileged_jobs,
       min(m.depth) AS nearest_depth, collect(DISTINCT v.ref)[..4] AS refs
ORDER BY privileged_jobs DESC, stars DESC
LIMIT $limit
"""

# Later waves: actions whose own release pipeline runs a moving version of the
# start action in a privileged job. CAN_REACH is derived at build time.
CASCADE = """
MATCH p = (a:Action)-[:CAN_REACH]->{1,3}(b:Action)
WHERE toLower(a.name) = toLower($action) AND a <> b
WITH b, min(length(p)) AS wave
MATCH q = SHORTEST 1 (a:Action)-[:CAN_REACH]->{1,3}(b)
WHERE toLower(a.name) = toLower($action)
OPTIONAL MATCH (b)<-[:VERSION_OF]-(:Version {pinned: false})<-[:RUNS_MOVING]-(j:Job)
      <-[:HAS_JOB]-(:Workflow)<-[:HAS_WORKFLOW]-(r:Repo)
WHERE NOT (b)-[:HOSTED_IN]->(r)
WITH b, wave, q, count(DISTINCT r) AS downstream_repos, count(DISTINCT j) AS downstream_jobs
WHERE downstream_repos > 0
RETURN b.name AS action, wave + 1 AS wave, [n IN nodes(q) | n.name] AS chain,
       downstream_repos, downstream_jobs
ORDER BY downstream_repos DESC, action
LIMIT $limit
"""

# The proof for one CAN_REACH hop: the job, its secrets and the path.
REACH_PROOF = """
MATCH (a:Action)<-[:VERSION_OF]-(v:Version {pinned: false})<-[:RUNS_MOVING]-(j:Job {privileged: true})
      <-[:HAS_JOB]-(w:Workflow)<-[:HAS_WORKFLOW]-(r:Repo)<-[:HOSTED_IN]-(b:Action)
WHERE toLower(a.name) = toLower($a) AND toLower(b.name) = toLower($b)
MATCH p = SHORTEST 1 (j)-[:USES]->+(v)
OPTIONAL MATCH (j)-[:READS]->(s:Secret)
RETURN r.name AS repo, w.path AS workflow, j.name AS job, j.token AS token,
       collect(DISTINCT s.name) AS secrets, [n IN nodes(p)[1..] | n.id] AS path
ORDER BY size(secrets) DESC, workflow, job
LIMIT $limit
"""

# One privileged job in `repo` that runs a moving version of `action`, with the path.
PROOF_IN_REPO = """
MATCH (r:Repo)-[:HAS_WORKFLOW]->(w:Workflow)-[:HAS_JOB]->(j:Job)-[m:RUNS_MOVING]->(v:Version)
      -[:VERSION_OF]->(a:Action)
WHERE toLower(r.name) = toLower($repo) AND toLower(a.name) = toLower($action)
MATCH p = SHORTEST 1 (j)-[:USES]->+(v)
OPTIONAL MATCH (j)-[:READS]->(s:Secret)
RETURN r.name AS repo, r.commit AS commit, r.committed AS committed, w.path AS workflow, j.name AS job,
       j.privileged AS privileged, collect(DISTINCT s.name) AS secrets, [n IN nodes(p)[1..] | n.id] AS path,
       relationships(p)[0].line AS line, m.depth AS depth
ORDER BY size(secrets) DESC, depth DESC, workflow, job
LIMIT 1
"""

# ---------------------------------------------------------------- whole snapshot

# Moving references that sit inside other actions, ranked by how many jobs run them.
# Pinning one of these upstream removes that hidden path for the jobs counted.
HIDDEN_HUBS = """
MATCH (j:Job)-[:USES]->+(parent:Version)-[:USES]->(v:Version {pinned: false})
WITH DISTINCT j, parent, v
MATCH (j)-[m:RUNS_MOVING]->(v) WHERE m.depth > 1
MATCH (parent)-[:VERSION_OF]->(pa:Action)
MATCH (j)<-[:HAS_JOB]-(:Workflow)<-[:HAS_WORKFLOW]-(r:Repo)
RETURN pa.name AS inside_action, v.id AS moving, count(DISTINCT j) AS jobs, count(DISTINCT r) AS repos
ORDER BY repos DESC, jobs DESC, inside_action, moving
LIMIT $limit
"""

MOST_TRUSTED = """
MATCH (a:Action)<-[:VERSION_OF]-(v:Version {pinned: false})<-[:RUNS_MOVING]-(j:Job)
      <-[:HAS_JOB]-(:Workflow)<-[:HAS_WORKFLOW]-(r:Repo)
WHERE a.kind <> 'image' AND NOT (a)-[:HOSTED_IN]->(r)
RETURN a.name AS action, count(DISTINCT r) AS repos, count(DISTINCT j) AS jobs,
       count(DISTINCT CASE WHEN j.privileged THEN j END) AS privileged_jobs
ORDER BY repos DESC, action
LIMIT $limit
"""

PUBLISHERS = """
MATCH (p:Publisher)<-[:PUBLISHED_BY]-(a:Action)<-[:VERSION_OF]-(:Version {pinned: false})
      <-[:RUNS_MOVING]-(j:Job)<-[:HAS_JOB]-(:Workflow)<-[:HAS_WORKFLOW]-(r:Repo)
WHERE NOT (p)-[:OWNS]->(r)
RETURN p.name AS publisher, count(DISTINCT a) AS actions, count(DISTINCT r) AS repos,
       count(DISTINCT CASE WHEN j.privileged THEN j END) AS privileged_jobs
ORDER BY repos DESC, publisher
LIMIT $limit
"""


def rows(db, query: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    return [dict(r) for r in db.execute(query, params or {})]


def one(db, query: str, params: dict[str, Any] | None = None) -> dict[str, Any] | None:
    got = rows(db, query, params)
    return got[0] if got else None
