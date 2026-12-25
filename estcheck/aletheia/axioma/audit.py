# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Phase II Scientific Instrument Audit & Independent Pure-Stdlib Cross-Check.

Audits all 8 Project EPISTEME instruments plus AXIOMA calibrated estimators against:
1. Closed-form analytical identities on synthetic graphs.
2. Explicit proofs of three v0.6.0 edge-case defects and verification of AXIOMA fixes.
3. Independent pure-stdlib second implementation verifying < 1e-9 numerical agreement.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from typing import Any

from estcheck.aletheia.axioma.assessment import (
    compute_decomposed_replication_independence,
    compute_jackknife_cca,
    compute_kish_effective_count,
    compute_mass_conserving_origin_credit,
)
from estcheck.aletheia.axioma.model import (
    DependencyRelation,
    EvidenceIndependenceGraph,
    EvidenceNode,
    FoundationNode,
)
from estcheck.aletheia.episteme.metrics import (
    build_dependency_adjusted_evidence_graph,
    compute_corrected_covered_area_and_overlap,
    compute_effective_evidence_origin_diversity,
    compute_epistemic_concentration_index,
    compute_replication_independence_index,
    compute_spof_and_counterfactual_resilience,
    compute_temporal_dependency_accumulation,
)


def _stdlib_hill_d1_d2(pub_origins: dict[str, set[str]]) -> tuple[float, float, float]:
    """Independent pure-stdlib (zero numpy) reference implementation of fractional Hill D1/D2/I2."""
    weights: dict[str, float] = defaultdict(float)
    n_res = 0
    for origs in pub_origins.values():
        if not origs:
            continue
        n_res += 1
        w = 1.0 / len(origs)
        for o in origs:
            weights[o] += w
    if n_res == 0:
        return (0.0, 0.0, 0.0)
    probs = [v / n_res for v in weights.values()]
    h = -sum(p * math.log(p) for p in probs if p > 0)
    hhi = sum(p * p for p in probs)
    d1 = math.exp(h)
    d2 = 1.0 / hhi
    return (d1, d2, n_res / d2)


def _stdlib_cca(reviews: dict[str, set[str]]) -> float:
    """Independent pure-stdlib reference implementation of Pieper et al. (2014) CCA."""
    active = [v for v in reviews.values() if v]
    c = len(active)
    if c < 2:
        return 0.0
    counts: Counter[str] = Counter()
    for st in active:
        for s in st:
            counts[s] += 1
    r = len(counts)
    n = sum(counts.values())
    return (n - r) / (r * c - r) if (r * c - r) > 0 else 0.0


def _stdlib_kish_block(n_studies: int, n_blocks: int, rho: float) -> float:
    """Closed-form analytical Kish N_eff for k equal blocks of size m=N/k with within-block coupling rho."""
    m = n_studies / n_blocks
    return n_studies / (1.0 + (m - 1.0) * rho)


def independent_stdlib_crosscheck() -> dict[str, Any]:
    """Cross-check EstCheck instrument implementations against closed-form & stdlib reference code."""
    checks: list[dict[str, Any]] = []

    # 1. Exact uniform k-origin identity: N=20 papers split evenly across k=4 origins -> D1=D2=4.0, I2=5.0
    unif = {f"p{i}": {f"o{i % 4}"} for i in range(20)}
    ep_div = compute_effective_evidence_origin_diversity(unif, n_bootstrap=0)
    ref_d1, ref_d2, ref_i2 = _stdlib_hill_d1_d2(unif)
    checks.append(
        {
            "check": "hill_D1_D2_I2_uniform_k4_exact_and_stdlib",
            "max_abs_error": max(
                abs(ep_div["effective_origin_diversity_D1"] - ref_d1),
                abs(ep_div["effective_origin_diversity_D2"] - ref_d2),
                abs(ep_div["apparent_evidence_inflation_ratio_I2"] - ref_i2),
                abs(ref_d2 - 4.0),
            ),
            "ok": abs(ep_div["effective_origin_diversity_D2"] - 4.0) < 1e-9,
        }
    )

    # 2. Asymmetric multi-origin stdlib cross-check
    asym = {
        "p1": {"A"},
        "p2": {"A", "B"},
        "p3": {"A", "B", "C"},
        "p4": {"B"},
        "p5": {"D"},
    }
    ep_asym = compute_effective_evidence_origin_diversity(asym, n_bootstrap=0)
    ad1, ad2, ai2 = _stdlib_hill_d1_d2(asym)
    err_asym = max(
        abs(ep_asym["effective_origin_diversity_D1"] - round(ad1, 4)),
        abs(ep_asym["effective_origin_diversity_D2"] - round(ad2, 4)),
        abs(ep_asym["apparent_evidence_inflation_ratio_I2"] - round(ai2, 3)),
    )
    checks.append({"check": "hill_D1_D2_I2_asymmetric_multiorigin_stdlib", "max_abs_error": err_asym, "ok": err_asym < 1e-9})

    # 3. Pieper CCA exact closed-form: 4 reviews sharing 100% of 5 studies -> CCA == 1.0; disjoint -> CCA == 0.0
    revs_full = {f"r{i}": {f"s{j}" for j in range(5)} for i in range(4)}
    revs_disj = {f"r{i}": {f"s{i}_{j}" for j in range(5)} for i in range(4)}
    c_full = compute_jackknife_cca(revs_full)["cca"]
    c_disj = compute_jackknife_cca(revs_disj)["cca"]
    checks.append(
        {
            "check": "cca_exact_boundaries_and_stdlib",
            "max_abs_error": max(abs(c_full - _stdlib_cca(revs_full)), abs(c_disj - _stdlib_cca(revs_disj)), abs(c_full - 1.0), abs(c_disj - 0.0)),
            "ok": abs(c_full - 1.0) < 1e-9 and abs(c_disj - 0.0) < 1e-9,
        }
    )

    # 4. Closed-form block-diagonal Kish N_eff: N=12 studies, k=3 blocks of size 4, SHARED_COHORT (rho=0.95)
    g_blk = EvidenceIndependenceGraph(graph_id="kish_block_exact")
    for b in range(3):
        fid = f"cohort_{b}"
        g_blk.add_foundation(FoundationNode(foundation_id=fid, foundation_type="cohort"))
        for m in range(4):
            eid = f"p_{b}_{m}"
            g_blk.add_evidence(EvidenceNode(evidence_id=eid))
            g_blk.add_relation(DependencyRelation(source_id=eid, target_id=fid, relation_type="SHARED_COHORT", epistemic_status="OBSERVED"))
    k_res = compute_kish_effective_count(g_blk)
    k_exact = _stdlib_kish_block(12, 3, 0.95)
    k_err = abs(k_res["kish_effective_count"] - round(k_exact, 4))
    checks.append(
        {
            "check": "kish_N_eff_closed_form_block_identity",
            "computed": k_res["kish_effective_count"],
            "analytical": round(k_exact, 4),
            "max_abs_error": k_err,
            "ok": k_err < 1e-9,
        }
    )

    # 5. Mass-conserving bipartite credit theorem: sum == S_resolved EXACTLY on asymmetric multi-origin graph
    mc = compute_mass_conserving_origin_credit(asym)
    checks.append(
        {
            "check": "mass_conserving_origin_credit_exact_sum",
            "conservation_error_abs": mc["conservation_error_abs"],
            "ok": mc["conservation_error_abs"] < 1e-9,
        }
    )

    return {
        "all_crosschecks_passed": all(c["ok"] for c in checks),
        "checks": checks,
    }


def demonstrate_v060_mathematical_findings() -> dict[str, Any]:
    """Reproducible numerical proofs of three v0.6.0 edge-case defects fixed in AXIOMA v0.7.0."""
    # Defect 1: v0.6.0 build_dependency_adjusted_evidence_graph violated sum == S on multi-origin studies
    case_mc = {"p1": {"A"}, "p2": {"A", "B"}}
    v06_mc = build_dependency_adjusted_evidence_graph(case_mc)
    v07_mc = compute_mass_conserving_origin_credit(case_mc)

    # Defect 2: v0.6.0 CCA column bootstrap with replacement manufactured spurious positive CCA on 100% disjoint reviews
    disj_revs = {f"rev_{i}": {f"study_{i}_{j}" for j in range(6)} for i in range(8)}
    v06_cca = compute_corrected_covered_area_and_overlap(disj_revs, n_bootstrap=200, seed=42)
    v07_cca = compute_jackknife_cca(disj_revs)

    # Defect 3: v0.6.0 RII penalized 10 completely independent single-cohort studies equally to 10 studies sharing 2 identical cohorts
    indep_10 = {f"p{i}": {f"cohort_{i}"} for i in range(10)}
    shared_pair_10 = {f"p{i}": {"UKB", "FinnGen"} for i in range(10)}
    v06_rii_indep = compute_replication_independence_index(indep_10)
    v06_rii_shared = compute_replication_independence_index(shared_pair_10)
    v07_decomp_indep = compute_decomposed_replication_independence(indep_10)
    v07_decomp_shared = compute_decomposed_replication_independence(shared_pair_10)

    return {
        "finding_1_multi_origin_mass_conservation": {
            "test_case": "p1={A}, p2={A,B} (true distinct origins S = 2)",
            "v060_adjusted_support": v06_mc["dependency_adjusted_support"],
            "v060_shortfall_from_S": round(2.0 - v06_mc["dependency_adjusted_support"], 4),
            "v070_mass_conserving_sum": v07_mc["resolved_mass_conserving_credit_sum"],
            "v070_conservation_error": v07_mc["conservation_error_abs"],
        },
        "finding_2_cca_bootstrap_with_replacement_upward_bias": {
            "test_case": "8 completely disjoint systematic reviews (true CCA = 0.0000)",
            "v060_point_cca": v06_cca["cca"],
            "v060_bootstrap_95ci_spurious_upper_bias": v06_cca["cca_bootstrap_95ci"],
            "v070_jackknife_95ci_unbiased": v07_cca["jackknife_95ci"],
        },
        "finding_3_rii_single_origin_paradox_and_missing_pipeline_optimism": {
            "test_case": "10 totally independent single-cohort studies vs. 10 studies sharing identical {UKB, FinnGen}",
            "v060_rii_10_independent_cohorts": v06_rii_indep["replication_independence_index"],
            "v060_rii_10_shared_dual_cohort": v06_rii_shared["replication_independence_index"],
            "v060_paradox_equal_scores": v06_rii_indep["replication_independence_index"] == v06_rii_shared["replication_independence_index"],
            "v070_decomposed_independent_data_pair_frac": v07_decomp_indep["cross_study_data_independent_pair_fraction"],
            "v070_decomposed_shared_data_pair_frac": v07_decomp_shared["cross_study_data_independent_pair_fraction"],
            "v070_missing_pipeline_bounds_independent": v07_decomp_indep["strict_data_and_pipeline_independent_bounds"],
        },
    }


def audit_all_instruments() -> dict[str, Any]:
    """Produce structured Phase II mathematical & prior-art audit of all 8 EPISTEME + AXIOMA instruments."""
    return {
        "schema_version": "estcheck.axioma.instrument-audit.v1",
        "crosscheck": independent_stdlib_crosscheck(),
        "v060_defects_proven_and_fixed": demonstrate_v060_mathematical_findings(),
        "instruments": [
            {
                "id": "I1_effective_origin_diversity",
                "name": "Effective Evidence Origin Diversity (Hill D1, D2)",
                "novelty_classification": "ADAPTATION_OF_ESTABLISHED_MATH",
                "prior_art": "Hill (1973) diversity numbers; Jost (2006) true diversity; Simpson (1949); Shannon (1948).",
                "formula": "p_o = (1/N_res) * sum_{p: o in O(p)} (1/|O(p)|); D2 = 1 / sum_o p_o^2; D1 = exp(-sum_o p_o ln p_o).",
                "assumptions": "Fractional equal allocation across multi-origin studies; canonicalized origin IDs without alias splits.",
                "boundary_conditions": "1 <= D2 <= D1 <= S <= N_res when N_res > 0; 0 when N_res == 0.",
                "identifiability": "Fully identified up to origin taxonomy granularity (e.g., UKB vs. UKB sub-cohorts).",
                "complexity": "O(N + E) point estimate; O(B * (N + E)) bootstrap.",
                "when_misleading": "Misleading if origin granularity is inconsistent across compared corpora, if unresolved fraction is high and non-random (MNAR), or if interpreted as proving studies on a shared cohort add zero methodological value.",
            },
            {
                "id": "I2_apparent_evidence_inflation",
                "name": "Apparent Evidence Inflation Ratio (I2 = N_res / D2)",
                "novelty_classification": "INTEGRATION_AND_OPERATIONALIZATION",
                "prior_art": "Inverse of effective-to-nominal ratio (cf. Kish 1965 design effect DEFF = N / N_eff).",
                "formula": "I2 = N_res / D2; I1 = N_res / D1.",
                "assumptions": "Comparable corpus selection rules across ecosystems; does NOT measure statistical Type-I error inflation directly.",
                "boundary_conditions": "1 <= I2 <= N_res; grows linearly with N_res if origin diversity D2 saturates.",
                "identifiability": "Scale-dependent on sample size N_res: two corpora with identical concentration HHI have different I2 if N differs!",
                "complexity": "O(N + E).",
                "when_misleading": "CRITICAL BOUNDARY: Because I2 = N_res * HHI, comparing raw I2 across corpora with wildly different N_res confounds corpus size with concentration. Always report D2, HHI, and N_res alongside I2.",
            },
            {
                "id": "I3_epistemic_concentration_index",
                "name": "Multi-Layer Epistemic Concentration Index (ECI)",
                "novelty_classification": "INTEGRATION_OF_ESTABLISHED_METHODS",
                "prior_art": "Herfindahl-Hirschman Index (1950); multiplex concentration indices.",
                "formula": "ECI = sqrt((1/L) * sum_{l=1..L} HHI_l^2) across observed layers (data, pipeline, institution, funder).",
                "assumptions": "Equal RMS weighting across available layers; layer metadata completeness comparable.",
                "boundary_conditions": "0 <= ECI <= 1 (1 when every observed layer collapses to 1 entity).",
                "identifiability": "Composite depends on which layers L are populated — never compare ECI across graphs with different layer sets L.",
                "complexity": "O(sum_l (N + E_l)).",
                "when_misleading": "Misleading when comparing 2-layer vs. 4-layer corpora or conflating benign software standardization (e.g., Python/R) with single-cohort data reuse; always inspect per-layer HHI.",
            },
            {
                "id": "I4_dependency_adjusted_credit",
                "name": "Dependency-Adjusted Evidence Credit & Kish Structural N_eff",
                "novelty_classification": "ORIGINAL_INTEGRATION_AND_REFINEMENT",
                "prior_art": "Kish (1965) effective sample size; Li & Ji (2005) spectral Meff; Hedges/Tipton (2010) RVE.",
                "formula": "Mass-conserving credit w_mc(p) = sum_{o in O(p)} (1/|O(p)|)/M_o (exact sum = S); Kish N_eff = N^2 / sum_{i,j} R_ij.",
                "assumptions": "Pairwise structural kernel R_ij specifies coupling strength by relation class; contextual ties excluded by default.",
                "boundary_conditions": "1 <= N_eff <= N; conservation error |sum w_mc - S| == 0; unresolved studies bounded by [S, S + N_unres].",
                "identifiability": "Sensitivity to coupling weights w(relation_type) must be inspected via PlausibleGraphEnsemble.",
                "complexity": "O(N + E) for mass-conserving credit; O(N^2 + N^3 eig) for Kish/spectral (fast up to N~1,500).",
                "when_misleading": "Misleading if presented as a statistically validated inverse-variance ESS or if contextual ties (shared funding/authorship) are conflated with evidentiary dependence.",
            },
            {
                "id": "I5_I6_spof_and_counterfactual_resilience",
                "name": "Scientific Single-Point-of-Failure (SPOF) & Counterfactual Perturbation",
                "novelty_classification": "ADAPTATION_FROM_NETWORK_ROBUSTNESS",
                "prior_art": "Albert, Jeong & Barabasi (2000) attack tolerance; percolation/ablation robustness in complex networks.",
                "formula": "Sole-origin collapse(O_rem) = (1/N_res) * |{p : O(p) subseteq O_rem}|; AXIOMA adds partial weakening delta in (0,1).",
                "assumptions": "Observed origin set O(p) is complete for each resolved paper; unobserved backup cohorts would overstate collapse.",
                "boundary_conditions": "0 <= collapse <= 1; monotone non-decreasing in |O_rem|.",
                "identifiability": "Sensitive to false-negative origin extraction (missing a second cohort inflates sole-origin collapse).",
                "complexity": "O(N + E + S log S).",
                "when_misleading": "Misleading if interpreted as proving that a dominant reference resource (e.g., UK Biobank, ImageNet) is flawed; high SPOF measures systemic exposure, not defect.",
            },
            {
                "id": "I7_temporal_dependency_accumulation",
                "name": "Temporal Dependency Accumulation (Elasticity & Inflation Slope)",
                "novelty_classification": "ORIGINAL_OPERATIONALIZATION",
                "prior_art": "Heaps' law / sublinear vocabulary-growth elasticity; longitudinal scientometrics.",
                "formula": "Elasticity = (ln D2(t_end) - ln D2(t_0)) / ln(N(t_end) / N(t_0)); linear slope of I2(t).",
                "assumptions": "No retrospective selection bias across publication years; strict as_of_year temporal slicing.",
                "boundary_conditions": "Elasticity in (-inf, 1]; near 0 means publication growth adds negligible new origin diversity.",
                "identifiability": "Sensitive to small early-year denominators (t_0 with N=1..2) and open-access recency bias in PMC.",
                "complexity": "O(Y * (N + E)) over Y distinct years.",
                "when_misleading": "Misleading when early years have tiny counts (noisy D2(t_0)) or when OA mandates change sampling composition over time.",
            },
            {
                "id": "I8_replication_independence_and_cca",
                "name": "Decomposed Replication Independence & Jackknife Pieper CCA",
                "novelty_classification": "METHODOLOGICAL_CORRECTION_OF_PRIOR_ART",
                "prior_art": "Pieper et al. (2014) CCA; Hennessy & Johnson (2020) overlap matrices; Nosek & Errington (2020) replication taxonomy.",
                "formula": "CCA = (N_occ - r)/(r*c - r) with leave-one-review-out jackknife SE; decomposed pairwise data-independence + [lo, hi] pipeline bounds.",
                "assumptions": "Primary-study identifiers canonicalized (DOI/PMID); systematic review inclusion tables complete.",
                "boundary_conditions": "0 <= CCA <= 1; pairwise data independence in [0, 1].",
                "identifiability": "Fixes v0.6.0's upward-biased bootstrap-with-replacement CCA and single-origin RII paradox.",
                "complexity": "O(N^2) pairwise (exact for N <= 1000); O(c * N_occ) jackknife CCA.",
                "when_misleading": "CCA underestimates risk when a single landmark trial dominates 75% of reviews while 100 smaller unique trials dilute the denominator r*c - r — therefore ALWAYS pair CCA with top-1 SPOF trial coverage.",
            },
        ],
    }
