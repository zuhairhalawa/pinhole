"""Build a tiny, hand-made snapshot and check what the graph derives from it.

The fixture is invented for the test. It is not part of the shipped data.

  app/web  job build   -> good/setup@<sha> (composite) -> tool/fetch@v1 (moving)   hidden, 2 hops
           job lint    -> lint/run@v3 (moving)                                      visible, 1 hop
  tool/fetch (repo)    job release (reads PUBLISH_TOKEN) -> base/core@v1 (moving)
  so: base/core -CAN_REACH-> tool/fetch, and tool/fetch is run by app/web.
"""
import gzip
import json
from pathlib import Path

import pytest
import relate

from pinhole import build, cli, queries as Q

SHA = "a" * 40


def use(key, pinned, step=1, line=10):
    name, ref = key.rsplit("@", 1)
    owner_repo = "/".join(name.split("/")[:2])
    return {"kind": "action", "key": key, "name": name, "repo": owner_repo, "owner": owner_repo.split("/")[0],
            "path": "", "ref": ref, "pinned": pinned, "step": step, "line": line, "raw": key}


def job(jid, uses, secrets=(), token_writes=()):
    return {"id": jid, "line": 5, "uses": uses, "secrets": list(secrets), "inherits_secrets": False,
            "token_writes": list(token_writes)}


def action(key, pinned, runtime, uses=()):
    name, ref = key.rsplit("@", 1)
    return {"key": key, "name": name, "repo": "/".join(name.split("/")[:2]), "path": "", "ref": ref,
            "pinned": pinned, "local": False, "kind": "action", "resolved": "b" * 40, "found": True,
            "runtime": runtime, "uses": list(uses), "secrets": []}


def write_snapshot(root):
    snap = root / "fixture"
    snap.mkdir()
    repos = [
        {"repo": "app/web", "stars": 10, "oid": "c" * 40, "committed": "2026-01-01T00:00:00Z", "workflows": [
            {"path": ".github/workflows/ci.yml", "name": "CI", "triggers": ["push"], "jobs": [
                job("build", [use(f"good/setup@{SHA}", True, 1, 12)]),
                job("lint", [use("lint/run@v3", False, 1, 20)]),
            ]}]},
        {"repo": "tool/fetch", "stars": 5, "oid": "d" * 40, "committed": "2026-01-01T00:00:00Z", "workflows": [
            {"path": ".github/workflows/release.yml", "name": "Release", "triggers": ["push"], "jobs": [
                job("release", [use("base/core@v1", False, 1, 8)], secrets=["PUBLISH_TOKEN"]),
            ]}]},
    ]
    actions = [
        action(f"good/setup@{SHA}", True, "composite", [use("tool/fetch@v1", False, 1, 7)]),
        action("tool/fetch@v1", False, "node"),
        action("lint/run@v3", False, "node"),
        action("base/core@v1", False, "node"),
    ]
    with gzip.open(snap / "repos.jsonl.gz", "wt") as fh:
        fh.writelines(json.dumps(r) + "\n" for r in repos)
    with gzip.open(snap / "actions.jsonl.gz", "wt") as fh:
        fh.writelines(json.dumps(a) + "\n" for a in actions)
    (snap / "meta.json").write_text(json.dumps(
        {"name": "fixture", "as_of": "now", "collected_at": "2026-01-01T00:00:00Z", "source": "test"}))
    return snap


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    root = tmp_path_factory.mktemp("snap")
    snap = write_snapshot(root)
    store = root / "fixture.rl"
    build.build(snap, store, quiet=True)
    conn = relate.connect(str(store), read_only=True)
    yield conn
    conn.close()


def test_hidden_moving_reference_is_derived(db):
    got = Q.rows(db, "MATCH (j:Job {name: 'build'})-[r:RUNS_MOVING]->(v) RETURN v.id AS v, r.depth AS depth")
    assert got == [{"v": "tool/fetch@v1", "depth": 2}]


def test_direct_moving_reference_has_depth_one(db):
    got = Q.rows(db, "MATCH (j:Job {name: 'lint'})-[r:RUNS_MOVING]->(v) RETURN v.id AS v, r.depth AS depth")
    assert got == [{"v": "lint/run@v3", "depth": 1}]


def test_summary_counts_pinned_but_exposed(db):
    jobs = Q.one(db, Q.JOB_SUMMARY)
    assert jobs["jobs"] == 3
    assert jobs["pinned_jobs"] == 1 and jobs["pinned_but_exposed_jobs"] == 1
    flat = Q.one(db, Q.FLAT_VS_GRAPH)
    assert flat == {"in_the_workflow_file": 2, "deeper": 1, "only_in_other_repositories": 1, "deepest": 2}
    repos = Q.one(db, Q.SUMMARY)
    assert repos["workflows_pinned_repos"] == 0  # app/web has a moving lint action, tool/fetch a moving base


def test_scan_returns_the_proof_path(db):
    d = cli.scan_data(db, "APP/web")  # names are matched without case
    deep = [m for m in d["moving"] if m["depth"] > 1]
    assert deep[0]["path"] == [f"good/setup@{SHA}", "tool/fetch@v1"]
    assert deep[0]["line"] == 12
    assert d["fix_upstream"][0]["inside"] == f"good/setup@{SHA}"
    assert d["fix_yourself"][0]["pin_to"] == "lint/run@" + "b" * 40 + " # v3"


def test_check_lists_what_a_pinned_action_brings(db):
    d = cli.check_data(db, f"good/setup@{SHA}")
    assert d["pinned"] is True and d["brings_moving"][0]["moving"] == "tool/fetch@v1"
    assert cli.check_data(db, "nobody/nothing@v1") == {"uses": "nobody/nothing@v1", "known": False}


def test_can_reach_and_cascade(db):
    edges = Q.rows(db, "MATCH (a:Action)-[:CAN_REACH]->(b:Action) RETURN a.name AS a, b.name AS b")
    assert edges == [{"a": "base/core", "b": "tool/fetch"}]
    d = cli.takeover_data(db, "base/core")
    assert d["wave_1"]["repos"] == 1 and d["wave_1"]["privileged_jobs"] == 1
    wave2 = d["later_waves"][0]
    assert wave2["chain"] == ["base/core", "tool/fetch"] and wave2["downstream_repos"] == 1
    assert wave2["proof"][0]["secrets"] == ["PUBLISH_TOKEN"]


def test_store_refuses_writes_when_read_only(db):
    with pytest.raises(Exception):
        db.execute("CREATE (:Nope)")


def test_owner_of_hidden_code_is_counted(db):
    assert Q.one(db, "MATCH (v:Version {id: 'tool/fetch@v1'}) RETURN v.owner AS o") == {"o": "tool"}


def test_image_owner():
    assert build.image_owner("docker://ghcr.io/ossf/scorecard-action") == "ossf"
    assert build.image_owner("docker://mikefarah/yq") == "mikefarah"
    assert build.image_owner("docker://alpine") == "library"


GRAPH_DUMP = {
    "facts and links": """MATCH (a)-[r]->(b) RETURN labels(a)[0] AS from, coalesce(a.id, a.name) AS a, type(r) AS type,
        labels(b)[0] AS to, coalesce(b.id, b.name) AS b, r.step AS step, r.line AS line, r.raw AS raw,
        r.depth AS depth, r.in_own_files AS own, r.in_other_files AS other, r.jobs AS jobs""",
    "jobs": """MATCH (j:Job) RETURN j.id AS id, j.privileged AS privileged, j.uses_count AS uses,
        j.direct_moving AS direct, j.own_deep AS own, j.other_deep AS other, j.token AS token""",
    "repos": """MATCH (r:Repo) RETURN r.name AS name, r.uses_count AS uses, r.direct_moving AS direct,
        r.own_deep AS own, r.other_deep AS other, r.deep_moving AS deep""",
}


def dump(conn, cypher):
    return sorted(json.dumps(row, sort_keys=True) for row in Q.rows(conn, cypher))


def test_browser_export_only_loads_and_gives_the_same_graph(db, tmp_path):
    out = tmp_path / "graph.json.gz"
    build.export_web(write_snapshot(tmp_path), out)
    with gzip.open(out, "rt") as fh:
        steps = json.load(fh)["steps"]
    data_steps = [s for s in steps if not s["cypher"].startswith("CREATE CONSTRAINT")]
    # The browser is slow at working the links out, so it receives them ready, in batches.
    recomputed = [s["cypher"][:80] for s in data_steps
                  if "rows" not in (s["params"] or {}) and not s["cypher"].startswith("CREATE (:Snapshot")]
    assert recomputed == []
    browser = relate.connect(":memory:")
    build.run_plan(browser, [(s["cypher"], s["params"]) for s in steps])
    for what, cypher in GRAPH_DUMP.items():
        assert dump(browser, cypher) == dump(db, cypher), what


@pytest.mark.parametrize("name, has_later_wave", [("lint/run", False), ("base/core", True)])
def test_takeover_says_so_when_there_is_no_later_wave(db, capsys, monkeypatch, name, has_later_wave):
    monkeypatch.setattr(cli, "open_store", lambda path: db)
    cli.main(["takeover", name])
    text = capsys.readouterr().out
    assert ("wave 2: " in text) == has_later_wave
    assert ("Later waves: no repository outside wave 1 was found" in text) == (not has_later_wave)


def test_proof_shows_the_first_line_when_a_job_repeats_a_step(tmp_path):
    # Same action in two steps of one job: the proof must point at the first one,
    # the same one every time.
    snap = write_snapshot(tmp_path)
    with gzip.open(snap / "repos.jsonl.gz", "wt") as fh:
        fh.write(json.dumps({"repo": "app/web", "stars": 1, "oid": "c" * 40, "committed": "2026-01-01T00:00:00Z",
                             "workflows": [{"path": ".github/workflows/ci.yml", "name": "CI", "triggers": ["push"],
                                            "jobs": [job("build", [use(f"good/setup@{SHA}", True, 1, 12),
                                                                   use(f"good/setup@{SHA}", True, 2, 30)])]}]}) + "\n")
    conn = relate.connect(":memory:")
    build.run_plan(conn, build.plan(snap))
    scan = Q.rows(conn, Q.SCAN, {"repo": "app/web", "min_depth": 1})
    proof = Q.one(conn, Q.PROOF_IN_REPO, {"repo": "app/web", "action": "tool/fetch"})
    assert [(row["moving"], row["line"]) for row in scan] == [("tool/fetch@v1", 12)]
    assert proof["line"] == 12


# ---------------------------------------------------------------- one moving reference

REACHED = {"repo": "app/web", "stars": 10, "jobs": 1, "privileged_jobs": 0, "pins_own_files": False,
           "workflow": ".github/workflows/ci.yml"}


def test_tag_shows_the_file_line_that_names_it_and_who_is_reached(db):
    d = cli.tag_data(db, "TOOL/fetch@v1")  # names are matched without case
    assert d["tag"] == {"uses": "tool/fetch@v1", "pinned": False, "kind": "action", "repos": 1, "jobs": 1,
                        "privileged_jobs": 0, "repos_naming_it_in_a_workflow": 0, "repos_pinning_own_files": 0}
    assert d["written_in_workflows"] == []
    (place,) = d["written_inside"]
    assert (place["inside"], place["inside_pinned"], place["line"]) == (f"good/setup@{SHA}", True, 7)
    assert (place["repos"], place["jobs"], place["privileged_jobs"]) == (1, 1, 0)
    assert place["reached"] == [{**REACHED, "job": "build", "line": 12}]


def test_tag_named_in_a_workflow_file_has_no_other_file(db):
    d = cli.tag_data(db, "lint/run@v3")
    assert d["tag"]["repos_naming_it_in_a_workflow"] == 1 and d["written_inside"] == []
    assert d["written_in_workflows"] == [{**REACHED, "job": "lint", "line": 20}]


def test_tag_says_when_a_reference_is_unknown_or_cannot_move(db):
    assert cli.tag_data(db, "nobody/nothing@v1") == {"error": "nobody/nothing@v1 is not in this snapshot"}
    pinned = cli.tag_data(db, f"good/setup@{SHA}")
    assert pinned["tag"]["pinned"] is True and pinned["tag"]["repos"] == 0
    assert pinned["written_inside"] == [] and pinned["written_in_workflows"] == []


def test_action_tags_lists_the_moving_tags_of_an_action(db):
    got = Q.rows(db, Q.ACTION_TAGS, {"action": "Tool/Fetch"})
    assert got == [{"uses": "tool/fetch@v1", "ref": "v1", "repos": 1, "jobs": 1}]


def test_tag_command_prints_where_it_is_written(db, capsys, monkeypatch):
    monkeypatch.setattr(cli, "open_store", lambda path: db)
    cli.main(["tag", "tool/fetch@v1"])
    text = capsys.readouterr().out
    assert "1 repository and 1 job run tool/fetch@v1" in text
    assert f"good/setup@{SHA[:7]}, line 7" in text
    assert "app/web" in text and "ci.yml:12" in text


def test_image_tag_is_found_with_or_without_the_docker_prefix(tmp_path):
    snap = write_snapshot(tmp_path)
    image = {"key": "docker://ghcr.io/x/y:v1", "kind": "docker", "line": 3, "name": "ghcr.io/x/y",
             "pinned": False, "raw": "docker://ghcr.io/x/y:v1", "ref": "v1", "step": 0}
    with gzip.open(snap / "actions.jsonl.gz", "wt") as fh:
        for a in (action(f"good/setup@{SHA}", True, "docker", [image]), action("lint/run@v3", False, "node"),
                  action("base/core@v1", False, "node")):
            fh.write(json.dumps(a) + "\n")
    conn = relate.connect(":memory:")
    build.run_plan(conn, build.plan(snap))
    for asked in ("docker://ghcr.io/x/y:v1", "GHCR.io/x/y:v1"):
        d = cli.tag_data(conn, asked)
        assert d["tag"]["uses"] == "docker://ghcr.io/x/y:v1" and d["tag"]["kind"] == "image"
        assert d["tag"]["repos"] == 1 and d["written_inside"][0]["line"] == 3


def test_scan_gives_the_line_of_every_step_of_the_path(db):
    deep = [m for m in cli.scan_data(db, "app/web")["moving"] if m["depth"] > 1]
    # ci.yml line 12 names good/setup; good/setup's own file names tool/fetch at line 7.
    assert deep[0]["lines"] == [12, 7]


# ---------------------------------------------------------------- the page's first screen

def test_export_gives_the_first_screen_its_answers(tmp_path):
    # app/web with only its pinned job: it pins everything and still runs tool/fetch@v1.
    snap = write_snapshot(tmp_path)
    with gzip.open(snap / "repos.jsonl.gz", "wt") as fh:
        fh.write(json.dumps({"repo": "app/web", "stars": 10, "oid": "c" * 40, "committed": "2026-01-01T00:00:00Z",
                             "workflows": [{"path": ".github/workflows/ci.yml", "name": "CI", "triggers": ["push"],
                                            "jobs": [job("build", [use(f"good/setup@{SHA}", True, 1, 12)])]}]}) + "\n")
    out = tmp_path / "web" / "graph.json.gz"
    build.export_web(snap, out)
    first = json.loads((out.parent / "first.json").read_text())
    assert (first["snapshot"], first["repo"]) == ("fixture", "app/web")
    conn = relate.connect(":memory:")
    build.run_plan(conn, build.plan(snap))
    by_name = {a["name"]: a for a in first["answers"] if a["name"] != "TAG"}
    assert set(by_name) == {"REPO", "SCAN", "FIXES", "UPSTREAM", "SCAN_UNREAD", "JOB_UNREAD", "SUMMARY", "TRY_REPOS"}
    # The "Try" links are answered too, for the same names the page will ask about.
    assert by_name["TRY_REPOS"]["params"] == {"names": first["choices"]} and "nodejs/node" in first["choices"]
    assert by_name["TRY_REPOS"]["rows"] == Q.rows(conn, Q.TRY_REPOS, {"names": first["choices"]})
    scan = {"repo": "app/web", "min_depth": 1}
    assert by_name["SCAN"]["params"] == scan and by_name["SCAN"]["rows"] == Q.rows(conn, Q.SCAN, scan)
    tags = [a for a in first["answers"] if a["name"] == "TAG"]
    assert [a["params"] for a in tags] == [{"uses": "tool/fetch@v1"}] and tags[0]["rows"][0]["repos"] == 1


def test_export_has_no_first_screen_when_no_repository_fits(tmp_path):
    out = tmp_path / "web" / "graph.json.gz"
    build.export_web(write_snapshot(tmp_path), out)  # both repositories name a moving tag themselves
    first = json.loads((out.parent / "first.json").read_text())
    assert (first["snapshot"], first["repo"], first["answers"]) == ("fixture", None, [])


def test_hub_is_one_row_of_hidden_hubs_asked_for_directly(db):
    (row,) = Q.rows(db, Q.HIDDEN_HUBS, {"limit": 5})
    hub = Q.one(db, Q.HUB, {"uses": row["moving"], "action": "GOOD/setup"})  # matched without case
    assert hub == {"inside_action": "good/setup", "jobs": row["jobs"], "repos": row["repos"], "versions": 1}
    assert Q.rows(db, Q.HUB, {"uses": row["moving"], "action": "lint/run"}) == []
