// Runs Relate (WebAssembly) in a worker so the page stays responsive.
// The worker loads the same load plan that `pinhole build` runs natively.
import init, { RelateDb } from "./vendor/relate/relate.js";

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

onmessage = async (ev) => {
  const msg = ev.data;
  try {
    if (msg.type === "load") {
      await load(msg.url);
    } else if (msg.type === "query") {
      const t0 = performance.now();
      const env = run(msg.cypher, msg.params);
      postMessage({ type: "result", id: msg.id, columns: env.columns, rows: env.rows, ms: performance.now() - t0 });
    }
  } catch (err) {
    postMessage({ type: msg.type === "query" ? "result" : "fatal", id: msg.id, error: String(err.message || err) });
  }
};
