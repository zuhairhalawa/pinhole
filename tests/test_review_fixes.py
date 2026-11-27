"""One test for each accuracy bug found in review. All fixtures are invented."""
import gzip
import json

import relate

from pinhole import build, cli, collect, parse, queries as Q

SHA = "a" * 40
HEAD = "c" * 40


# ---------------------------------------------------------------- parsing

def test_job_container_and_service_images_are_references():
    wf = parse.parse_workflow("""
on: push
jobs:
  a:
    runs-on: ubuntu-latest
    container: node:latest
    steps:
      - run: ls
  b:
    runs-on: ubuntu-latest
    container:
      image: localhost:5000/tools/build@sha256:%s
    services:
      db:
        image: postgres:16
      cache:
        image: ${{ matrix.cache }}
    steps:
      - run: ls
""" % ("d" * 64))
    a, b = wf["jobs"]
    assert [(u["key"], u["pinned"], u["line"], u["raw"]) for u in a["uses"]] == [
        ("docker://node:latest", False, 6, "node:latest")]
    assert [(u["name"], u["pinned"]) for u in b["uses"]] == [("localhost:5000/tools/build", True), ("postgres", False)]
    assert b["uses"][1]["ref"] == "16"
    assert b["unresolved"] == 1  # the image chosen while the job runs


def test_line_is_the_line_of_the_uses_value():
    wf = parse.parse_workflow("on: push\njobs:\n  a:\n    steps:\n      - name: x\n        with:\n          a: 1\n        uses: o/r@v1\n")
    assert wf["jobs"][0]["uses"][0]["line"] == 8


def test_secrets_are_read_from_expressions_only():
    wf = parse.parse_workflow("""
on: push
env:
  SHARED: ${{ secrets.FROM_WORKFLOW_ENV }}
jobs:
  a:
    steps:
      - run: echo ${{ steps.secrets.outputs.token }} && cat .secrets.baseline
      - run: echo ${{ secrets['BRACKET'] }} ${{ secrets.GITHUB_TOKEN }}
      - if: secrets.IN_IF != ''
        run: ls
  b:
    steps:
      - run: echo '${{ toJSON(secrets) }}'
""")
    a, b = wf["jobs"]
    assert a["secrets"] == ["BRACKET", "FROM_WORKFLOW_ENV", "IN_IF"]
    assert a["inherits_secrets"] is False
    assert b["inherits_secrets"] is True


# ---------------------------------------------------------------- collecting

class FakeActions:
    """Answers fetch_actions from a dict of {key: action.yml facts}."""

    def __init__(self, files):
        self.files = files

    def __call__(self, client, todo, local_root=None):
        return {it["key"]: collect._record(it, "b" * 40, [(f"{it['ref']}:action.yml", self.files.get(it["name"]))])
                for it in todo}


def composite(*uses):
    return "runs:\n  using: composite\n  steps:\n" + "".join(f"    - uses: {u}\n" for u in uses)


def test_local_paths_are_followed_in_own_files_and_marked_unknown_elsewhere(monkeypatch):
    files = {
        "app/web/.github/actions/outer": composite("./.github/actions/inner"),
        "app/web/.github/actions/inner": composite("docker://alpine:latest"),
        "ext/tool": composite("./caller-dependent"),
    }
    monkeypatch.setattr(collect, "fetch_actions", FakeActions(files))
    workflow = parse.parse_workflow(
        f"on: push\njobs:\n  a:\n    steps:\n      - uses: ./.github/actions/outer\n      - uses: ext/tool@{SHA}\n")
    repos = [{"repo": "app/web", "oid": HEAD, "workflows": [workflow]}]
    actions = collect.follow_actions(None, repos)
    inner = actions[f"app/web/.github/actions/inner@{HEAD}"]
    assert [u["key"] for u in inner["uses"]] == ["docker://alpine:latest"]
    assert actions[f"ext/tool@{SHA}"]["unresolved"] == 1


# ---------------------------------------------------------------- the graph

def make_db(tmp_path, repo_jobs, actions):
    snap = tmp_path / "snap"
    snap.mkdir()
    repos = [{"repo": "app/web", "stars": 1, "oid": HEAD, "committed": None, "workflows": [
        {"path": ".github/workflows/ci.yml", "name": "CI", "triggers": ["push"], "jobs": repo_jobs}]}]
    with gzip.open(snap / "repos.jsonl.gz", "wt") as fh:
        fh.writelines(json.dumps(r) + "\n" for r in repos)
    with gzip.open(snap / "actions.jsonl.gz", "wt") as fh:
        fh.writelines(json.dumps(a) + "\n" for a in actions)
    (snap / "meta.json").write_text(json.dumps(
        {"name": "x", "as_of": "now", "collected_at": "2026-01-01T00:00:00Z", "source": "test"}))
    build.build(snap, tmp_path / "x.rl", quiet=True)
    return relate.connect(str(tmp_path / "x.rl"), read_only=True)


def use(key, line=10, local=False):
    name, ref = key.rsplit("@", 1)
    return {"kind": "local" if local else "action", "key": key, "name": name,
            "repo": "/".join(name.split("/")[:2]), "ref": ref, "pinned": local or len(ref) == 40,
            "step": 1, "line": line, "raw": key, "reusable": False}


def record(key, uses=(), local=False, found=True, unresolved=0, runtime="composite"):
    name, ref = key.rsplit("@", 1)
    return {"key": key, "name": name, "repo": "/".join(name.split("/")[:2]), "path": "", "ref": ref,
            "pinned": local or len(ref) == 40, "local": local, "kind": "action", "resolved": None,
            "found": found, "runtime": runtime, "uses": list(uses), "secrets": [], "unresolved": unresolved}


def job(name, uses, token_writes=()):
    return {"id": name, "line": 5, "uses": uses, "secrets": [], "inherits_secrets": False,
            "token_writes": None if token_writes is None else list(token_writes), "unresolved": 0}


def test_tag_in_own_file_means_not_pinned_even_if_another_action_uses_it_too(tmp_path):
    local = f"app/web/.github/actions/mine@{HEAD}"
    db = make_db(tmp_path,
                 [job("a", [use(local, local=True), use(f"ext/tool@{SHA}")])],
                 [record(local, [use("shared/thing@v1")], local=True),
                  record(f"ext/tool@{SHA}", [use("shared/thing@v1")]),
                  record("shared/thing@v1", runtime="node")])
    s = Q.one(db, Q.SUMMARY)
    assert s["all_own_files_pinned_repos"] == 0
    rel = Q.one(db, "MATCH ()-[r:RUNS_MOVING]->() RETURN r.in_own_files AS own, r.in_other_files AS other")
    assert rel == {"own": True, "other": True}


def test_own_full_name_reference_counts_as_own_file(tmp_path):
    mine = f"app/web/tool@{SHA}"
    db = make_db(tmp_path, [job("a", [use(mine)])],
                 [record(mine, [use("x/y@v1")]), record("x/y@v1", runtime="node")])
    assert Q.one(db, Q.SUMMARY)["all_own_files_pinned_repos"] == 0


def test_fix_lists_split_by_who_can_edit_the_file(tmp_path):
    local = f"app/web/.github/actions/mine@{HEAD}"
    db = make_db(tmp_path,
                 [job("a", [use(local, local=True), use(f"ext/tool@{SHA}")])],
                 [record(local, [use("own/dep@v1", line=4)], local=True),
                  record(f"ext/tool@{SHA}", [use("their/dep@v2", line=7)]),
                  record("own/dep@v1", runtime="node"), record("their/dep@v2", runtime="node")])
    d = cli.scan_data(db, "app/web")
    assert [(f["file"], f["line"], f["now_written"]) for f in d["fix_yourself"]] == [
        (".github/actions/mine", 4, "own/dep@v1")]
    assert [u["moving"] for u in d["fix_upstream"]] == ["their/dep@v2"]


def test_unread_definitions_make_the_answer_incomplete(tmp_path):
    db = make_db(tmp_path, [job("a", [use(f"ext/tool@{SHA}"), use(f"ext/gone@{SHA}")])],
                 [record(f"ext/tool@{SHA}", unresolved=1),
                  record(f"ext/gone@{SHA}", found=False, runtime="unknown")])
    gone = cli.check_data(db, f"ext/gone@{SHA}")
    assert gone["complete"] is False and gone["brings_moving"] == []
    assert cli.check_data(db, f"ext/tool@{SHA}")["complete"] is False
    assert len(cli.scan_data(db, "app/web")["unread"]) == 2


def test_undeclared_token_is_not_counted_as_write(tmp_path):
    db = make_db(tmp_path, [job("a", [use("x/y@v1")], token_writes=None),
                            job("b", [use("x/y@v1")], token_writes=["contents"])],
                 [record("x/y@v1", runtime="node")])
    got = Q.rows(db, "MATCH (j:Job) RETURN j.name AS n, j.privileged AS p ORDER BY n")
    assert got == [{"n": "a", "p": False}, {"n": "b", "p": True}]


def test_takeover_counts_a_job_once_by_its_nearest_path(tmp_path):
    db = make_db(tmp_path, [job("a", [use("x/y@v1"), use(f"ext/tool@{SHA}")])],
                 [record(f"ext/tool@{SHA}", [use("x/y@v2")]),
                  record("x/y@v1", runtime="node"), record("x/y@v2", runtime="node")])
    w = Q.one(db, Q.TAKEOVER_DIRECT, {"action": "x/y"})
    assert w["jobs"] == 1 and w["jobs_reached_only_through_another_action"] == 0
