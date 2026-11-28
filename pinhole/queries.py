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
       count(CASE WHEN r.direct_moving = 0 AND r.own_deep = 0 AND r.other_deep > 0 THEN 1 END)
         AS all_own_files_pinned_but_exposed_repos
"""

# "Pinned" here means: every reference this repository's own files give the job is pinned.
JOB_SUMMARY = """
MATCH (j:Job) WHERE j.uses_count > 0
RETURN count(j) AS jobs,
       count(CASE WHEN j.direct_moving = 0 AND j.own_deep = 0 THEN 1 END) AS pinned_jobs,
       count(CASE WHEN j.direct_moving = 0 AND j.own_deep = 0 AND j.other_deep > 0 THEN 1 END)
         AS pinned_but_exposed_jobs,
       count(CASE WHEN j.direct_moving = 0 AND j.own_deep = 0 AND j.other_deep > 0 AND j.privileged THEN 1 END)
         AS pinned_but_exposed_privileged_jobs
"""

# (job, moving reference) links: what the workflow file shows, against what the graph finds.
FLAT_VS_GRAPH = """
MATCH (j:Job)-[r:RUNS_MOVING]->(v:Version)
RETURN count(CASE WHEN r.depth = 1 THEN 1 END) AS in_the_workflow_file,
       count(CASE WHEN r.depth > 1 THEN 1 END) AS deeper,
       count(CASE WHEN r.depth > 1 AND NOT r.in_own_files THEN 1 END) AS only_in_other_repositories,
       max(r.depth) AS deepest
"""

# The repositories of headline B, split by what kind of moving reference they run.
EXPOSED_BY_KIND = """
MATCH (r:Repo) WHERE r.direct_moving = 0 AND r.own_deep = 0 AND r.other_deep > 0
OPTIONAL MATCH (r)-[:HAS_WORKFLOW]->(:Workflow)-[:HAS_JOB]->(:Job)-[m:RUNS_MOVING]->(v:Version)
WHERE m.in_other_files
WITH r, count(DISTINCT CASE WHEN v.kind = 'image' THEN v END) AS images,
        count(DISTINCT CASE WHEN v.kind <> 'image' THEN v END) AS actions
RETURN count(r) AS repos,
       count(CASE WHEN actions > 0 THEN 1 END) AS through_an_action_tag,
       count(CASE WHEN images > 0 THEN 1 END) AS through_a_container_image_tag,
       count(CASE WHEN actions > 0 AND images > 0 THEN 1 END) AS through_both
"""

# Who controls the moving code in the repositories of headline B?
EXPOSED_BY_OWNER = """
MATCH (p:Publisher)-[:OWNS]->(r:Repo)
WHERE r.direct_moving = 0 AND r.own_deep = 0 AND r.other_deep > 0
MATCH (r)-[:HAS_WORKFLOW]->(:Workflow)-[:HAS_JOB]->(:Job)-[m:RUNS_MOVING]->(v:Version)
WHERE m.in_other_files
WITH r, collect(DISTINCT v.owner) AS owners, toLower(p.name) AS me
RETURN count(CASE WHEN any(o IN owners WHERE o <> me) THEN 1 END) AS controlled_by_another_owner,
       count(CASE WHEN any(o IN owners WHERE o <> me AND NOT o IN ['actions', 'github']) THEN 1 END)
         AS controlled_by_another_owner_not_github
"""

SNAPSHOT = "MATCH (s:Snapshot) RETURN s.name AS name, s.as_of AS as_of, s.collected_at AS collected_at"

COUNTS = """
MATCH (n) RETURN labels(n)[0] AS label, count(*) AS count ORDER BY count DESC
"""

# Repositories that pin everything in their own files and still run a moving
# reference, most stars first. The web page opens on one of them.
FIRST_REPOS = """
MATCH (r:Repo) WHERE r.direct_moving = 0 AND r.own_deep = 0 AND r.other_deep > 0
RETURN r.name AS repo ORDER BY r.stars DESC, repo
"""

# A few named repositories for the page's "Try" links, with their longest path.
TRY_REPOS = """
MATCH (r:Repo) WHERE r.name IN $names
OPTIONAL MATCH (r)-[:HAS_WORKFLOW]->(:Workflow)-[:HAS_JOB]->(:Job)-[m:RUNS_MOVING]->(:Version)
RETURN r.name AS name, max(m.depth) AS depth
"""

# ---------------------------------------------------------------- one repository

REPO = """
MATCH (r:Repo) WHERE toLower(r.name) = toLower($repo)
RETURN r.name AS repo, r.stars AS stars, r.commit AS commit, r.uses_count AS uses,
       r.direct_moving AS direct_moving, r.deep_moving AS deep_moving,
       r.own_deep AS own_deep, r.other_deep AS other_deep
"""

# Every moving reference a repository runs, with the shortest path that proves it.
SCAN = """
MATCH (r:Repo)-[:HAS_WORKFLOW]->(w:Workflow)-[:HAS_JOB]->(j:Job)-[m:RUNS_MOVING]->(v:Version)
WHERE toLower(r.name) = toLower($repo) AND m.depth >= $min_depth
MATCH p = ALL SHORTEST (j)-[:USES]->+(v)
WITH r, w, j, m, v, p ORDER BY [e IN relationships(p) | e.line], [n IN nodes(p)[1..] | n.id]
WITH r, w, j, m, v, head(collect(p)) AS p
RETURN w.path AS workflow, j.name AS job, j.privileged AS privileged, j.secret_count AS secrets,
       j.token AS token, v.id AS moving, m.depth AS depth, m.in_own_files AS in_own_files,
       [n IN nodes(p)[1..] | n.id] AS path,
       relationships(p)[0].line AS line, [e IN relationships(p) | e.line] AS lines
ORDER BY depth DESC, workflow, job, moving
"""

# Lines the repository owner can fix alone: moving references named in the
# repository's own files, with the commit the tag pointed to in the snapshot.
# An image has no commit; it can be pinned by digest (image@sha256:...).
FIXES = """
CALL {
  MATCH (r:Repo)-[:HAS_WORKFLOW]->(w:Workflow)-[:HAS_JOB]->(j:Job)-[u:USES]->(v:Version {pinned: false})
  WHERE toLower(r.name) = toLower($repo)
  RETURN w.path AS file, u.line AS line, u.raw AS now_written, v, j
  UNION
  MATCH (r:Repo)-[:HAS_WORKFLOW]->(:Workflow)-[:HAS_JOB]->(j:Job)-[:USES]->+(f:Version)
        -[u:USES]->(v:Version {pinned: false})
  WHERE toLower(r.name) = toLower($repo) AND f.home = toLower(r.name)
  RETURN substring(f.name, size(f.home) + 1) AS file, u.line AS line, u.raw AS now_written, v, j
}
RETURN file, line, now_written,
       CASE WHEN v.kind = 'image' OR v.resolved IS NULL THEN NULL
            ELSE v.name + '@' + v.resolved + ' # ' + v.ref END AS pin_to,
       count(DISTINCT j) AS jobs
ORDER BY file, line, now_written
"""

# References the owner cannot fix alone: they are named in another repository's file.
UPSTREAM = """
MATCH (r:Repo)-[:HAS_WORKFLOW]->(:Workflow)-[:HAS_JOB]->(j:Job)-[m:RUNS_MOVING]->(v:Version)
WHERE toLower(r.name) = toLower($repo) AND m.in_other_files
MATCH (f:Version)-[u:USES]->(v)
WHERE f.home <> toLower(r.name) AND ((j)-[:USES]->(f) OR (j)-[:USES]->(:Version)-[:USES]->+(f))
RETURN f.id AS inside, v.id AS moving, u.line AS line, count(DISTINCT j) AS jobs
ORDER BY jobs DESC, inside, moving
"""

# What could not be read for this repository. While this is not empty, "nothing
# found" is not the same as "nothing there".
SCAN_UNREAD = """
MATCH (r:Repo)-[:HAS_WORKFLOW]->(:Workflow)-[:HAS_JOB]->(j:Job)-[:USES]->+(d:Version)
WHERE toLower(r.name) = toLower($repo) AND d.kind <> 'image' AND (NOT d.found OR d.unresolved > 0)
RETURN DISTINCT d.id AS reference,
       CASE WHEN d.found THEN 'has a path or image chosen at run time' ELSE 'definition not read' END AS why
ORDER BY reference
"""

JOB_UNREAD = """
MATCH (r:Repo)-[:HAS_WORKFLOW]->(w:Workflow)-[:HAS_JOB]->(j:Job)
WHERE toLower(r.name) = toLower($repo) AND j.unresolved > 0
RETURN w.path + ' job ' + j.name AS reference, 'container image chosen at run time' AS why
ORDER BY reference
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

BRINGS_UNREAD = """
MATCH (v:Version) WHERE toLower(v.id) = toLower($uses)
MATCH (v)-[:USES]->*(d:Version)
WHERE d.kind <> 'image' AND (NOT d.found OR d.unresolved > 0)
RETURN DISTINCT d.id AS reference,
       CASE WHEN d.found THEN 'has a path or image chosen at run time' ELSE 'definition not read' END AS why
ORDER BY reference
"""

# Wave 1 of a takeover: jobs that run a moving version of this action.
TAKEOVER_DIRECT = """
MATCH (a:Action)<-[:VERSION_OF]-(:Version {pinned: false})<-[m:RUNS_MOVING]-(j:Job)
      <-[:HAS_JOB]-(:Workflow)<-[:HAS_WORKFLOW]-(r:Repo)
WHERE toLower(a.name) = toLower($action)
WITH r, j, min(m.depth) AS nearest
RETURN count(DISTINCT r) AS repos, count(j) AS jobs,
       count(CASE WHEN j.privileged THEN 1 END) AS privileged_jobs,
       count(CASE WHEN nearest > 1 THEN 1 END) AS jobs_reached_only_through_another_action,
       count(DISTINCT CASE WHEN nearest = 1 THEN r END) AS repos_naming_it_in_a_workflow
"""

# The repository names of wave 1, so later waves count only new repositories.
WAVE_ONE_NAMES = """
MATCH (a:Action)<-[:VERSION_OF]-(:Version {pinned: false})<-[:RUNS_MOVING]-(:Job)
      <-[:HAS_JOB]-(:Workflow)<-[:HAS_WORKFLOW]-(r:Repo)
WHERE toLower(a.name) = toLower($action)
RETURN collect(DISTINCT r.name) AS names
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

# Later waves: actions whose own repository runs a moving version of the start
# action in a privileged job. CAN_REACH is derived at build time. The downstream
# counts leave out repositories already in wave 1.
CASCADE = """
MATCH p = (a:Action)-[:CAN_REACH]->{1,3}(b:Action)
WHERE toLower(a.name) = toLower($action) AND a <> b
WITH b, min(length(p)) AS wave
MATCH q = SHORTEST 1 (a:Action)-[:CAN_REACH]->{1,3}(b)
WHERE toLower(a.name) = toLower($action)
OPTIONAL MATCH (b)<-[:VERSION_OF]-(:Version {pinned: false})<-[:RUNS_MOVING]-(j:Job)
      <-[:HAS_JOB]-(:Workflow)<-[:HAS_WORKFLOW]-(r:Repo)
WHERE NOT (b)-[:HOSTED_IN]->(r) AND NOT r.name IN $first_wave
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
MATCH p = ALL SHORTEST (j)-[:USES]->+(v)
WITH r, w, j, v, p ORDER BY [e IN relationships(p) | e.line], [n IN nodes(p)[1..] | n.id]
WITH r, w, j, v, head(collect(p)) AS p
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
MATCH p = ALL SHORTEST (j)-[:USES]->+(v)
WITH r, w, j, m, v, p ORDER BY [e IN relationships(p) | e.line], [n IN nodes(p)[1..] | n.id]
WITH r, w, j, m, v, head(collect(p)) AS p
OPTIONAL MATCH (j)-[:READS]->(s:Secret)
RETURN r.name AS repo, r.commit AS commit, r.committed AS committed, w.path AS workflow, j.name AS job,
       j.privileged AS privileged, collect(DISTINCT s.name) AS secrets, [n IN nodes(p)[1..] | n.id] AS path,
       relationships(p)[0].line AS line, m.depth AS depth
ORDER BY size(secrets) DESC, depth DESC, workflow, job, line
LIMIT 1
"""

# ---------------------------------------------------------------- one moving reference

# One exact reference (a tag, a branch or an image tag) and how many run it.
# An image can be asked for with or without the leading "docker://".
TAG = """
MATCH (v:Version) WHERE toLower(v.id) IN [toLower($uses), 'docker://' + toLower($uses)]
OPTIONAL MATCH (v)<-[m:RUNS_MOVING]-(j:Job)<-[:HAS_JOB]-(:Workflow)<-[:HAS_WORKFLOW]-(r:Repo)
RETURN v.id AS uses, v.pinned AS pinned, v.kind AS kind,
       count(DISTINCT r) AS repos, count(DISTINCT j) AS jobs,
       count(DISTINCT CASE WHEN j.privileged THEN j END) AS privileged_jobs,
       count(DISTINCT CASE WHEN m.depth = 1 THEN r END) AS repos_naming_it_in_a_workflow,
       count(DISTINCT CASE WHEN r.direct_moving = 0 AND r.own_deep = 0 THEN r END) AS repos_pinning_own_files
"""

# The three queries below take the exact id that TAG returns, so they can use the index.

# The lines in other actions and reusable workflows that name this reference.
# If the maintainer of that file pins the line, every repository behind it is fixed.
TAG_INSIDE = """
MATCH (j:Job)-[:USES]->+(f:Version)-[u:USES]->(v:Version {id: $uses})
MATCH (j)<-[:HAS_JOB]-(:Workflow)<-[:HAS_WORKFLOW]-(r:Repo)
RETURN f.id AS inside, f.pinned AS inside_pinned, min(u.line) AS line,
       count(DISTINCT r) AS repos, count(DISTINCT j) AS jobs,
       count(DISTINCT CASE WHEN j.privileged THEN j END) AS privileged_jobs
ORDER BY repos DESC, jobs DESC, inside
LIMIT $limit
"""

# The repositories behind one such line, most stars first, each with one job as proof.
TAG_INSIDE_REPOS = """
MATCH p = (j:Job)-[:USES]->+(f:Version {id: $inside})-[:USES]->(v:Version {id: $uses})
MATCH (r:Repo)-[:HAS_WORKFLOW]->(w:Workflow)-[:HAS_JOB]->(j)
WITH r, w, j, relationships(p)[0].line AS line ORDER BY j.privileged DESC, w.path, j.name, line
RETURN r.name AS repo, r.stars AS stars, count(DISTINCT j) AS jobs,
       count(DISTINCT CASE WHEN j.privileged THEN j END) AS privileged_jobs,
       r.direct_moving = 0 AND r.own_deep = 0 AS pins_own_files,
       head(collect(w.path)) AS workflow, head(collect(j.name)) AS job, head(collect(line)) AS line
ORDER BY stars DESC, repo
LIMIT $limit
"""

# The repositories that name the reference in a workflow file of their own.
TAG_DIRECT_REPOS = """
MATCH (r:Repo)-[:HAS_WORKFLOW]->(w:Workflow)-[:HAS_JOB]->(j:Job)-[u:USES]->(v:Version {id: $uses, pinned: false})
WITH r, w, j, u.line AS line ORDER BY j.privileged DESC, w.path, j.name, line
RETURN r.name AS repo, r.stars AS stars, count(DISTINCT j) AS jobs,
       count(DISTINCT CASE WHEN j.privileged THEN j END) AS privileged_jobs,
       r.direct_moving = 0 AND r.own_deep = 0 AS pins_own_files,
       head(collect(w.path)) AS workflow, head(collect(j.name)) AS job, head(collect(line)) AS line
ORDER BY stars DESC, repo
LIMIT $limit
"""

# The moving tags and branches of one action, most used first.
ACTION_TAGS = """
MATCH (a:Action)<-[:VERSION_OF]-(v:Version {pinned: false})<-[:RUNS_MOVING]-(j:Job)
      <-[:HAS_JOB]-(:Workflow)<-[:HAS_WORKFLOW]-(r:Repo)
WHERE toLower(a.name) IN [toLower($action), 'docker://' + toLower($action)]
RETURN v.id AS uses, v.ref AS ref, count(DISTINCT r) AS repos, count(DISTINCT j) AS jobs
ORDER BY repos DESC, uses
"""

# ---------------------------------------------------------------- whole snapshot

# Moving references named in other repositories' files, ranked by how many
# repositories run them through that file. If its maintainer pins the line, a new
# release no longer has this path. Users get that when they move to the release.
HIDDEN_HUBS = """
MATCH (j:Job)-[:USES]->+(f:Version)-[:USES]->(v:Version {pinned: false})
WITH DISTINCT j, f, v
MATCH (j)-[m:RUNS_MOVING]->(v) WHERE m.depth > 1
MATCH (f)-[:VERSION_OF]->(fa:Action)
MATCH (j)<-[:HAS_JOB]-(:Workflow)<-[:HAS_WORKFLOW]-(r:Repo)
WHERE f.home <> toLower(r.name)
RETURN fa.name AS inside_action, v.id AS moving, count(DISTINCT j) AS jobs, count(DISTINCT r) AS repos
ORDER BY repos DESC, jobs DESC, inside_action, moving
LIMIT $limit
"""

# One row of HIDDEN_HUBS, asked for directly: how many repositories run one
# reference through any version of one action, counted the same way.
HUB = """
MATCH (j:Job)-[:USES]->+(f:Version)-[:USES]->(v:Version {id: $uses})
WITH DISTINCT j, f, v
MATCH (j)-[m:RUNS_MOVING]->(v) WHERE m.depth > 1
MATCH (f)-[:VERSION_OF]->(fa:Action) WHERE toLower(fa.name) = toLower($action)
MATCH (j)<-[:HAS_JOB]-(:Workflow)<-[:HAS_WORKFLOW]-(r:Repo)
WHERE f.home <> toLower(r.name)
RETURN fa.name AS inside_action, count(DISTINCT j) AS jobs, count(DISTINCT r) AS repos,
       count(DISTINCT f) AS versions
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
