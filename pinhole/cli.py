"""Command line for Pinhole.

  pinhole summary                      headline numbers of the committed store
  pinhole scan OWNER/REPO              moving references a repo runs, with proof paths
  pinhole scan --path .                the same for a folder on disk (use --fail-on-moving in CI)
  pinhole check OWNER/ACTION@REF       what one reference brings with it
  pinhole takeover OWNER/ACTION        who is reached if this action's tags are moved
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


def open_store(path: Path):
    if not path.exists():
        sys.exit(f"Store not found: {path}\nRun `pinhole build` first.")
    return relate.connect(str(path), read_only=True)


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
        f"Repositories that call at least one action:    {s['repos']}",
        f"`uses:` lines in their workflow files:          {s['uses']}",
        f"  written with a moving tag or branch:          {s['moving_uses']} ({pct(s['moving_uses'], s['uses'])})",
        "",
        f"A. Repositories whose workflow files pin every reference: {s['workflows_pinned_repos']}",
        f"   that still run a moving reference deeper:              {s['workflows_pinned_but_exposed_repos']} "
        f"({pct(s['workflows_pinned_but_exposed_repos'], s['workflows_pinned_repos'])})",
        "",
        f"B. Repositories that pin everything in their own files:   {s['all_own_files_pinned_repos']}",
        f"   (workflow files and their own local actions)",
        f"   that still run a moving reference inside someone",
        f"   else's pinned action:                                  {s['all_own_files_pinned_but_exposed_repos']} "
        f"({pct(s['all_own_files_pinned_but_exposed_repos'], s['all_own_files_pinned_repos'])})"
        f"   <- a check of their own files reports 0",
        f"      through a moving action tag: {k['through_an_action_tag']}, through a moving container image tag: "
        f"{k['through_a_container_image_tag']}, both: {k['through_both']}",
        f"      moving code controlled by a different owner: {o['controlled_by_another_owner']}"
        f"; by one that is also not GitHub itself: {o['controlled_by_another_owner_not_github']}",
        "",
        f"Jobs whose own `uses:` lines are all pinned:              {j['pinned_jobs']}",
        f"   that still run a moving reference deeper:              {j['pinned_but_exposed_jobs']} "
        f"({pct(j['pinned_but_exposed_jobs'], j['pinned_jobs'])})",
        f"   inside someone else's action:                          {j['pinned_but_exposed_third_party_jobs']}",
        f"   and the job can read a secret or write with its token: {j['pinned_but_exposed_third_party_privileged_jobs']}",
        "",
        f"(job, moving reference) links a flat check sees (1 hop):  {f['seen_by_flat_check']}",
        f"links only the graph sees (2 or more hops):               {f['seen_only_by_graph']}"
        f"   ({f['inside_third_party_actions']} inside someone else's action; deepest: {f['deepest']} hops)",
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
        f"  {info['uses']} `uses:` lines, {info['direct_moving']} written with a moving reference, "
        f"{info['deep_moving']} moving references reached only through another action.",
        "",
    ]
    if not d["moving"]:
        lines.append("No moving reference found at any depth.")
    if deep:
        lines.append("HIDDEN: moving references you do not see in your own workflow files")
        for m in deep:
            flag = "  [job can read secrets or write]" if m["privileged"] else ""
            flag += "" if m["third_party"] else "  [inside this repository's own action]"
            lines.append(f"  {m['workflow']}:{m['line']}  job `{m['job']}`{flag}")
            lines.append("      " + "  ->  ".join(short(p) for p in m["path"]) + f"   ({m['depth']} hops)")
        lines.append("")
    if d["fix_upstream"]:
        lines.append("Fix needs the action's maintainer (the moving reference is inside their action):")
        lines.append(table([{**u, "inside": short(u["inside"])} for u in d["fix_upstream"]]))
        lines.append("")
    if d["fix_yourself"] and not args.deep_only:
        lines.append("Fix yourself: replace the reference with the commit the tag pointed to in this snapshot:")
        lines.append(table(d["fix_yourself"], ["workflow", "line", "now_written", "pin_to"]))
    emit(args, d, "\n".join(lines))
    if args.fail_on_moving and d["moving"]:
        sys.exit(1)


def check_data(db, uses: str) -> dict[str, Any]:
    got = Q.rows(db, Q.BRINGS, {"uses": uses})
    if not got:
        return {"uses": uses, "known": False}
    first = got[0]
    return {"uses": first["uses"], "known": True, "pinned": first["pinned"], "runtime": first["runtime"],
            "definition_found": first["definition_found"],
            "brings_moving": [{"moving": r["moving"], "hops": r["hops"], "path": r["path"]}
                              for r in got if r["moving"]]}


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
    else:
        lines.append("It brings no moving reference with it.")
    emit(args, d, "\n".join(lines))


def takeover_data(db, action: str, limit: int = 15) -> dict[str, Any]:
    info = Q.one(db, Q.ACTION, {"action": action})
    if not info:
        return {"error": f"{action} is not in this snapshot"}
    cascade = Q.rows(db, Q.CASCADE, {"action": action, "limit": limit})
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
        f"  {w['privileged_jobs']} of those jobs can read a secret or write with the token.",
        f"  {w['jobs_reached_only_through_another_action']} jobs reach it only through another action "
        f"(their own workflow file does not name it).",
        "",
        table(d["wave_1_repos"]),
    ]
    if d["later_waves"]:
        lines += ["", "Later waves: actions whose own repository runs it in a privileged job.",
                  "If that job's access allows a release, their users are reached too."]
        for c in d["later_waves"]:
            lines.append(f"  wave {c['wave']}: {'  ->  '.join(c['chain'])}"
                         f"   then {c['downstream_repos']} more repositories ({c['downstream_jobs']} jobs)")
            for p in c["proof"][:1]:
                lines.append(f"      proof: {p['repo']} {p['workflow']} job `{p['job']}` "
                             f"(token {p['token']}, secrets: {', '.join(p['secrets']) or 'none'})")
                lines.append("             " + "  ->  ".join(short(x) for x in p["path"]))
    emit(args, d, "\n".join(lines))


def cmd_hubs(args) -> None:
    db = open_store(args.store)
    d = {
        "hidden_hubs": Q.rows(db, Q.HIDDEN_HUBS, {"limit": args.limit}),
        "most_trusted_moving_actions": Q.rows(db, Q.MOST_TRUSTED, {"limit": args.limit}),
        "publishers": Q.rows(db, Q.PUBLISHERS, {"limit": args.limit}),
    }
    text = "\n".join([
        "Moving references inside other actions (one upstream pin removes that hidden path for the repos counted):",
        table(d["hidden_hubs"]), "",
        "Actions most often run by a moving reference, at any depth:",
        table(d["most_trusted_moving_actions"]), "",
        "Publishers whose tags the most repositories follow:",
        table(d["publishers"]),
    ])
    emit(args, d, text)


def latest_snapshot() -> Path:
    return sorted(p for p in SNAPSHOTS.iterdir() if p.is_dir())[-1]


def cmd_backtest(args) -> None:
    from . import backtest, build
    snap = SNAPSHOTS / "2025-03-10"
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
                  f"({w['jobs']} jobs, {w['privileged_jobs']} with secrets or a write token).",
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
    snap = SNAPSHOTS / args.snapshot if args.snapshot else latest_snapshot()
    build.build(snap, args.store)


def cmd_collect(args) -> None:
    from . import collect
    collect.collect(args.name, args.repos, args.as_of, args.extra or [], SNAPSHOTS,
                    SNAPSHOTS / args.repos_from if args.repos_from else None)


def cmd_export_web(args) -> None:
    """Write web/data/graph.json.gz and web/queries.json for the browser demo."""
    from . import build
    snap = SNAPSHOTS / args.snapshot if args.snapshot else latest_snapshot()
    web = ROOT / "web"
    size = build.export_web(snap, web / "data" / "graph.json.gz", args.max_repos)
    named = {k: v.strip() for k, v in vars(Q).items() if k.isupper() and isinstance(v, str)}
    (web / "queries.json").write_text(json.dumps(named, indent=1) + "\n")
    print(f"wrote web/data/graph.json.gz ({size / 1e6:.1f} MB) and web/queries.json ({len(named)} queries)", file=sys.stderr)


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
