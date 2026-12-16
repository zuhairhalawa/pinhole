# Changelog

Notable changes to Pinhole, newest first. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the version numbers follow [Semantic Versioning](https://semver.org/). A snapshot has its own date and is not a
version: a new snapshot changes the numbers, and the entry for that version says so.

## [0.1.0]

The first version with a number. It names what the `main` branch already did, with one repair. Its date is the date
of the `v0.1.0` tag. Snapshot: 27 November 2026. Longer notes: [docs/release-notes-v0.1.0.md](docs/release-notes-v0.1.0.md).

### What it contains

- **The graph.** The workflows of 2,291 popular repositories in a Relate store (`data/pinhole`), built from the
  committed snapshot by `pinhole build`, with every `uses:` line and job image followed down to references that can
  move.
- **Commands:** `summary`, `scan` (a repository in the snapshot, any other public repository read live, or a local
  folder with `--path`, and `--fail-on-moving` as a CI gate), `check`, `tag`, `takeover`, `hubs`, `backtest`, `build`,
  `collect`, `query`, each with `--json`.
- **The backtest** of the March 2025 `tj-actions` chain, from workflow files dated before the attack.
- **The browser demo** (`web/`): the same graph and query text in a tab, and any public repository read from GitHub
  in the tab.
- **An MCP server** with five read-only tools.
- **Two readers for hostile files** (Python and JavaScript) that are tested to give the same answer.

### Fixed

- A fresh install could not read the committed store. `relate-db` 1.5.0 (1 December 2026) renamed the store's marker
  files and refuses to open a store that has the old names read-only, so `pinhole summary` and every other command
  that reads `data/pinhole` stopped with an error. The dependency is now `relate-db>=1.3.0,<1.5`, and a test opens
  the committed store.
- In a copy installed without the repository's `data/` folder, the commands that need the snapshot now say so and
  name the two that do not (`scan --path` and `scan OWNER/REPO`), instead of a traceback or "run `pinhole build`".

### Added

- Package metadata for the distribution `pinhole-actions` (the name `pinhole` on PyPI belongs to another project;
  the command stays `pinhole`), and a publishing workflow that uses PyPI trusted publishing. Nothing is published
  until the one-time setup in [docs/RELEASING.md](docs/RELEASING.md) is done.
- `CONTRIBUTING.md` with the testing policy, `SECURITY.md`, `CODE_OF_CONDUCT.md`, `CITATION.cff`, a CodeQL workflow
  (Python, the browser code and the workflow files), Dependabot configuration, and line and branch coverage in the CI
  test step.

### Changed

- The fresh-clone checkout keeps no Git credentials, and the job has a time limit.
- The README's first section is now "Quick start", says that there is no PyPI package yet, and links the new policy
  files; the notes on Relate explain the `relate-db` limit. Its links are absolute, so that they also work on PyPI.

### Known limits

- The numbers are those of the snapshot. Nothing updates them automatically.
- The limits of what can be read from files are listed in the README under "Limits".
- `relate-db` 1.5 and newer are not supported until the committed store is rebuilt in the new format.

[0.1.0]: https://github.com/zuhairhalawa/pinhole/releases/tag/v0.1.0
