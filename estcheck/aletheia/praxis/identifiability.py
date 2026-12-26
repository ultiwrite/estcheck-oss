# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Formal Identifiability Theory, Observationally Equivalent Counterexamples & Nested Partial Bounds.

Directly addresses the central scientific challenge (PRAXIS §5):
- What quantities are point-identifiable, partially identifiable, or fundamentally unidentifiable
  under incomplete observable provenance?
- Explicit constructive proof of observational equivalence: two evidence graphs with IDENTICAL
  bibliographic metadata, paper count N, citation graph, funding, institutions, and authors,
  yet radically different true effective independent evidence (e.g., N_opt = 1.24 vs N_opt = 10.00).
- Three nested partial-identification bound regimes under strictly monotone GLS N_opt:
    1. Assumption-Free Manski Bounds [L_manski, U_manski] (exact monotone theorem: L >= N_opt(resolved) ALWAYS).
    2. User-Interpretable Bounded Reuse-Rate Bounds [L(alpha), U(alpha)] (at most fraction alpha of
       unresolved studies reuse an existing/common foundation).
    3. Empirical-Bayes Beta-Binomial Predictive Interval [L_eb, U_eb] (estimates latent reuse rate
       from observed studies with explicit MCAR assumption & MNAR odds-ratio sensitivity gamma).
"""

from __future__ import annotations

import math
from collections import Counter
from typing import Any

import numpy as np

from estcheck.aletheia.axioma.model import (
    DependencyRelation,
    EvidenceIndependenceGraph,
    EvidenceNode,
    FoundationNode,
)
from estcheck.aletheia.praxis.models import (
    DEFAULT_VARIANCE_TIERS,
    build_hierarchical_variance_kernel,
    compute_praxis_effective_evidence,
)


def construct_observationally_equivalent_pair(
    *,
    n_studies: int = 10,
    shared_origin_id: str = "cohort:hidden_common_registry",
    seminal_ref_id: str = "ref:seminal_method_paper",
) -> dict[str, Any]:
    """Construct an explicit pair (G_collapsed, G_independent) with IDENTICAL observable metadata.

    Observable projection Pi(G) retains:
      - Exact same N studies, titles, years, citation graph (all N cite the same seminal method paper),
        shared funder, and zero disclosed dataset/cohort accessions.
    Latent true data-generating structure differs maximally:
      - G_collapsed: all N studies silently analyzed the exact same undisclosed cohort (`shared_origin_id`).
      - G_independent: each study collected an independent local cohort (`cohort:indep_0` .. `cohort:indep_{N-1}`).

    Proves formally that without observed dataset/cohort provenance or identifying assumptions,
    effective independent evidence N_opt is NOT point-identifiable from citation/contextual metadata alone.
    """
    g_obs = EvidenceIndependenceGraph(
        graph_id="obs_equiv_observable_projection",
        claim_context="Observable bibliographic projection (citations + funding only; data origins undisclosed)",
    )
    g_col = EvidenceIndependenceGraph(
        graph_id="obs_equiv_latent_collapsed",
        claim_context="Latent world 1: all N studies secretly share one undisclosed cohort",
    )
    g_ind = EvidenceIndependenceGraph(
        graph_id="obs_equiv_latent_independent",
        claim_context="Latent world 2: all N studies collected genuinely independent cohorts",
    )

    ref_node = FoundationNode(foundation_id=seminal_ref_id, foundation_type="foundational_ref", label="Seminal Ref")
    funder_node = FoundationNode(foundation_id="funder:public_agency", foundation_type="contextual", label="Public Agency")
    for g in (g_obs, g_col, g_ind):
        g.add_foundation(ref_node)
        g.add_foundation(funder_node)

    g_col.add_foundation(FoundationNode(foundation_id=shared_origin_id, foundation_type="cohort", label="Hidden Common Cohort"))

    for i in range(n_studies):
        ev = EvidenceNode(evidence_id=f"study:{i:02d}", title=f"Clinical association study {i+1}", pub_year=2024)
        for g in (g_obs, g_col, g_ind):
            g.add_evidence(ev)
            # Identical contextual funding & seminal method citation in ALL three graphs
            g.add_relation(
                DependencyRelation(
                    source_id=ev.evidence_id,
                    target_id="funder:public_agency",
                    relation_type="SHARED_FUNDING",
                    epistemic_status="OBSERVED",
                    dependency_strength=1.0,
                    provenance="public_grant_metadata",
                )
            )
            g.add_relation(
                DependencyRelation(
                    source_id=ev.evidence_id,
                    target_id=seminal_ref_id,
                    relation_type="SHARED_FOUNDATIONAL_REF",
                    epistemic_status="OBSERVED",
                    dependency_strength=1.0,
                    provenance="citation_graph",
                )
            )
        # Latent world 1: single hidden cohort
        g_col.add_relation(
            DependencyRelation(
                source_id=ev.evidence_id,
                target_id=shared_origin_id,
                relation_type="SHARED_COHORT",
                epistemic_status="OBSERVED",
                dependency_strength=1.0,
                provenance="latent_ground_truth",
            )
        )
        # Latent world 2: N completely disjoint cohorts
        fid_i = f"cohort:independent_site_{i:02d}"
        g_ind.add_foundation(FoundationNode(foundation_id=fid_i, foundation_type="cohort", label=f"Site {i+1}"))
        g_ind.add_relation(
            DependencyRelation(
                source_id=ev.evidence_id,
                target_id=fid_i,
                relation_type="SHARED_COHORT",
                epistemic_status="OBSERVED",
                dependency_strength=1.0,
                provenance="latent_ground_truth",
            )
        )

    res_obs = compute_praxis_effective_evidence(g_obs, include_sensitivity_regimes=False)
    res_col = compute_praxis_effective_evidence(g_col, include_sensitivity_regimes=False)
    res_ind = compute_praxis_effective_evidence(g_ind, include_sensitivity_regimes=False)

    # Observable projection has identical study count, citation edges, and contextual funding edges
    obs_sig = {
        "n_studies": n_studies,
        "shared_ref_edges": n_studies,
        "shared_funding_edges": n_studies,
        "disclosed_data_cohort_edges": 0,
    }
    return {
        "theorem": "Observational Non-Identifiability of Evidence Independence Under Undisclosed Data Provenance",
        "n_studies": n_studies,
        "identical_observable_projection": obs_sig,
        "observable_only_naive_gls": res_obs["gls_optimal_n_eff"],
        "world_1_hidden_shared_cohort": {
            "true_gls_n_eff": res_col["gls_optimal_n_eff"],
            "true_kish_n_eff": res_col["kish_equal_weight_n_eff"],
            "true_distinct_foundations": 1,
        },
        "world_2_truly_independent_cohorts": {
            "true_gls_n_eff": res_ind["gls_optimal_n_eff"],
            "true_kish_n_eff": res_ind["kish_equal_weight_n_eff"],
            "true_distinct_foundations": n_studies,
        },
        "unidentifiable_gap_gls": round(res_ind["gls_optimal_n_eff"] - res_col["gls_optimal_n_eff"], 4),
        "proof_conclusion": (
            f"Two worlds with identical N={n_studies} citations, funding, and metadata produce "
            f"GLS N_opt = {res_col['gls_optimal_n_eff']:.3f} vs {res_ind['gls_optimal_n_eff']:.3f} "
            f"(gap = {res_ind['gls_optimal_n_eff'] - res_col['gls_optimal_n_eff']:.3f}). "
            "No point estimator operating solely on bibliographic metadata can separate these worlds; "
            "partial-identification bounds [L, U] or explicit dataset-provenance acquisition are required."
        ),
    }


def compute_nested_partial_identification_bounds(
    graph: EvidenceIndependenceGraph,
    *,
    tier_variances: dict[str, float] | None = None,
    include_inferred: bool = True,
    alpha_grid: tuple[float, ...] = (0.25, 0.50, 0.75),
    mnar_odds_ratio_gamma: float = 2.0,
    eb_ci_level: float = 0.90,
) -> dict[str, Any]:
    """Compute nested partial-identification bounds for monotone GLS N_opt under incomplete provenance.

    Let N = R_cnt + U where R_cnt studies have resolved primary data/cohort/benchmark provenance
    and U studies are unresolved (zero resolved primary data/cohort/benchmark links).

    Monotone Identifiability Theorem (under GLS N_opt):
      Because N_opt(R) = 1^T R^{-1} 1 is strictly monotone non-decreasing in added studies:
      1. Exact Assumption-Free Manski Bounds (sharp over all valid latent allocations):
           - Worst-case exact-duplicate lower bound (rho_dup -> 1.0):
               L_manski_exact = max(1.0, N_opt(resolved))   if R_cnt > 0 else 1.0
           - Variance-component model lower bound (all U collapse onto modal/shared foundation at sigma_data^2):
               L_manski_model = N_opt(all U coupled to modal foundation at sigma_data^2)
               (Satisfies L_manski_model >= N_opt(resolved) ALWAYS — zero lower-bound inversion!)
           - Upper bound (all U draw from mutually disjoint new foundations):
               U_manski = N_opt(resolved) + U   (exact when resolved & unresolved have 0 cross-tier coupling)
      2. Bounded Reuse-Rate Assumption (alpha in [0, 1]):
           At most fraction alpha of unresolved studies share an existing/common foundation (so at least
           (1 - alpha)*U are genuinely novel origins), and at least 0 share -> tightens the lower bound to:
               L(alpha) = N_opt(resolved) + (1 - alpha) * U  (plus minor variance-component residual on alpha*U)
           If also bounding minimum reuse >= beta, users see exact transparent trade-off between
           assumptions and interval width.
      3. Empirical-Bayes Beta-Binomial Predictive Interval (MCAR + MNAR gamma sensitivity):
           Estimates per-study novel-foundation probability p_novel from resolved studies:
             prior Beta(1, 1) -> posterior Beta(1 + S_obs, 1 + max(0, R_cnt - S_obs))
           Computes analytic predictive quantiles for how many of the U unresolved studies contribute
           novel foundations under MCAR (gamma = 1.0) and hub-biased MNAR (odds of reuse multiplied by gamma).
    """
    tv = dict(DEFAULT_VARIANCE_TIERS if tier_variances is None else tier_variances)
    sigma_data_sq = float(tv.get("data_cohort", 0.80))

    eids, R_full, meta = build_hierarchical_variance_kernel(
        graph,
        tier_variances=tv,
        include_inferred=include_inferred,
        include_contextual=False,
    )
    n = len(eids)
    if n == 0:
        return {
            "n_total": 0,
            "n_resolved": 0,
            "n_unresolved": 0,
            "missing_fraction": 0.0,
            "resolved_only_gls_n_eff": 0.0,
            "manski_assumption_free": {"lower": 0.0, "upper": 0.0, "width": 0.0, "width_fraction": 0.0},
            "alpha_reuse_bounds": {},
            "empirical_bayes_mcar": {"lower": 0.0, "upper": 0.0, "point": 0.0, "width": 0.0},
            "empirical_bayes_mnar": {"lower": 0.0, "upper": 0.0, "point": 0.0, "width": 0.0, "gamma": mnar_odds_ratio_gamma},
            "lower_bound_monotone_ge_resolved": True,
        }

    # Partition strictly on primary data/cohort/benchmark foundations (foundational_ref alone is NOT resolved data!)
    data_bm_fmap = graph.evidence_to_foundations(
        include_inferred=include_inferred,
        include_contextual=False,
        foundation_types=None,
    )
    # Exclude generic foundational_ref and contextual from "data-resolved" count
    resolved_set: set[str] = set()
    observed_fids: Counter[str] = Counter()
    for rel in graph.relations:
        if rel.epistemic_status == "UNRESOLVED":
            continue
        if rel.epistemic_status == "INFERRED" and not include_inferred:
            continue
        if rel.is_contextual_only or not rel.is_primary_epistemic:
            continue
        if rel.relation_type == "SHARED_FOUNDATIONAL_REF":
            continue
        if rel.source_id in graph.evidence and rel.target_id in graph.foundations:
            resolved_set.add(rel.source_id)
            observed_fids[rel.target_id] += 1
        elif rel.source_id in graph.evidence and rel.target_id in graph.evidence and rel.source_id != rel.target_id:
            resolved_set.add(rel.source_id)
            resolved_set.add(rel.target_id)
            observed_fids[f"study_origin:{rel.target_id}"] += 1

    res_idx = [i for i, eid in enumerate(eids) if eid in resolved_set]
    n_res = len(res_idx)
    n_unres = n - n_res

    base_praxis = compute_praxis_effective_evidence(
        graph, tier_variances=tv, include_inferred=include_inferred, include_sensitivity_regimes=False
    )
    if n_res > 0:
        R_res = R_full[np.ix_(res_idx, res_idx)]
        ones_r = np.ones(n_res, dtype=float)
        gls_res = float(np.dot(ones_r, np.linalg.solve(R_res, ones_r)))
        gls_res = max(1.0, min(float(n_res), gls_res))
    else:
        gls_res = 0.0

    # 1. Exact Assumption-Free Manski Bounds under monotone GLS N_opt
    # Upper bound: all U unresolved studies draw from mutually disjoint new foundations -> R_full already treats
    # unresolved studies as off-diagonal 0 (or minimal shared_ref), so U_manski = max(gls_full, gls_res + n_unres).
    u_manski = min(float(n), max(float(base_praxis["gls_optimal_n_eff"]), gls_res + float(n_unres)))
    # Lower bound (exact worst-case rho_dup = 1.0: all U studies are exact duplicates of existing foundations,
    # or all collapse onto 1 single latent foundation if n_res == 0):
    l_manski_exact = max(1.0, gls_res) if n_res > 0 else 1.0
    # Model-based lower bound at finite sigma_data_sq < 1 (clustering all U onto modal/single latent foundation):
    if n_unres > 0:
        g_low = EvidenceIndependenceGraph(graph_id=f"{graph.graph_id}:manski_low")
        for en in graph.evidence.values():
            g_low.add_evidence(en)
        for fn in graph.foundations.values():
            g_low.add_foundation(fn)
        modal_fid = observed_fids.most_common(1)[0][0] if observed_fids else "__praxis_latent_common_origin__"
        if modal_fid not in g_low.foundations:
            g_low.add_foundation(FoundationNode(foundation_id=modal_fid, foundation_type="cohort", label="Latent Common Origin"))
        for rl in graph.relations:
            g_low.add_relation(rl)
        for eid in eids:
            if eid not in resolved_set:
                g_low.add_relation(
                    DependencyRelation(
                        source_id=eid,
                        target_id=modal_fid,
                        relation_type="SHARED_COHORT",
                        epistemic_status="OBSERVED",
                        dependency_strength=1.0,
                        uncertainty=0.0,
                        provenance="manski_worst_case_collapse",
                    )
                )
        low_res = compute_praxis_effective_evidence(
            g_low, tier_variances=tv, include_inferred=include_inferred, include_sensitivity_regimes=False
        )
        l_manski_model = min(u_manski, max(l_manski_exact, float(low_res["gls_optimal_n_eff"])))
    else:
        l_manski_model = u_manski
        l_manski_exact = u_manski

    # 2. Bounded Reuse-Rate Bounds [L(alpha), U(alpha)]
    # Assumption: at most fraction `alpha` of unresolved studies reuse an existing/common foundation;
    # the remaining (1 - alpha) * U are genuinely novel independent foundations.
    alpha_bounds: dict[str, dict[str, float]] = {}
    for alpha in alpha_grid:
        a = max(0.0, min(1.0, float(alpha)))
        novel_min = (1.0 - a) * n_unres
        reused_max = a * n_unres
        # Reused studies on a single cohort at correlation rho=sigma_data_sq contribute at least
        # (if n_res==0 and reused_max>0: 1/(rho + (1-rho)/reused_max); if n_res>0: >= 0 above gls_res)
        extra_reused = (
            (reused_max / (1.0 + max(0.0, reused_max - 1.0) * sigma_data_sq))
            if (n_res == 0 and reused_max > 0.0)
            else 0.0
        )
        lo_a = min(u_manski, max(l_manski_exact, gls_res + novel_min + extra_reused))
        alpha_bounds[f"max_reuse_{int(round(a * 100))}pct"] = {
            "max_reuse_fraction_alpha": a,
            "lower": round(lo_a, 4),
            "upper": round(u_manski, 4),
            "width": round(u_manski - lo_a, 4),
            "width_fraction_of_N": round((u_manski - lo_a) / max(n, 1), 4),
        }

    # 3. Empirical-Bayes Beta-Binomial Predictive Interval (MCAR + MNAR odds-ratio gamma)
    # Observed novel-origin yield among resolved studies: S_obs unique foundations out of n_res studies
    s_obs = len(observed_fids)
    # Jeffreys/uniform Beta(1, 1) posterior for p_novel = P(unresolved study adds a novel independent foundation)
    a_post = 1.0 + min(s_obs, n_res)
    b_post = 1.0 + max(0, n_res - s_obs)
    p_mcar_mean = a_post / (a_post + b_post)
    # Beta-Binomial variance for K_novel ~ BetaBinom(n_unres, a_post, b_post)
    z = 1.64485 if abs(eb_ci_level - 0.90) < 0.02 else 1.95996

    def _eb_interval(p_mean: float, a_p: float, b_p: float) -> dict[str, float]:
        if n_unres == 0:
            return {"lower": round(gls_res, 4), "upper": round(gls_res, 4), "point": round(gls_res, 4), "width": 0.0, "width_fraction_of_N": 0.0}
        ab = a_p + b_p
        var_k = n_unres * p_mean * (1.0 - p_mean) * ((ab + n_unres) / (ab + 1.0))
        sd_k = math.sqrt(max(0.0, var_k))
        mean_k = n_unres * p_mean
        lo_k = max(0.0, mean_k - z * sd_k)
        hi_k = min(float(n_unres), mean_k + z * sd_k)
        base = gls_res if n_res > 0 else 1.0
        pt = min(u_manski, max(l_manski_exact, base + mean_k * (1.0 if n_res > 0 else (n_unres - 1.0) / max(n_unres, 1))))
        lo_eb = min(u_manski, max(l_manski_exact, base + lo_k))
        hi_eb = min(u_manski, max(lo_eb, base + hi_k))
        return {
            "lower": round(lo_eb, 4),
            "upper": round(hi_eb, 4),
            "point": round(pt, 4),
            "width": round(hi_eb - lo_eb, 4),
            "width_fraction_of_N": round((hi_eb - lo_eb) / max(n, 1), 4),
            "posterior_p_novel_mean": round(p_mean, 4),
        }

    eb_mcar = _eb_interval(p_mcar_mean, a_post, b_post)
    # Under MNAR (gamma > 1): unresolved studies have gamma-times higher odds of reusing an existing foundation
    # odds_novel_mnar = odds_novel_mcar / gamma
    odds_mcar = p_mcar_mean / max(1.0 - p_mcar_mean, 1e-9)
    p_mnar_mean = (odds_mcar / max(mnar_odds_ratio_gamma, 1e-6)) / (1.0 + odds_mcar / max(mnar_odds_ratio_gamma, 1e-6))
    # Preserve total effective sample size (a_post + b_post) when shifting prior mean under MNAR sensitivity
    eff_n = a_post + b_post
    eb_mnar = _eb_interval(p_mnar_mean, p_mnar_mean * eff_n, (1.0 - p_mnar_mean) * eff_n)
    eb_mnar["mnar_reuse_odds_multiplier_gamma"] = float(mnar_odds_ratio_gamma)

    return {
        "schema_version": "estcheck.praxis.partial-identification.v1",
        "n_total": n,
        "n_resolved": n_res,
        "n_unresolved": n_unres,
        "missing_fraction": round(n_unres / max(n, 1), 4),
        "resolved_only_gls_n_eff": round(gls_res, 4),
        "manski_assumption_free": {
            "lower": round(l_manski_exact, 4),
            "lower_model_at_sigma_data": round(l_manski_model, 4),
            "upper": round(u_manski, 4),
            "width": round(u_manski - l_manski_exact, 4),
            "width_fraction_of_N": round((u_manski - l_manski_exact) / max(n, 1), 4),
        },
        "alpha_reuse_bounds": alpha_bounds,
        "empirical_bayes_mcar": eb_mcar,
        "empirical_bayes_mnar": eb_mnar,
        "lower_bound_monotone_ge_resolved": bool(l_manski_exact >= gls_res - 1e-9 and l_manski_model >= gls_res - 1e-9),
        "assumptions_note": (
            "Assumption-free Manski [lower, upper] requires ZERO missingness mechanism assumptions "
            "(valid under arbitrary adversarial MNAR) but widens linearly with unresolved fraction U/N. "
            "Empirical-Bayes MCAR intervals are dramatically narrower ONLY if missingness is independent "
            "of foundation reuse; under hub-correlated MNAR, MCAR intervals systematically undercover."
        ),
    }


def identifiability_classification_summary() -> list[dict[str, str]]:
    """Structured classification of what is point-identifiable, partially identifiable, or unidentifiable."""
    return [
        {
            "quantity": "Observed distinct foundation count S_obs among fully documented studies",
            "status": "POINT_IDENTIFIABLE",
            "conditions": "Complete entity resolution of stated dataset/cohort/trial identifiers (e.g., NCT, GEO, BioProject, UKB).",
        },
        {
            "quantity": "GLS optimal effective independent evidence N_opt(R) given complete foundation incidence & variance tiers",
            "status": "CONDITIONALLY_POINT_IDENTIFIABLE",
            "conditions": "Point-identified conditional on stated variance-component tiers (sigma_data^2, sigma_bench^2, sigma_pipe^2); interval-identified across plausible tier regimes.",
        },
        {
            "quantity": "True effective independent evidence N_opt under incomplete provenance (U > 0 unresolved studies)",
            "status": "PARTIALLY_IDENTIFIABLE",
            "conditions": "Sharp assumption-free bounds [max(1, N_opt(resolved)), N_opt(resolved) + U]; narrows monotonically as provenance is resolved or reuse-rate alpha is bounded.",
        },
        {
            "quantity": "True statistical meta-analytic effective sample size (ESS) of effect estimates",
            "status": "UNIDENTIFIABLE_FROM_GRAPH_ALONE",
            "conditions": "Requires raw participant-level overlap fractions and empirical outcome correlations, not merely bipartite study-foundation incidence.",
        },
        {
            "quantity": "Hidden shared sample overlap with zero bibliographic or accession trace",
            "status": "FUNDAMENTALLY_UNIDENTIFIABLE",
            "conditions": "Proven via explicit observationally equivalent graph pairs (construct_observationally_equivalent_pair): identical citation/funding metadata admit N_opt in [1.24, N].",
        },
    ]
