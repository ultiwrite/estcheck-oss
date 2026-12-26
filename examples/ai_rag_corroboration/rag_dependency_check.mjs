#!/usr/bin/env node
// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 DWS Offshore Fund
// EstCheck §8 AI Evidence-Dependency Layer — Zero-Dependency Node.js RAG Corroboration Gate
// Builds an EDX v0.3.0 bundle from RAG-retrieved citations, detects shared root ancestry,
// computes guaranteed-PSD Kish N_eff + Manski [L, U] bounds, and validates with @estcheck/edx.

import { computeEdxContentSha256, validateEdxJsonString } from "../../packages/edx-js/src/index.mjs";

const ANCESTRY = {
  "benchmark:swe_bench_lite": "benchmark:swe_bench",
  "benchmark:swe_bench_verified": "benchmark:swe_bench",
  "benchmark:swe_bench_multimodal": "benchmark:swe_bench",
  "cohort:ukb_imaging": "cohort:uk_biobank",
  "iv:ieu_opengwas_ukb": "cohort:uk_biobank",
};

function resolveRoot(id) {
  let cur = id;
  const seen = new Set();
  while (ANCESTRY[cur] && !seen.has(cur)) {
    seen.add(cur);
    cur = ANCESTRY[cur];
  }
  return cur;
}

function psdGramKish(studyOriginSets) {
  const n = studyOriginSets.length;
  if (n === 0) return 0;
  const origins = Array.from(new Set(studyOriginSets.flatMap((s) => Array.from(s))));
  const scale = Math.sqrt(0.95);
  const vecs = studyOriginSets.map((s) => {
    const inv = s.size > 0 ? scale / Math.sqrt(s.size) : 0;
    return origins.map((o) => (s.has(o) ? inv : 0));
  });
  let totalR = 0;
  for (let i = 0; i < n; i++) {
    totalR += 1.0;
    for (let j = i + 1; j < n; j++) {
      let dot = 0;
      for (let c = 0; c < origins.length; c++) dot += vecs[i][c] * vecs[j][c];
      totalR += 2.0 * Math.max(0, Math.min(0.9999, dot));
    }
  }
  return Number(((n * n) / totalR).toFixed(4));
}

const retrieved = [
  { id: "rag_1", title: "Agent A (SWE-bench-Lite)", year: 2024, origin: "benchmark:swe_bench_lite", funder: "funder:nsf_01" },
  { id: "rag_2", title: "Agent B (SWE-bench-Verified)", year: 2025, origin: "benchmark:swe_bench_verified", funder: "funder:nsf_01" },
  { id: "rag_3", title: "Agent C (SWE-bench-Multimodal)", year: 2025, origin: "benchmark:swe_bench_multimodal", funder: null },
  { id: "rag_4", title: "Science Eval D (GPQA)", year: 2025, origin: "benchmark:gpqa", funder: "funder:nsf_01" },
  { id: "rag_5", title: "Redacted Proprietary Eval E", year: 2026, origin: null, funder: null },
];

const resolvedSets = [];
let unresolvedCount = 0;
const foundations = new Map();
const ancestryEdges = [];
const relations = [];
const nowIso = "2026-12-26T04:30:00Z";

for (const d of retrieved) {
  if (!d.origin) {
    unresolvedCount += 1;
    const ufid = `unresolved:${d.id}`;
    foundations.set(ufid, { foundation_id: ufid, foundation_type: "dataset", label: "Unresolved provenance" });
    relations.push({
      relation_id: `rel:${relations.length + 1}`,
      source_id: d.id,
      target_id: ufid,
      relation_type: "SHARED_DATASET",
      epistemic_category: "primary_epistemic",
      epistemic_status: "UNRESOLVED",
      dependency_strength: 0.5,
      uncertainty: 1.0,
      provenance: "rag_opaque_abstract",
      valid_from: d.year,
      observed_at: nowIso,
    });
  } else {
    const root = resolveRoot(d.origin);
    resolvedSets.push(new Set([root]));
    foundations.set(d.origin, { foundation_id: d.origin, foundation_type: "benchmark_suite", label: d.origin });
    foundations.set(root, { foundation_id: root, foundation_type: "benchmark_suite", label: root });
    if (root !== d.origin && !ancestryEdges.some((e) => e.child_foundation_id === d.origin)) {
      ancestryEdges.push({
        edge_id: `anc:${ancestryEdges.length + 1}`,
        child_foundation_id: d.origin,
        parent_foundation_id: root,
        derivation_kind: "item_subset",
        overlap_weight: 1.0,
      });
    }
    relations.push({
      relation_id: `rel:${relations.length + 1}`,
      source_id: d.id,
      target_id: root,
      relation_type: "REUSED_BENCHMARK",
      epistemic_category: "primary_epistemic",
      epistemic_status: "OBSERVED",
      dependency_strength: 1.0,
      uncertainty: 0.05,
      provenance: `rag_origin:${d.origin}`,
      valid_from: d.year,
      observed_at: nowIso,
    });
  }
  if (d.funder) {
    foundations.set(d.funder, { foundation_id: d.funder, foundation_type: "funder_program", label: d.funder });
    relations.push({
      relation_id: `rel:${relations.length + 1}`,
      source_id: d.id,
      target_id: d.funder,
      relation_type: "SHARED_FUNDING",
      epistemic_category: "contextual_non_sufficient",
      epistemic_status: "OBSERVED",
      dependency_strength: 1.0,
      uncertainty: 0.0,
      provenance: "rag_funder_metadata",
      valid_from: d.year,
      observed_at: nowIso,
    });
  }
}

const kishResolved = psdGramKish(resolvedSets);
const worstSets = [...resolvedSets, ...Array.from({ length: unresolvedCount }, () => new Set(["benchmark:swe_bench"]))];
const bestSets = [...resolvedSets, ...Array.from({ length: unresolvedCount }, (_, i) => new Set([`unique_unresolved:${i}`]))];
const manskiInterval = [psdGramKish(worstSets), psdGramKish(bestSets)];

const bundle = {
  "@context": { prov: "http://www.w3.org/ns/prov#", schema: "https://schema.org/", edx: "https://estcheck.com/ns/edx/v0.3#" },
  $schema: "https://estcheck.com/schemas/edx/v0.3.schema.json",
  edx_version: "0.3.0",
  min_compatible_reader: "0.3.0",
  id: "urn:estcheck:edx:v0.3:ai_rag_js_example",
  type: ["prov:Bundle", "edx:EvidenceDependencyBundle"],
  created_at: nowIso,
  license: "Apache-2.0",
  graph_completeness: "partial_snapshot",
  epistemic_tier: "EXPLORATORY",
  claim_context: "Node.js RAG corroboration audit demonstrating transitive SWE-bench collapse & Manski bounds",
  epistemic_contract: {
    is_universal_truth_score: false,
    is_misconduct_determination: false,
    dependency_equated_with_invalidity: false,
    contextual_ties_non_sufficient: true,
  },
  evidence_items: retrieved.map((d) => ({ evidence_id: d.id, title: d.title, pub_year: d.year })),
  foundations: Array.from(foundations.values()),
  ancestry_edges: ancestryEdges,
  relations,
  withdrawals: [],
  missingness_bounds: {
    unresolved_evidence_count: unresolvedCount,
    unobserved_edge_rate_upper: Number((unresolvedCount / retrieved.length).toFixed(4)),
    mnar_delta: 0.5,
    effective_diversity_interval: manskiInterval,
  },
};

bundle.integrity = {
  canonicalization: "rfc8785-jcs",
  content_sha256: await computeEdxContentSha256(bundle),
  estcheck_ledger_commitment: null,
};

const rawText = JSON.stringify(bundle, null, 2) + "\n";
const check = await validateEdxJsonString(rawText);
if (!check.ok) {
  console.error("EDX validation failed:", check.errors);
  process.exit(1);
}

console.log(
  JSON.stringify(
    {
      runtime: "node-esm-zero-deps",
      apparent_retrieved_papers: retrieved.length,
      resolved_papers: resolvedSets.length,
      unresolved_opaque_papers: unresolvedCount,
      psd_kish_effective_independent_resolved: kishResolved,
      manski_partial_identification_interval: manskiInterval,
      edx_v03_valid: check.ok,
      edx_v03_sha256: check.computed_sha256,
    },
    null,
    2
  )
);
