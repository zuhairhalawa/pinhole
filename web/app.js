// Pinhole web demo. Every answer is Cypher run by Relate (WebAssembly) in a worker.
// queries.json is generated from pinhole/queries.py, so the page, the CLI and the
// MCP server run the same query text.

import { repoName } from "./live/github.js";

const $ = (id) => document.getElementById(id);
const worker = new Worker("worker.js", { type: "module" });
const pending = new Map();
let nextId = 1;
let Q = {};
const state = { ready: false, snapshot: "", lastRepo: "", lastTag: "", openPath: 0, pendingCypher: "", map: null, lists: {},
  baked: new Map(), queue: [], share: 0, check: null,
  // Reading a repository from GitHub: the statements (data/live.json), what was read in this tab, and how to stop a read.
  live: null, liveRepos: new Map(), stopRead: null, statusBase: "" };
const VIEWS = ["repo", "tag", "fix", "cypher"];
let PREFERRED = ["nodejs/node", "twbs/bootstrap", "a2ui-project/a2ui", "relatedb/relate", "electron/electron"];
const still = matchMedia("(prefers-reduced-motion: reduce)");

function send(cypher, params) {
  return new Promise((resolve, reject) => {
    const id = nextId++;
    pending.set(id, { resolve, reject });
    worker.postMessage({ type: "query", id, cypher, params: params || null });
  });
}

// While the graph is still loading, the first screen is answered from data/first.json:
// the same queries, run by Relate when the page data was built. Everything else waits.
const key = (cypher, params) => `${cypher.trim()}|${JSON.stringify(Object.entries(params || {}).sort())}`;
function query(cypher, params) {
  if (state.ready) return send(cypher, params);
  const rows = state.baked.get(key(cypher, params));
  if (rows) return Promise.resolve({ rows, ms: null, baked: true });
  return new Promise((resolve, reject) => state.queue.push(() => send(cypher, params).then(resolve, reject)));
}

worker.onmessage = (ev) => {
  const m = ev.data;
  if (m.type === "progress") {
    const share = state.share = m.total > 1 ? Math.round((100 * m.done) / m.total) : 0;
    $("engine").textContent = m.total > 1 ? `${m.text} Step ${m.done} of ${m.total}.` : m.text;
    $("status").textContent = first ? "" : `Relate is loading the graph in this tab: ${share}%.`;
    $("bootfill").style.width = $("rule").style.width = `${share}%`;
    $("bar").setAttribute("aria-valuenow", String(share));
    const note = $("loading");
    if (note) note.textContent = `Relate is loading the graph: ${share}%`;
  } else if (m.type === "ready") {
    state.snapshot = m.snapshot;
    state.statusBase = `Relate runs in this tab as WebAssembly: ${num(m.nodes)} nodes, ${num(m.rels)} relationships, ` +
      `loaded in ${(m.ms / 1000).toFixed(1)} s. No server.`;
    statusNote();
    ready();
  } else if (m.type === "fatal") {
    $("boot").hidden = false;
    $("engine").replaceChildren(el("b", {}, "Relate could not start. "), m.error);
    $("status").textContent = "Relate could not start.";
    for (const v of VIEWS) $(`view-${v}`).hidden = true;
  } else if (m.type === "result") {
    const p = pending.get(m.id);
    pending.delete(m.id);
    if (m.error) p.reject(new Error(m.error));
    else p.resolve(m);
  }
};

// ------------------------------------------------------------------ small helpers

function make(node, attrs, kids) {
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (k === "style") node.style.cssText = v;   // not an attribute: the page's content policy forbids inline styles
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat(3)) {
    if (kid == null || kid === false) continue;
    node.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return node;
}
const el = (tag, attrs, ...kids) => make(document.createElement(tag), attrs, kids);
const svg = (tag, attrs, ...kids) => make(document.createElementNS("http://www.w3.org/2000/svg", tag), attrs, kids);
const code = (text, title) => el("code", { title }, text);

const num = (n) => Number(n || 0).toLocaleString("en-US");
const pct = (a, b) => (b ? `${((100 * a) / b).toFixed(1)}%` : "n/a");
const count = (n, one, many) => `${num(n)} ${n === 1 ? one : many || one + "s"}`;
const repos = (n) => count(n, "repository", "repositories");
const arrow = () => svg("svg", { width: 22, height: 12, viewBox: "0 0 22 12", "aria-hidden": "true" },
  svg("path", { d: "M0 6h19M14 1l5 5-5 5", fill: "none", stroke: "currentColor", "stroke-width": 2.2 }));

const bare = (id) => id.replace(/^docker:\/\//, "");
const isPinned = (id) => /@[0-9a-f]{40}$/.test(id) || /@sha256:[0-9a-f]{64}$/.test(id);
const kindOf = (id) => (id.startsWith("docker://") ? "image" : id.includes("/.github/workflows/") ? "workflow" : "action");
const base = (path) => path.slice(path.lastIndexOf("/") + 1);

function short(id) {
  const b = bare(id), at = b.lastIndexOf("@");
  if (at < 0) return b;
  const ref = b.slice(at + 1);
  if (/^[0-9a-f]{40}$/.test(ref)) return `${b.slice(0, at)}@${ref.slice(0, 7)}`;
  if (/^sha256:[0-9a-f]{64}$/.test(ref)) return `${b.slice(0, at)}@${ref.slice(0, 14)}`;
  return b;
}

// "owner/action@v4" -> ["owner/action", "v4"]; "docker://host/image:v1" -> ["docker://host/image", "v1"]
function split(id) {
  const at = id.lastIndexOf("@");
  if (at >= 0) return [id.slice(0, at), id.slice(at + 1)];
  const colon = id.lastIndexOf(":");
  return colon > id.lastIndexOf("/") ? [id.slice(0, colon), id.slice(colon + 1)] : [id, "latest"];
}
const tagWord = (id) => (/^(main|master|dev|develop|trunk|next|stable|release\/.*)$/i.test(split(id)[1]) ? "branch" : "tag");

function what(id) {
  const kind = kindOf(id);
  const thing = kind === "image" ? "a container image" : kind === "workflow" ? "a reusable workflow" : "an action";
  if (isPinned(id)) return `${thing}, pinned ${kind === "image" ? "by digest" : "to a commit"}`;
  return `${thing}, named by a ${kind === "image" ? "tag" : "tag or branch"}`;
}

// Where the next reference is written: the workflow file for the first step,
// the file of the action or reusable workflow before it for the others.
function written(m, i) {
  const line = m.lines && m.lines[i] != null ? `, line ${m.lines[i]}` : "";
  if (i === 0) return { text: `written in ${base(m.workflow)}${line}`, title: m.workflow };
  const before = m.path[i - 1];
  if (kindOf(before) === "workflow") return { text: `written in ${base(split(before)[0])}${line}`, title: short(before) };
  return { text: `written in that action's file${line}`, title: short(before) };
}

const link = (view, arg) => `#${view}${arg ? "=" + encodeURIComponent(arg).replace(/%2F/g, "/").replace(/%40/g, "@").replace(/%3A/g, ":") : ""}`;

function parseHash() {
  const raw = location.hash.slice(1), eq = raw.indexOf("=");
  const view = eq < 0 ? raw : raw.slice(0, eq);
  let arg = "";
  try { arg = eq < 0 ? "" : decodeURIComponent(raw.slice(eq + 1)); } catch { arg = ""; }
  return { view: VIEWS.includes(view) ? view : "repo", arg };
}

// Put literal values where a fixed query has $parameters, so it can be edited and run by hand.
function inline(text, params) {
  const lit = (v) => (Array.isArray(v) ? `[${v.map(lit).join(", ")}]` : typeof v === "string" ? `'${v.replace(/\\/g, "\\\\").replace(/'/g, "\\'")}'` : String(v));
  return text.trim().replace(/\$([a-z_]+)/g, (all, name) => (params && name in params ? lit(params[name]) : all));
}

function openInCypher(name, params, label = "Open the query in Cypher") {
  return el("a", { class: "end", href: "#cypher", onclick: () => { state.pendingCypher = inline(Q[name], params); } }, label, arrow());
}

function table(rows, columns, numeric = []) {
  if (!rows.length) return el("p", { class: "dim" }, "No rows.");
  columns = columns || Object.keys(rows[0]);
  const cell = (v) => (v == null ? "–" : Array.isArray(v) ? v.map((x) => short(String(x))).join(", then ") : typeof v === "number" ? num(v) : typeof v === "boolean" ? (v ? "yes" : "no") : short(String(v)));
  return el("div", { class: "scroll", tabindex: "0", role: "group", "aria-label": "Result table" },
    el("table", {},
      el("thead", {}, el("tr", {}, columns.map((c) => el("th", { class: numeric.includes(c) ? "n" : null, scope: "col" }, c.replaceAll("_", " "))))),
      el("tbody", {}, rows.map((r) => el("tr", {}, columns.map((c) => el("td", { class: numeric.includes(c) ? "n" : null }, cell(r[c]))))))));
}

function more(summary, ...body) {
  return el("details", { class: "more" }, el("summary", {}, el("span", {}, summary), el("span", { class: "end", "data-closed": "Show", "data-open": "Hide" })), el("div", { class: "body" }, body));
}

// Only the newest request for a view may paint it: a slower, older one must not replace it.
async function guard(out, fn) {
  const ticket = (out.ticket = (out.ticket || 0) + 1);
  if (out.children.length) out.classList.add("busy");
  else out.replaceChildren(el("p", { class: "wait" }, state.ready ? "Asking Relate…" : "Relate is still loading the graph. The answer comes right after."));
  let nodes, after = null;
  try {
    nodes = (await fn((cb) => { after = cb; })).flat(2).filter(Boolean);
  } catch (err) {
    nodes = [el("p", { class: "err" }, el("b", {}, "The query failed. "), err.message)];
  }
  if (out.ticket !== ticket) return;
  out.classList.remove("busy");
  out.replaceChildren(...nodes);
  if (after) after(() => out.ticket === ticket);
  out.dataset.done = String(ticket);
}

async function once(key, fn) {
  if (!(key in state.lists)) state.lists[key] = fn();
  return state.lists[key];
}

// ------------------------------------------------------------------ one path, drawn as a line

function pathFigure(repo, m) {
  const items = [el("li", { class: "stop job" },
    el("span", { class: "dot" }),
    el("div", { class: "lbl" }, code(m.job), el("small", {}, `a job in ${repo}`),
      m.privileged ? el("b", {}, "can read secrets or write") : null),
    edge(m, 0))];
  m.path.forEach((id, i) => {
    const last = i === m.path.length - 1, pinned = isPinned(id);
    const lbl = el("div", { class: "lbl" }, code(short(id), bare(id)), el("small", {}, what(id)),
      pinned ? null : el("b", {}, last ? `Its owner can move the ${tagWord(id)}.` : "It can move too."));
    if (last) lbl.append(el("span", { class: "reach", "data-tag": id }));
    items.push(el("li", { class: `stop ${pinned ? "pinned" : "moving"}` }, el("span", { class: "dot" }), last && !pinned ? dashes() : null, lbl, last ? null : edge(m, i + 1)));
  });
  const stops = ["the job " + m.job, ...m.path.map((id) => `${short(id)} (${isPinned(id) ? "pinned" : "can move"})`)];
  // Up to three stops fit side by side; a longer path runs top to bottom.
  return el("ol", { class: `path${items.length > 3 ? " long" : ""}`, "aria-label": `Path: ${stops.join(", then ")}` }, items);
}

// After a tag that can move, the line goes on as fading dashes: what runs next is not fixed.
function dashes() {
  return svg("svg", { class: "dashes", width: 270, height: 12, viewBox: "0 0 270 12", "aria-hidden": "true" },
    [1, 1, .85, .65, .45, .28, .14].map((opacity, i) => svg("rect", { x: i * 40, y: 0, width: 26, height: 12, fill: "var(--orange)", opacity })));
}

function edge(m, i) {
  const w = written(m, i);
  const prop = m.lines && m.lines[i] != null ? ` {line: ${m.lines[i]}}` : "";
  return el("div", { class: "edge" }, el("span", { title: w.title }, w.text), el("code", {}, `[:USES${prop}]`));
}

function glyph(m) {
  const n = m.path.length + 1, step = 27, w = 16 + (n - 1) * step;
  const dots = [svg("circle", { cx: 8, cy: 9, r: 5.5, fill: "var(--paper)", stroke: "var(--ink)", "stroke-width": 3 })];
  m.path.forEach((id, i) => {
    const cx = 8 + (i + 1) * step;
    dots.push(isPinned(id)
      ? svg("circle", { cx, cy: 9, r: 6.5, fill: "var(--blue)" })
      : svg("circle", { cx, cy: 9, r: 5.5, fill: "var(--paper)", stroke: "var(--orange)", "stroke-width": 3 }));
  });
  return svg("svg", { class: "glyph", width: w, height: 18, viewBox: `0 0 ${w} 18`, "aria-hidden": "true" },
    svg("line", { x1: 8, y1: 9, x2: w - 8, y2: 9, stroke: "var(--blue)", "stroke-width": 4 }), dots);
}

function chain(m) {
  const ids = m.path.length > 3 ? [m.path[0], null, m.path[m.path.length - 1]] : m.path;
  const parts = [];
  ids.forEach((id, i) => {
    if (i) parts.push(", then ");
    const before = i ? m.path[m.path.length - 2] : null;
    // An action that starts its own image: say "its image tag v1", not the whole name twice.
    const own = before && i === ids.length - 1 && kindOf(id) === "image" && !isPinned(id) && bare(split(id)[0]).toLowerCase().endsWith("/" + split(before)[0].toLowerCase());
    if (own) parts.push("its image tag ", code(split(id)[1], bare(id)));
    else parts.push(id == null ? `${m.path.length - 2} more` : code(short(id), bare(id)));
  });
  return parts;
}

// ------------------------------------------------------------------ view: one repository

function showRepo(asked) {
  const out = $("view-repo");
  return guard(out, async (later) => {
    const info = (await query(Q.REPO, { repo: asked })).rows[0];
    if (!info) return [await missing(asked, "repo")];
    if (state.lastRepo !== info.repo) state.openPath = 0;
    state.lastRepo = info.repo;
    setInput(info.repo);
    const lv = state.liveRepos.get(info.repo);
    const p = { repo: info.repo, min_depth: 1 };
    const [scan, fixes, upstream, u1, u2, sum] = await Promise.all([
      query(Q.SCAN, p), query(Q.FIXES, { repo: info.repo }), query(Q.UPSTREAM, { repo: info.repo }),
      query(Q.SCAN_UNREAD, { repo: info.repo }), query(Q.JOB_UNREAD, { repo: info.repo }), once("summary", () => query(Q.SUMMARY))]);
    const unread = [...u1.rows, ...u2.rows];
    const all = [...scan.rows].sort((a, b) =>
      ((a.depth > 1 ? 0 : 1) - (b.depth > 1 ? 0 : 1)) || (b.privileged - a.privileged) || (a.in_own_files - b.in_own_files) || (b.depth - a.depth) ||
      a.workflow.localeCompare(b.workflow) || a.job.localeCompare(b.job) || a.moving.localeCompare(b.moving));
    const deep = all.filter((m) => m.depth > 1);
    const jobs = new Set(deep.map((m) => `${m.workflow} ${m.job}`)).size;
    const thing = deep.every((m) => tagWord(m.moving) === "tag") ? "a tag" : "a tag or branch";
    const scope = info.own_deep ? " in its workflow files" : "";

    let head;
    if (lv && !lv.workflows) head = [`${info.repo} has no workflow files${lv.unreadable ? " that could be read" : ""}.`];
    else if (!info.uses) head = [`${info.repo} names no action or image in its workflow files.`];
    else if (info.direct_moving === 0 && deep.length) head = [`${info.repo} pins all ${num(info.uses)} references${scope}.`, el("br"),
      `${num(jobs)} of its jobs still ${jobs === 1 ? "runs" : "run"} ${thing} that can move.`];
    else if (info.direct_moving === 0) head = [`${info.repo} pins all ${num(info.uses)} references${scope}.`, el("br"),
      unread.length ? "Nothing that could be read behind them can move." : "Nothing behind them can move."];
    else head = [`${num(info.direct_moving)} of the ${num(info.uses)} references in ${info.repo} can move.`,
      deep.length ? [el("br"), `${count(jobs, "job")} ${jobs === 1 ? "runs" : "run"} more of them behind other files.`] : null];

    const parts = [
      el("div", { class: "headline" }, el("h1", {}, head),
        el("p", { class: "meta" }, el("span", {}, `commit ${String(info.commit).slice(0, 7)}`), el("br"),
          el("span", { id: "source" }, lv ? `read from GitHub at ${clock(lv.at)}` : `snapshot ${state.snapshot}`),
          scan.baked ? [el("br"), el("span", { id: "loading" }, `Relate is loading the graph: ${state.share}%`)] : null)),
      gaps(unread.length, lv),
    ];

    const paths = el("div", { id: "paths" });
    const paint = (alive) => {
      if (!all.length) return;
      const open = Math.min(state.openPath, all.length - 1), m = all[open];
      state.lastTag = m.moving;
      const rest = all.map((d, i) => [d, i]).filter(([, i]) => i !== open);
      const shown = paths.dataset.all ? rest : rest.slice(0, 6);
      const rows = shown.map(([d, i]) => el("li", {}, el("button", { class: "rowbtn", type: "button", "data-path": i, onclick: () => { state.openPath = i; paint(alive); $("main").scrollIntoView({ block: "start" }); } },
        glyph(d), el("span", {}, "Job ", el("b", {}, d.job), " runs ", chain(d), d.privileged ? el("span", { class: "dim" }, " (can read secrets or write)") : null),
        el("span", { class: "end" }, "Show this path", arrow()))));
      if (rest.length > shown.length) rows.push(el("li", {}, el("button", { class: "rowbtn", type: "button", onclick: () => { paths.dataset.all = "1"; paint(alive); } },
        el("span", {}, `${count(rest.length - shown.length, "more path")} in ${info.repo}`), el("span", { class: "end" }, "Show all"))));
      const pattern = Q.SCAN.split("\n").find((l) => l.startsWith("MATCH p =")) || "";
      rows.push(el("li", { class: "row" }, el("span", {}, `Relate found ${all.length === 1 ? "this path" : all.length === 2 ? "both paths" : `all ${num(all.length)} paths`} with one pattern:`),
        code(pattern), el("span", { class: "ms", id: "scan-ms" }, scan.baked ? "answered when the page was built" : `${scan.ms.toFixed(0)} ms`), openInCypher("SCAN", p)));
      paths.replaceChildren(pathFigure(info.repo, m), el("ul", { class: "rows" }, rows));
      reach(paths.querySelector(".reach"), m, alive);
    };
    parts.push(paths);
    later(paint);
    // Shown before Relate was ready: ask again once it is, and say so if anything differs.
    state.check = scan.baked ? async () => {
      const live = await send(Q.SCAN, p);
      if (JSON.stringify(live.rows) !== JSON.stringify(scan.rows)) return showRepo(info.repo);
      const ms = $("scan-ms"), note = $("loading");
      if (ms) ms.textContent = `${live.ms.toFixed(0)} ms`;
      if (note) { note.previousSibling.remove(); note.remove(); }
    } : null;

    const extra = [];
    let fixBox = null;
    // An action tag has a commit to pin to. An image has none in the files: say how to get its digest.
    const withCommit = fixes.rows.some((r) => r.pin_to), image = fixes.rows.find((r) => !r.pin_to && !isAction(r.now_written));
    if (fixes.rows.length) extra.push(fixBox = more([el("b", {}, count(fixes.rows.length, "line")), " can be fixed in this repository"],
      el("p", {}, withCommit ? (lv ? `Pin each action to the commit shown. For a tag the snapshot already held, it is the commit of ${state.snapshot}: check it before you use it. ` : "Pin each action to the commit its tag pointed to in the snapshot. ") : null,
        fixes.rows.some((r) => !r.pin_to && isAction(r.now_written)) ? "Where no commit is shown, it was not looked up: open the tag on GitHub to see its commit. " : null,
        image ? ["An image is pinned by digest. Run ", el("code", { class: "cmd" }, `docker buildx imagetools inspect ${bare(image.now_written)}`), " and write ", code(`${split(bare(image.now_written))[0]}@sha256:…`), " with the digest it prints."] : null),
      table(fixes.rows.slice(0, 80).map((r) => ({ ...r, pin_to: r.pin_to || (isAction(r.now_written) ? "not looked up" : "its digest") })), withCommit ? ["file", "line", "now_written", "pin_to"] : ["file", "line", "now_written"], ["line"]),
      el("p", { class: "row" }, openInCypher("FIXES", { repo: info.repo }))));
    if (upstream.rows.length) extra.push(more([el("b", {}, count(upstream.rows.length, "line")), ` ${upstream.rows.length === 1 ? "needs" : "need"} the maintainer of another repository`],
      el("p", {}, "These lines are in another repository's file. Its maintainer can pin them, or you can pin an image by digest yourself where the action allows it."),
      table(upstream.rows.slice(0, 80), ["inside", "moving", "line", "jobs"], ["line", "jobs"]), el("p", { class: "row" }, openInCypher("UPSTREAM", { repo: info.repo }))));
    if (unread.length) extra.push(more([el("b", {}, count(unread.length, "reference")), " could not be read"], table(unread.slice(0, 40), ["reference", "why"])));
    if (fixBox && fixes.rows.length <= 8 && !deep.length) fixBox.open = true;
    if (extra.length) parts.push(el("div", { class: `rows${all.length ? " join" : ""}` }, extra));

    const s = sum.rows[0], [how, box] = measured(s);
    parts.push(el("p", { class: "stat" }, lv ? "In the snapshot, " : null, el("b", {}, `${num(s.all_own_files_pinned_but_exposed_repos)} of the ${num(s.all_own_files_pinned_repos)}`),
      " repositories that pin everything in their own files ",
      deep.length ? "have a path like this." : "still run a tag or branch that another repository's file names.",
      " A check of their workflow files alone finds none. ", how), box);
    return parts;
  });
}

// The sign under the last stop: how many repositories end at the same tag.
async function reach(slot, m, alive) {
  if (!slot) return;
  const t = (await query(Q.TAG, { uses: m.moving })).rows[0];
  if (!alive() || !slot.isConnected || !t) return;
  const word = tagWord(m.moving), via = m.path.length > 1 ? m.path[m.path.length - 2] : "";
  if (t.repos > 1) slot.replaceWith(el("a", { class: "go", id: "reach", href: link("tag", m.moving + (via ? `&via=${via}` : "")) }, `${repos(t.repos)} run this same ${word}`, arrow()));
  else slot.replaceWith(el("small", {}, `No other repository in the snapshot runs this ${word}.`));
}

// The statistics of the snapshot. They are asked once and kept, so a repository
// that is read from GitHub later is not counted in them.
const snapshotNumbers = () => Promise.all([once("summary", () => query(Q.SUMMARY)), once("flat", () => query(Q.FLAT_VS_GRAPH)),
  once("kind", () => query(Q.EXPOSED_BY_KIND)), once("owner", () => query(Q.EXPOSED_BY_OWNER))]);

// "How this was measured": a link in the sentence, and the numbers behind it right below.
function measured(s) {
  const how = el("button", { class: "linkbtn", type: "button", "aria-expanded": "false", "aria-controls": "measured" }, "How this was measured");
  const box = el("div", { class: "measured", id: "measured", hidden: true }, el("p", { class: "wait" }, "Asking Relate…"));
  how.addEventListener("click", async () => {
    box.hidden = !box.hidden;
    how.setAttribute("aria-expanded", String(!box.hidden));
    if (box.hidden || box.dataset.filled) return;
    box.dataset.filled = "1";
    const [f, k, o] = (await snapshotNumbers()).slice(1).map((r) => r.rows[0]);
    box.replaceChildren(
      el("p", {}, `The snapshot of ${state.snapshot} has ${num(s.repos)} repositories with workflow files. They are the most-starred public repositories on GitHub, each read at one fixed commit. ${pct(s.moving_uses, s.uses)} of the ${num(s.uses)} references in their workflow files name a tag or branch that can move.`),
      el("p", {}, `${num(s.all_own_files_pinned_repos)} repositories pin every reference in their own files. ${num(s.all_own_files_pinned_but_exposed_repos)} of them (${pct(s.all_own_files_pinned_but_exposed_repos, s.all_own_files_pinned_repos)}) still run a moving reference that another repository's file names.`),
      el("p", {}, `Of those, ${num(k.through_an_action_tag)} run a moving action tag and ${num(k.through_a_container_image_tag)} a moving container image tag (${num(k.through_both)} run both). In ${num(o.controlled_by_another_owner)} the moving code belongs to another owner, ${num(o.controlled_by_another_owner_not_github)} when GitHub's own actions are left out.`),
      el("p", {}, `${num(f.only_in_other_repositories)} links from a job to a moving reference exist only because of other repositories' files. The longest path has ${f.deepest} steps.`),
      el("p", {}, openInCypher("SUMMARY", null, "Open the count in Cypher")));
  });
  return [how, box];
}

// ------------------------------------------------------------------ view: if a tag moves

function showTag(arg) {
  const out = $("view-tag");
  // "#tag=<reference>", then optionally "&via=<the exact file that names it>" or "&in=<an action>".
  const [asked, ...rest] = arg.split("&");
  const opt = (name) => (rest.find((r) => r.startsWith(`${name}=`)) || "").slice(name.length + 1);
  const via = opt("via"), within = opt("in").toLowerCase();
  return guard(out, async (later) => {
    let t = (await query(Q.TAG, { uses: asked })).rows[0];
    if (!t) {
      const tags = (await query(Q.ACTION_TAGS, { action: asked })).rows;
      if (!tags.length) return [await missing(asked, "tag")];
      t = (await query(Q.TAG, { uses: tags[0].uses })).rows[0];
    }
    const [name, ref] = split(t.uses), word = tagWord(t.uses);
    setInput(bare(t.uses));
    const siblings = (await query(Q.ACTION_TAGS, { action: name })).rows;
    const others = siblings.filter((s) => s.uses !== t.uses).slice(0, 8);
    const tagRow = others.length ? el("p", { class: "tags" }, el("span", {}, `Other moving ${others.length === 1 ? "reference" : "references"} to `, code(bare(name)), ":"),
      others.map((s) => el("a", { href: link("tag", s.uses) }, `${s.ref} (${num(s.repos)})`))) : null;

    if (t.pinned) return [
      el("h1", {}, `${short(t.uses)} is pinned. It cannot move.`),
      el("p", { class: "lead" }, "A full commit or an image digest always means the same content. This view is for tags and branches, which their owner can point at other code."),
      tagRow];
    state.lastTag = t.uses;
    if (!t.repos) return [el("h1", {}, `No job in the snapshot runs ${short(t.uses)}.`), tagRow];

    const [inside, direct] = await Promise.all([query(Q.TAG_INSIDE, { uses: t.uses, limit: 12 }), query(Q.TAG_DIRECT_REPOS, { uses: t.uses, limit: 50 })]);
    const lines = inside.rows.map((r) => ({ ...r }));
    if (t.repos_naming_it_in_a_workflow) lines.push({ inside: "", repos: t.repos_naming_it_in_a_workflow });
    const open = lines.find((l) => via && l.inside === (via === "-" ? "" : via))
      || lines.find((l) => within && l.inside && split(l.inside)[0].toLowerCase() === within) || lines[0];
    // Coming from "Fix first": that row counts every version of one action together.
    const hub = within && open.inside ? (await query(Q.HUB, { uses: t.uses, action: within })).rows[0] : null;
    const p = { uses: t.uses, inside: open.inside, limit: 50 };
    const res = open.inside ? await query(Q.TAG_INSIDE_REPOS, p) : direct;
    const shown = res.rows.length, qname = open.inside ? "TAG_INSIDE_REPOS" : "TAG_DIRECT_REPOS";

    const all = t.privileged_jobs === t.jobs;
    const file = open.inside && kindOf(open.inside) === "workflow" ? base(split(open.inside)[0]) : "that action's file";
    const through = open.inside ? [code(short(open.inside), open.inside), isPinned(open.inside) ? ", a pinned commit. " : ", which can move too. ", `Line ${open.line} of ${file} names the ${word}. `] : null;
    const decides = ["Whoever can move ", code(bare(t.uses)), ` decides what ${count(t.jobs, "job")} ${t.jobs === 1 ? "starts" : "start"}.`];
    const only = lines.length === 1 && !(hub && hub.versions > 1);
    // One line holds them all: say it once. Several lines: say which one is drawn.
    const lead = el("p", { class: "lead" }, only
      ? [open.inside ? [t.repos === 1 ? "It reaches it through " : t.repos === 2 ? "Both reach it through " : "All of them reach it through ", through]
        : `${t.repos === 1 ? "It names" : "They name"} it in a workflow file of ${t.repos === 1 ? "its" : "their"} own. `, decides]
      : decides);
    const facts = el("p", {},
      t.jobs === 1 ? (all ? "The job can read a secret or has a declared write token. " : "")
        : all ? `All ${num(t.jobs)} jobs can read a secret or have a declared write token. ` : `${num(t.privileged_jobs)} of the ${num(t.jobs)} jobs can read a secret or have a declared write token. `,
      t.repos_pinning_own_files ? [el("b", {}, `${num(t.repos_pinning_own_files)} of the ${num(t.repos)}`), ` ${t.repos === 1 ? "repository pins" : "repositories pin"} everything in their own files.`] : null);
    const where = only ? null : hub && (hub.versions > 1 || hub.repos !== open.repos)
      ? el("p", { class: "lead", id: "where" }, el("b", {}, repos(hub.repos)), ` ${hub.repos === 1 ? "reaches" : "reach"} it through `, code(bare(hub.inside_action)),
        hub.versions > 1 ? `, in ${hub.versions} versions of that action. ` : ". ", `Drawn: the ${num(open.repos)} behind `, through)
      : open.inside
        ? el("p", { class: "lead", id: "where" }, el("b", {}, repos(open.repos)), ` ${open.repos === 1 ? "reaches" : "reach"} it through `, through)
        : el("p", { class: "lead", id: "where" }, el("b", {}, repos(open.repos)), ` ${open.repos === 1 ? "names" : "name"} it in a workflow file of ${open.repos === 1 ? "its" : "their"} own.`);

    const counter = el("b", { id: "hit" }, "0");
    const button = el("button", { class: "go", type: "button", id: "move" }, `Move the ${word}`);
    const host = el("div", { class: "mapwrap", id: "map" });
    const pattern = Q[qname].trim().split("\n")[0];
    const parts = [
      el("h1", {}, `${repos(t.repos)} ${t.repos === 1 ? "runs" : "run"} this one ${word}.`), lead, where,
      el("p", { class: "play" }, button, el("span", {}, counter, ` of ${num(open.repos)} ${open.repos === 1 ? "repository" : "repositories"} would ${kindOf(t.uses) === "image" ? "start the new image" : "run the new code"}`),
        el("small", {}, "A replay of paths in the graph. Nothing is sent or changed.")),
      host,
      el("div", { class: "under" },
        open.repos > shown ? el("p", { class: "dim" }, `Drawn: the ${num(shown)} with the most stars. ${num(open.repos - shown)} more are on this line.`) : null,
        facts,
        el("ul", { class: "rows" },
          el("li", { class: "row long" }, el("span", {}, `Relate returned ${shown === 1 ? "this path" : "these paths"} with one pattern:`), code(pattern), el("span", { class: "ms" }, `${res.ms.toFixed(0)} ms`), openInCypher(qname, p, "Open in Cypher")),
          lines.filter((l) => l !== open).map((l) => el("li", {}, el("a", { class: "rowbtn", href: link("tag", `${t.uses}&via=${l.inside || "-"}`) },
            el("span", {}, l.inside ? ["Also written in ", code(short(l.inside), l.inside), `, line ${l.line}`] : "Also named in the repositories' own workflow files", el("span", { class: "dim" }, `: ${repos(l.repos)}`)),
            el("span", { class: "end" }, "Show this line", arrow())))),
          el("li", {}, wholeAction(name)))),
      tagRow,
    ];

    later((alive) => {
      const spec = { tag: t.uses, word, inside: open.inside, insidePinned: open.inside ? isPinned(open.inside) : false, line: open.line, rows: res.rows, total: open.repos, me: state.lastRepo };
      const setState = (hit, phase) => {
        counter.textContent = num(hit);
        button.textContent = phase === "idle" ? `Move the ${word}` : phase === "moving" ? "Moving" : "Play again";
      };
      let stop = null;
      const draw = () => { if (stop) stop(); state.map = drawMap(host, spec, setState); return state.map; };
      const play = () => { if (stop) stop(); stop = state.map.play(still.matches ? 0 : undefined); };
      draw();
      state.redraw = () => { if (alive() && !$("view-tag").hidden) { const done = state.map.done(); draw(); if (done) state.map.paint(Infinity); } };
      button.addEventListener("click", play);
      // One authored moment: the first time the map is really on screen, the tag moves once.
      if (still.matches) { state.map.paint(0); return; }
      if (!("IntersectionObserver" in window)) { setTimeout(() => { if (alive() && host.isConnected) play(); }, 700); return; }
      const seen = new IntersectionObserver((entries) => {
        if (!entries.some((e) => e.isIntersecting)) return;
        seen.disconnect();
        setTimeout(() => { if (alive() && host.isConnected) play(); }, 450);
      }, { rootMargin: "0px 0px -35% 0px" });
      seen.observe(host);
    });
    return parts;
  });
}

// All moving tags of the action together, and what its repository's own jobs open up.
function wholeAction(name) {
  const box = more(["The whole action: every moving reference to ", code(bare(name)), " together"], el("p", { class: "wait" }, "Asking Relate…"));
  box.addEventListener("toggle", async () => {
    if (!box.open || box.dataset.filled) return;
    box.dataset.filled = "1";
    const body = box.querySelector(".body"), action = name, p = { action, limit: 12 };
    try {
      const info = (await query(Q.ACTION, { action })).rows[0];
      if (!info) { body.replaceChildren(el("p", {}, "This action is not in the snapshot as an action of its own.")); return; }
      const [direct, top, first] = await Promise.all([query(Q.TAKEOVER_DIRECT, { action }), query(Q.TAKEOVER_REPOS, p), query(Q.WAVE_ONE_NAMES, { action })]);
      const cascade = await query(Q.CASCADE, { ...p, first_wave: first.rows[0]?.names || [] });
      const w = direct.rows[0];
      const kids = [
        el("p", {}, `If every tag and branch of ${bare(info.action)} were moved: ${repos(w.repos)} and ${count(w.jobs, "job")} run one. ${num(w.privileged_jobs)} of those jobs can read a secret or have a declared write token. ${num(w.jobs_reached_only_through_another_action)} jobs reach it only through another action.`),
        table(top.rows, null, ["stars", "jobs", "privileged_jobs", "nearest_depth"]),
        el("p", { class: "row" }, openInCypher("TAKEOVER_REPOS", p)),
      ];
      if (cascade.rows.length) {
        kids.push(el("h2", {}, "Later waves"), el("p", {}, "These actions run it in a job of their own repository that can read a secret or write. If that access allows a release, their users are reached too. Whether it does is not checked."));
        kids.push(table(cascade.rows.map((c) => ({ wave: c.wave, chain: c.chain, repositories_not_in_wave_1: c.downstream_repos, jobs: c.downstream_jobs })), null, ["wave", "repositories_not_in_wave_1", "jobs"]));
      } else {
        kids.push(el("p", {}, "Later waves: no repository outside wave 1 was found through a release of another action."));
      }
      kids.push(el("p", { class: "row" }, openInCypher("CASCADE", { ...p, first_wave: [] }, "Open the later-waves query in Cypher")));
      body.replaceChildren(...kids);
    } catch (err) {
      body.replaceChildren(el("p", { class: "err" }, err.message));
    }
  });
  return box;
}

// The map: every repository on one line joins a trunk that ends at the tag.
// Lines only; orange runs back along them when the tag is moved.
function drawMap(host, spec, setState) {
  const W = Math.max(300, Math.round(host.clientWidth)), wide = W >= 900;
  const n = spec.rows.length, rest = spec.total - n;
  const SPUR = wide ? 30 : 24, spurLen = Math.hypot(SPUR, SPUR), CH = 6.9;
  const fit = (text, width, per) => { const max = Math.max(8, Math.floor(width / per)); return text.length <= max ? text : `${text.slice(0, Math.ceil(max / 2) - 1)}…${text.slice(text.length - Math.floor(max / 2) + 1)}`; };
  const base = [], over = [], rings = [], names = [], marks = [], dist = [];
  let H, start, trunk;

  const repoStop = (i, jx, jy, sx, sy, rot, lx, ly) => {
    const r = spec.rows[i], me = r.repo === spec.me ? " me" : "";
    base.push(svg("line", { class: "spur", x1: sx, y1: sy, x2: jx, y2: jy, "stroke-width": 4 }));
    over.push(svg("path", { class: "o", d: `M${jx} ${jy} L${sx} ${sy}`, "stroke-width": 4, visibility: "hidden" }));
    rings.push(svg("circle", { class: `ring${me}`, cx: sx, cy: sy, r: 5.5 }));
    const where = `${r.repo}: ${base_(r.workflow)} line ${r.line}, job ${r.job}${r.privileged_jobs ? ", can read secrets or write" : ""}`;
    names.push(svg("a", { href: link("repo", r.repo) }, svg("title", {}, where),
      svg("text", { class: `s-name${me}`, transform: `translate(${sx} ${sy})${rot ? ` rotate(${rot})` : ""}`, x: lx, y: ly }, r.repo)));
  };
  const base_ = (path) => path.slice(path.lastIndexOf("/") + 1);
  const insideNote = spec.insidePinned ? (n === 1 ? "the commit it pinned. It stays the same." : "the commit they pinned. It stays the same.") : "named by a tag or branch. It can move too.";
  const insideStop = (x, y) => (spec.insidePinned
    ? [svg("circle", { class: "pin", cx: x, cy: y, r: 24 }), svg("circle", { class: "pin-ring", cx: x, cy: y, r: 17.5, "stroke-width": 3.2 })]
    : [svg("circle", { class: "tagstop", cx: x, cy: y, r: 16, "stroke-width": 8.5 })]);

  if (wide) {
    const xT = W - 150, xB = spec.inside ? xT - 160 : null, xR = (spec.inside ? xB - 110 : xT - 220);
    const xMin = rest > 0 ? 200 : 60, pitch = n > 1 ? Math.min(34, (xR - xMin) / (n - 1)) : 0;
    let up = 0, down = 0;
    spec.rows.forEach((r, i) => { const d = (14 + r.repo.length * CH) * Math.SQRT1_2; if (i % 2 === 0) up = Math.max(up, d); else down = Math.max(down, d); });
    const y = Math.round(Math.max(98, SPUR + up + 16));
    H = y + Math.round(Math.max(104, SPUR + down + 16));
    const xLeft = xR - (n - 1) * pitch;
    spec.rows.forEach((r, i) => {
      const jx = +(xR - i * pitch).toFixed(1), upside = i % 2 === 0;
      repoStop(i, jx, y, jx - SPUR, upside ? y - SPUR : y + SPUR, upside ? -45 : 45, 12, 4.5);
      dist.push(xT - jx + spurLen);
    });
    trunk = `M${xT} ${y} H${xLeft.toFixed(1)}`;
    start = svg("path", { class: "trunk", d: `M${xLeft.toFixed(1)} ${y} H${xT}`, "stroke-width": 10, "stroke-linecap": "round" });
    if (rest > 0) marks.push(svg("line", { class: "rest", x1: xLeft - 24, y1: y, x2: 40, y2: y, "stroke-width": 10, "stroke-dasharray": "14 10" }),
      svg("text", { class: "m-what", x: 40, y: y - 18 }, `and ${num(rest)} more`));
    marks.push(svg("line", { class: "dash", x1: xT + 30, y1: y, x2: xT + 112, y2: y, "stroke-width": 10, "stroke-dasharray": "22 12" }));
    if (spec.inside) marks.push(
      svg("text", { class: "m-name", x: xB - 24, y: y - 68 }, svg("title", {}, spec.inside), fit(short(spec.inside), W - xB + 14, 9.1)),
      svg("text", { class: "m-what", x: xB - 24, y: y - 47 }, insideNote),
      svg("text", { class: "m-edge", x: (xB + xT) / 2 + 4, y: y - 16, "text-anchor": "middle" }, `line ${spec.line}`));
    marks.push(svg("text", { class: "m-name", x: xT + 112, y: y + 53, "text-anchor": "end" }, svg("title", {}, bare(spec.tag)), fit(bare(spec.tag), xT + 112 - xR - 16, 9.1)),
      svg("text", { class: "m-move", id: "tagnote", x: xT + 112, y: y + 74, "text-anchor": "end" }, ""));
    var stops = [...(spec.inside ? insideStop(xB, y) : []), svg("circle", { class: "tagstop", cx: xT, cy: y, r: 16, "stroke-width": 8.5 })];
  } else {
    const x0 = 22, yT = 34, yB = spec.inside ? 138 : null, y0 = (spec.inside ? yB : yT) + 72, pitch = 34;
    const [tagName, tagRef] = split(bare(spec.tag)), sep = bare(spec.tag)[tagName.length] || "@";
    spec.rows.forEach((r, i) => {
      const jy = y0 + i * pitch;
      repoStop(i, x0, jy, x0 + SPUR, jy + SPUR, 0, 14, 4.5);
      dist.push(jy - yT + spurLen);
    });
    const yLast = y0 + Math.max(0, n - 1) * pitch;
    H = yLast + SPUR + (rest > 0 ? 76 : 26);
    trunk = `M${x0} ${yT} V${yLast}`;
    start = svg("path", { class: "trunk", d: `M${x0} ${yT} V${yLast}`, "stroke-width": 10, "stroke-linecap": "round" });
    if (rest > 0) marks.push(svg("line", { class: "rest", x1: x0, y1: yLast + 22, x2: x0, y2: yLast + 70, "stroke-width": 10, "stroke-dasharray": "14 10" }),
      svg("text", { class: "m-what", x: 60, y: yLast + 62 }, `and ${num(rest)} more`));
    marks.push(svg("text", { class: "m-name", x: 56, y: yT - 12 }, svg("title", {}, bare(spec.tag)), fit(tagName, W - 60, 9.1)),
      svg("text", { class: "m-name", x: 56, y: yT + 7 }, fit(sep + tagRef, W - 60, 9.1)),
      svg("text", { class: "m-move", id: "tagnote", x: 56, y: yT + 28 }, ""));
    if (spec.inside) marks.push(
      svg("text", { class: "m-edge", x: 40, y: (yT + yB) / 2 + 12 }, `line ${spec.line}`),
      svg("text", { class: "m-name", x: 60, y: yB - 2 }, svg("title", {}, spec.inside), fit(short(spec.inside), W - 64, 9.1)),
      svg("text", { class: "m-what", x: 60, y: yB + 19 }, spec.insidePinned ? "a pinned commit. It stays the same." : "a tag or branch. It can move too."));
    var stops = [...(spec.inside ? insideStop(x0, yB) : []), svg("circle", { class: "tagstop", cx: x0, cy: yT, r: 16, "stroke-width": 8.5 })];
  }

  const overTrunk = svg("path", { class: "o", d: trunk, "stroke-width": 10, "stroke-linecap": "round", visibility: "hidden" });
  const label = `${spec.total} ${spec.total === 1 ? "repository" : "repositories"}${spec.inside ? `, joined through ${short(spec.inside)}` : ""}, ending at ${bare(spec.tag)}`;
  const root = svg("svg", { class: "map", width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: "group", "aria-label": label },
    start, base, marks.filter((m) => m.tagName === "line"), overTrunk, over, stops, rings, names, marks.filter((m) => m.tagName !== "line"));
  host.replaceChildren(root);
  const note = root.querySelector("#tagnote"), restLine = root.querySelector(".rest"), LT = overTrunk.getTotalLength(), MAX = Math.max(0, ...dist) + 2;
  let reached = -1, frame = 0;

  function paint(d) {
    d = Math.min(d, MAX);
    overTrunk.setAttribute("visibility", d > 0 ? "visible" : "hidden");
    overTrunk.setAttribute("stroke-dasharray", `${Math.min(d, LT)} ${LT + 20}`);
    let hit = 0;
    dist.forEach((far, i) => {
      const v = Math.max(0, Math.min(d - (far - spurLen), spurLen));
      over[i].setAttribute("visibility", v > 0 ? "visible" : "hidden");
      over[i].setAttribute("stroke-dasharray", `${v} ${spurLen + 20}`);
      const done = d >= far;
      rings[i].classList.toggle("hit", done);
      names[i].lastChild.classList.toggle("hit", done);
      if (done) hit++;
    });
    reached = hit;
    // The repositories that are not drawn are on the same line: they turn with the last one.
    if (restLine) restLine.classList.toggle("hit", hit === n);
    note.textContent = d > 0 ? `moved: same name, different ${kindOf(spec.tag) === "image" ? "image" : "code"}` : `a ${spec.word}. Its owner can move it.`;
    setState(hit === n ? spec.total : hit, d <= 0 ? "idle" : hit < n ? "moving" : "done");
  }

  // Returns a function that stops the replay.
  function play(ms = Math.min(4600, 1700 + n * 60)) {
    cancelAnimationFrame(frame);
    if (!ms) { paint(MAX); return () => {}; }
    const t0 = performance.now(), ease = (t) => 1 - Math.pow(1 - t, 1.7);
    const step = (now) => { const t = Math.min(1, (now - t0) / ms); paint(MAX * ease(t)); if (t < 1) frame = requestAnimationFrame(step); };
    paint(0);
    frame = requestAnimationFrame(step);
    return () => cancelAnimationFrame(frame);
  }
  paint(0);
  return { paint, play, done: () => reached === n && n > 0 };
}

// ------------------------------------------------------------------ view: fix first

function showFix() {
  const out = $("view-fix");
  if (out.dataset.done) return;
  return guard(out, async () => {
    const p = { limit: 15 };
    const [h, t, pub] = await Promise.all([query(Q.HIDDEN_HUBS, p), query(Q.MOST_TRUSTED, p), query(Q.PUBLISHERS, p)]);
    const top = Math.max(1, ...h.rows.map((r) => r.repos));
    return [
      el("h1", {}, "One pinned line here fixes many repositories."),
      el("p", { class: "lead" }, "Each row is a tag or branch written inside another action or reusable workflow. If its maintainer pins that line, the next release no longer has this path, for everyone who uses it."),
      el("ul", { class: "fix" }, h.rows.map((r) => el("li", {},
        el("span", { class: "count" }, num(r.repos), el("small", {}, `${r.repos === 1 ? "repository" : "repositories"}, ${count(r.jobs, "job")}`)),
        el("span", { class: "what" }, code(bare(r.inside_action)), " names ", code(bare(r.moving))),
        el("a", { class: "end", href: link("tag", `${r.moving}&in=${r.inside_action}`) }, "Who is reached", arrow()),
        el("span", { class: "len", "aria-hidden": "true" }, el("i", { style: `width:calc(${(100 * r.repos / top).toFixed(1)}% - 14px)` }), el("b", {}))))),
      el("p", { class: "row" }, el("span", { class: "ms" }, `${h.ms.toFixed(0)} ms`), openInCypher("HIDDEN_HUBS", p)),
      el("div", { class: "rows" },
        more("Actions most often run by a tag or branch, at any depth", table(t.rows, null, ["repos", "jobs", "privileged_jobs"]), el("p", { class: "row" }, openInCypher("MOST_TRUSTED", p))),
        more("Publishers whose tags the most repositories follow", table(pub.rows, null, ["actions", "repos", "privileged_jobs"]), el("p", { class: "row" }, openInCypher("PUBLISHERS", p)))),
    ];
  });
}

// ------------------------------------------------------------------ view: cypher

const EXAMPLES = {
  "Longest paths": "MATCH (j:Job)-[m:RUNS_MOVING]->(v:Version)\nWHERE m.depth >= 3\nMATCH p = SHORTEST 1 (j)-[:USES]->+(v)\nRETURN j.id AS job, [n IN nodes(p)[1..] | n.id] AS path, m.depth AS depth\nORDER BY depth DESC LIMIT 10",
  "What is in the graph": "MATCH (n) RETURN labels(n)[0] AS label, count(*) AS count ORDER BY count DESC",
  "Relationship types": "MATCH ()-[r]->() RETURN type(r) AS type, count(*) AS count ORDER BY count DESC",
  "Composite actions with the most moving references inside": "MATCH (a:Action)<-[:VERSION_OF]-(v:Version)-[:USES]->(m:Version {pinned: false})\nRETURN a.name AS action, count(DISTINCT m) AS moving_inside\nORDER BY moving_inside DESC LIMIT 15",
  "Secrets read by jobs that run moving code from another repository's file": "MATCH (j:Job)-[:RUNS_MOVING {in_other_files: true, in_own_files: false}]->(:Version)\nWITH DISTINCT j\nMATCH (j)-[:READS]->(s:Secret)\nRETURN s.name AS secret_name, count(DISTINCT s.repo) AS repos, count(DISTINCT j) AS jobs\nORDER BY repos DESC, jobs DESC, secret_name LIMIT 15",
};

function runCypher() {
  return guard($("cypher-out"), async () => {
    const res = await query($("cypher-input").value);
    return [el("p", { class: "dim", id: "cypher-count" }, `${count(res.rows.length, "row")} in ${res.ms.toFixed(1)} ms${res.rows.length > 200 ? ". The first 200 are shown." : ""}`), table(res.rows.slice(0, 200))];
  });
}

function showCypher() {
  const box = $("cypher-input");
  if (state.pendingCypher) { box.value = state.pendingCypher; state.pendingCypher = ""; return runCypher(); }
  if (!box.value) { box.value = EXAMPLES[$("cypher-examples").value]; return runCypher(); }
}

// ------------------------------------------------------------------ search, not found, examples

function setInput(value) {
  const box = $("ask-input");
  if (document.activeElement !== box) box.value = value;
}

async function setMode(view) {
  const tag = view === "tag", box = $("ask-input");
  $("ask").dataset.mode = tag ? "tag" : "repo";
  box.placeholder = tag ? "owner/action@v4, or an action" : "owner/repo";
  $("ask-label").textContent = tag ? "A tag, or an action" : "A repository, as owner/name";
  if (view === "fix" || view === "cypher") box.value = "";
  const names = tag
    ? await once("actions", async () => (await query(Q.MOST_TRUSTED, { limit: 400 })).rows.map((r) => r.action))
    : await once("repos", async () => (await query("MATCH (r:Repo) WHERE r.uses_count > 0 RETURN r.name AS name ORDER BY r.stars DESC")).rows.map((r) => r.name));
  if ($("ask").dataset.mode === (tag ? "tag" : "repo")) $("ask-list").replaceChildren(...names.map((value) => el("option", { value })));
}

async function missing(asked, view) {
  setInput(view === "repo" ? asked : bare(asked));
  if (view === "repo") {
    const tags = (await query(Q.ACTION_TAGS, { action: asked })).rows, name = repoName(asked);
    const known = (cls) => (tags.length ? el("p", { class: cls }, "It is known here as an action. ", el("a", { href: link("tag", asked) }, `See who runs its ${count(tags.length, "moving tag")}`), ".") : null);
    if (name && state.live) return offer(name, known("also"));
    const action = known("lead");
    return el("div", {}, el("h1", {}, `${asked} is not in this snapshot.`),
      el("p", { class: "lead" }, name ? [`The snapshot holds the most-starred repositories of ${state.snapshot}. To read any repository live, run `, code(`pinhole scan ${asked}`), " on your machine."]
        : ["Write a repository as ", code("owner/name"), `. The snapshot holds the most-starred repositories of ${state.snapshot}.`]),
      action);
  }
  const repo = (await query(Q.REPO, { repo: asked })).rows[0];
  return el("div", {}, el("h1", {}, `No job in this snapshot runs ${bare(asked)}.`),
    el("p", { class: "lead" }, "Write one exact reference, such as ", code("actions/cache@v4"), " or ", code("ghcr.io/ossf/scorecard-action:v2.5.0"), ", or the name of an action."),
    repo ? el("p", { class: "lead" }, "It is a repository in the snapshot. ", el("a", { href: link("repo", repo.repo) }, "Check its workflow files"), ".") : null);
}

// ------------------------------------------------------------------ read one repository from GitHub

const QUIET_MS = 25000;   // no word from the reader for this long: it is stopped
const clock = (date) => date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
// "owner/action@v4" is an action or a reusable workflow; "node:18" is an image.
const isAction = (written) => written.includes("@") && !written.startsWith("docker://") && !written.includes("@sha256:");

function statusNote() {
  const names = Array.from(state.liveRepos.keys()), last = names.length ? state.liveRepos.get(names[names.length - 1]) : null;
  $("status").textContent = state.statusBase + (last ? ` Read from GitHub in this tab: ${names.join(", ")}. ${names.length === 1 ? "It is" : "They are"} in the graph until you reload, and not counted in the snapshot statistics.` +
    ` The last read took ${count(last.calls, "request")} to GitHub's API and ${count(last.files, "file")}${last.remaining == null ? "" : `; ${num(last.remaining)} of the 60 hourly requests are left for this network`}.` : "");
}

// What is missing from an answer, in one line.
function gaps(unread, lv) {
  const said = [];
  if (unread) said.push(`${count(unread, "reference")} could not be read`);
  if (lv && lv.unreadable) said.push(`${count(lv.unreadable, "workflow file")} could not be read`);
  if (lv && lv.notes.skipped_workflows) said.push(`${count(lv.notes.skipped_workflows, "workflow file")} ${lv.notes.skipped_workflows === 1 ? "was" : "were"} left out (only the first 300 are read)`);
  if (lv && lv.notes.skipped_definitions) said.push(`${count(lv.notes.skipped_definitions, "action")} ${lv.notes.skipped_definitions === 1 ? "was" : "were"} not followed, to keep the number of requests small`);
  return said.length ? el("p", { class: "warn" }, `Incomplete: ${said.join("; ")}. There may be more.`) : null;
}

function offer(name, extra) {
  return el("div", {},
    el("h1", {}, `${name} is not in this snapshot.`),
    el("p", { class: "lead" }, `The snapshot holds the most-starred repositories of ${state.snapshot}. Pinhole can read this one from GitHub now, and add it to the graph in this tab.`),
    el("p", { class: "act" }, el("button", { class: "go", type: "button", id: "read-live", onclick: () => readFromGitHub(name) }, `Read ${name} from GitHub`, arrow())),
    el("p", { class: "fine" }, "Your browser asks GitHub for this repository's public workflow files. GitHub sees the name and your network address, as on any visit. No key is used, and nothing goes to another server. Without a key, GitHub answers 60 requests an hour for one network. One repository takes 2, sometimes a few more."),
    extra);
}

// The reader runs in a worker of its own. It is stopped when it ends, when the
// visitor stops it, or when it says nothing for too long.
function liveRead(name, onProgress) {
  return new Promise((resolve, reject) => {
    const reader = new Worker("live/reader.js", { type: "module" });
    let timer = 0;
    const end = (settle, value) => { clearTimeout(timer); reader.terminate(); state.stopRead = null; settle(value); };
    const quiet = () => { clearTimeout(timer); timer = setTimeout(() => end(reject, { kind: "slow" }), QUIET_MS); };
    state.stopRead = () => end(reject, { kind: "stopped" });
    reader.onerror = (e) => end(reject, { kind: "failed", message: e.message || "The reader could not start." });
    reader.onmessage = async (ev) => {
      const m = ev.data;
      quiet();
      if (m.type === "progress") onProgress(String(m.text));
      else if (m.type === "known") {
        try {
          const keys = (Array.isArray(m.keys) ? m.keys : []).filter((k) => typeof k === "string");
          reader.postMessage({ type: "known", id: m.id, keys: (await send(state.live.known, { keys })).rows.map((r) => r.id) });
        } catch (err) { end(reject, { kind: "failed", message: err.message }); }
      } else if (m.type === "done") end(resolve, m);
      else if (m.type === "error") end(reject, m);
    };
    quiet();
    reader.postMessage({ type: "read", repo: name });
  });
}

const whenReady = () => (state.ready ? Promise.resolve() : new Promise((resolve) => state.queue.push(resolve)));

function addToGraph(res, readAt) {
  return new Promise((resolve, reject) => {
    const id = nextId++;
    pending.set(id, { resolve, reject });
    worker.postMessage({ type: "add", id, live: state.live, repo: res.repo, actions: res.actions, read_at: readAt });
  });
}

async function readFromGitHub(name) {
  const out = $("view-repo"), ticket = (out.ticket = (out.ticket || 0) + 1);
  const mine = () => out.ticket === ticket;
  const step = el("p", { class: "wait", id: "live-step", role: "status" }, state.ready ? "Starting" : "Relate is still loading the graph. The reading starts right after.");
  if (state.stopRead) state.stopRead();
  out.classList.remove("busy");
  out.replaceChildren(el("h1", {}, `Reading ${name} from GitHub`), step,
    el("p", { class: "act" }, el("button", { class: "linkbtn", type: "button", id: "stop-live", onclick: () => state.stopRead && state.stopRead() }, "Stop")));
  delete out.dataset.done;
  try {
    await whenReady();
    await snapshotNumbers();
    if (!mine()) return;
    const res = await liveRead(name, (text) => { if (mine()) step.textContent = text; });
    if (!res.repo || !repoName(res.repo.repo) || !Array.isArray(res.repo.workflows) || !Array.isArray(res.actions)) throw { kind: "failed", message: "The reader gave an answer the page does not understand." };
    if (mine()) step.textContent = "Adding it to the graph in Relate";
    const at = new Date(), added = await addToGraph(res, at.toISOString());
    state.liveRepos.set(res.repo.repo, { at, notes: res.notes, workflows: res.repo.workflows.length, unreadable: res.repo.unreadable || 0,
      calls: res.state.calls, files: res.state.files, remaining: res.state.remaining, ms: added.ms, added: added.rows[0] });
    for (const k of ["repos", "actions", "try-tags", "try-repos"]) delete state.lists[k];
    delete $("view-fix").dataset.done;
    statusNote();
    if (!mine()) return;
    const next = link("repo", res.repo.repo);
    if (location.hash === next) await route(); else location.hash = next;
  } catch (err) {
    if (mine()) out.replaceChildren(...liveError(name, err).flat(3).filter(Boolean));
  }
}

function liveError(name, err) {
  const again = el("p", { class: "act" }, el("button", { class: "go", type: "button", id: "read-live", onclick: () => readFromGitHub(name) }, "Try again", arrow()));
  const local = el("p", { class: "fine" }, "The command line reads any repository with your own GitHub login: ", code(`pinhole scan ${name}`), ". The graph in this tab was not changed.");
  if (err.kind === "stopped") return [offer(name, null)];
  if (err.kind === "limit") return [el("h1", {}, "GitHub's hourly limit is used up for this network."),
    el("p", { class: "lead" }, `Without a key, GitHub answers 60 requests per hour for one network address, for everyone on it together.${err.reset ? ` It starts again at ${clock(new Date(err.reset * 1000))}.` : ""}`), local];
  if (err.kind === "missing") return [el("h1", {}, `GitHub shows no public repository called ${name}.`),
    el("p", { class: "lead" }, "Check the spelling. A private repository cannot be read here: the page has no key."), local];
  if (err.kind === "empty") return [el("h1", {}, `${name} has no commit yet.`), local];
  if (err.kind === "slow") return [el("h1", {}, "The reading took too long and was stopped."),
    el("p", { class: "lead" }, `No answer came for ${QUIET_MS / 1000} seconds.`), again, local];
  return [el("h1", {}, `${name} could not be read.`), el("p", { class: "lead" }, String(err.message || "Something went wrong.")), again, local];
}

async function examples(view) {
  const box = $("try");
  if (view === "repo") {
    const rows = await once("try-repos", async () => (await query(Q.TRY_REPOS, { names: PREFERRED })).rows);
    const pick = PREFERRED.map((name) => rows.find((r) => r.name === name)).filter((r) => r && r.name !== state.lastRepo).slice(0, 3);
    box.replaceChildren();
    if (pick.length) make(box, null, ["Try ", pick.map((r, i) => [i ? (i === pick.length - 1 ? " or " : ", ") : "", el("a", { href: link("repo", r.name) }, r.name), r.depth >= 3 ? ` (${r.depth} steps)` : ""])]);
  } else if (view === "tag") {
    const rows = await once("try-tags", async () => (await query(Q.HIDDEN_HUBS, { limit: 6 })).rows);
    const pick = [...new Set(rows.map((r) => r.moving))].filter((id) => id !== state.lastTag).slice(0, 3);
    box.replaceChildren();
    if (pick.length) make(box, null, ["Try ", pick.map((id, i) => [i ? (i === pick.length - 1 ? " or " : ", ") : "", el("a", { href: link("tag", id) }, bare(id))])]);
  } else box.replaceChildren();
}

// ------------------------------------------------------------------ start and routing

let first = "";

async function route() {
  const { view, arg } = parseHash();
  for (const a of document.querySelectorAll("nav a")) {
    if (a.dataset.view === view) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  }
  for (const v of VIEWS) $(`view-${v}`).hidden = v !== view;
  document.body.dataset.view = view;
  setMode(view);
  if (view === "repo") await showRepo(arg || state.lastRepo || first);
  else if (view === "tag") await showTag(arg || state.lastTag || (await once("try-tags", async () => (await query(Q.HIDDEN_HUBS, { limit: 6 })).rows))[0]?.moving || "");
  else if (view === "fix") await showFix();
  else await showCypher();
  examples(view);
}

// Wire every control at once, so no click or Enter key can come before its handler
// (an unhandled form submit would reload the page and the whole graph).
function wire() {
  $("ask").addEventListener("submit", (e) => {
    e.preventDefault();
    const value = $("ask-input").value.trim();
    if (!value) return;
    $("ask-input").blur();
    const next = link($("ask").dataset.mode === "tag" ? "tag" : "repo", value);
    if (location.hash === next) route(); else location.hash = next;
  });
  $("cypher-form").addEventListener("submit", (e) => { e.preventDefault(); runCypher(); });
  const sel = $("cypher-examples");
  sel.replaceChildren(...Object.keys(EXAMPLES).map((k) => el("option", {}, k)));
  sel.addEventListener("change", () => { $("cypher-input").value = EXAMPLES[sel.value]; runCypher(); });
  $("cypher-input").addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); runCypher(); } });
  window.addEventListener("hashchange", route);
  let timer = 0;
  window.addEventListener("resize", () => { clearTimeout(timer); timer = setTimeout(() => state.redraw && state.redraw(), 150); });
}

// Relate has the graph: run what was waiting, and check the first screen against it.
async function ready() {
  state.ready = true;
  $("rule").style.width = "100%";
  for (const run of state.queue.splice(0)) run();
  if (!first) {
    // No ready-made first screen: pick a repository that pins everything and still has a path.
    const any = await query(Q.FIRST_REPOS);
    first = any.rows[0]?.repo || (await query("MATCH (r:Repo) WHERE r.uses_count > 0 RETURN r.name AS repo ORDER BY r.stars DESC LIMIT 1")).rows[0]?.repo || "";
    $("boot").hidden = true;
    await route();
  } else if (state.check) {
    await state.check();
  }
  state.check = null;
  document.body.dataset.state = "ready";
}

(async () => {
  wire();
  try {
    const [queries, baked, live] = await Promise.all([
      fetch("queries.json").then((r) => r.json()),
      fetch("data/first.json").then((r) => (r.ok ? r.json() : null)).catch(() => null),
      fetch("data/live.json").then((r) => (r.ok ? r.json() : null)).catch(() => null)]);
    Q = queries;
    state.live = live;
    worker.postMessage({ type: "load", url: "data/graph.json.gz" });
    if (baked && Array.isArray(baked.choices)) PREFERRED = baked.choices;
    if (baked && baked.repo) {
      for (const a of baked.answers) if (Q[a.name]) state.baked.set(key(Q[a.name], a.params), a.rows);
      state.snapshot = baked.snapshot;
      first = baked.repo;
      $("status").textContent = "";
      $("boot").hidden = true;
      await route();
    }
  } catch (err) {
    $("engine").replaceChildren(el("b", {}, "The page could not load its queries. "), String(err.message || err));
  }
})();
