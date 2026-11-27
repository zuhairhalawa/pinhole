// Pinhole web demo. All answers come from Cypher run by Relate (WebAssembly) in a worker.
// queries.json is generated from pinhole/queries.py, so the page, the CLI and the
// MCP server run the same query text.

const $ = (id) => document.getElementById(id);
const worker = new Worker("worker.js", { type: "module" });
const pending = new Map();
let nextId = 1;
let Q = {};

function query(cypher, params) {
  return new Promise((resolve, reject) => {
    const id = nextId++;
    pending.set(id, { resolve, reject });
    worker.postMessage({ type: "query", id, cypher, params: params || null });
  });
}

worker.onmessage = (ev) => {
  const m = ev.data;
  if (m.type === "progress") {
    $("engine").textContent = m.text;
    $("barfill").style.width = `${Math.round((100 * m.done) / m.total)}%`;
  } else if (m.type === "ready") {
    $("bar").classList.add("done");
    $("engine").textContent =
      `Relate is running in this tab (WebAssembly). Snapshot ${m.snapshot}: ` +
      `${m.nodes.toLocaleString()} nodes, ${m.rels.toLocaleString()} relationships, loaded in ${(m.ms / 1000).toFixed(1)} s. No server.`;
    start();
  } else if (m.type === "fatal") {
    $("engine").replaceChildren(el("span", { class: "err" }, `Could not start: ${m.error}`));
  } else if (m.type === "result") {
    const p = pending.get(m.id);
    pending.delete(m.id);
    if (m.error) p.reject(new Error(m.error));
    else p.resolve(m);
  }
};

// ------------------------------------------------------------------ helpers

function el(tag, attrs, ...kids) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v);
  }
  for (const kid of kids.flat()) {
    if (kid == null) continue;
    node.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return node;
}

const pct = (a, b) => (b ? `${((100 * a) / b).toFixed(1)}%` : "n/a");
const num = (n) => Number(n || 0).toLocaleString();

function short(id) {
  const at = id.lastIndexOf("@");
  if (at < 0) return id;
  const ref = id.slice(at + 1);
  return /^[0-9a-f]{40}$/.test(ref) ? `${id.slice(0, at)}@${ref.slice(0, 7)}` : id;
}
const isPinned = (id) => /@[0-9a-f]{40}$/.test(id) || /@sha256:[0-9a-f]{64}$/.test(id);

function showQuery(name, params) {
  const text = Q[name].trim() + (params ? `\n\n// parameters: ${JSON.stringify(params)}` : "");
  return el("details", { class: "q" }, el("summary", {}, "Show the Cypher"), el("pre", {}, text));
}

function table(rows, columns, numeric = []) {
  if (!rows.length) return el("p", { class: "muted" }, "No rows.");
  columns = columns || Object.keys(rows[0]);
  const cell = (v) => (v == null ? "–" : Array.isArray(v) ? v.map((x) => short(String(x))).join("  →  ") : typeof v === "number" ? num(v) : typeof v === "boolean" ? (v ? "yes" : "no") : short(String(v)));
  return el("div", { class: "scroll" },
    el("table", {},
      el("thead", {}, el("tr", {}, columns.map((c) => el("th", { class: numeric.includes(c) ? "n" : "" }, c.replaceAll("_", " "))))),
      el("tbody", {}, rows.map((r) => el("tr", {}, columns.map((c) => el("td", { class: numeric.includes(c) ? "n" : "" }, cell(r[c]))))))));
}

function pathView(jobLabel, ids) {
  const parts = [el("div", { class: "node job" }, el("small", {}, "job"), jobLabel)];
  for (const id of ids) {
    parts.push(el("span", { class: "arrow", "aria-hidden": "true" }, "→"));
    const pinned = isPinned(id);
    parts.push(el("div", { class: `node ${pinned ? "pinned" : "moving"}` },
      el("small", {}, pinned ? "pinned to a commit" : "moving tag or branch"), short(id)));
  }
  return el("div", { class: "path" }, parts);
}

function chips(target, values, onPick) {
  target.replaceChildren(...values.map((v) => el("button", { type: "button", onclick: () => onPick(v) }, v)));
}

async function guard(out, fn) {
  // Only the newest request may write: a slower, older one must not replace it.
  const ticket = (out.ticket = (out.ticket || 0) + 1);
  const show = (...nodes) => { if (out.ticket === ticket) out.replaceChildren(...nodes); };
  show(el("p", { class: "muted" }, "Running…"));
  try {
    show(...(await fn()).flat().filter(Boolean));
  } catch (err) {
    show(el("p", { class: "err" }, err.message));
  }
}

// ------------------------------------------------------------------ views

async function numbers() {
  const [s, j, f, k] = await Promise.all([query(Q.SUMMARY), query(Q.JOB_SUMMARY), query(Q.FLAT_VS_GRAPH), query(Q.EXPOSED_BY_KIND)]);
  const own = (await query(Q.EXPOSED_BY_OWNER)).rows[0];
  const r = s.rows[0], jr = j.rows[0], fr = f.rows[0], kr = k.rows[0];
  const card = (big, text, hot) => el("div", { class: `num${hot ? " hot" : ""}` }, el("b", {}, big), el("span", {}, text));
  $("numbers").replaceChildren(
    card(num(r.repos), `repositories. ${pct(r.moving_uses, r.uses)} of the ${num(r.uses)} references in their workflow files point at a moving tag or branch.`),
    card(pct(r.all_own_files_pinned_but_exposed_repos, r.all_own_files_pinned_repos),
      `of the ${num(r.all_own_files_pinned_repos)} repositories that pin every reference in their own files still run a moving reference named in another repository's action or workflow (${num(r.all_own_files_pinned_but_exposed_repos)} repositories). A check of their own files reports 0.`, true),
    card(`${num(kr.through_an_action_tag)} + ${num(kr.through_a_container_image_tag)}`,
      `of those run a moving action tag, and a moving container image tag (${num(kr.through_both)} run both). In ${num(own.controlled_by_another_owner)} the code belongs to a different owner (${num(own.controlled_by_another_owner_not_github)} without counting GitHub's own).`),
    card(num(fr.only_in_other_repositories), `job-to-moving-reference links exist only because of other repositories' files (deepest path: ${fr.deepest} hops). ${num(jr.pinned_but_exposed_jobs)} jobs that get only pinned references from their own repository run one; ${num(jr.pinned_but_exposed_privileged_jobs)} of them can read a secret or have a declared write token.`, true));
}

function scan(repo) {
  $("scan-input").value = repo;
  return guard($("scan-out"), async () => {
    const info = (await query(Q.REPO, { repo })).rows[0];
    if (!info) return [el("p", { class: "err" }, `${repo} is not in this snapshot. Run "pinhole scan ${repo}" on your machine to read it live.`)];
    const p = { repo, min_depth: 1 };
    const [moving, fixes, upstream, u1, u2] = await Promise.all([query(Q.SCAN, p), query(Q.FIXES, { repo }), query(Q.UPSTREAM, { repo }), query(Q.SCAN_UNREAD, { repo }), query(Q.JOB_UNREAD, { repo })]);
    const unread = [...u1.rows, ...u2.rows];
    const deep = moving.rows.filter((m) => m.depth > 1);
    const out = [
      el("p", { class: "lead" }, el("b", {}, info.repo), ` at commit ${String(info.commit).slice(0, 7)}: ${num(info.uses)} references in workflow files, `,
        `${num(info.direct_moving)} of them moving. Deeper moving references: ${num(info.own_deep)} named in this repository's files, `,
        el("b", {}, `${num(info.other_deep)} only in other repositories' files.`)),
    ];
    if (deep.length) {
      out.push(el("h2", {}, "Deeper: not written in the repository's workflow files"));
      for (const m of deep.slice(0, 40)) {
        out.push(el("div", { class: "card" },
          el("div", { class: "where" }, `${m.workflow}:${m.line}`, m.privileged ? el("span", { class: "badge" }, "can read secrets or write") : null,
            m.in_own_files ? el("span", { class: "badge" }, "named in this repository's own files") : null,
            ` · ${m.depth} hops`),
          pathView(m.job, m.path)));
      }
      if (deep.length > 40) out.push(el("p", { class: "muted" }, `…and ${deep.length - 40} more.`));
      out.push(showQuery("SCAN", p));
    } else {
      out.push(el("p", {}, unread.length ? "No deeper moving reference found in what could be read." : "No moving reference is hidden behind another action here."));
    }
    if (upstream.rows.length) {
      out.push(el("h2", {}, "Needs another repository's maintainer to fix"), table(upstream.rows, null, ["line", "jobs"]), showQuery("UPSTREAM", { repo }));
    }
    if (fixes.rows.length) {
      out.push(el("h2", {}, "Can be fixed in this repository: pin to a commit (images: pin by digest)"),
        table(fixes.rows.slice(0, 60), ["file", "line", "now_written", "pin_to"], ["line"]), showQuery("FIXES", { repo }));
    }
    if (unread.length) {
      out.push(el("h2", {}, `Incomplete: ${num(unread.length)} item(s) could not be read, so there may be more`),
        table(unread.slice(0, 20), ["reference", "why"]));
    }
    return out;
  });
}

function takeover(action) {
  $("takeover-input").value = action;
  return guard($("takeover-out"), async () => {
    const info = (await query(Q.ACTION, { action })).rows[0];
    if (!info) return [el("p", { class: "err" }, `${action} is not in this snapshot.`)];
    const p = { action, limit: 12 };
    const [direct, repos, waveOne] = await Promise.all([query(Q.TAKEOVER_DIRECT, { action }), query(Q.TAKEOVER_REPOS, p), query(Q.WAVE_ONE_NAMES, { action })]);
    const cascade = await query(Q.CASCADE, { ...p, first_wave: waveOne.rows[0]?.names || [] });
    const w = direct.rows[0];
    const out = [
      el("p", { class: "lead" }, "If the tags of ", el("b", {}, info.action), ` (publisher ${info.publisher}) were moved to other code:`),
      el("h2", {}, `Wave 1: ${num(w.repos)} repositories, ${num(w.jobs)} jobs`),
      el("p", {}, `${num(w.privileged_jobs)} of those jobs can read a secret or have a declared write token. `,
        el("b", {}, `${num(w.jobs_reached_only_through_another_action)} jobs reach a moving reference to it only through another action.`)),
      table(repos.rows, null, ["stars", "jobs", "privileged_jobs", "nearest_depth"]),
      showQuery("TAKEOVER_REPOS", p),
    ];
    if (cascade.rows.length) {
      out.push(el("h2", {}, "Later waves: actions whose own repository runs it in a privileged job"),
        el("p", { class: "muted" }, "If that job's access allows a release, the users of that action are reached too (whether it does is not checked). Public reports describe a likely chain of this kind in the March 2025 tj-actions incident."));
      for (const c of cascade.rows) {
        const proof = (await query(Q.REACH_PROOF, { a: c.chain[c.chain.length - 2], b: c.chain[c.chain.length - 1], limit: 1 })).rows[0];
        const chain = [];
        c.chain.forEach((name, i) => { if (i) chain.push(el("span", { class: "arrow" }, "→")); chain.push(el("div", { class: "node action" }, el("small", {}, i ? `wave ${i + 1}` : "start"), name)); });
        out.push(el("div", { class: "card" },
          el("div", { class: "where" }, `then ${num(c.downstream_repos)} repositories not in wave 1, ${num(c.downstream_jobs)} jobs`),
          el("div", { class: "path" }, chain),
          proof ? el("div", { class: "where", style: "margin-top:10px" }, `proof: ${proof.repo} ${proof.workflow} (token ${proof.token}; secrets: ${proof.secrets.join(", ") || "none"})`) : null,
          proof ? pathView(proof.job, proof.path) : null));
      }
      out.push(showQuery("CASCADE", p));
    } else {
      out.push(el("p", { class: "muted" }, "Later waves: no repository outside wave 1 was found through a release of another action."),
        showQuery("CASCADE", p));
    }
    return out;
  });
}

function hubs() {
  return guard($("hubs-out"), async () => {
    const p = { limit: 15 };
    const [h, t, pub] = await Promise.all([query(Q.HIDDEN_HUBS, p), query(Q.MOST_TRUSTED, p), query(Q.PUBLISHERS, p)]);
    return [
      el("h2", {}, "Moving references named in other repositories' actions"),
      el("p", { class: "muted" }, "If the maintainer of the left-hand action pins this line, their next release no longer has this path. Users get that when they move to the new release."),
      table(h.rows, null, ["jobs", "repos"]), showQuery("HIDDEN_HUBS", p),
      el("h2", {}, "Actions most often run by a moving reference, at any depth"),
      table(t.rows, null, ["repos", "jobs", "privileged_jobs"]), showQuery("MOST_TRUSTED", p),
      el("h2", {}, "Publishers whose tags the most repositories follow"),
      table(pub.rows, null, ["actions", "repos", "privileged_jobs"]), showQuery("PUBLISHERS", p),
    ];
  });
}

const EXAMPLES = {
  "Deepest chains": "MATCH (j:Job)-[m:RUNS_MOVING]->(v:Version)\nWHERE m.depth >= 3\nMATCH p = SHORTEST 1 (j)-[:USES]->+(v)\nRETURN j.id AS job, [n IN nodes(p)[1..] | n.id] AS path, m.depth AS depth\nORDER BY depth DESC LIMIT 10",
  "What is in the graph": "MATCH (n) RETURN labels(n)[0] AS label, count(*) AS count ORDER BY count DESC",
  "Relationship types": "MATCH ()-[r]->() RETURN type(r) AS type, count(*) AS count ORDER BY count DESC",
  "Composite actions with the most moving references inside": "MATCH (a:Action)<-[:VERSION_OF]-(v:Version)-[:USES]->(m:Version {pinned: false})\nRETURN a.name AS action, count(DISTINCT m) AS moving_inside\nORDER BY moving_inside DESC LIMIT 15",
  "Secrets read by jobs that run moving code from another repository's file": "MATCH (j:Job)-[:RUNS_MOVING {in_other_files: true, in_own_files: false}]->(:Version)\nWITH DISTINCT j\nMATCH (j)-[:READS]->(s:Secret)\nRETURN s.name AS secret_name, count(DISTINCT s.repo) AS repos, count(DISTINCT j) AS jobs\nORDER BY repos DESC, jobs DESC, secret_name LIMIT 15",
};

function cypher() {
  return guard($("cypher-out"), async () => {
    const res = await query($("cypher-input").value);
    return [el("p", { class: "muted" }, `${res.rows.length} rows in ${res.ms.toFixed(1)} ms`), table(res.rows.slice(0, 200))];
  });
}

// ------------------------------------------------------------------ start

async function start() {
  // Wire every control first, so no click or Enter key can come before its handler
  // (an unhandled form submit would reload the page and the whole graph).
  $("scan-form").addEventListener("submit", (e) => { e.preventDefault(); const v = $("scan-input").value.trim(); if (v) scan(v); });
  $("takeover-form").addEventListener("submit", (e) => { e.preventDefault(); const v = $("takeover-input").value.trim(); if (v) takeover(v); });
  $("cypher-form").addEventListener("submit", (e) => { e.preventDefault(); cypher(); });
  const sel = $("cypher-examples");
  sel.replaceChildren(...Object.keys(EXAMPLES).map((k) => el("option", {}, k)));
  sel.addEventListener("change", () => { $("cypher-input").value = EXAMPLES[sel.value]; cypher(); });
  $("cypher-input").value = EXAMPLES[sel.value];

  let hubsLoaded = false;
  for (const tab of document.querySelectorAll(".tabs button")) {
    tab.addEventListener("click", () => {
      for (const t of document.querySelectorAll(".tabs button")) t.setAttribute("aria-selected", String(t === tab));
      for (const p of document.querySelectorAll(".panel")) p.hidden = p.id !== `tab-${tab.dataset.tab}`;
      if (tab.dataset.tab === "hubs" && !hubsLoaded) { hubsLoaded = true; hubs(); }
    });
  }

  $("main").hidden = false;
  await numbers();
  // Start with repositories whose hidden moving code belongs to someone other than them or GitHub.
  const hidden = await query(`
    MATCH (p:Publisher)-[:OWNS]->(r:Repo) WHERE r.direct_moving = 0 AND r.own_deep = 0 AND r.other_deep > 0
    MATCH (r)-[:HAS_WORKFLOW]->(:Workflow)-[:HAS_JOB]->(j:Job {privileged: true})-[:RUNS_MOVING {in_other_files: true}]->(v:Version)
    WHERE v.owner <> toLower(p.name) AND NOT v.owner IN ['actions', 'github']
    RETURN DISTINCT r.name AS name, r.stars AS stars ORDER BY stars DESC LIMIT 8`);
  chips($("scan-chips"), hidden.rows.map((r) => r.name), scan);
  // Show a first example in the same step, so it can never replace a visitor's own choice.
  if (hidden.rows.length && !$("scan-input").value) scan(hidden.rows[0].name);
  const all = await query("MATCH (r:Repo) WHERE r.uses_count > 0 RETURN r.name AS name ORDER BY r.stars DESC");
  $("repo-list").replaceChildren(...all.rows.map((r) => el("option", { value: r.name })));
  const acts = await query(Q.MOST_TRUSTED, { limit: 400 });
  $("action-list").replaceChildren(...acts.rows.map((r) => el("option", { value: r.action })));
  const throughOthers = await query(`
    MATCH (a:Action)<-[:VERSION_OF]-(:Version {pinned: false})<-[m:RUNS_MOVING]-(j:Job)
    WITH a, j, min(m.depth) AS nearest WHERE nearest > 1
    RETURN a.name AS name, count(j) AS jobs ORDER BY jobs DESC, name LIMIT 6`);
  chips($("takeover-chips"), throughOthers.rows.map((r) => r.name), takeover);
}

(async () => {
  Q = await (await fetch("queries.json")).json();
  worker.postMessage({ type: "load", url: "data/graph.json.gz" });
})();
