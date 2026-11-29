from pinhole import parse

WORKFLOW = """
name: CI
on:
  push:
  pull_request:
permissions:
  contents: read
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683 # v4
      - uses: acme/setup@v2
      - run: echo ${{ secrets.NPM_TOKEN }}
      - uses: ./.github/actions/local
      - uses: docker://alpine:3.20
  release:
    permissions:
      contents: write
    uses: acme/workflows/.github/workflows/release.yml@main
    secrets: inherit
"""


def test_classify_pinned_and_moving():
    sha = parse.classify_uses("actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683")
    tag = parse.classify_uses("actions/checkout@v4")
    assert sha["pinned"] is True and tag["pinned"] is False
    assert tag["name"] == "actions/checkout" and tag["key"] == "actions/checkout@v4"


def test_classify_subpath_reusable_local_docker():
    sub = parse.classify_uses("github/codeql-action/init@v3")
    assert sub["repo"] == "github/codeql-action" and sub["path"] == "init" and sub["kind"] == "action"
    assert parse.classify_uses("a/b/.github/workflows/x.yml@main")["kind"] == "reusable"
    assert parse.classify_uses("./.github/actions/x") == {
        "kind": "local", "path": ".github/actions/x", "reusable": False, "pinned": True}
    assert parse.classify_uses("docker://alpine:3.20")["pinned"] is False
    assert parse.classify_uses("docker://alpine@sha256:" + "a" * 64)["pinned"] is True
    assert parse.classify_uses("not a uses") is None


def test_short_sha_is_not_a_pin():
    assert parse.classify_uses("actions/checkout@11bd719")["pinned"] is False


def test_parse_workflow_facts():
    wf = parse.parse_workflow(WORKFLOW)
    assert wf["name"] == "CI"
    assert wf["triggers"] == ["pull_request", "push"]  # the YAML key `on` is not read as True
    build, release = wf["jobs"]
    assert [u["kind"] for u in build["uses"]] == ["action", "action", "local", "docker"]
    assert build["uses"][1]["line"] == 13 and build["uses"][1]["step"] == 2
    assert build["secrets"] == ["NPM_TOKEN"]
    assert build["token_writes"] == []            # inherited: contents read
    assert release["token_writes"] == ["contents"]
    assert release["inherits_secrets"] is True
    assert release["uses"][0]["kind"] == "reusable" and release["uses"][0]["step"] == 0


def test_parse_action_kinds():
    comp = parse.parse_action("runs:\n  using: composite\n  steps:\n    - uses: actions/cache@v4\n    - run: ls\n")
    assert comp["runtime"] == "composite" and comp["uses"][0]["key"] == "actions/cache@v4"
    assert parse.parse_action("runs:\n  using: node20\n  main: dist/index.js\n") == {"runtime": "node", "uses": []}
    dock = parse.parse_action("runs:\n  using: docker\n  image: docker://ghcr.io/a/b:1\n")
    assert dock["runtime"] == "docker" and dock["uses"][0]["kind"] == "docker"


def test_bad_yaml_returns_none():
    assert parse.parse_workflow("jobs: [unclosed") is None
    assert parse.parse_workflow("just: text") is None
    assert parse.parse_action("- a\n- b\n") is None


def test_a_tab_between_words_is_read_like_a_space():
    # GitHub runs such files. PyYAML alone refuses a tab outside quotes.
    text = ("jobs:\n  build:\n    if: github.repository\t== 'a/b'\n    steps:\n"
            "      - uses: actions/checkout@v4\t\t# pinned later\n"
            "      - run: echo ${{\tsecrets.TOKEN }}\n")
    job = parse.parse_workflow(text)["jobs"][0]
    assert job["uses"][0]["key"] == "actions/checkout@v4" and job["uses"][0]["line"] == 5
    assert job["secrets"] == ["TOKEN"]


def test_a_tab_used_to_indent_is_still_refused():
    assert parse.parse_workflow("jobs:\n\tbuild:\n\t\tsteps: []\n") is None


def test_an_image_that_is_a_list_or_a_mapping_is_not_an_image():
    text = ("jobs:\n  build:\n    container:\n      image: [node, 18]\n    services:\n"
            "      db:\n        image: {name: postgres}\n    steps: []\n")
    assert parse.parse_workflow(text)["jobs"][0]["uses"] == []
