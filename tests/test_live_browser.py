"""The page's repository reader (web/live/read.js, github.js, rows.js), run with
Node.js against a pretend GitHub. It must give the same records as
pinhole/collect.py, ask GitHub only for what it needs, and never build a URL
from a hostile name. Without Node.js these tests are skipped."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest
import relate

from pinhole import build, cli, collect, live, parse

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="Node.js is not installed, so the browser code cannot be run")

HEAD, SHA = "c" * 40, "a" * 40
REFS = {"lint/run@v3": "1" * 40, "tool/fetch@v1": "2" * 40, "org/wf@main": "3" * 40, "base/core@v1": "4" * 40,
        "deep/tool@v1": "5" * 40, "feature/x@releases/v1": "6" * 40}
CI = """
name: CI
on: [push]
jobs:
  build:
    runs-on: ubuntu-latest
    container: node:20
    steps:
      - uses: good/setup@%s
      - uses: lint/run@v3
      - uses: ./.github/actions/ship
      - uses: docker://alpine:3
      - uses: feature/x@releases/v1
  reuse:
    uses: ./.github/workflows/reuse.yml
    secrets: inherit
  far:
    uses: org/wf/.github/workflows/r.yml@main
    with: {token: "${{ secrets.FAR }}"}
""" % SHA
FILES = {
    f"app/web@{HEAD}:.github/workflows/ci.yml": CI,
    f"app/web@{HEAD}:.github/workflows/reuse.yml": "on: workflow_call\njobs:\n  inner:\n    steps:\n      - uses: deep/tool@v1\n",
    f"app/web@{HEAD}:.github/workflows/broken.yaml": "jobs: [unclosed",
    f"app/web@{HEAD}:.github/workflows/notes.txt": "not a workflow",
    f"app/web@{HEAD}:.github/actions/ship/action.yml":
        "runs:\n  using: composite\n  steps:\n    - uses: base/core@v1\n    - uses: ./.github/actions/inner\n    - uses: docker://ghcr.io/x/y:1\n",
    f"app/web@{HEAD}:.github/actions/inner/action.yaml": "runs:\n  using: node20\n  main: i.js\n",
    f"good/setup@{SHA}:action.yml": "runs:\n  using: composite\n  steps:\n    - uses: tool/fetch@v1\n    - uses: ./sub\n",
    "tool/fetch@v1:action.yml": "runs:\n  using: node20\n  main: i.js\n",
    "lint/run@v3:Dockerfile": "FROM alpine\n",
    "base/core@v1:action.yml": "runs:\n  using: docker\n  image: docker://busybox\n",
    "org/wf@main:.github/workflows/r.yml":
        "on: workflow_call\njobs:\n  a:\n    uses: ./.github/workflows/again.yml\n  b:\n    steps:\n      - uses: gone/missing@v2\n      - run: echo ${{ secrets.DEEP }}\n",
    "org/wf@main:.github/workflows/again.yml": "on: workflow_call\njobs: {}\n",
    "deep/tool@v1:action.yml": "runs:\n  using: node20\n  main: i.js\n",
    "feature/x@releases/v1:action.yml": "runs:\n  using: node20\n  main: i.js\n",
}
WORLD = {"ask": "app/web", "heads": {"app/web": HEAD}, "refs": REFS, "files": FILES}


def browser(world: dict) -> dict:
    done = subprocess.run([NODE, str(ROOT / "tests" / "live_read.mjs")], input=json.dumps(world),
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout)


def python_records(world: dict, monkeypatch) -> tuple[dict, list[dict]]:
    """The same repository as pinhole/collect.py reads it, from the same pretend GitHub."""
    name, oid, files = world["ask"], world["heads"][world["ask"]], world["files"]
    prefix = f"{name}@{oid}:.github/workflows/"
    repo = {"repo": name, "stars": 0, "oid": oid, "committed": None, "workflows": [], "unreadable": 0}
    for key, text in files.items():
        if key.startswith(prefix) and key.endswith((".yml", ".yaml")):
            facts = parse.parse_workflow(text)
            if facts:
                repo["workflows"].append({**facts, "path": ".github/workflows/" + key[len(prefix):]})
            else:
                repo["unreadable"] += 1

    def fetch(client, todo, local_root=None):
        out = {}
        for it in todo:
            texts = [(expr, files.get(f"{it['repo']}@{expr}")) for expr in collect._candidates(it)]
            out[it["key"]] = collect._record(it, world["refs"].get(f"{it['repo']}@{it['ref']}"), texts)
        return out

    monkeypatch.setattr(collect, "fetch_actions", fetch)
    actions = collect.follow_actions(None, [repo])
    return json.loads(json.dumps(repo)), json.loads(json.dumps([actions[k] for k in sorted(actions)]))


def without_resolved(actions: list[dict]) -> list[dict]:
    return [{k: v for k, v in a.items() if k != "resolved"} for a in actions]


def test_the_browser_reads_the_same_records_as_the_command_line(monkeypatch, capsys):
    got = browser(WORLD)
    repo, actions = python_records(WORLD, monkeypatch)
    assert got["ok"] and got["repo"] == repo
    assert without_resolved(got["actions"]) == without_resolved(actions)
    assert {a["key"]: (a["found"], a["runtime"]) for a in got["actions"]}["lint/run@v3"] == (True, "docker")
    assert got["repo"]["unreadable"] == 1 and len(got["repo"]["workflows"]) == 2
    assert got["notes"] == {"skipped_workflows": 0, "skipped_definitions": 0, "unresolved_refs": 0}


def test_it_looks_up_the_commit_only_for_references_in_the_repositorys_own_files():
    got = browser(WORLD)
    resolved = {a["key"]: a["resolved"] for a in got["actions"]}
    # written in app/web's workflow files or in its local action: these get a commit to pin to
    assert resolved["lint/run@v3"] == REFS["lint/run@v3"] and resolved["base/core@v1"] == REFS["base/core@v1"]
    assert resolved["feature/x@releases/v1"] == REFS["feature/x@releases/v1"]
    assert resolved[f"good/setup@{SHA}"] == SHA                     # already a commit: no request
    assert resolved["tool/fetch@v1"] is None                        # written in good/setup's file
    api = [u for u in got["requests"] if u.startswith("https://api.github.com/")]
    assert api[:2] == ["https://api.github.com/repos/app/web/commits/HEAD",
                       f"https://api.github.com/repos/app/web/contents/.github/workflows?ref={HEAD}"]
    # 2 requests for the repository, then one for each tag or branch in its own files
    assert sorted(api[2:]) == sorted(f"https://api.github.com/repos/{k.split('@')[0]}/commits/{k.split('@')[1]}"
                                     for k in ("lint/run@v3", "org/wf@main", "base/core@v1", "deep/tool@v1", "feature/x@releases/v1"))
    assert got["state"]["calls"] == 7


def test_every_request_goes_to_github_and_carries_nothing(monkeypatch):
    got = browser(WORLD)   # the pretend GitHub refuses a request with cookies or a referrer
    assert got["ok"]
    assert all(u.startswith(("https://api.github.com/repos/", "https://raw.githubusercontent.com/")) for u in got["requests"])


def test_what_the_graph_already_holds_is_not_read_again():
    got = browser({**WORLD, "known": [f"good/setup@{SHA}", "lint/run@v3", "docker://alpine:3"]})
    keys = [a["key"] for a in got["actions"]]
    assert f"good/setup@{SHA}" not in keys and "lint/run@v3" not in keys
    assert "tool/fetch@v1" not in keys                              # only reached through good/setup
    assert not [u for u in got["requests"] if "good/setup" in u or "lint/run" in u or "tool/fetch" in u]
    assert "base/core@v1" in keys


def test_the_records_load_into_a_graph_and_give_the_hidden_paths(tmp_path):
    got = browser(WORLD)
    db = relate.connect(":memory:")
    for statement in build.SCHEMA:
        db.execute(statement)
    live.add_repo(db, got["repo"], got["actions"], read_at="2026-11-29T12:00:00Z")
    scan = cli.scan_data(db, "app/web")
    ship = f"app/web/.github/actions/ship@{HEAD}"
    paths = {(m["job"], tuple(m["path"])) for m in scan["moving"] if m["depth"] > 1}
    assert paths == {
        ("build", (f"good/setup@{SHA}", "tool/fetch@v1")),
        ("build", (ship, "base/core@v1")),
        ("build", (ship, "base/core@v1", "docker://busybox")),
        ("build", (ship, "docker://ghcr.io/x/y:1")),
        ("far", ("org/wf/.github/workflows/r.yml@main", "gone/missing@v2")),
        ("reuse", (f"app/web/.github/workflows/reuse.yml@{HEAD}", "deep/tool@v1")),
    }
    # "pin to" for a tag in the repository's own files
    assert {f["now_written"]: f["pin_to"] for f in scan["fix_yourself"]}["lint/run@v3"] == f"lint/run@{REFS['lint/run@v3']} # v3"
    assert {u["reference"] for u in scan["unread"]} >= {"gone/missing@v2", f"good/setup@{SHA}"}
    db.close()


def test_the_browser_builds_the_same_rows_as_python():
    got = browser(WORLD)
    payload = {"repo": got["repo"], "actions": got["actions"], "read_at": "2026-11-29T12:00:00Z"}
    done = subprocess.run([NODE, str(ROOT / "tests" / "live_rows.mjs")], input=json.dumps(payload),
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr[-2000:]
    ours = json.loads(json.dumps(live.rows_for(got["repo"], got["actions"], payload["read_at"])))
    theirs = json.loads(done.stdout)
    assert set(theirs) == set(ours)
    for name in ours:
        assert theirs[name] == ours[name], name


@pytest.mark.parametrize("ask", ["", "justone", "a/b/c", "../x", "a/..", "a/b?x=1", "a/b#frag", "a b/c", "a/b%2e", "@/x",
                                 "http://evil.example/a/b", "//evil.example/a"])
def test_a_name_that_is_not_plain_never_reaches_github(ask):
    got = browser({**WORLD, "ask": ask})
    assert not got["ok"] and got["kind"] == "name" and got["requests"] == []


def test_a_github_link_is_read_as_a_name():
    got = browser({**WORLD, "ask": "https://github.com/app/web/"})
    assert got["ok"] and got["repo"]["repo"] == "app/web"


def test_hostile_references_in_a_file_never_become_part_of_a_url():
    hostile = """
jobs:
  x:
    steps:
      - uses: evil/x/../../../../etc/passwd@v1
      - uses: evil/y@../../main
      - uses: evil/z@v1?token=1
      - uses: evil/w@v1#frag
      - uses: evil/v/sub%2f..%2f..@v1
      - uses: evil/u/a\\\\b@v1
      - uses: ../../secret/repo@v1
      - uses: evil/t@refs/heads/ok
"""
    world = {"ask": "app/web", "heads": {"app/web": HEAD}, "refs": {"evil/t@refs/heads/ok": "7" * 40},
             "files": {f"app/web@{HEAD}:.github/workflows/ci.yml": hostile, "evil/t@refs/heads/ok:action.yml": "runs:\n  using: node20\n"}}
    got = browser(world)
    assert got["ok"]
    for url in got["requests"]:
        assert url.startswith(("https://api.github.com/repos/", "https://raw.githubusercontent.com/"))
        rest = url.split("github", 1)[1]
        assert ".." not in rest and "%2e" not in rest.lower() and "%2f" not in rest.lower() and "#" not in rest and "token" not in rest
    found = {a["key"]: a["found"] for a in got["actions"]}
    assert found["evil/t@refs/heads/ok"] is True
    assert not any(v for k, v in found.items() if k != "evil/t@refs/heads/ok")


def test_a_repository_github_does_not_show():
    got = browser({**WORLD, "ask": "no/body"})
    assert not got["ok"] and got["kind"] == "missing" and len(got["requests"]) == 1


def test_a_repository_without_workflow_files():
    got = browser({"ask": "app/web", "heads": {"app/web": HEAD}, "refs": {}, "files": {}})
    assert got["ok"] and got["repo"]["workflows"] == [] and got["actions"] == [] and got["state"]["calls"] == 2


def test_the_limit_is_reported_with_the_time_it_ends():
    got = browser({**WORLD, "remaining": 0})
    assert not got["ok"] and got["kind"] == "limit" and got["reset"] == 1900000000


def test_requests_are_saved_when_the_limit_is_near():
    got = browser({**WORLD, "remaining": 7})          # 2 are needed; 5 are always left for the next repository
    assert got["ok"] and got["state"]["calls"] == 2 and got["state"]["remaining"] == 5
    assert got["notes"]["unresolved_refs"] == 5
    assert all(a["resolved"] in (None, SHA) for a in got["actions"])
    assert {a["key"] for a in got["actions"] if a["found"]} >= {"lint/run@v3", "base/core@v1"}   # still read, by tag


def test_a_very_large_repository_is_cut_and_says_so():
    got = browser({**WORLD, "limits": {"workflows": 1, "definitions": 2}})
    assert got["ok"] and got["notes"]["skipped_workflows"] == 2 and got["notes"]["skipped_definitions"] >= 1
    assert len(got["actions"]) == 2


def test_github_spelling_of_the_name_is_kept():
    world = {"ask": "APP/Web", "heads": {"APP/Web": HEAD}, "refs": {}, "spelling": {"APP/Web": "app/web"},
             "files": {f"APP/Web@{HEAD}:.github/workflows/ci.yml": "jobs:\n  a:\n    steps:\n      - uses: actions/checkout@%s\n" % SHA}}
    got = browser(world)
    assert got["ok"] and got["repo"]["repo"] == "app/web"


def test_an_entry_that_is_not_a_file_is_ignored():
    extra = [{"name": "sub.yml", "type": "dir", "size": 0}, {"name": None, "type": "file"}, None, "text", {"type": "file", "name": "x.yml\u0000", "size": 1}]
    got = browser({**WORLD, "extra_entries": extra})
    assert got["ok"] and len(got["repo"]["workflows"]) == 2
