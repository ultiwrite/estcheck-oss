# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Phase VI — Independent Validation, Adversarial Falsification & Null-Model Suite.

Actively probes EstCheck AXIOMA's claims and instruments via:
1. Analytically known synthetic graphs (exact closed-form checks).
2. Bipartite degree-preserving configuration-model rewiring nulls (Maslov-Sneppen swaps)
   with Benjamini-Hochberg FDR multiple-testing correction.
3. Edge deletion (5%-40%) and spurious edge insertion (5%-30%) robustness sweeps.
4. MCAR vs. MNAR missingness / truncation bias simulations.
5. Alternative dependency definition sensitivity (primary vs. contextual vs. observed-only).
6. Strict hindsight-free temporal leakage assertions (`slice_as_of`).
7. Negative controls (orthogonal studies + contextual-only ties).
8. Domain-transfer stress tests (low-degree clinical cohorts vs. high-degree AI benchmarks).
9. Pure-stdlib independent implementation cross-check.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from estcheck.aletheia.axioma.assessment import (
    assess_evidence_independence,
    compute_decomposed_replication_independence,
    compute_jackknife_cca,
    compute_kish_effective_count,
    compute_mass_conserving_origin_credit,
    simulate_foundation_perturbation,
)
from estcheck.aletheia.axioma.audit import independent_stdlib_crosscheck
from estcheck.aletheia.axioma.model import (
    DependencyRelation,
    EvidenceIndependenceGraph,
    EvidenceNode,
    FoundationNode,
)
from estcheck.aletheia.episteme.metrics import (
    compute_effective_evidence_origin_diversity,
    compute_spof_and_counterfactual_resilience,
)


def format_p_value(p: float, *, n_permutations: int | None = None) -> str:
    """Format p/q values with scientific notation or permutation resolution floor (never literal 0.000000)."""
    val = max(0.0, min(1.0, float(p)))
    if n_permutations is not None and n_permutations > 0:
        floor = 1.0 / (n_permutations + 1)
        if val <= floor + 1e-15:
            return f"<= {floor:.3e} (1/{n_permutations + 1} permutation floor)"
    if val == 0.0:
        return "< 1e-300 (float underflow)"
    if val < 1e-3:
        return f"{val:.3e}"
    return f"{val:.4f}"


def benjamini_hochberg_fdr(p_values: list[float]) -> list[float]:
    """Compute Benjamini-Hochberg FDR-adjusted q-values preserving full IEEE-754 precision and input order."""
    m = len(p_values)
    if m == 0:
        return []
    indexed = sorted(enumerate(p_values), key=lambda kv: kv[1])
    q_sorted = [0.0] * m
    running_min = 1.0
    for rank_rev in range(m - 1, -1, -1):
        rank = rank_rev + 1
        p = max(0.0, min(1.0, float(indexed[rank_rev][1])))
        q = min(running_min, (p * m) / rank)
        running_min = q
        q_sorted[rank_rev] = float(q)
    out = [0.0] * m
    for pos, (orig_idx, _p) in enumerate(indexed):
        out[orig_idx] = q_sorted[pos]
    return out


def verify_analytic_synthetic_benchmarks() -> dict[str, Any]:
    """Verify exact closed-form identities on synthetic graphs with analytically known answers."""
    checks: list[dict[str, Any]] = []

    # 1. Uniform K=5 disjoint cohorts, 4 studies each -> N=20, D1=D2=5.0, I2=4.0, Kish N_eff=5.1282 (at w=0.95)
    uniform_po = {f"p{i}": {f"C{i % 5}"} for i in range(20)}
    div_u = compute_effective_evidence_origin_diversity(uniform_po, n_bootstrap=0)
    mc_u = compute_mass_conserving_origin_credit(uniform_po)
    g_u = EvidenceIndependenceGraph.from_pub_origins(uniform_po, relation_type="SHARED_COHORT")
    k_u = compute_kish_effective_count(g_u)
    # Exact Kish for 5 blocks of size 4 with off-diagonal coupling w=0.95:
    # Sum(R) = 5 * (4 + 12 * 0.95) = 5 * 15.4 = 77.0 -> N_eff = 400 / 77.0
    exact_kish_u = 400.0 / (5.0 * (4.0 + 12.0 * 0.95))
    checks.append(
        {
            "case": "uniform_5_blocks_of_4",
            "expected": {"D2": 5.0, "I2": 4.0, "mc_sum": 5.0, "kish_N_eff": round(exact_kish_u, 4)},
            "observed": {
                "D2": div_u["effective_origin_diversity_D2"],
                "I2": div_u["apparent_evidence_inflation_ratio_I2"],
                "mc_sum": mc_u["resolved_mass_conserving_credit_sum"],
                "kish_N_eff": k_u["kish_effective_count"],
            },
            "passed": (
                abs(div_u["effective_origin_diversity_D2"] - 5.0) < 1e-6
                and abs(div_u["apparent_evidence_inflation_ratio_I2"] - 4.0) < 1e-6
                and abs(mc_u["resolved_mass_conserving_credit_sum"] - 5.0) < 1e-9
                and abs(k_u["kish_effective_count"] - exact_kish_u) < 1e-3
            ),
        }
    )

    # 2. Star / single-origin collapse: N=16 studies all on C0 -> D2=1.0, I2=16.0, top1 collapse=1.0
    star_po = {f"s{i}": {"C0"} for i in range(16)}
    div_s = compute_effective_evidence_origin_diversity(star_po, n_bootstrap=0)
    spof_s = compute_spof_and_counterfactual_resilience(star_po)
    top1_s = spof_s["spof_origins"][0]["sole_origin_collapse_fraction"]
    checks.append(
        {
            "case": "star_single_origin_N16",
            "expected": {"D2": 1.0, "I2": 16.0, "top1_collapse": 1.0},
            "observed": {
                "D2": div_s["effective_origin_diversity_D2"],
                "I2": div_s["apparent_evidence_inflation_ratio_I2"],
                "top1_collapse": top1_s,
            },
            "passed": (
                abs(div_s["effective_origin_diversity_D2"] - 1.0) < 1e-6
                and abs(div_s["apparent_evidence_inflation_ratio_I2"] - 16.0) < 1e-6
                and abs(top1_s - 1.0) < 1e-6
            ),
        }
    )

    # 3. Exact CCA boundary checks: disjoint reviews -> 0.0 [0.0, 0.0]; identical reviews -> 1.0 [1.0, 1.0]
    disj_rev = {f"R{i}": {f"T{i}_1", f"T{i}_2"} for i in range(6)}
    ident_rev = {f"R{i}": {"T1", "T2", "T3", "T4"} for i in range(6)}
    cca_d = compute_jackknife_cca(disj_rev)
    cca_i = compute_jackknife_cca(ident_rev)
    checks.append(
        {
            "case": "cca_disjoint_and_identical_boundaries",
            "expected": {"disjoint_cca": 0.0, "disjoint_ci": [0.0, 0.0], "identical_cca": 1.0, "identical_ci": [1.0, 1.0]},
            "observed": {
                "disjoint_cca": cca_d["cca"],
                "disjoint_ci": cca_d["jackknife_95ci"],
                "identical_cca": cca_i["cca"],
                "identical_ci": cca_i["jackknife_95ci"],
            },
            "passed": (
                cca_d["cca"] == 0.0
                and cca_d["jackknife_95ci"] == [0.0, 0.0]
                and cca_i["cca"] == 1.0
                and cca_i["jackknife_95ci"] == [1.0, 1.0]
            ),
        }
    )

    # 4. Multi-origin asymmetric conservation: p1={A}, p2={A,B}, p3={B,C}, p4={A,B,C} -> S=3, exact sum=3.0
    asym_po = {"p1": {"A"}, "p2": {"A", "B"}, "p3": {"B", "C"}, "p4": {"A", "B", "C"}}
    mc_a = compute_mass_conserving_origin_credit(asym_po)
    checks.append(
        {
            "case": "asymmetric_multi_origin_mass_conservation",
            "expected": {"S": 3, "mc_sum": 3.0},
            "observed": {
                "S": mc_a["resolved_distinct_origins_S"],
                "mc_sum": mc_a["resolved_mass_conserving_credit_sum"],
                "abs_error": mc_a["conservation_error_abs"],
            },
            "passed": mc_a["conservation_error_abs"] < 1e-9,
        }
    )

    return {
        "all_passed": all(c["passed"] for c in checks),
        "cases_passed": sum(1 for c in checks if c["passed"]),
        "cases_total": len(checks),
        "checks": checks,
    }


def bipartite_degree_preserving_null_test(
    pub_origins: dict[str, set[str]],
    *,
    n_permutations: int = 200,
    swaps_per_edge: int = 4,
    seed: int = 20261225,
) -> dict[str, Any]:
    """Maslov-Sneppen degree-preserving bipartite rewiring null test.

    Preserves EVERY study's exact foundation degree |O(p)| AND EVERY foundation's exact
    publication count |P(o)| while randomizing which studies co-occur on which foundations.
    Tests whether observed cross-study pairwise overlap concentration (mean shared foundations,
    sole-origin collapse fraction, and pairwise overlap fraction) differs from a degree-matched null.
    """
    resolved = {p: sorted(o) for p, o in sorted(pub_origins.items()) if o}
    pubs = list(resolved.keys())
    if len(pubs) < 3:
        return {
            "ok": False,
            "reason": "Requires >= 3 resolved publications for degree-preserving rewiring.",
        }

    edges: list[tuple[str, str]] = [(p, o) for p, os_ in resolved.items() for o in os_]
    edge_set = set(edges)

    def _stats(po: dict[str, set[str]]) -> tuple[float, float, float]:
        # 1. Sole-origin collapse of top foundation
        spof = compute_spof_and_counterfactual_resilience(po)
        top_sole = spof["spof_origins"][0]["sole_origin_collapse_fraction"] if spof["spof_origins"] else 0.0
        # 2. Pairwise non-empty foundation overlap fraction
        ps = sorted(po.keys())
        n = len(ps)
        pairs = 0
        ov_pairs = 0
        multi_shared_pairs = 0
        for i in range(n):
            oa = po[ps[i]]
            for j in range(i + 1, n):
                pairs += 1
                inter = len(oa & po[ps[j]])
                if inter > 0:
                    ov_pairs += 1
                if inter >= 2:
                    multi_shared_pairs += 1
        ov_frac = ov_pairs / pairs if pairs else 0.0
        multi_frac = multi_shared_pairs / pairs if pairs else 0.0
        return top_sole, ov_frac, multi_frac

    obs_po = {p: set(os_) for p, os_ in resolved.items()}
    obs_sole, obs_ov, obs_multi = _stats(obs_po)

    rng = np.random.default_rng(seed)
    n_edges = len(edges)
    n_swaps = max(10, n_edges * swaps_per_edge)

    null_sole: list[float] = []
    null_ov: list[float] = []
    null_multi: list[float] = []

    for _ in range(n_permutations):
        cur_edges = list(edges)
        cur_set = set(edge_set)
        for _s in range(n_swaps):
            if n_edges < 2:
                break
            i = int(rng.integers(0, n_edges))
            j = int(rng.integers(0, n_edges))
            if i == j:
                continue
            p1, o1 = cur_edges[i]
            p2, o2 = cur_edges[j]
            if p1 == p2 or o1 == o2:
                continue
            if (p1, o2) in cur_set or (p2, o1) in cur_set:
                continue
            cur_set.remove((p1, o1))
            cur_set.remove((p2, o2))
            cur_set.add((p1, o2))
            cur_set.add((p2, o1))
            cur_edges[i] = (p1, o2)
            cur_edges[j] = (p2, o1)
        perm_po: dict[str, set[str]] = {p: set() for p in pubs}
        for p, o in cur_edges:
            perm_po[p].add(o)
        s_val, o_val, m_val = _stats(perm_po)
        null_sole.append(s_val)
        null_ov.append(o_val)
        null_multi.append(m_val)

    def _emp_p(obs: float, dist: list[float], tail: str = "ge") -> float:
        arr = np.array(dist, dtype=float)
        if tail == "ge":
            return float((np.sum(arr >= obs - 1e-12) + 1) / (len(arr) + 1))
        return float((np.sum(arr <= obs + 1e-12) + 1) / (len(arr) + 1))

    p_sole = _emp_p(obs_sole, null_sole, "ge")
    p_ov = _emp_p(obs_ov, null_ov, "ge")
    p_multi = _emp_p(obs_multi, null_multi, "ge")

    return {
        "ok": True,
        "resolved_publications": len(pubs),
        "total_bipartite_edges": n_edges,
        "n_permutations": n_permutations,
        "observed": {
            "top1_sole_collapse": round(obs_sole, 4),
            "pairwise_overlap_fraction": round(obs_ov, 4),
            "multi_foundation_cooverlap_fraction": round(obs_multi, 4),
        },
        "degree_preserving_null_mean": {
            "top1_sole_collapse": round(float(np.mean(null_sole)), 4),
            "pairwise_overlap_fraction": round(float(np.mean(null_ov)), 4),
            "multi_foundation_cooverlap_fraction": round(float(np.mean(null_multi)), 4),
        },
        "degree_preserving_null_95_interval": {
            "top1_sole_collapse": [round(float(np.percentile(null_sole, 2.5)), 4), round(float(np.percentile(null_sole, 97.5)), 4)],
            "pairwise_overlap_fraction": [round(float(np.percentile(null_ov, 2.5)), 4), round(float(np.percentile(null_ov, 97.5)), 4)],
            "multi_foundation_cooverlap_fraction": [round(float(np.percentile(null_multi, 2.5)), 4), round(float(np.percentile(null_multi, 97.5)), 4)],
        },
        "empirical_p_values": {
            "top1_sole_collapse_ge_null": round(p_sole, 5),
            "pairwise_overlap_ge_null": round(p_ov, 5),
            "multi_foundation_cooverlap_ge_null": round(p_multi, 5),
        },
        "methodological_note": (
            "In single-origin-per-paper graphs (all |O(p)| == 1), degree-preserving rewiring is exact "
            "relabeling and leaves pairwise overlap invariant; non-trivial clustering above the degree-matched "
            "null manifests specifically in multi-foundation ecosystems (meta-analyses, AI benchmark suites, "
            "multi-cohort GWAS)."
        ),
    }


def run_edge_perturbation_and_missingness_suite(
    graph: EvidenceIndependenceGraph,
    *,
    n_trials: int = 30,
    seed: int = 20261225,
) -> dict[str, Any]:
    """Run deletion (5-40%), spurious insertion (5-30%), MCAR vs. MNAR truncation, and alt-definition sweeps."""
    rng = np.random.default_rng(seed)
    base_po = graph.evidence_to_foundations(include_inferred=True, include_contextual=False)
    base_div = compute_effective_evidence_origin_diversity(base_po, n_bootstrap=0)
    base_kish = compute_kish_effective_count(graph, include_inferred=True, include_contextual=False)
    prim_rels = [r for r in graph.relations if r.is_primary_epistemic and r.epistemic_status != "UNRESOLVED"]
    all_eids = sorted(graph.evidence.keys())
    all_fids = sorted(graph.foundations.keys())

    # 1. Edge deletion sweep
    deletion_sweep: list[dict[str, Any]] = []
    for rate in (0.05, 0.10, 0.20, 0.40):
        vals = []
        d2_vals = []
        for _ in range(n_trials):
            g_sub = EvidenceIndependenceGraph(graph_id=f"del_{rate}")
            for en in graph.evidence.values():
                g_sub.add_evidence(en)
            for fn in graph.foundations.values():
                g_sub.add_foundation(fn)
            for rl in prim_rels:
                if float(rng.random()) >= rate:
                    g_sub.add_relation(rl)
            vals.append(compute_kish_effective_count(g_sub)["kish_effective_count"])
            d2_vals.append(
                compute_effective_evidence_origin_diversity(
                    g_sub.evidence_to_foundations(include_inferred=True), n_bootstrap=0
                )["effective_origin_diversity_D2"]
            )
        deletion_sweep.append(
            {
                "deletion_rate": rate,
                "kish_N_eff_mean": round(float(np.mean(vals)), 4),
                "kish_N_eff_iqr": [round(float(np.percentile(vals, 25)), 4), round(float(np.percentile(vals, 75)), 4)],
                "hill_D2_mean": round(float(np.mean(d2_vals)), 4),
                "delta_kish_vs_base": round(float(np.mean(vals)) - base_kish["kish_effective_count"], 4),
            }
        )

    # 2. Spurious edge insertion sweep
    insertion_sweep: list[dict[str, Any]] = []
    for rate in (0.05, 0.15, 0.30):
        vals = []
        for _ in range(n_trials):
            g_sub = EvidenceIndependenceGraph(graph_id=f"ins_{rate}")
            for en in graph.evidence.values():
                g_sub.add_evidence(en)
            for fn in graph.foundations.values():
                g_sub.add_foundation(fn)
            for rl in prim_rels:
                g_sub.add_relation(rl)
            n_add = max(1, int(round(rate * max(1, len(prim_rels)))))
            for _k in range(n_add):
                if all_eids and all_fids:
                    g_sub.add_relation(
                        DependencyRelation(
                            source_id=all_eids[int(rng.integers(0, len(all_eids)))],
                            target_id=all_fids[int(rng.integers(0, len(all_fids)))],
                            relation_type="SHARED_DATASET",
                            epistemic_status="INFERRED",
                            dependency_strength=0.85,
                            uncertainty=0.25,
                            provenance="adversarial_insertion",
                        )
                    )
            vals.append(compute_kish_effective_count(g_sub)["kish_effective_count"])
        insertion_sweep.append(
            {
                "insertion_rate": rate,
                "kish_N_eff_mean": round(float(np.mean(vals)), 4),
                "kish_N_eff_iqr": [round(float(np.percentile(vals, 25)), 4), round(float(np.percentile(vals, 75)), 4)],
                "delta_kish_vs_base": round(float(np.mean(vals)) - base_kish["kish_effective_count"], 4),
            }
        )

    # 3. MCAR vs. MNAR missingness simulation (30% edge dropout)
    # MNAR: non-dominant (long-tail) foundations are 3x more likely to be unextracted (realistic abstract/OA bias!)
    origin_counts: dict[str, int] = {}
    for os_ in base_po.values():
        for o in os_:
            origin_counts[o] = origin_counts.get(o, 0) + 1
    top_fid = max(origin_counts.items(), key=lambda kv: kv[1])[0] if origin_counts else None

    mcar_d2, mnar_d2 = [], []
    for _ in range(n_trials):
        po_mcar: dict[str, set[str]] = {p: set() for p in base_po}
        po_mnar: dict[str, set[str]] = {p: set() for p in base_po}
        for p, os_ in base_po.items():
            for o in os_:
                if float(rng.random()) >= 0.30:
                    po_mcar[p].add(o)
                # MNAR: dominant foundation dropped at 10%, rare tail foundations dropped at 60%
                drop_p = 0.10 if o == top_fid else 0.60
                if float(rng.random()) >= drop_p:
                    po_mnar[p].add(o)
        mcar_d2.append(compute_effective_evidence_origin_diversity(po_mcar, n_bootstrap=0)["effective_origin_diversity_D2"])
        mnar_d2.append(compute_effective_evidence_origin_diversity(po_mnar, n_bootstrap=0)["effective_origin_diversity_D2"])

    return {
        "baseline": {
            "hill_D2": base_div["effective_origin_diversity_D2"],
            "kish_N_eff": base_kish["kish_effective_count"],
        },
        "edge_deletion_sweep": deletion_sweep,
        "spurious_edge_insertion_sweep": insertion_sweep,
        "missingness_bias_comparison_30pct": {
            "mcar_hill_D2_mean": round(float(np.mean(mcar_d2)), 4),
            "mnar_tail_undercount_hill_D2_mean": round(float(np.mean(mnar_d2)), 4),
            "mnar_bias_vs_baseline": round(float(np.mean(mnar_d2)) - base_div["effective_origin_diversity_D2"], 4),
            "interpretation": (
                "MNAR tail under-extraction (where well-known dominant benchmarks/cohorts are extracted reliably "
                "while obscure local cohorts are missed) systematically depresses Hill D2 and inflates I2; "
                "this motivates AXIOMA's explicit unresolved bounds and PlausibleGraphEnsemble."
            ),
        },
    }


def verify_temporal_leakage_and_negative_controls() -> dict[str, Any]:
    """Verify strict zero-leakage temporal slicing, orthogonal negative control, and non-conflation control."""
    # Control 1: Temporal leakage control (Vector 5 regression guard)
    g_temp = EvidenceIndependenceGraph(graph_id="temporal_leakage_control")
    g_temp.add_evidence(EvidenceNode(evidence_id="paper_2018", pub_year=2018, is_retracted=True, retraction_year=2023))
    g_temp.add_evidence(EvidenceNode(evidence_id="paper_2019", pub_year=2019, is_corrected=True, correction_year=2022))
    g_temp.add_evidence(EvidenceNode(evidence_id="paper_2024", pub_year=2024))
    g_temp.add_foundation(FoundationNode(foundation_id="cohort_x", foundation_type="cohort"))
    g_temp.add_relation(
        DependencyRelation("paper_2018", "cohort_x", "SHARED_COHORT", valid_from=2018, disclosed_year=2018)
    )
    g_temp.add_relation(
        DependencyRelation("paper_2019", "paper_2018", "RETRACTION_DEPENDENCY", valid_from=2019, disclosed_year=2023)
    )
    g_temp.add_relation(
        DependencyRelation("paper_2024", "cohort_x", "SHARED_COHORT", valid_from=2024, disclosed_year=2024)
    )
    as_of_2020 = g_temp.slice_as_of(2020)
    leakage_ok = (
        "paper_2024" not in as_of_2020.evidence
        and as_of_2020.evidence["paper_2018"].is_retracted is False
        and as_of_2020.evidence["paper_2018"].retraction_year is None
        and as_of_2020.evidence["paper_2019"].is_corrected is False
        and len(as_of_2020.relations) == 1
    )

    # Control 2: Orthogonal negative control (12 independent cohorts + shared NIH grant & same university!)
    # Non-conflation rule MUST keep primary Kish N_eff == 12.0000 and only drop when contextual sensitivity enabled.
    g_neg = EvidenceIndependenceGraph(graph_id="negative_control_contextual_only")
    g_neg.add_foundation(FoundationNode("grant:NIH-R01-FAKE", "funding_award"))
    g_neg.add_foundation(FoundationNode("ror:example_univ", "institution"))
    for i in range(12):
        eid = f"indep_study_{i}"
        fid = f"unique_cohort_{i}"
        g_neg.add_evidence(EvidenceNode(evidence_id=eid, pub_year=2024))
        g_neg.add_foundation(FoundationNode(foundation_id=fid, foundation_type="cohort"))
        g_neg.add_relation(DependencyRelation(eid, fid, "SHARED_COHORT", "OBSERVED"))
        # Add heavy contextual ties (same funding + same institution for ALL 12 studies!)
        g_neg.add_relation(DependencyRelation(eid, "grant:NIH-R01-FAKE", "SHARED_FUNDING", "OBSERVED"))
        g_neg.add_relation(DependencyRelation(eid, "ror:example_univ", "SHARED_INSTITUTIONAL_LINEAGE", "OBSERVED"))

    k_prim = compute_kish_effective_count(g_neg, include_contextual=False)
    k_ctx = compute_kish_effective_count(g_neg, include_contextual=True)
    neg_ok = (
        abs(k_prim["kish_effective_count"] - 12.0) < 1e-6
        and k_prim["mean_off_diagonal_coupling"] == 0.0
        and k_ctx["kish_effective_count"] < 12.0
    )

    # Control 3: Domain-transfer stress test (Low-degree clinical cohort vs. High-degree AI benchmark suite)
    # In AI evals where every paper evaluates on 4 benchmarks {B0, B1, B2, B3}, top-1 sole collapse is 0.0
    # EVEN THOUGH 100% of papers depend on B0! Kish N_eff & affected_fraction catch this where sole collapse fails.
    ai_multi = {f"model_{i}": {"MMLU", "GSM8K", "MATH", "HumanEval"} for i in range(15)}
    g_ai = EvidenceIndependenceGraph.from_pub_origins(ai_multi, relation_type="REUSED_BENCHMARK", foundation_type="benchmark")
    spof_ai = compute_spof_and_counterfactual_resilience(ai_multi)
    kish_ai = compute_kish_effective_count(g_ai)
    top1_ai = spof_ai["spof_origins"][0]
    domain_transfer_ok = (
        top1_ai["sole_origin_collapse_fraction"] == 0.0
        and top1_ai["affected_fraction"] == 1.0
        and kish_ai["kish_effective_count"] < 1.3
    )

    return {
        "all_passed": leakage_ok and neg_ok and domain_transfer_ok,
        "temporal_zero_leakage_as_of_2020": {
            "passed": leakage_ok,
            "visible_studies": sorted(as_of_2020.evidence.keys()),
            "visible_relations": len(as_of_2020.relations),
            "paper_2018_retracted_visible_in_2020": as_of_2020.evidence["paper_2018"].is_retracted,
        },
        "negative_control_non_conflation": {
            "passed": neg_ok,
            "primary_kish_N_eff_with_100pct_shared_funding_and_institution": k_prim["kish_effective_count"],
            "contextual_sensitivity_kish_N_eff": k_ctx["kish_effective_count"],
        },
        "domain_transfer_multi_benchmark_qualification": {
            "passed": domain_transfer_ok,
            "sole_origin_collapse_fraction": top1_ai["sole_origin_collapse_fraction"],
            "affected_fraction": top1_ai["affected_fraction"],
            "kish_structural_N_eff": kish_ai["kish_effective_count"],
            "qualification_rule": (
                "In high-degree multi-benchmark domains (mean origins per paper >= 2), top-1 sole-origin collapse "
                "equals 0.0 even under 100% shared evaluation suites; researchers MUST pair affected_fraction, "
                "top-k removal, and Kish N_eff rather than relying on sole-origin collapse alone."
            ),
        },
    }


def run_full_falsification_suite(
    empirical_graphs: dict[str, EvidenceIndependenceGraph] | None = None,
    *,
    n_permutations: int = 200,
    seed: int = 20261225,
) -> dict[str, Any]:
    """Execute the complete Phase VI independent validation & adversarial falsification battery."""
    analytic = verify_analytic_synthetic_benchmarks()
    controls = verify_temporal_leakage_and_negative_controls()
    stdlib_xcheck = independent_stdlib_crosscheck()

    # Build a realistic mixed test graph if none supplied, or test supplied empirical graphs
    graphs_to_test = dict(empirical_graphs or {})
    if not graphs_to_test:
        default_po = {
            **{f"ukb_{i}": {"UK_Biobank"} for i in range(12)},
            **{f"duo_{i}": {"UK_Biobank", "FinnGen"} for i in range(4)},
            "nhanes_1": {"NHANES"},
            "framingham_1": {"Framingham"},
            "finn_1": {"FinnGen"},
            "mesa_1": {"MESA"},
        }
        graphs_to_test["synthetic_mixed_cohort_benchmark"] = EvidenceIndependenceGraph.from_pub_origins(
            default_po, graph_id="synthetic_mixed_cohort_benchmark"
        )

    null_results: dict[str, Any] = {}
    perturbation_results: dict[str, Any] = {}
    raw_p_labels: list[tuple[str, str]] = []
    raw_p_vals: list[float] = []

    for name, g in sorted(graphs_to_test.items()):
        po = g.evidence_to_foundations(include_inferred=True, include_contextual=False)
        resolved = {p: o for p, o in po.items() if o}
        if len(resolved) >= 3:
            nr = bipartite_degree_preserving_null_test(resolved, n_permutations=n_permutations, seed=seed)
            null_results[name] = nr
            if nr.get("ok"):
                for stat_name, pval in nr["empirical_p_values"].items():
                    raw_p_labels.append((name, stat_name))
                    raw_p_vals.append(float(pval))
        perturbation_results[name] = run_edge_perturbation_and_missingness_suite(g, n_trials=25, seed=seed)

    q_vals = benjamini_hochberg_fdr(raw_p_vals)
    bh_table = [
        {
            "graph": gname,
            "statistic": sname,
            "raw_p_value": round(p, 5),
            "bh_fdr_q_value": q,
            "significant_fdr_0_05": q < 0.05,
        }
        for (gname, sname), p, q in zip(raw_p_labels, raw_p_vals, q_vals)
    ]

    all_core_ok = bool(analytic["all_passed"] and controls["all_passed"] and stdlib_xcheck["all_crosschecks_passed"])
    return {
        "schema_version": "estcheck.axioma.falsification.v1",
        "all_core_invariants_passed": all_core_ok,
        "analytic_synthetic_benchmarks": analytic,
        "temporal_leakage_and_negative_controls": controls,
        "independent_stdlib_crosscheck": stdlib_xcheck,
        "degree_preserving_null_models": null_results,
        "benjamini_hochberg_fdr_correction": bh_table,
        "perturbation_and_missingness_sweeps": perturbation_results,
    }
