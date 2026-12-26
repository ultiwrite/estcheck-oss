# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Transitive Dataset Ancestry & AI Benchmark Inheritance DAGs (Campaigns V & X).

Distinguishes nominal benchmark-name diversity from underlying evaluation-infrastructure
and dataset-ancestry diversity. Every lineage edge is grounded in publicly documented
benchmark/dataset derivation papers (e.g., SWE-bench-Verified/Lite -> SWE-bench;
MMLU-Pro/MMLU-Redux -> MMLU; EvalPlus/HumanEval+ -> HumanEval; ImageNet-A/R/V2/C ->
ImageNet; GSM-Symbolic/GSM-Plus -> GSM8K; AlpacaEval/Arena-Hard/MT-Bench -> Chatbot/GPT-4
judge evaluation infrastructure; UKB subcohorts / FinnGen GWAS -> parent biobanks).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class AncestryEdge:
    child_id: str
    parent_id: str
    inheritance_kind: str  # subset_filter | augmented_reannotation | harness_wrapper | shared_eval_pool | summary_derivative
    citation_note: str


# Publicly documented AI benchmark & evaluation-infrastructure inheritance DAG
BENCHMARK_ANCESTRY_DAG: tuple[AncestryEdge, ...] = (
    # SWE-bench family (all derived from GitHub Python PRs / SWE-bench harness)
    AncestryEdge("benchmark:swe_bench_lite", "benchmark:swe_bench", "subset_filter", "Jimenez et al. (2024) 300-task subset"),
    AncestryEdge("benchmark:swe_bench_verified", "benchmark:swe_bench", "subset_filter", "OpenAI/Princeton human-filtered 500-task subset"),
    AncestryEdge("benchmark:swe_bench_multimodal", "benchmark:swe_bench", "harness_wrapper", "Yang et al. (2024) SWE-bench execution harness lineage"),
    # Code generation family (HumanEval / EvalPlus / MBPP+)
    AncestryEdge("benchmark:humaneval_plus", "benchmark:humaneval", "augmented_reannotation", "Liu et al. (2023) EvalPlus 80x test expansion on HumanEval"),
    AncestryEdge("benchmark:evalplus", "benchmark:humaneval", "harness_wrapper", "EvalPlus wraps HumanEval + MBPP"),
    AncestryEdge("benchmark:mbpp_plus", "benchmark:mbpp", "augmented_reannotation", "Liu et al. (2023) EvalPlus test expansion on MBPP"),
    # MMLU family
    AncestryEdge("benchmark:mmlu_pro", "benchmark:mmlu", "augmented_reannotation", "Wang et al. (2024) 10-choice augmentation of MMLU + TheoremQA/SciBench"),
    AncestryEdge("benchmark:mmlu_redux", "benchmark:mmlu", "subset_filter", "Gema et al. (2024) error-audited subset of MMLU"),
    AncestryEdge("benchmark:cmmlu", "benchmark:mmlu", "harness_wrapper", "Chinese adaptation of MMLU exam format"),
    # Math reasoning family (GSM8K & MATH)
    AncestryEdge("benchmark:gsm_symbolic", "benchmark:gsm8k", "augmented_reannotation", "Mirzadeh et al. (2024) symbolic template variants of GSM8K"),
    AncestryEdge("benchmark:gsm_plus", "benchmark:gsm8k", "augmented_reannotation", "Li et al. (2024) adversarial perturbation suite of GSM8K"),
    AncestryEdge("benchmark:math500", "benchmark:math", "subset_filter", "Lightman et al. (2023) 500-problem subset of Hendrycks MATH"),
    # LLM-as-a-Judge / pairwise preference family (LMSYS / GPT-4 judge ecosystem)
    AncestryEdge("benchmark:arena_hard", "benchmark:chatbot_arena", "subset_filter", "Li et al. (2024) 500-prompt cluster from Chatbot Arena logs"),
    AncestryEdge("benchmark:mt_bench", "benchmark:chatbot_arena", "shared_eval_pool", "Zheng et al. (2023) LMSYS MT-Bench + Chatbot Arena joint judge protocol"),
    AncestryEdge("benchmark:alpacaeval2", "benchmark:alpacaeval", "augmented_reannotation", "Dubois et al. (2024) length-controlled re-scoring of AlpacaEval"),
    AncestryEdge("benchmark:wildbench", "benchmark:chatbot_arena", "shared_eval_pool", "WildChat/Arena-style real-user prompt LLM-judge protocol"),
    # Vision ImageNet distribution-shift family
    AncestryEdge("benchmark:imagenet_v2", "benchmark:imagenet", "augmented_reannotation", "Recht et al. (2019) ImageNet replication test set"),
    AncestryEdge("benchmark:imagenet_a", "benchmark:imagenet", "subset_filter", "Hendrycks et al. (2021) ImageNet-class adversarial natural images"),
    AncestryEdge("benchmark:imagenet_r", "benchmark:imagenet", "augmented_reannotation", "Hendrycks et al. (2021) ImageNet-200 artistic renditions"),
    AncestryEdge("benchmark:imagenet_c", "benchmark:imagenet", "augmented_reannotation", "Hendrycks & Dietterich (2019) corrupted ImageNet validation images"),
    AncestryEdge("benchmark:imagenet_sketch", "benchmark:imagenet", "augmented_reannotation", "Wang et al. (2019) ImageNet-class sketch renderings"),
    # Web/OS agent family
    AncestryEdge("benchmark:visualwebarena", "benchmark:webarena", "augmented_reannotation", "Koh et al. (2024) multimodal extension of WebArena"),
    AncestryEdge("benchmark:workarena", "benchmark:webarena", "harness_wrapper", "BrowserGym/WebArena agent evaluation lineage"),
)

# Publicly documented biomedical & clinical dataset ancestry DAG
DATASET_ANCESTRY_DAG: tuple[AncestryEdge, ...] = (
    AncestryEdge("cohort:ukb_imaging", "cohort:uk_biobank", "subset_filter", "UK Biobank 100k imaging sub-cohort"),
    AncestryEdge("cohort:ukb_wes", "cohort:uk_biobank", "subset_filter", "UK Biobank whole-exome sequencing subset"),
    AncestryEdge("cohort:ukb_ppp", "cohort:uk_biobank", "subset_filter", "UK Biobank Pharma Proteomics Project"),
    AncestryEdge("iv:neale_lab_ukb", "cohort:uk_biobank", "summary_derivative", "Neale Lab GWAS summary statistics derived from UK Biobank"),
    AncestryEdge("iv:ieu_opengwas_ukb", "cohort:uk_biobank", "summary_derivative", "IEU OpenGWAS ukb-a / ukb-b summary statistics derived from UK Biobank"),
    AncestryEdge("cohort:mimic_iv_ed", "cohort:mimic_iv", "subset_filter", "MIMIC-IV Emergency Department module"),
    AncestryEdge("cohort:mimic_cxr", "cohort:mimic_iv", "shared_eval_pool", "BIDMC chest radiograph subset linked to MIMIC-IV patient cohort"),
    AncestryEdge("cohort:tcga_pancan", "cohort:tcga", "summary_derivative", "TCGA Pan-Cancer Atlas harmonized release"),
    AncestryEdge("cohort:nhanes_continuous", "cohort:nhanes", "subset_filter", "Continuous NHANES 1999-2023 survey cycles"),
)


def _build_parent_map(extra_edges: tuple[AncestryEdge, ...] = ()) -> dict[str, list[AncestryEdge]]:
    pmap: dict[str, list[AncestryEdge]] = {}
    for e in (*BENCHMARK_ANCESTRY_DAG, *DATASET_ANCESTRY_DAG, *extra_edges):
        pmap.setdefault(e.child_id, []).append(e)
    return pmap


def resolve_root_ancestors(origin_id: str, *, extra_edges: tuple[AncestryEdge, ...] = ()) -> list[str]:
    """Transitively resolve an origin/benchmark ID to its root ancestor(s) (cycle-safe)."""
    pmap = _build_parent_map(extra_edges)
    roots: set[str] = set()
    visited: set[str] = set()
    stack = [origin_id]
    while stack:
        cur = stack.pop()
        if cur in visited:
            continue
        visited.add(cur)
        parents = pmap.get(cur)
        if not parents:
            roots.add(cur)
        else:
            for e in parents:
                stack.append(e.parent_id)
    return sorted(roots)


def collapse_origins_to_root_ancestors(
    pub_origins: dict[str, set[str]],
    *,
    extra_edges: tuple[AncestryEdge, ...] = (),
) -> dict[str, set[str]]:
    """Map every publication's nominal origin set onto its transitive root ancestor set."""
    collapsed: dict[str, set[str]] = {}
    for pid, origins in pub_origins.items():
        roots: set[str] = set()
        for oid in origins:
            roots.update(resolve_root_ancestors(oid, extra_edges=extra_edges))
        collapsed[pid] = roots
    return collapsed


def evaluate_ancestry_compression(
    pub_origins: dict[str, set[str]],
    *,
    extra_edges: tuple[AncestryEdge, ...] = (),
) -> dict[str, Any]:
    """Compare nominal origin diversity (D2, S, Top-1 collapse) vs. transitive root-ancestor diversity."""
    from estcheck.aletheia.episteme.metrics import (
        compute_effective_evidence_origin_diversity,
        compute_spof_and_counterfactual_resilience,
    )

    nom_div = compute_effective_evidence_origin_diversity(pub_origins, n_bootstrap=0)
    nom_spof = compute_spof_and_counterfactual_resilience(pub_origins)

    collapsed = collapse_origins_to_root_ancestors(pub_origins, extra_edges=extra_edges)
    anc_div = compute_effective_evidence_origin_diversity(collapsed, n_bootstrap=0)
    anc_spof = compute_spof_and_counterfactual_resilience(collapsed)

    nom_d2 = float(nom_div["effective_origin_diversity_D2"])
    anc_d2 = float(anc_div["effective_origin_diversity_D2"])
    shrink_pct = ((nom_d2 - anc_d2) / nom_d2 * 100.0) if nom_d2 > 0 else 0.0

    # Identify which child origins actually collapsed into shared ancestors
    pmap = _build_parent_map(extra_edges)
    all_nom = {o for s in pub_origins.values() for o in s}
    collapsed_children = [
        {"child_id": o, "root_ancestors": resolve_root_ancestors(o, extra_edges=extra_edges)}
        for o in sorted(all_nom)
        if o in pmap
    ]

    return {
        "resolved_publications": nom_div["publications_with_resolved_origin"],
        "nominal_richness_S": nom_div["raw_origin_richness_S"],
        "ancestor_richness_S": anc_div["raw_origin_richness_S"],
        "nominal_hill_D2": nom_d2,
        "ancestor_hill_D2": anc_d2,
        "ancestry_d2_compression_pct": round(shrink_pct, 2),
        "nominal_top1_collapse": nom_spof["spof_origins"][0]["sole_origin_collapse_fraction"] if nom_spof.get("spof_origins") else 0.0,
        "ancestor_top1_collapse": anc_spof["spof_origins"][0]["sole_origin_collapse_fraction"] if anc_spof.get("spof_origins") else 0.0,
        "nominal_top1_affected": nom_spof["spof_origins"][0]["affected_fraction"] if nom_spof.get("spof_origins") else 0.0,
        "ancestor_top1_affected": anc_spof["spof_origins"][0]["affected_fraction"] if anc_spof.get("spof_origins") else 0.0,
        "top_root_ancestors": anc_div["top_origins"][:6],
        "collapsed_child_origins": collapsed_children,
    }
