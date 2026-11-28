#!/bin/sh
# Clone this repository into a temporary folder and follow the README steps there.
set -eu
src=$(cd "$(dirname "$0")/.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
git clone -q "$src" "$tmp/pinhole"
cd "$tmp/pinhole"
"${PYTHON:-python3}" -m venv .venv
.venv/bin/python --version
.venv/bin/pip install -q -e ".[dev,mcp]"
.venv/bin/pytest -q
.venv/bin/pinhole summary
.venv/bin/pinhole backtest
.venv/bin/pinhole scan nodejs/node
.venv/bin/pinhole tag ghcr.io/ossf/scorecard-action:v2.5.0 --limit 3
.venv/bin/pinhole takeover actions/cache --limit 3
.venv/bin/pinhole hubs --limit 3
.venv/bin/pinhole --json summary > "$tmp/committed.json"
.venv/bin/pinhole --store "$tmp/rebuilt" build
.venv/bin/pinhole --store "$tmp/rebuilt" --json summary > "$tmp/rebuilt.json"
diff "$tmp/committed.json" "$tmp/rebuilt.json"
echo "rebuilt store gives the same numbers"
# The page's queries and first screen must be what the code and the snapshot give.
# (The gzip file is not compared byte by byte: zlib versions differ.)
.venv/bin/pinhole export-web
git diff --exit-code -- web/queries.json web/data/first.json
git checkout -q -- web/data/graph.json.gz
echo "page data matches the code"
left=$(git status --porcelain)
[ -z "$left" ] || { echo "the run changed files:"; echo "$left"; exit 1; }
echo "FRESH CLONE TEST PASSED"
