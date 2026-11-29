// Turns workflow and action YAML text into plain facts. This is pinhole/parse.py
// in JavaScript: the same rules, the same field names, the same line numbers.
// tests/test_live_parity.py runs both on the same files and compares the results.
//
// Nothing here talks to the network or to Relate.
import { byCodePoint } from "./order.js";
import { PyMap, PyValue, loadYaml, pyStr, pyTruthy } from "./yamlpy.js";

const SHA_RE = /^[0-9a-f]{40}$/;
const DIGEST_RE = /@sha256:[0-9a-f]{64}$/;
const EXPR_RE = /\$\{\{(.*?)\}\}/gs;
// `secrets.NAME` or `secrets['NAME']`, not `steps.secrets.x` or a file called `.secrets.x`
const SECRET_RE = /(?<![\p{L}\p{N}_.\-])secrets(?:\.([A-Za-z_][\p{L}\p{N}_]*)|\[\s*['"]([A-Za-z_][\p{L}\p{N}_]*)['"]\s*\])/gu;
const ALL_SECRETS_RE = /toJSON\(\s*secrets\s*\)/i;
// owner/repo[/path]@ref
const USES_RE = /^([A-Za-z0-9_.-]+)\/([A-Za-z0-9_.-]+)((?:\/[^@]+)?)@([^\n]+)$/;

// What Python's str.strip() removes.
const SPACE = "\\t\\n\\v\\f\\r\\x1c-\\x1f \\x85\\xa0" + [0x1680, 0x2028, 0x2029, 0x202f, 0x205f, 0x3000]
  .map((c) => String.fromCharCode(c)).join("") + String.fromCharCode(0x2000) + "-" + String.fromCharCode(0x200a);
const STRIP = new RegExp(`^[${SPACE}]+|[${SPACE}]+$`, "g");
const strip = (s) => s.replace(STRIP, "");
const stripSlashes = (s) => s.replace(/^\/+|\/+$/g, "");
const isYamlFile = (path) => path.endsWith(".yml") || path.endsWith(".yaml");

const isScalar = (v) => v === null || typeof v === "string" || typeof v === "boolean" || v instanceof PyValue;

/**
 * Describe one `uses:` value. kind is one of: action, reusable, local, docker.
 * `pinned` is true only when the reference cannot move: a full commit SHA, an
 * image digest, or a local path (same commit as the caller).
 */
export function classifyUses(text) {
  const uses = strip(String(text));
  if (!uses) return null;
  if (uses.startsWith("docker://")) {
    const rest = uses.slice("docker://".length), at = rest.indexOf("@");
    let name = at < 0 ? rest : rest.slice(0, at);
    const digest = at < 0 ? "" : rest.slice(at + 1);
    const last = name.slice(name.lastIndexOf("/") + 1);          // a registry port is not a tag
    const tag = last.includes(":") ? last.slice(last.indexOf(":") + 1) : "";
    if (tag) name = name.slice(0, name.length - tag.length - 1);
    return { kind: "docker", key: uses, name, ref: digest || tag || "latest", pinned: DIGEST_RE.test(uses) };
  }
  if (uses.startsWith("./") || uses.startsWith(".\\") || uses === ".") {
    const path = stripSlashes(uses.slice(2));
    return { kind: "local", path, reusable: isYamlFile(path), pinned: true };
  }
  const m = USES_RE.exec(uses);
  if (!m) return null;
  const owner = m[1], path = stripSlashes(m[3]), ref = strip(m[4]);
  const repo = `${owner}/${m[2]}`, name = repo + (path ? `/${path}` : "");
  const reusable = isYamlFile(path);
  return { kind: reusable ? "reusable" : "action", owner, repo, path, name, ref, key: `${name}@${ref}`, pinned: SHA_RE.test(ref) };
}

// classify_uses(value) for a value read from YAML. Python calls str() on it first;
// the text of a list or mapping never looks like a reference.
const classifyValue = (v) => (isScalar(v) ? classifyUses(pyStr(v)) : null);

/** Secret names read under obj, and whether it reads the whole secrets set.
 *  GITHUB_TOKEN is left out: what it may do is set by `permissions`.
 *  A list or mapping reached again through a YAML alias is read once. */
function secretsIn(obj) {
  const names = new Set(), seen = new Set(), seenIf = new Set(), todo = [[obj, ""]];
  let everything = false;
  while (todo.length) {
    const [cur, key] = todo.pop();
    if (cur instanceof PyMap) {
      if (seen.has(cur)) continue;
      seen.add(cur);
      for (const [k, v] of cur.entries()) todo.push([v, k]);
    } else if (Array.isArray(cur)) {
      const marks = key === "if" ? seenIf : seen;
      if (marks.has(cur)) continue;
      marks.add(cur);
      for (const v of cur) todo.push([v, key]);
    } else if (typeof cur === "string") {
      const found = Array.from(cur.matchAll(EXPR_RE), (m) => m[1]);
      for (const expr of found.length ? found : key === "if" ? [cur] : []) {
        everything = everything || ALL_SECRETS_RE.test(expr);
        for (const m of expr.matchAll(SECRET_RE)) names.add(m[1] || m[2]);
      }
    }
  }
  for (const n of names) if (n.toUpperCase() === "GITHUB_TOKEN") names.delete(n);
  return [names, everything];
}

/** A `container:` or `services:` image. It runs code just like an action does. */
function imageUse(value, line, via) {
  if (!isScalar(value) && value !== undefined) return null;   // a list or mapping is not an image name
  const image = strip(pyTruthy(value) ? pyStr(value) : "");
  if (!image) return null;
  if (image.includes("${{")) return { kind: "dynamic" };       // chosen while the job runs; we cannot know it
  const c = classifyUses("docker://" + (image.startsWith("docker://") ? image.slice("docker://".length) : image));
  if (c) Object.assign(c, { step: 0, line, raw: image, via });
  return c;
}

function imagesOfJob(job) {
  const found = [], container = job.get("container");
  if (typeof container === "string") found.push(imageUse(container, job.lineOf("container"), "container"));
  else if (container instanceof PyMap) found.push(imageUse(container.get("image"), container.lineOf("image"), "container"));
  const services = job.get("services");
  if (services instanceof PyMap) {
    for (const [, svc] of services.entries()) {
      if (svc instanceof PyMap) found.push(imageUse(svc.get("image"), svc.lineOf("image"), "service"));
    }
  }
  return found.filter(Boolean);
}

/** Scopes with write access. null means "not declared" (the repository default applies). */
function tokenWrites(perms) {
  if (typeof perms === "string") return perms === "write-all" ? ["all"] : [];
  if (perms instanceof PyMap) return Array.from(perms.entries()).filter(([, v]) => v === "write").map(([k]) => k).sort(byCodePoint);
  return null;
}

function triggers(on) {
  if (typeof on === "string") return [on];
  if (Array.isArray(on)) return on.map(pyStr).sort(byCodePoint);
  if (on instanceof PyMap) return Array.from(on.entries(), ([k]) => k).sort(byCodePoint);
  return [];
}

function usesFromSteps(steps) {
  const out = [];
  if (!Array.isArray(steps)) return out;
  steps.forEach((step, idx) => {
    if (!(step instanceof PyMap) || !step.has("uses")) return;
    const value = step.get("uses"), c = classifyValue(value);
    if (!c) return;
    Object.assign(c, { step: idx + 1, line: step.lineOf("uses"), raw: strip(pyStr(value)) });
    out.push(c);
  });
  return out;
}

/** Facts from one workflow file (also used for reusable workflows). */
export function parseWorkflow(text) {
  const doc = loadYaml(text);
  if (!(doc instanceof PyMap) || !(doc.get("jobs") instanceof PyMap)) return null;
  const topPerms = tokenWrites(doc.get("permissions"));
  const [topSecrets, topAll] = secretsIn(doc.get("env"));        // reaches every job
  const jobs = [];
  for (const [jobId, job] of doc.get("jobs").entries()) {
    if (!(job instanceof PyMap)) continue;
    const uses = [];
    if (job.has("uses")) {                                        // the job calls a reusable workflow
      const value = job.get("uses"), c = classifyValue(value);
      if (c) uses.push(Object.assign(c, { step: 0, line: job.lineOf("uses"), raw: strip(pyStr(value)) }));
    }
    uses.push(...usesFromSteps(job.get("steps")));
    const images = imagesOfJob(job);
    uses.push(...images.filter((i) => i.kind !== "dynamic"));
    const perms = tokenWrites(job.get("permissions"));
    const [names, everything] = secretsIn(job);
    jobs.push({
      id: jobId,
      line: job.line,
      uses,
      unresolved: images.filter((i) => i.kind === "dynamic").length,
      secrets: Array.from(new Set([...names, ...topSecrets])).sort(byCodePoint),
      // passes every secret on, or reads the whole set
      inherits_secrets: job.get("secrets") === "inherit" || everything || topAll,
      token_writes: perms === null ? topPerms : perms,           // null = not declared
    });
  }
  const name = doc.get("name");
  const named = typeof name === "string" || typeof name === "boolean" || (name instanceof PyValue && (name.kind === "int" || name.kind === "float"));
  return { name: named ? pyStr(name) : "", triggers: triggers(doc.get("on")), jobs };
}

/** Facts from one action.yml. */
export function parseAction(text) {
  const doc = loadYaml(text);
  if (!(doc instanceof PyMap) || !(doc.get("runs") instanceof PyMap)) return null;
  const runs = doc.get("runs");
  const text0 = (key) => (runs.has(key) ? (isScalar(runs.get(key)) ? pyStr(runs.get(key)) : "") : "");
  const using = text0("using").toLowerCase();
  let runtime, uses = [];
  if (using === "composite") {
    runtime = "composite";
    uses = usesFromSteps(runs.get("steps"));
  } else if (using === "docker") {
    runtime = "docker";
    const image = text0("image");
    if (image.startsWith("docker://")) {
      const c = classifyUses(image);
      if (c) uses.push(Object.assign(c, { step: 0, line: runs.lineOf("image"), raw: image }));
    }
  } else if (using.startsWith("node")) {
    runtime = "node";
  } else {
    runtime = using || "unknown";
  }
  return { runtime, uses };
}
