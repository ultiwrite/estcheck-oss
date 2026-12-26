// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 DWS Offshore Fund
// EstCheck v0.9.0 (Project ARCHĒ) — Client-Side Scientific Evidence Dependency Workspace
// Zero backend compute: runs normative EDX v0.3.0 (rfc8785-jcs) + legacy v0.1/v0.2
// validation, v0.1/v0.2 -> v0.3 migration, guaranteed-PSD Gram-factor Kish N_eff,
// Manski partial-identification [L, U] bounds with editable MNAR delta sensitivity,
// interactive SVG dependency graph visualization, ISO YYYY-MM-DD temporal slicing,
// monotone foundation perturbation, and reproducible analytical receipt export.

(function () {
  "use strict";

  const CONTEXTUAL_TYPES = new Set([
    "SHARED_FUNDING",
    "SHARED_INSTITUTIONAL_LINEAGE",
    "SHARED_AUTHORSHIP",
  ]);
  const INTEGRITY_TYPES = new Set([
    "RETRACTION_DEPENDENCY",
    "CORRECTION_DEPENDENCY",
  ]);
  const CORE_RELATIONS = new Set([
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
  ]);

  // Built-in documented lineage edges (augmented dynamically by bundle.ancestry_edges)
  const BUILTIN_ANCESTRY_PARENTS = {
    "benchmark:swe_bench_lite": ["benchmark:swe_bench"],
    "benchmark:swe_bench_verified": ["benchmark:swe_bench"],
    "benchmark:swe_bench_multimodal": ["benchmark:swe_bench"],
    "benchmark:humaneval_plus": ["benchmark:humaneval"],
    "benchmark:evalplus": ["benchmark:humaneval"],
    "benchmark:mbpp_plus": ["benchmark:mbpp"],
    "benchmark:mmlu_pro": ["benchmark:mmlu"],
    "benchmark:mmlu_redux": ["benchmark:mmlu"],
    "benchmark:cmmlu": ["benchmark:mmlu"],
    "benchmark:gsm_symbolic": ["benchmark:gsm8k"],
    "benchmark:gsm_plus": ["benchmark:gsm8k"],
    "benchmark:math500": ["benchmark:math"],
    "benchmark:arena_hard": ["benchmark:chatbot_arena"],
    "benchmark:mt_bench": ["benchmark:chatbot_arena"],
    "benchmark:alpacaeval2": ["benchmark:alpacaeval"],
    "benchmark:wildbench": ["benchmark:chatbot_arena"],
    "benchmark:imagenet_v2": ["benchmark:imagenet"],
    "benchmark:imagenet_a": ["benchmark:imagenet"],
    "benchmark:imagenet_r": ["benchmark:imagenet"],
    "benchmark:imagenet_c": ["benchmark:imagenet"],
    "benchmark:imagenet_sketch": ["benchmark:imagenet"],
    "benchmark:visualwebarena": ["benchmark:webarena"],
    "benchmark:workarena": ["benchmark:webarena"],
    "cohort:ukb_imaging": ["cohort:uk_biobank"],
    "cohort:ukb_wes": ["cohort:uk_biobank"],
    "cohort:ukb_ppp": ["cohort:uk_biobank"],
    "iv:neale_lab_ukb": ["cohort:uk_biobank"],
    "iv:ieu_opengwas_ukb": ["cohort:uk_biobank"],
    "cohort:mimic_iv_ed": ["cohort:mimic_iv"],
    "cohort:mimic_cxr": ["cohort:mimic_iv"],
    "cohort:tcga_pancan": ["cohort:tcga"],
    "cohort:nhanes_continuous": ["cohort:nhanes"],
  };

  function buildAncestryMap(bundle) {
    const map = {};
    for (const [k, v] of Object.entries(BUILTIN_ANCESTRY_PARENTS)) {
      map[k] = v.slice();
    }
    if (bundle && Array.isArray(bundle.ancestry_edges)) {
      for (const ae of bundle.ancestry_edges) {
        if (!ae || !ae.child_foundation_id || !ae.parent_foundation_id) continue;
        if (!map[ae.child_foundation_id]) map[ae.child_foundation_id] = [];
        if (!map[ae.child_foundation_id].includes(ae.parent_foundation_id)) {
          map[ae.child_foundation_id].push(ae.parent_foundation_id);
        }
      }
    }
    return map;
  }

  function resolveRootAncestors(oid, ancestryMap) {
    const amap = ancestryMap || BUILTIN_ANCESTRY_PARENTS;
    const roots = new Set();
    const visited = new Set();
    const stack = [oid];
    while (stack.length) {
      const cur = stack.pop();
      if (visited.has(cur)) continue;
      visited.add(cur);
      const parents = amap[cur];
      if (!parents || !parents.length) {
        roots.add(cur);
      } else {
        parents.forEach((p) => stack.push(p));
      }
    }
    return Array.from(roots).sort();
  }

  // Strict RFC 8785 JCS (zero NFC mutation, UTF-16 key sort) matching Python, Node.js, and Go validators.
  function canonicalizeJcs(val) {
    if (val === null) return "null";
    if (typeof val === "boolean") return val ? "true" : "false";
    if (typeof val === "number") {
      if (!Number.isFinite(val)) throw new Error("Non-finite number");
      if (Object.is(val, -0) || val === 0) return "0";
      return JSON.stringify(val);
    }
    if (typeof val === "string") {
      return JSON.stringify(val);
    }
    if (Array.isArray(val)) {
      return "[" + val.map((v) => canonicalizeJcs(v)).join(",") + "]";
    }
    if (typeof val === "object") {
      const keys = Object.keys(val).sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
      return (
        "{" +
        keys.map((k) => JSON.stringify(k) + ":" + canonicalizeJcs(val[k])).join(",") +
        "}"
      );
    }
    return "null";
  }

  async function sha256Hex(text) {
    const data = new TextEncoder().encode(text);
    const buf = await crypto.subtle.digest("SHA-256", data);
    return Array.from(new Uint8Array(buf))
      .map((b) => b.toString(16).padStart(2, "0"))
      .join("");
  }

  async function computeEdxSha256(doc) {
    const copy = {};
    for (const k of Object.keys(doc)) {
      if (k !== "integrity") copy[k] = doc[k];
    }
    return sha256Hex(canonicalizeJcs(copy));
  }

  function hasAncestryCycle(edges) {
    const adj = new Map();
    for (const e of edges || []) {
      if (!e || !e.child_foundation_id || !e.parent_foundation_id) continue;
      if (!adj.has(e.child_foundation_id)) adj.set(e.child_foundation_id, []);
      adj.get(e.child_foundation_id).push(e.parent_foundation_id);
    }
    const state = new Map(); // 1=visiting, 2=done
    function dfs(u) {
      state.set(u, 1);
      for (const v of adj.get(u) || []) {
        const st = state.get(v) || 0;
        if (st === 1) return true;
        if (st === 0 && dfs(v)) return true;
      }
      state.set(u, 2);
      return false;
    }
    for (const k of adj.keys()) {
      if ((state.get(k) || 0) === 0 && dfs(k)) return true;
    }
    return false;
  }

  async function validateEdxClient(doc) {
    const errors = [];
    if (!doc || typeof doc !== "object" || Array.isArray(doc)) {
      return { ok: false, errors: ["[INVALID_ROOT] Root must be JSON object"], computed_sha256: null };
    }
    const ver = String(doc.edx_version || "");
    if (!ver.startsWith("0.1.") && !ver.startsWith("0.2.") && !ver.startsWith("0.3.")) {
      errors.push(`[UNSUPPORTED_VERSION] Unsupported edx_version: ${ver}`);
    }
    if (!Array.isArray(doc.evidence_items)) errors.push("[MISSING_REQUIRED_FIELD] evidence_items must be an array");
    if (!Array.isArray(doc.foundations)) errors.push("[MISSING_REQUIRED_FIELD] foundations must be an array");
    if (!Array.isArray(doc.relations)) errors.push("[MISSING_REQUIRED_FIELD] relations must be an array");
    if ((ver.startsWith("0.2.") || ver.startsWith("0.3.")) && !["complete", "partial_snapshot", "delta_patch"].includes(doc.graph_completeness)) {
      errors.push(`[INVALID_COMPLETENESS] Invalid graph_completeness: ${String(doc.graph_completeness)}`);
    }

    const evIds = new Set();
    for (const e of doc.evidence_items || []) {
      if (evIds.has(e.evidence_id)) errors.push(`[DUPLICATE_ID] Duplicate evidence_id: ${e.evidence_id}`);
      evIds.add(e.evidence_id);
    }
    const fdIds = new Set();
    const pfidEdges = [];
    for (const f of doc.foundations || []) {
      if (fdIds.has(f.foundation_id)) errors.push(`[DUPLICATE_ID] Duplicate foundation_id: ${f.foundation_id}`);
      fdIds.add(f.foundation_id);
      if (f.parent_foundation_id) {
        pfidEdges.push({ child_foundation_id: f.foundation_id, parent_foundation_id: f.parent_foundation_id });
      }
    }
    const allIds = new Set([...evIds, ...fdIds]);

    (doc.relations || []).forEach((r, idx) => {
      if (!allIds.has(r.source_id)) errors.push(`[DANGLING_REFERENCE] relations[${idx}].source_id missing: ${r.source_id}`);
      if (!allIds.has(r.target_id)) errors.push(`[DANGLING_REFERENCE] relations[${idx}].target_id missing: ${r.target_id}`);
      const rt = String(r.relation_type || "");
      const isCustom = /^[a-z][a-z0-9_-]{1,24}:[A-Z][A-Z0-9_]{1,48}$/.test(rt);
      if (!CORE_RELATIONS.has(rt) && !isCustom) {
        errors.push(`[INVALID_RELATION_TYPE] relations[${idx}].relation_type invalid: ${rt}`);
      }
      if (CONTEXTUAL_TYPES.has(rt) && (r.epistemic_category === "primary_epistemic" || r.is_primary_epistemic === true)) {
        errors.push(`[INVALID_CONTRACT] relations[${idx}] contextual relation cannot be primary_epistemic`);
      }
    });

    const allAnc = pfidEdges.concat(Array.isArray(doc.ancestry_edges) ? doc.ancestry_edges : []);
    if (allAnc.length && hasAncestryCycle(allAnc)) {
      errors.push("[CYCLIC_ANCESTRY] foundation ancestry DAG contains a directed cycle");
    }

    const computed = await computeEdxSha256(doc);
    const declared = doc.integrity && doc.integrity.content_sha256;
    const shaOk = Boolean(declared && declared === computed);
    if (declared && !shaOk) {
      errors.push(`[INTEGRITY_MISMATCH] Declared SHA-256 ${declared.slice(0, 12)}... != computed ${computed.slice(0, 12)}...`);
    }
    return {
      ok: errors.length === 0,
      edx_version: ver,
      canonicalization: ver.startsWith("0.3.") ? "rfc8785-jcs" : "edx-jcs-v1",
      computed_sha256: computed,
      content_sha256_verified: shaOk,
      errors,
    };
  }

  async function migrateToV03Client(doc) {
    const out = JSON.parse(JSON.stringify(doc));
    out.edx_version = "0.3.0";
    out.min_compatible_reader = "0.3.0";
    out.$schema = "https://estcheck.com/schemas/edx/v0.3.schema.json";
    out.graph_completeness = out.graph_completeness || "partial_snapshot";
    if (out["@context"] && typeof out["@context"] === "object") {
      out["@context"].edx = "https://estcheck.com/ns/edx/v0.3#";
      out["@context"].conflicts = "edx:reconciliationConflicts";
      out["@context"].ancestry_edges = "edx:ancestryEdges";
      out["@context"].withdrawals = "edx:withdrawals";
    }
    out.epistemic_contract = Object.assign(
      {
        is_universal_truth_score: false,
        is_misconduct_determination: false,
        dependency_equated_with_invalidity: false,
        contextual_ties_non_sufficient: true,
      },
      out.epistemic_contract || {}
    );
    const ts = out.created_at || new Date().toISOString().replace(/\.\d{3}Z$/, "Z");
    out.relations = (out.relations || []).map((r, i) => {
      const nr = Object.assign({}, r);
      nr.relation_id = nr.relation_id || `rel:${String(i + 1).padStart(4, "0")}`;
      nr.observed_at = nr.observed_at || ts;
      nr.epistemic_category =
        nr.epistemic_category ||
        (CONTEXTUAL_TYPES.has(nr.relation_type) ? "contextual_non_sufficient" : "primary_epistemic");
      return nr;
    });
    if (!Array.isArray(out.ancestry_edges)) out.ancestry_edges = [];
    if (!Array.isArray(out.withdrawals)) out.withdrawals = [];
    delete out.integrity;
    const digest = await computeEdxSha256(out);
    out.integrity = {
      canonicalization: "rfc8785-jcs",
      content_sha256: digest,
      estcheck_ledger_commitment: (doc.integrity && doc.integrity.estcheck_ledger_commitment) || null,
    };
    return out;
  }

  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function itemIsoDate(it) {
    if (it.pub_date_iso) return String(it.pub_date_iso);
    if (it.pub_year) return `${String(it.pub_year).padStart(4, "0")}-01-01`;
    return "0000-01-01";
  }

  function relIsoDate(r) {
    if (r.valid_from_date) return String(r.valid_from_date);
    if (r.valid_from != null) return `${String(r.valid_from).padStart(4, "0")}-01-01`;
    return "0000-01-01";
  }

  // Preset 1: Built-in EDX v0.3.0 multi-state bundle with ancestry_edges + withdrawals + unresolved opacity
  async function buildDefaultDemoBundle() {
    const base = {
      "@context": {
        prov: "http://www.w3.org/ns/prov#",
        schema: "https://schema.org/",
        dcterms: "http://purl.org/dc/terms/",
        edx: "https://estcheck.com/ns/edx/v0.3#",
      },
      $schema: "https://estcheck.com/schemas/edx/v0.3.schema.json",
      edx_version: "0.3.0",
      min_compatible_reader: "0.3.0",
      id: "urn:estcheck:edx:v0.3:arche_workspace_demo",
      type: ["prov:Bundle", "edx:EvidenceDependencyBundle"],
      created_at: "2026-12-26T04:00:00Z",
      license: "Apache-2.0",
      graph_completeness: "partial_snapshot",
      epistemic_tier: "EXPLORATORY",
      claim_context: "Demonstrating EDX v0.3.0 transitive ancestry DAGs, guaranteed-PSD Kish N_eff, Manski MNAR partial-identification bounds, contextual quarantine, and ISO-date withdrawals",
      epistemic_contract: {
        is_universal_truth_score: false,
        is_misconduct_determination: false,
        dependency_equated_with_invalidity: false,
        contextual_ties_non_sufficient: true,
      },
      evidence_items: [
        { evidence_id: "study_swe_lite_2024", title: "Coding Agent A on SWE-bench-Lite (2024)", pub_year: 2024, pub_date_iso: "2024-05-15", study_type: "benchmark_eval" },
        { evidence_id: "study_swe_ver_2025", title: "Coding Agent B on SWE-bench-Verified (2025)", pub_year: 2025, pub_date_iso: "2025-02-10", study_type: "benchmark_eval" },
        { evidence_id: "study_mmlu_pro_2024", title: "Reasoning Eval C on MMLU-Pro (2024)", pub_year: 2024, pub_date_iso: "2024-06-20", study_type: "benchmark_eval" },
        { evidence_id: "study_gpqa_indep_2025", title: "Independent Science Eval D on GPQA (2025)", pub_year: 2025, pub_date_iso: "2025-01-12", study_type: "benchmark_eval" },
        { evidence_id: "study_opaque_judge_2025", title: "Abstract-Only LLM-as-a-Judge Study E (2025)", pub_year: 2025, pub_date_iso: "2025-04-01", study_type: "benchmark_eval" },
        { evidence_id: "review_predimed_2016", title: "PMC4980102 Mediterranean Diet Review (2016)", pub_year: 2016, pub_date_iso: "2016-08-01", study_type: "systematic_review" },
      ],
      foundations: [
        { foundation_id: "benchmark:swe_bench", foundation_type: "benchmark_suite", label: "SWE-bench (root)" },
        { foundation_id: "benchmark:swe_bench_lite", foundation_type: "benchmark_suite", label: "SWE-bench Lite" },
        { foundation_id: "benchmark:swe_bench_verified", foundation_type: "benchmark_suite", label: "SWE-bench Verified" },
        { foundation_id: "benchmark:mmlu", foundation_type: "benchmark_suite", label: "MMLU (root)" },
        { foundation_id: "benchmark:mmlu_pro", foundation_type: "benchmark_suite", label: "MMLU-Pro" },
        { foundation_id: "benchmark:gpqa", foundation_type: "benchmark_suite", label: "GPQA (independent)" },
        { foundation_id: "unresolved:judge_model", foundation_type: "experimental_infrastructure", label: "Undisclosed Judge" },
        { foundation_id: "doi:10.1056/nejmoa1200303", foundation_type: "primary_study", label: "PREDIMED 2013 NEJM" },
        { foundation_id: "funder:shared_grant_01", foundation_type: "funder_program", label: "Shared Grant (contextual)" },
      ],
      ancestry_edges: [
        { edge_id: "anc:001", child_foundation_id: "benchmark:swe_bench_lite", parent_foundation_id: "benchmark:swe_bench", derivation_kind: "item_subset", overlap_weight: 1.0 },
        { edge_id: "anc:002", child_foundation_id: "benchmark:swe_bench_verified", parent_foundation_id: "benchmark:swe_bench", derivation_kind: "reannotated_subset", overlap_weight: 1.0 },
        { edge_id: "anc:003", child_foundation_id: "benchmark:mmlu_pro", parent_foundation_id: "benchmark:mmlu", derivation_kind: "reannotated_subset", overlap_weight: 0.9 },
      ],
      relations: [
        { relation_id: "rel:0001", source_id: "study_swe_lite_2024", target_id: "benchmark:swe_bench_lite", relation_type: "REUSED_BENCHMARK", epistemic_category: "primary_epistemic", epistemic_status: "OBSERVED", dependency_strength: 1.0, uncertainty: 0.05, provenance: "arxiv_2024", valid_from: 2024, valid_from_date: "2024-05-15", observed_at: "2026-12-26T04:00:00Z" },
        { relation_id: "rel:0002", source_id: "study_swe_ver_2025", target_id: "benchmark:swe_bench_verified", relation_type: "REUSED_BENCHMARK", epistemic_category: "primary_epistemic", epistemic_status: "OBSERVED", dependency_strength: 1.0, uncertainty: 0.05, provenance: "arxiv_2025", valid_from: 2025, valid_from_date: "2025-02-10", observed_at: "2026-12-26T04:00:00Z" },
        { relation_id: "rel:0003", source_id: "study_mmlu_pro_2024", target_id: "benchmark:mmlu_pro", relation_type: "REUSED_BENCHMARK", epistemic_category: "primary_epistemic", epistemic_status: "INFERRED", dependency_strength: 0.85, uncertainty: 0.2, provenance: "abstract_lexical_match", valid_from: 2024, valid_from_date: "2024-06-20", observed_at: "2026-12-26T04:00:00Z" },
        { relation_id: "rel:0004", source_id: "study_gpqa_indep_2025", target_id: "benchmark:gpqa", relation_type: "REUSED_BENCHMARK", epistemic_category: "primary_epistemic", epistemic_status: "OBSERVED", dependency_strength: 1.0, uncertainty: 0.0, provenance: "arxiv_2025", valid_from: 2025, valid_from_date: "2025-01-12", observed_at: "2026-12-26T04:00:00Z" },
        { relation_id: "rel:0005", source_id: "study_opaque_judge_2025", target_id: "unresolved:judge_model", relation_type: "SHARED_EXPERIMENTAL_INFRASTRUCTURE", epistemic_category: "primary_epistemic", epistemic_status: "UNRESOLVED", dependency_strength: 0.5, uncertainty: 1.0, provenance: "abstract_omits_judge_name", valid_from: 2025, valid_from_date: "2025-04-01", observed_at: "2026-12-26T04:00:00Z" },
        { relation_id: "rel:0006", source_id: "review_predimed_2016", target_id: "doi:10.1056/nejmoa1200303", relation_type: "DERIVATIVE_EVIDENCE", epistemic_category: "primary_epistemic", epistemic_status: "OBSERVED", dependency_strength: 1.0, uncertainty: 0.0, provenance: "pmc_jats:PMC4980102", valid_from: 2016, valid_from_date: "2016-08-01", observed_at: "2026-12-26T04:00:00Z" },
        { relation_id: "rel:0007", source_id: "review_predimed_2016", target_id: "doi:10.1056/nejmoa1200303", relation_type: "RETRACTION_DEPENDENCY", epistemic_category: "primary_epistemic", epistemic_status: "OBSERVED", dependency_strength: 1.0, uncertainty: 0.0, provenance: "nejm_retraction_2018", valid_from: 2018, valid_from_date: "2018-06-13", observed_at: "2026-12-26T04:00:00Z" },
        { relation_id: "rel:0008", source_id: "study_mmlu_pro_2024", target_id: "funder:shared_grant_01", relation_type: "SHARED_FUNDING", epistemic_category: "contextual_non_sufficient", epistemic_status: "OBSERVED", dependency_strength: 1.0, uncertainty: 0.0, provenance: "openalex_funders", valid_from: 2024, valid_from_date: "2024-06-20", observed_at: "2026-12-26T04:00:00Z" },
        { relation_id: "rel:0009", source_id: "study_gpqa_indep_2025", target_id: "funder:shared_grant_01", relation_type: "SHARED_FUNDING", epistemic_category: "contextual_non_sufficient", epistemic_status: "OBSERVED", dependency_strength: 1.0, uncertainty: 0.0, provenance: "openalex_funders", valid_from: 2025, valid_from_date: "2025-01-12", observed_at: "2026-12-26T04:00:00Z" },
      ],
      withdrawals: [
        { target_id: "doi:10.1056/nejmoa1200303", notice_type: "retraction", disclosed_at: "2018-06-13" },
      ],
      retractions: [],
      corrections: [],
    };
    const sha = await computeEdxSha256(base);
    base.integrity = { canonicalization: "rfc8785-jcs", content_sha256: sha, estcheck_ledger_commitment: null };
    return base;
  }

  // Preset 2: Surgisphere chronology (exact ISO date cutoffs 2020-05-29 vs 2020-06-04)
  async function buildSurgisphereBundle() {
    const base = {
      "@context": { prov: "http://www.w3.org/ns/prov#", schema: "https://schema.org/", edx: "https://estcheck.com/ns/edx/v0.3#" },
      $schema: "https://estcheck.com/schemas/edx/v0.3.schema.json",
      edx_version: "0.3.0",
      min_compatible_reader: "0.3.0",
      id: "urn:estcheck:edx:v0.3:surgisphere_chronology",
      type: ["prov:Bundle", "edx:EvidenceDependencyBundle"],
      created_at: "2026-12-26T04:00:00Z",
      license: "Apache-2.0",
      graph_completeness: "complete",
      epistemic_tier: "CONFIRMATORY",
      claim_context: "Hindsight-free withdrawal audit: Surgisphere registry retractions disclosed 2020-06-04 vs independent RECOVERY RCT (2020-06-05)",
      epistemic_contract: {
        is_universal_truth_score: false,
        is_misconduct_determination: false,
        dependency_equated_with_invalidity: false,
        contextual_ties_non_sufficient: true,
      },
      evidence_items: [
        { evidence_id: "mehra_nejm_2020", title: "Mehra et al. Cardiovascular Disease & COVID-19 (NEJM 2020-05-01)", pub_year: 2020, pub_date_iso: "2020-05-01", study_type: "observational" },
        { evidence_id: "mehra_lancet_2020", title: "Mehra et al. Hydroxychloroquine Registry (Lancet 2020-05-22)", pub_year: 2020, pub_date_iso: "2020-05-22", study_type: "observational" },
        { evidence_id: "rapid_synth_may2020", title: "Rapid Meta-Analysis Combining Mehra Registry Papers (2020-05-28)", pub_year: 2020, pub_date_iso: "2020-05-28", study_type: "systematic_review" },
        { evidence_id: "recovery_rct_2020", title: "RECOVERY Collaborative Group HCQ Randomized Trial (2020-06-05)", pub_year: 2020, pub_date_iso: "2020-06-05", study_type: "rct" },
      ],
      foundations: [
        { foundation_id: "cohort:surgisphere_registry", foundation_type: "cohort", label: "Surgisphere Hospital EHR Registry" },
        { foundation_id: "cohort:uk_nhs_recovery_rct", foundation_type: "cohort", label: "UK NHS RECOVERY Trial Cohort" },
      ],
      ancestry_edges: [],
      relations: [
        { relation_id: "rel:s1", source_id: "mehra_nejm_2020", target_id: "cohort:surgisphere_registry", relation_type: "SHARED_COHORT", epistemic_category: "primary_epistemic", epistemic_status: "OBSERVED", dependency_strength: 1.0, uncertainty: 0.0, provenance: "nejm_2020", valid_from: 2020, valid_from_date: "2020-05-01", observed_at: "2026-12-26T04:00:00Z" },
        { relation_id: "rel:s2", source_id: "mehra_lancet_2020", target_id: "cohort:surgisphere_registry", relation_type: "SHARED_COHORT", epistemic_category: "primary_epistemic", epistemic_status: "OBSERVED", dependency_strength: 1.0, uncertainty: 0.0, provenance: "lancet_2020", valid_from: 2020, valid_from_date: "2020-05-22", observed_at: "2026-12-26T04:00:00Z" },
        { relation_id: "rel:s3", source_id: "rapid_synth_may2020", target_id: "cohort:surgisphere_registry", relation_type: "DERIVATIVE_EVIDENCE", epistemic_category: "primary_epistemic", epistemic_status: "OBSERVED", dependency_strength: 1.0, uncertainty: 0.0, provenance: "rapid_review_2020", valid_from: 2020, valid_from_date: "2020-05-28", observed_at: "2026-12-26T04:00:00Z" },
        { relation_id: "rel:s4", source_id: "recovery_rct_2020", target_id: "cohort:uk_nhs_recovery_rct", relation_type: "SHARED_COHORT", epistemic_category: "primary_epistemic", epistemic_status: "OBSERVED", dependency_strength: 1.0, uncertainty: 0.0, provenance: "recovery_uk_2020", valid_from: 2020, valid_from_date: "2020-06-05", observed_at: "2026-12-26T04:00:00Z" },
        { relation_id: "rel:s5", source_id: "mehra_lancet_2020", target_id: "cohort:surgisphere_registry", relation_type: "RETRACTION_DEPENDENCY", epistemic_category: "primary_epistemic", epistemic_status: "OBSERVED", dependency_strength: 1.0, uncertainty: 0.0, provenance: "lancet_retraction_2020_06_04", valid_from: 2020, valid_from_date: "2020-06-04", observed_at: "2026-12-26T04:00:00Z" },
        { relation_id: "rel:s6", source_id: "mehra_nejm_2020", target_id: "cohort:surgisphere_registry", relation_type: "RETRACTION_DEPENDENCY", epistemic_category: "primary_epistemic", epistemic_status: "OBSERVED", dependency_strength: 1.0, uncertainty: 0.0, provenance: "nejm_retraction_2020_06_04", valid_from: 2020, valid_from_date: "2020-06-04", observed_at: "2026-12-26T04:00:00Z" },
      ],
      withdrawals: [
        { target_id: "mehra_lancet_2020", notice_type: "retraction", disclosed_at: "2020-06-04" },
        { target_id: "mehra_nejm_2020", notice_type: "retraction", disclosed_at: "2020-06-04" },
      ],
      retractions: [],
      corrections: [],
    };
    const sha = await computeEdxSha256(base);
    base.integrity = { canonicalization: "rfc8785-jcs", content_sha256: sha, estcheck_ledger_commitment: null };
    return base;
  }

  // Project PRAXIS v0.10.0 Strictly PD Orthogonal Hierarchical Kernel + Monotone GLS N_opt = 1^T R^-1 1
  // Preserves dependency_strength (no normalization erasure!) and solves R w = 1 via exact Cholesky.
  function computePraxisGlsAndKish(studyWeightMaps) {
    const m = studyWeightMaps.length;
    if (m === 0) return { gls: 0.0, kish: 0.0, drowningLoss: 0.0 };
    const allFids = new Set();
    for (const mp of studyWeightMaps) for (const k of mp.keys()) allFids.add(k);
    const fids = Array.from(allFids);
    const sigmaDataSq = 0.80;

    // Normalize each study's factor loading vector cleanly while scaling by max dependency_strength <= 1
    const vecs = studyWeightMaps.map((mp) => {
      let normSq = 0;
      let maxStrength = 0;
      for (const w of mp.values()) {
        normSq += w * w;
        if (w > maxStrength) maxStrength = w;
      }
      const scale = normSq > 0 ? Math.sqrt(sigmaDataSq * Math.min(1.0, maxStrength)) / Math.sqrt(normSq) : 0.0;
      const out = new Float64Array(fids.length);
      for (let c = 0; c < fids.length; c++) {
        const w = mp.get(fids[c]) || 0;
        if (w > 0) out[c] = w * scale;
      }
      return out;
    });

    // Build strictly PD correlation matrix R = X X^T + diag(1 - ||x_i||^2)
    const R = new Float64Array(m * m);
    let sumR = 0.0;
    for (let i = 0; i < m; i++) {
      R[i * m + i] = 1.0;
      sumR += 1.0;
      for (let j = i + 1; j < m; j++) {
        let dot = 0.0;
        for (let c = 0; c < fids.length; c++) dot += vecs[i][c] * vecs[j][c];
        const rij = Math.max(0.0, Math.min(0.999, dot));
        R[i * m + j] = rij;
        R[j * m + i] = rij;
        sumR += 2.0 * rij;
      }
    }
    const kish = sumR > 0 ? (m * m) / sumR : 0.0;

    // Exact Cholesky decomposition R = L L^T and solve L L^T w = 1 -> GLS N_opt = sum(w)
    let gls = kish;
    if (m <= 300) {
      const L = new Float64Array(m * m);
      let pdOk = true;
      for (let i = 0; i < m; i++) {
        for (let j = 0; j <= i; j++) {
          let s = R[i * m + j];
          for (let k = 0; k < j; k++) s -= L[i * m + k] * L[j * m + k];
          if (i === j) {
            if (s <= 1e-10) { pdOk = false; break; }
            L[i * m + j] = Math.sqrt(s);
          } else {
            L[i * m + j] = s / L[j * m + j];
          }
        }
        if (!pdOk) break;
      }
      if (pdOk) {
        const y = new Float64Array(m);
        for (let i = 0; i < m; i++) {
          let s = 1.0;
          for (let k = 0; k < i; k++) s -= L[i * m + k] * y[k];
          y[i] = s / L[i * m + i];
        }
        const w = new Float64Array(m);
        let sumW = 0.0;
        for (let i = m - 1; i >= 0; i--) {
          let s = y[i];
          for (let k = i + 1; k < m; k++) s -= L[k * m + i] * w[k];
          w[i] = s / L[i * m + i];
          sumW += w[i];
        }
        gls = Math.max(kish, Math.min(m, sumW));
      }
    }
    return { gls, kish, drowningLoss: Math.max(0.0, gls - kish) };
  }

  // Full PRAXIS v0.10.0 analytical engine (ISO date slicing, monotone GLS N_opt, Kish drowning gap,
  // zero-parameter S, monotone Manski bounds, VOI next-evidence ranking, counterfactual removal)
  function analyzeGraphState(bundle, opts) {
    const asOfDate = opts.asOfDate || "2026-12-31";
    const scenario = opts.scenario || "M2_transitive_ancestry";
    const mnarDelta = opts.mnarDelta != null ? Number(opts.mnarDelta) : 0.5;
    const removedSet = opts.removedFoundations || new Set();
    const weakenMap = opts.weakenMap || {};
    const amap = buildAncestryMap(bundle);

    // Map ancestry overlap_weight so partial ancestry subsets preserve overlap_weight!
    const ancWeightMap = new Map();
    if (bundle && Array.isArray(bundle.ancestry_edges)) {
      for (const ae of bundle.ancestry_edges) {
        if (ae && ae.child_foundation_id && ae.parent_foundation_id) {
          const ow = ae.overlap_weight != null ? Math.max(0, Math.min(1, Number(ae.overlap_weight))) : 1.0;
          ancWeightMap.set(`${ae.child_foundation_id}->${ae.parent_foundation_id}`, ow);
        }
      }
    }

    const items = (bundle.evidence_items || []).filter((it) => itemIsoDate(it) <= asOfDate);
    const activeItemIds = new Set(items.map((it) => it.evidence_id));
    const allRels = bundle.relations || [];

    const activeRels = [];
    const suppressedFuture = [];
    for (const r of allRels) {
      if (!activeItemIds.has(r.source_id)) continue;
      if (relIsoDate(r) > asOfDate) {
        suppressedFuture.push(r);
        continue;
      }
      activeRels.push(r);
    }

    const activeWithdrawals = (bundle.withdrawals || []).filter((w) => String(w.disclosed_at || "9999-12-31") <= asOfDate);
    const suppressedWithdrawals = (bundle.withdrawals || []).filter((w) => String(w.disclosed_at || "9999-12-31") > asOfDate);
    const withdrawnTargets = new Set(activeWithdrawals.map((w) => w.target_id));

    const contextualRels = activeRels.filter(
      (r) => CONTEXTUAL_TYPES.has(r.relation_type) || r.epistemic_category === "contextual_non_sufficient"
    );
    const integrityRels = activeRels.filter((r) => INTEGRITY_TYPES.has(r.relation_type));
    const epistemicRels = activeRels.filter(
      (r) => !CONTEXTUAL_TYPES.has(r.relation_type) && r.epistemic_category !== "contextual_non_sufficient" && !INTEGRITY_TYPES.has(r.relation_type)
    );

    const pubOrigins = new Map();
    const unresolvedStudies = new Set();
    const uncertainInferred = [];
    items.forEach((it) => pubOrigins.set(it.evidence_id, new Map()));

    const expandedRemoved = new Set(removedSet);
    if (scenario === "M2_transitive_ancestry" || scenario === "M4_unresolved_clustered") {
      for (const f of bundle.foundations || []) {
        const roots = resolveRootAncestors(f.foundation_id, amap);
        if (roots.some((rt) => removedSet.has(rt))) {
          expandedRemoved.add(f.foundation_id);
        }
      }
    }

    for (const r of epistemicRels) {
      if (r.epistemic_status === "UNRESOLVED") {
        unresolvedStudies.add(r.source_id);
        continue;
      }
      if (r.epistemic_status === "INFERRED" && Number(r.uncertainty || 0) > 0.1) {
        uncertainInferred.push(r);
      }
      if (scenario === "M3_observed_only" && r.epistemic_status !== "OBSERVED") continue;
      const targets =
        scenario === "M2_transitive_ancestry" || scenario === "M4_unresolved_clustered"
          ? resolveRootAncestors(r.target_id, amap)
          : [r.target_id];
      for (const t of targets) {
        if (expandedRemoved.has(t) || expandedRemoved.has(r.target_id)) continue;
        const weak = weakenMap[t] != null ? weakenMap[t] : weakenMap[r.target_id] != null ? weakenMap[r.target_id] : 1.0;
        const ow = t !== r.target_id ? (ancWeightMap.get(`${r.target_id}->${t}`) ?? 1.0) : 1.0;
        const w = Math.max(0, Number(r.dependency_strength == null ? 1.0 : r.dependency_strength) * ow * weak);
        if (w > 0) {
          const m = pubOrigins.get(r.source_id);
          m.set(t, Math.max(m.get(t) || 0, w));
        }
      }
    }

    for (const it of items) {
      const m = pubOrigins.get(it.evidence_id);
      if (m.size === 0) {
        const hadRemoved = epistemicRels.some(
          (r) =>
            r.source_id === it.evidence_id &&
            r.epistemic_status !== "UNRESOLVED" &&
            (expandedRemoved.has(r.target_id) ||
              resolveRootAncestors(r.target_id, amap).some((rt) => expandedRemoved.has(rt)))
        );
        if (!hadRemoved) unresolvedStudies.add(it.evidence_id);
      }
    }

    const rawCounts = new Map();
    for (const m of pubOrigins.values()) {
      if (!m.size) continue;
      for (const [fid, w] of m.entries()) {
        rawCounts.set(fid, (rawCounts.get(fid) || 0) + w / m.size);
      }
    }
    let modalFid = "unresolved:clustered_modal";
    let modalMax = -1;
    for (const [fid, v] of rawCounts.entries()) {
      if (v > modalMax) {
        modalMax = v;
        modalFid = fid;
      }
    }

    const originMass = new Map();
    let monotoneSupport = 0;
    for (const it of items) {
      const origM = pubOrigins.get(it.evidence_id);
      const effM = new Map(origM);
      if (scenario === "M4_unresolved_clustered" && unresolvedStudies.has(it.evidence_id) && !expandedRemoved.has(modalFid)) {
        effM.set(modalFid, 1.0);
      }
      if (effM.size > 0) {
        let maxW = 0;
        for (const [fid, w] of effM.entries()) {
          originMass.set(fid, (originMass.get(fid) || 0) + w / effM.size);
          if (w > maxW) maxW = w;
        }
        monotoneSupport += Math.min(1.0, maxW);
      }
    }

    const totalMass = Array.from(originMass.values()).reduce((a, b) => a + b, 0);
    let sumSq = 0;
    for (const v of originMass.values()) {
      const p = totalMass > 0 ? v / totalMass : 0;
      sumSq += p * p;
    }
    const hillD2 = sumSq > 0 ? 1.0 / sumSq : 0.0;

    // Monotone GLS N_opt + Equal-Weight Kish + Kish Drowning Loss (Resolved-only!)
    const resolvedMaps = items
      .filter((it) => pubOrigins.get(it.evidence_id).size > 0)
      .map((it) => pubOrigins.get(it.evidence_id));
    const praxisRes = computePraxisGlsAndKish(resolvedMaps);

    // Strictly Monotone Manski Partial-ID Bounds: [N_opt(resolved), N_opt(resolved) + n_unresolved]
    const nUnres = unresolvedStudies.size;
    const manskiLo = praxisRes.gls;
    const manskiHi = praxisRes.gls + nUnres;
    // Assumed MNAR delta sensitivity interpolation inside [manskiLo, manskiHi]
    const mnarPoint = manskiLo + (1.0 - mnarDelta) * nUnres;

    // Value of Information (VOI) triage ranking: unresolved studies (-1.00 guaranteed width reduction) + uncertain INFERRED edges
    const voiQueries = [];
    for (const eid of unresolvedStudies) {
      const itObj = items.find((x) => x.evidence_id === eid);
      voiQueries.push({
        target_id: eid,
        query_kind: "RESOLVE_UNRESOLVED_STUDY",
        expected_width_reduction: 1.0,
        rationale: `Unresolved primary origin for "${(itObj && itObj.title ? itObj.title : eid).slice(0, 68)}" — verifying its dataset/cohort guarantees -1.00 Manski interval width reduction.`,
      });
    }
    for (const r of uncertainInferred) {
      const u = Number(r.uncertainty || 0.2);
      voiQueries.push({
        target_id: `${r.source_id} → ${r.target_id}`,
        query_kind: "VERIFY_INFERRED_RELATION",
        expected_width_reduction: Number((u * Number(r.dependency_strength || 0.8) * 0.65).toFixed(2)),
        rationale: `INFERRED ${r.relation_type} (uncertainty=${u.toFixed(2)}, provenance=${r.provenance || "lexical"}) — confirming or refuting changes structural coupling.`,
      });
    }
    voiQueries.sort((a, b) => b.expected_width_reduction - a.expected_width_reduction);

    const fRows = Array.from(originMass.entries())
      .map(([fid, mass]) => {
        let studies = 0;
        let sole = 0;
        for (const m of pubOrigins.values()) {
          if (m.has(fid)) {
            studies += 1;
            if (m.size === 1) sole += 1;
          }
        }
        return {
          foundation_id: fid,
          mass: Number(mass.toFixed(3)),
          studies,
          sole_collapse_pct: resolvedMaps.length > 0 ? Number(((sole / resolvedMaps.length) * 100).toFixed(1)) : 0,
        };
      })
      .sort((a, b) => b.studies - a.studies || a.foundation_id.localeCompare(b.foundation_id));

    return {
      asOfDate,
      scenario,
      mnarDelta,
      totalStudies: items.length,
      resolvedStudies: resolvedMaps.length,
      unresolvedStudies: nUnres,
      distinctFoundations: originMass.size,
      hillD2: Number(hillD2.toFixed(2)),
      glsResolved: Number(praxisRes.gls.toFixed(2)),
      kishResolved: Number(praxisRes.kish.toFixed(2)),
      kishDrowningLoss: Number(praxisRes.drowningLoss.toFixed(2)),
      kishMnarPoint: Number(mnarPoint.toFixed(2)),
      manskiInterval: [Number(manskiLo.toFixed(2)), Number(manskiHi.toFixed(2))],
      monotoneSupport: Number(monotoneSupport.toFixed(2)),
      contextualTiesHeldSeparate: contextualRels.length,
      activeIntegrityNotices: integrityRels.length + activeWithdrawals.length,
      suppressedFutureNotices: suppressedFuture.length + suppressedWithdrawals.length,
      suppressedFutureList: suppressedFuture,
      activeWithdrawals,
      withdrawnTargets,
      foundationRows: fRows,
      voiQueries: voiQueries.slice(0, 8),
      activeRels,
      items,
      ancestryMap: amap,
      expandedRemoved,
    };
  }

  // Interactive SVG Evidence-Dependency Graph Renderer (Archival Instrument aesthetic)
  function renderGraphSvg(container, captionEl, bundle, metrics) {
    if (!container) return;
    const maxItems = 14;
    const items = metrics.items.slice(0, maxItems);
    const itemSet = new Set(items.map((x) => x.evidence_id));
    const visibleRels = metrics.activeRels.filter((r) => itemSet.has(r.source_id)).slice(0, 36);

    const foundationIds = [];
    const seenF = new Set();
    for (const r of visibleRels) {
      if (!seenF.has(r.target_id)) {
        seenF.add(r.target_id);
        foundationIds.push(r.target_id);
      }
    }
    // Add root ancestors for M2/M4 when ancestry collapses a child
    const rootIds = [];
    const seenR = new Set();
    const ancestryLinks = [];
    for (const fid of foundationIds) {
      const parents = metrics.ancestryMap[fid] || [];
      for (const p of parents) {
        if (!seenR.has(p) && !seenF.has(p)) {
          seenR.add(p);
          rootIds.push(p);
        }
        ancestryLinks.push([fid, p]);
      }
    }

    const rowCount = Math.max(items.length, foundationIds.length, rootIds.length, 3);
    const rowH = 44;
    const padTop = 36;
    const h = Math.max(220, padTop + rowCount * rowH + 20);
    const hasRoots = rootIds.length > 0;
    const w = hasRoots ? 920 : 720;

    const colX = hasRoots ? [24, 340, 660] : [24, 390];
    const boxW = hasRoots ? 235 : 275;

    const pos = new Map();
    items.forEach((it, idx) => {
      pos.set(it.evidence_id, { x: colX[0], y: padTop + idx * rowH, col: 0 });
    });
    foundationIds.forEach((fid, idx) => {
      pos.set(fid, { x: colX[1], y: padTop + idx * rowH, col: 1 });
    });
    rootIds.forEach((rid, idx) => {
      pos.set(rid, { x: colX[2], y: padTop + idx * rowH, col: 2 });
    });

    const trunc = (s, n) => (s.length > n ? s.slice(0, n - 1) + "…" : s);

    let svgParts = [
      `<svg viewBox="0 0 ${w} ${h}" width="100%" style="min-width:600px;max-height:460px;display:block;font-family:var(--font-mono,monospace)" role="img" aria-label="Evidence dependency graph">`,
      `<text x="${colX[0]}" y="18" font-size="11" font-weight="600" fill="#52554e">EVIDENCE ITEMS (${metrics.items.length})</text>`,
      `<text x="${colX[1]}" y="18" font-size="11" font-weight="600" fill="#52554e">STATED FOUNDATIONS (${foundationIds.length})</text>`,
    ];
    if (hasRoots) {
      svgParts.push(`<text x="${colX[2]}" y="18" font-size="11" font-weight="600" fill="#52554e">ROOT ANCESTORS (${rootIds.length})</text>`);
    }

    // Draw study -> foundation edges
    for (const r of visibleRels) {
      const p1 = pos.get(r.source_id);
      const p2 = pos.get(r.target_id);
      if (!p1 || !p2) continue;
      const isCtx = CONTEXTUAL_TYPES.has(r.relation_type) || r.epistemic_category === "contextual_non_sufficient";
      const isInt = INTEGRITY_TYPES.has(r.relation_type);
      let stroke = "#115e49";
      let dash = "";
      let sw = 1.6;
      if (isCtx) {
        stroke = "#8b8d84";
        dash = 'stroke-dasharray="4 4"';
        sw = 1.2;
      } else if (isInt) {
        stroke = "#b42318";
        sw = 2.0;
      } else if (r.epistemic_status === "UNRESOLVED") {
        stroke = "#b54708";
        dash = 'stroke-dasharray="2 3"';
      } else if (r.epistemic_status === "INFERRED") {
        stroke = "#6b4f1d";
      }
      const x1 = p1.x + boxW;
      const y1 = p1.y + 15;
      const x2 = p2.x;
      const y2 = p2.y + 15;
      const mx = (x1 + x2) / 2;
      svgParts.push(
        `<path d="M ${x1} ${y1} C ${mx} ${y1}, ${mx} ${y2}, ${x2} ${y2}" fill="none" stroke="${stroke}" stroke-width="${sw}" ${dash} opacity="0.82"><title>${esc(r.source_id)} --[${esc(r.relation_type)} / ${esc(r.epistemic_status)}]--> ${esc(r.target_id)}</title></path>`
      );
    }

    // Draw foundation -> root ancestry edges
    for (const [child, parent] of ancestryLinks) {
      const p1 = pos.get(child);
      const p2 = pos.get(parent);
      if (!p1 || !p2) continue;
      const x1 = p1.x + boxW;
      const y1 = p1.y + 15;
      const x2 = p2.x;
      const y2 = p2.y + 15;
      const mx = (x1 + x2) / 2;
      svgParts.push(
        `<path d="M ${x1} ${y1} C ${mx} ${y1}, ${mx} ${y2}, ${x2} ${y2}" fill="none" stroke="#115e49" stroke-width="1.8" stroke-dasharray="6 2" opacity="0.9"><title>Ancestry: ${esc(child)} derives from ${esc(parent)}</title></path>`
      );
    }

    // Draw Evidence Nodes
    for (const it of items) {
      const p = pos.get(it.evidence_id);
      const isWithdrawn = metrics.withdrawnTargets.has(it.evidence_id);
      const stroke = isWithdrawn ? "#b42318" : "#141513";
      const fill = isWithdrawn ? "#fef3f2" : "#faf9f5";
      svgParts.push(
        `<g><rect x="${p.x}" y="${p.y}" width="${boxW}" height="30" rx="3" fill="${fill}" stroke="${stroke}" stroke-width="1.2"/>` +
          `<text x="${p.x + 8}" y="${p.y + 19}" font-size="11" fill="#141513">${esc(trunc(it.evidence_id, 30))}</text><title>${esc(it.title || it.evidence_id)} (${esc(itemIsoDate(it))})</title></g>`
      );
    }

    // Draw Foundation Nodes
    for (const fid of foundationIds) {
      const p = pos.get(fid);
      const isRem = metrics.expandedRemoved.has(fid);
      const isWithdrawn = metrics.withdrawnTargets.has(fid);
      const stroke = isRem ? "#999" : isWithdrawn ? "#b42318" : "#115e49";
      const fill = isRem ? "#f1f0ea" : isWithdrawn ? "#fef3f2" : "#edf5f1";
      svgParts.push(
        `<g><rect x="${p.x}" y="${p.y}" width="${boxW}" height="30" rx="3" fill="${fill}" stroke="${stroke}" stroke-width="1.3" ${isRem ? 'stroke-dasharray="3 3"' : ""}/>` +
          `<text x="${p.x + 8}" y="${p.y + 19}" font-size="11" fill="${isRem ? "#777" : "#141513"}">${esc(trunc(fid, 30))}</text><title>${esc(fid)}${isRem ? " (Counterfactually Removed)" : ""}</title></g>`
      );
    }

    // Draw Root Ancestor Nodes
    for (const rid of rootIds) {
      const p = pos.get(rid);
      const isRem = metrics.expandedRemoved.has(rid);
      svgParts.push(
        `<g><rect x="${p.x}" y="${p.y}" width="${boxW}" height="30" rx="3" fill="${isRem ? "#f1f0ea" : "#115e49"}" stroke="#115e49" stroke-width="1.4"/>` +
          `<text x="${p.x + 8}" y="${p.y + 19}" font-size="11" fill="${isRem ? "#666" : "#f6f5f0"}" font-weight="600">${esc(trunc(rid, 30))}</text><title>Root Ancestor: ${esc(rid)}</title></g>`
      );
    }

    svgParts.push("</svg>");
    container.innerHTML = svgParts.join("");
    if (captionEl) {
      const truncNote = metrics.items.length > maxItems ? ` (showing first ${maxItems} of ${metrics.items.length} studies for clarity)` : "";
      captionEl.textContent = `Showing ${items.length} studies, ${foundationIds.length} stated foundations, ${rootIds.length} transitive roots, and ${visibleRels.length} active relations as of ${metrics.asOfDate}${truncNote}. Hover any node or edge for provenance details.`;
    }
  }

  // Client-side parsers: BibTeX / RIS / GROOVE CSV / Raw EDX v0.1–v0.3 -> EDX v0.3.0
  async function parseBibliographyToEdx(text, format) {
    const clean = text.trim();
    const items = [];
    const foundations = new Map();
    const relations = [];
    const nowIso = new Date().toISOString().replace(/\.\d{3}Z$/, "Z");
    const addFoundation = (fid, ftype, label) => {
      if (!foundations.has(fid)) foundations.set(fid, { foundation_id: fid, foundation_type: ftype, label });
    };

    if (format === "groove_csv") {
      const lines = clean.split(/\r?\n/).filter((l) => l.trim());
      if (lines.length < 2) throw new Error("GROOVE CSV requires a header row and >=1 primary study row.");
      const headers = lines[0].split(",").map((x) => x.trim());
      const reviews = headers.slice(1);
      reviews.forEach((r) => items.push({ evidence_id: r, title: r, pub_year: 2025, pub_date_iso: "2025-01-01", study_type: "systematic_review" }));
      let ridx = 1;
      for (let i = 1; i < lines.length; i++) {
        const cols = lines[i].split(",").map((x) => x.trim());
        const study = cols[0];
        if (!study) continue;
        const fid = study.includes(":") ? study : `primary_study:${study}`;
        addFoundation(fid, "primary_study", study);
        reviews.forEach((r, j) => {
          const v = (cols[j + 1] || "").toLowerCase();
          if (["1", "x", "yes", "true", "y"].includes(v)) {
            relations.push({
              relation_id: `rel:${String(ridx++).padStart(4, "0")}`,
              source_id: r,
              target_id: fid,
              relation_type: "DERIVATIVE_EVIDENCE",
              epistemic_category: "primary_epistemic",
              epistemic_status: "OBSERVED",
              dependency_strength: 1.0,
              uncertainty: 0.0,
              provenance: "groove_csv_upload",
              valid_from: 2025,
              valid_from_date: "2025-01-01",
              observed_at: nowIso,
            });
          }
        });
      }
    } else if (format === "bibtex") {
      const blocks = clean.split(/(?=^@\w+\s*\{)/m).filter((b) => b.trim().startsWith("@"));
      let ridx = 1;
      blocks.forEach((blk, idx) => {
        const key = (blk.match(/^@\w+\s*\{\s*([^,\s]+)/) || [])[1] || `bib_${idx + 1}`;
        const title = ((blk.match(/title\s*=\s*[\{"]([^\}"]+)/i) || [])[1] || key).replace(/\s+/g, " ").trim();
        const yearM = blk.match(/year\s*=\s*[\{"]?(\d{4})/i);
        const doiM = blk.match(/doi\s*=\s*[\{"]([^\}"]+)/i);
        const yr = yearM ? Number(yearM[1]) : 2025;
        items.push({ evidence_id: key, title, doi: doiM ? doiM[1].trim() : null, pub_year: yr, pub_date_iso: `${yr}-01-01` });
        const matched = detectFoundationsFromText(blk.toLowerCase());
        if (matched.length === 0) {
          const ufid = "unresolved:bibliography_metadata";
          addFoundation(ufid, "dataset", "Unresolved data origin (metadata only)");
          relations.push({
            relation_id: `rel:${String(ridx++).padStart(4, "0")}`,
            source_id: key,
            target_id: ufid,
            relation_type: "SHARED_DATASET",
            epistemic_category: "primary_epistemic",
            epistemic_status: "UNRESOLVED",
            dependency_strength: 0.5,
            uncertainty: 1.0,
            provenance: "bibtex_metadata_only",
            valid_from: yr,
            valid_from_date: `${yr}-01-01`,
            observed_at: nowIso,
          });
        } else {
          matched.forEach(([fid, ftype, label]) => {
            addFoundation(fid, ftype, label);
            relations.push({
              relation_id: `rel:${String(ridx++).padStart(4, "0")}`,
              source_id: key,
              target_id: fid,
              relation_type: ftype === "benchmark_suite" ? "REUSED_BENCHMARK" : "SHARED_COHORT",
              epistemic_category: "primary_epistemic",
              epistemic_status: "INFERRED",
              dependency_strength: 0.85,
              uncertainty: 0.2,
              provenance: "bibtex_title_abstract_match",
              valid_from: yr,
              valid_from_date: `${yr}-01-01`,
              observed_at: nowIso,
            });
          });
        }
      });
    } else if (format === "ris") {
      const recs = clean.split(/^ER\s*-/m).filter((r) => r.trim());
      let ridx = 1;
      recs.forEach((rec, idx) => {
        const ti = ((rec.match(/^(?:TI|T1)\s*-\s*(.+)$/m) || [])[1] || `RIS Record ${idx + 1}`).trim();
        const py = (rec.match(/^(?:PY|Y1)\s*-\s*(\d{4})/m) || [])[1];
        const d = (rec.match(/^DO\s*-\s*(.+)$/m) || [])[1];
        const eid = `ris_${idx + 1}`;
        const yr = py ? Number(py) : 2025;
        items.push({ evidence_id: eid, title: ti, doi: d ? d.trim() : null, pub_year: yr, pub_date_iso: `${yr}-01-01` });
        const matched = detectFoundationsFromText(rec.toLowerCase());
        matched.forEach(([fid, ftype, label]) => {
          addFoundation(fid, ftype, label);
          relations.push({
            relation_id: `rel:${String(ridx++).padStart(4, "0")}`,
            source_id: eid,
            target_id: fid,
            relation_type: ftype === "benchmark_suite" ? "REUSED_BENCHMARK" : "SHARED_COHORT",
            epistemic_category: "primary_epistemic",
            epistemic_status: "INFERRED",
            dependency_strength: 0.85,
            uncertainty: 0.2,
            provenance: "ris_lexical_match",
            valid_from: yr,
            valid_from_date: `${yr}-01-01`,
            observed_at: nowIso,
          });
        });
      });
    } else {
      return JSON.parse(clean);
    }

    const bundle = {
      "@context": { prov: "http://www.w3.org/ns/prov#", schema: "https://schema.org/", edx: "https://estcheck.com/ns/edx/v0.3#" },
      $schema: "https://estcheck.com/schemas/edx/v0.3.schema.json",
      edx_version: "0.3.0",
      min_compatible_reader: "0.3.0",
      id: `urn:estcheck:edx:v0.3:workspace_${format}`,
      type: ["prov:Bundle", "edx:EvidenceDependencyBundle"],
      created_at: nowIso,
      license: "Apache-2.0",
      graph_completeness: "partial_snapshot",
      epistemic_tier: "EXPLORATORY",
      claim_context: `Client-side workspace import (${format})`,
      epistemic_contract: {
        is_universal_truth_score: false,
        is_misconduct_determination: false,
        dependency_equated_with_invalidity: false,
        contextual_ties_non_sufficient: true,
      },
      evidence_items: items,
      foundations: Array.from(foundations.values()),
      ancestry_edges: [],
      relations,
      withdrawals: [],
      retractions: [],
      corrections: [],
    };
    const sha = await computeEdxSha256(bundle);
    bundle.integrity = { canonicalization: "rfc8785-jcs", content_sha256: sha, estcheck_ledger_commitment: null };
    return bundle;
  }

  function detectFoundationsFromText(lowerText) {
    const patterns = [
      ["benchmark:swe_bench_verified", "benchmark_suite", "SWE-bench Verified", /\bswe[\s-]?bench[\s-]+verified\b/],
      ["benchmark:swe_bench_lite", "benchmark_suite", "SWE-bench Lite", /\bswe[\s-]?bench[\s-]+lite\b/],
      ["benchmark:swe_bench", "benchmark_suite", "SWE-bench", /\bswe[\s-]?bench\b/],
      ["benchmark:mmlu_pro", "benchmark_suite", "MMLU-Pro", /\bmmlu[\s-]+pro\b/],
      ["benchmark:mmlu_redux", "benchmark_suite", "MMLU-Redux", /\bmmlu[\s-]+redux\b/],
      ["benchmark:mmlu", "benchmark_suite", "MMLU", /\bmmlu\b/],
      ["benchmark:humaneval_plus", "benchmark_suite", "HumanEval+", /\bhumaneval\+|evalplus\b/],
      ["benchmark:gsm8k", "benchmark_suite", "GSM8K", /\bgsm[\s-]?8k\b/],
      ["benchmark:gpqa", "benchmark_suite", "GPQA", /\bgpqa\b/],
      ["benchmark:imagenet_a", "benchmark_suite", "ImageNet-A", /\bimagenet[\s-]+a\b/],
      ["benchmark:imagenet_r", "benchmark_suite", "ImageNet-R", /\bimagenet[\s-]+r\b/],
      ["benchmark:imagenet", "benchmark_suite", "ImageNet", /\bimagenet\b/],
      ["cohort:ukb_imaging", "cohort", "UK Biobank Imaging", /\buk\s*biobank.{0,30}imaging\b/],
      ["cohort:uk_biobank", "cohort", "UK Biobank", /\buk\s*biobank\b/],
      ["cohort:finngen", "cohort", "FinnGen", /\bfinngen\b/],
      ["cohort:nhanes", "cohort", "NHANES", /\bnhanes\b/],
      ["cohort:mimic_cxr", "cohort", "MIMIC-CXR", /\bmimic[\s-]?cxr\b/],
      ["cohort:mimic_iv", "cohort", "MIMIC-IV", /\bmimic[\s-]?iv\b/],
      ["cohort:tcga", "cohort", "TCGA", /\btcga\b|cancer genome atlas/],
    ];
    const hits = [];
    for (const [fid, ftype, label, rx] of patterns) {
      if (rx.test(lowerText)) hits.push([fid, ftype, label]);
    }
    return hits;
  }

  function encodeHashBundle(obj) {
    const json = JSON.stringify(obj);
    const bytes = new TextEncoder().encode(json);
    let bin = "";
    for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
    return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }

  function decodeHashBundle(b64u) {
    const b64 = b64u.replace(/-/g, "+").replace(/_/g, "/");
    const pad = b64.length % 4 ? "=".repeat(4 - (b64.length % 4)) : "";
    const bin = atob(b64 + pad);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    return JSON.parse(new TextDecoder().decode(bytes));
  }

  async function initWorkspace() {
    const root = document.querySelector("[data-estcheck-workspace]");
    if (!root) return;

    let currentBundle = await buildDefaultDemoBundle();
    // Privacy-preserving #edx= URL-hash state hydration (zero server upload!)
    if (window.location.hash && window.location.hash.startsWith("#edx=")) {
      try {
        const hydrated = decodeHashBundle(window.location.hash.slice(5));
        if (hydrated && typeof hydrated === "object" && Array.isArray(hydrated.evidence_items)) {
          currentBundle = hydrated;
        }
      } catch (_e) {
        // Ignore malformed hash cleanly
      }
    }
    const removedFoundations = new Set();
    const weakenMap = {};
    let asOfDate = "2026-12-31";
    let scenario = "M2_transitive_ancestry";
    let mnarDelta = 0.5;
    let lastMetrics = null;
    let lastValidation = null;
    let cachedCaseStudies = null;

    const kpiBox = root.querySelector("[data-ws-kpis]");
    const missBox = root.querySelector("[data-ws-missing-banner]");
    const valBox = root.querySelector("[data-ws-validation]");
    const graphSvgEl = root.querySelector("[data-ws-graph-svg]");
    const graphCapEl = root.querySelector("[data-ws-graph-caption]");
    const foundTbody = root.querySelector("[data-ws-foundations-tbody]");
    const voiTbody = root.querySelector("[data-ws-voi-tbody]");
    const relTbody = root.querySelector("[data-ws-relations-tbody]");
    const dateInput = root.querySelector("[data-ws-date-input]");
    const mnarSlider = root.querySelector("[data-ws-mnar-slider]");
    const mnarReadout = root.querySelector("[data-ws-mnar-readout]");
    const scenarioSelect = root.querySelector("[data-ws-scenario]");
    const doiInput = root.querySelector("[data-ws-doi-input]");
    const doiStatus = root.querySelector("[data-ws-doi-status]");
    const shareStatus = root.querySelector("[data-ws-share-status]");
    const pasteArea = root.querySelector("[data-ws-paste-input]");
    const formatSelect = root.querySelector("[data-ws-format-select]");
    const presetSelect = root.querySelector("[data-ws-preset-select]");
    const cmpBox = root.querySelector("[data-ws-compare-result]");
    const cliCode = root.querySelector("[data-ws-cli-cmd]");
    const citeCode = root.querySelector("[data-ws-citation-box]");

    async function render() {
      const vres = await validateEdxClient(currentBundle);
      const metrics = analyzeGraphState(currentBundle, { asOfDate, scenario, mnarDelta, removedFoundations, weakenMap });
      lastMetrics = metrics;
      lastValidation = vres;

      const cfNote = removedFoundations.size > 0 || Object.keys(weakenMap).length > 0 ? "COUNTERFACTUAL" : "DERIVED";
      kpiBox.innerHTML = `
        <div class="ec-obs-kpi"><span class="ec-obs-kpi-num">${metrics.totalStudies}</span><span class="ec-obs-kpi-label"><strong style="color:var(--accent)">OBSERVED</strong> · Apparent Studies (&le; ${esc(asOfDate)})</span></div>
        <div class="ec-obs-kpi"><span class="ec-obs-kpi-num">${metrics.distinctFoundations}</span><span class="ec-obs-kpi-label"><strong style="color:var(--accent)">OBSERVED</strong> · Simple Distinct Origins S</span></div>
        <div class="ec-obs-kpi"><span class="ec-obs-kpi-num">${metrics.glsResolved}</span><span class="ec-obs-kpi-label"><strong style="color:#1b4d7a">${cfNote}</strong> · PRAXIS GLS N_opt (Kish=${metrics.kishResolved}, Drown=${metrics.kishDrowningLoss})</span></div>
        <div class="ec-obs-kpi"><span class="ec-obs-kpi-num">[${metrics.manskiInterval[0]}, ${metrics.manskiInterval[1]}]</span><span class="ec-obs-kpi-label"><strong style="color:var(--caution)">ASSUMPTION-FREE</strong> · Manski Bounds (<strong style="color:#6b4f1d">ASSUMED</strong> &delta;=${mnarDelta.toFixed(2)} &rarr; ${metrics.kishMnarPoint})</span></div>
        <div class="ec-obs-kpi"><span class="ec-obs-kpi-num">${metrics.unresolvedStudies}</span><span class="ec-obs-kpi-label"><strong style="color:var(--caution)">UNRESOLVED</strong> · Missing Provenance · Ctx Separate: ${metrics.contextualTiesHeldSeparate}</span></div>
      `;

      if (missBox) {
        if (metrics.unresolvedStudies > 0) {
          const pct = metrics.totalStudies > 0 ? ((metrics.unresolvedStudies / metrics.totalStudies) * 100).toFixed(1) : "0.0";
          missBox.innerHTML = `
            <div style="padding:9px 14px;border:1px solid var(--caution);border-radius:var(--radius-md);background:#fffaf0;font-family:var(--font-mono);font-size:12px;color:#7a3d00">
              <strong>UNRESOLVED PROVENANCE (${metrics.unresolvedStudies}/${metrics.totalStudies} · ${pct}%):</strong> EstCheck never silently assumes missing studies are independent. Assumption-free monotone Manski interval: <strong>[${metrics.manskiInterval[0]}, ${metrics.manskiInterval[1]}]</strong>. See the <strong>Next Most Valuable Evidence (VOI)</strong> table below to narrow this interval fastest.
            </div>
          `;
        } else {
          missBox.innerHTML = `
            <div style="padding:8px 14px;border:1px solid var(--border-strong);border-radius:var(--radius-md);background:var(--surface);font-family:var(--font-mono);font-size:11.5px;color:var(--ink-2)">
              <strong>PROVENANCE COVERAGE:</strong> All ${metrics.totalStudies} active studies have resolved primary origins (0 unresolved). Simple distinct count <strong>S = ${metrics.distinctFoundations}</strong> vs monotone GLS <strong>N_opt = ${metrics.glsResolved}</strong> (Kish equal-weight drowning loss = <strong>${metrics.kishDrowningLoss}</strong>). Structural counts are NOT statistical effective sample sizes (ESS).
            </div>
          `;
        }
      }

      const statusColor = vres.ok ? "var(--accent)" : "var(--danger)";
      valBox.innerHTML = `
        <div style="display:flex;flex-wrap:wrap;gap:10px;align-items:center;padding:10px 14px;border:1px solid ${statusColor};border-radius:var(--radius-md);background:var(--surface);font-family:var(--font-mono);font-size:12px">
          <strong style="color:${statusColor}">${vres.ok ? "VALID EDX v" + esc(vres.edx_version) : "INVALID EDX"}</strong>
          <span>SHA-256 (rfc8785-jcs): <code>${esc((vres.computed_sha256 || "").slice(0, 24))}…</code></span>
          <span>Active notices (&le; ${esc(asOfDate)}): <strong>${metrics.activeIntegrityNotices}</strong></span>
          <span>Suppressed future notices (&gt; ${esc(asOfDate)}): <strong>${metrics.suppressedFutureNotices}</strong></span>
          ${vres.errors.length ? `<div style="width:100%;color:var(--danger)">${vres.errors.map(esc).join(" · ")}</div>` : ""}
        </div>
      `;

      renderGraphSvg(graphSvgEl, graphCapEl, currentBundle, metrics);

      // Value of Information (VOI) Next Most Valuable Evidence table
      if (voiTbody) {
        if (!metrics.voiQueries || !metrics.voiQueries.length) {
          voiTbody.innerHTML = `<tr><td colspan="4" class="mono" style="color:var(--ink-3)">No unresolved studies or high-uncertainty INFERRED edges require provenance triage under current filters.</td></tr>`;
        } else {
          voiTbody.innerHTML = metrics.voiQueries
            .map(
              (q, idx) => `
              <tr>
                <td class="mono">#${idx + 1}</td>
                <td class="mono" style="font-size:12px">${esc(q.target_id)}</td>
                <td><span class="al-tag" style="border-color:var(--caution);color:var(--caution);font-size:11px">-${q.expected_width_reduction.toFixed(2)} width</span></td>
                <td style="font-size:12.5px">${esc(q.rationale)}</td>
              </tr>
            `
            )
            .join("");
        }
      }

      // Foundations perturbation table
      if (!metrics.foundationRows.length) {
        foundTbody.innerHTML = `<tr><td colspan="5" class="mono" style="color:var(--ink-3)">No active epistemic foundations remain under current filters/removals.</td></tr>`;
      } else {
        foundTbody.innerHTML = metrics.foundationRows
          .map((row) => {
            const wPct = Math.round((1 - (weakenMap[row.foundation_id] != null ? weakenMap[row.foundation_id] : 1.0)) * 100);
            return `
              <tr>
                <td class="mono">${esc(row.foundation_id)}</td>
                <td class="mono">${row.studies}</td>
                <td class="mono">${row.sole_collapse_pct}%</td>
                <td>
                  <label style="display:flex;align-items:center;gap:6px;font-size:12px">
                    <input type="range" min="0" max="90" step="10" value="${wPct}" data-weaken-fid="${esc(row.foundation_id)}" aria-label="Weaken ${esc(row.foundation_id)}">
                    <span class="mono">-${wPct}%</span>
                  </label>
                </td>
                <td>
                  <button type="button" class="ec-btn ec-btn-ghost" style="padding:4px 8px;font-size:11.5px" data-remove-fid="${esc(row.foundation_id)}">Remove</button>
                </td>
              </tr>
            `;
          })
          .join("");
      }

      // Relations table with strict epistemic status badges
      const badgeStyle = (r) => {
        if (CONTEXTUAL_TYPES.has(r.relation_type) || r.epistemic_category === "contextual_non_sufficient") {
          return { text: "CONTEXTUAL (QUARANTINED)", color: "var(--ink-2)" };
        }
        if (INTEGRITY_TYPES.has(r.relation_type)) {
          return { text: "ACTIVE INTEGRITY NOTICE", color: "var(--danger)" };
        }
        if (r.epistemic_status === "UNRESOLVED") {
          return { text: "UNRESOLVED", color: "var(--caution)" };
        }
        if (r.epistemic_status === "INFERRED") {
          return { text: "INFERRED", color: "#6b4f1d" };
        }
        return { text: "OBSERVED", color: "var(--accent)" };
      };

      const rowsHtml = metrics.activeRels
        .slice(0, 80)
        .map((r) => {
          const b = badgeStyle(r);
          return `
            <tr>
              <td class="mono" style="font-size:12px">${esc(r.source_id)}</td>
              <td class="mono" style="font-size:12px">${esc(r.relation_type)}</td>
              <td class="mono" style="font-size:12px">${esc(r.target_id)}</td>
              <td><span class="al-tag" style="border-color:${b.color};color:${b.color};font-size:11px">${b.text}</span></td>
              <td class="mono" style="font-size:11.5px">${esc(r.valid_from_date || r.valid_from || "—")} · ${esc(r.provenance || "")}</td>
            </tr>
          `;
        })
        .join("");

      const suppressedHtml = metrics.suppressedFutureList
        .map(
          (r) => `
          <tr style="opacity:0.55">
            <td class="mono" style="font-size:12px">${esc(r.source_id)}</td>
            <td class="mono" style="font-size:12px">${esc(r.relation_type)}</td>
            <td class="mono" style="font-size:12px">${esc(r.target_id)}</td>
            <td><span class="al-tag" style="font-size:11px">SUPPRESSED (&gt; ${esc(asOfDate)})</span></td>
            <td class="mono" style="font-size:11.5px">date=${esc(relIsoDate(r))} (hindsight-free)</td>
          </tr>
        `
        )
        .join("");

      relTbody.innerHTML = rowsHtml + suppressedHtml;

      if (cliCode) {
        cliCode.textContent =
          `# Validate exported EDX v0.3.0 bundle independently (Python, Node.js, or Go):\n` +
          `estcheck edx validate workspace_export.edx.json\n` +
          `node packages/edx-js/bin/edx-validate.mjs workspace_export.edx.json\n` +
          `go -C packages/edx-go run ./cmd/edx-validate ../../workspace_export.edx.json\n` +
          `# Assess guaranteed-PSD Kish N_eff & Manski bounds:\n` +
          `estcheck edx assess workspace_export.edx.json`;
      }
      if (citeCode) {
        citeCode.textContent =
          `@software{estcheck_v090_2026,\n` +
          `  title = {EstCheck v0.9.0 (Project ARCHĒ): Scientific Evidence Dependency & EDX v0.3.0},\n` +
          `  author = {{DWS Offshore Fund}},\n` +
          `  year = {2026},\n` +
          `  version = {0.9.0},\n` +
          `  license = {Apache-2.0},\n` +
          `  url = {https://estcheck.com/workspace},\n` +
          `  note = {Bundle SHA-256: ${(vres.computed_sha256 || "").slice(0, 16)}...}\n` +
          `}`;
      }

      foundTbody.querySelectorAll("[data-remove-fid]").forEach((btn) => {
        btn.addEventListener("click", () => {
          removedFoundations.add(btn.getAttribute("data-remove-fid"));
          render();
        });
      });
      foundTbody.querySelectorAll("[data-weaken-fid]").forEach((inp) => {
        inp.addEventListener("change", () => {
          const fid = inp.getAttribute("data-weaken-fid");
          weakenMap[fid] = 1 - Number(inp.value) / 100;
          render();
        });
      });
    }

    if (dateInput) {
      dateInput.addEventListener("change", () => {
        asOfDate = dateInput.value || "2026-12-31";
        render();
      });
    }
    if (mnarSlider) {
      mnarSlider.addEventListener("input", () => {
        mnarDelta = Number(mnarSlider.value);
        if (mnarReadout) mnarReadout.textContent = mnarDelta.toFixed(2);
        render();
      });
    }
    if (scenarioSelect) {
      scenarioSelect.addEventListener("change", () => {
        scenario = scenarioSelect.value;
        render();
      });
    }

    const resetBtn = root.querySelector("[data-ws-reset-perturb]");
    if (resetBtn) {
      resetBtn.addEventListener("click", () => {
        removedFoundations.clear();
        for (const k of Object.keys(weakenMap)) delete weakenMap[k];
        asOfDate = "2026-12-31";
        mnarDelta = 0.5;
        if (dateInput) dateInput.value = "2026-12-31";
        if (mnarSlider) mnarSlider.value = "0.50";
        if (mnarReadout) mnarReadout.textContent = "0.50";
        render();
      });
    }

    const doiBtn = root.querySelector("[data-ws-doi-fetch]");
    if (doiBtn && doiInput) {
      doiBtn.addEventListener("click", async () => {
        const raw = doiInput.value.trim().replace(/^https?:\/\/doi\.org\//i, "");
        if (!raw) return;
        doiStatus.textContent = `Fetching public Crossref metadata for ${raw}…`;
        try {
          const r = await fetch(`https://api.crossref.org/works/${encodeURIComponent(raw)}`);
          if (!r.ok) throw new Error(`HTTP ${r.status}`);
          const data = await r.json();
          const msg = data.message || {};
          const title = (msg.title && msg.title[0]) || raw;
          const dp = (msg.issued && msg.issued["date-parts"] && msg.issued["date-parts"][0]) || [2025, 1, 1];
          const yr = dp[0] || 2025;
          const iso = `${String(yr).padStart(4, "0")}-${String(dp[1] || 1).padStart(2, "0")}-${String(dp[2] || 1).padStart(2, "0")}`;
          const eid = `doi:${raw.toLowerCase()}`;
          const nowIso = new Date().toISOString().replace(/\.\d{3}Z$/, "Z");
          if (!currentBundle.evidence_items.some((e) => e.evidence_id === eid)) {
            currentBundle.evidence_items.push({ evidence_id: eid, title, doi: raw.toLowerCase(), pub_year: yr, pub_date_iso: iso });
          }
          (msg.funder || []).slice(0, 2).forEach((fn, idx) => {
            const ffid = `funder:${(fn.name || "funder_" + idx).toLowerCase().replace(/[^a-z0-9]+/g, "_")}`;
            if (!currentBundle.foundations.some((f) => f.foundation_id === ffid)) {
              currentBundle.foundations.push({ foundation_id: ffid, foundation_type: "funder_program", label: fn.name || ffid });
            }
            currentBundle.relations.push({
              relation_id: `rel:doi_f_${currentBundle.relations.length + 1}`,
              source_id: eid,
              target_id: ffid,
              relation_type: "SHARED_FUNDING",
              epistemic_category: "contextual_non_sufficient",
              epistemic_status: "OBSERVED",
              dependency_strength: 1.0,
              uncertainty: 0.0,
              provenance: "crossref_api_live",
              valid_from: yr,
              valid_from_date: iso,
              observed_at: nowIso,
            });
          });
          (msg["updated-by"] || []).forEach((upd) => {
            const ut = String(upd.type || "").toLowerCase();
            const udp = (upd.updated && upd.updated["date-parts"] && upd.updated["date-parts"][0]) || [yr, 1, 1];
            const uyr = udp[0] || yr;
            const uiso = `${String(uyr).padStart(4, "0")}-${String(udp[1] || 1).padStart(2, "0")}-${String(udp[2] || 1).padStart(2, "0")}`;
            if (ut.includes("retract") || ut.includes("correct") || ut.includes("concern")) {
              const nfid = `notice:${raw.toLowerCase()}`;
              if (!currentBundle.foundations.some((f) => f.foundation_id === nfid)) {
                currentBundle.foundations.push({ foundation_id: nfid, foundation_type: "primary_study", label: `Crossref ${upd.type} (${uiso})` });
              }
              currentBundle.relations.push({
                relation_id: `rel:doi_n_${currentBundle.relations.length + 1}`,
                source_id: eid,
                target_id: nfid,
                relation_type: ut.includes("correct") ? "CORRECTION_DEPENDENCY" : "RETRACTION_DEPENDENCY",
                epistemic_category: "primary_epistemic",
                epistemic_status: "OBSERVED",
                dependency_strength: 1.0,
                uncertainty: 0.0,
                provenance: "crossref_updated_by_live",
                valid_from: uyr,
                valid_from_date: uiso,
                observed_at: nowIso,
              });
            }
          });
          const hits = detectFoundationsFromText(title.toLowerCase());
          hits.forEach(([fid, ftype, label]) => {
            if (!currentBundle.foundations.some((f) => f.foundation_id === fid)) {
              currentBundle.foundations.push({ foundation_id: fid, foundation_type: ftype, label });
            }
            currentBundle.relations.push({
              relation_id: `rel:doi_h_${currentBundle.relations.length + 1}`,
              source_id: eid,
              target_id: fid,
              relation_type: ftype === "benchmark_suite" ? "REUSED_BENCHMARK" : "SHARED_COHORT",
              epistemic_category: "primary_epistemic",
              epistemic_status: "INFERRED",
              dependency_strength: 0.85,
              uncertainty: 0.2,
              provenance: "crossref_title_lexical",
              valid_from: yr,
              valid_from_date: iso,
              observed_at: nowIso,
            });
          });
          currentBundle.integrity.content_sha256 = await computeEdxSha256(currentBundle);
          doiStatus.textContent = `Loaded live Crossref record (${iso}): "${title.slice(0, 90)}"`;
          render();
        } catch (err) {
          doiStatus.textContent = `Live Crossref lookup failed (${err.message}).`;
        }
      });
    }

    async function loadPraxisCaseStudy(idx) {
      if (!cachedCaseStudies) {
        const resp = await fetch("/data/praxis_case_studies.json");
        cachedCaseStudies = await resp.json();
      }
      const list = cachedCaseStudies.case_studies || [];
      if (!list[idx]) return;
      currentBundle = JSON.parse(JSON.stringify(list[idx].edx_v03_bundle));
      removedFoundations.clear();
      for (const k of Object.keys(weakenMap)) delete weakenMap[k];
      asOfDate = "2026-12-31";
      if (dateInput) dateInput.value = asOfDate;
      await render();
    }

    root.querySelectorAll("[data-ws-case-study]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const idx = Number(btn.getAttribute("data-ws-case-study"));
        await loadPraxisCaseStudy(idx);
      });
    });

    // Support direct ?case=0|1|2 links from /praxis observatory!
    const urlParams = new URLSearchParams(window.location.search);
    if (urlParams.has("case") && !window.location.hash.startsWith("#edx=")) {
      const ci = Number(urlParams.get("case"));
      if (Number.isInteger(ci) && ci >= 0 && ci <= 2) {
        try { await loadPraxisCaseStudy(ci); } catch (_e) {}
      }
    }

    const shareBtn = root.querySelector("[data-ws-share-btn]");
    if (shareBtn) {
      shareBtn.addEventListener("click", async () => {
        try {
          const encoded = encodeHashBundle(currentBundle);
          if (encoded.length > 180000) {
            if (shareStatus) shareStatus.textContent = "Bundle exceeds URL hash limit (~120 KB) — use Export EDX v0.3.0 JSON instead.";
            return;
          }
          const shareUrl = `${window.location.origin}${window.location.pathname}#edx=${encoded}`;
          window.history.replaceState(null, "", `#edx=${encoded}`);
          if (navigator.clipboard && navigator.clipboard.writeText) {
            await navigator.clipboard.writeText(shareUrl);
          }
          if (shareStatus) shareStatus.textContent = `Privacy-preserving #edx= link encoded (${encoded.length} chars, zero server upload) & copied.`;
        } catch (err) {
          if (shareStatus) shareStatus.textContent = `Share link updated in browser URL bar (zero server upload).`;
        }
      });
    }

    const presetBtn = root.querySelector("[data-ws-load-preset]");
    if (presetBtn && presetSelect) {
      presetBtn.addEventListener("click", async () => {
        const val = presetSelect.value;
        removedFoundations.clear();
        for (const k of Object.keys(weakenMap)) delete weakenMap[k];
        if (val === "demo_v03") {
          currentBundle = await buildDefaultDemoBundle();
          asOfDate = "2026-12-31";
        } else if (val === "surgisphere_demo") {
          currentBundle = await buildSurgisphereBundle();
          asOfDate = "2020-05-29";
        } else if (val.startsWith("praxis_case_")) {
          await loadPraxisCaseStudy(Number(val.replace("praxis_case_", "")));
          return;
        } else {
          const resp = await fetch(val);
          currentBundle = await resp.json();
          asOfDate = "2026-12-31";
        }
        if (dateInput) dateInput.value = asOfDate;
        render();
      });
    }

    const importBtn = root.querySelector("[data-ws-import-btn]");
    if (importBtn && pasteArea && formatSelect) {
      importBtn.addEventListener("click", async () => {
        try {
          currentBundle = await parseBibliographyToEdx(pasteArea.value, formatSelect.value);
          removedFoundations.clear();
          for (const k of Object.keys(weakenMap)) delete weakenMap[k];
          render();
        } catch (err) {
          valBox.innerHTML = `<div style="color:var(--danger);font-family:var(--font-mono);font-size:12px">Import error: ${esc(err.message)}</div>`;
        }
      });
    }

    const migBtn = root.querySelector("[data-ws-migrate-btn]");
    if (migBtn) {
      migBtn.addEventListener("click", async () => {
        currentBundle = await migrateToV03Client(currentBundle);
        render();
      });
    }

    const expBtn = root.querySelector("[data-ws-export-btn]");
    if (expBtn) {
      expBtn.addEventListener("click", () => {
        const blob = new Blob([JSON.stringify(currentBundle, null, 2) + "\n"], { type: "application/json" });
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = "workspace_export.edx.json";
        a.click();
        URL.revokeObjectURL(a.href);
      });
    }

    const receiptBtn = root.querySelector("[data-ws-receipt-btn]");
    if (receiptBtn) {
      receiptBtn.addEventListener("click", () => {
        const receipt = {
          schema_version: "estcheck.workspace.analytical-receipt.v2",
          generated_at_utc: new Date().toISOString().replace(/\.\d{3}Z$/, "Z"),
          estcheck_version: "0.10.0",
          bundle_id: currentBundle.id || "unknown",
          edx_version: currentBundle.edx_version,
          bundle_sha256: lastValidation ? lastValidation.computed_sha256 : null,
          canonicalization: "rfc8785-jcs",
          parameters: {
            as_of_date: asOfDate,
            scenario,
            mnar_delta: mnarDelta,
            removed_foundations: Array.from(removedFoundations),
            weakened_foundations: weakenMap,
          },
          analytical_outputs: lastMetrics
            ? {
                observed_total_studies: lastMetrics.totalStudies,
                observed_distinct_origins_S: lastMetrics.distinctFoundations,
                derived_praxis_gls_n_opt: lastMetrics.glsResolved,
                derived_kish_equal_weight_n_eff: lastMetrics.kishResolved,
                derived_kish_drowning_loss: lastMetrics.kishDrowningLoss,
                assumption_free_manski_interval: lastMetrics.manskiInterval,
                assumed_mnar_point: lastMetrics.kishMnarPoint,
                unresolved_studies: lastMetrics.unresolvedStudies,
                top_voi_queries: (lastMetrics.voiQueries || []).slice(0, 5),
                contextual_ties_quarantined: lastMetrics.contextualTiesHeldSeparate,
                active_integrity_notices: lastMetrics.activeIntegrityNotices,
                suppressed_future_notices: lastMetrics.suppressedFutureNotices,
              }
            : null,
          epistemic_caveat: "Structural dependence metrics are NOT statistical effective sample sizes (ESS) and do NOT constitute scientific truth or misconduct determinations.",
        };
        const blob = new Blob([JSON.stringify(receipt, null, 2) + "\n"], { type: "application/json" });
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = "estcheck_praxis_analytical_receipt.json";
        a.click();
        URL.revokeObjectURL(a.href);
      });
    }

    const cmpBtn = root.querySelector("[data-ws-compare-btn]");
    if (cmpBtn && cmpBox) {
      cmpBtn.addEventListener("click", () => {
        const amap = buildAncestryMap(currentBundle);
        const aRaw = (root.querySelector("[data-ws-col-a]").value || "").split(/[\n,]+/).map((s) => s.trim()).filter(Boolean);
        const bRaw = (root.querySelector("[data-ws-col-b]").value || "").split(/[\n,]+/).map((s) => s.trim()).filter(Boolean);
        const aRoots = new Set(aRaw.flatMap((x) => resolveRootAncestors(x, amap)));
        const bRoots = new Set(bRaw.flatMap((x) => resolveRootAncestors(x, amap)));
        const shared = Array.from(aRoots).filter((x) => bRoots.has(x));
        const union = new Set([...aRoots, ...bRoots]);
        const jaccard = union.size ? shared.length / union.size : 0;
        const additivity = aRoots.size + bRoots.size ? union.size / (aRoots.size + bRoots.size) : 1;
        cmpBox.innerHTML = `
          <div style="padding:12px 14px;border:1px solid var(--border-strong);border-radius:var(--radius-md);background:var(--surface);font-family:var(--font-mono);font-size:12px">
            <strong>Transitive Root-Ancestor Comparison:</strong><br>
            Collection A roots: <strong>${aRoots.size}</strong> (${esc(Array.from(aRoots).join(", "))})<br>
            Collection B roots: <strong>${bRoots.size}</strong> (${esc(Array.from(bRoots).join(", "))})<br>
            Shared underlying roots: <strong style="color:var(--danger)">${shared.length}</strong> (${esc(shared.join(", ") || "none")})<br>
            Jaccard overlap: <strong>${(jaccard * 100).toFixed(1)}%</strong> · Independence additivity ratio: <strong>${(additivity * 100).toFixed(1)}%</strong>
          </div>
        `;
      });
    }

    await render();
  }

  document.addEventListener("DOMContentLoaded", initWorkspace);
})();
