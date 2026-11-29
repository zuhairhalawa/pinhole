// Runs Relate (WebAssembly) in a worker so the page stays responsive.
// The worker loads the same load plan that `pinhole build` runs natively.
import init, { RelateDb } from "./vendor/relate/relate.js";
import { rowsFor } from "./live/rows.js";

let db = null;
const BATCH = 2000;

function run(cypher, params) {
  const envelope = JSON.parse(db.execute(cypher, params ? JSON.stringify(params) : null));
  if (envelope.error) throw new Error(envelope.error);
  return envelope;
}

async function fetchPlan(url) {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`could not fetch ${url}: ${res.status}`);
  const stream = res.body.pipeThrough(new DecompressionStream("gzip"));
  return JSON.parse(await new Response(stream).text());
}

async function load(url) {
  const t0 = performance.now();
  await init();
  db = new RelateDb();
  postMessage({ type: "progress", text: "Downloading the snapshot…", done: 0, total: 1 });
  const plan = await fetchPlan(url);
  const total = plan.steps.reduce((n, s) => n + (s.params && s.params.rows ? Math.ceil(s.params.rows.length / BATCH) : 1), 0);
  let done = 0;
  for (const step of plan.steps) {
    const rows = step.params && step.params.rows;
    if (rows) {
      for (let i = 0; i < rows.length; i += BATCH) {
        run(step.cypher, { rows: rows.slice(i, i + BATCH) });
        postMessage({ type: "progress", text: "Loading the graph into Relate…", done: ++done, total });
      }
    } else {
      run(step.cypher, step.params);
      postMessage({ type: "progress", text: "Loading the graph into Relate…", done: ++done, total });
    }
  }
  const nodes = run("MATCH (n) RETURN count(n) AS c").rows[0].c;
  const rels = run("MATCH ()-[r]->() RETURN count(r) AS c").rows[0].c;
  postMessage({ type: "ready", snapshot: plan.snapshot, nodes, rels, ms: Math.round(performance.now() - t0) });
}

// Add one repository that the page has just read from GitHub. The statements are
// the ones in pinhole/live.py (data/live.json): load its rows, then derive the
// links of its jobs. Nothing else in the graph is changed.
function add(msg) {
  const name = { repo: msg.repo.repo };
  if (run(msg.live.exists, name).rows.length) throw new Error(`${msg.repo.repo} is already in the graph`);
  // A definition the graph already holds is not loaded again: the graph keeps its own.
  const held = new Set(run(msg.live.known, { keys: msg.actions.map((a) => a.key) }).rows.map((r) => r.id));
  const rows = rowsFor(msg.repo, msg.actions.filter((a) => !held.has(a.key)), msg.read_at);
  try {
    for (const step of msg.live.load) {
      if (step.rows === "repo") run(step.cypher, name);
      else for (let i = 0; i < rows[step.rows].length; i += BATCH) run(step.cypher, { rows: rows[step.rows].slice(i, i + BATCH) });
    }
    for (const cypher of msg.live.derive) run(cypher, name);
  } catch (err) {
    // Take the half-loaded repository out again, so the graph is as it was.
    for (const cypher of [
      "MATCH (:Repo {name: $repo})-[:HAS_WORKFLOW]->(:Workflow)-[:HAS_JOB]->(j:Job) DETACH DELETE j",
      "MATCH (:Repo {name: $repo})-[:HAS_WORKFLOW]->(w:Workflow) DETACH DELETE w",
      "MATCH (s:Secret {repo: $repo}) DETACH DELETE s",
      "MATCH (r:Repo {name: $repo}) DETACH DELETE r",
    ]) { try { run(cypher, name); } catch { /* keep the first error */ } }
    throw err;
  }
  return { jobs: rows.jobs.length, versions: rows.versions.length, uses: rows.uses.length + rows.nested.length };
}

onmessage = async (ev) => {
  const msg = ev.data;
  try {
    if (msg.type === "load") {
      await load(msg.url);
    } else if (msg.type === "add") {
      const t0 = performance.now();
      const added = add(msg);
      postMessage({ type: "result", id: msg.id, columns: [], rows: [added], ms: performance.now() - t0 });
    } else if (msg.type === "query") {
      const t0 = performance.now();
      const env = run(msg.cypher, msg.params);
      postMessage({ type: "result", id: msg.id, columns: env.columns, rows: env.rows, ms: performance.now() - t0 });
    }
  } catch (err) {
    postMessage({ type: msg.type === "load" ? "fatal" : "result", id: msg.id, error: String(err.message || err) });
  }
};
