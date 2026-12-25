# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Canonical 7-question dependency-adjusted evidence assessment and calibrated instruments."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from typing import Any

import numpy as np

from estcheck.aletheia.axioma import (
    CONTEXTUAL_SENSITIVITY_WEIGHTS,
    DEFAULT_RELATION_COUPLING_WEIGHTS,
)
from estcheck.aletheia.axioma.model import (
    DependencyRelation,
    EvidenceIndependenceGraph,
    EvidenceNode,
    FoundationNode,
    PlausibleGraphEnsemble,
)
from estcheck.aletheia.episteme.metrics import (
    compute_effective_evidence_origin_diversity,
    compute_spof_and_counterfactual_resilience,
)


def compute_mass_conserving_origin_credit(
    pub_origins: dict[str, set[str]],
) -> dict[str, Any]:
    """Mass-conserving bipartite origin credit (fixes v0.6.0 multi-origin sum non-conservation).

    Let fractional incidence mass of publication p on origin o be f(p, o) = 1 / |O(p)|.
    Let total fractional mass on origin o be M_o = sum_{p: o in O(p)} f(p, o).
    Then publication p receives credit:
        w_mc(p) = sum_{o in O(p)} f(p, o) / M_o.

    Theorem (exact conservation):
        sum_{p resolved} w_mc(p) = sum_{o} (1 / M_o) * sum_{p: o in O(p)} f(p, o) = sum_{o} 1 = S_resolved.
    Unresolved publications (|O(p)| == 0) are NEVER silently granted 1.0 independent credit;
    instead we report explicit interval bounds:
        [lower_bound_all_shared_with_existing, upper_bound_all_mutually_unique].
    """
    resolved = {p: set(o) for p, o in pub_origins.items() if o}
    unresolved_count = len(pub_origins) - len(resolved)

    origin_mass: dict[str, float] = defaultdict(float)
    for origs in resolved.values():
        share = 1.0 / len(origs)
        for o in origs:
            origin_mass[o] += share

    per_pub: list[dict[str, Any]] = []
    resolved_credit_sum = 0.0
    for p in sorted(pub_origins):
        origs = resolved.get(p)
        if not origs:
            per_pub.append({"evidence_id": p, "credit": None, "status": "UNRESOLVED"})
            continue
        share = 1.0 / len(origs)
        w = sum(share / origin_mass[o] for o in origs)
        resolved_credit_sum += w
        per_pub.append({"evidence_id": p, "credit": round(w, 6), "origin_count": len(origs), "status": "OBSERVED"})

    s_resolved = len(origin_mass)
    # If all unresolved papers actually relied on existing observed origins -> total credit stays s_resolved (or 1 if s_resolved==0 and unresolved>0)
    lower_bound = float(s_resolved) if (s_resolved > 0 or unresolved_count == 0) else 1.0
    upper_bound = float(s_resolved + unresolved_count)
    return {
        "total_publications": len(pub_origins),
        "resolved_publications": len(resolved),
        "unresolved_publications": unresolved_count,
        "resolved_distinct_origins_S": s_resolved,
        "resolved_mass_conserving_credit_sum": round(resolved_credit_sum, 6),
        "conservation_error_abs": round(abs(resolved_credit_sum - s_resolved), 12),
        "total_origin_credit_interval": [round(lower_bound, 4), round(upper_bound, 4)],
        "sample_per_publication": per_pub[:20],
    }


def compute_jackknife_cca(
    review_to_primary_studies: dict[str, set[str]],
) -> dict[str, Any]:
    """Pieper et al. (2014) Corrected Covered Area with unbiased leave-one-review-out jackknife CI.

    Fixes v0.6.0's column-bootstrap-with-replacement upward bias (where resampling identical
    review columns manufactured artificial self-overlap even on disjoint reviews).
    """
    reviews = sorted(k for k, v in review_to_primary_studies.items() if v)
    c = len(reviews)
    if c < 2:
        return {
            "review_count_c": c,
            "unique_primary_studies_r": 0,
            "total_occurrences_N": 0,
            "cca": 0.0,
            "cca_percent": 0.0,
            "cca_band_pieper_2014": "insufficient_reviews",
            "jackknife_se": None,
            "jackknife_95ci": None,
            "bias_correction_note": "Requires >=2 reviews.",
        }

    def _cca_for(subset: list[str]) -> tuple[float, int, int]:
        sc: Counter[str] = Counter()
        for rv in subset:
            for s in review_to_primary_studies[rv]:
                sc[s] += 1
        r_val = len(sc)
        n_val = sum(sc.values())
        cs = len(subset)
        denom = r_val * cs - r_val
        return ((n_val - r_val) / denom if denom > 0 else 0.0), r_val, n_val

    cca, r, n_occ = _cca_for(reviews)
    if cca <= 0.05:
        band = "slight_0_5pct"
    elif cca <= 0.10:
        band = "moderate_6_10pct"
    elif cca <= 0.15:
        band = "high_11_15pct"
    else:
        band = "very_high_gt15pct"

    jack_vals: list[float] = []
    if c >= 3:
        for i in range(c):
            sub = reviews[:i] + reviews[i + 1 :]
            v, _, _ = _cca_for(sub)
            jack_vals.append(v)
        mean_j = sum(jack_vals) / len(jack_vals)
        var_j = ((c - 1) / c) * sum((v - mean_j) ** 2 for v in jack_vals)
        se_j = math.sqrt(max(0.0, var_j))
        ci_lo = max(0.0, cca - 1.96 * se_j)
        ci_hi = min(1.0, cca + 1.96 * se_j)
        jack_ci = [round(ci_lo, 4), round(ci_hi, 4)]
    else:
        se_j = None
        jack_ci = None

    # Pairwise Jaccard & mass-conserving independent review equivalents
    study_counts: Counter[str] = Counter()
    for rv in reviews:
        for s in review_to_primary_studies[rv]:
            study_counts[s] += 1
    indep_equiv = sum(
        sum(1.0 / study_counts[s] for s in review_to_primary_studies[rv]) / len(review_to_primary_studies[rv])
        for rv in reviews
    )

    return {
        "review_count_c": c,
        "unique_primary_studies_r": r,
        "total_occurrences_N": n_occ,
        "cca": round(cca, 4),
        "cca_percent": round(cca * 100.0, 2),
        "cca_band_pieper_2014": band,
        "jackknife_se": round(se_j, 4) if se_j is not None else None,
        "jackknife_95ci": jack_ci,
        "effective_independent_reviews": round(indep_equiv, 3),
        "synthesis_inflation_ratio": round(c / max(1e-9, indep_equiv), 3),
        "bias_correction_note": (
            "Uses leave-one-review-out jackknife rather than column bootstrap with replacement "
            "to prevent duplicate-review self-overlap bias."
        ),
    }


def compute_decomposed_replication_independence(
    pub_origins: dict[str, set[str]],
    pub_pipelines: dict[str, set[str]] | None = None,
) -> dict[str, Any]:
    """Decomposed replication independence (fixes v0.6.0 missing-pipeline optimism & 0.5/0.5 confounding).

    Separates:
    1. Cross-study data independence (fraction of study pairs with disjoint observed foundations).
    2. Strict data + method independence with explicit [lower, upper] missing-pipeline bounds
       (never assuming unobserved pipelines are independent!).
    3. Within-study multi-origin robustness (reported separately so single-origin independent
       cohorts are never penalized against shared dual-cohort papers).
    """
    pubs = sorted(p for p, o in pub_origins.items() if o)
    n = len(pubs)
    if n < 2:
        return {
            "resolved_publications": n,
            "pair_count": 0,
            "cross_study_data_independent_pair_fraction": 0.0,
            "strict_data_and_pipeline_independent_bounds": [0.0, 0.0],
            "pipeline_metadata_coverage_pair_fraction": 0.0,
            "within_study_multi_origin_fraction": 0.0,
        }

    pipes = pub_pipelines or {}
    total_pairs = 0
    data_indep = 0
    strict_observed_indep = 0
    data_indep_missing_pipe = 0
    both_pipes_observed = 0
    same_data_and_pipe = 0

    for i in range(n):
        oa = pub_origins[pubs[i]]
        pa = pipes.get(pubs[i], set())
        for j in range(i + 1, n):
            ob = pub_origins[pubs[j]]
            pb = pipes.get(pubs[j], set())
            total_pairs += 1
            disjoint_data = len(oa & ob) == 0
            pipes_present = bool(pa and pb)
            if pipes_present:
                both_pipes_observed += 1
            if disjoint_data:
                data_indep += 1
                if pipes_present:
                    if len(pa & pb) == 0:
                        strict_observed_indep += 1
                else:
                    data_indep_missing_pipe += 1
            elif pipes_present and len(pa & pb) > 0:
                same_data_and_pipe += 1

    multi_origin = sum(1 for p in pubs if len(pub_origins[p]) >= 2)
    # Lower bound: treat unobserved-pipeline pairs as potentially sharing a pipeline
    strict_lower = strict_observed_indep / total_pairs
    # Upper bound: treat unobserved-pipeline pairs as disjoint
    strict_upper = (strict_observed_indep + data_indep_missing_pipe) / total_pairs

    return {
        "resolved_publications": n,
        "pair_count": total_pairs,
        "cross_study_data_independent_pair_fraction": round(data_indep / total_pairs, 4),
        "strict_data_and_pipeline_independent_bounds": [round(strict_lower, 4), round(strict_upper, 4)],
        "pipeline_metadata_coverage_pair_fraction": round(both_pipes_observed / total_pairs, 4),
        "overlapping_data_and_pipeline_pair_fraction": round(same_data_and_pipe / total_pairs, 4),
        "within_study_multi_origin_fraction": round(multi_origin / n, 4),
        "interpretation_note": (
            "Separates cross-study pairwise independence from within-study multi-origin design and "
            "bounds unobserved pipeline pairs via [lower, upper] rather than assuming independence."
        ),
    }


def _build_dependency_kernel(
    graph: EvidenceIndependenceGraph,
    *,
    include_inferred: bool = True,
    include_contextual: bool = False,
    foundation_weight_overrides: dict[str, float] | None = None,
) -> tuple[list[str], np.ndarray]:
    """Construct symmetric study-by-study structural dependency kernel R in [0, 1]^{N x N}.

    Combines:
    1. Normalized bipartite shared-foundation cosine similarity weighted by relation coupling.
    2. Direct evidence-to-evidence coupling (DERIVATIVE_EVIDENCE, CIRCULAR_SUPPORT,
       RETRACTION_DEPENDENCY, CORRECTION_DEPENDENCY, optional contextual ties).
    """
    eids = sorted(graph.evidence.keys())
    n = len(eids)
    if n == 0:
        return [], np.zeros((0, 0), dtype=float)
    idx = {eid: i for i, eid in enumerate(eids)}
    R = np.eye(n, dtype=float)

    # Collect per-evidence weighted foundation vectors (non-negative -> cosine similarity is PSD!)
    f_overrides = foundation_weight_overrides or {}
    ev_fweights: dict[str, dict[str, float]] = defaultdict(dict)
    direct_pairs: list[tuple[int, int, float]] = []

    for rel in graph.relations:
        if rel.epistemic_status == "UNRESOLVED":
            continue
        if rel.epistemic_status == "INFERRED" and not include_inferred:
            continue
        if rel.is_contextual_only and not include_contextual:
            continue
        if not rel.is_primary_epistemic and not (include_contextual and rel.is_contextual_only):
            continue

        base_w = (
            CONTEXTUAL_SENSITIVITY_WEIGHTS.get(rel.relation_type, 0.0)
            if rel.is_contextual_only
            else DEFAULT_RELATION_COUPLING_WEIGHTS.get(rel.relation_type, 0.5)
        )
        eff = float(rel.dependency_strength) * base_w
        if rel.epistemic_status == "INFERRED":
            eff *= max(0.0, 1.0 - float(rel.uncertainty))
        if eff <= 0.0:
            continue

        if rel.source_id in idx and rel.target_id in graph.foundations:
            mult = float(f_overrides.get(rel.target_id, 1.0))
            if mult <= 0.0:
                continue
            prev = ev_fweights[rel.source_id].get(rel.target_id, 0.0)
            ev_fweights[rel.source_id][rel.target_id] = max(prev, eff * mult)
        elif rel.source_id in idx and rel.target_id in idx and rel.source_id != rel.target_id:
            direct_pairs.append((idx[rel.source_id], idx[rel.target_id], min(1.0, eff)))

    # Bipartite shared-foundation similarity: weighted Jaccard / Dice bounded in [0, 1]
    # For single shared cohort with weight w, R_ij = w; for k disjoint cohorts, R_ij = 0.
    for i in range(n):
        va = ev_fweights.get(eids[i])
        if not va:
            continue
        sum_a = sum(va.values())
        for j in range(i + 1, n):
            vb = ev_fweights.get(eids[j])
            if not vb:
                continue
            shared = set(va.keys()) & set(vb.keys())
            if not shared:
                continue
            inter_min = sum(min(va[k], vb[k]) for k in shared)
            # Weighted overlap scaled by geometric mean of coupling strengths
            denom = math.sqrt(sum_a * sum(vb.values()))
            sim = min(1.0, inter_min / denom) if denom > 0 else 0.0
            # Cap by max coupling strength on the shared foundations so weak pipeline edges stay weak
            max_shared_w = max(min(va[k], vb[k]) for k in shared)
            val = min(sim, max_shared_w)
            if val > R[i, j]:
                R[i, j] = R[j, i] = val

    for i, j, w in direct_pairs:
        if w > R[i, j]:
            R[i, j] = R[j, i] = w

    return eids, R


def compute_kish_effective_count(
    graph: EvidenceIndependenceGraph,
    *,
    include_inferred: bool = True,
    include_contextual: bool = False,
    foundation_weight_overrides: dict[str, float] | None = None,
    hard_component_threshold: float = 0.5,
) -> dict[str, Any]:
    """Compute structural Kish-style correlation-adjusted N_eff, spectral M_eff, and component floor."""
    eids, R = _build_dependency_kernel(
        graph,
        include_inferred=include_inferred,
        include_contextual=include_contextual,
        foundation_weight_overrides=foundation_weight_overrides,
    )
    n = len(eids)
    if n == 0:
        return {
            "apparent_studies_N": 0,
            "kish_effective_count": 0.0,
            "spectral_effective_rank": 0.0,
            "connected_component_floor": 0,
            "mean_off_diagonal_coupling": 0.0,
            "ess_equivalence_warning": "Empty graph.",
        }

    total_sum = float(np.sum(R))
    kish_neff = (n * n) / total_sum if total_sum > 0 else float(n)
    off_diag_mean = float((total_sum - n) / (n * (n - 1))) if n > 1 else 0.0

    # Spectral effective rank (Li & Ji 2005 style, capped at [1, N])
    eigvals = np.linalg.eigvalsh(R)
    pos_eigs = np.clip(eigvals, 0.0, None)
    spectral_meff = float(sum(min(1.0, float(v)) for v in pos_eigs if v > 1e-9))

    # Connected components at hard_component_threshold (conservative floor)
    visited = [False] * n
    components = 0
    for start in range(n):
        if visited[start]:
            continue
        components += 1
        stack = [start]
        visited[start] = True
        while stack:
            u = stack.pop()
            for v in range(n):
                if not visited[v] and R[u, v] >= hard_component_threshold:
                    visited[v] = True
                    stack.append(v)

    return {
        "apparent_studies_N": n,
        "kish_effective_count": round(kish_neff, 4),
        "spectral_effective_rank": round(spectral_meff, 4),
        "connected_component_floor": int(components),
        "mean_off_diagonal_coupling": round(off_diag_mean, 4),
        "compression_ratio_N_over_kish": round(n / max(1e-9, kish_neff), 4),
        "include_inferred": include_inferred,
        "include_contextual_ties": include_contextual,
        "ess_equivalence_warning": (
            "Structural coupling-adjusted count under an explicit typed dependency kernel R_ij; "
            "NOT equivalent to a statistically validated inverse-variance effective sample size (ESS) "
            "unless empirical study effect covariances equal R_ij."
        ),
    }


def simulate_foundation_perturbation(
    graph: EvidenceIndependenceGraph,
    *,
    remove_foundations: tuple[str, ...] = (),
    weaken_foundations: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Simulate hard removal, partial weakening, or correction impact on underlying foundations."""
    rem_set = set(remove_foundations)
    weaken = dict(weaken_foundations or {})
    overrides: dict[str, float] = {}
    for fid in rem_set:
        overrides[fid] = 0.0
    for fid, factor in weaken.items():
        if not (0.0 <= float(factor) <= 1.0):
            raise ValueError(f"weaken factor must lie in [0, 1], got {factor}")
        overrides[fid] = min(overrides.get(fid, 1.0), float(factor))

    base_map = graph.evidence_to_foundations(include_inferred=True, include_contextual=False)
    resolved = {p: o for p, o in base_map.items() if o}
    n_res = len(resolved)

    surviving_full = 0
    weakened_only = 0
    collapsed = 0
    for _p, origs in resolved.items():
        remaining_strengths = [overrides.get(o, 1.0) for o in origs]
        max_rem = max(remaining_strengths) if remaining_strengths else 0.0
        if max_rem <= 0.0:
            collapsed += 1
        elif max_rem < 1.0:
            weakened_only += 1
        else:
            surviving_full += 1

    base_kish = compute_kish_effective_count(graph, include_inferred=True)
    # Build post-removal surviving subgraph for Kish recalculation
    post_g = EvidenceIndependenceGraph(graph_id=f"{graph.graph_id}:perturbed")
    for fid, fnode in graph.foundations.items():
        if overrides.get(fid, 1.0) > 0.0:
            post_g.add_foundation(fnode)
    for eid, enode in graph.evidence.items():
        origs = base_map.get(eid, set())
        if origs and all(overrides.get(o, 1.0) <= 0.0 for o in origs):
            continue  # evidence node lost 100% of its observed foundations
        post_g.add_evidence(enode)
    for rel in graph.relations:
        if rel.source_id not in post_g.evidence:
            continue
        if rel.target_id in graph.foundations and overrides.get(rel.target_id, 1.0) <= 0.0:
            continue
        if rel.target_id in graph.evidence and rel.target_id not in post_g.evidence:
            continue
        post_g.add_relation(rel)

    post_kish = compute_kish_effective_count(post_g, include_inferred=True, foundation_weight_overrides=overrides)
    return {
        "removed_foundations": sorted(rem_set),
        "weakened_foundations": weaken,
        "resolved_studies_before": n_res,
        "surviving_full_strength": surviving_full,
        "weakened_only_studies": weakened_only,
        "collapsed_zero_foundation_studies": collapsed,
        "collapse_fraction": round(collapsed / n_res, 4) if n_res else 0.0,
        "weakened_or_collapsed_fraction": round((collapsed + weakened_only) / n_res, 4) if n_res else 0.0,
        "kish_n_eff_before": base_kish["kish_effective_count"],
        "kish_n_eff_after": post_kish["kish_effective_count"],
        "delta_kish_n_eff": round(post_kish["kish_effective_count"] - base_kish["kish_effective_count"], 4),
    }


def assess_evidence_independence(
    graph: EvidenceIndependenceGraph,
    *,
    n_bootstrap: int = 300,
    n_perturb: int = 40,
    seed: int = 20261225,
) -> dict[str, Any]:
    """Canonical 7-question dependency-adjusted evidence assessment (Phase IV)."""
    pub_origins_obs = graph.evidence_to_foundations(include_inferred=False, include_contextual=False)
    pub_origins_all = graph.evidence_to_foundations(include_inferred=True, include_contextual=False)
    # Exclude pipeline foundations when computing primary data/cohort foundations
    primary_types = {
        fn.foundation_type
        for fn in graph.foundations.values()
        if fn.foundation_type != "software_pipeline"
    }
    pub_primary = graph.evidence_to_foundations(
        include_inferred=True, include_contextual=False, foundation_types=primary_types or None
    )
    pub_pipes = graph.evidence_to_foundations(
        include_inferred=True, include_contextual=False, foundation_types={"software_pipeline"}
    )

    # Q1 & Q2: Apparent count & multiple bounded independence estimators
    div = compute_effective_evidence_origin_diversity(pub_primary, n_bootstrap=n_bootstrap, seed=seed)
    mc = compute_mass_conserving_origin_credit(pub_primary)
    kish_primary = compute_kish_effective_count(graph, include_inferred=True, include_contextual=False)
    kish_obs_only = compute_kish_effective_count(graph, include_inferred=False, include_contextual=False)
    kish_ctx_sens = compute_kish_effective_count(graph, include_inferred=True, include_contextual=True)
    ensemble = PlausibleGraphEnsemble.build_default(graph)
    ensemble_scores = {
        name: compute_kish_effective_count(
            g,
            include_inferred=(name != "observed_only"),
            include_contextual=(name == "contextual_sensitivity"),
        )["kish_effective_count"]
        for name, g in ensemble.graphs.items()
    }
    ens_vals = list(ensemble_scores.values())
    ensemble_interval = [round(min(ens_vals), 4), round(max(ens_vals), 4)] if ens_vals else [0.0, 0.0]

    # Q3 & Q4: Most reused foundations & single-source exposure
    spof = compute_spof_and_counterfactual_resilience(pub_primary)
    top_foundations = spof.get("spof_origins", [])

    # Q5: Counterfactual removal, 50% weakening, and retraction/correction exposure
    top1_fid = top_foundations[0]["origin_id"] if top_foundations else None
    top3_fids = tuple(x["origin_id"] for x in top_foundations[:3])
    cf_remove_top1 = simulate_foundation_perturbation(graph, remove_foundations=(top1_fid,) if top1_fid else ())
    cf_weaken_top1 = simulate_foundation_perturbation(graph, weaken_foundations={top1_fid: 0.5} if top1_fid else {})
    cf_remove_top3 = simulate_foundation_perturbation(graph, remove_foundations=top3_fids)
    retracted_nodes = [e.evidence_id for e in graph.evidence.values() if e.is_retracted]
    corrected_nodes = [e.evidence_id for e in graph.evidence.values() if e.is_corrected]
    retraction_edges = [r for r in graph.relations if r.relation_type == "RETRACTION_DEPENDENCY"]
    correction_edges = [r for r in graph.relations if r.relation_type == "CORRECTION_DEPENDENCY"]

    # Q6: Marginal Information Value — What additional independent observation strengthens evidence most?
    q6_recommendations: dict[str, Any] = {}
    if div["publications_with_resolved_origin"] > 0:
        # Scenario A: add 1 new study on a completely orthogonal foundation
        aug_indep = {p: set(o) for p, o in pub_primary.items()}
        aug_indep["__hypothetical_orthogonal_study__"] = {"__hypothetical_orthogonal_foundation__"}
        div_indep = compute_effective_evidence_origin_diversity(aug_indep, n_bootstrap=0)
        # Scenario B: add 1 new study reusing the dominant foundation
        aug_dup = {p: set(o) for p, o in pub_primary.items()}
        if top1_fid:
            aug_dup["__hypothetical_reused_study__"] = {top1_fid}
        div_dup = compute_effective_evidence_origin_diversity(aug_dup, n_bootstrap=0)
        # Also test orthogonal addition on Kish N_eff
        g_orth = EvidenceIndependenceGraph(graph_id=f"{graph.graph_id}:orth_test")
        for en in graph.evidence.values():
            g_orth.add_evidence(en)
        for fn in graph.foundations.values():
            g_orth.add_foundation(fn)
        for rl in graph.relations:
            g_orth.add_relation(rl)
        g_orth.add_evidence(EvidenceNode(evidence_id="__hypothetical_orthogonal_study__"))
        g_orth.add_foundation(FoundationNode(foundation_id="__hypothetical_orthogonal_foundation__", foundation_type="cohort"))
        g_orth.add_relation(
            DependencyRelation(
                source_id="__hypothetical_orthogonal_study__",
                target_id="__hypothetical_orthogonal_foundation__",
                relation_type="SHARED_COHORT",
                epistemic_status="OBSERVED",
            )
        )
        kish_orth = compute_kish_effective_count(g_orth, include_inferred=True)
        q6_recommendations = {
            "dominant_bottleneck_to_diversify_away_from": top1_fid,
            "marginal_gain_adding_1_orthogonal_study": {
                "delta_hill_D2": round(div_indep["effective_origin_diversity_D2"] - div["effective_origin_diversity_D2"], 4),
                "delta_kish_N_eff": round(kish_orth["kish_effective_count"] - kish_primary["kish_effective_count"], 4),
                "delta_inflation_I2": round(
                    div_indep["apparent_evidence_inflation_ratio_I2"] - div["apparent_evidence_inflation_ratio_I2"], 4
                ),
            },
            "marginal_gain_adding_1_study_on_dominant_foundation": {
                "delta_hill_D2": round(div_dup["effective_origin_diversity_D2"] - div["effective_origin_diversity_D2"], 4),
                "delta_inflation_I2": round(
                    div_dup["apparent_evidence_inflation_ratio_I2"] - div["apparent_evidence_inflation_ratio_I2"], 4
                ),
            },
            "recommended_next_observations": [
                f"Independent primary study using a dataset/cohort disjoint from `{top1_fid}`" if top1_fid else "Primary study with explicit foundation metadata",
                "Independent analytical pipeline / evaluation harness not shared with existing studies",
                "Resolve foundation provenance for unresolved publications" if mc["unresolved_publications"] > 0 else "Pre-registered direct replication on an independent population",
            ],
        }

    # Q7: Sensitivity to missing edges (deletion), spurious edges (insertion), & misclassified edges
    rng = np.random.default_rng(seed)
    prim_rels = [r for r in graph.relations if r.is_primary_epistemic and r.epistemic_status != "UNRESOLVED"]
    del_scores: list[float] = []
    ins_scores: list[float] = []
    all_eids = sorted(graph.evidence.keys())
    all_fids = sorted(graph.foundations.keys())

    for _ in range(max(1, n_perturb)):
        # 20% random edge deletion
        if prim_rels:
            g_del = EvidenceIndependenceGraph(graph_id="del")
            for en in graph.evidence.values():
                g_del.add_evidence(en)
            for fn in graph.foundations.values():
                g_del.add_foundation(fn)
            for rl in prim_rels:
                if float(rng.random()) >= 0.20:
                    g_del.add_relation(rl)
            del_scores.append(compute_kish_effective_count(g_del, include_inferred=True)["kish_effective_count"])
        # 15% random spurious edge insertion
        if all_eids and all_fids:
            g_ins = EvidenceIndependenceGraph(graph_id="ins")
            for en in graph.evidence.values():
                g_ins.add_evidence(en)
            for fn in graph.foundations.values():
                g_ins.add_foundation(fn)
            for rl in prim_rels:
                g_ins.add_relation(rl)
            n_add = max(1, int(round(0.15 * max(1, len(prim_rels)))))
            for _k in range(n_add):
                eid = all_eids[int(rng.integers(0, len(all_eids)))]
                fid = all_fids[int(rng.integers(0, len(all_fids)))]
                g_ins.add_relation(
                    DependencyRelation(
                        source_id=eid,
                        target_id=fid,
                        relation_type="SHARED_DATASET",
                        epistemic_status="INFERRED",
                        dependency_strength=0.85,
                        uncertainty=0.2,
                        provenance="sensitivity_insertion",
                    )
                )
            ins_scores.append(compute_kish_effective_count(g_ins, include_inferred=True)["kish_effective_count"])

    rep_decomp = compute_decomposed_replication_independence(
        pub_primary, pub_pipes if any(pub_pipes.values()) else None
    )

    return {
        "schema_version": "estcheck.axioma.assessment.v1",
        "graph_summary": graph.summary(),
        "epistemic_contract": {
            "is_universal_truth_score": False,
            "is_misconduct_determination": False,
            "dependency_equated_with_invalidity": False,
            "observed_vs_inferred_separated": True,
            "contextual_ties_excluded_from_primary": True,
        },
        "q1_apparent_supporting_studies": {
            "total_studies_N": len(graph.evidence),
            "studies_with_observed_foundation": sum(1 for v in pub_origins_obs.values() if v),
            "studies_with_observed_or_inferred_foundation": sum(1 for v in pub_origins_all.values() if v),
            "unresolved_studies": mc["unresolved_publications"],
        },
        "q2_independent_evidence_foundations": {
            "distinct_foundations_S": div["raw_origin_richness_S"],
            "hill_D2_effective_origins": div["effective_origin_diversity_D2"],
            "hill_D2_bootstrap_95ci": div["bootstrap_95ci"].get("D2_inv_simpson"),
            "hill_D1_effective_origins": div["effective_origin_diversity_D1"],
            "apparent_inflation_ratio_I2": div["apparent_evidence_inflation_ratio_I2"],
            "mass_conserving_credit_interval": mc["total_origin_credit_interval"],
            "kish_structural_N_eff": kish_primary["kish_effective_count"],
            "kish_observed_only_N_eff": kish_obs_only["kish_effective_count"],
            "spectral_effective_rank": kish_primary["spectral_effective_rank"],
            "connected_component_floor": kish_primary["connected_component_floor"],
            "plausible_ensemble_N_eff_by_scenario": {k: round(v, 4) for k, v in ensemble_scores.items()},
            "plausible_ensemble_interval": ensemble_interval,
            "ess_equivalence_warning": kish_primary["ess_equivalence_warning"],
        },
        "q3_most_reused_foundations": top_foundations[:10],
        "q4_disproportionate_single_source_dependence": {
            "top1_sole_origin_collapse_fraction": top_foundations[0]["sole_origin_collapse_fraction"] if top_foundations else 0.0,
            "top1_affected_fraction": top_foundations[0]["affected_fraction"] if top_foundations else 0.0,
            "counterfactual_removals_top_k": spof.get("counterfactual_removals", []),
            "decomposed_replication_independence": rep_decomp,
        },
        "q5_removal_weakening_and_integrity_impact": {
            "remove_top1_foundation": cf_remove_top1,
            "weaken_top1_foundation_50pct": cf_weaken_top1,
            "remove_top3_foundations": cf_remove_top3,
            "retracted_evidence_nodes": retracted_nodes,
            "corrected_evidence_nodes": corrected_nodes,
            "retraction_dependency_edges": len(retraction_edges),
            "correction_dependency_edges": len(correction_edges),
        },
        "q6_marginal_information_value": q6_recommendations,
        "q7_sensitivity_envelope": {
            "edge_deletion_20pct_kish_N_eff_90pct_envelope": (
                [round(float(np.percentile(del_scores, 5)), 4), round(float(np.percentile(del_scores, 95)), 4)]
                if del_scores
                else None
            ),
            "spurious_edge_insertion_15pct_kish_N_eff_90pct_envelope": (
                [round(float(np.percentile(ins_scores, 5)), 4), round(float(np.percentile(ins_scores, 95)), 4)]
                if ins_scores
                else None
            ),
            "contextual_tie_sensitivity_delta_N_eff": round(
                kish_ctx_sens["kish_effective_count"] - kish_primary["kish_effective_count"], 4
            ),
            "n_perturbations": n_perturb,
        },
    }


def compare_evidence_collections(
    graph_a: EvidenceIndependenceGraph,
    graph_b: EvidenceIndependenceGraph,
) -> dict[str, Any]:
    """Compare two evidence collections to uncover shared foundations and hidden dependence."""
    fa = graph_a.evidence_to_foundations(include_inferred=True)
    fb = graph_b.evidence_to_foundations(include_inferred=True)
    origs_a = {o for s in fa.values() for o in s}
    origs_b = {o for s in fb.values() for o in s}
    shared_origs = sorted(origs_a & origs_b)
    union_origs = origs_a | origs_b

    studies_a = set(graph_a.evidence.keys())
    studies_b = set(graph_b.evidence.keys())
    shared_studies = sorted(studies_a & studies_b)

    # Combined merged graph to test whether pooling A + B yields additive independence or redundancy
    merged = EvidenceIndependenceGraph(graph_id=f"{graph_a.graph_id}__PLUS__{graph_b.graph_id}")
    for g in (graph_a, graph_b):
        for en in g.evidence.values():
            merged.add_evidence(en)
        for fn in g.foundations.values():
            merged.add_foundation(fn)
        for rl in g.relations:
            merged.add_relation(rl)

    ka = compute_kish_effective_count(graph_a)["kish_effective_count"]
    kb = compute_kish_effective_count(graph_b)["kish_effective_count"]
    km = compute_kish_effective_count(merged)["kish_effective_count"]
    additivity_ratio = km / max(1e-9, ka + kb)

    return {
        "collection_a": graph_a.graph_id,
        "collection_b": graph_b.graph_id,
        "studies_a": len(studies_a),
        "studies_b": len(studies_b),
        "shared_studies_count": len(shared_studies),
        "shared_studies": shared_studies[:20],
        "foundations_a": len(origs_a),
        "foundations_b": len(origs_b),
        "shared_foundations_count": len(shared_origs),
        "shared_foundations": shared_origs[:25],
        "foundation_jaccard_overlap": round(len(shared_origs) / len(union_origs), 4) if union_origs else 0.0,
        "kish_N_eff_a": round(ka, 4),
        "kish_N_eff_b": round(kb, 4),
        "kish_N_eff_combined": round(km, 4),
        "independence_additivity_ratio": round(additivity_ratio, 4),
        "hidden_shared_foundation_detected": bool(shared_origs) and len(shared_studies) == 0,
        "interpretation_note": (
            "An independence_additivity_ratio near 1.0 indicates materially orthogonal foundations; "
            "a ratio near 0.5 indicates that two nominally distinct study collections rest on the same foundations."
        ),
    }
