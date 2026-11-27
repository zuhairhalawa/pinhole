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
  J -. "RUNS_MOVING {depth}" .-> V
  A -. "CAN_REACH {jobs}" .-> A
```

Solid lines are facts read from files. Dotted lines are derived by Cypher when the store is built.

## Nodes

| Label | Key | Meaning |
|---|---|---|
| `Repo` | `name` | A repository in the snapshot. Properties: `stars`, `commit` (the commit that was read), and the counters `uses_count`, `direct_moving`, `deep_moving`. |
| `Workflow` | `id` | One file in `.github/workflows`. Properties: `path`, `name`, `triggers`. |
| `Job` | `id` | One job of a workflow. Properties: `token` (`read`, `write` or `default`), `secret_count`, `privileged`. |
| `Secret` | `id` | The name of a secret that a job reads. Only the name. Secret values are never in public files. |
| `Version` | `id` | One exact reference, such as `actions/checkout@v4`. `pinned` is true only for a full commit SHA, an image digest, or a local path. `resolved` is the commit a tag pointed to when the snapshot was taken. |
| `Action` | `name` | An action, reusable workflow or container image, without the reference. `runtime` is `node`, `composite`, `docker`, `workflow` or `image`. |
| `Publisher` | `name` | The account or organisation that owns a repository or an action. |
| `Snapshot` | `name` | When and how the data was collected. |

## Relationships read from files

| Type | Meaning |
|---|---|
| `(Job)-[:USES]->(Version)` | A `uses:` line in a workflow. `line` is the line number in the file, so every answer can point at its source. |
| `(Version)-[:USES]->(Version)` | A `uses:` line inside a composite action or a reusable workflow. This is the part a flat file check cannot see. |
| `(Version)-[:VERSION_OF]->(Action)` | Groups all references to one action. |
| `(Action)-[:HOSTED_IN]->(Repo)` | The action's code lives in a repository that is in the snapshot. |
| `(Job)-[:READS]->(Secret)` | The job's text mentions `secrets.NAME`. |

## Relationships derived by Cypher

The conclusions are stored as relationships, written by fixed Cypher in [`pinhole/build.py`](../pinhole/build.py). No model writes to the graph.

**`(Job)-[:RUNS_MOVING {depth}]->(Version)`**
The job runs this moving reference. `depth` is the number of `USES` hops. Depth 1 is written in the workflow file. Depth 2 or more is hidden inside another action.

```cypher
MATCH p = (j:Job)-[:USES]->(:Version)-[:USES]->+(m:Version {pinned: false})
WITH j, m, min(length(p)) AS depth
MERGE (j)-[r:RUNS_MOVING]->(m)
ON CREATE SET r.depth = depth
```

**`(Action)-[:CAN_REACH {jobs}]->(Action)`**
A moving version of the first action runs in a privileged job of the repository that hosts the second action. A job is privileged when it reads a secret, inherits secrets, or its token is not read-only.

```cypher
MATCH (a:Action)<-[:VERSION_OF]-(:Version)<-[:RUNS_MOVING]-(j:Job {privileged: true})
      <-[:HAS_JOB]-(:Workflow)<-[:HAS_WORKFLOW]-(r:Repo)<-[:HOSTED_IN]-(b:Action)
WHERE a <> b AND NOT (a)-[:HOSTED_IN]->(r)
  AND EXISTS { (b)<-[:VERSION_OF]-(:Version {local: false}) }
WITH a, b, count(DISTINCT j) AS jobs
MERGE (a)-[c:CAN_REACH]->(b) SET c.jobs = jobs
```

A takeover that spreads from action to action is then one quantified path: `(a)-[:CAN_REACH]->{1,3}(b)`.

## Why a graph, and not a table or a text search

The question "does this job run code from a moving tag?" has no fixed number of joins. The moving reference can be 2, 3 or more files away, in other repositories. A search of the workflow file finds depth 1 only. The graph answers it with one variable-length pattern, and returns the path as the proof.
