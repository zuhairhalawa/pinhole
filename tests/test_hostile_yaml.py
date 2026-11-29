"""Workflow files are written by strangers. A hostile file must not run code,
hang the reader or crash it. These are the known ways to attack a YAML reader."""
import subprocess
import sys
import textwrap
from pathlib import Path

from pinhole import parse

ROOT = Path(__file__).resolve().parents[1]


def alias_bomb(levels: int) -> str:
    """"Billion laughs": every level holds the level before it twice."""
    lines = ["x0: &x0 ['${{ secrets.DEEP }}']"]
    for i in range(1, levels + 1):
        lines.append(f"x{i}: &x{i} [*x{i - 1}, *x{i - 1}]")
    return "\n".join(lines) + textwrap.dedent(f"""
        jobs:
          build:
            env:
              bomb: *x{levels}
            steps:
              - uses: actions/checkout@v4
        """)


def test_alias_bomb_is_read_in_normal_time():
    # 2**40 visits if every alias is walked again; it must be done in seconds.
    code = ("import sys, json; from pinhole import parse; "
            "print(json.dumps(parse.parse_workflow(sys.stdin.read())))")
    done = subprocess.run([sys.executable, "-c", code], input=alias_bomb(40), capture_output=True,
                          text=True, timeout=20, cwd=ROOT)
    assert done.returncode == 0, done.stderr[-400:]
    assert '"secrets": ["DEEP"]' in done.stdout
    assert '"key": "actions/checkout@v4"' in done.stdout


def test_a_list_that_holds_itself_does_not_crash():
    text = textwrap.dedent("""
        jobs:
          build:
            env:
              loop: &loop [*loop, '${{ secrets.INSIDE }}']
            steps:
              - uses: actions/checkout@v4
        """)
    wf = parse.parse_workflow(text)
    assert wf is not None
    assert wf["jobs"][0]["secrets"] == ["INSIDE"]
    assert wf["jobs"][0]["uses"][0]["key"] == "actions/checkout@v4"


def test_a_mapping_that_holds_itself_is_unreadable_not_a_crash():
    assert parse.parse_workflow("jobs: &j\n  build: *j\n") is None


def test_very_deep_nesting_is_unreadable_not_a_crash():
    assert parse.parse_workflow("jobs: " + "[" * 50_000 + "]" * 50_000) is None
    assert parse.parse_action("runs: " + "{a: " * 50_000 + "1" + "}" * 50_000) is None


def test_python_tags_never_run_code(tmp_path):
    marker = tmp_path / "ran"
    text = f"jobs: !!python/object/apply:os.system ['touch {marker}']\n"
    assert parse.parse_workflow(text) is None
    assert parse.parse_action("runs: !!python/object/new:os.system ['true']\n") is None
    assert not marker.exists()


def test_user_keys_named_like_the_line_markers_are_ignored():
    text = textwrap.dedent("""
        jobs:
          build:
            __line__: 99
            __lines__: nonsense
            steps:
              - uses: actions/checkout@v4
        """)
    job = parse.parse_workflow(text)["jobs"][0]
    assert job["line"] == 4 and job["uses"][0]["line"] == 7
    assert job["secrets"] == []
