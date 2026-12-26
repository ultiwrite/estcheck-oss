// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 DWS Offshore Fund
// Independent zero-dependency JavaScript/ESM Reference Implementation of EDX v0.1, v0.2 & v0.3.
// Implements strict RFC 8259 raw JSON scanning (duplicate keys, depth limit, lone surrogates),
// strict RFC 8785 (JCS) canonicalization, ISO-8601 calendar validation, foundation ancestry DAG
// cycle detection, CiTO predicates, withdrawals, and missingness bounds.
// Works in both Node.js (>=20) and WebCrypto browsers without invoking Python or Go.

export const DEFAULT_MAX_BYTES = 10 * 1024 * 1024;
export const DEFAULT_MAX_DEPTH = 32;
export const DEFAULT_MAX_NODES = 100000;
export const DEFAULT_MAX_RELATIONS = 250000;
export const DEFAULT_MAX_ANCESTRY_EDGES = 50000;

export const CORE_RELATIONS = Object.freeze(
  new Set([
    "SHARED_DATASET",
    "SHARED_COHORT",
    "SHARED_EXPERIMENTAL_INFRASTRUCTURE",
    "SHARED_ANALYTICAL_PIPELINE",
    "SHARED_FUNDING",
    "SHARED_INSTITUTIONAL_LINEAGE",
    "SHARED_AUTHORSHIP",
    "REUSED_METHOD_ASSUMPTION",
    "REUSED_BENCHMARK",
    "SHARED_FOUNDATIONAL_REF",
    "DIRECT_REPLICATION",
    "CONCEPTUAL_REPLICATION",
    "INDEPENDENT_CORROBORATION",
    "DERIVATIVE_EVIDENCE",
    "CIRCULAR_SUPPORT",
    "RETRACTION_DEPENDENCY",
    "CORRECTION_DEPENDENCY",
  ])
);

export const CONTEXTUAL_RELATIONS = Object.freeze(
  new Set(["SHARED_FUNDING", "SHARED_INSTITUTIONAL_LINEAGE", "SHARED_AUTHORSHIP"])
);

const VALID_STATUSES = new Set(["OBSERVED", "INFERRED", "UNRESOLVED"]);
const VALID_COMPLETENESS = new Set(["complete", "partial_snapshot", "delta_patch"]);
const VALID_CATEGORIES = new Set(["primary_epistemic", "contextual_non_sufficient", "corroboration"]);
const VALID_CONFLICT_TYPES = new Set([
  "epistemic_contradiction",
  "strength_divergence",
  "identity_ambiguity",
  "temporal_discrepancy",
]);
const VALID_RESOLUTION_STATES = new Set(["open_dispute", "superseded", "adjudicated"]);
const VALID_DERIVATION_KINDS = new Set([
  "item_subset",
  "reannotated_subset",
  "filtered_corpus",
  "partial_cohort_overlap",
  "shared_ontology_only",
  "shared_harness_only",
  "derived_summary",
]);
const VALID_WITHDRAWAL_TYPES = new Set([
  "retraction",
  "expression_of_concern",
  "correction",
  "author_withdrawal",
]);

const CUSTOM_REL_PATTERN = /^[a-z][a-z0-9_-]{1,24}:[A-Z][A-Z0-9_]{1,48}$/;
const CITO_PATTERN = /^cito:[a-zA-Z][a-zA-Z0-9_]{1,48}$/;
const SEMVER_PATTERN = /^(\d+)\.(\d+)\.(\d+)$/;
const IDENT_BAD_PATTERN = /[\s\x00-\x1f\x7f]/;
const ISO_DATE_PATTERN = /^(\d{4})-(\d{2})-(\d{2})$/;
const RFC3339_UTC_PATTERN = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,9}))?Z$/;

const NUM_STICKY_RE = /-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?/y;
const EXACT_INT_TOKEN_RE = /^-?(?:0|[1-9]\d*)$/;

function parseSemver(v) {
  if (typeof v !== "string") return null;
  const m = SEMVER_PATTERN.exec(v);
  return m ? [Number(m[1]), Number(m[2]), Number(m[3])] : null;
}

function cmpSemver(a, b) {
  for (let i = 0; i < 3; i++) {
    if (a[i] !== b[i]) return a[i] - b[i];
  }
  return 0;
}

function unicodeCodePointLength(s) {
  let count = 0;
  for (let i = 0; i < s.length; i++) {
    const cu = s.charCodeAt(i);
    if (cu >= 0xd800 && cu <= 0xdbff && i + 1 < s.length) {
      const next = s.charCodeAt(i + 1);
      if (next >= 0xdc00 && next <= 0xdfff) i++;
    }
    count++;
  }
  return count;
}

function isValidIdentifier(v) {
  if (typeof v !== "string" || IDENT_BAD_PATTERN.test(v)) return false;
  const cpLen = unicodeCodePointLength(v);
  return cpLen >= 1 && cpLen <= 512;
}

function isValidCalendarDate(y, m, d) {
  if (m < 1 || m > 12 || d < 1 || d > 31) return false;
  const dt = new Date(0);
  dt.setUTCFullYear(y, m - 1, d);
  return dt.getUTCFullYear() === y && dt.getUTCMonth() === m - 1 && dt.getUTCDate() === d;
}

function isValidIsoDate(v) {
  if (typeof v !== "string") return false;
  const m = ISO_DATE_PATTERN.exec(v);
  if (!m) return false;
  return isValidCalendarDate(Number(m[1]), Number(m[2]), Number(m[3]));
}

function isValidRfc3339Utc(v) {
  if (typeof v !== "string") return false;
  const m = RFC3339_UTC_PATTERN.exec(v);
  if (!m) return false;
  const [y, mo, d, hh, mm, ss] = m.slice(1, 7).map(Number);
  if (!isValidCalendarDate(y, mo, d)) return false;
  return hh >= 0 && hh <= 23 && mm >= 0 && mm <= 59 && ss >= 0 && ss <= 59;
}

function isExactInt(v) {
  return typeof v === "number" && Number.isInteger(v) && Number.isFinite(v);
}

function isFiniteUnitFloat(v) {
  return typeof v === "number" && Number.isFinite(v) && v >= 0 && v <= 1;
}

// ---------------------------------------------------------------------------
// Strict RFC 8259 Recursive-Descent Scanner (Duplicate Keys, Depth, Surrogates, Raw Int Tokens)
// ---------------------------------------------------------------------------

function scanStrictJson(text, maxDepth) {
  const n = text.length;
  let pos = 0;
  const rawNumTokens = new WeakMap();

  function skipWs() {
    while (pos < n) {
      const c = text.charCodeAt(pos);
      if (c === 0x20 || c === 0x09 || c === 0x0a || c === 0x0d) pos++;
      else break;
    }
  }

  function readString() {
    if (text.charCodeAt(pos) !== 0x22) throw { code: "INVALID_JSON_SYNTAX", msg: `Expected '"' at ${pos}` };
    pos++;
    let out = "";
    while (pos < n) {
      const c = text.charCodeAt(pos);
      if (c === 0x22) {
        pos++;
        return out;
      }
      if (c < 0x20) throw { code: "INVALID_JSON_SYNTAX", msg: `Unescaped control char at ${pos}` };
      if (c === 0x5c) {
        pos++;
        if (pos >= n) throw { code: "INVALID_JSON_SYNTAX", msg: "Unterminated escape" };
        const esc = text.charCodeAt(pos++);
        if (esc === 0x22) out += '"';
        else if (esc === 0x5c) out += "\\";
        else if (esc === 0x2f) out += "/";
        else if (esc === 0x62) out += "\b";
        else if (esc === 0x66) out += "\f";
        else if (esc === 0x6e) out += "\n";
        else if (esc === 0x72) out += "\r";
        else if (esc === 0x74) out += "\t";
        else if (esc === 0x75) {
          const hex = text.slice(pos, pos + 4);
          if (!/^[0-9a-fA-F]{4}$/.test(hex)) throw { code: "INVALID_JSON_SYNTAX", msg: `Bad \\u escape at ${pos}` };
          const codeUnit = parseInt(hex, 16);
          pos += 4;
          if (codeUnit >= 0xd800 && codeUnit <= 0xdbff) {
            if (text.slice(pos, pos + 2) !== "\\u") {
              throw { code: "INVALID_JSON_SYNTAX", msg: "Unpaired high UTF-16 surrogate" };
            }
            const lowHex = text.slice(pos + 2, pos + 6);
            if (!/^[0-9a-fA-F]{4}$/.test(lowHex)) {
              throw { code: "INVALID_JSON_SYNTAX", msg: "Invalid low surrogate escape" };
            }
            const low = parseInt(lowHex, 16);
            if (low < 0xdc00 || low > 0xdfff) {
              throw { code: "INVALID_JSON_SYNTAX", msg: "Unpaired high UTF-16 surrogate" };
            }
            pos += 6;
            out += String.fromCharCode(codeUnit, low);
          } else if (codeUnit >= 0xdc00 && codeUnit <= 0xdfff) {
            throw { code: "INVALID_JSON_SYNTAX", msg: "Unpaired low UTF-16 surrogate" };
          } else {
            out += String.fromCharCode(codeUnit);
          }
        } else {
          throw { code: "INVALID_JSON_SYNTAX", msg: `Illegal escape at ${pos}` };
        }
      } else {
        if (c >= 0xd800 && c <= 0xdbff) {
          if (pos + 1 >= n) throw { code: "INVALID_JSON_SYNTAX", msg: "Unpaired raw high surrogate" };
          const next = text.charCodeAt(pos + 1);
          if (next < 0xdc00 || next > 0xdfff) throw { code: "INVALID_JSON_SYNTAX", msg: "Unpaired raw high surrogate" };
          out += text.slice(pos, pos + 2);
          pos += 2;
        } else if (c >= 0xdc00 && c <= 0xdfff) {
          throw { code: "INVALID_JSON_SYNTAX", msg: "Unpaired raw low surrogate" };
        } else {
          out += text[pos++];
        }
      }
    }
    throw { code: "INVALID_JSON_SYNTAX", msg: "Unterminated JSON string" };
  }

  let lastRawNum = null;

  function readValue(depth) {
    lastRawNum = null;
    skipWs();
    if (pos >= n) throw { code: "INVALID_JSON_SYNTAX", msg: "Unexpected end of JSON" };
    const c = text.charCodeAt(pos);
    if (c === 0x7b) {
      if (depth + 1 > maxDepth) throw { code: "RESOURCE_LIMIT_EXCEEDED", msg: `Nesting depth exceeds ${maxDepth}` };
      pos++;
      skipWs();
      const obj = Object.create(null);
      const seen = new Set();
      let objNums = null;
      if (pos < n && text.charCodeAt(pos) === 0x7d) {
        pos++;
        return obj;
      }
      while (true) {
        skipWs();
        const k = readString();
        if (seen.has(k)) throw { code: "DUPLICATE_JSON_KEY", msg: `Duplicate JSON object key: ${JSON.stringify(k)}` };
        seen.add(k);
        skipWs();
        if (pos >= n || text.charCodeAt(pos) !== 0x3a) throw { code: "INVALID_JSON_SYNTAX", msg: `Expected ':' at ${pos}` };
        pos++;
        const v = readValue(depth + 1);
        if (lastRawNum !== null) {
          if (!objNums) {
            objNums = new Map();
            rawNumTokens.set(obj, objNums);
          }
          objNums.set(k, lastRawNum);
          lastRawNum = null;
        }
        Object.defineProperty(obj, k, { value: v, enumerable: true, writable: true, configurable: true });
        skipWs();
        if (pos >= n) throw { code: "INVALID_JSON_SYNTAX", msg: "Unterminated object" };
        const sep = text.charCodeAt(pos);
        if (sep === 0x2c) {
          pos++;
          continue;
        }
        if (sep === 0x7d) {
          pos++;
          return obj;
        }
        throw { code: "INVALID_JSON_SYNTAX", msg: `Expected ',' or '}' at ${pos}` };
      }
    }
    if (c === 0x5b) {
      if (depth + 1 > maxDepth) throw { code: "RESOURCE_LIMIT_EXCEEDED", msg: `Nesting depth exceeds ${maxDepth}` };
      pos++;
      skipWs();
      const arr = [];
      if (pos < n && text.charCodeAt(pos) === 0x5d) {
        pos++;
        return arr;
      }
      while (true) {
        arr.push(readValue(depth + 1));
        lastRawNum = null;
        skipWs();
        if (pos >= n) throw { code: "INVALID_JSON_SYNTAX", msg: "Unterminated array" };
        const sep = text.charCodeAt(pos);
        if (sep === 0x2c) {
          pos++;
          continue;
        }
        if (sep === 0x5d) {
          pos++;
          return arr;
        }
        throw { code: "INVALID_JSON_SYNTAX", msg: `Expected ',' or ']' at ${pos}` };
      }
    }
    if (c === 0x22) return readString();
    if (text.startsWith("true", pos)) {
      pos += 4;
      return true;
    }
    if (text.startsWith("false", pos)) {
      pos += 5;
      return false;
    }
    if (text.startsWith("null", pos)) {
      pos += 4;
      return null;
    }
    NUM_STICKY_RE.lastIndex = pos;
    const numMatch = NUM_STICKY_RE.exec(text);
    if (numMatch) {
      const raw = numMatch[0];
      pos += raw.length;
      const num = Number(raw);
      if (!Number.isFinite(num)) throw { code: "INVALID_JSON_SYNTAX", msg: `Number out of IEEE-754 finite range: ${raw}` };
      lastRawNum = raw;
      return num;
    }
    throw { code: "INVALID_JSON_SYNTAX", msg: `Unexpected token at ${pos}` };
  }

  const root = readValue(0);
  skipWs();
  if (pos !== n) {
    throw { code: "INVALID_JSON_SYNTAX", msg: `Trailing non-whitespace data at offset ${pos}` };
  }
  return { root, rawNumTokens };
}

// ---------------------------------------------------------------------------
// Strict RFC 8785 (JCS) Canonicalization
// ---------------------------------------------------------------------------

function escapeRfc8785String(s) {
  let out = '"';
  for (let i = 0; i < s.length; i++) {
    const cu = s.charCodeAt(i);
    if (cu >= 0xd800 && cu <= 0xdbff) {
      if (i + 1 >= s.length) throw new Error("Unpaired high surrogate");
      const next = s.charCodeAt(i + 1);
      if (next < 0xdc00 || next > 0xdfff) throw new Error("Unpaired high surrogate");
      out += s[i] + s[i + 1];
      i++;
      continue;
    }
    if (cu >= 0xdc00 && cu <= 0xdfff) throw new Error("Unpaired low surrogate");
    if (cu === 0x22) out += '\\"';
    else if (cu === 0x5c) out += "\\\\";
    else if (cu === 0x08) out += "\\b";
    else if (cu === 0x0c) out += "\\f";
    else if (cu === 0x0a) out += "\\n";
    else if (cu === 0x0d) out += "\\r";
    else if (cu === 0x09) out += "\\t";
    else if (cu < 0x20) out += "\\u" + cu.toString(16).padStart(4, "0");
    else out += s[i];
  }
  return out + '"';
}

/**
 * Strict RFC 8785 (JCS) serialization:
 * - ECMA-262 Number::toString() with -0 -> "0"
 * - Raw Unicode scalar values preserved (no NFC mutation)
 * - Object keys sorted strictly by UTF-16 code units (native JS `<` comparison)
 * - Safe against "__proto__" keys via Object.keys()
 */
export function canonicalizeJcs(value) {
  if (value === null) return "null";
  const t = typeof value;
  if (t === "boolean") return value ? "true" : "false";
  if (t === "number") {
    if (!Number.isFinite(value)) {
      throw new Error(`Non-finite number not allowed in RFC 8785 JCS: ${String(value)}`);
    }
    if (Object.is(value, -0) || value === 0) return "0";
    return String(value);
  }
  if (t === "string") {
    return escapeRfc8785String(value);
  }
  if (Array.isArray(value)) {
    return "[" + value.map(canonicalizeJcs).join(",") + "]";
  }
  if (t === "object") {
    const keys = Object.keys(value).sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
    return "{" + keys.map((k) => escapeRfc8785String(k) + ":" + canonicalizeJcs(value[k])).join(",") + "}";
  }
  throw new Error(`Unsupported value type in RFC 8785 JCS: ${t}`);
}

export function canonicalEdxPayloadString(doc) {
  const core = Object.create(null);
  for (const k of Object.keys(doc)) {
    if (k !== "integrity") {
      Object.defineProperty(core, k, { value: doc[k], enumerable: true, writable: true, configurable: true });
    }
  }
  return canonicalizeJcs(core);
}

export async function computeEdxContentSha256(doc) {
  const str = canonicalEdxPayloadString(doc);
  const bytes = new TextEncoder().encode(str);
  const subtle = globalThis.crypto?.subtle;
  if (!subtle) {
    const { createHash } = await import("node:crypto");
    return createHash("sha256").update(bytes).digest("hex");
  }
  const buf = await subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(buf))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

function detectAncestryCycle(edges) {
  const adj = new Map();
  const nodes = new Set();
  for (const [child, parent] of edges) {
    if (child === parent) return true;
    if (!adj.has(child)) adj.set(child, []);
    adj.get(child).push(parent);
    nodes.add(child);
    nodes.add(parent);
  }
  const color = new Map();
  for (const start of nodes) {
    if ((color.get(start) || 0) !== 0) continue;
    const stack = [[start, 0]];
    color.set(start, 1);
    while (stack.length > 0) {
      const top = stack[stack.length - 1];
      const u = top[0];
      const nbrs = adj.get(u) || [];
      if (top[1] < nbrs.length) {
        const v = nbrs[top[1]++];
        const c = color.get(v) || 0;
        if (c === 1) return true;
        if (c === 0) {
          color.set(v, 1);
          stack.push([v, 0]);
        }
      } else {
        color.set(u, 2);
        stack.pop();
      }
    }
  }
  return false;
}

export async function validateEdxJsonString(rawInput, opts = {}) {
  const maxBytes = opts.maxBytes ?? DEFAULT_MAX_BYTES;
  const maxDepth = opts.maxDepth ?? DEFAULT_MAX_DEPTH;
  let text;
  if (rawInput instanceof Uint8Array) {
    if (rawInput.byteLength > maxBytes) {
      return {
        ok: false,
        error_codes: ["RESOURCE_LIMIT_EXCEEDED"],
        errors: [`[RESOURCE_LIMIT_EXCEEDED] Payload size ${rawInput.byteLength} exceeds limit ${maxBytes}`],
        warnings: [],
        content_sha256_verified: false,
      };
    }
    try {
      text = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(rawInput);
    } catch (err) {
      return {
        ok: false,
        error_codes: ["INVALID_JSON_SYNTAX"],
        errors: [`[INVALID_JSON_SYNTAX] Invalid UTF-8 encoding: ${err.message}`],
        warnings: [],
        content_sha256_verified: false,
      };
    }
  } else {
    text = String(rawInput);
    const byteLen = new TextEncoder().encode(text).byteLength;
    if (byteLen > maxBytes) {
      return {
        ok: false,
        error_codes: ["RESOURCE_LIMIT_EXCEEDED"],
        errors: [`[RESOURCE_LIMIT_EXCEEDED] Payload size ${byteLen} exceeds limit ${maxBytes}`],
        warnings: [],
        content_sha256_verified: false,
      };
    }
  }

  let scanRes;
  try {
    scanRes = scanStrictJson(text, maxDepth);
  } catch (err) {
    const code = err && err.code ? err.code : "INVALID_JSON_SYNTAX";
    const msg = err && err.msg ? err.msg : String(err);
    return {
      ok: false,
      error_codes: [code],
      errors: [`[${code}] ${msg}`],
      warnings: [],
      content_sha256_verified: false,
    };
  }
  return validateEdxBundle(scanRes.root, { ...opts, _rawNumTokens: scanRes.rawNumTokens });
}

export async function validateEdxBundle(doc, opts = {}) {
  const maxNodes = opts.maxNodes ?? DEFAULT_MAX_NODES;
  const maxRelations = opts.maxRelations ?? DEFAULT_MAX_RELATIONS;
  const maxAncestryEdges = opts.maxAncestryEdges ?? DEFAULT_MAX_ANCESTRY_EDGES;
  const rawNumTokens = opts._rawNumTokens || null;
  const errors = [];
  const codes = new Set();
  const warnings = [];

  const fail = (code, msg) => {
    codes.add(code);
    errors.push(`[${code}] ${msg}`);
  };

  function getExactIntBigInt(obj, key) {
    if (!obj || typeof obj !== "object") return null;
    const val = obj[key];
    if (typeof val !== "number" || !Number.isFinite(val)) return null;
    const tokMap = rawNumTokens ? rawNumTokens.get(obj) : null;
    const tok = tokMap ? tokMap.get(key) : null;
    if (tok !== undefined && tok !== null) {
      if (!EXACT_INT_TOKEN_RE.test(tok)) return null;
      const bi = BigInt(tok);
      return (bi < -9007199254740992n || bi > 9007199254740992n) ? null : bi;
    }
    if (!Number.isInteger(val) || Math.abs(val) > 9007199254740992) return null;
    return BigInt(Math.trunc(val));
  }

  if (doc === null || typeof doc !== "object" || Array.isArray(doc)) {
    fail("INVALID_ROOT", "Root document must be a JSON object");
    return { ok: false, error_codes: [...codes].sort(), errors, warnings, content_sha256_verified: false };
  }

  const verStr = typeof doc.edx_version === "string" ? doc.edx_version : "";
  const ver = parseSemver(verStr);
  const isV01 = Boolean(ver && ver[0] === 0 && ver[1] === 1);
  const isV02 = Boolean(ver && ver[0] === 0 && ver[1] === 2);
  const isV03 = Boolean(ver && ver[0] === 0 && ver[1] === 3);
  const isV02Plus = isV02 || isV03;

  if (!isV01 && !isV02 && !isV03) {
    fail("UNSUPPORTED_VERSION", `Unsupported edx_version ${JSON.stringify(verStr)}; expected 0.1.x, 0.2.x, or 0.3.x`);
  }

  if (isV02Plus || Object.prototype.hasOwnProperty.call(doc, "min_compatible_reader")) {
    const minR = parseSemver(doc.min_compatible_reader);
    if (!minR) {
      fail("MISSING_REQUIRED_FIELD", "Missing or malformed min_compatible_reader");
    } else if (cmpSemver(minR, [0, 3, 999]) > 0 || (ver && cmpSemver(minR, ver) > 0)) {
      fail("UNSUPPORTED_VERSION", `min_compatible_reader ${doc.min_compatible_reader} exceeds reader 0.3.x or bundle edx_version ${verStr}`);
    }
  }

  const req = ["edx_version", "id", "created_at", "evidence_items", "foundations", "relations", "integrity"];
  if (isV02Plus) req.push("min_compatible_reader", "graph_completeness", "epistemic_contract");
  for (const field of req) {
    if (!Object.prototype.hasOwnProperty.call(doc, field) || doc[field] === null || doc[field] === undefined) {
      fail("MISSING_REQUIRED_FIELD", `Missing required field: ${field}`);
    }
  }

  if (Object.prototype.hasOwnProperty.call(doc, "id") && doc.id !== null && doc.id !== undefined) {
    if (typeof doc.id !== "string" || !doc.id) fail("MISSING_REQUIRED_FIELD", "id must be non-empty string");
    else if (!isValidIdentifier(doc.id)) fail("INVALID_IDENTIFIER", `Invalid root id: ${doc.id}`);
  }
  if (Object.prototype.hasOwnProperty.call(doc, "created_at") && doc.created_at !== null && doc.created_at !== undefined) {
    if (!isValidRfc3339Utc(doc.created_at)) fail("INVALID_TEMPORAL_RANGE", `Invalid created_at: ${String(doc.created_at)}`);
  }

  if (isV02Plus && !VALID_COMPLETENESS.has(doc.graph_completeness)) {
    fail("INVALID_COMPLETENESS", `Invalid graph_completeness: ${String(doc.graph_completeness)}`);
  }

  const rawEv = Array.isArray(doc.evidence_items) ? doc.evidence_items : null;
  const rawFn = Array.isArray(doc.foundations) ? doc.foundations : null;
  const rawRel = Array.isArray(doc.relations) ? doc.relations : null;
  const rawAnc = Object.prototype.hasOwnProperty.call(doc, "ancestry_edges") ? doc.ancestry_edges : undefined;

  if (rawEv && rawFn && rawEv.length + rawFn.length > maxNodes) {
    fail("RESOURCE_LIMIT_EXCEEDED", `Node count ${rawEv.length + rawFn.length} exceeds limit ${maxNodes}`);
  }
  if (rawRel && rawRel.length > maxRelations) {
    fail("RESOURCE_LIMIT_EXCEEDED", `Relation count ${rawRel.length} exceeds limit ${maxRelations}`);
  }
  if (Array.isArray(rawAnc) && rawAnc.length > maxAncestryEdges) {
    fail("RESOURCE_LIMIT_EXCEEDED", `Ancestry edge count ${rawAnc.length} exceeds limit ${maxAncestryEdges}`);
  }
  if (doc.evidence_items != null && !rawEv) fail("MISSING_REQUIRED_FIELD", "evidence_items must be an array");
  if (doc.foundations != null && !rawFn) fail("MISSING_REQUIRED_FIELD", "foundations must be an array");
  if (doc.relations != null && !rawRel) fail("MISSING_REQUIRED_FIELD", "relations must be an array");

  const contract = doc.epistemic_contract;
  if (isV02Plus || contract !== undefined) {
    if (!contract || typeof contract !== "object" || Array.isArray(contract)) {
      fail("INVALID_CONTRACT", "epistemic_contract must be an object");
    } else {
      if (contract.contextual_ties_non_sufficient !== true) {
        fail("INVALID_CONTRACT", "epistemic_contract.contextual_ties_non_sufficient must be true");
      }
      if (contract.is_misconduct_determination !== false) {
        fail("INVALID_CONTRACT", "epistemic_contract.is_misconduct_determination must be false");
      }
      if (contract.dependency_equated_with_invalidity !== false) {
        fail("INVALID_CONTRACT", "epistemic_contract.dependency_equated_with_invalidity must be false");
      }
      if (isV02Plus && contract.is_universal_truth_score !== false) {
        fail("INVALID_CONTRACT", "epistemic_contract.is_universal_truth_score must be false");
      }
    }
  }

  const customVocab = new Map();
  const rawCvVal = Object.prototype.hasOwnProperty.call(doc, "custom_relation_vocabularies")
    ? doc.custom_relation_vocabularies
    : undefined;
  if (rawCvVal !== undefined && rawCvVal !== null) {
    if (!Array.isArray(rawCvVal)) {
      fail("INVALID_CUSTOM_VOCAB", "custom_relation_vocabularies must be an array");
    } else {
      for (let i = 0; i < rawCvVal.length; i++) {
        const cv = rawCvVal[i];
        if (!cv || typeof cv !== "object" || Array.isArray(cv)) {
          fail("INVALID_CUSTOM_VOCAB", `custom_relation_vocabularies[${i}] must be an object`);
          continue;
        }
        const rt = String(cv.relation_type ?? "");
        const cat = String(cv.epistemic_category ?? "");
        const uri = String(cv.definition_uri ?? "");
        if (!CUSTOM_REL_PATTERN.test(rt)) fail("INVALID_CUSTOM_VOCAB", `Invalid custom relation_type ${rt}`);
        if (CORE_RELATIONS.has(rt)) fail("INVALID_CUSTOM_VOCAB", `Cannot override core relation_type ${rt}`);
        if (!VALID_CATEGORIES.has(cat)) fail("INVALID_CUSTOM_VOCAB", `Invalid epistemic_category ${cat}`);
        if (!uri) fail("INVALID_CUSTOM_VOCAB", `Missing definition_uri for ${rt}`);
        customVocab.set(rt, cat);
      }
    }
  }

  const evIds = new Set();
  for (let i = 0; i < (rawEv ? rawEv.length : 0); i++) {
    const item = rawEv[i];
    if (!item || typeof item !== "object" || typeof item.evidence_id !== "string" || !item.evidence_id) {
      fail("MISSING_REQUIRED_FIELD", `evidence_items[${i}].evidence_id must be a non-empty string`);
      continue;
    }
    if (!isValidIdentifier(item.evidence_id)) fail("INVALID_IDENTIFIER", `Invalid evidence_id: ${item.evidence_id}`);
    if (evIds.has(item.evidence_id)) fail("DUPLICATE_ID", `Duplicate evidence_id: ${item.evidence_id}`);
    evIds.add(item.evidence_id);
    if (item.pub_date !== undefined && item.pub_date !== null && !isValidIsoDate(item.pub_date)) {
      fail("INVALID_TEMPORAL_RANGE", `evidence_items[${i}].pub_date invalid ISO date`);
    }
    if (item.pub_year !== undefined && item.pub_year !== null) {
      const pyBi = getExactIntBigInt(item, "pub_year");
      if (pyBi === null || pyBi < -9007199254740992n || pyBi > 9007199254740992n) {
        fail("INVALID_TEMPORAL_RANGE", `evidence_items[${i}].pub_year must be an exact safe integer`);
      }
    }
  }

  const fnIds = new Set();
  const pfidPairs = [];
  for (let i = 0; i < (rawFn ? rawFn.length : 0); i++) {
    const fn = rawFn[i];
    if (!fn || typeof fn !== "object" || typeof fn.foundation_id !== "string" || !fn.foundation_id) {
      fail("MISSING_REQUIRED_FIELD", `foundations[${i}].foundation_id must be a non-empty string`);
      continue;
    }
    if (!isValidIdentifier(fn.foundation_id)) fail("INVALID_IDENTIFIER", `Invalid foundation_id: ${fn.foundation_id}`);
    if (fnIds.has(fn.foundation_id)) fail("DUPLICATE_ID", `Duplicate foundation_id: ${fn.foundation_id}`);
    fnIds.add(fn.foundation_id);
    if (typeof fn.parent_foundation_id === "string" && fn.parent_foundation_id) {
      pfidPairs.push([fn.foundation_id, fn.parent_foundation_id]);
    }
  }

  if (isV03) {
    for (const id of evIds) {
      if (fnIds.has(id)) fail("NODE_NAMESPACE_COLLISION", `ID ${id} appears in both evidence_items and foundations`);
    }
  }

  const knownIds = new Set([...evIds, ...fnIds]);
  const relIds = new Set();
  const relations = rawRel || [];

  for (let i = 0; i < relations.length; i++) {
    const rel = relations[i];
    if (!rel || typeof rel !== "object" || Array.isArray(rel)) {
      fail("MISSING_REQUIRED_FIELD", `relations[${i}] must be an object`);
      continue;
    }
    if (rel.relation_id !== undefined && rel.relation_id !== null) {
      if (typeof rel.relation_id !== "string" || !rel.relation_id) {
        fail("MISSING_REQUIRED_FIELD", `relations[${i}].relation_id must be non-empty string`);
      } else if (!isValidIdentifier(rel.relation_id)) {
        fail("INVALID_IDENTIFIER", `relations[${i}].relation_id invalid`);
      } else if (relIds.has(rel.relation_id)) {
        fail("DUPLICATE_ID", `Duplicate relation_id: ${rel.relation_id}`);
      } else {
        relIds.add(rel.relation_id);
      }
    }

    const rt = rel.relation_type;
    if (!CORE_RELATIONS.has(rt) && !customVocab.has(rt)) {
      fail("INVALID_RELATION_TYPE", `relations[${i}].relation_type invalid: ${String(rt)}`);
    }
    const isCtxCustom = customVocab.get(rt) === "contextual_non_sufficient";
    if (
      (CONTEXTUAL_RELATIONS.has(rt) || isCtxCustom) &&
      (rel.is_primary_epistemic === true || rel.epistemic_category === "primary_epistemic")
    ) {
      fail("INVALID_CONTRACT", `relations[${i}] contextual relation ${rt} cannot be marked primary_epistemic`);
    }

    if (rel.cito_predicate !== undefined && rel.cito_predicate !== null) {
      if (typeof rel.cito_predicate !== "string" || !CITO_PATTERN.test(rel.cito_predicate)) {
        fail("INVALID_CITO_PREDICATE", `relations[${i}].cito_predicate invalid: ${String(rel.cito_predicate)}`);
      }
    }

    if (!VALID_STATUSES.has(rel.epistemic_status)) {
      fail("INVALID_EPISTEMIC_STATUS", `relations[${i}].epistemic_status invalid: ${String(rel.epistemic_status)}`);
    }

    for (const fld of ["dependency_strength", "uncertainty"]) {
      if (!isFiniteUnitFloat(rel[fld])) {
        fail("INVALID_RANGE", `relations[${i}].${fld} must be finite number in [0, 1]`);
      }
    }

    if (rel.confidence_interval !== undefined && rel.confidence_interval !== null) {
      const ci = rel.confidence_interval;
      if (
        !Array.isArray(ci) ||
        ci.length !== 2 ||
        !isFiniteUnitFloat(ci[0]) ||
        !isFiniteUnitFloat(ci[1]) ||
        ci[0] > ci[1]
      ) {
        fail("INVALID_RANGE", `relations[${i}].confidence_interval must be [lo, hi] in [0, 1] with lo <= hi`);
      }
    }

    if (!knownIds.has(rel.source_id)) fail("DANGLING_REFERENCE", `relations[${i}].source_id not found`);
    if (!knownIds.has(rel.target_id)) fail("DANGLING_REFERENCE", `relations[${i}].target_id not found`);

    const vfBi = rel.valid_from !== undefined && rel.valid_from !== null ? getExactIntBigInt(rel, "valid_from") : undefined;
    const vtBi = rel.valid_to !== undefined && rel.valid_to !== null ? getExactIntBigInt(rel, "valid_to") : undefined;
    const dyBi = rel.disclosed_year !== undefined && rel.disclosed_year !== null ? getExactIntBigInt(rel, "disclosed_year") : undefined;
    if (vfBi === null) fail("INVALID_TEMPORAL_RANGE", `relations[${i}].valid_from must be exact integer`);
    if (vtBi === null) fail("INVALID_TEMPORAL_RANGE", `relations[${i}].valid_to must be exact integer`);
    if (dyBi === null) fail("INVALID_TEMPORAL_RANGE", `relations[${i}].disclosed_year must be exact integer`);
    if (typeof vfBi === "bigint" && typeof vtBi === "bigint" && vfBi > vtBi) {
      fail("INVALID_TEMPORAL_RANGE", `relations[${i}] valid_from > valid_to`);
    }

    if (rel.valid_from_date !== undefined && rel.valid_from_date !== null && !isValidIsoDate(rel.valid_from_date)) {
      fail("INVALID_TEMPORAL_RANGE", `relations[${i}].valid_from_date invalid ISO date`);
    }
    if (rel.valid_to_date !== undefined && rel.valid_to_date !== null && !isValidIsoDate(rel.valid_to_date)) {
      fail("INVALID_TEMPORAL_RANGE", `relations[${i}].valid_to_date invalid ISO date`);
    }
    if (rel.disclosed_at !== undefined && rel.disclosed_at !== null && !isValidIsoDate(rel.disclosed_at)) {
      fail("INVALID_TEMPORAL_RANGE", `relations[${i}].disclosed_at invalid ISO date`);
    }
    if (isValidIsoDate(rel.valid_from_date) && isValidIsoDate(rel.valid_to_date) && rel.valid_from_date > rel.valid_to_date) {
      fail("INVALID_TEMPORAL_RANGE", `relations[${i}] valid_from_date > valid_to_date`);
    }
    if (rel.observed_at !== undefined && rel.observed_at !== null && !isValidRfc3339Utc(rel.observed_at)) {
      fail("INVALID_TEMPORAL_RANGE", `relations[${i}].observed_at invalid RFC 3339 UTC`);
    }
  }

  // Foundation ancestry DAG validation (ancestry_edges[] + foundations[].parent_foundation_id)
  const ancPairs = pfidPairs.filter(([c, p]) => fnIds.has(c) && fnIds.has(p));
  if (rawAnc !== undefined && rawAnc !== null) {
    if (!Array.isArray(rawAnc)) {
      fail("INVALID_ANCESTRY_EDGE", "ancestry_edges must be an array");
    } else {
      const edgeIds = new Set();
      for (let i = 0; i < rawAnc.length; i++) {
        const ae = rawAnc[i];
        if (!ae || typeof ae !== "object" || Array.isArray(ae)) {
          fail("INVALID_ANCESTRY_EDGE", `ancestry_edges[${i}] must be an object`);
          continue;
        }
        if (ae.edge_id !== undefined && ae.edge_id !== null) {
          if (!isValidIdentifier(ae.edge_id)) fail("INVALID_IDENTIFIER", `ancestry_edges[${i}].edge_id invalid`);
          else if (edgeIds.has(ae.edge_id)) fail("DUPLICATE_ID", `Duplicate ancestry edge_id: ${ae.edge_id}`);
          else edgeIds.add(ae.edge_id);
        }
        if (!fnIds.has(ae.child_foundation_id)) fail("DANGLING_REFERENCE", `ancestry_edges[${i}].child_foundation_id not found`);
        if (!fnIds.has(ae.parent_foundation_id)) fail("DANGLING_REFERENCE", `ancestry_edges[${i}].parent_foundation_id not found`);
        if (!VALID_DERIVATION_KINDS.has(ae.derivation_kind)) fail("INVALID_ANCESTRY_EDGE", `ancestry_edges[${i}].derivation_kind invalid`);
        if (!isFiniteUnitFloat(ae.overlap_weight)) fail("INVALID_ANCESTRY_EDGE", `ancestry_edges[${i}].overlap_weight must be in [0, 1]`);
        if (ae.observed_at !== undefined && ae.observed_at !== null && !isValidRfc3339Utc(ae.observed_at)) {
          fail("INVALID_TEMPORAL_RANGE", `ancestry_edges[${i}].observed_at invalid RFC 3339 UTC`);
        }
        if (fnIds.has(ae.child_foundation_id) && fnIds.has(ae.parent_foundation_id)) {
          ancPairs.push([ae.child_foundation_id, ae.parent_foundation_id]);
        }
      }
    }
  }
  if (ancPairs.length > 0 && detectAncestryCycle(ancPairs)) {
    fail("CYCLIC_ANCESTRY", "Directed cycle detected in foundation ancestry DAG");
  }

  // Conflicts validation (strict array check + >= 2 distinct relation_ids!)
  let conflictCount = 0;
  const rawConf = Object.prototype.hasOwnProperty.call(doc, "conflicts") ? doc.conflicts : undefined;
  if (rawConf !== undefined && rawConf !== null) {
    if (!Array.isArray(rawConf)) {
      fail("INVALID_CONFLICT", "conflicts must be an array");
    } else {
      conflictCount = rawConf.length;
      for (let i = 0; i < rawConf.length; i++) {
        const c = rawConf[i];
        if (!c || typeof c !== "object" || Array.isArray(c)) {
          fail("INVALID_CONFLICT", `conflicts[${i}] must be an object`);
          continue;
        }
        if (!Array.isArray(c.relation_ids) || c.relation_ids.length < 2 || new Set(c.relation_ids.map(String)).size < 2) {
          fail("INVALID_CONFLICT", `conflicts[${i}].relation_ids must have >= 2 distinct entries`);
        } else {
          for (const crid of c.relation_ids) {
            if (!relIds.has(crid)) fail("DANGLING_REFERENCE", `conflicts[${i}] references unknown relation_id ${crid}`);
          }
        }
        if (!VALID_CONFLICT_TYPES.has(c.conflict_type)) fail("INVALID_CONFLICT", `Invalid conflict_type: ${String(c.conflict_type)}`);
        if (!VALID_RESOLUTION_STATES.has(c.resolution_state)) fail("INVALID_CONFLICT", `Invalid resolution_state: ${String(c.resolution_state)}`);
      }
    }
  }

  // Withdrawals validation
  const rawWd = Object.prototype.hasOwnProperty.call(doc, "withdrawals") ? doc.withdrawals : undefined;
  if (rawWd !== undefined && rawWd !== null) {
    if (!Array.isArray(rawWd)) {
      fail("INVALID_WITHDRAWAL", "withdrawals must be an array");
    } else {
      for (let i = 0; i < rawWd.length; i++) {
        const wd = rawWd[i];
        if (!wd || typeof wd !== "object" || Array.isArray(wd)) {
          fail("INVALID_WITHDRAWAL", `withdrawals[${i}] must be an object`);
          continue;
        }
        if (!knownIds.has(wd.target_id)) fail("DANGLING_REFERENCE", `withdrawals[${i}].target_id not found`);
        if (!VALID_WITHDRAWAL_TYPES.has(wd.notice_type)) fail("INVALID_WITHDRAWAL", `withdrawals[${i}].notice_type invalid`);
        if (!isValidIsoDate(wd.disclosed_at)) fail("INVALID_WITHDRAWAL", `withdrawals[${i}].disclosed_at invalid YYYY-MM-DD`);
      }
    }
  }

  // Partial-identification missingness_bounds validation
  const mb = Object.prototype.hasOwnProperty.call(doc, "missingness_bounds") ? doc.missingness_bounds : undefined;
  if (mb !== undefined && mb !== null) {
    if (typeof mb !== "object" || Array.isArray(mb)) {
      fail("INVALID_MISSINGNESS_BOUNDS", "missingness_bounds must be an object");
    } else {
      if (mb.unresolved_evidence_count !== undefined && mb.unresolved_evidence_count !== null) {
        const uecBi = getExactIntBigInt(mb, "unresolved_evidence_count");
        if (uecBi === null || uecBi < 0n) {
          fail("INVALID_MISSINGNESS_BOUNDS", "unresolved_evidence_count must be integer >= 0");
        }
      }
      for (const uf of ["unobserved_edge_rate_upper", "mnar_delta"]) {
        if (mb[uf] !== undefined && mb[uf] !== null && !isFiniteUnitFloat(mb[uf])) {
          fail("INVALID_MISSINGNESS_BOUNDS", `missingness_bounds.${uf} must be in [0, 1]`);
        }
      }
      if (mb.effective_diversity_interval !== undefined && mb.effective_diversity_interval !== null) {
        const edi = mb.effective_diversity_interval;
        if (
          !Array.isArray(edi) ||
          edi.length !== 2 ||
          typeof edi[0] !== "number" ||
          typeof edi[1] !== "number" ||
          !Number.isFinite(edi[0]) ||
          !Number.isFinite(edi[1]) ||
          edi[0] < 0 ||
          edi[0] > edi[1]
        ) {
          fail("INVALID_MISSINGNESS_BOUNDS", "effective_diversity_interval must be [lo, hi] with 0 <= lo <= hi");
        }
      }
    }
  }

  // RFC 8785 JCS SHA-256 verification
  const integ = doc.integrity;
  if (isV03 && integ && typeof integ === "object" && integ.canonicalization !== "rfc8785-jcs") {
    fail("INTEGRITY_MISMATCH", `EDX v0.3 requires integrity.canonicalization == 'rfc8785-jcs'`);
  }
  const expectedSha = integ && typeof integ === "object" ? integ.content_sha256 : null;
  let computedSha = "";
  try {
    computedSha = await computeEdxContentSha256(doc);
  } catch (err) {
    fail("INTEGRITY_MISMATCH", `Canonicalization failed: ${err.message}`);
  }
  const shaOk = Boolean(expectedSha) && expectedSha === computedSha;
  if (!shaOk) {
    fail("INTEGRITY_MISMATCH", `content_sha256 mismatch: expected ${expectedSha}, computed ${computedSha}`);
  }

  return {
    ok: errors.length === 0,
    edx_version: verStr,
    content_sha256_verified: shaOk,
    computed_sha256: computedSha,
    evidence_count: evIds.size,
    foundation_count: fnIds.size,
    relation_count: relations.length,
    ancestry_edge_count: Array.isArray(rawAnc) ? rawAnc.length : 0,
    conflict_count: conflictCount,
    withdrawal_count: Array.isArray(rawWd) ? rawWd.length : 0,
    custom_vocab_count: customVocab.size,
    error_codes: [...codes].sort(),
    errors,
    warnings,
  };
}

export async function migrateV01ToV02(docV01, opts = {}) {
  const ver = String(docV01?.edx_version ?? "");
  if (!ver.startsWith("0.1.")) throw new Error(`Expected EDX v0.1.x input, got ${ver}`);
  const check = await validateEdxBundle(docV01);
  if (!check.ok) throw new Error(`Cannot migrate invalid v0.1 bundle: ${check.errors.join("; ")}`);

  const out = JSON.parse(JSON.stringify(docV01));
  const srcSha = docV01.integrity?.content_sha256 ?? null;
  out.$schema = "https://estcheck.com/schemas/edx/v0.2.schema.json";
  out.edx_version = "0.2.0";
  out.min_compatible_reader = "0.2.0";
  out.graph_completeness = opts.graph_completeness || "partial_snapshot";
  if (opts.scope_boundary) out.scope_boundary = opts.scope_boundary;
  if (out["@context"] && typeof out["@context"] === "object" && !Array.isArray(out["@context"])) {
    out["@context"].edx = "https://estcheck.com/ns/edx/v0.2#";
    out["@context"].conflicts = "edx:reconciliationConflicts";
  }
  out.epistemic_contract = {
    ...(out.epistemic_contract || {}),
    is_universal_truth_score: false,
    is_misconduct_determination: false,
    dependency_equated_with_invalidity: false,
    contextual_ties_non_sufficient: true,
  };
  for (let i = 0; i < (out.relations || []).length; i++) {
    if (out.relations[i] && !out.relations[i].relation_id) {
      out.relations[i].relation_id = `rel:${String(i + 1).padStart(4, "0")}`;
    }
  }
  out.migration_provenance = {
    source_version: ver,
    migrated_from_version: ver,
    source_v01_sha256: srcSha,
    migration_rule: "edx.v01_to_v02.lossless.v1",
  };
  const newSha = await computeEdxContentSha256(out);
  out.integrity = {
    canonicalization: "edx-jcs-v1",
    content_sha256: newSha,
    estcheck_ledger_commitment: docV01.integrity?.estcheck_ledger_commitment ?? null,
  };
  return out;
}

export async function migrateToV03(docSrc, opts = {}) {
  const ver = String(docSrc?.edx_version ?? "");
  if (!ver.startsWith("0.1.") && !ver.startsWith("0.2.")) {
    throw new Error(`Expected EDX v0.1.x or v0.2.x input, got ${ver}`);
  }
  const check = await validateEdxBundle(docSrc);
  if (!check.ok) throw new Error(`Cannot migrate invalid bundle: ${check.errors.join("; ")}`);

  const out = JSON.parse(JSON.stringify(docSrc));
  const srcSha = docSrc.integrity?.content_sha256 ?? null;
  out.$schema = "https://estcheck.com/schemas/edx/v0.3.schema.json";
  out.edx_version = "0.3.0";
  out.min_compatible_reader = "0.3.0";
  out.graph_completeness = opts.graph_completeness || out.graph_completeness || "partial_snapshot";
  if (opts.scope_boundary) out.scope_boundary = opts.scope_boundary;
  if (out["@context"] && typeof out["@context"] === "object" && !Array.isArray(out["@context"])) {
    out["@context"].edx = "https://estcheck.com/ns/edx/v0.3#";
    out["@context"].cito = "http://purl.org/spar/cito/";
    out["@context"].datacite = "http://purl.org/spar/datacite/";
    out["@context"].ancestry_edges = "edx:foundationAncestryEdges";
    out["@context"].withdrawals = "edx:withdrawals";
    out["@context"].missingness_bounds = "edx:missingnessBounds";
    out["@context"].conflicts = "edx:reconciliationConflicts";
  }
  out.epistemic_contract = {
    ...(out.epistemic_contract || {}),
    is_universal_truth_score: false,
    is_misconduct_determination: false,
    dependency_equated_with_invalidity: false,
    contextual_ties_non_sufficient: true,
  };
  for (let i = 0; i < (out.relations || []).length; i++) {
    if (out.relations[i] && !out.relations[i].relation_id) {
      out.relations[i].relation_id = `rel:${String(i + 1).padStart(4, "0")}`;
    }
  }
  out.migration_provenance = {
    source_version: ver,
    migrated_from_version: ver,
    source_sha256: srcSha,
    migration_rule: "edx.to_v03.lossless.v1",
  };
  const newSha = await computeEdxContentSha256(out);
  out.integrity = {
    canonicalization: "rfc8785-jcs",
    content_sha256: newSha,
    estcheck_ledger_commitment: docSrc.integrity?.estcheck_ledger_commitment ?? null,
  };
  return out;
}
