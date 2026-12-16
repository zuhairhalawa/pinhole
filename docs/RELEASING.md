# Releasing Pinhole

## Before any release

```bash
.venv/bin/pytest -q
sh scripts/fresh_clone_test.sh
.venv/bin/pinhole scan --path . --fail-on-moving
```

Then:

0. Once, before the first release that should get a DOI: archive on Zenodo (next section but one).
1. Set `version` in `pyproject.toml` and in `CITATION.cff`, and write the entry in `CHANGELOG.md`.
2. Merge to `main` and wait for the `fresh clone` and `codeql` workflows to pass.
3. Tag the merge commit `vX.Y.Z` (the tag must be `v` plus the version in `pyproject.toml`) and push the tag.
4. Create the GitHub release from the tag, with the release notes from `docs/`.

Until the one-time PyPI setup below is done, a release ends here: `publish.yml` runs on the release, builds the
files, and its upload job fails because PyPI does not know the publisher yet. Nothing is uploaded.

## The package on PyPI (not set up yet)

The distribution is called `pinhole-actions` (`pip install pinhole-actions`); the command stays `pinhole`. The name
`pinhole` on PyPI belongs to another project. On 16 December 2026 `pinhole-actions` had no project on pypi.org: the
JSON API (`https://pypi.org/pypi/pinhole-actions/json`) and the simple index (`https://pypi.org/simple/pinhole-actions/`)
both answered 404, while both answered 200 for `pinhole`. A name is only yours once the first upload has succeeded:
a pending publisher does not reserve it, and it stops working if someone else registers the name first. PyPI can
also refuse a name, for example one too similar to an existing project.

One-time setup, in this order (from PyPI's own guide, read on 16 December 2026:
<https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/>):

1. Check that the name is still free: `curl -s -o /dev/null -w '%{http_code}\n' https://pypi.org/pypi/pinhole-actions/json`
   should print 404.
2. On pypi.org, signed in, open **Publishing** in your account menu (not a project's menu: the project does not exist
   yet) and add a pending publisher for **GitHub**: PyPI project name `pinhole-actions`, owner `zuhairhalawa`,
   repository `pinhole`, workflow name `publish.yml`, environment name `pypi`. Then **Add**.
3. In this repository: **Settings, Environments, New environment**, named `pypi`. Add yourself as a required
   reviewer and limit deployments to tags that match `v*`, so that an upload always needs your approval. Do this
   before the release: a job that names an environment that does not exist creates it without any protection.
4. Publish a GitHub release. `publish.yml` builds, checks the name and that the tag is `v` plus the version, waits
   for your approval in the `pypi` environment, and uploads with a short-lived token (no password or API token is
   stored anywhere). The first successful upload creates the project, and the pending publisher becomes a normal one.
5. Check <https://pypi.org/project/pinhole-actions/> and install it in a new virtual environment:
   `pip install pinhole-actions`, then `pinhole scan --path .` in a checkout of any repository.

What an installed copy can do: the wheel holds the `pinhole` package, not `data/`. `pinhole scan --path FOLDER` and
`pinhole scan OWNER/REPO` work from it; the commands that read the snapshot say that they need the repository.

The project page on PyPI is made from `README.md`, so the links and images in the README are absolute
(`https://github.com/zuhairhalawa/pinhole/blob/main/...`); relative ones would not resolve there.

## Archive on Zenodo (once, before the first release that should get a DOI)

Zenodo archives only the releases published after the repository is switched on there. Sign in at
<https://zenodo.org> with GitHub, open **GitHub** in the account menu, press **Sync now** and switch
`zuhairhalawa/pinhole` on. Zenodo then reads `CITATION.cff` (title, author, version, licence, abstract, keywords) and
gives each new release its own DOI. There is no `.zenodo.json` on purpose: if one existed, Zenodo would read only it
and ignore `CITATION.cff` (<https://zenodo.org/help/en-gb/24-github-gitlab-integration/96-how-does-a-citation-cff-file-affect-metadata-of-my-github-gitlab-release>,
read on 16 December 2026).

After the release: add the DOI to `CITATION.cff` (`doi:`) and, if you want, a DOI badge to the README, in the next
pull request. The concept DOI (all versions) is the stable one to show; the version DOI is the one to cite for a
specific snapshot.

## The store and relate-db

`data/pinhole` was written by `relate-db` 1.3.0. Versions 1.5.0 and newer use other names for the store's marker
files and refuse to open this store read-only, so the dependency is `relate-db>=1.3.0,<1.5`. To move on: install the
newer `relate-db`, run `pinhole build`, check that `pinhole --json summary` is unchanged, commit the rebuilt store and
raise the dependency in the same commit. `tests/test_committed_store.py` fails until both agree.
