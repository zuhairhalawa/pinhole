"""Adding one repository to a loaded graph (what the web page does after it reads
a repository from GitHub) must give the same graph as building with it from the start."""
import gzip
import json

import pytest
import relate

from pinhole import build, cli, live, queries as Q
from tests.test_graph import SHA, action, job, use

META = {"name": "fixture", "as_of": "now", "collected_at": "2026-01-01T00:00:00Z", "source": "test"}

# app/web is the repository that is read "live". tool/fetch and lib/base are in the snapshot.
#   app/web   job build  -> good/setup@<sha> (composite) -> tool/fetch@v1 (moving)       hidden, 2 hops
#             job lint   -> lint/run@v3 (moving), image postgres:16 (moving)             visible
#             job deploy -> ./.github/actions/ship (local) -> base/core@v1 (moving)      hidden, own file
#   lib/base  job test   -> good/setup@<sha>, lint/run@v3, app/web/tool@v2 (moving, hosted in app/web)
#   tool/fetch job release (reads PUBLISH_TOKEN) -> base/core@v1 (moving)
HEAD = "c" * 40
IMAGE = {"kind": "docker", "key": "docker://postgres:16", "name": "postgres", "ref": "16", "pinned": False,
         "step": 0, "line": 30, "raw": "postgres:16", "via": "service"}
LOCAL = {"kind": "local", "key": f"app/web/.github/actions/ship@{HEAD}", "name": "app/web/.github/actions/ship",
         "path": ".github/actions/ship", "reusable": False, "pinned": True, "step": 1, "line": 40,
         "raw": "./.github/actions/ship"}
APP = {"repo": "app/web", "stars": 0, "oid": HEAD, "committed": None, "unreadable": 1, "workflows": [
    {"path": ".github/workflows/ci.yml", "name": "CI", "triggers": ["push"], "jobs": [
        job("build", [use(f"good/setup@{SHA}", True, 1, 12)]),
        job("lint", [use("lint/run@v3", False, 1, 20), IMAGE]),
        job("deploy", [LOCAL], secrets=["DEPLOY_KEY"], token_writes=["contents"]),
    ]}]}
OTHERS = [
    {"repo": "lib/base", "stars": 7, "oid": "e" * 40, "committed": "2026-01-01T00:00:00Z", "workflows": [
        {"path": ".github/workflows/test.yml", "name": "Test", "triggers": ["push"], "jobs": [
            job("test", [use(f"good/setup@{SHA}", True, 1, 9), use("lint/run@v3", False, 2, 11),
                         use("app/web/tool@v2", False, 3, 13)], secrets=["TOKEN"]),
        ]}]},
    {"repo": "tool/fetch", "stars": 5, "oid": "d" * 40, "committed": "2026-01-01T00:00:00Z", "workflows": [
        {"path": ".github/workflows/release.yml", "name": "Release", "triggers": ["push"], "jobs": [
            job("release", [use("base/core@v1", False, 1, 8)], secrets=["PUBLISH_TOKEN"]),
        ]}]},
]
SHIP = {"key": LOCAL["key"], "name": LOCAL["name"], "repo": "app/web", "path": ".github/actions/ship", "ref": HEAD,
        "pinned": True, "local": True, "kind": "action", "resolved": None, "found": True, "runtime": "composite",
        "uses": [use("base/core@v1", False, 1, 5), use("new/thing@v9", False, 2, 6)], "secrets": [], "unresolved": 0}
SHARED = [
    action(f"good/setup@{SHA}", True, "composite", [use("tool/fetch@v1", False, 1, 7)]),
    action("tool/fetch@v1", False, "node"),
    action("lint/run@v3", False, "node"),
    action("base/core@v1", False, "node"),
    {**action("app/web/tool@v2", False, "node"), "path": "tool"},
]
ONLY_APP = [SHIP, action("new/thing@v9", False, "node")]


def snapshot(root, repos, actions):
    snap = root / "fixture"
    snap.mkdir(parents=True)
    with gzip.open(snap / "repos.jsonl.gz", "wt") as fh:
        fh.writelines(json.dumps(r) + "\n" for r in repos)
    with gzip.open(snap / "actions.jsonl.gz", "wt") as fh:
        fh.writelines(json.dumps(a) + "\n" for a in actions)
    (snap / "meta.json").write_text(json.dumps(META))
    return snap


def loaded(root, repos, actions):
    db = relate.connect(":memory:")
    build.run_plan(db, build.plan(snapshot(root, repos, actions)))
    return db


def dump(db):
    """Every node and relationship as plain data, in a fixed order."""
    name = "coalesce(%s.id, %s.name)"
    nodes = [dict(r) for r in db.execute(f"MATCH (n) RETURN labels(n)[0] AS label, {name % ('n', 'n')} AS id, properties(n) AS props")]
    rels = [dict(r) for r in db.execute(
        f"MATCH (a)-[r]->(b) RETURN type(r) AS type, {name % ('a', 'a')} AS src, {name % ('b', 'b')} AS dst, properties(r) AS props")]
    for n in nodes:
        for extra in live.REPO_EXTRA:
            n["props"].pop(extra, None)
    key = lambda row: json.dumps(row, sort_keys=True, default=str)
    return sorted(nodes, key=key), sorted(rels, key=key)


@pytest.fixture()
def both(tmp_path):
    full = loaded(tmp_path / "full", [APP] + OTHERS, SHARED + ONLY_APP)
    grown = loaded(tmp_path / "base", OTHERS, SHARED)
    live.add_repo(grown, json.loads(json.dumps(APP)), json.loads(json.dumps(ONLY_APP)), read_at="2026-11-29T12:00:00Z")
    yield full, grown
    full.close()
    grown.close()


def test_adding_a_repository_gives_the_same_graph_as_building_with_it(both):
    full, grown = both
    full_nodes, full_rels = dump(full)
    grown_nodes, grown_rels = dump(grown)
    assert grown_nodes == full_nodes
    assert grown_rels == full_rels


def test_the_added_repository_answers_the_same_fixed_queries(both):
    full, grown = both
    for db in both:
        scan = cli.scan_data(db, "app/web")
        assert [m["path"] for m in scan["moving"] if m["depth"] > 1] == [
            [f"good/setup@{SHA}", "tool/fetch@v1"], [LOCAL["key"], "base/core@v1"], [LOCAL["key"], "new/thing@v9"]]
    assert cli.scan_data(grown, "app/web") == cli.scan_data(full, "app/web")
    assert cli.scan_data(grown, "lib/base") == cli.scan_data(full, "lib/base")
    assert cli.tag_data(grown, "base/core@v1") == cli.tag_data(full, "base/core@v1")
    assert Q.rows(grown, Q.SUMMARY) == Q.rows(full, Q.SUMMARY)


def test_the_added_repository_is_marked_as_read_live(both):
    _, grown = both
    row = Q.one(grown, "MATCH (r:Repo {name: 'app/web'}) RETURN r.live AS live, r.read_at AS read_at, r.unreadable_files AS unreadable")
    assert row == {"live": True, "read_at": "2026-11-29T12:00:00Z", "unreadable": 1}
    assert Q.one(grown, "MATCH (r:Repo {name: 'lib/base'}) RETURN r.live AS live") == {"live": None}


def test_known_tells_which_versions_the_graph_already_holds(both):
    _, grown = both
    keys = ["lint/run@v3", "nobody/knows@v1", "docker://postgres:16", f"good/setup@{SHA}"]
    assert sorted(live.known(grown, keys)) == sorted(["lint/run@v3", "docker://postgres:16", f"good/setup@{SHA}"])


def test_a_repository_cannot_be_added_twice(both):
    _, grown = both
    with pytest.raises(ValueError, match="already"):
        live.add_repo(grown, json.loads(json.dumps(APP)), [], read_at="2026-11-29T12:00:00Z")


def test_the_page_gets_the_same_statements(tmp_path):
    data = live.for_web()
    assert data["known"] == live.KNOWN.strip() and len(data["load"]) == len(live.LOAD) and len(data["derive"]) == len(live.DERIVE)
    assert all(set(step) == {"rows", "cypher"} for step in data["load"])


def test_a_record_for_a_version_the_graph_already_holds_is_ignored(tmp_path):
    # If the reader ever sent a definition the graph has, its links must not be added twice.
    grown = loaded(tmp_path / "base", OTHERS, SHARED)
    before = Q.one(grown, "MATCH (:Version {id: $id})-[u:USES]->() RETURN count(u) AS n", {"id": f"good/setup@{SHA}"})
    again = {**action(f"good/setup@{SHA}", True, "node", [use("tool/fetch@v1", False, 1, 7), use("other/thing@v1", False, 2, 8)])}
    live.add_repo(grown, json.loads(json.dumps(APP)), json.loads(json.dumps(ONLY_APP + [again])), read_at="2026-11-29T12:00:00Z")
    after = Q.one(grown, "MATCH (v:Version {id: $id})-[u:USES]->() RETURN count(u) AS n, v.runtime AS runtime", {"id": f"good/setup@{SHA}"})
    assert before == {"n": 1} and after == {"n": 1, "runtime": "composite"}
    assert Q.one(grown, "MATCH (v:Version {id: 'other/thing@v1'}) RETURN count(v) AS n") == {"n": 0}
    grown.close()
