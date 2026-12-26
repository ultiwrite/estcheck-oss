// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 DWS Offshore Fund
// EstCheck v0.8.0 — Client-Side Scientific Evidence Dependency Workspace
// Zero backend compute: runs EDX v0.2.0 edx-jcs-v1 validation, v0.1->v0.2 migration,
// transitive ancestry DAG collapse, temporal slicing, perturbation simulation,
// collection comparison, and WebCrypto SHA-256 verification entirely in the browser.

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

  // Mirrors estcheck/aletheia/theorema/ancestry.py (32 documented lineage edges)
  const ANCESTRY_PARENTS = {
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

  function resolveRootAncestors(oid) {
    const roots = new Set();
    const visited = new Set();
    const stack = [oid];
    while (stack.length) {
      const cur = stack.pop();
      if (visited.has(cur)) continue;
      visited.add(cur);
      const parents = ANCESTRY_PARENTS[cur];
      if (!parents || !parents.length) {
        roots.add(cur);
      } else {
        parents.forEach((p) => stack.push(p));
      }
    }
    return Array.from(roots).sort();
  }

  // Normative edx-jcs-v1 canonicalization (matches Python, Node, and Go bit-for-bit)
  function canonicalizeJcs(val) {
    if (val === null) return "null";
    if (typeof val === "boolean") return val ? "true" : "false";
    if (typeof val === "number") {
      if (!Number.isFinite(val)) throw new Error("Non-finite number");
      if (Object.is(val, -0) || val === 0) return "0";
      return JSON.stringify(val);
    }
    if (typeof val === "string") return JSON.stringify(val.normalize("NFC"));
    if (Array.isArray(val)) return "[" + val.map(canonicalizeJcs).join(",") + "]";
    if (typeof val === "object") {
      const keys = Object.keys(val).sort((a, b) => {
        const na = a.normalize("NFC");
        const nb = b.normalize("NFC");
        return na < nb ? -1 : na > nb ? 1 : 0;
      });
      return (
        "{" +
        keys
          .map((k) => JSON.stringify(k.normalize("NFC")) + ":" + canonicalizeJcs(val[k]))
          .join(",") +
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

  async function validateEdxClient(doc) {
    const errors = [];
    if (!doc || typeof doc !== "object" || Array.isArray(doc)) {
      return { ok: false, errors: ["[INVALID_ROOT] Root must be JSON object"], computed_sha256: null };
    }
    const ver = String(doc.edx_version || "");
    if (!ver.startsWith("0.1.") && !ver.startsWith("0.2.")) {
      errors.push(`[UNSUPPORTED_VERSION] Unsupported edx_version: ${ver}`);
    }
    if (!Array.isArray(doc.evidence_items)) errors.push("[MISSING_FIELD] evidence_items must be an array");
    if (!Array.isArray(doc.foundations)) errors.push("[MISSING_FIELD] foundations must be an array");
    if (!Array.isArray(doc.relations)) errors.push("[MISSING_FIELD] relations must be an array");

    const evIds = new Set((doc.evidence_items || []).map((e) => e.evidence_id));
    const fdIds = new Set((doc.foundations || []).map((f) => f.foundation_id));
    const allIds = new Set([...evIds, ...fdIds]);

    (doc.relations || []).forEach((r, idx) => {
      if (!allIds.has(r.source_id)) errors.push(`[DANGLING_REFERENCE] relations[${idx}].source_id missing: ${r.source_id}`);
      if (!allIds.has(r.target_id)) errors.push(`[DANGLING_REFERENCE] relations[${idx}].target_id missing: ${r.target_id}`);
      const rt = String(r.relation_type || "");
      const isCustom = /^[a-z][a-z0-9_-]{1,24}:[A-Z][A-Z0-9_]{1,48}$/.test(rt);
      if (!CORE_RELATIONS.has(rt) && !isCustom) {
        errors.push(`[INVALID_RELATION_TYPE] relations[${idx}].relation_type invalid: ${rt}`);
      }
      if (CONTEXTUAL_TYPES.has(rt) && r.epistemic_category === "primary_epistemic") {
        errors.push(`[CONTEXTUAL_CONFLATION] relations[${idx}] contextual relation cannot be primary_epistemic`);
      }
    });

    const computed = await computeEdxSha256(doc);
    const declared = doc.integrity && doc.integrity.content_sha256;
    const shaOk = Boolean(declared && declared === computed);
    if (declared && !shaOk) {
      errors.push(`[INTEGRITY_MISMATCH] Declared SHA-256 ${declared.slice(0, 12)}... != computed ${computed.slice(0, 12)}...`);
    }
    return {
      ok: errors.length === 0,
      edx_version: ver,
      computed_sha256: computed,
      content_sha256_verified: shaOk,
      errors,
    };
  }

  async function migrateV01ToV02Client(doc) {
    const out = JSON.parse(JSON.stringify(doc));
    out.edx_version = "0.2.0";
    out.min_compatible_reader = "0.2.0";
    out.$schema = "https://estcheck.com/schemas/edx/v0.2.schema.json";
    out.graph_completeness = out.graph_completeness || "partial_snapshot";
    if (out["@context"] && typeof out["@context"] === "object") {
      out["@context"].edx = "https://estcheck.com/ns/edx/v0.2#";
      out["@context"].conflicts = "edx:reconciliationConflicts";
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
    delete out.integrity;
    const digest = await computeEdxSha256(out);
    out.integrity = {
      canonicalization: "edx-jcs-v1",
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

  // Built-in rich demonstration bundle showcasing ALL epistemic states + temporal notice + ancestry
  async function buildDefaultDemoBundle() {
    const base = {
      "@context": {
        prov: "http://www.w3.org/ns/prov#",
        schema: "https://schema.org/",
        dcterms: "http://purl.org/dc/terms/",
        edx: "https://estcheck.com/ns/edx/v0.2#",
      },
      $schema: "https://estcheck.com/schemas/edx/v0.2.schema.json",
      edx_version: "0.2.0",
      min_compatible_reader: "0.2.0",
      id: "urn:estcheck:edx:v0.2:workspace_demo",
      type: ["prov:Bundle", "edx:EvidenceDependencyBundle"],
      created_at: "2026-12-25T22:00:00Z",
      license: "Apache-2.0",
      graph_completeness: "partial_snapshot",
      epistemic_tier: "EXPLORATORY",
      claim_context: "Demonstrating transitive benchmark ancestry, contextual non-conflation, unresolved provenance, and temporal notice slicing",
      epistemic_contract: {
        is_universal_truth_score: false,
        is_misconduct_determination: false,
        dependency_equated_with_invalidity: false,
        contextual_ties_non_sufficient: true,
      },
      evidence_items: [
        { evidence_id: "study_swe_lite_2024", title: "Coding Agent A evaluated on SWE-bench-Lite (2024)", pub_year: 2024, study_type: "benchmark_eval" },
        { evidence_id: "study_swe_ver_2025", title: "Coding Agent B evaluated on SWE-bench-Verified (2025)", pub_year: 2025, study_type: "benchmark_eval" },
        { evidence_id: "study_mmlu_pro_2024", title: "Reasoning Eval C on MMLU-Pro (2024)", pub_year: 2024, study_type: "benchmark_eval" },
        { evidence_id: "study_gpqa_indep_2025", title: "Independent Science Eval D on GPQA (2025)", pub_year: 2025, study_type: "benchmark_eval" },
        { evidence_id: "study_opaque_judge_2025", title: "Abstract-Only LLM-as-a-Judge Study E (2025)", pub_year: 2025, study_type: "benchmark_eval" },
        { evidence_id: "review_predimed_2016", title: "PMC4980102 Mediterranean Diet Review (2016)", pub_year: 2016, study_type: "systematic_review" },
      ],
      foundations: [
        { foundation_id: "benchmark:swe_bench_lite", foundation_type: "benchmark_suite", label: "SWE-bench Lite (child of SWE-bench)" },
        { foundation_id: "benchmark:swe_bench_verified", foundation_type: "benchmark_suite", label: "SWE-bench Verified (child of SWE-bench)" },
        { foundation_id: "benchmark:mmlu_pro", foundation_type: "benchmark_suite", label: "MMLU-Pro (child of MMLU)" },
        { foundation_id: "benchmark:gpqa", foundation_type: "benchmark_suite", label: "GPQA (independent root)" },
        { foundation_id: "unresolved:judge_model", foundation_type: "experimental_infrastructure", label: "Undisclosed LLM Judge (abstract opacity)" },
        { foundation_id: "doi:10.1056/nejmoa1200303", foundation_type: "primary_study", label: "PREDIMED 2013 NEJM (retracted & republished 2018)" },
        { foundation_id: "funder:shared_grant_01", foundation_type: "funder_program", label: "Shared Research Grant (contextual only)" },
      ],
      relations: [
        { relation_id: "rel:0001", source_id: "study_swe_lite_2024", target_id: "benchmark:swe_bench_lite", relation_type: "REUSED_BENCHMARK", epistemic_category: "primary_epistemic", epistemic_status: "OBSERVED", dependency_strength: 1.0, uncertainty: 0.05, provenance: "arxiv_2024", valid_from: 2024, observed_at: "2026-12-25T22:00:00Z" },
        { relation_id: "rel:0002", source_id: "study_swe_ver_2025", target_id: "benchmark:swe_bench_verified", relation_type: "REUSED_BENCHMARK", epistemic_category: "primary_epistemic", epistemic_status: "OBSERVED", dependency_strength: 1.0, uncertainty: 0.05, provenance: "arxiv_2025", valid_from: 2025, observed_at: "2026-12-25T22:00:00Z" },
        { relation_id: "rel:0003", source_id: "study_mmlu_pro_2024", target_id: "benchmark:mmlu_pro", relation_type: "REUSED_BENCHMARK", epistemic_category: "primary_epistemic", epistemic_status: "INFERRED", dependency_strength: 0.85, uncertainty: 0.2, provenance: "abstract_lexical_match", valid_from: 2024, observed_at: "2026-12-25T22:00:00Z" },
        { relation_id: "rel:0004", source_id: "study_gpqa_indep_2025", target_id: "benchmark:gpqa", relation_type: "REUSED_BENCHMARK", epistemic_category: "primary_epistemic", epistemic_status: "OBSERVED", dependency_strength: 1.0, uncertainty: 0.0, provenance: "arxiv_2025", valid_from: 2025, observed_at: "2026-12-25T22:00:00Z" },
        { relation_id: "rel:0005", source_id: "study_opaque_judge_2025", target_id: "unresolved:judge_model", relation_type: "SHARED_EXPERIMENTAL_INFRASTRUCTURE", epistemic_category: "primary_epistemic", epistemic_status: "UNRESOLVED", dependency_strength: 0.5, uncertainty: 1.0, provenance: "abstract_omits_judge_name", valid_from: 2025, observed_at: "2026-12-25T22:00:00Z" },
        { relation_id: "rel:0006", source_id: "review_predimed_2016", target_id: "doi:10.1056/nejmoa1200303", relation_type: "DERIVATIVE_EVIDENCE", epistemic_category: "primary_epistemic", epistemic_status: "OBSERVED", dependency_strength: 1.0, uncertainty: 0.0, provenance: "pmc_jats:PMC4980102", valid_from: 2016, observed_at: "2026-12-25T22:00:00Z" },
        { relation_id: "rel:0007", source_id: "review_predimed_2016", target_id: "doi:10.1056/nejmoa1200303", relation_type: "RETRACTION_DEPENDENCY", epistemic_category: "primary_epistemic", epistemic_status: "OBSERVED", dependency_strength: 1.0, uncertainty: 0.0, provenance: "retraction_watch_2018", valid_from: 2018, observed_at: "2026-12-25T22:00:00Z" },
        { relation_id: "rel:0008", source_id: "study_mmlu_pro_2024", target_id: "funder:shared_grant_01", relation_type: "SHARED_FUNDING", epistemic_category: "contextual_non_sufficient", epistemic_status: "OBSERVED", dependency_strength: 1.0, uncertainty: 0.0, provenance: "openalex_grants", valid_from: 2024, observed_at: "2026-12-25T22:00:00Z" },
        { relation_id: "rel:0009", source_id: "study_gpqa_indep_2025", target_id: "funder:shared_grant_01", relation_type: "SHARED_FUNDING", epistemic_category: "contextual_non_sufficient", epistemic_status: "OBSERVED", dependency_strength: 1.0, uncertainty: 0.0, provenance: "openalex_grants", valid_from: 2025, observed_at: "2026-12-25T22:00:00Z" },
      ],
      retractions: [],
      corrections: [],
    };
    const sha = await computeEdxSha256(base);
    base.integrity = { canonicalization: "edx-jcs-v1", content_sha256: sha, estcheck_ledger_commitment: null };
    return base;
  }

  // Analytical engine for the workspace (Hill D2, Kish structural N_eff, perturbation, temporal slicing, 4 scenarios)
  function analyzeGraphState(bundle, opts) {
    const asOfYear = opts.asOfYear || 2026;
    const scenario = opts.scenario || "M2_transitive_ancestry";
    const removedSet = opts.removedFoundations || new Set();
    const weakenMap = opts.weakenMap || {};

    const items = (bundle.evidence_items || []).filter((it) => !it.pub_year || Number(it.pub_year) <= asOfYear);
    const activeItemIds = new Set(items.map((it) => it.evidence_id));
    const allRels = bundle.relations || [];

    const activeRels = [];
    const suppressedFuture = [];
    for (const r of allRels) {
      if (!activeItemIds.has(r.source_id)) continue;
      if (r.valid_from != null && Number(r.valid_from) > asOfYear) {
        suppressedFuture.push(r);
        continue;
      }
      activeRels.push(r);
    }

    const contextualRels = activeRels.filter(
      (r) => CONTEXTUAL_TYPES.has(r.relation_type) || r.epistemic_category === "contextual_non_sufficient"
    );
    const integrityRels = activeRels.filter((r) => INTEGRITY_TYPES.has(r.relation_type));
    const epistemicRels = activeRels.filter(
      (r) => !CONTEXTUAL_TYPES.has(r.relation_type) && r.epistemic_category !== "contextual_non_sufficient" && !INTEGRITY_TYPES.has(r.relation_type)
    );

    // Map evidence_id -> effective foundation weights according to scenario
    const pubOrigins = new Map();
    const unresolvedStudies = new Set();
    items.forEach((it) => pubOrigins.set(it.evidence_id, new Map()));

    for (const r of epistemicRels) {
      if (r.epistemic_status === "UNRESOLVED") {
        unresolvedStudies.add(r.source_id);
        continue;
      }
      if (scenario === "M3_observed_only" && r.epistemic_status !== "OBSERVED") continue;
      const targets =
        scenario === "M2_transitive_ancestry" || scenario === "M4_unresolved_clustered"
          ? resolveRootAncestors(r.target_id)
          : [r.target_id];
      for (const t of targets) {
        if (removedSet.has(t) || removedSet.has(r.target_id)) continue;
        const weak = weakenMap[t] != null ? weakenMap[t] : weakenMap[r.target_id] != null ? weakenMap[r.target_id] : 1.0;
        const w = Math.max(0, Number(r.dependency_strength == null ? 1.0 : r.dependency_strength) * weak);
        if (w > 0) {
          const m = pubOrigins.get(r.source_id);
          m.set(t, Math.max(m.get(t) || 0, w));
        }
      }
    }

    // Count foundation masses & find modal foundation for M4 worst-case clustering
    const rawCounts = new Map();
    for (const m of pubOrigins.values()) {
      const sz = m.size;
      if (!sz) continue;
      for (const [fid, w] of m.entries()) {
        rawCounts.set(fid, (rawCounts.get(fid) || 0) + w / sz);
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
    if (scenario === "M4_unresolved_clustered") {
      for (const eid of unresolvedStudies) {
        if (!removedSet.has(modalFid)) {
          pubOrigins.get(eid).set(modalFid, 1.0);
        }
      }
    }

    // Recompute origin masses after scenario
    const originMass = new Map();
    let resolvedCount = 0;
    for (const m of pubOrigins.values()) {
      if (m.size > 0) {
        resolvedCount += 1;
        for (const [fid, w] of m.entries()) {
          originMass.set(fid, (originMass.get(fid) || 0) + w / m.size);
        }
      }
    }

    const totalMass = Array.from(originMass.values()).reduce((a, b) => a + b, 0);
    let sumSq = 0;
    for (const v of originMass.values()) {
      const p = totalMass > 0 ? v / totalMass : 0;
      sumSq += p * p;
    }
    const hillD2 = sumSq > 0 ? 1.0 / sumSq : 0.0;

    // Kish structural N_eff over resolved studies (pairwise Jaccard coupling on active foundations)
    const resolvedIds = Array.from(pubOrigins.entries())
      .filter(([, m]) => m.size > 0)
      .map(([k]) => k);
    let kishNeff = 0;
    if (resolvedIds.length > 0) {
      let totalCoupling = 0;
      for (let i = 0; i < resolvedIds.length; i++) {
        const si = new Set(pubOrigins.get(resolvedIds[i]).keys());
        for (let j = 0; j < resolvedIds.length; j++) {
          if (i === j) {
            totalCoupling += 1.0;
          } else {
            const sj = new Set(pubOrigins.get(resolvedIds[j]).keys());
            let inter = 0;
            for (const x of si) if (sj.has(x)) inter += 1;
            const uni = si.size + sj.size - inter;
            totalCoupling += uni > 0 ? (inter / uni) * 0.95 : 0;
          }
        }
      }
      kishNeff = (resolvedIds.length * resolvedIds.length) / totalCoupling;
    }

    // Foundation summary rows sorted by study count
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
          sole_collapse_pct: resolvedCount > 0 ? Number(((sole / resolvedCount) * 100).toFixed(1)) : 0,
        };
      })
      .sort((a, b) => b.studies - a.studies || a.foundation_id.localeCompare(b.foundation_id));

    return {
      asOfYear,
      scenario,
      totalStudies: items.length,
      resolvedStudies: resolvedCount,
      unresolvedStudies: unresolvedStudies.size,
      distinctFoundations: originMass.size,
      hillD2: Number(hillD2.toFixed(2)),
      kishStructuralNeff: Number(kishNeff.toFixed(2)),
      contextualTiesHeldSeparate: contextualRels.length,
      activeIntegrityNotices: integrityRels.length,
      suppressedFutureNotices: suppressedFuture.length,
      suppressedFutureList: suppressedFuture,
      foundationRows: fRows,
      activeRels,
      items,
    };
  }

  // Client-side parsers: BibTeX / RIS / GROOVE CSV -> EDX v0.2.0
  async function parseBibliographyToEdx(text, format) {
    const clean = text.trim();
    const items = [];
    const foundations = new Map();
    const relations = [];
    const addFoundation = (fid, ftype, label) => {
      if (!foundations.has(fid)) foundations.set(fid, { foundation_id: fid, foundation_type: ftype, label });
    };

    if (format === "groove_csv") {
      const lines = clean.split(/\r?\n/).filter((l) => l.trim());
      if (lines.length < 2) throw new Error("GROOVE CSV requires a header row and >=1 primary study row.");
      const headers = lines[0].split(",").map((x) => x.trim());
      const reviews = headers.slice(1);
      reviews.forEach((r) => items.push({ evidence_id: r, title: r, pub_year: 2025, study_type: "systematic_review" }));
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
              observed_at: new Date().toISOString().replace(/\.\d{3}Z$/, "Z"),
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
        items.push({ evidence_id: key, title, doi: doiM ? doiM[1].trim() : null, pub_year: yr });
        const blob = blk.toLowerCase();
        const matched = detectFoundationsFromText(blob);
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
            observed_at: new Date().toISOString().replace(/\.\d{3}Z$/, "Z"),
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
              observed_at: new Date().toISOString().replace(/\.\d{3}Z$/, "Z"),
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
        items.push({ evidence_id: eid, title: ti, doi: d ? d.trim() : null, pub_year: yr });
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
            observed_at: new Date().toISOString().replace(/\.\d{3}Z$/, "Z"),
          });
        });
      });
    } else {
      // Raw EDX JSON import (v0.1 or v0.2)
      const parsed = JSON.parse(clean);
      return parsed;
    }

    const bundle = {
      "@context": { prov: "http://www.w3.org/ns/prov#", schema: "https://schema.org/", edx: "https://estcheck.com/ns/edx/v0.2#" },
      $schema: "https://estcheck.com/schemas/edx/v0.2.schema.json",
      edx_version: "0.2.0",
      min_compatible_reader: "0.2.0",
      id: `urn:estcheck:edx:v0.2:workspace_${format}`,
      type: ["prov:Bundle", "edx:EvidenceDependencyBundle"],
      created_at: new Date().toISOString().replace(/\.\d{3}Z$/, "Z"),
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
      relations,
      retractions: [],
      corrections: [],
    };
    const sha = await computeEdxSha256(bundle);
    bundle.integrity = { canonicalization: "edx-jcs-v1", content_sha256: sha, estcheck_ledger_commitment: null };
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

  async function initWorkspace() {
    const root = document.querySelector("[data-estcheck-workspace]");
    if (!root) return;

    let currentBundle = await buildDefaultDemoBundle();
    const removedFoundations = new Set();
    const weakenMap = {};
    let asOfYear = 2026;
    let scenario = "M2_transitive_ancestry";

    const kpiBox = root.querySelector("[data-ws-kpis]");
    const valBox = root.querySelector("[data-ws-validation]");
    const foundTbody = root.querySelector("[data-ws-foundations-tbody]");
    const relTbody = root.querySelector("[data-ws-relations-tbody]");
    const yearSlider = root.querySelector("[data-ws-year-slider]");
    const yearReadout = root.querySelector("[data-ws-year-readout]");
    const scenarioSelect = root.querySelector("[data-ws-scenario]");
    const doiInput = root.querySelector("[data-ws-doi-input]");
    const doiStatus = root.querySelector("[data-ws-doi-status]");
    const pasteArea = root.querySelector("[data-ws-paste-input]");
    const formatSelect = root.querySelector("[data-ws-format-select]");
    const presetSelect = root.querySelector("[data-ws-preset-select]");
    const cmpBox = root.querySelector("[data-ws-compare-result]");
    const cliCode = root.querySelector("[data-ws-cli-cmd]");
    const citeCode = root.querySelector("[data-ws-citation-box]");

    async function render() {
      const vres = await validateEdxClient(currentBundle);
      const metrics = analyzeGraphState(currentBundle, { asOfYear, scenario, removedFoundations, weakenMap });

      // Uncertainty envelope across all 4 scenarios at current asOfYear
      const envVals = ["M1_nominal_names", "M2_transitive_ancestry", "M3_observed_only", "M4_unresolved_clustered"].map(
        (sc) => analyzeGraphState(currentBundle, { asOfYear, scenario: sc, removedFoundations, weakenMap }).hillD2
      );
      const envMin = Math.min(...envVals).toFixed(2);
      const envMax = Math.max(...envVals).toFixed(2);

      kpiBox.innerHTML = `
        <div class="ec-obs-kpi"><span class="ec-obs-kpi-num">${metrics.totalStudies}</span><span class="ec-obs-kpi-label">Apparent Studies (≤ ${asOfYear})</span></div>
        <div class="ec-obs-kpi"><span class="ec-obs-kpi-num">${metrics.hillD2}</span><span class="ec-obs-kpi-label">Hill D2 (${esc(scenario.split("_")[0])}) · [${envMin}, ${envMax}]</span></div>
        <div class="ec-obs-kpi"><span class="ec-obs-kpi-num">${metrics.kishStructuralNeff}</span><span class="ec-obs-kpi-label">Kish Structural N_eff (Not ESS)</span></div>
        <div class="ec-obs-kpi"><span class="ec-obs-kpi-num">${metrics.unresolvedStudies}</span><span class="ec-obs-kpi-label">Unresolved Provenance</span></div>
        <div class="ec-obs-kpi"><span class="ec-obs-kpi-num">${metrics.contextualTiesHeldSeparate}</span><span class="ec-obs-kpi-label">Contextual Ties Separate</span></div>
      `;

      const statusColor = vres.ok ? "var(--accent)" : "var(--danger)";
      valBox.innerHTML = `
        <div style="display:flex;flex-wrap:wrap;gap:10px;align-items:center;padding:10px 14px;border:1px solid ${statusColor};border-radius:var(--radius-md);background:var(--surface);font-family:var(--font-mono);font-size:12px">
          <strong style="color:${statusColor}">${vres.ok ? "VALID EDX v" + esc(vres.edx_version) : "INVALID EDX"}</strong>
          <span>SHA-256 (edx-jcs-v1): <code>${esc((vres.computed_sha256 || "").slice(0, 24))}…</code></span>
          <span>Active integrity notices (≤ ${asOfYear}): <strong>${metrics.activeIntegrityNotices}</strong></span>
          <span>Suppressed post-cutoff notices (&gt; ${asOfYear}): <strong>${metrics.suppressedFutureNotices}</strong></span>
          ${vres.errors.length ? `<div style="width:100%;color:var(--danger)">${vres.errors.map(esc).join(" · ")}</div>` : ""}
        </div>
      `;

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
          return { text: "CONTEXTUAL (NON-SUFFICIENT)", color: "var(--ink-2)" };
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
              <td class="mono" style="font-size:11.5px">${r.valid_from != null ? esc(r.valid_from) : "—"} · ${esc(r.provenance || "")}</td>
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
            <td><span class="al-tag" style="font-size:11px">SUPPRESSED (&gt; ${asOfYear})</span></td>
            <td class="mono" style="font-size:11.5px">valid_from=${esc(r.valid_from)} (hindsight-free)</td>
          </tr>
        `
        )
        .join("");

      relTbody.innerHTML = rowsHtml + suppressedHtml;

      // Update reproducible CLI & permanent citation boxes
      if (cliCode) {
        cliCode.textContent =
          `# Validate exported EDX v0.2.0 bundle independently (Python, Node.js, or Go):\n` +
          `estcheck edx validate workspace_export.edx.json\n` +
          `node packages/edx-js/bin/edx-validate.mjs workspace_export.edx.json\n` +
          `go -C packages/edx-go run ./cmd/edx-validate ../../workspace_export.edx.json\n` +
          `# Assess canonical 7-question independence & ancestry:\n` +
          `estcheck edx assess workspace_export.edx.json`;
      }
      if (citeCode) {
        citeCode.textContent =
          `@software{estcheck_v080_2026,\n` +
          `  title = {EstCheck v0.8.0 (Project THEOREMA): Scientific Evidence Dependency & EDX v0.2.0},\n` +
          `  author = {{DWS Offshore Fund}},\n` +
          `  year = {2026},\n` +
          `  version = {0.8.0},\n` +
          `  license = {Apache-2.0},\n` +
          `  url = {https://estcheck.com/workspace},\n` +
          `  note = {Bundle SHA-256: ${(vres.computed_sha256 || "").slice(0, 16)}...}\n` +
          `}`;
      }

      // Bind remove & weaken listeners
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

    // Event bindings
    if (yearSlider) {
      yearSlider.addEventListener("input", () => {
        asOfYear = Number(yearSlider.value);
        if (yearReadout) yearReadout.textContent = String(asOfYear);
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
        asOfYear = 2026;
        if (yearSlider) yearSlider.value = "2026";
        if (yearReadout) yearReadout.textContent = "2026";
        render();
      });
    }

    // Live DOI lookup (client-side CORS to public Crossref API -> append directly into workspace EDX graph)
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
          const yr = (msg.issued && msg.issued["date-parts"] && msg.issued["date-parts"][0][0]) || 2025;
          const eid = `doi:${raw.toLowerCase()}`;
          if (!currentBundle.evidence_items.some((e) => e.evidence_id === eid)) {
            currentBundle.evidence_items.push({ evidence_id: eid, title, doi: raw.toLowerCase(), pub_year: yr });
          }
          // Check Crossref funders (contextual non-sufficient!)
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
              observed_at: new Date().toISOString().replace(/\.\d{3}Z$/, "Z"),
            });
          });
          // Check Crossref updated-by notices
          (msg["updated-by"] || []).forEach((upd) => {
            const ut = String(upd.type || "").toLowerCase();
            const uyr = (upd.updated && upd.updated["date-parts"] && upd.updated["date-parts"][0][0]) || yr;
            if (ut.includes("retract") || ut.includes("correct") || ut.includes("concern")) {
              const nfid = `notice:${raw.toLowerCase()}`;
              if (!currentBundle.foundations.some((f) => f.foundation_id === nfid)) {
                currentBundle.foundations.push({ foundation_id: nfid, foundation_type: "primary_study", label: `Crossref ${upd.type} (${uyr})` });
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
                observed_at: new Date().toISOString().replace(/\.\d{3}Z$/, "Z"),
              });
            }
          });
          // Lexical cohort/benchmark detection on title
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
              observed_at: new Date().toISOString().replace(/\.\d{3}Z$/, "Z"),
            });
          });
          currentBundle.integrity.content_sha256 = await computeEdxSha256(currentBundle);
          doiStatus.textContent = `Loaded live Crossref record (${yr}): "${title.slice(0, 90)}"`;
          render();
        } catch (err) {
          doiStatus.textContent = `Live Crossref lookup failed (${err.message}).`;
        }
      });
    }

    // Preset loader
    const presetBtn = root.querySelector("[data-ws-load-preset]");
    if (presetBtn && presetSelect) {
      presetBtn.addEventListener("click", async () => {
        const val = presetSelect.value;
        removedFoundations.clear();
        for (const k of Object.keys(weakenMap)) delete weakenMap[k];
        if (val === "demo_v02") {
          currentBundle = await buildDefaultDemoBundle();
        } else {
          const resp = await fetch(val);
          currentBundle = await resp.json();
        }
        render();
      });
    }

    // Bibliography / GROOVE / EDX paste ingestion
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

    // v0.1 -> v0.2 Migration button
    const migBtn = root.querySelector("[data-ws-migrate-btn]");
    if (migBtn) {
      migBtn.addEventListener("click", async () => {
        currentBundle = await migrateV01ToV02Client(currentBundle);
        render();
      });
    }

    // Export EDX v0.2.0 download button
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

    // Two-Collection Comparison
    const cmpBtn = root.querySelector("[data-ws-compare-btn]");
    if (cmpBtn && cmpBox) {
      cmpBtn.addEventListener("click", () => {
        const aRaw = (root.querySelector("[data-ws-col-a]").value || "").split(/[\n,]+/).map((s) => s.trim()).filter(Boolean);
        const bRaw = (root.querySelector("[data-ws-col-b]").value || "").split(/[\n,]+/).map((s) => s.trim()).filter(Boolean);
        const aRoots = new Set(aRaw.flatMap(resolveRootAncestors));
        const bRoots = new Set(bRaw.flatMap(resolveRootAncestors));
        const shared = Array.from(aRoots).filter((x) => bRoots.has(x));
        const union = new Set([...aRoots, ...bRoots]);
        const jaccard = union.size ? (shared.length / union.size) : 0;
        const additivity = (aRoots.size + bRoots.size) ? (union.size / (aRoots.size + bRoots.size)) : 1;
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
