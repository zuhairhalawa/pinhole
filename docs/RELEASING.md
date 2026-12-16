# Releasing Pinhole

## Before any release

```bash
.venv/bin/pytest -q
sh scripts/fresh_clone_test.sh
.venv/bin/pinhole scan --path . --fail-on-moving
```

Then:

1. Set `version` in `pyproject.toml` and in `CITATION.cff`, and write the entry in `CHANGELOG.md`.
2. Merge to `main` and wait for the `fresh clone` and `codeql` workflows to pass.
3. Tag the merge commit `vX.Y.Z` (the tag must be `v` plus the version in `pyproject.toml`) and push the tag.
4. Create the GitHub release from the tag, with the release notes from `docs/`.

A release that has no package on PyPI ends here. `publish.yml` runs on the release, builds the files and then stops
at the name check; that failed run is expected until the next section is done.

## The package on PyPI (not set up yet)

The name `pinhole` on PyPI belongs to another project, so the distribution needs another name. The command stays
`pinhole` whatever the distribution is called. These names had no project on pypi.org on 16 December 2026 (the JSON
API, `https://pypi.org/pypi/NAME/json`, and the simple index, `https://pypi.org/simple/NAME/`, both answered 404, while
both answered 200 for `pinhole`). PyPI can still refuse a name, for example one too similar to an existing project, and
a name is only yours once the first upload has succeeded:

| Name | Reads as | Install command |
|---|---|---|
| `pinhole-actions` | Pinhole, for GitHub Actions | `pip install pinhole-actions` |
| `pinhole-gha` | the same, shorter | `pip install pinhole-gha` |
| `gha-pinhole` | sorts with other `gha-` tools | `pip install gha-pinhole` |

One-time setup, in this order:

1. Choose the name and write it as `name` in `pyproject.toml`. Add the install command to the README.
2. On pypi.org, under your account: **Publishing**, then add a pending trusted publisher for GitHub Actions with
   the project name you chose, owner `zuhairhalawa`, repository `pinhole`, workflow `publish.yml`, environment `pypi`.
   A pending publisher does not reserve the name; it is created by the first upload.
3. In this repository: **Settings, Environments, New environment**, named `pypi`. Add yourself as a required
   reviewer and limit it to tags that match `v*`, so that an upload always needs your approval.
4. Publish a GitHub release. `publish.yml` builds, checks the name and the tag, waits for your approval, and
   uploads.

What an installed copy can do: the wheel holds the `pinhole` package, not `data/`. `pinhole scan --path FOLDER` and
`pinhole scan OWNER/REPO` work from it; the commands that read the snapshot say that they need the repository.

The project page on PyPI is made from `README.md`. Relative links and images in it do not resolve there; make them
absolute (`https://github.com/zuhairhalawa/pinhole/blob/main/...`) before the first upload if that matters to you.

## The store and relate-db

`data/pinhole` was written by `relate-db` 1.3.0. Versions 1.5.0 and newer use other names for the store's marker
files and refuse to open this store read-only, so the dependency is `relate-db>=1.3.0,<1.5`. To move on: install the
newer `relate-db`, run `pinhole build`, check that `pinhole --json summary` is unchanged, commit the rebuilt store and
raise the dependency in the same commit. `tests/test_committed_store.py` fails until both agree.
