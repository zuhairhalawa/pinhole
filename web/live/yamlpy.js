// Reads YAML text the way pinhole/parse.py does, so the page and the command line
// give the same facts for the same file. The Python side uses PyYAML's SafeLoader
// (YAML 1.1) with two changes: `on`, `yes`, `no`, `off` stay text, and every
// mapping remembers its line numbers.
//
// The text comes from strangers. So this reader:
//   - never runs anything from the file (there are no custom tags, no functions);
//   - keeps mappings in a Map, never in object properties, so a key such as
//     `__proto__` or `constructor` is only a string;
//   - gives one shared value for a YAML alias and never copies it, so an "alias
//     bomb" cannot grow;
//   - refuses text that is too long or nested too deep.
import { Composer, Lexer, Parser, isAlias, isMap, isScalar, isSeq } from "../vendor/yaml/browser/dist/index.js";

export const MAX_TEXT = 1_000_000;   // characters in one file
export const MAX_DEPTH = 120;        // collections inside collections

// PyYAML refuses text with these characters (yaml/reader.py, NON_PRINTABLE).
const NON_PRINTABLE = /[^\x09\x0A\x0D\x20-\x7E\x85\xA0-\uD7FF\uE000-\uFFFD\u{10000}-\u{10FFFF}]/u;
// PyYAML counts all of these as the end of a line (yaml/reader.py, forward()).
const LINE_BREAK = /\r\n|[\n\r\x85\u2028\u2029]/g;

class Unreadable extends Error {}

// GitHub and PyYAML accept quoted text, and lists or mappings written in brackets,
// whose later lines are indented less than their key. The YAML standard does not,
// and this library follows the standard. Inside those two forms the indentation
// rule is switched off; a "---" or "..." line still ends them.
class LenientLexer extends Lexer {
  *parseQuotedScalar() {
    const keep = this.indentNext;
    this.indentNext = 0;
    try { return yield* super.parseQuotedScalar(); } finally { this.indentNext = keep; }
  }

  *parseFlowCollection() {
    const keep = this.indentNext;
    this.indentNext = 0;
    try { return yield* super.parseFlowCollection(); } finally { this.indentNext = keep; }
  }
}

// A tab after the first word of a line becomes a space, as in pinhole/parse.py (untab).
function untab(text) {
  if (!text.includes("\t")) return text;
  return text.split("\n").map((line) => {
    if (!line.includes("\t")) return line;
    const head = line.length - line.replace(/^[ \t]+/, "").length;
    return line.slice(0, head) + line.slice(head).replaceAll("\t", " ");
  }).join("\n");
}
const fail = (why) => { throw new Unreadable(why); };

// ---------------------------------------------------------------- Python values

// A scalar that Python does not read as text: a number, a date, bytes, a set.
// `str` is what Python's str() gives for it; `truthy` is what `if value:` sees.
export class PyValue {
  constructor(kind, str, truthy = true) { this.kind = kind; this.str = str; this.truthy = truthy; }
}

export class PyMap {
  constructor(line) { this.line = line; this.lines = new Map(); this.items = new Map(); }
  // Value under a text key. `undefined` means the key is not there; null is Python's None.
  get(name) { const e = this.items.get("s:" + name); return e ? e[1] : undefined; }
  has(name) { return this.items.has("s:" + name); }
  lineOf(name) { return this.lines.has(name) ? this.lines.get(name) : this.line; }
  // [str(key), value] in the order Python's dict keeps them.
  entries() { return this.items.values(); }
}

export const isPyMap = (v) => v instanceof PyMap;
export const isText = (v) => typeof v === "string";

// Python's str(value) for any scalar this reader can produce.
export function pyStr(v) {
  if (typeof v === "string") return v;
  if (v === null || v === undefined) return "None";
  if (v === true) return "True";
  if (v === false) return "False";
  if (v instanceof PyValue) return v.str;
  return "";   // a list or mapping: Python prints its repr, which nothing here relies on
}

// Python's truth test: None, False, 0, "" and an empty list are false.
export function pyTruthy(v) {
  if (v === null || v === undefined || v === false || v === "") return false;
  if (v instanceof PyValue) return v.truthy;
  if (Array.isArray(v)) return v.length > 0;
  return true;
}

// repr() of a Python float: the shortest digits, with Python's choice of notation.
function pyFloat(x) {
  if (Number.isNaN(x)) return "nan";
  if (!Number.isFinite(x)) return x > 0 ? "inf" : "-inf";
  if (x === 0) return Object.is(x, -0) ? "-0.0" : "0.0";
  const [mant, expText] = Math.abs(x).toExponential().split("e");
  const exp = Number(expText), digits = mant.replace(".", ""), sign = x < 0 ? "-" : "";
  if (exp < -4 || exp >= 16) {
    const frac = digits.length > 1 ? "." + digits.slice(1) : "";
    return `${sign}${digits[0]}${frac}e${exp < 0 ? "-" : "+"}${String(Math.abs(exp)).padStart(2, "0")}`;
  }
  if (exp < 0) return `${sign}0.${"0".repeat(-exp - 1)}${digits}`;
  if (digits.length <= exp + 1) return `${sign}${digits}${"0".repeat(exp + 1 - digits.length)}.0`;
  return `${sign}${digits.slice(0, exp + 1)}.${digits.slice(exp + 1)}`;
}

// ---------------------------------------------------------------- plain scalars

// yaml/resolver.py: the pattern that decides the type of an unquoted scalar,
// in PyYAML's order. The bool pattern is the one from pinhole/parse.py.
const BOOL = /^(?:true|True|TRUE|false|False|FALSE)$/;
const FLOAT = /^(?:[-+]?(?:[0-9][0-9_]*)\.[0-9_]*(?:[eE][-+][0-9]+)?|\.[0-9][0-9_]*(?:[eE][-+][0-9]+)?|[-+]?[0-9][0-9_]*(?::[0-5]?[0-9])+\.[0-9_]*|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN))$/;
const INT = /^(?:[-+]?0b[0-1_]+|[-+]?0[0-7_]+|[-+]?(?:0|[1-9][0-9_]*)|[-+]?0x[0-9a-fA-F_]+|[-+]?[1-9][0-9_]*(?::[0-5]?[0-9])+)$/;
const NULL = /^(?:~|null|Null|NULL|)$/;
const TIMESTAMP = /^(?:[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]|[0-9][0-9][0-9][0-9]-[0-9][0-9]?-[0-9][0-9]?(?:[Tt]|[ \t]+)[0-9][0-9]?:[0-9][0-9]:[0-9][0-9](?:\.[0-9]*)?(?:[ \t]*(?:Z|[-+][0-9][0-9]?(?::[0-9][0-9])?))?)$/;
// yaml/constructor.py, timestamp_regexp
const TIMESTAMP_PARTS = /^([0-9][0-9][0-9][0-9])-([0-9][0-9]?)-([0-9][0-9]?)(?:(?:[Tt]|[ \t]+)([0-9][0-9]?):([0-9][0-9]):([0-9][0-9])(?:\.([0-9]*))?(?:[ \t]*(Z|([-+])([0-9][0-9]?)(?::([0-9][0-9]))?))?)?$/;

function kindOfPlain(text) {
  const c = text[0] || "";
  if ("tTfF".includes(c) && c && BOOL.test(text)) return "bool";
  if ("-+0123456789.".includes(c) && c && FLOAT.test(text)) return "float";
  if ("-+0123456789".includes(c) && c && INT.test(text)) return "int";
  if (text === "<<") return "merge";
  if ((c === "" || "~nN".includes(c)) && NULL.test(text)) return "null";
  if ("0123456789".includes(c) && c && TIMESTAMP.test(text)) return "timestamp";
  if (text === "=") return "value";
  return "str";
}

function pyInt(text) {
  let v = text.replaceAll("_", ""), sign = 1n;
  if (v[0] === "-") sign = -1n;
  if (v[0] === "+" || v[0] === "-") v = v.slice(1);
  let n;
  if (v === "0") n = 0n;
  else if (v.startsWith("0b")) n = v.length > 2 ? BigInt(v) : fail("empty number");
  else if (v.startsWith("0x")) n = v.length > 2 ? BigInt(v) : fail("empty number");
  else if (v[0] === "0") n = BigInt("0o" + v);
  else if (v.includes(":")) n = v.split(":").reduce((sum, part) => sum * 60n + BigInt(part), 0n);
  else n = BigInt(v);
  n *= sign;
  return new PyValue("int", n.toString(), n !== 0n);
}

function pyFloatValue(text) {
  let v = text.replaceAll("_", "").toLowerCase(), sign = 1;
  if (v[0] === "-") sign = -1;
  if (v[0] === "+" || v[0] === "-") v = v.slice(1);
  let x;
  if (v === ".inf") x = sign * Infinity;
  else if (v === ".nan") x = NaN;
  else if (v.includes(":")) x = sign * v.split(":").reduce((sum, part) => sum * 60 + Number(part), 0);
  else x = sign * Number(v);
  return new PyValue("float", pyFloat(x), x !== 0);
}

const pad = (n, w = 2) => String(n).padStart(w, "0");

// datetime.date or datetime.datetime; Python raises ValueError for an impossible one.
function pyTimestamp(text) {
  const m = TIMESTAMP_PARTS.exec(text) || fail("bad timestamp");
  const [year, month, day] = [Number(m[1]), Number(m[2]), Number(m[3])];
  const leap = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
  const last = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1];
  if (year < 1 || month < 1 || month > 12 || day < 1 || day > last) fail("impossible date");
  const date = `${pad(year, 4)}-${pad(month)}-${pad(day)}`;
  if (m[4] === undefined) return new PyValue("date", date);
  const [hour, minute, second] = [Number(m[4]), Number(m[5]), Number(m[6])];
  if (hour > 23 || minute > 59 || second > 59) fail("impossible time");
  const micro = m[7] ? Number(m[7].slice(0, 6).padEnd(6, "0")) : 0;
  let zone = "";
  if (m[8] === "Z") zone = "+00:00";
  else if (m[8]) {
    const minutes = Number(m[10]) * 60 + Number(m[11] || 0);
    if (minutes >= 24 * 60) fail("impossible time zone");
    zone = `${minutes ? m[9] : "+"}${pad(Math.floor(minutes / 60))}:${pad(minutes % 60)}`;
  }
  return new PyValue("datetime", `${date} ${pad(hour)}:${pad(minute)}:${pad(second)}${micro ? "." + pad(micro, 6) : ""}${zone}`);
}

function fromKind(kind, text) {
  switch (kind) {
    case "str": return text;
    case "null": return null;
    case "bool": return text.toLowerCase() === "true";
    case "int": return pyInt(text);
    case "float": return pyFloatValue(text);
    case "timestamp": return pyTimestamp(text);
    // SafeLoader has no constructor for `<<` or `=` as a value: the file is refused.
    default: return fail(`no constructor for ${kind}`);
  }
}

const TAG = "tag:yaml.org,2002:";

function scalarValue(node) {
  const text = String(node.value ?? "");
  if (node.tag === "!") return text;   // the "no special type" tag
  if (!node.tag) return node.type === "PLAIN" || node.type === undefined ? fromKind(kindOfPlain(text), text) : text;
  // An explicit tag such as `!!str 1`. Only YAML's own tags are accepted, as in SafeLoader.
  if (!node.tag.startsWith(TAG)) fail(`unknown tag ${node.tag}`);
  const kind = node.tag.slice(TAG.length);
  if (kind === "str") return text;
  if (kind === "binary") return new PyValue("bytes", "");
  if (["null", "bool", "int", "float", "timestamp"].includes(kind)) {
    const ok = { null: NULL, bool: BOOL, int: INT, float: FLOAT, timestamp: TIMESTAMP }[kind].test(text);
    return ok ? fromKind(kind, text) : fail(`bad ${kind}`);
  }
  return fail(`unknown tag ${node.tag}`);
}

// The identity of a mapping key in Python. Text and numbers never collide, but
// 1, 1.0 and True are one key there, and so are 0, 0.0 and False.
function keyId(v) {
  if (typeof v === "string") return "s:" + v;
  if (v === null) return "n:";
  if (typeof v === "boolean") return v ? "num:1" : "num:0";
  if (v instanceof PyValue && v.kind === "int") return "num:" + v.str;
  if (v instanceof PyValue && v.kind === "float") return /^-?[0-9]+\.0$/.test(v.str) ? "num:" + v.str.slice(0, -2).replace(/^-0$/, "0") : "f:" + v.str;
  if (v instanceof PyValue) return `${v.kind}:${v.str}`;
  return fail("a list or mapping cannot be a key");
}

// ---------------------------------------------------------------- the reader

// Where PyYAML says a node starts: at its `&anchor` or `!tag` when it has one.
function propertyStarts(tokens) {
  const starts = new Map();
  const note = (before, node) => {
    if (!node || !before) return;
    const prop = before.find((t) => t.type === "anchor" || t.type === "tag");
    if (prop) starts.set(node, prop.offset);
  };
  const todo = [...tokens];
  while (todo.length) {
    const t = todo.pop();
    if (!t) continue;
    if (t.type === "document") { note(t.start, t.value); todo.push(t.value); }
    else if (t.items) {
      for (const item of t.items) {
        if (item.key || item.sep) { note(item.start, item.key); note(item.sep, item.value); }
        else note(item.start, item.value);
        todo.push(item.key, item.value);
      }
    }
  }
  return starts;
}

function lineTable(text) {
  const starts = [0];
  for (const m of text.matchAll(LINE_BREAK)) starts.push(m.index + m[0].length);
  return (offset) => {
    let lo = 0, hi = starts.length - 1;
    while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (starts[mid] <= offset) lo = mid; else hi = mid - 1; }
    return lo + 1;
  };
}

/** The value of a YAML text as Python would build it, or null when Python refuses the file. */
export function loadYaml(text) {
  try {
    return load(text);
  } catch (err) {
    if (err instanceof Unreadable || err instanceof RangeError) return null;
    throw err;
  }
}

function load(text) {
  if (typeof text !== "string" || text.length > MAX_TEXT) fail("too long");
  if (NON_PRINTABLE.test(text)) fail("unacceptable character");
  text = untab(text);
  const parser = new Parser();
  parser.lexer = new LenientLexer();
  const tokens = [...parser.parse(text)];
  const docs = [...new Composer({ schema: "failsafe", version: "1.1", merge: false, uniqueKeys: false, prettyErrors: false, keepSourceTokens: true })
    .compose(tokens, true, text.length)];
  if (docs.length !== 1 || docs[0].errors.length) fail("not one readable document");
  const doc = docs[0];
  if (!doc.contents) return null;

  const props = propertyStarts(tokens), lineAt = lineTable(text);
  const lineOf = (node) => lineAt(props.get(node.srcToken) ?? node.range[0]);
  const target = (node) => {
    for (let hops = 0; isAlias(node); hops++) {
      if (hops > 100) fail("alias chain");
      node = node.resolve(doc) || fail("undefined alias");
    }
    return node;
  };

  // PyYAML refuses a second anchor with the same name.
  const anchors = new Set();
  const walk = [doc.contents];
  for (let seen = 0; walk.length; seen++) {
    const n = walk.pop();
    if (!n || isAlias(n)) continue;
    if (n.anchor !== undefined) { if (anchors.has(n.anchor)) fail("duplicate anchor"); anchors.add(n.anchor); }
    if (isMap(n)) for (const p of n.items) walk.push(p.key, p.value);
    else if (isSeq(n)) walk.push(...n.items);
  }

  // `<<: *base` puts the pairs of `base` in front of the mapping's own pairs.
  const flat = new Map(), flattening = new Set();
  const pairsOf = (map) => {
    if (flat.has(map)) return flat.get(map);
    if (flattening.has(map)) return [];   // it merges itself: nothing new to add
    flattening.add(map);
    const merged = [], own = [];
    for (const pair of map.items) {
      const key = pair.key;
      const isMerge = key && isScalar(key) && (key.tag ? key.tag === TAG + "merge" : (key.type === "PLAIN" && key.value === "<<"));
      if (!isMerge) { own.push(pair); continue; }
      const value = target(pair.value);
      if (isMap(value)) merged.push(...pairsOf(value));
      else if (isSeq(value)) {
        const parts = value.items.map((item) => { const m = target(item); return isMap(m) ? pairsOf(m) : fail("merge needs mappings"); });
        for (const part of parts.reverse()) merged.push(...part);
      } else fail("merge needs a mapping");
    }
    flattening.delete(map);
    const all = merged.concat(own);
    flat.set(map, all);
    return all;
  };

  // Mappings are built at once; lists are filled afterwards, as PyYAML does. So a
  // list may hold itself, and a mapping that holds itself directly is refused.
  const built = new Map(), building = new Set(), later = [];
  const build = (raw, depth) => {
    const node = target(raw);
    if (!node) return null;   // nothing written: Python's None
    if (built.has(node)) return built.get(node);
    if (depth > MAX_DEPTH) fail("nested too deep");
    if (isScalar(node)) { const v = scalarValue(node); built.set(node, v); return v; }
    if (node.tag && node.tag !== "!" && !["map", "seq"].includes(node.tag.replace(TAG, ""))) {
      // !!set, !!omap, !!pairs give Python a set or a list of pairs: neither is a mapping.
      if (["set", "omap", "pairs"].includes(node.tag.replace(TAG, ""))) { const v = new PyValue("other", ""); built.set(node, v); return v; }
      fail(`unknown tag ${node.tag}`);
    }
    if (isSeq(node)) {
      const list = [];
      built.set(node, list);
      later.push(() => { for (const item of node.items) list.push(build(item, depth + 1)); });
      return list;
    }
    if (!isMap(node)) fail("unknown node");
    if (building.has(node)) fail("a mapping holds itself");
    building.add(node);
    const map = new PyMap(lineOf(node));
    for (const pair of pairsOf(node)) {
      const keyNode = target(pair.key), key = build(keyNode, depth + 1);
      const id = keyId(key), valueNode = target(pair.value), value = build(valueNode, depth + 1);
      const user = typeof key === "string" && (key === "__line__" || key === "__lines__");
      // A key written twice keeps its first spelling and its last value, as a Python dict does.
      if (!user) map.items.set(id, [map.items.has(id) ? map.items.get(id)[0] : pyStr(key), value]);
      if (!keyNode || isScalar(keyNode)) map.lines.set(keyNode ? String(keyNode.value ?? "") : "", lineOf(valueNode || keyNode || node));
    }
    building.delete(node);
    built.set(node, map);
    return map;
  };

  const root = build(doc.contents, 0);
  while (later.length) for (const fill of later.splice(0)) fill();
  return root;
}
