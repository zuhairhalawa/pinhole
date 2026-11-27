#!/usr/bin/env python3
"""Check random proof paths against GitHub, without using Pinhole's parser.

For each sampled (job, hidden moving reference) pair, take the shortest path from
the graph. For every hop, download the file that should contain it from
raw.githubusercontent.com and check that the recorded line really holds that
`uses:` (or `image:`) text.

    python scripts/verify_paths.py --samples 100 --seed 1
"""
import argparse
import random
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

import relate

from pinhole import cli

PATHS = """
MATCH (j:Job)-[:RUNS_MOVING {third_party: true}]->(m:Version)
RETURN j.id AS job, m.id AS moving ORDER BY job, moving
"""

PROOF = """
MATCH p = SHORTEST 1 (j:Job {id: $job})-[:USES]->+(m:Version {id: $moving})
MATCH (r:Repo)-[:HAS_WORKFLOW]->(w:Workflow)-[:HAS_JOB]->(j)
RETURN r.name AS repo, r.commit AS commit, w.path AS workflow,
       [n IN nodes(p)[1..] | {name: n.name, ref: n.ref, kind: n.kind, local: n.local}] AS versions,
       [e IN relationships(p) | {line: e.line, raw: e.raw}] AS hops
"""

_cache: dict[str, list[str] | None] = {}


def fetch(repo: str, ref: str, path: str):
    url = f"https://raw.githubusercontent.com/{repo}/{urllib.parse.quote(ref)}/{urllib.parse.quote(path)}"
    if url not in _cache:
        try:
            with urllib.request.urlopen(url, timeout=30) as resp:
                _cache[url] = resp.read().decode("utf-8", "replace").split("\n")
        except urllib.error.HTTPError as err:
            if err.code != 404:
                raise
            _cache[url] = None
    return _cache[url]


def files_of(version):
    """Where the text of one action or reusable workflow can live."""
    parts = version["name"].split("/")
    repo, sub = "/".join(parts[:2]), "/".join(parts[2:])
    if version["kind"] == "reusable":
        return repo, [sub]
    base = f"{sub}/" if sub else ""
    return repo, [base + "action.yml", base + "action.yaml"]


def line_has(lines, number, raw) -> bool:
    # `line` is where the step or job mapping starts; the text is at or just below it.
    block = lines[max(number - 1, 0): number + 60]
    if any(raw in line for line in block):
        return True
    # YAML aliases: `uses: *name` repeats the value defined as `&name value`.
    anchors = {m.group(1) for line in lines if raw in line for m in re.finditer(r"&([\w-]+)", line)}
    return any(re.search(rf"\*{re.escape(a)}(?![\w-])", line) for a in anchors for line in block)


def check(proof) -> list[str]:
    problems = []
    parent = None
    for hop, version in zip(proof["hops"], proof["versions"]):
        if parent is None:
            lines = fetch(proof["repo"], proof["commit"], proof["workflow"])
            where = f"{proof['repo']}@{proof['commit'][:7]}:{proof['workflow']}"
        else:
            repo, candidates = files_of(parent)
            ref = parent["ref"]
            lines, where = None, f"{repo}@{ref}"
            for path in candidates:
                lines = fetch(repo, ref, path)
                if lines is not None:
                    where += f":{path}"
                    break
        if lines is None:
            problems.append(f"file not found: {where}")
        elif not line_has(lines, hop["line"], hop["raw"]):
            problems.append(f"{where}:{hop['line']} does not contain {hop['raw']}")
        parent = version
    return problems


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--samples", type=int, default=100)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--store", default=str(cli.DEFAULT_STORE))
    args = ap.parse_args()
    db = relate.connect(args.store, read_only=True)
    pairs = [dict(r) for r in db.execute(PATHS)]
    sample = random.Random(args.seed).sample(pairs, min(args.samples, len(pairs)))
    ok, hops, bad = 0, 0, []
    for pair in sample:
        proof = dict(next(iter(db.execute(PROOF, pair))))
        problems = check(proof)
        hops += len(proof["hops"])
        if problems:
            bad.append((pair, problems))
        else:
            ok += 1
    print(f"{ok} of {len(sample)} sampled paths confirmed against GitHub ({hops} hops checked, "
          f"sampled from {len(pairs)} paths, seed {args.seed})")
    for pair, problems in bad:
        print(" FAILED", pair["job"], "->", pair["moving"])
        for p in problems:
            print("   ", p)
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
