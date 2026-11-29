# The graph model

Everything in the store comes from public workflow and action files, read at one fixed commit per repository.

```mermaid
graph LR
  P[Publisher] -- OWNS --> R[Repo]
  R -- HAS_WORKFLOW --> W[Workflow]
  W -- HAS_JOB --> J[Job]
  J -- READS --> S[Secret]
  J -- "USES {step, line, raw}" --> V[Version]
  V -- "USES {step, line, raw}" --> V
  V -- VERSION_OF --> A[Action]
  A -- PUBLISHED_BY --> P
  A -- HOSTED_IN --> R
  J -. "RUNS_MOVING {depth, in_own_files, in_other_files}" .-> V
  A -. "CAN_REACH {jobs}" .-> A
```

Solid lines are facts read from files. Dotted lines are derived by Cypher when the store is built.

## Nodes

| Label | Key | Meaning |
|---|---|---|
| `Repo` | `name` | A repository in the snapshot. Properties: `stars`, `commit` (the commit that was read), and the counters `uses_count`, `direct_moving`, `deep_moving`. A repository that the web page read from GitHub also has `live: true`, `read_at` and `unreadable_files`. |
| `Workflow` | `id` | One file in `.github/workflows`. Properties: `path`, `name`, `triggers`. |
| `Job` | `id` | One job of a workflow. Properties: `token` (`read`, `write` or `default`), `secret_count`, `privileged`, `unresolved` (images chosen while the job runs). |
| `Secret` | `id` | The name of a secret that a job reads. Only the name. Secret values are never in public files. |
| `Version` | `id` | One exact reference, such as `actions/checkout@v4`. `pinned` is true only for a full commit SHA, an image digest, or a local path. `resolved` is the commit a tag pointed to when the snapshot was taken. `home` is the repository that holds its file. `found` is false when the definition could not be read, and `unresolved` counts paths in it that cannot be followed. |
| `Action` | `name` | An action, reusable workflow or container image, without the reference. `runtime` is `node`, `composite`, `docker`, `workflow` or `image`. |
| `Publisher` | `name` | The account or organisation that owns a repository or an action. |
| `Snapshot` | `name` | When and how the data was collected. |

## Relationships read from files

| Type | Meaning |
|---|---|
| `(Job)-[:USES]->(Version)` | A `uses:` line in a workflow, or a job's `container:` or `services:` image. `line` is the line where the reference is written (for a YAML alias, the line of the anchor), so every answer can point at its source. |
| `(Version)-[:USES]->(Version)` | A `uses:` line inside a composite action or a reusable workflow. This is the part a flat file check cannot see. |
| `(Version)-[:VERSION_OF]->(Action)` | Groups all references to one action. |
| `(Action)-[:HOSTED_IN]->(Repo)` | The action's code lives in a repository that is in the snapshot. |
| `(Job)-[:READS]->(Secret)` | An expression in the job, or in the workflow's `env`, reads `secrets.NAME`. `GITHUB_TOKEN` is not counted. |

## Relationships derived by Cypher

The conclusions are stored as relationships, written by fixed Cypher in [`pinhole/build.py`](../pinhole/build.py). No model writes to the graph.

**`(Job)-[:RUNS_MOVING {depth, in_own_files, in_other_files}]->(Version)`**
The job runs this moving reference. `depth` is the smallest number of `USES` hops. Depth 1 is written in the workflow file. Two flags say whose file names the reference, over all paths:

- `in_own_files`: a file of the scanned repository names it (the workflow, one of its own actions, or its own code referenced by full name).
- `in_other_files`: a file of another repository names it.

Both can be true. A repository "pins everything in its own files" only when no job has a link with `in_own_files`.

```cypher
MATCH p = (j:Job)-[:USES]->(:Version)-[:USES]->+(m:Version {pinned: false})
WITH j, m, min(length(p)) AS depth
MERGE (j)-[r:RUNS_MOVING]->(m)
ON CREATE SET r.depth = depth
```

**`(Action)-[:CAN_REACH {jobs}]->(Action)`**
A moving version of the first action runs in a privileged job of the repository that hosts the second action. A job is privileged when it reads a secret, passes on all secrets, or declares a token that can write. A job that declares no permissions is not counted for its token, because the default is a repository setting that is not in the files.

```cypher
MATCH (a:Action)<-[:VERSION_OF]-(:Version)<-[:RUNS_MOVING]-(j:Job {privileged: true})
      <-[:HAS_JOB]-(:Workflow)<-[:HAS_WORKFLOW]-(r:Repo)<-[:HOSTED_IN]-(b:Action)
WHERE a <> b AND NOT (a)-[:HOSTED_IN]->(r)
  AND EXISTS { (b)<-[:VERSION_OF]-(:Version {local: false}) }
WITH a, b, count(DISTINCT j) AS jobs
MERGE (a)-[c:CAN_REACH]->(b) SET c.jobs = jobs
```

A takeover that spreads from action to action is then one quantified path: `(a)-[:CAN_REACH]->{1,3}(b)`.

How often such chains exist depends on the data. The March 2025 backtest store has them, and one of them is the chain `reviewdog/action-setup` → `tj-actions/eslint-changed-files` → `tj-actions/changed-files`. In the 2026-11-27 store every chain has one step.

## Why a graph, and not a table or a text search

The question "does this job run code from a moving tag?" has no fixed number of joins. The moving reference can be 2, 3 or more files away, in other repositories. A search of the workflow file finds depth 1 only. The graph answers it with one variable-length pattern, and returns the path as the proof.
