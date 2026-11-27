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
.venv/bin/pinhole takeover actions/cache --limit 3
.venv/bin/pinhole hubs --limit 3
.venv/bin/pinhole --json summary > "$tmp/committed.json"
.venv/bin/pinhole --store "$tmp/rebuilt" build
.venv/bin/pinhole --store "$tmp/rebuilt" --json summary > "$tmp/rebuilt.json"
diff "$tmp/committed.json" "$tmp/rebuilt.json"
echo "rebuilt store gives the same numbers"
left=$(git status --porcelain)
[ -z "$left" ] || { echo "the run changed files:"; echo "$left"; exit 1; }
echo "FRESH CLONE TEST PASSED"
