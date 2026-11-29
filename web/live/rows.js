// The rows of the load statements for one repository that was read live.
// This is rows() in pinhole/build.py and rows_for() in pinhole/live.py, in
// JavaScript. tests/test_live_browser.py compares the two on the same records.
import { byCodePoint } from "./order.js";

/** Who can move a container image tag: the namespace of the image. */
export function imageOwner(name) {
  const parts = (name.startsWith("docker://") ? name.slice("docker://".length) : name).split("/");
  if (parts.length >= 3) return parts[1];                  // registry/namespace/image
  if (parts.length === 2) return parts[0].includes(".") ? parts[1] : parts[0];   // namespace/image, or registry/image
  return "library";                                        // an official Docker Hub image
}

// not declared: the repository default applies (may be write)
const token = (writes) => (writes === null || writes === undefined ? "default" : writes.length ? "write" : "read");
const ownerRepo = (name) => name.split("/").slice(0, 2).join("/");
const by = (field) => (a, b) => byCodePoint(a[field], b[field]);

export function rowsFor(repo, actions, readAt) {
  const versions = new Map();
  const want = (use) => {
    const key = use.key;
    if (!key) return null;
    if (!versions.has(key)) {
      if (use.kind === "docker") {
        versions.set(key, { id: key, name: "docker://" + use.name, ref: use.ref, pinned: use.pinned, runtime: "image", kind: "image",
          found: true, local: false, resolved: null, repo: null, publisher: null });
      } else {
        const home = ownerRepo(use.name);
        versions.set(key, { id: key, name: use.name, ref: key.slice(key.lastIndexOf("@") + 1), pinned: use.pinned, runtime: "unknown",
          kind: use.reusable || use.kind === "reusable" ? "reusable" : "action", found: false, local: use.kind === "local", resolved: null,
          repo: home, publisher: home.split("/")[0] });
      }
    }
    return key;
  };

  const repos = [{ name: repo.repo, stars: repo.stars || 0, commit: repo.oid, committed: repo.committed ?? null, publisher: repo.repo.split("/")[0],
    read_at: readAt, unreadable_files: repo.unreadable || 0 }];
  const workflows = [], jobs = [], secrets = new Map(), reads = [], uses = [], nested = [];
  for (const wf of repo.workflows) {
    const wid = `${repo.repo}:${wf.path}`;
    workflows.push({ id: wid, repo: repo.repo, path: wf.path, name: wf.name, triggers: wf.triggers });
    for (const job of wf.jobs) {
      const jid = `${wid}#${job.id}`;
      jobs.push({ id: jid, wf: wid, name: job.id, line: job.line, token: token(job.token_writes), token_writes: job.token_writes || [],
        secret_count: job.secrets.length, inherits_secrets: job.inherits_secrets, unresolved: job.unresolved || 0 });
      for (const s of job.secrets) {
        const sid = `${repo.repo}:${s}`;
        secrets.set(sid, { id: sid, name: s, repo: repo.repo });
        reads.push({ job: jid, secret: sid });
      }
      for (const use of job.uses) {
        const key = want(use);
        if (key) uses.push({ src: jid, dst: key, step: use.step, line: use.line, raw: use.raw });
      }
    }
  }
  for (const a of actions) {
    if (!versions.has(a.key)) {
      // reached only through another action
      versions.set(a.key, { id: a.key, name: a.name, ref: a.ref, pinned: a.pinned, kind: a.kind, local: a.local, repo: a.repo,
        publisher: a.repo.split("/")[0], runtime: "unknown", found: false, resolved: null });
    }
    Object.assign(versions.get(a.key), { runtime: a.runtime, found: a.found, resolved: a.resolved, kind: a.kind, unresolved: a.unresolved || 0 });
    for (const use of a.uses) {
      const key = want(use);
      if (key) nested.push({ src: a.key, dst: key, step: use.step, line: use.line, raw: use.raw });
    }
  }
  const versionRows = Array.from(versions.values()).sort(by("id"));
  const actionRows = new Map();
  for (const v of versionRows) {
    v.owner = (v.publisher || imageOwner(v.name)).toLowerCase();
    v.home = v.repo ? v.repo.toLowerCase() : null;          // repository holding its file
    if (v.unresolved === undefined) v.unresolved = 0;
    if (!actionRows.has(v.name)) actionRows.set(v.name, { name: v.name, kind: v.kind, runtime: v.runtime, repo: v.repo, publisher: v.publisher });
    if (v.runtime !== "unknown") actionRows.get(v.name).runtime = v.runtime;
  }
  const actionList = Array.from(actionRows.values()).sort(by("name"));
  const publishers = Array.from(new Set([repos[0].publisher, ...actionList.map((a) => a.publisher).filter(Boolean)])).sort(byCodePoint);
  return {
    publishers: publishers.map((name) => ({ name })),
    repos, workflows, jobs,
    secrets: Array.from(secrets.values()).sort(by("id")),
    reads,
    actions: actionList,
    versions: versionRows,
    uses, nested,
  };
}
