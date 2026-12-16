# Contributing

Pinhole is kept by one person. Issues and pull requests are welcome and are answered when time allows; a change
may be declined if it does not fit what the tool is for (finding the code a workflow still runs from a moving
reference, with a path that proves it).

## Before you start

- **A security problem is not an issue.** Follow [SECURITY.md](SECURITY.md).
- For anything larger than a small fix, open an issue first and say what you want to change and why.
- A wrong result is the most useful report. Give the repository, the commit, the command and what you expected;
  if you can, the file and line that Pinhole read wrongly.

## Set up and check your change

```bash
git clone https://github.com/zuhairhalawa/pinhole.git && cd pinhole
python3 -m venv .venv && .venv/bin/pip install -e ".[dev,mcp]"
.venv/bin/pytest -q                       # all tests; the tests of the browser code need Node.js and are skipped without it
.venv/bin/pytest -q --cov                 # the same, with coverage of the pinhole package
.venv/bin/ruff check .                    # undefined, unused and redefined names (Pyflakes rules)
sh scripts/fresh_clone_test.sh            # clone, install, test, query, rebuild the store and compare the numbers
.venv/bin/pinhole scan --path . --fail-on-moving    # this repository's own workflows (needs GITHUB_TOKEN or a logged-in gh)
```

Python 3.10 or newer. CI runs Ruff, the tests, the rebuild comparison and the scan of this repository on every push and
pull request ([`.github/workflows/fresh-clone.yml`](.github/workflows/fresh-clone.yml)).

## What a change must keep true

- **The numbers come from the data.** `pinhole build` from the committed snapshot must give the committed store's
  numbers, and `pinhole export-web` must give the committed page data. CI checks both. If a change alters a number
  on purpose, rebuild, commit the new files with it and say in the pull request which number changed and why.
- **A snapshot is not edited by hand.** Its numbers are what was collected on that date.
- **Two readers, one answer.** A change to how a workflow or action file is read is made in both readers
  (`pinhole/parse.py` and `web/live/`), and [`scripts/compare_readers.py`](scripts/compare_readers.py) or a test in
  `tests/test_live_parity.py` shows that they still agree.
- **No model writes or chooses a query.** Queries are fixed text in [`pinhole/queries.py`](pinhole/queries.py).
- **Every action in a workflow is pinned to a full commit**, with the version in a comment, and
  `pinhole scan --path . --fail-on-moving` stays clean. An action that runs a moving reference inside itself does not
  go into this repository's workflows.
- **Honest wording.** A moving reference is a fact about a file, not a vulnerability. Say what was read, what could
  not be read and what a number does not show.

## Tests

- New behaviour comes with a test for it, in the same pull request.
- A fix for a wrong result comes with a test that fails without the fix. Use an invented fixture; the existing
  ones are in [`tests/test_graph.py`](tests/test_graph.py) and [`tests/test_review_fixes.py`](tests/test_review_fixes.py).
- A new way to attack a reader (a hostile YAML file, a name that tries to change a request) gets a test for the
  Python reader and one for the browser reader.
- Tests are not removed or loosened to make a change pass.

Coverage is printed by `pytest --cov` and in CI. There is no required percentage; code that reads GitHub over the
network (`pinhole/collect.py`) is covered only as far as a pretend GitHub can go.

## Pull requests

- Small commits with a message that says what changed and why.
- By contributing you agree that your contribution is licensed under the [MIT licence](LICENSE).
- Please follow the [code of conduct](CODE_OF_CONDUCT.md).
