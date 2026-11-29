"""Compare the Python reader and the browser reader on many real files.

    python scripts/compare_readers.py data/cache/api-now [more folders...]

Each folder holds either YAML files, or the saved GitHub answers that
`pinhole collect` keeps in its cache (*.json.gz). Every text is read by
pinhole/parse.py and by web/live/parse.js (with Node.js), as a workflow and as
an action, and the two results must be equal. Prints every text that differs.
"""
from __future__ import annotations

import gzip
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pinhole import parse  # noqa: E402


def texts_in(folder: Path) -> set[str]:
    found: set[str] = set()
    for path in sorted(folder.rglob("*")):
        if path.suffix in (".yml", ".yaml"):
            found.add(path.read_text(encoding="utf-8", errors="replace"))
        elif path.name.endswith(".json.gz"):
            todo = [json.loads(gzip.decompress(path.read_bytes()))]
            while todo:
                cur = todo.pop()
                if isinstance(cur, dict):
                    if isinstance(cur.get("text"), str):
                        found.add(cur["text"])
                    todo.extend(cur.values())
                elif isinstance(cur, list):
                    todo.extend(cur)
    return found


def main() -> int:
    node = shutil.which("node")
    if not node:
        sys.exit("Node.js is needed to run the browser reader.")
    texts = sorted(set().union(*(texts_in(Path(p)) for p in sys.argv[1:])))
    print(f"{len(texts)} different texts", file=sys.stderr)
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "texts.json"
        src.write_text(json.dumps(texts), encoding="utf-8")
        done = subprocess.run([node, "--stack-size=4000", str(ROOT / "tests" / "parse_facts.mjs"), str(src)],
                              capture_output=True, text=True)
    if done.returncode:
        sys.exit(done.stderr[-3000:])
    browser = json.loads(done.stdout)
    different = readable = 0
    for text, theirs in zip(texts, browser):
        ours = json.loads(json.dumps({"wf": parse.parse_workflow(text), "act": parse.parse_action(text)}))
        readable += bool(ours["wf"] or ours["act"])
        if ours != theirs:
            different += 1
            if different <= 15:
                print("=" * 70, "\nPYTHON :", json.dumps(ours)[:900], "\nBROWSER:", json.dumps(theirs)[:900],
                      "\nTEXT   :", repr(text[:300]))
    print(f"{len(texts)} texts, {readable} readable as a workflow or an action, {different} read differently")
    return 1 if different else 0


if __name__ == "__main__":
    sys.exit(main())
