# Pinhole

**You pinned every GitHub Action. Your workflow still runs code that someone else can change.**

Pinhole puts the workflows of 2,291 popular repositories into a [Relate](https://github.com/relatedb/relate) graph. It follows every `uses:` line and job image down, action inside action, until it reaches code that can move.

![The browser demo. A line with three stops: the job "analysis" in nodejs/node, the action ossf/scorecard-action pinned to a commit, and the image tag v2.5.0, which can move](docs/img/repository.jpg)

| Result (snapshot of 27 November 2026) | |
|---|---|
| Repositories that pin every reference in their own files but still run a moving reference named in another repository's action or reusable workflow | **127 of 494 (25.7%)** |
| ...where that moving code belongs to a different owner | 125 of the 127 |
| ...and that owner is not GitHub's `actions` or `github` | 104 of the 127 |
| What a check of the repository's own files reports for these | 0 |
| Backtest: the March 2025 `tj-actions` attack chain, from files dated before the attack | **Found**, all three links, `pinhole backtest` |
| Spot check: random deeper paths confirmed line by line against GitHub | 400 of 400 |

## For judges: first result in about a minute

```bash
git clone <this repository> pinhole && cd pinhole
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/pinhole summary     # headline numbers, from the committed Relate store
.venv/bin/pinhole backtest    # replays the March 2025 incident, ends with PASS
.venv/bin/pinhole scan nodejs/node
.venv/bin/pinhole tag ghcr.io/ossf/scorecard-action:v2.5.0   # who else runs that image tag
```

No API key, no token, no server, no Docker. `pinhole scan nodejs/node` should show this:

```text
nodejs/node at commit 7ed1ca0
  141 references in workflow files, 0 of them moving. Deeper moving references: 0 named in this repository's files, 2 only in other repositories' files.

DEEPER: moving references that are not written in your workflow files
  .github/workflows/linters.yml:235  job `lint-codeowners`
      mszostok/codeowners-validator@7f3f5e2  ->  docker://ghcr.io/mszostok/codeowners-validator:v0.7.4   (2 hops)
  .github/workflows/scorecard.yml:49  job `analysis`  [job can read secrets or write]
      ossf/scorecard-action@fa7117d  ->  docker://ghcr.io/ossf/scorecard-action:v2.5.0   (2 hops)

Fix needs another repository's maintainer (the moving reference is named in their file):
  inside                                 moving                                                 line  jobs
  -------------------------------------  -----------------------------------------------------  ----  ----
  mszostok/codeowners-validator@7f3f5e2  docker://ghcr.io/mszostok/codeowners-validator:v0.7.4  71    1   
  ossf/scorecard-action@fa7117d          docker://ghcr.io/ossf/scorecard-action:v2.5.0          61    1
```

`nodejs/node` pins all 141 references in its workflow files. Two of those pinned actions still start a container image by a version tag. A container registry normally lets the image owner point a tag at a new image. A check of the workflow files alone finds nothing here.

The last command asks the question the other way round. In the snapshot, 50 repositories run that one image tag, and all 50 reach it through the same pinned commit of `ossf/scorecard-action`:

```text
50 repositories and 50 jobs run docker://ghcr.io/ossf/scorecard-action:v2.5.0.
  50 of those jobs can read a secret or have a declared write token.
  35 of those repositories pin everything in their own files.
  0 of them name it in a workflow file of their own.

Written inside other files. One fix on such a line helps every repository behind it:
  ossf/scorecard-action@fa7117d, line 61: 50 repositories, 50 jobs
      twbs/bootstrap  .github/workflows/scorecard.yml:42  job `analysis`  [job can read secrets or write]
      ...
```

## Use case

**Who:** a maintainer or security engineer who has to answer "can someone outside our team change what our CI runs?"

**The problem:** the usual advice is to pin every action to a full commit SHA. A pin fixes the code of that one action. It does not fix what that action calls. A composite action or a reusable workflow has its own `uses:` lines, and a Docker action names an image. These can point at tags and branches.

**This has happened.** In March 2025, `tj-actions/changed-files` was compromised (CVE-2025-30066). The [CISA alert](https://www.cisa.gov/news-events/alerts/2025/03/18/supply-chain-compromise-third-party-github-action-cve-2025-30066) says this was potentially enabled by a compromise of `reviewdog/action-setup` (CVE-2025-30154). [Wiz](https://www.wiz.io/blog/new-github-action-supply-chain-attack-reviewdog-action-setup) wrote that the reviewdog compromise is likely the root cause of the stolen `tj-actions` access token.

**The relationships that matter:** job → action → action inside it → ... → a moving reference, plus which secrets that job reads, plus which other actions are built by that job. The moving reference can be up to 6 steps away, in other repositories. A search of your workflow file stops at the first.

## How it uses Relate

- **Mode:** directory (`data/pinhole`).
- **Why this mode:** the store is committed to git. In our build, the directory store with Parquet files was 13 MB, and the single-file `.rl` build of the same graph was 92 MB. The CLI also accepts a `.rl` path (`--store file.rl`), and the backtest builds one.
- **What the graph models:** 115,895 nodes and 406,053 relationships. Publishers, repositories, workflows, jobs, secret names, exact action and image references, and actions. See [docs/MODEL.md](docs/MODEL.md).

```mermaid
graph LR
  J[Job] -- USES --> V1[pinned action] -- USES --> V2[moving tag]
  J -- READS --> S[Secret]
  J -. "RUNS_MOVING {depth: 2}" .-> V2
```

| Relate feature | Where it is used | Why the project needs it |
|---|---|---|
| Quantified path patterns `-[:USES]->+` | [`build.py`](pinhole/build.py) | The depth is unknown. This is the core question. |
| `ALL SHORTEST` and `SHORTEST 1` path selectors | [`queries.py`](pinhole/queries.py) | Every answer comes with the shortest path that proves it. Each relationship on the path carries the line where it is written. |
| Quantified `-[:CAN_REACH]->{1,3}` over derived edges | takeover and backtest queries | Follows a takeover from action to action. In the backtest it finds a two-step chain. In the current snapshot every chain has one step. |
| Conclusions stored as relationships | `RUNS_MOVING`, `CAN_REACH` | Derived once by fixed Cypher, then cheap to ask. |
| `EXISTS {}`, `COUNT {}` and `CALL {}` with `UNION` | build and fix queries | Counters, and "which lines can I edit myself?" |
| Uniqueness constraints | schema | Stable keys, one node per reference. |
| Embedded Python library, read-only open | CLI and MCP server | No server. Queries cannot change the committed store. |
| WebAssembly build | [`web/`](web/) | The same graph and the same query text, in a browser tab. The page draws each path that a query returns. The derived links arrive ready-made (see the notes below). |

**No model writes or chooses a query.** The queries behind the features are fixed and named, in [`pinhole/queries.py`](pinhole/queries.py). The CLI, the MCP server and the web page run the same text.

The query behind the core idea:

```cypher
MATCH p = (j:Job)-[:USES]->(:Version)-[:USES]->+(m:Version {pinned: false})
WITH j, m, min(length(p)) AS depth
MERGE (j)-[r:RUNS_MOVING]->(m)
ON CREATE SET r.depth = depth
```

## Commands

| Command | Answers |
|---|---|
| `pinhole summary` | Headline numbers of the snapshot |
| `pinhole scan OWNER/REPO` | Moving references a repository runs, with proof paths, fixes, and what could not be read |
| `pinhole scan --path .` | The same for your own checkout |
| `pinhole scan --path . --fail-on-moving` | The same as a CI gate (exit code 1) |
| `pinhole check owner/action@ref` | What one reference brings with it, before you add it |
| `pinhole tag owner/action@ref` | Who runs one exact tag, branch or image tag, and the file lines that name it |
| `pinhole takeover owner/action` | Who is reached if all tags of this action are moved, wave by wave |
| `pinhole hubs` | Which lines in other repositories' actions put the most repositories on a moving reference |
| `pinhole backtest` | The March 2025 incident, rebuilt from the dated snapshot |
| `pinhole query "MATCH ..."` | Any Cypher against the store |

`scan --path`, and `scan` on a repository that is not in the snapshot (or with `--live`), read from GitHub. They need `GITHUB_TOKEN` or a logged-in `gh`. Only public data is read, plus your local workflow files. Everything else works offline.

Add `--json` before the command for machine-readable output.

## Browser demo

```bash
cd web && python3 -m http.server 8000
```

Open <http://localhost:8000>. Relate runs as WebAssembly in a worker. Nothing you type is sent to a server.

![Second screen. 50 repositories join one line that ends at one image tag. When the tag is moved, orange runs back along every path](docs/img/tag-moves.gif)

| View | What it shows | Query |
|---|---|---|
| **Repository** | Each path from a job to a moving reference, drawn as a line. Every link shows the file, the line and the stored relationship, for example `[:USES {line: 49}]`. Below: the lines to fix. | `SCAN`, `FIXES`, `UPSTREAM` |
| **If a tag moves** | Every repository that ends at one tag, and the file line they share. "Move the tag" replays the paths. | `TAG`, `TAG_INSIDE`, `TAG_INSIDE_REPOS` |
| **Fix first** | The lines in other actions where one pin helps the most repositories. | `HIDDEN_HUBS` |
| **Cypher** | Any query. Each view has a link that opens its own query here, with the values filled in. | yours |

The first screen is on the page at once. The whole graph (6.6 MB of data plus the 7 MB Relate WebAssembly file) loaded in about 11 seconds in Chrome on our Apple silicon Mac. While it loads, the page shows the first repository from `web/data/first.json`. Those are the answers of the same queries, run by Relate when `pinhole export-web` built the page data. When the graph is ready, the page asks again in the tab and shows the time of the live query. Everything else waits for the live graph.

The page loads the facts and the derived links that `pinhole build` computed with the Cypher in `build.py`. Then the same query text as the CLI runs in the tab. It works in light and dark mode and on a phone, and it does not move anything by itself when the system asks for reduced motion.

## For coding agents (MCP)

```bash
.venv/bin/pip install -e ".[mcp]"
```

```json
{ "mcpServers": { "pinhole": { "command": "/absolute/path/to/pinhole/.venv/bin/pinhole-mcp" } } }
```

Five read-only tools: `check_action` (ask before adding an action), `scan_repo`, `who_runs_tag`, `takeover`, `summary`. If a reference is not in the snapshot, the answer says `known: false`. If part of it could not be read, the answer says so, and an empty list does not mean "safe".

## The backtest

`pinhole backtest` builds a graph from [`data/snapshot/2025-03-10`](data/snapshot/2025-03-10), workflow files committed before 10 March 2025 (the first known malicious tag change was on 11 March), and asks one question: does `reviewdog/action-setup` reach `tj-actions/changed-files`?

```text
Graph answer: reviewdog/action-setup  ->  tj-actions/eslint-changed-files  ->  tj-actions/changed-files
```

1. In its own CI, `tj-actions/eslint-changed-files` ran its own action from the same commit (`uses: ./`, [line 47](https://github.com/tj-actions/eslint-changed-files/blob/430e3a85f7daf646ecdbd5c3afbcb6f9ef26fdb6/.github/workflows/test.yml#L47)). That action calls `reviewdog/action-setup@v1` unless a caller turns it off. The same job also uses the secret `PAT_TOKEN`, in a later step.
2. `tj-actions/changed-files` ran `tj-actions/eslint-changed-files@v25` on pull requests and passed `PAT_TOKEN` to that step.
3. `coinbase/agentkit` ran `tj-actions/changed-files@v39`. Wiz reports that Coinbase confirmed an unsuccessful attempt to compromise this repository.

The workflow files of `tj-actions/changed-files` never name `reviewdog/action-setup`. In the sample, 57 repositories ran `changed-files` by a moving tag. 53 of them name it in a workflow file. The others reach it through another action, read as that action's tag is today.

**What this does and does not show.** The graph shows that this chain of trust existed and was visible in public files before the attack. It does not show that Pinhole would have predicted the attack, and it does not prove how the token was taken.

Limits of the backtest: the repository list is the 2026 popularity list, read at March 2025 commits; the five repositories named in incident reports were added by hand; git keeps no tag history, so an action referenced by tag is read as the tag is today. The three links above do not depend on that: each one is a line in a dated workflow file or in a file pinned to a commit.

## How we checked the numbers

- **Spot check against GitHub:** [`scripts/verify_paths.py`](scripts/verify_paths.py) takes random paths that go through other repositories' files and downloads every file on each path, without using Pinhole's parser. It checks that the exact recorded line holds that exact reference. Result on 27 November 2026: 400 of 400 (925 links). This shows that reported paths exist. It does not measure what the parser misses. Tags move, so a later run can differ.
- **Tests:** `pytest` runs parser tests, graph tests on a small hand-made fixture, and the backtest on the real 2025 snapshot.
- **Clean clone:** `sh scripts/fresh_clone_test.sh` clones, installs, tests, queries, rebuilds the store and checks that the numbers match. [The CI workflow](.github/workflows/fresh-clone.yml) runs a similar check and scans this repository with itself.

## Where the data lives

| Path | What |
|---|---|
| `data/pinhole/` | **The persistent Relate store** (directory mode) |
| `data/snapshot/2026-11-27/` | Facts parsed from public files: the input of the store |
| `data/snapshot/2025-03-10/` | The same for the backtest |
| `web/data/graph.json.gz` | The load steps for the browser |
| `web/data/first.json` | The answers for the page's first screen, shown while the graph loads |

Rebuild the store offline with `pinhole build` (about 11 seconds on our Mac).

**The sample.** The 3,000 most-starred public repositories that are not archived (16,296 stars and up). The GitHub search API returns at most 1,000 results per query, so the collector reads one star range at a time, compares each range with GitHub's own total, and stops if one is short. 2,286 of them had readable workflow files. We also added 7 Neo4j and Relate repositories that were not in the list; 5 of them have workflow files. Of all 2,291, 2,287 call an action or run a job container. Each repository is read at one commit, which is stored in the graph. 6 workflow files could not be read or parsed. A new snapshot: `pinhole collect --name YYYY-MM-DD`.

## Limits

- A moving reference is a **fact about a file, not a vulnerability**. The owner of the tag may be fully trusted. Many repositories choose tags on purpose.
- Container image tags are counted. Of the 127 repositories, 54 run a moving action tag and 89 a moving image tag (16 run both). Many image tags are version numbers that their owners may never move, but the registry allows it.
- "Another repository" can have the same owner. The table above shows how many have a different owner.
- Steps with an `if:` condition are counted even if they rarely run.
- Code that is downloaded while a job runs (in JavaScript, shell steps or a Dockerfile) is not visible. Hosted runner images (`runs-on:`) are not counted. So the real number of moving dependencies is higher.
- Some things cannot be read from files: an image chosen by an expression, or a `./` path inside another repository's file (it depends on the caller). `scan` and `check` list them and say the answer is incomplete. 276 of 10,811 referenced action and reusable workflow definitions could not be read at all.
- A pinned local path is treated as the same commit as the caller. A job that checks out other code first can change that.
- "Can read a secret or has a declared write token" does not prove that anything can be stolen. A job with no `permissions` line is not counted for its token, although its default can allow writing.
- `CAN_REACH` means a moving reference runs in such a job of the repository that hosts the next action. Whether that access allows a release is not checked.
- The sample is popular repositories. It does not describe all of GitHub.

## Notes on building with Relate 1.3.0

- Opening a directory store read-only needs both `.cypherlite.lock` marker files (in the store and in `wal/`). We ignored them in git at first, and the clean-clone test failed. They are committed now.
- On an earlier, smaller graph, a correlated `EXISTS {}` with a variable-length pattern, run once per relationship, took 19.6 s of a 24 s load. One traversal followed by `WITH DISTINCT` gave the same numbers, and the whole build then took 7 to 8 s.
- In the WebAssembly build, one `MERGE` statement that created 58,365 relationships took about 6.2 s. On our earlier graph the same statement created 43,155 in about 1 s. So the browser now loads the derived relationships as data, in batches of 2,000. In Node this cut the load from about 27 s to 13 s, and we checked that the graph is identical.

## Built with

- [Relate](https://github.com/relatedb/relate) 1.3.0: `relate-db` (Python) and `@relate/relate-wasm` (copied unchanged into `web/vendor/`, Apache-2.0)
- Python 3.10+, [PyYAML](https://pyyaml.org/), the [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk), pytest
- GitHub REST and GraphQL APIs (public data)
- Plain HTML, CSS and JavaScript. No framework and no build step.
- The typefaces [Overpass and Overpass Mono](https://github.com/RedHatOfficial/Overpass) (SIL Open Font License 1.1), served from `web/fonts/`

Tested on macOS (Apple silicon) with Python 3.15 and 3.12, from a clean clone (`sh scripts/fresh_clone_test.sh`).

## License

MIT. The files in `web/vendor/relate/` are Apache-2.0. The fonts in `web/fonts/` are under the SIL Open Font License 1.1 (`web/fonts/OFL.txt`).
