"""Build the Relate store from a snapshot. Offline and deterministic.

Graph model (see docs/MODEL.md):

  (Publisher)-[:OWNS]->(Repo)-[:HAS_WORKFLOW]->(Workflow)-[:HAS_JOB]->(Job)
  (Job)-[:READS]->(Secret)
  (Job)-[:USES {step, line, raw}]->(Version)-[:USES]->(Version) ...
  (Version)-[:VERSION_OF]->(Action)-[:PUBLISHED_BY]->(Publisher)
  (Action)-[:HOSTED_IN]->(Repo)            when the repo is in the snapshot

Derived by Cypher after loading (conclusions stored as relationships):

  (Job)-[:RUNS_MOVING {depth, third_party}]->(Version)
                                            the job runs this moving reference, `depth` hops
                                            away (1 = written in the workflow). third_party:
                                            it sits inside someone else's action
  (Action)-[:CAN_REACH {jobs}]->(Action)    a moving version of the first action runs in a
                                            privileged job of the repo that hosts the second
"""
from __future__ import annotations

import gzip
import json
import shutil
import sys
import time
from pathlib import Path
from typing import Any, Iterable

import relate

BATCH = 2000

SCHEMA = [
    "CREATE CONSTRAINT repo_name IF NOT EXISTS FOR (n:Repo) REQUIRE n.name IS UNIQUE",
    "CREATE CONSTRAINT workflow_id IF NOT EXISTS FOR (n:Workflow) REQUIRE n.id IS UNIQUE",
    "CREATE CONSTRAINT job_id IF NOT EXISTS FOR (n:Job) REQUIRE n.id IS UNIQUE",
    "CREATE CONSTRAINT secret_id IF NOT EXISTS FOR (n:Secret) REQUIRE n.id IS UNIQUE",
    "CREATE CONSTRAINT version_id IF NOT EXISTS FOR (n:Version) REQUIRE n.id IS UNIQUE",
    "CREATE CONSTRAINT action_name IF NOT EXISTS FOR (n:Action) REQUIRE n.name IS UNIQUE",
    "CREATE CONSTRAINT publisher_name IF NOT EXISTS FOR (n:Publisher) REQUIRE n.name IS UNIQUE",
]

DERIVE = [
    # 1. Which moving references does each job run, and how deep?
    """
    MATCH (j:Job)-[:USES]->(v:Version {pinned: false})
    MERGE (j)-[r:RUNS_MOVING]->(v) SET r.depth = 1
    """,
    """
    MATCH p = (j:Job)-[:USES]->(:Version)-[:USES]->+(m:Version {pinned: false})
    WITH j, m, min(length(p)) AS depth
    MERGE (j)-[r:RUNS_MOVING]->(m)
    ON CREATE SET r.depth = depth
    """,
    # 2. Is the moving reference inside someone else's action (third party), or only
    #    inside the repository's own local actions and reusable workflows?
    "MATCH (:Job)-[r:RUNS_MOVING]->() WHERE r.depth > 1 SET r.third_party = false",
    """
    MATCH (j:Job)-[:USES]->+(:Version {local: false})-[:USES]->(m:Version {pinned: false})
    WITH DISTINCT j, m
    MATCH (j)-[r:RUNS_MOVING]->(m) WHERE r.depth > 1
    SET r.third_party = true
    """,
    # 3. A job is privileged when it reads a secret or its token may write.
    """
    MATCH (j:Job)
    SET j.privileged = (j.secret_count > 0 OR j.inherits_secrets OR j.token <> 'read')
    """,
    # 4. Action a can reach action b: a moving version of a runs in a privileged
    #    job of the repository that hosts b.
    """
    MATCH (a:Action)<-[:VERSION_OF]-(:Version)<-[:RUNS_MOVING]-(j:Job {privileged: true})
          <-[:HAS_JOB]-(:Workflow)<-[:HAS_WORKFLOW]-(r:Repo)<-[:HOSTED_IN]-(b:Action)
    WHERE a <> b AND NOT (a)-[:HOSTED_IN]->(r)
      AND EXISTS { (b)<-[:VERSION_OF]-(:Version {local: false}) }
    WITH a, b, count(DISTINCT j) AS jobs
    MERGE (a)-[c:CAN_REACH]->(b) SET c.jobs = jobs
    """,
    # 5. Per-job and per-repo counters used by the headline numbers.
    #    direct_moving: moving `uses:` lines in the workflow file (what a flat check sees)
    #    own_deep:      moving references inside the repository's own local actions
    #    third_deep:    moving references inside someone else's action
    """
    MATCH (j:Job)
    SET j.uses_count = COUNT { (j)-[:USES]->() },
        j.direct_moving = COUNT { (j)-[:USES]->(:Version {pinned: false}) },
        j.own_deep = COUNT { (j)-[r:RUNS_MOVING]->() WHERE r.depth > 1 AND NOT r.third_party },
        j.third_deep = COUNT { (j)-[r:RUNS_MOVING]->() WHERE r.depth > 1 AND r.third_party }
    """,
    """
    MATCH (r:Repo)
    OPTIONAL MATCH (r)-[:HAS_WORKFLOW]->(:Workflow)-[:HAS_JOB]->(j:Job)
    WITH r, sum(j.uses_count) AS uses, sum(j.direct_moving) AS direct, sum(j.own_deep) AS own,
         sum(j.third_deep) AS third
    SET r.uses_count = uses, r.direct_moving = direct, r.own_deep = own, r.third_deep = third,
        r.deep_moving = own + third
    """,
]


def _read(path: Path) -> list[dict[str, Any]]:
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        return [json.loads(line) for line in fh]


def _batches(rows: list, size: int = BATCH) -> Iterable[list]:
    for i in range(0, len(rows), size):
        yield rows[i:i + size]


def _load(db, query: str, rows: list[dict[str, Any]]) -> None:
    if rows:
        db.execute(query, {"rows": rows})


def image_owner(name: str) -> str:
    """Who can move a container image tag: the namespace of the image."""
    parts = name.removeprefix("docker://").split("/")
    if len(parts) >= 3:                      # registry/namespace/image
        return parts[1]
    if len(parts) == 2:                      # namespace/image, or registry/image
        return parts[1] if "." in parts[0] else parts[0]
    return "library"                         # an official Docker Hub image


def _token(writes: list[str] | None) -> str:
    if writes is None:
        return "default"   # not declared: the repository default applies (may be write)
    return "write" if writes else "read"


def _use_target(use: dict[str, Any]) -> str | None:
    return use.get("key")


def plan(snapshot: Path, max_repos: int | None = None) -> list[tuple[str, list[dict[str, Any]] | dict[str, Any] | None]]:
    """The full load as a list of (cypher, rows) steps.

    build() runs the steps with the native engine. export_web() writes the same
    steps to JSON so the browser (Relate compiled to WebAssembly) runs them too.
    """
    meta = json.loads((snapshot / "meta.json").read_text())
    repos = _read(snapshot / "repos.jsonl.gz")
    actions = _read(snapshot / "actions.jsonl.gz")
    if max_repos:
        repos = sorted(repos, key=lambda r: (-r.get("stars", 0), r["repo"]))[:max_repos]
    steps: list[tuple[str, Any]] = [(stmt, None) for stmt in SCHEMA]

    class _Collector:
        def execute(self, query: str, params: dict[str, Any]) -> None:
            steps.append((query, params))
    db = _Collector()

    repo_names = {r["repo"] for r in repos}
    repo_rows, wf_rows, job_rows, secret_rows, read_rows, use_rows = [], [], [], {}, [], []
    versions: dict[str, dict[str, Any]] = {}

    def want_version(use: dict[str, Any]) -> str | None:
        key = _use_target(use)
        if not key:
            return None
        if key not in versions:
            if use["kind"] == "docker":
                versions[key] = {"id": key, "name": "docker://" + use["name"], "ref": use["ref"],
                                 "pinned": use["pinned"], "runtime": "image", "kind": "image",
                                 "found": True, "local": False, "resolved": None, "repo": None,
                                 "publisher": None}
            else:
                name = use["name"]
                owner_repo = "/".join(name.split("/")[:2])
                versions[key] = {"id": key, "name": name, "ref": key.rsplit("@", 1)[1],
                                 "pinned": use["pinned"], "runtime": "unknown",
                                 "kind": "reusable" if use.get("reusable") or use["kind"] == "reusable" else "action",
                                 "found": False, "local": use["kind"] == "local", "resolved": None,
                                 "repo": owner_repo, "publisher": owner_repo.split("/")[0]}
        return key

    for r in repos:
        repo_rows.append({"name": r["repo"], "stars": r.get("stars", 0), "commit": r["oid"],
                          "committed": r.get("committed"), "publisher": r["repo"].split("/")[0]})
        for wf in r["workflows"]:
            wid = f"{r['repo']}:{wf['path']}"
            wf_rows.append({"id": wid, "repo": r["repo"], "path": wf["path"], "name": wf["name"],
                            "triggers": wf["triggers"]})
            for job in wf["jobs"]:
                jid = f"{wid}#{job['id']}"
                job_rows.append({"id": jid, "wf": wid, "name": job["id"], "line": job["line"],
                                 "token": _token(job["token_writes"]),
                                 "token_writes": job["token_writes"] or [],
                                 "secret_count": len(job["secrets"]),
                                 "inherits_secrets": job["inherits_secrets"]})
                for s in job["secrets"]:
                    sid = f"{r['repo']}:{s}"
                    secret_rows[sid] = {"id": sid, "name": s, "repo": r["repo"]}
                    read_rows.append({"job": jid, "secret": sid})
                for use in job["uses"]:
                    key = want_version(use)
                    if key:
                        use_rows.append({"src": jid, "dst": key, "step": use["step"],
                                         "line": use["line"], "raw": use["raw"]})

    nested_rows = []
    for a in actions:
        v = versions.get(a["key"])
        if v is None:
            # reached only through another action
            owner_repo = a["repo"]
            v = versions[a["key"]] = {"id": a["key"], "name": a["name"], "ref": a["ref"],
                                      "pinned": a["pinned"], "kind": a["kind"], "local": a["local"],
                                      "repo": owner_repo, "publisher": owner_repo.split("/")[0],
                                      "runtime": "unknown", "found": False, "resolved": None}
        v.update(runtime=a["runtime"], found=a["found"], resolved=a["resolved"], kind=a["kind"])
        for use in a["uses"]:
            key = want_version(use)
            if key:
                nested_rows.append({"src": a["key"], "dst": key, "step": use["step"],
                                    "line": use["line"], "raw": use["raw"]})

    version_rows = sorted(versions.values(), key=lambda v: v["id"])
    for v in version_rows:
        v["owner"] = (v["publisher"] or image_owner(v["name"])).lower()
    action_rows: dict[str, dict[str, Any]] = {}
    for v in version_rows:
        action_rows.setdefault(v["name"], {"name": v["name"], "kind": v["kind"], "runtime": v["runtime"],
                                           "repo": v["repo"], "publisher": v["publisher"]})
        if v["runtime"] != "unknown":
            action_rows[v["name"]]["runtime"] = v["runtime"]
    publishers = sorted({r["publisher"] for r in repo_rows} | {a["publisher"] for a in action_rows.values() if a["publisher"]})

    db.execute(
        "CREATE (:Snapshot {name: $name, as_of: $as_of, collected_at: $collected_at, source: $source})",
        {k: meta[k] for k in ("name", "as_of", "collected_at", "source")},
    )
    _load(db, "UNWIND $rows AS row CREATE (:Publisher {name: row.name})", [{"name": p} for p in publishers])
    _load(db, """
        UNWIND $rows AS row
        CREATE (r:Repo {name: row.name, stars: row.stars, commit: row.commit, committed: row.committed})
        WITH r, row MATCH (p:Publisher {name: row.publisher}) CREATE (p)-[:OWNS]->(r)
    """, repo_rows)
    _load(db, """
        UNWIND $rows AS row
        MATCH (r:Repo {name: row.repo})
        CREATE (r)-[:HAS_WORKFLOW]->(:Workflow {id: row.id, path: row.path, name: row.name, triggers: row.triggers})
    """, wf_rows)
    _load(db, """
        UNWIND $rows AS row
        MATCH (w:Workflow {id: row.wf})
        CREATE (w)-[:HAS_JOB]->(:Job {id: row.id, name: row.name, line: row.line, token: row.token,
                token_writes: row.token_writes, secret_count: row.secret_count,
                inherits_secrets: row.inherits_secrets})
    """, job_rows)
    _load(db, "UNWIND $rows AS row CREATE (:Secret {id: row.id, name: row.name, repo: row.repo})",
          sorted(secret_rows.values(), key=lambda s: s["id"]))
    _load(db, """
        UNWIND $rows AS row
        MATCH (j:Job {id: row.job}), (s:Secret {id: row.secret}) CREATE (j)-[:READS]->(s)
    """, read_rows)
    _load(db, """
        UNWIND $rows AS row
        CREATE (a:Action {name: row.name, kind: row.kind, runtime: row.runtime})
        WITH a, row WHERE row.publisher IS NOT NULL
        MATCH (p:Publisher {name: row.publisher}) CREATE (a)-[:PUBLISHED_BY]->(p)
    """, sorted(action_rows.values(), key=lambda a: a["name"]))
    _load(db, """
        UNWIND $rows AS row
        MATCH (a:Action {name: row.name}), (r:Repo {name: row.repo}) CREATE (a)-[:HOSTED_IN]->(r)
    """, [a for a in sorted(action_rows.values(), key=lambda a: a["name"]) if a["repo"] in repo_names])
    _load(db, """
        UNWIND $rows AS row
        MATCH (a:Action {name: row.name})
        CREATE (:Version {id: row.id, name: row.name, ref: row.ref, pinned: row.pinned, runtime: row.runtime,
                          kind: row.kind, found: row.found, local: row.local, resolved: row.resolved,
                          owner: row.owner})
               -[:VERSION_OF]->(a)
    """, version_rows)
    _load(db, """
        UNWIND $rows AS row
        MATCH (j:Job {id: row.src}), (v:Version {id: row.dst})
        CREATE (j)-[:USES {step: row.step, line: row.line, raw: row.raw}]->(v)
    """, use_rows)
    _load(db, """
        UNWIND $rows AS row
        MATCH (a:Version {id: row.src}), (v:Version {id: row.dst})
        CREATE (a)-[:USES {step: row.step, line: row.line, raw: row.raw}]->(v)
    """, nested_rows)

    steps.extend((stmt, None) for stmt in DERIVE)
    return steps


def run_plan(db, steps) -> None:
    for query, params in steps:
        if params and "rows" in params:
            for batch in _batches(params["rows"]):
                db.execute(query, {"rows": batch})
        else:
            db.execute(query, params or {})


def build(snapshot: Path, store: Path, quiet: bool = False) -> dict[str, int]:
    t0 = time.time()
    steps = plan(snapshot)
    if store.exists():
        shutil.rmtree(store) if store.is_dir() else store.unlink()
    store.parent.mkdir(parents=True, exist_ok=True)
    db = relate.connect(str(store))
    run_plan(db, steps)
    db.commit()
    counts = {
        "nodes": db.execute("MATCH (n) RETURN count(n) AS c").single()["c"],
        "relationships": db.execute("MATCH ()-[r]->() RETURN count(r) AS c").single()["c"],
    }
    db.close()
    if not quiet:
        print(f"built {store} from {snapshot.name}: {counts['nodes']} nodes, "
              f"{counts['relationships']} relationships in {time.time() - t0:.1f}s", file=sys.stderr)
    return counts


def export_web(snapshot: Path, out: Path, max_repos: int | None = None) -> int:
    """Write the load plan as gzip JSON for the browser demo."""
    steps = plan(snapshot, max_repos)
    payload = {"snapshot": snapshot.name, "steps": [{"cypher": " ".join(q.split()), "params": p} for q, p in steps]}
    out.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(payload, separators=(",", ":")).encode()
    with gzip.GzipFile(out, "wb", mtime=0) as fh:
        fh.write(raw)
    return out.stat().st_size
