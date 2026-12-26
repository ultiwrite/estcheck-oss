// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 DWS Offshore Fund
// Independent zero-dependency JavaScript/ESM Reference Implementation of EDX v0.1 & v0.2.
// Works in both Node.js (>=20) and WebCrypto browsers without invoking Python.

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
const CUSTOM_REL_PATTERN = /^[a-z][a-z0-9_-]{1,24}:[A-Z][A-Z0-9_]{1,48}$/;
const SEMVER_PATTERN = /^(\d+)\.(\d+)\.(\d+)$/;

function parseSemver(v) {
  if (typeof v !== "string") return null;
  const m = SEMVER_PATTERN.exec(v.trim());
  return m ? [Number(m[1]), Number(m[2]), Number(m[3])] : null;
}

function cmpSemver(a, b) {
  for (let i = 0; i < 3; i++) {
    if (a[i] !== b[i]) return a[i] - b[i];
  }
  return 0;
}

/**
 * Deterministic edx-jcs-v1 serialization matching RFC 8785 numeric & NFC string semantics.
 * Safe against prototype-pollution keys (e.g. "__proto__") using Object.keys + Map/hasOwn.
 */
export function canonicalizeJcs(value) {
  if (value === null) return "null";
  const t = typeof value;
  if (t === "boolean") return value ? "true" : "false";
  if (t === "number") {
    if (!Number.isFinite(value)) {
      throw new Error(`Non-finite number not allowed in EDX JCS: ${String(value)}`);
    }
    if (Object.is(value, -0) || value === 0) return "0";
    if (Number.isInteger(value) && Math.abs(value) < 9007199254740992) {
      return String(Math.trunc(value));
    }
    return String(value);
  }
  if (t === "string") {
    return JSON.stringify(value.normalize("NFC"));
  }
  if (Array.isArray(value)) {
    return "[" + value.map(canonicalizeJcs).join(",") + "]";
  }
  if (t === "object") {
    const entries = Object.keys(value)
      .map((k) => [k.normalize("NFC"), value[k]])
      .sort((a, b) => (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0));
    return "{" + entries.map(([k, v]) => JSON.stringify(k) + ":" + canonicalizeJcs(v)).join(",") + "}";
  }
  throw new Error(`Unsupported value type in EDX JCS: ${t}`);
}

export function canonicalEdxPayloadString(doc) {
  const core = Object.create(null);
  for (const k of Object.keys(doc)) {
    if (k !== "integrity") core[k] = doc[k];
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

export async function validateEdxBundle(doc) {
  const errors = [];
  const codes = new Set();
  const warnings = [];

  const fail = (code, msg) => {
    codes.add(code);
    errors.push(`[${code}] ${msg}`);
  };

  if (doc === null || typeof doc !== "object" || Array.isArray(doc)) {
    fail("INVALID_ROOT", "Root document must be a JSON object");
    return { ok: false, error_codes: [...codes].sort(), errors, warnings, content_sha256_verified: false };
  }

  const verStr = typeof doc.edx_version === "string" ? doc.edx_version : "";
  const ver = parseSemver(verStr);
  const isV01 = Boolean(ver && ver[0] === 0 && ver[1] === 1);
  const isV02 = Boolean(ver && ver[0] === 0 && ver[1] === 2);

  if (!isV01 && !isV02) {
    fail("UNSUPPORTED_VERSION", `Unsupported edx_version ${JSON.stringify(verStr)}; expected 0.1.x or 0.2.x`);
  }

  if (isV02 || Object.prototype.hasOwnProperty.call(doc, "min_compatible_reader")) {
    const minR = parseSemver(doc.min_compatible_reader);
    if (!minR) {
      fail("MISSING_REQUIRED_FIELD", "Missing or malformed min_compatible_reader");
    } else if (cmpSemver(minR, [0, 2, 999]) > 0) {
      fail("UNSUPPORTED_VERSION", `min_compatible_reader ${doc.min_compatible_reader} exceeds reader 0.2.x`);
    }
  }

  const req = ["edx_version", "id", "created_at", "evidence_items", "foundations", "relations", "integrity"];
  if (isV02) req.push("min_compatible_reader", "graph_completeness", "epistemic_contract");
  for (const field of req) {
    if (!Object.prototype.hasOwnProperty.call(doc, field) || doc[field] === null || doc[field] === undefined) {
      fail("MISSING_REQUIRED_FIELD", `Missing required field: ${field}`);
    }
  }

  if (isV02 && !VALID_COMPLETENESS.has(doc.graph_completeness)) {
    fail("INVALID_COMPLETENESS", `Invalid graph_completeness: ${String(doc.graph_completeness)}`);
  }

  const contract = doc.epistemic_contract;
  if (isV02 || contract !== undefined) {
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
      if (isV02 && contract.is_universal_truth_score !== false) {
        fail("INVALID_CONTRACT", "epistemic_contract.is_universal_truth_score must be false");
      }
    }
  }

  const customVocab = new Map();
  const rawVocab = Array.isArray(doc.custom_relation_vocabularies) ? doc.custom_relation_vocabularies : [];
  for (let i = 0; i < rawVocab.length; i++) {
    const cv = rawVocab[i];
    if (!cv || typeof cv !== "object" || Array.isArray(cv)) {
      fail("INVALID_CUSTOM_VOCAB", `custom_relation_vocabularies[${i}] must be an object`);
      continue;
    }
    const rt = String(cv.relation_type ?? "");
    const cat = String(cv.epistemic_category ?? "");
    const uri = String(cv.definition_uri ?? "");
    if (!CUSTOM_REL_PATTERN.test(rt)) {
      fail("INVALID_CUSTOM_VOCAB", `Custom relation_type ${rt} must match namespace:LOCAL_NAME`);
    }
    if (CORE_RELATIONS.has(rt)) {
      fail("INVALID_CUSTOM_VOCAB", `Cannot override core relation_type ${rt}`);
    }
    if (!VALID_CATEGORIES.has(cat)) {
      fail("INVALID_CUSTOM_VOCAB", `Invalid epistemic_category ${cat}`);
    }
    if (!uri) {
      fail("INVALID_CUSTOM_VOCAB", `Missing definition_uri for ${rt}`);
    }
    customVocab.set(rt, cat);
  }

  const evIds = new Set();
  for (let i = 0; i < (Array.isArray(doc.evidence_items) ? doc.evidence_items.length : 0); i++) {
    const item = doc.evidence_items[i];
    if (!item || typeof item !== "object" || typeof item.evidence_id !== "string" || !item.evidence_id) {
      fail("MISSING_REQUIRED_FIELD", `evidence_items[${i}].evidence_id must be a non-empty string`);
      continue;
    }
    if (evIds.has(item.evidence_id)) fail("DUPLICATE_ID", `Duplicate evidence_id: ${item.evidence_id}`);
    evIds.add(item.evidence_id);
  }

  const fnIds = new Set();
  for (let i = 0; i < (Array.isArray(doc.foundations) ? doc.foundations.length : 0); i++) {
    const fn = doc.foundations[i];
    if (!fn || typeof fn !== "object" || typeof fn.foundation_id !== "string" || !fn.foundation_id) {
      fail("MISSING_REQUIRED_FIELD", `foundations[${i}].foundation_id must be a non-empty string`);
      continue;
    }
    if (fnIds.has(fn.foundation_id)) fail("DUPLICATE_ID", `Duplicate foundation_id: ${fn.foundation_id}`);
    fnIds.add(fn.foundation_id);
  }

  const knownIds = new Set([...evIds, ...fnIds]);
  const relIds = new Set();
  const relations = Array.isArray(doc.relations) ? doc.relations : [];

  for (let i = 0; i < relations.length; i++) {
    const rel = relations[i];
    if (!rel || typeof rel !== "object" || Array.isArray(rel)) {
      fail("MISSING_REQUIRED_FIELD", `relations[${i}] must be an object`);
      continue;
    }
    if (rel.relation_id !== undefined && rel.relation_id !== null) {
      if (typeof rel.relation_id !== "string" || !rel.relation_id) {
        fail("MISSING_REQUIRED_FIELD", `relations[${i}].relation_id must be non-empty string`);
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
    if (CONTEXTUAL_RELATIONS.has(rt) && rel.is_primary_epistemic === true) {
      fail("INVALID_CONTRACT", `relations[${i}] contextual relation ${rt} cannot be primary epistemic`);
    }
    if (!VALID_STATUSES.has(rel.epistemic_status)) {
      fail("INVALID_EPISTEMIC_STATUS", `relations[${i}].epistemic_status invalid: ${String(rel.epistemic_status)}`);
    }
    for (const f of ["dependency_strength", "uncertainty"]) {
      const v = rel[f];
      if (typeof v !== "number" || !Number.isFinite(v) || v < 0 || v > 1) {
        fail("INVALID_RANGE", `relations[${i}].${f} must be finite number in [0, 1]`);
      }
    }
    if (rel.confidence_interval !== undefined && rel.confidence_interval !== null) {
      const ci = rel.confidence_interval;
      if (
        !Array.isArray(ci) ||
        ci.length !== 2 ||
        typeof ci[0] !== "number" ||
        typeof ci[1] !== "number" ||
        !Number.isFinite(ci[0]) ||
        !Number.isFinite(ci[1]) ||
        ci[0] < 0 ||
        ci[1] > 1 ||
        ci[0] > ci[1]
      ) {
        fail("INVALID_RANGE", `relations[${i}].confidence_interval invalid`);
      }
    }
    if (!knownIds.has(rel.source_id)) fail("DANGLING_REFERENCE", `relations[${i}].source_id not found`);
    if (!knownIds.has(rel.target_id)) fail("DANGLING_REFERENCE", `relations[${i}].target_id not found`);
    if (rel.valid_from !== undefined && rel.valid_from !== null && rel.valid_to !== undefined && rel.valid_to !== null) {
      if (!Number.isInteger(rel.valid_from) || !Number.isInteger(rel.valid_to) || rel.valid_from > rel.valid_to) {
        fail("INVALID_TEMPORAL_RANGE", `relations[${i}] valid_from > valid_to`);
      }
    }
  }

  const conflicts = Array.isArray(doc.conflicts) ? doc.conflicts : [];
  for (let i = 0; i < conflicts.length; i++) {
    const c = conflicts[i];
    if (!c || typeof c !== "object" || Array.isArray(c)) {
      fail("INVALID_CONFLICT", `conflicts[${i}] must be an object`);
      continue;
    }
    if (!Array.isArray(c.relation_ids) || c.relation_ids.length < 2) {
      fail("INVALID_CONFLICT", `conflicts[${i}].relation_ids requires >= 2 entries`);
    } else {
      for (const crid of c.relation_ids) {
        if (!relIds.has(crid)) fail("DANGLING_REFERENCE", `conflicts[${i}] unknown relation_id ${String(crid)}`);
      }
    }
    if (!VALID_CONFLICT_TYPES.has(c.conflict_type)) {
      fail("INVALID_CONFLICT", `conflicts[${i}].conflict_type invalid`);
    }
    if (!VALID_RESOLUTION_STATES.has(c.resolution_state)) {
      fail("INVALID_CONFLICT", `conflicts[${i}].resolution_state invalid`);
    }
  }

  let computedSha = "";
  try {
    computedSha = await computeEdxContentSha256(doc);
  } catch (err) {
    fail("INTEGRITY_MISMATCH", `Canonicalization error: ${err.message}`);
  }
  const expectedSha = doc.integrity && typeof doc.integrity === "object" ? doc.integrity.content_sha256 : "";
  const shaOk = Boolean(expectedSha) && computedSha === expectedSha;
  if (!shaOk) {
    fail("INTEGRITY_MISMATCH", `content_sha256 mismatch (expected ${expectedSha}, computed ${computedSha})`);
  }

  return {
    ok: errors.length === 0,
    edx_version: verStr,
    content_sha256_verified: shaOk,
    computed_sha256: computedSha,
    evidence_count: evIds.size,
    foundation_count: fnIds.size,
    relation_count: relations.length,
    conflict_count: conflicts.length,
    custom_vocab_count: customVocab.size,
    error_codes: [...codes].sort(),
    errors,
    warnings,
  };
}

export async function migrateV01ToV02(docV01, { graphCompleteness = "partial_snapshot", scopeBoundary = null } = {}) {
  const val = await validateEdxBundle(docV01);
  if (!val.ok) throw new Error(`Cannot migrate invalid EDX v0.1 bundle: ${val.errors.join("; ")}`);
  if (!String(docV01.edx_version).startsWith("0.1.")) {
    throw new Error(`Expected EDX v0.1.x input, got ${docV01.edx_version}`);
  }
  const out = structuredClone(docV01);
  const srcSha = docV01.integrity.content_sha256;
  out.$schema = "https://estcheck.com/schemas/edx/v0.2.schema.json";
  out.edx_version = "0.2.0";
  out.min_compatible_reader = "0.2.0";
  out.graph_completeness = graphCompleteness;
  if (scopeBoundary !== null) out.scope_boundary = scopeBoundary;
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
    if (!out.relations[i].relation_id) {
      out.relations[i].relation_id = `rel:${String(i + 1).padStart(4, "0")}`;
    }
  }
  out.migration_provenance = {
    migrated_from_version: docV01.edx_version,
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
