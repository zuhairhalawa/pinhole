"""Command line for Pinhole.

  pinhole summary                      headline numbers of the committed store
  pinhole scan OWNER/REPO              moving references a repo runs, with proof paths
  pinhole scan --path .                the same for a folder on disk (use --fail-on-moving in CI)
  pinhole check OWNER/ACTION@REF       what one reference brings with it
  pinhole takeover OWNER/ACTION        who is reached if this action's tags are moved
  pinhole tag OWNER/ACTION@REF         who runs one exact tag, and the file lines that name it
  pinhole hubs                         nested moving references that reach the most repos
  pinhole backtest                     replay the March 2025 tj-actions incident (offline)
  pinhole build                        rebuild the store from the snapshot (offline)
  pinhole collect                      take a new snapshot (needs a GitHub token)
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

import relate

from . import queries as Q

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_STORE = ROOT / "data" / "pinhole"
SNAPSHOTS = ROOT / "data" / "snapshot"


def pct(part: int, whole: int) -> str:
    return f"{100 * part / whole:.1f}%" if whole else "n/a"


def table(rows: list[dict[str, Any]], columns: list[str] | None = None) -> str:
    if not rows:
        return "  (none)"
    columns = columns or list(rows[0])
    cells = [[_cell(r.get(c)) for c in columns] for r in rows]
    widths = [max(len(c), *(len(row[i]) for row in cells)) for i, c in enumerate(columns)]
    lines = ["  " + "  ".join(c.ljust(w) for c, w in zip(columns, widths)),
             "  " + "  ".join("-" * w for w in widths)]
    lines += ["  " + "  ".join(v.ljust(w) for v, w in zip(row, widths)) for row in cells]
    return "\n".join(lines)


def _cell(v: Any) -> str:
    if v is None:
        return "-"
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, list):
        return " -> ".join(str(x) for x in v) if v and "@" in str(v[0]) or (v and "/" in str(v[0])) else ", ".join(str(x) for x in v)
    return str(v)


def short(ref_id: str) -> str:
    """Shorten a 40-character commit in owner/repo@sha for display."""
    if "@" in ref_id:
        name, ref = ref_id.rsplit("@", 1)
        if len(ref) == 40 and all(c in "0123456789abcdef" for c in ref):
            return f"{name}@{ref[:7]}"
    return ref_id


NOT_IN_THIS_COPY = (
    "This command reads the snapshot that is kept in Pinhole's repository, and this copy of Pinhole was installed\n"
    "without it. Clone https://github.com/zuhairhalawa/pinhole and run the command there, or pass --store with a\n"
    "store you built. `pinhole scan --path FOLDER` and `pinhole scan OWNER/REPO` need no snapshot."
)


def open_store(path: Path):
    if not path.exists():
        if path == DEFAULT_STORE and not SNAPSHOTS.is_dir():
            sys.exit(NOT_IN_THIS_COPY)
        sys.exit(f"Store not found: {path}\nRun `pinhole build` first.")
    return relate.connect(str(path), read_only=True)


def snapshot_dir(name: str | None = None) -> Path:
    """The folder of one snapshot, or of the newest one. Stops with a clear message if there is none."""
    if not SNAPSHOTS.is_dir():
        sys.exit(NOT_IN_THIS_COPY)
    if name:
        snap = SNAPSHOTS / name
        if not snap.is_dir():
            sys.exit(f"Snapshot not found: {snap}")
        return snap
    found = sorted(p for p in SNAPSHOTS.iterdir() if p.is_dir())
    if not found:
        sys.exit(f"No snapshot in {SNAPSHOTS}. Take one with `pinhole collect --name YYYY-MM-DD`.")
    return found[-1]


def emit(args, data: Any, text: str) -> None:
    print(json.dumps(data, indent=2, default=str) if args.json else text)


# ---------------------------------------------------------------- commands

def summary_data(db) -> dict[str, Any]:
    s = Q.one(db, Q.SUMMARY) or {}
    j = Q.one(db, Q.JOB_SUMMARY) or {}
    f = Q.one(db, Q.FLAT_VS_GRAPH) or {}
    snap = Q.one(db, Q.SNAPSHOT) or {}
    return {"snapshot": snap, "repos": s, "jobs": j, "flat_vs_graph": f,
            "exposed_by_kind": Q.one(db, Q.EXPOSED_BY_KIND) or {},
            "exposed_by_owner": Q.one(db, Q.EXPOSED_BY_OWNER) or {},
            "counts": Q.rows(db, Q.COUNTS)}


def cmd_summary(args) -> None:
    db = open_store(args.store)
    d = summary_data(db)
    s, j, f, k = d["repos"], d["jobs"], d["flat_vs_graph"], d["exposed_by_kind"]
    o = d["exposed_by_owner"]
    lines = [
        f"Snapshot {d['snapshot'].get('name')} (files as of {d['snapshot'].get('as_of')})",
        "",
        f"Repositories that call an action or run a job container: {s['repos']}",
        f"References in their workflow files:                      {s['uses']}",
        f"  written with a moving tag or branch:                   {s['moving_uses']} "
        f"({pct(s['moving_uses'], s['uses'])})",
        "",
        "Repositories that pin every reference in their own files",
        f"(workflow files and their own actions):                  {s['all_own_files_pinned_repos']}",
        "  ...that still run a moving reference named in another",
        f"  repository's action or reusable workflow:              {s['all_own_files_pinned_but_exposed_repos']} "
        f"({pct(s['all_own_files_pinned_but_exposed_repos'], s['all_own_files_pinned_repos'])})"
        "   <- a check of their own files reports 0",
        f"      through a moving action tag: {k['through_an_action_tag']}, through a moving container image tag: "
        f"{k['through_a_container_image_tag']}, both: {k['through_both']}",
        f"      moving code controlled by a different owner: {o['controlled_by_another_owner']}"
        f"; by one that is also not GitHub itself: {o['controlled_by_another_owner_not_github']}",
        "",
        f"Jobs whose repository gives them only pinned references:  {j['pinned_jobs']}",
        f"  that still run a moving reference from another repository's file: {j['pinned_but_exposed_jobs']} "
        f"({pct(j['pinned_but_exposed_jobs'], j['pinned_jobs'])})",
        f"  and can read a secret or has a declared write token:    {j['pinned_but_exposed_privileged_jobs']}",
        "",
        f"(job, moving reference) links in the workflow files:      {f['in_the_workflow_file']}",
        f"links found only deeper (2 or more hops):                 {f['deeper']}   deepest: {f['deepest']} hops",
        f"  of those, named only in other repositories' files:      {f['only_in_other_repositories']}",
    ]
    emit(args, d, "\n".join(lines))


def _ensure_repo(args, repo: str):
    """Open the store; if the repo is not in it, read it live into a temporary store."""
    if args.store.exists():
        db = open_store(args.store)
        if Q.one(db, Q.REPO, {"repo": repo}) and not args.live:
            return db, False
        db.close()
    from . import build, collect
    tmp = Path(tempfile.mkdtemp(prefix="pinhole-"))
    print(f"{repo} is not in the committed store. Reading it from GitHub now...", file=sys.stderr)
    snap = collect.collect("live", 0, None, [repo], tmp)
    if not (snap / "repos.jsonl.gz").exists():
        sys.exit("Could not read that repository.")
    build.build(snap, tmp / "live.rl", quiet=True)
    return relate.connect(str(tmp / "live.rl"), read_only=True), True


def _local_store(path: Path):
    """Read the workflow files of a folder on disk into a temporary store."""
    from . import build, collect
    tmp = Path(tempfile.mkdtemp(prefix="pinhole-"))
    snap = collect.collect("local", 0, None, [], tmp, local_root=path)
    build.build(snap, tmp / "local.rl", quiet=True)
    db = relate.connect(str(tmp / "local.rl"), read_only=True)
    name = Q.one(db, "MATCH (r:Repo {commit: 'WORKDIR'}) RETURN r.name AS name")
    if not name:
        sys.exit(f"No workflow files found under {path}/.github/workflows")
    return db, name["name"]


def scan_data(db, repo: str, min_depth: int = 1) -> dict[str, Any]:
    info = Q.one(db, Q.REPO, {"repo": repo})
    if not info:
        return {"error": f"{repo} not found (or it has no workflow files)"}
    return {
        "repo": info,
        "moving": Q.rows(db, Q.SCAN, {"repo": repo, "min_depth": min_depth}),
        "fix_yourself": Q.rows(db, Q.FIXES, {"repo": repo}),
        "fix_upstream": Q.rows(db, Q.UPSTREAM, {"repo": repo}),
        "unread": Q.rows(db, Q.SCAN_UNREAD, {"repo": repo}) + Q.rows(db, Q.JOB_UNREAD, {"repo": repo}),
    }


def cmd_scan(args) -> None:
    if args.path:
        db, args.repo = _local_store(args.path)
        live = True
    elif args.repo:
        db, live = _ensure_repo(args, args.repo)
    else:
        sys.exit("Give OWNER/REPO or --path FOLDER.")
    d = scan_data(db, args.repo, 2 if args.deep_only else 1)
    if "error" in d:
        sys.exit(d["error"])
    info = d["repo"]
    deep = [m for m in d["moving"] if m["depth"] > 1]
    lines = [
        f"{info['repo']} at commit {str(info['commit'])[:7]}" + ("  (read live)" if live else ""),
        f"  {info['uses']} references in workflow files, {info['direct_moving']} of them moving. "
        f"Deeper moving references: {info['own_deep']} named in this repository's files, "
        f"{info['other_deep']} only in other repositories' files.",
        "",
    ]
    if not d["moving"]:
        lines.append("No moving reference found." if d["unread"] else "No moving reference found at any depth.")
    if deep:
        lines.append("DEEPER: moving references that are not written in your workflow files")
        for m in deep:
            flag = "  [job can read secrets or write]" if m["privileged"] else ""
            flag += "  [named in this repository's own files]" if m["in_own_files"] else ""
            lines.append(f"  {m['workflow']}:{m['line']}  job `{m['job']}`{flag}")
            lines.append("      " + "  ->  ".join(short(p) for p in m["path"]) + f"   ({m['depth']} hops)")
        lines.append("")
    if d["fix_upstream"]:
        lines.append("Fix needs another repository's maintainer (the moving reference is named in their file):")
        lines.append(table([{**u, "inside": short(u["inside"])} for u in d["fix_upstream"]]))
        lines.append("")
    if d["fix_yourself"] and not args.deep_only:
        lines.append("Fix yourself: pin to the commit the tag pointed to in this snapshot (images: pin by digest):")
        lines.append(table(d["fix_yourself"], ["file", "line", "now_written", "pin_to"]))
    if d["unread"]:
        lines += ["", f"INCOMPLETE: {len(d['unread'])} item(s) could not be read, so there may be more:",
                  table([{**u, "reference": short(u["reference"])} for u in d["unread"][:10]])]
        if len(d["unread"]) > 10:
            lines.append(f"  ...and {len(d['unread']) - 10} more (use --json to see all)")
    emit(args, d, "\n".join(lines))
    if args.fail_on_moving and d["moving"]:
        sys.exit(1)


def check_data(db, uses: str) -> dict[str, Any]:
    got = Q.rows(db, Q.BRINGS, {"uses": uses})
    if not got:
        return {"uses": uses, "known": False}
    first = got[0]
    unread = Q.rows(db, Q.BRINGS_UNREAD, {"uses": uses})
    return {"uses": first["uses"], "known": True, "pinned": first["pinned"], "runtime": first["runtime"],
            "definition_found": first["definition_found"],
            "brings_moving": [{"moving": r["moving"], "hops": r["hops"], "path": r["path"]}
                              for r in got if r["moving"]],
            "complete": not unread, "unread": unread}


def cmd_check(args) -> None:
    db = open_store(args.store)
    d = check_data(db, args.uses)
    if not d["known"]:
        emit(args, d, f"{args.uses} is not in this snapshot. Run `pinhole scan` on a repo that uses it.")
        return
    lines = [f"{d['uses']}: " + ("pinned to a commit" if d["pinned"] else "MOVING reference (tag or branch)")
             + f", runtime {d['runtime']}"]
    if d["brings_moving"]:
        lines.append(f"It brings {len(d['brings_moving'])} moving reference(s) with it:")
        for b in d["brings_moving"]:
            lines.append("  " + "  ->  ".join(short(p) for p in b["path"]))
    elif d["complete"]:
        lines.append("It brings no moving reference with it.")
    if not d["complete"]:
        lines.append(f"INCOMPLETE: {len(d['unread'])} reference(s) could not be fully read, so there may be "
                     "moving references that are not shown:")
        lines += [f"  {short(u['reference'])}  ({u['why']})" for u in d["unread"][:10]]
    emit(args, d, "\n".join(lines))


def takeover_data(db, action: str, limit: int = 15) -> dict[str, Any]:
    info = Q.one(db, Q.ACTION, {"action": action})
    if not info:
        return {"error": f"{action} is not in this snapshot"}
    first = (Q.one(db, Q.WAVE_ONE_NAMES, {"action": action}) or {}).get("names") or []
    cascade = Q.rows(db, Q.CASCADE, {"action": action, "limit": limit, "first_wave": first})
    for c in cascade:
        chain = c["chain"]
        c["proof"] = Q.rows(db, Q.REACH_PROOF, {"a": chain[-2], "b": chain[-1], "limit": 2})
    return {
        "action": info,
        "wave_1": Q.one(db, Q.TAKEOVER_DIRECT, {"action": action}),
        "wave_1_repos": Q.rows(db, Q.TAKEOVER_REPOS, {"action": action, "limit": limit}),
        "later_waves": cascade,
    }


def cmd_takeover(args) -> None:
    db = open_store(args.store)
    d = takeover_data(db, args.action, args.limit)
    if "error" in d:
        sys.exit(d["error"])
    a, w = d["action"], d["wave_1"]
    lines = [
        f"If the tags of {a['action']} (publisher {a['publisher']}) were moved to other code:",
        "",
        f"Wave 1: {w['repos']} repositories, {w['jobs']} jobs run a moving reference to it.",
        f"  {w['privileged_jobs']} of those jobs can read a secret or have a declared write token.",
        f"  {w['jobs_reached_only_through_another_action']} jobs reach a moving reference to it only "
        f"through another action.",
        "",
        table(d["wave_1_repos"]),
    ]
    if d["later_waves"]:
        lines += ["", "Later waves: actions whose own repository runs it in a privileged job.",
                  "If that job's access allows a release, their users are reached too. "
                  "(Whether it does is not checked.)"]
        for c in d["later_waves"]:
            lines.append(f"  wave {c['wave']}: {'  ->  '.join(c['chain'])}"
                         f"   then {c['downstream_repos']} repositories not in wave 1 ({c['downstream_jobs']} jobs)")
            for p in c["proof"][:1]:
                lines.append(f"      proof: {p['repo']} {p['workflow']} job `{p['job']}` "
                             f"(token {p['token']}, secrets: {', '.join(p['secrets']) or 'none'})")
                lines.append("             " + "  ->  ".join(short(x) for x in p["path"]))
    else:
        lines += ["", "Later waves: no repository outside wave 1 was found through a release of another action."]
    emit(args, d, "\n".join(lines))


def count(n: int, one: str, many: str | None = None) -> str:
    return f"{n:,} {one if n == 1 else many or one + 's'}"


def tag_data(db, uses: str, limit: int = 15) -> dict[str, Any]:
    tag = Q.one(db, Q.TAG, {"uses": uses})
    if not tag:
        return {"error": f"{uses} is not in this snapshot"}
    out: dict[str, Any] = {"tag": tag, "written_inside": [], "written_in_workflows": []}
    if tag["pinned"]:
        return out
    key = tag["uses"]
    for place in Q.rows(db, Q.TAG_INSIDE, {"uses": key, "limit": limit}):
        place["reached"] = Q.rows(db, Q.TAG_INSIDE_REPOS, {"uses": key, "inside": place["inside"], "limit": limit})
        out["written_inside"].append(place)
    out["written_in_workflows"] = Q.rows(db, Q.TAG_DIRECT_REPOS, {"uses": key, "limit": limit})
    return out


def cmd_tag(args) -> None:
    db = open_store(args.store)
    d = tag_data(db, args.uses, args.limit)
    if "error" in d:
        sys.exit(d["error"])
    t = d["tag"]
    if t["pinned"]:
        emit(args, d, f"{short(t['uses'])} is pinned. It cannot be moved, so nothing is listed here.\n"
                      f"Run `pinhole check {short(t['uses'])}` to see what it brings with it.")
        return
    repo_word = lambda n: count(n, "repository", "repositories")
    reached = lambda rows: [f"      {r['repo']}  {r['workflow']}:{r['line']}  job `{r['job']}`"
                            + ("  [job can read secrets or write]" if r["privileged_jobs"] else "") for r in rows]
    lines = [
        f"{repo_word(t['repos'])} and {count(t['jobs'], 'job')} run {t['uses']}.",
        f"  {t['privileged_jobs']:,} of those jobs can read a secret or have a declared write token.",
        f"  {t['repos_pinning_own_files']:,} of those repositories pin everything in their own files.",
        f"  {t['repos_naming_it_in_a_workflow']:,} of them name it in a workflow file of their own.",
    ]
    if d["written_inside"]:
        lines += ["", "Written inside other files. One fix on such a line helps every repository behind it:"]
        for place in d["written_inside"]:
            lines.append(f"  {short(place['inside'])}, line {place['line']}: "
                         f"{repo_word(place['repos'])}, {count(place['jobs'], 'job')}")
            lines += reached(place["reached"])
            if place["repos"] > len(place["reached"]):
                lines.append(f"      and {place['repos'] - len(place['reached']):,} more (use --limit)")
    if d["written_in_workflows"]:
        lines += ["", "Named in a workflow file of the repository itself:"] + reached(d["written_in_workflows"])
        more = t["repos_naming_it_in_a_workflow"] - len(d["written_in_workflows"])
        if more > 0:
            lines.append(f"      and {more:,} more (use --limit)")
    emit(args, d, "\n".join(lines))


def cmd_hubs(args) -> None:
    db = open_store(args.store)
    d = {
        "hidden_hubs": Q.rows(db, Q.HIDDEN_HUBS, {"limit": args.limit}),
        "most_trusted_moving_actions": Q.rows(db, Q.MOST_TRUSTED, {"limit": args.limit}),
        "publishers": Q.rows(db, Q.PUBLISHERS, {"limit": args.limit}),
    }
    text = "\n".join([
        "Moving references named in other repositories' actions. If that maintainer pins the line, their next",
        "release no longer has this path. Users get that when they move to the new release.",
        table(d["hidden_hubs"]), "",
        "Actions most often run by a moving reference, at any depth:",
        table(d["most_trusted_moving_actions"]), "",
        "Publishers whose tags the most repositories follow:",
        table(d["publishers"]),
    ])
    emit(args, d, text)


def cmd_backtest(args) -> None:
    from . import backtest, build
    snap = snapshot_dir("2025-03-10")
    store = Path(tempfile.mkdtemp(prefix="pinhole-")) / "2025-03-10.rl"
    build.build(snap, store, quiet=True)
    db = relate.connect(str(store), read_only=True)
    d = backtest.run(db)
    d["passed"] = backtest.passed(d)
    if not d["chain"]:
        emit(args, d, "The chain was NOT found.")
        sys.exit(1)
    w = d["downstream"]
    labels = [
        f"1. {backtest.START} is run by a moving tag in {backtest.MIDDLE}'s own CI",
        f"2. {backtest.MIDDLE} is run by a moving tag in {backtest.TARGET}'s own CI",
        f"3. {backtest.TARGET} is run by a moving tag in {backtest.REPORTED_TARGET}",
    ]
    lines = ["Backtest: workflow files committed before 10 March 2025, that is, before the attack.", "",
             "Graph answer: " + "  ->  ".join(d["chain"]),
             f"{backtest.TARGET}'s own workflow files name {backtest.START} "
             f"{d['start_named_in_target_workflows']} times.", ""]
    for label, link in zip(labels, d["links"]):
        lines.append(label)
        lines.append(f"   {link['repo']} @ {link['commit'][:7]} ({link['committed'][:10]})  "
                     f"{link['workflow']}:{link['line']}  job `{link['job']}`  "
                     f"secrets: {', '.join(link['secrets']) or 'none'}")
        lines.append("   " + "  ->  ".join(short(x) for x in link["path"]))
    lines += ["", f"Repositories in the sample that ran {backtest.TARGET} by a moving tag: {w['repos']} "
                  f"({w['jobs']} jobs, {w['privileged_jobs']} with a secret or a declared write token).",
              f"{w['repos_naming_it_in_a_workflow']} of them name it in a workflow file. The others reach it "
              "through another action, read as that action's tag is today.",
              "",
              "Limits: the repository list is the 2026 popularity list; the five repositories from incident",
              "reports were added by hand; actions referenced by tag are read as the tag is today",
              "(git keeps no tag history). The three links above do not depend on that.",
              "", "PASS" if d["passed"] else "FAIL"]
    emit(args, d, "\n".join(lines))
    if not d["passed"]:
        sys.exit(1)


def cmd_build(args) -> None:
    from . import build
    build.build(snapshot_dir(args.snapshot), args.store)


def cmd_collect(args) -> None:
    from . import collect
    collect.collect(args.name, args.repos, args.as_of, args.extra or [], SNAPSHOTS,
                    SNAPSHOTS / args.repos_from if args.repos_from else None)


def cmd_export_web(args) -> None:
    """Write web/data/graph.json.gz, web/queries.json and web/data/live.json for the browser demo."""
    from . import build
    snap = snapshot_dir(args.snapshot)
    web = ROOT / "web"
    size = build.export_web(snap, web / "data" / "graph.json.gz", args.max_repos)
    named = {k: v.strip() for k, v in vars(Q).items() if k.isupper() and isinstance(v, str)}
    (web / "queries.json").write_text(json.dumps(named, indent=1) + "\n")
    from . import live
    (web / "data" / "live.json").write_text(json.dumps(live.for_web(), indent=1) + "\n")
    print(f"wrote web/data/graph.json.gz ({size / 1e6:.1f} MB), web/queries.json ({len(named)} queries) "
          "and web/data/live.json", file=sys.stderr)


def cmd_query(args) -> None:
    db = open_store(args.store)
    got = Q.rows(db, args.cypher)
    emit(args, got, table(got))


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="pinhole", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--store", type=Path, default=DEFAULT_STORE, help="path to the Relate store (a directory, or a .rl file)")
    ap.add_argument("--json", action="store_true", help="print JSON instead of text")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("summary").set_defaults(fn=cmd_summary)
    p = sub.add_parser("scan"); p.add_argument("repo", nargs="?"); p.add_argument("--deep-only", action="store_true")
    p.add_argument("--path", type=Path, help="scan the workflow files of a folder on disk")
    p.add_argument("--fail-on-moving", action="store_true", help="exit with 1 if any moving reference is found (for CI)")
    p.add_argument("--live", action="store_true", help="read the repo from GitHub even if it is in the store")
    p.set_defaults(fn=cmd_scan)
    p = sub.add_parser("check"); p.add_argument("uses"); p.set_defaults(fn=cmd_check)
    p = sub.add_parser("takeover"); p.add_argument("action"); p.add_argument("--limit", type=int, default=10)
    p.set_defaults(fn=cmd_takeover)
    p = sub.add_parser("tag"); p.add_argument("uses"); p.add_argument("--limit", type=int, default=10)
    p.set_defaults(fn=cmd_tag)
    p = sub.add_parser("hubs"); p.add_argument("--limit", type=int, default=10); p.set_defaults(fn=cmd_hubs)
    sub.add_parser("backtest").set_defaults(fn=cmd_backtest)
    p = sub.add_parser("build"); p.add_argument("--snapshot"); p.set_defaults(fn=cmd_build)
    p = sub.add_parser("collect"); p.add_argument("--name", required=True)
    p.add_argument("--repos", type=int, default=3000); p.add_argument("--as-of")
    p.add_argument("--extra", nargs="*")
    p.add_argument("--repos-from", help="reuse the repository list of this earlier snapshot")
    p.set_defaults(fn=cmd_collect)
    p = sub.add_parser("export-web"); p.add_argument("--snapshot"); p.add_argument("--max-repos", type=int)
    p.set_defaults(fn=cmd_export_web)
    p = sub.add_parser("query"); p.add_argument("cypher"); p.set_defaults(fn=cmd_query)

    args = ap.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
