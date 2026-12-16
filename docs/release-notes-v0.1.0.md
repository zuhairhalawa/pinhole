# Pinhole 0.1.0

The first tagged version of Pinhole. It gives a version number to what the `main` branch already did, repairs the
install, and adds the files a maintained project needs.

Pinhole finds the code a GitHub Actions workflow still runs from a moving tag or branch, at any depth: it follows
every `uses:` line and job image down, action inside action, and returns the path that proves each answer.

## Run it

```bash
git clone --branch v0.1.0 https://github.com/zuhairhalawa/pinhole.git && cd pinhole
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/pinhole summary                          # headline numbers of the snapshot
.venv/bin/pinhole scan nodejs/node                 # a repository in the snapshot
.venv/bin/pinhole scan --path . --fail-on-moving   # your own checkout, as a CI gate
```

Python 3.10 or newer. `scan --path`, and `scan` on a repository outside the snapshot, read public files from GitHub
and need `GITHUB_TOKEN` or a logged-in `gh`. The browser demo is at <https://zuhairhalawa.github.io/pinhole/>.

The package on PyPI will be called `pinhole-actions` (the name `pinhole` there belongs to another project); the
command stays `pinhole`. Until it is published, install from the clone as above. An installed package holds the code,
not the snapshot: `scan --path` and `scan OWNER/REPO` work from it, and the commands that read the snapshot say that
they need the clone. See [docs/RELEASING.md](https://github.com/zuhairhalawa/pinhole/blob/v0.1.0/docs/RELEASING.md).

## The measurement in this version

Snapshot of 27 November 2026, 2,291 repositories:

- 127 of the 494 repositories that pin every reference in their own files still run a moving reference named in
  another repository's action or reusable workflow (25.7%).
- The March 2025 `tj-actions` chain is found from workflow files dated before the attack (`pinhole backtest`).

What these numbers do and do not show is in the README under "Limits" and "The backtest". A moving reference is a
fact about a file, not a vulnerability.

## Fixed in this version

- **A fresh install could not read the committed store.** `relate-db` 1.5.0 changed the names of the store's marker
  files. Installs made after 1 December 2026 resolved a newer `relate-db`, and `pinhole summary` stopped with an
  error. This version requires `relate-db>=1.3.0,<1.5`.
- **Clearer message without the snapshot.** In a copy installed without the repository's `data/` folder, commands
  that need the snapshot now say where it is.

## Before you rely on it

- The numbers are a snapshot and are not updated automatically.
- A scan can be incomplete: an image chosen by an expression, or a `./` path inside another repository's file,
  cannot be read from files. `scan` and `check` list what they could not read.
- Pinhole was written in late November 2026 and is kept by one person.

## How it was checked

`pytest` (170 tests: the parser, hostile files, graph tests on a hand-made fixture, the backtest on the 2025
snapshot, the committed store, and the browser code against a pretend GitHub), a rebuild of the store from the
snapshot with the numbers compared, the page data compared with the code, and a scan of this repository's own
workflows. CI runs these on every push and pull request.

## Reporting problems

Wrong results and requests: <https://github.com/zuhairhalawa/pinhole/issues>. Suspected vulnerabilities: privately,
as described in [SECURITY.md](https://github.com/zuhairhalawa/pinhole/blob/v0.1.0/SECURITY.md).
