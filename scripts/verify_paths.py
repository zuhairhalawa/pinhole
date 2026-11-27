#!/usr/bin/env python3
"""Spot-check random proof paths against GitHub, without using Pinhole's parser.

For each sampled (job, hidden moving reference) pair, take the shortest path from
the graph. For every hop, download the file that should contain it from
raw.githubusercontent.com and check that the exact recorded line holds that
exact reference.

This shows that reported paths exist. It does not measure what the parser misses.

    python scripts/verify_paths.py --samples 400 --seed 1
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
MATCH (j:Job)-[:RUNS_MOVING {in_other_files: true}]->(m:Version)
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
    """The exact recorded line must hold the exact reference: `x/y@v4` does not
    match `x/y@v4.2.2`."""
    if not 1 <= number <= len(lines):
        return False
    return re.search(rf"(?<![\w./@:-]){re.escape(raw)}(?![\w./@:-])", lines[number - 1].replace("docker://", " ")
                     if not raw.startswith("docker://") else lines[number - 1]) is not None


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
    ap.add_argument("--samples", type=int, default=400)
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
