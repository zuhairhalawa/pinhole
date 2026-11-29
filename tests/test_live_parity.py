"""The browser reader (web/live/parse.js) must give the same facts as pinhole/parse.py.

Both are run on the same texts: ordinary files, odd but legal YAML, and hostile
files. Node.js runs the browser code; without Node.js these tests are skipped.
scripts/compare_readers.py does the same comparison on any folder of real files.
"""
import json
import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest

from pinhole import parse
from tests.test_hostile_yaml import alias_bomb
from tests.test_parse import WORKFLOW

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="Node.js is not installed, so the browser reader cannot be run")

JOB = "jobs:\n  build:\n    steps:\n      - uses: actions/checkout@v4\n"

CASES = {
    "ordinary workflow": WORKFLOW,
    "composite action": "runs:\n  using: composite\n  steps:\n    - uses: actions/cache@v4\n    - run: ls\n",
    "node action": "runs:\n  using: node20\n  main: dist/index.js\n",
    "docker action": "runs:\n  using: docker\n  image: docker://ghcr.io/a/b:1\n",
    "docker action with a Dockerfile": "runs:\n  using: Docker\n  image: Dockerfile\n",
    "no runtime": "runs:\n  steps: []\n",
    "runtime is not text": "runs:\n  using: 12\n",
    "runtime is empty": "runs:\n  using:\n",
    "not a workflow": "just: text",
    "a list at the top": "- a\n- b\n",
    "empty text": "",
    "only a comment": "# nothing\n",
    "broken text": "jobs: [unclosed",
    "two documents": "jobs: {}\n---\njobs: {}\n",
    # --- how plain values are typed (YAML 1.1 as PyYAML reads it)
    "names that look like other types": textwrap.dedent("""
        name: 2024
        on: [push, yes, 1.5, null, true]
        jobs:
          1:
            steps: []
          010:
            steps: []
          0x1F:
            steps: []
          1_000:
            steps: []
          1:30:
            steps: []
          3.0:
            steps: []
          1e3:
            steps: []
          .5:
            steps: []
          true:
            steps: []
          ~:
            steps: []
          no:
            steps: []
          2001-12-14:
            steps: []
          "quoted":
            steps: []
        """),
    "float names": "name: 1.50\njobs: {}\n",
    "float names 2": "name: 1e3\njobs: {}\n",
    "float names 3": "name: 12345678901234567890.0\njobs: {}\n",
    "float names 4": "name: 0.00001\njobs: {}\n",
    "float names 5": "name: -.inf\njobs: {}\n",
    "float names 6": "name: .NaN\njobs: {}\n",
    "float names 7": "name: 190:20:30.15\njobs: {}\n",
    "bool name": "name: True\njobs: {}\n",
    "null name": "name: ~\njobs: {}\n",
    "date name": "name: 2001-12-14\njobs: {}\n",
    "an impossible date makes the file unreadable": "name: 2001-02-30\n" + JOB,
    "a date with a time": "name: 2001-12-14t21:59:43.10-05:00\n" + JOB,
    "an equals sign as a value": "x: =\n" + JOB,
    "a merge sign as a value": "x: <<\n" + JOB,
    "images of many types": textwrap.dedent("""
        jobs:
          a:
            container: node:18
            services:
              db:
                image: postgres
              cache: {image: "redis:7@sha256:%s"}
              port: {image: "localhost:5000/tool:2"}
              number: {image: 123}
              octal: {image: 010}
              yes: {image: true}
              zero: {image: 0}
              none: {image: }
              late: {image: "${{ matrix.image }}"}
              prefixed: {image: docker://alpine}
              listed: {image: [a]}
          b:
            container:
              image: ghcr.io/org/img:tag
          c:
            container: 123
          d:
            container: ${{ matrix.c }}
        """) % ("a" * 64),
    "permissions": textwrap.dedent("""
        permissions: read-all
        jobs:
          a: {permissions: write-all, steps: []}
          b: {permissions: {contents: write, issues: read, "id-token": write}, steps: []}
          c: {permissions: {}, steps: []}
          d: {permissions: , steps: []}
          e: {permissions: 5, steps: []}
          f: {steps: []}
        """),
    "secrets": textwrap.dedent("""
        env:
          TOP: ${{ secrets.TOP_LEVEL }}
        jobs:
          a:
            if: secrets.BARE != ''
            env:
              A: ${{ secrets.ONE }} and ${{ secrets['TWO'] }} and ${{ secrets[ "THREE" ] }}
              B: ${{ steps.secrets.NOT_ME }} ${{ x.secrets.NOR_ME }} ${{ secrets.GITHUB_TOKEN }} ${{ secrets.github_token }}
              C: "${{\n secrets.MULTI }}"
            steps:
              - if: ${{ secrets.IN_IF }}
                run: echo ${{ secrets.É_unicode }} ${{ secrets.Zé }}
              - with: {all: "${{ toJSON(secrets) }}"}
          b:
            secrets: inherit
            uses: ./.github/workflows/x.yml
          c:
            steps:
              - run: echo ${{ ToJson( secrets ) }}
        """),
    "uses of many shapes": textwrap.dedent("""
        jobs:
          a:
            uses: Org/Repo/.github/workflows/w.yaml@refs/heads/main
            steps:
              - uses: "  actions/checkout@v4  "
              - uses: a/b/c/d@v1
              - uses: a/b@%s
              - uses: a/b@%s
              - uses: ./
              - uses: .
              - uses: ./local/action/
              - uses: .\\\\windows
              - uses: ./.github/workflows/local.yml
              - uses: docker://alpine
              - uses: docker://ghcr.io/a/b:1.2@sha256:%s
              - uses: docker://localhost:5000/a
              - uses: not a reference
              - uses: a/b
              - uses: 12
              - uses: [a/b@v1]
              - uses: {a: b}
              - uses:
              - uses: a/b@v1 # a comment
              - uses: >-
                  a/b@folded
              - name: no uses here
        """) % ("a" * 40, "A" * 40, "b" * 64),
    # --- line numbers
    "anchors and aliases": textwrap.dedent("""
        x-steps: &steps
          - uses: actions/checkout@v4
          - &cache
            uses: actions/cache@v4
        x-job: &job
          runs-on: ubuntu-latest
          container: &img node:20
          steps: *steps
        jobs:
          one: *job
          two:
            <<: *job
            steps:
              - *cache
              - uses: &u actions/setup-node@v4
              - uses: *u
          three: &three
            steps: *steps
          four:
            <<: [*job, *three]
            container:
              image: *img
        """),
    "merge of something that is not a mapping": "a: &a [1]\njobs:\n  x:\n    <<: *a\n",
    "a mapping that merges itself": "jobs: &j\n  <<: *j\n",
    "the same anchor twice": "a: &x 1\nb: &x 2\n" + JOB,
    "an alias that was never defined": "a: *nope\n" + JOB,
    "values on the next line": "jobs:\n  build:\n    steps:\n      - uses:\n          actions/checkout@v4\n      -\n        uses: 'a/b@v1'\n",
    "windows line ends": WORKFLOW.replace("\n", "\r\n"),
    "a byte order mark": "\ufeff" + JOB,
    "odd line ends inside text": "jobs:\n  build:\n    steps:\n      - run: \"a\u2028b\"\n      - uses: actions/checkout@v4\n",
    "flow style": "jobs: {build: {steps: [{uses: actions/checkout@v4}, {uses: 'a/b@v1'}]}}\n",
    "duplicate keys keep the last": "jobs:\n  a:\n    steps: []\n  a:\n    steps:\n      - uses: actions/checkout@v4\n",
    "a list as a key": "? [a, b]\n: 1\n" + JOB,
    "a key with no value": "jobs:\n  build:\n    steps:\n    needs:\n",
    # --- text that GitHub accepts and a strict reader refuses
    "a tab between words": "jobs:\n  build:\n    if: a\t== b\n    steps:\n      - uses: actions/checkout@v4\t# later\n",
    "a tab as indentation": "jobs:\n\tbuild:\n\t\tsteps: []\n",
    "a tab inside a script": "jobs:\n  build:\n    steps:\n      - run: |\n          make\n          \tindented ${{ secrets.T }}\n",
    "quoted text that goes back to the left": "description: 'first line\nsecond line'\nruns:\n  using: composite\n  steps:\n    - uses: a/b@v1\n",
    "quoted text at the indent of its key": "jobs:\n  build:\n    name: \"one\n    two\"\n    steps:\n      - uses: a/b@v1\n",
    "a bracket that closes to the left": "jobs:\n  build:\n    needs: [\n            a,\n   ]\n    steps:\n      - uses: a/b@v1\n",
    # --- explicit tags
    "a text tag": "jobs:\n  build:\n    container: !!str 123\n    steps: []\n",
    "a number tag": "jobs:\n  build:\n    container: !!int 123\n    steps: []\n",
    "an unknown tag": "jobs:\n  build: !custom\n    steps: []\n",
    "a set tag": "jobs:\n  build: !!set {a, b}\n",
    # --- hostile files
    "python code tag": "jobs: !!python/object/apply:os.system ['true']\n",
    "alias bomb": alias_bomb(40),
    "a list that holds itself": "jobs:\n  build:\n    env:\n      loop: &loop [*loop, '${{ secrets.INSIDE }}']\n    steps:\n      - uses: actions/checkout@v4\n",
    "a mapping that holds itself": "jobs: &j\n  build: *j\n",
    "a mapping inside its own list": "jobs: &j\n  build:\n    steps:\n      - *j\n      - uses: actions/checkout@v4\n",
    "very deep nesting": "jobs: " + "[" * 50_000 + "]" * 50_000,
    "prototype keys": textwrap.dedent("""
        __proto__: {polluted: yes}
        constructor: {prototype: {polluted: yes}}
        jobs:
          __proto__:
            steps:
              - uses: actions/checkout@v4
          constructor:
            steps: []
          toString:
            permissions: {__proto__: write, hasOwnProperty: write}
            steps: []
        """),
    "line marker keys": "jobs:\n  build:\n    __line__: 99\n    __lines__: x\n    steps:\n      - uses: actions/checkout@v4\n",
    "a control character": "jobs:\n  build:\n    steps:\n      - run: \"\x1b[31mred\"\n",
    "a null character": "jobs:\n  build:\x00\n",
}


def browser_facts(texts: list[str]) -> list[dict]:
    done = subprocess.run([NODE, str(ROOT / "tests" / "parse_facts.mjs")], input=json.dumps(texts),
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout)


def python_facts(text: str) -> dict:
    return json.loads(json.dumps({"wf": parse.parse_workflow(text), "act": parse.parse_action(text)}))


@pytest.fixture(scope="module")
def browser():
    names = list(CASES)
    return dict(zip(names, browser_facts([CASES[n] for n in names])))


@pytest.mark.parametrize("name", list(CASES))
def test_both_readers_give_the_same_facts(name, browser):
    assert browser[name] == python_facts(CASES[name])


def test_the_cases_are_not_all_unreadable(browser):
    read = [n for n, facts in browser.items() if facts["wf"] or facts["act"]]
    assert len(read) > len(CASES) * 0.6


def test_a_hostile_key_cannot_change_javascript_objects():
    # The browser reader keeps mappings in a Map. A key called __proto__ stays a string.
    code = ("import { parseWorkflow } from './web/live/parse.js';"
            "const wf = parseWorkflow(process.argv[1]);"
            "console.log(JSON.stringify([({}).polluted === undefined, wf.jobs.map((j) => j.id)]))")
    done = subprocess.run([NODE, "--input-type=module", "-e", code, CASES["prototype keys"]],
                          capture_output=True, text=True, timeout=60, cwd=ROOT)
    assert done.returncode == 0, done.stderr[-800:]
    assert json.loads(done.stdout) == [True, ["__proto__", "constructor", "toString"]]


def test_the_browser_reader_refuses_a_text_that_is_too_long():
    code = ("import { parseWorkflow } from './web/live/parse.js';"
            "import { MAX_TEXT } from './web/live/yamlpy.js';"
            "const ok = 'jobs:\\n  a:\\n    steps: []\\n';"
            "console.log(JSON.stringify([parseWorkflow(ok) !== null, parseWorkflow(ok + '#'.repeat(MAX_TEXT)) === null]))")
    done = subprocess.run([NODE, "--input-type=module", "-e", code], capture_output=True, text=True, timeout=60, cwd=ROOT)
    assert done.returncode == 0, done.stderr[-800:]
    assert json.loads(done.stdout) == [True, True]
