// Reads one public repository from GitHub: its workflow files, then every action
// and reusable workflow they call that the graph does not hold yet, and what
// those call. This is pinhole/collect.py for one repository, in JavaScript.
//
// It costs 2 API requests, plus one for each new tag or branch written in the
// repository's own files (to learn the commit it points to today).
import { byCodePoint } from "./order.js";
import { parseAction, parseWorkflow } from "./parse.js";
import { GitHubError, repoName } from "./github.js";

export const LIMITS = {
  depth: 6,         // as pinhole/collect.py MAX_DEPTH
  workflows: 300,   // workflow files of one repository
  definitions: 400, // actions and reusable workflows read in one go
  resolve: 30,      // tags and branches looked up for "pin to"
  reserve: 5,       // API requests always left over for the next repository
  parallel: 6,
};

const SHA = /^[0-9a-f]{40}$/;

async function pool(items, size, work) {
  const out = new Array(items.length);
  let next = 0;
  await Promise.all(Array.from({ length: Math.min(size, items.length) }, async () => {
    while (next < items.length) { const i = next++; out[i] = await work(items[i], i); }
  }));
  return out;
}

/** Git paths to try for one action or reusable workflow. */
function candidates(item) {
  if (item.reusable) return [item.path];
  const base = item.path ? `${item.path}/` : "";
  return [`${base}action.yml`, `${base}action.yaml`, `${base}Dockerfile`];
}

/** Turn one `uses` fact into something to read. Sets use.key for local ones. */
export function itemFor(use, hostRepo, hostRef, remote) {
  if (use.kind === "action" || use.kind === "reusable") {
    return { key: use.key, name: use.name, repo: use.repo, path: use.path, ref: use.ref, pinned: use.pinned, reusable: use.kind === "reusable" };
  }
  if (use.kind === "local") {
    // "./x" points at the checked-out workspace. In a file of the scanned
    // repository itself that is the repository. In another repository's file it
    // depends on the caller, so we cannot know it. A job-level
    // "./.github/workflows/x.yml" always stays in the same repository.
    if (remote && !(use.reusable && use.step === 0)) return null;
    const name = use.path ? `${hostRepo}/${use.path}` : hostRepo, key = `${name}@${hostRef}`;
    use.key = key;
    use.name = name;
    return { key, name, repo: hostRepo, path: use.path, ref: hostRef, pinned: true, reusable: use.reusable, local: true };
  }
  return null;   // docker images are leaves
}

/** The fact record for one action or reusable workflow, read from GitHub. */
async function record(item, gh, budget) {
  const rec = {
    key: item.key, name: item.name, repo: item.repo, path: item.path, ref: item.ref, pinned: item.pinned,
    local: Boolean(item.local), kind: item.reusable ? "reusable" : "action", resolved: null,
    found: false, runtime: "unknown", uses: [], secrets: [], unresolved: 0,
  };
  if (!repoName(item.repo)) return rec;
  let at = item.ref;
  if (!item.local && !item.pinned && budget.take()) {
    rec.resolved = await gh.commit(item.repo, item.ref);
    if (rec.resolved) at = rec.resolved;
  }
  for (const path of candidates(item)) {
    const text = await gh.file(item.repo, at, path);
    if (!text) continue;
    if (path.endsWith("Dockerfile")) { rec.found = true; rec.runtime = "docker"; break; }
    if (item.reusable) {
      const facts = parseWorkflow(text);
      if (facts) {
        const secrets = new Set();
        for (const job of facts.jobs) {
          rec.uses.push(...job.uses);
          for (const s of job.secrets) secrets.add(s);
          rec.unresolved += job.unresolved;
        }
        Object.assign(rec, { found: true, runtime: "workflow", secrets: Array.from(secrets).sort(byCodePoint) });
      }
    } else {
      const facts = parseAction(text);
      if (facts) Object.assign(rec, { found: true, runtime: facts.runtime, uses: facts.uses });
    }
    if (rec.found) break;
  }
  if (rec.found && item.pinned && !item.local && SHA.test(item.ref)) rec.resolved = item.ref;
  return rec;
}

/**
 * Read one repository.
 *   gh        the client from github.js
 *   known     async (keys) => the keys the graph already holds as Version nodes
 *   progress  (text) => void
 * Returns { repo, actions, notes }: the same records a snapshot holds, for one repository.
 */
export async function readLive(asked, { gh, known, progress = () => {}, limits = LIMITS }) {
  const name = repoName(asked);
  if (!name) throw new GitHubError("name", "Write a repository as owner/name.");

  progress("Asking GitHub for the newest commit");
  const oid = await gh.commit(name, "HEAD");
  if (!oid) throw new GitHubError("missing", `GitHub shows no public repository called ${name}.`);

  progress("Listing the workflow files");
  const listing = await gh.list(name, oid, ".github/workflows");
  const files = (listing || []).filter((e) => e && e.type === "file" && typeof e.name === "string" && /\.ya?ml$/.test(e.name));
  // GitHub spells the name its own way in the links it returns: keep that spelling.
  const spelled = files.map((e) => /^https:\/\/github\.com\/([^/]+\/[^/]+)\/blob\//.exec(e.html_url || "")).find(Boolean);
  const repo = { repo: (spelled && repoName(spelled[1])) || name, stars: 0, oid, committed: null, workflows: [], unreadable: 0 };
  const notes = { skipped_workflows: Math.max(0, files.length - limits.workflows), skipped_definitions: 0, unresolved_refs: 0 };

  const wanted = files.slice(0, limits.workflows);
  let done = 0;
  const read = await pool(wanted, limits.parallel, async (e) => {
    const text = e.size > 1_000_000 ? null : await gh.file(name, oid, `.github/workflows/${e.name}`);
    const facts = text ? parseWorkflow(text) : null;
    progress(`Reading workflow files: ${++done} of ${wanted.length}`);
    return facts ? { ...facts, path: `.github/workflows/${e.name}` } : null;
  });
  repo.workflows = read.filter(Boolean);
  repo.unreadable = read.length - repo.workflows.length;

  // Tags and branches are looked up for "pin to" only while GitHub's limit allows it.
  const budget = {
    left: limits.resolve,
    take() {
      const room = gh.state.remaining === null || gh.state.remaining > limits.reserve;
      if (this.left > 0 && room) { this.left -= 1; return true; }
      notes.unresolved_refs += 1;
      return false;
    },
  };
  const none = { take: () => false };

  const actions = new Map(), have = new Set();
  let frontier = new Map();
  for (const wf of repo.workflows) for (const job of wf.jobs) for (const use of job.uses) {
    const it = itemFor(use, repo.repo, oid, false);
    if (it && !frontier.has(it.key)) frontier.set(it.key, { ...it, own: true });
  }
  // A file of this repository: a local action, or the repository called by its own name.
  const mine = (rec) => rec.local || rec.repo.toLowerCase() === repo.repo.toLowerCase();
  let depth = 0, total = 0;
  while (frontier.size && depth < limits.depth) {
    depth += 1;
    for (const key of await known(Array.from(frontier.keys()))) have.add(key);
    let todo = Array.from(frontier.values()).filter((it) => !have.has(it.key));
    if (total + todo.length > limits.definitions) {
      notes.skipped_definitions += total + todo.length - limits.definitions;
      todo = todo.slice(0, Math.max(0, limits.definitions - total));
    }
    total += todo.length;
    let n = 0;
    const got = await pool(todo, limits.parallel, async (it) => {
      // Only a reference written in this repository's own files gets a commit to pin to.
      const rec = await record(it, gh, it.own ? budget : none);
      progress(`Reading what the workflows call, step ${depth}: ${++n} of ${todo.length}`);
      return rec;
    });
    for (const rec of got) actions.set(rec.key, rec);
    const next = new Map();
    for (const rec of got) for (const use of rec.uses) {
      const it = itemFor(use, rec.repo, rec.ref, !rec.local);
      if (it === null) { if (use.kind === "local" || use.kind === "dynamic") rec.unresolved += 1; }
      else if (!actions.has(it.key) && !have.has(it.key) && !next.has(it.key)) next.set(it.key, { ...it, own: mine(rec) });
    }
    frontier = next;
  }
  return { repo, actions: Array.from(actions.values()).sort((a, b) => byCodePoint(a.key, b.key)), notes };
}
