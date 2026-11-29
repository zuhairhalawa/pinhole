// Runs the browser's repository reader (web/live/read.js) against a pretend GitHub.
// Input on stdin: { ask, heads: {"owner/repo": sha}, refs: {"owner/repo@ref": sha},
//                   files: {"owner/repo@ref:path": text}, known: [keys], remaining, limits }
// Output: what readLive() returns (or its error), and every request that was made.
import { readFileSync } from "node:fs";
import { github } from "../web/live/github.js";
import { LIMITS, readLive } from "../web/live/read.js";

const world = JSON.parse(readFileSync(0, "utf8"));
const requests = [];
let remaining = world.remaining ?? 60;
const shaToRef = (repo, ref) => Object.entries(world.refs).find(([k, v]) => k.startsWith(repo + "@") && v === ref)?.[0].slice(repo.length + 1) ?? ref;
const reply = (status, body, headers = {}) => new Response(body, { status, headers });

async function fakeFetch(url, options) {
  requests.push(url);
  if (options.credentials !== "omit" || options.referrerPolicy !== "no-referrer") throw new Error("a request must not carry cookies or a referrer");
  const u = new URL(url), rate = () => ({ "x-ratelimit-remaining": String(remaining), "x-ratelimit-reset": "1900000000" });
  if (u.origin === "https://api.github.com") {
    if (remaining <= 0) return reply(403, "{}", rate());
    remaining -= 1;
    let m = /^\/repos\/([^/]+\/[^/]+)\/commits\/(.+)$/.exec(decodeURIComponent(u.pathname));
    if (m) {
      const sha = m[2] === "HEAD" ? world.heads[m[1]] : world.refs[`${m[1]}@${m[2]}`];
      return sha ? reply(200, sha, rate()) : reply(404, "{}", rate());
    }
    m = /^\/repos\/([^/]+\/[^/]+)\/contents\/(.+)$/.exec(decodeURIComponent(u.pathname));
    if (m) {
      const prefix = `${m[1]}@${u.searchParams.get("ref")}:${m[2]}/`;
      const names = Object.keys(world.files).filter((k) => k.startsWith(prefix) && !k.slice(prefix.length).includes("/")).map((k) => k.slice(prefix.length));
      if (!names.length) return reply(404, "{}", rate());
      const list = names.map((name) => ({ name, type: "file", size: world.files[prefix + name].length, path: `${m[2]}/${name}`,
        html_url: `https://github.com/${world.spelling?.[m[1]] ?? m[1]}/blob/${u.searchParams.get("ref")}/${m[2]}/${name}` }));
      return reply(200, JSON.stringify(list.concat(world.extra_entries ?? [])), rate());
    }
    return reply(404, "{}", rate());
  }
  if (u.origin === "https://raw.githubusercontent.com") {
    const m = /^\/([^/]+\/[^/]+)\/(.+)$/.exec(decodeURIComponent(u.pathname));
    // The ref may hold slashes: try every split, as GitHub does.
    const parts = m[2].split("/");
    for (let i = 1; i < parts.length; i++) {
      const ref = parts.slice(0, i).join("/"), path = parts.slice(i).join("/");
      const text = world.files[`${m[1]}@${shaToRef(m[1], ref)}:${path}`] ?? world.files[`${m[1]}@${ref}:${path}`];
      if (text !== undefined) return reply(200, text);
    }
    return reply(404, "not found");
  }
  throw new Error("request to a host that is not allowed: " + u.origin);
}

const gh = github(fakeFetch), steps = [];
let out;
try {
  const result = await readLive(world.ask, { gh, known: async (keys) => keys.filter((k) => (world.known ?? []).includes(k)),
    progress: (t) => steps.push(t), limits: { ...LIMITS, ...(world.limits ?? {}) } });
  out = { ok: true, ...result };
} catch (err) {
  out = { ok: false, kind: err.kind ?? null, message: String(err.message), reset: err.reset ?? null };
}
process.stdout.write(JSON.stringify({ ...out, requests, state: gh.state, steps: steps.length }));
