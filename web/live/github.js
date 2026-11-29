// The only place that talks to GitHub. No key, no cookie, no header that could
// identify the visitor. Two fixed hosts, and nothing else:
//   api.github.com               the commit of a branch or tag, and the list of workflow files
//   raw.githubusercontent.com    the text of one file at one commit
// Without a key GitHub allows 60 API requests per hour for one network. File
// texts do not count against that.
export const API = "https://api.github.com";
export const RAW = "https://raw.githubusercontent.com";
export const MAX_BYTES = 1_000_000;   // one file
const TIMEOUT_MS = 15_000;

export class GitHubError extends Error {
  constructor(kind, message, extra = {}) { super(message); this.kind = kind; Object.assign(this, extra); }
}

// Names come from the visitor and from files written by strangers. Only plain
// repository names, refs and paths are ever put into a URL.
const NAME = /^[A-Za-z0-9_.-]{1,100}$/;
const REF = /^[A-Za-z0-9_.\-+/]{1,200}$/;
const SEGMENT = /^[^\x00-\x1f\x7f\\?#%]{1,200}$/;

/** "owner/repo" if the text is a plain repository name (a github.com link is accepted too). */
export function repoName(text) {
  const t = String(text).trim().replace(/^https?:\/\/github\.com\//i, "").replace(/\.git$/i, "").replace(/\/+$/, "");
  const parts = t.split("/");
  if (parts.length !== 2 || !parts.every((p) => NAME.test(p) && p !== "." && p !== "..")) return null;
  return `${parts[0]}/${parts[1]}`;
}

export const safeRef = (ref) => typeof ref === "string" && REF.test(ref) && !ref.includes("..") && !ref.startsWith("/") && !ref.endsWith("/") && !ref.includes("//");

export function safePath(path) {
  if (typeof path !== "string" || !path || path.length > 400) return false;
  return path.split("/").every((s) => SEGMENT.test(s) && s !== "." && s !== "..");
}

const encode = (path) => path.split("/").map(encodeURIComponent).join("/");

async function capped(res) {
  const declared = Number(res.headers.get("content-length") || 0);
  if (declared > MAX_BYTES) return null;
  if (!res.body || !res.body.getReader) { const t = await res.text(); return t.length > MAX_BYTES ? null : t; }
  const reader = res.body.getReader(), chunks = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > MAX_BYTES) { await reader.cancel(); return null; }
    chunks.push(value);
  }
  const all = new Uint8Array(size);
  let at = 0;
  for (const c of chunks) { all.set(c, at); at += c.byteLength; }
  return new TextDecoder("utf-8").decode(all);
}

/** A small GitHub client. `fetchFn` is replaced by a fake in the tests. */
export function github(fetchFn = (...a) => fetch(...a)) {
  const state = { calls: 0, files: 0, remaining: null, reset: null };

  async function get(url, host, accept) {
    const stop = new AbortController(), timer = setTimeout(() => stop.abort(), TIMEOUT_MS);
    let res;
    try {
      res = await fetchFn(url, { headers: accept ? { Accept: accept } : {}, credentials: "omit", referrerPolicy: "no-referrer", redirect: "follow", signal: stop.signal });
    } catch (err) {
      throw new GitHubError("network", `GitHub could not be reached (${stop.signal.aborted ? "no answer in time" : err.message || err}).`);
    } finally {
      clearTimeout(timer);
    }
    // A renamed repository is answered with a redirect. It must stay on the same host.
    if (res.url && new URL(res.url).origin !== host) throw new GitHubError("network", "GitHub sent the request to another site. It was not followed.");
    return res;
  }

  /** One API request. Returns the Response, or null for "not found". */
  async function api(path, accept = "application/vnd.github+json") {
    state.calls += 1;
    const res = await get(API + path, API, accept);
    const left = res.headers.get("x-ratelimit-remaining"), reset = res.headers.get("x-ratelimit-reset");
    if (left !== null && left !== "") state.remaining = Number(left);
    if (reset) state.reset = Number(reset);
    if (res.status === 404) return null;
    if ((res.status === 403 || res.status === 429) && (state.remaining === 0 || res.headers.get("retry-after"))) {
      throw new GitHubError("limit", "GitHub's limit for requests without a key is used up for this network.", { reset: state.reset });
    }
    if (res.status === 409) throw new GitHubError("empty", "This repository has no commit yet.");
    if (!res.ok) throw new GitHubError("network", `GitHub answered with status ${res.status}.`);
    return res;
  }

  return {
    state,
    /** The commit a branch, tag or HEAD points to, or null. One API request. */
    async commit(repo, ref) {
      if (!repoName(repo) || !(ref === "HEAD" || safeRef(ref))) return null;
      const res = await api(`/repos/${repo}/commits/${encode(ref)}`, "application/vnd.github.sha");
      const sha = res ? (await res.text()).trim() : "";
      return /^[0-9a-f]{40}$/.test(sha) ? sha : null;
    },
    /** The files of one folder at one commit, or null when the folder is not there. One API request. */
    async list(repo, sha, folder) {
      const res = await api(`/repos/${repo}/contents/${encode(folder)}?ref=${sha}`);
      const body = res ? await res.json() : null;
      return Array.isArray(body) ? body : null;
    },
    /** The text of one file, or null (missing, too long, or a name that is not plain). */
    async file(repo, ref, path) {
      if (!repoName(repo) || !safeRef(ref) || !safePath(path)) return null;
      state.files += 1;
      const res = await get(`${RAW}/${repo}/${encode(ref)}/${encode(path)}`, RAW);
      if (res.status === 429) throw new GitHubError("limit", "GitHub is slowing down file downloads for this network. Try again in a few minutes.", { reset: null });
      if (!res.ok) return null;
      return capped(res);
    },
  };
}
