// A worker of its own that reads one repository from GitHub (read.js).
//
// The files it reads are written by strangers. It has no access to the page or
// to the graph: it gets a repository name and gives back plain facts. If a file
// ever made it hang, the page stops this worker, and the graph is untouched.
import { GitHubError, github } from "./github.js";
import { readLive } from "./read.js";

const waiting = new Map();
let nextId = 1;

// "Which of these does the graph already hold?" The page asks Relate and answers.
const known = (keys) => new Promise((resolve) => {
  const id = nextId++;
  waiting.set(id, resolve);
  postMessage({ type: "known", id, keys });
});

onmessage = async (ev) => {
  const m = ev.data;
  if (m.type === "known") {
    const resolve = waiting.get(m.id);
    waiting.delete(m.id);
    if (resolve) resolve(Array.isArray(m.keys) ? m.keys : []);
    return;
  }
  if (m.type !== "read") return;
  const gh = github();
  try {
    const result = await readLive(m.repo, { gh, known, progress: (text) => postMessage({ type: "progress", text }) });
    postMessage({ type: "done", ...result, state: gh.state });
  } catch (err) {
    const ours = err instanceof GitHubError;
    postMessage({ type: "error", kind: ours ? err.kind : "failed", message: String((err && err.message) || err), reset: (ours && err.reset) || null, state: gh.state });
  }
};
