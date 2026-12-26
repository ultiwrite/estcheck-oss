# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Latent Common-Source Hierarchical Variance-Component Model & Monotone GLS Effective Evidence Count.

Fixes three mathematical defects identified in the Project PRAXIS adversarial audit of EstCheck v0.9.0:
1. Kish Majority-Cluster Drowning Paradox:
   Equal-weight Kish N_Kish(R) = N^2 / (1^T R 1) is NON-MONOTONE when adding correlated studies:
   for 100 UK Biobank studies (rho=0.95) + 1 completely independent FinnGen study, N_Kish drops
   from 2.00 down to 1.07 (erasing the independent replication!).
   By contrast, the Generalized Least Squares (GLS / BLUE) optimal-weighting effective evidence
   count N_opt(R) = 1^T R^{-1} 1 is STRICTLY MONOTONE NON-DECREASING under Schur complement
   expansion for ANY positive-definite correlation kernel R > 0, converges accurately to K
   independent foundations under arbitrary cluster imbalance (100 UKB + 1 FinnGen -> 2.05),
   and decomposes naive-aggregation drowning loss via Cauchy-Schwarz:
       Delta_drown(R) = N_opt(R) - N_Kish(R) >= 0.
2. Row-Normalization Distortion on Orthogonal Annotations:
   v0.9.0's single-vector L2 row normalization diluted primary SHARED_COHORT correlation
   (0.95 -> 0.8365) whenever unrelated distinct pipeline annotations (pipe:p1 vs pipe:p2) were
   attached to studies. Separating orthogonal variance tiers (data_cohort, benchmark_infra,
   method_pipeline, foundational_ref) with explicit variance shares summing strictly below 1.0
   guarantees R is strictly positive definite (min_eig >= sigma_eps_min^2 > 0) AND invariant
   under unrelated orthogonal metadata additions.
3. Transitive Derivative Undercounting:
   v0.9.0's rank-1 pairwise factor for direct study->study edges assigned R_13 = 0 along chains
   s3 -> s2 -> s1 (e.g., umbrella review -> meta-analysis -> primary cohort). Propagating
   root latent factors along directed derivative/ancestry DAGs with explicit hop attenuation
   captures transitive dependence faithfully.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from typing import Any

import numpy as np

from estcheck.aletheia.axioma.model import (
    EvidenceIndependenceGraph,
    FoundationNode,
)

# Orthogonal variance-component tier assignment for primary epistemic relation types.
# Contextual ties (SHARED_FUNDING, SHARED_INSTITUTIONAL_LINEAGE, SHARED_AUTHORSHIP) remain
# strictly excluded from primary epistemic tiers unless explicitly requested in sensitivity mode.
RELATION_TO_TIER: dict[str, str] = {
    "SHARED_COHORT": "data_cohort",
    "SHARED_DATASET": "data_cohort",
    "DERIVATIVE_EVIDENCE": "data_cohort",
    "CIRCULAR_SUPPORT": "data_cohort",
    "RETRACTION_DEPENDENCY": "data_cohort",
    "CORRECTION_DEPENDENCY": "method_pipeline",
    "REUSED_BENCHMARK": "benchmark_infra",
    "SHARED_EXPERIMENTAL_INFRASTRUCTURE": "benchmark_infra",
    "SHARED_ANALYTICAL_PIPELINE": "method_pipeline",
    "REUSED_METHOD_ASSUMPTION": "method_pipeline",
    "SHARED_FOUNDATIONAL_REF": "foundational_ref",
}

CONTEXTUAL_TIERS: dict[str, str] = {
    "SHARED_FUNDING": "contextual",
    "SHARED_INSTITUTIONAL_LINEAGE": "contextual",
    "SHARED_AUTHORSHIP": "contextual",
}

# Default hierarchical variance-component shares (sum = 0.94, guaranteeing idiosyncratic floor >= 0.06 > 0).
# Users are explicitly shown all three sensitivity regimes rather than a single uncalibrated magic constant.
DEFAULT_VARIANCE_TIERS: dict[str, float] = {
    "data_cohort": 0.80,
    "benchmark_infra": 0.08,
    "method_pipeline": 0.04,
    "foundational_ref": 0.02,
}

SENSITIVITY_REGIMES: dict[str, dict[str, float]] = {
    "low_coupling": {
        "data_cohort": 0.60,
        "benchmark_infra": 0.05,
        "method_pipeline": 0.02,
        "foundational_ref": 0.00,
    },
    "moderate_default": dict(DEFAULT_VARIANCE_TIERS),
    "high_coupling": {
        "data_cohort": 0.92,
        "benchmark_infra": 0.04,
        "method_pipeline": 0.02,
        "foundational_ref": 0.01,
    },
}


def _resolve_foundation_ancestry_map(
    graph: EvidenceIndependenceGraph,
    extra_ancestry_edges: list[tuple[str, str, float]] | None = None,
) -> dict[str, list[tuple[str, float]]]:
    """Map child foundation_id -> list of (parent_foundation_id, overlap_weight) pairs."""
    parents: dict[str, list[tuple[str, float]]] = defaultdict(list)
    seen: set[tuple[str, str]] = set()

    for fid, fnode in graph.foundations.items():
        pfid = getattr(fnode, "parent_foundation_id", None)
        if pfid and pfid != fid and (fid, str(pfid)) not in seen:
            parents[fid].append((str(pfid), 0.90))
            seen.add((fid, str(pfid)))

    for rel in graph.relations:
        if (
            rel.source_id in graph.foundations
            and rel.target_id in graph.foundations
            and rel.source_id != rel.target_id
            and rel.relation_type in ("DERIVATIVE_EVIDENCE", "SHARED_DATASET", "REUSED_BENCHMARK")
        ):
            key = (rel.source_id, rel.target_id)
            if key not in seen:
                parents[rel.source_id].append((rel.target_id, max(0.1, min(1.0, float(rel.dependency_strength)))))
                seen.add(key)

    if extra_ancestry_edges:
        for child, parent, ow in extra_ancestry_edges:
            if child != parent and (child, parent) not in seen:
                parents[child].append((parent, max(0.0, min(1.0, float(ow)))))
                seen.add((child, parent))

    return parents


def _expand_foundation_to_ancestors(
    fid: str,
    parents_map: dict[str, list[tuple[str, float]]],
    *,
    max_hops: int = 8,
) -> dict[str, float]:
    """Expand a foundation into root/ancestor latent factor weights without double-counting cycles."""
    best: dict[str, float] = {fid: 1.0}
    frontier: list[tuple[str, float, int]] = [(fid, 1.0, 0)]
    while frontier:
        cur, w, hop = frontier.pop(0)
        if hop >= max_hops:
            continue
        for par, ow in parents_map.get(cur, ()):
            nw = w * ow
            if nw > best.get(par, 0.0) + 1e-9:
                best[par] = nw
                frontier.append((par, nw, hop + 1))
    # Keep roots preferentially if all ancestors have full overlap, else retain weighted ancestor signature
    leaves_with_parents = {node for node in best if parents_map.get(node)}
    if len(best) > 1:
        roots = {node: wt for node, wt in best.items() if node not in leaves_with_parents}
        if roots:
            return roots
    return best


def build_hierarchical_variance_kernel(
    graph: EvidenceIndependenceGraph,
    *,
    tier_variances: dict[str, float] | None = None,
    include_inferred: bool = True,
    include_contextual: bool = False,
    contextual_variance: float = 0.05,
    transitive_hop_decay: float = 0.90,
    extra_ancestry_edges: list[tuple[str, str, float]] | None = None,
    foundation_weight_overrides: dict[str, float] | None = None,
) -> tuple[list[str], np.ndarray, dict[str, Any]]:
    """Build strictly positive-definite (PD) hierarchical latent common-source correlation kernel R.

    Mathematical guarantee:
      R = sum_{c in tiers} sigma_c^2 * (B_c B_c^T) + diag(1 - sum_c sigma_c^2 * ||B_c[i,:]||_2^2).
      Because sum_c sigma_c^2 <= 0.99 and ||B_c[i,:]||_2^2 <= 1, every diagonal residual satisfies
      sigma_{eps,i}^2 >= 1 - sum_c sigma_c^2 >= 0.01 > 0, so R is strictly PD (invertible!).

    Orthogonal invariance guarantee:
      Adding distinct annotations in tier c' (e.g. different software pipelines pipe:p1, pipe:p2)
      leaves all correlations induced by tier c != c' (e.g. SHARED_COHORT) EXACTLY unchanged.
    """
    eids = sorted(graph.evidence.keys())
    n = len(eids)
    if n == 0:
        return [], np.zeros((0, 0), dtype=float), {"resolved_indices": [], "active_foundations": {}, "tier_variances": {}}

    tiers = dict(DEFAULT_VARIANCE_TIERS if tier_variances is None else tier_variances)
    if include_contextual:
        tiers["contextual"] = float(contextual_variance)
    total_tier_var = sum(max(0.0, float(v)) for v in tiers.values())
    if total_tier_var >= 0.995:
        scale_down = 0.99 / total_tier_var
        tiers = {k: float(v) * scale_down for k, v in tiers.items()}

    f_overrides = foundation_weight_overrides or {}
    parents_map = _resolve_foundation_ancestry_map(graph, extra_ancestry_edges)
    idx = {eid: i for i, eid in enumerate(eids)}

    # tier -> eid -> factor_id -> strength in [0, 1]
    tier_factors: dict[str, dict[str, dict[str, float]]] = {t: defaultdict(dict) for t in tiers}
    # Direct study -> study derivative edges for transitive propagation
    direct_deriv_parents: dict[str, list[tuple[str, float, str]]] = defaultdict(list)
    active_primary_studies: set[str] = set()

    for rel in graph.relations:
        if rel.epistemic_status == "UNRESOLVED":
            continue
        if rel.epistemic_status == "INFERRED" and not include_inferred:
            continue
        if rel.is_contextual_only:
            if not include_contextual:
                continue
            tier = "contextual"
        else:
            if not rel.is_primary_epistemic:
                continue
            tier = RELATION_TO_TIER.get(rel.relation_type, "data_cohort")
        if tier not in tiers or tiers[tier] <= 0.0:
            continue

        eff = max(0.0, min(1.0, float(rel.dependency_strength)))
        if rel.epistemic_status == "INFERRED":
            eff *= max(0.0, 1.0 - float(rel.uncertainty))
        if eff <= 0.0:
            continue

        if rel.source_id in idx and rel.target_id in graph.foundations:
            mult = float(f_overrides.get(rel.target_id, 1.0))
            if mult <= 0.0:
                continue
            eff_m = min(1.0, eff * mult)
            anc = _expand_foundation_to_ancestors(rel.target_id, parents_map)
            for anc_fid, ow in anc.items():
                anc_mult = float(f_overrides.get(anc_fid, 1.0))
                if anc_mult <= 0.0:
                    continue
                val = min(1.0, eff_m * ow * anc_mult)
                prev = tier_factors[tier][rel.source_id].get(anc_fid, 0.0)
                if val > prev:
                    tier_factors[tier][rel.source_id][anc_fid] = val
            if not rel.is_contextual_only:
                active_primary_studies.add(rel.source_id)
        elif rel.source_id in idx and rel.target_id in idx and rel.source_id != rel.target_id:
            direct_deriv_parents[rel.source_id].append((rel.target_id, eff, tier))
            if not rel.is_contextual_only:
                active_primary_studies.add(rel.source_id)
                active_primary_studies.add(rel.target_id)

    # Propagate direct study->study derivative chains transitively (fixes v0.9.0 R_13 = 0 undercounting!)
    # If s3 derives from s2 and s2 derives from s1 (or shares foundation f1), s3 inherits s1/f1 with hop decay.
    if direct_deriv_parents:
        # Only root targeted studies (targets that do NOT themselves derive from another study) get a fresh
        # latent study_origin factor when they have no explicit foundation links.
        targeted_studies = {tgt for lst in direct_deriv_parents.values() for tgt, _, _ in lst}
        root_targets = {tgt for tgt in targeted_studies if tgt not in direct_deriv_parents}
        # Fallback for cyclic direct derivations: if no acyclic root exists, seed all targeted studies
        seed_targets = root_targets if root_targets else targeted_studies
        for tgt in seed_targets:
            if not tier_factors["data_cohort"].get(tgt):
                tier_factors["data_cohort"][tgt][f"study_origin:{tgt}"] = 1.0

        for src in sorted(direct_deriv_parents.keys()):
            # BFS along derivative parents up to 8 hops, guarded against cycles
            best_parent_weight: dict[str, tuple[float, str]] = {}
            queue: list[tuple[str, float, str, int]] = [(src, 1.0, "data_cohort", 0)]
            while queue:
                cur, cur_w, cur_t, hop = queue.pop(0)
                if hop >= 8:
                    continue
                for par, ew, t_edge in direct_deriv_parents.get(cur, ()):
                    if par == src:
                        continue
                    nw = cur_w * ew * (transitive_hop_decay if hop >= 1 else 1.0)
                    prev = best_parent_weight.get(par, (0.0, t_edge))[0]
                    if nw > prev + 1e-9:
                        best_parent_weight[par] = (nw, t_edge)
                        queue.append((par, nw, t_edge, hop + 1))

            # Prefer inheriting from root ancestors (studies without further derivative parents)
            root_ancestors = {p: v for p, v in best_parent_weight.items() if p not in direct_deriv_parents}
            inherit_from = root_ancestors if root_ancestors else best_parent_weight
            for par, (pw, t_edge) in inherit_from.items():
                inherited = False
                for t_name in ("data_cohort", "benchmark_infra"):
                    for fid, fw in tier_factors[t_name].get(par, {}).items():
                        val = min(1.0, pw * fw)
                        if val > tier_factors[t_name][src].get(fid, 0.0):
                            tier_factors[t_name][src][fid] = val
                            inherited = True
                if not inherited:
                    latent_k = f"study_origin:{par}"
                    if pw > tier_factors[t_edge][src].get(latent_k, 0.0):
                        tier_factors[t_edge][src][latent_k] = pw
                    if 1.0 > tier_factors[t_edge][par].get(latent_k, 0.0):
                        tier_factors[t_edge][par][latent_k] = 1.0

    # Assemble strictly PD correlation matrix R = sum_c sigma_c^2 * (B_c B_c^T) + diag(residual)
    R = np.zeros((n, n), dtype=float)
    row_explained = np.zeros(n, dtype=float)

    for tier_name, sigma_sq in tiers.items():
        if sigma_sq <= 0.0:
            continue
        fdict = tier_factors.get(tier_name) or {}
        cols = sorted({fid for m in fdict.values() for fid in m})
        if not cols:
            continue
        col_idx = {fid: j for j, fid in enumerate(cols)}
        B = np.zeros((n, len(cols)), dtype=float)
        for i, eid in enumerate(eids):
            fm = fdict.get(eid)
            if not fm:
                continue
            raw_sq = sum(w * w for w in fm.values())
            max_w = max(fm.values())
            if raw_sq > 0.0:
                # Scale so ||B[i,:]||_2^2 = max_w <= 1.0 within THIS tier ONLY
                scale = math.sqrt(min(1.0, max_w) / raw_sq)
                for fid, w in fm.items():
                    B[i, col_idx[fid]] = w * scale
        R += sigma_sq * (B @ B.T)
        row_explained += sigma_sq * np.sum(B * B, axis=1)

    residual = np.clip(1.0 - row_explained, 0.0, 1.0)
    R = R + np.diag(residual)
    R = np.clip(0.5 * (R + R.T), 0.0, 1.0)
    np.fill_diagonal(R, 1.0)

    resolved_indices = [i for i, eid in enumerate(eids) if eid in active_primary_studies]
    meta = {
        "resolved_indices": resolved_indices,
        "resolved_eids": [eids[i] for i in resolved_indices],
        "unresolved_eids": [eids[i] for i in range(n) if eids[i] not in active_primary_studies],
        "tier_variances": tiers,
        "active_data_factors": {eid: dict(tier_factors["data_cohort"].get(eid, {})) for eid in eids},
    }
    return eids, R, meta


def _gls_optimal_count(R: np.ndarray) -> tuple[float, np.ndarray]:
    """Compute exact GLS / BLUE optimal-weighting effective evidence count N_opt = 1^T R^{-1} 1.

    Uses regularized solve if near-singular; strictly monotone non-decreasing in graph size N.
    """
    n = R.shape[0]
    if n == 0:
        return 0.0, np.zeros(0, dtype=float)
    ones = np.ones(n, dtype=float)
    try:
        sol = np.linalg.solve(R, ones)
    except np.linalg.LinAlgError:
        sol = np.linalg.pinv(R, rcond=1e-9) @ ones
    n_opt = float(np.dot(ones, sol))
    # Numerical guard: for correlation matrix with diag=1 and entries in [0,1], N_opt in [1, N]
    n_opt = max(1.0, min(float(n), n_opt))
    w_opt = sol / max(n_opt, 1e-12)
    return n_opt, w_opt


def _kish_equal_weight_count(R: np.ndarray) -> float:
    n = R.shape[0]
    if n == 0:
        return 0.0
    s = float(np.sum(R))
    return (n * n) / s if s > 0.0 else float(n)


def _simple_baselines(
    eids: list[str],
    R: np.ndarray,
    active_data_factors: dict[str, dict[str, float]],
    *,
    component_threshold: float = 0.50,
) -> dict[str, Any]:
    """Zero-parameter / minimal-parameter simpler baselines for honest comparison (§5)."""
    n = len(eids)
    resolved_fids = {fid for m in active_data_factors.values() for fid in m}
    n_resolved_data = sum(1 for eid in eids if active_data_factors.get(eid))
    n_unresolved_data = n - n_resolved_data

    # Connected components at threshold
    visited = [False] * n
    n_comp = 0
    for start in range(n):
        if visited[start]:
            continue
        n_comp += 1
        stack = [start]
        visited[start] = True
        while stack:
            u = stack.pop()
            for v in range(n):
                if not visited[v] and R[u, v] >= component_threshold:
                    visited[v] = True
                    stack.append(v)

    s_resolved = len(resolved_fids)
    simple_lo = float(s_resolved) if (s_resolved > 0 or n_unresolved_data == 0) else 1.0
    simple_hi = float(s_resolved + n_unresolved_data)
    return {
        "distinct_data_foundations_S": s_resolved,
        "connected_components_K": n_comp,
        "simple_partition_bounds": [round(simple_lo, 4), round(simple_hi, 4)],
        "resolved_data_studies": n_resolved_data,
        "unresolved_data_studies": n_unresolved_data,
    }


def compute_praxis_effective_evidence(
    graph: EvidenceIndependenceGraph,
    *,
    tier_variances: dict[str, float] | None = None,
    include_inferred: bool = True,
    include_contextual: bool = False,
    extra_ancestry_edges: list[tuple[str, str, float]] | None = None,
    foundation_weight_overrides: dict[str, float] | None = None,
    include_sensitivity_regimes: bool = True,
) -> dict[str, Any]:
    """Compute dual GLS optimal vs Kish equal-weight effective evidence counts + simpler baselines."""
    eids, R, meta = build_hierarchical_variance_kernel(
        graph,
        tier_variances=tier_variances,
        include_inferred=include_inferred,
        include_contextual=include_contextual,
        extra_ancestry_edges=extra_ancestry_edges,
        foundation_weight_overrides=foundation_weight_overrides,
    )
    n = len(eids)
    if n == 0:
        return {
            "schema_version": "estcheck.praxis.effective-evidence.v1",
            "apparent_studies_N": 0,
            "resolved_studies_count": 0,
            "unresolved_studies_count": 0,
            "gls_optimal_n_eff": 0.0,
            "gls_optimal_resolved_only": 0.0,
            "gls_unclamped_n_eff": 0.0,
            "gls_exceeds_n_suppressor_regime": False,
            "nn_gls_effective_count": 0.0,
            "nn_gls_weights_nonnegative": True,
            "kish_equal_weight_n_eff": 0.0,
            "kish_equal_weight_resolved_only": 0.0,
            "kish_drowning_loss": 0.0,
            "gaussian_redundancy_nats": 0.0,
            "kernel_is_strictly_pd": True,
            "kernel_min_eigenvalue": 0.0,
            "simple_baselines": _simple_baselines([], R, {}),
            "sensitivity_regimes": {},
        }

    from estcheck.aletheia.anagnorisis.math_foundations import (
        gls_unclamped_diagnostic,
        nn_gls_effective_count,
    )

    gls_all, w_opt = _gls_optimal_count(R)
    gls_diag = gls_unclamped_diagnostic(R)
    nn_diag = nn_gls_effective_count(R)
    kish_all = _kish_equal_weight_count(R)
    res_idx = meta["resolved_indices"]
    n_res = len(res_idx)
    n_unres = n - n_res

    if n_res > 0:
        R_res = R[np.ix_(res_idx, res_idx)]
        gls_res, _ = _gls_optimal_count(R_res)
        kish_res = _kish_equal_weight_count(R_res)
    else:
        gls_res, kish_res = 0.0, 0.0

    eigvals = np.linalg.eigvalsh(R)
    min_eig = float(np.min(eigvals))
    # Information-theoretic Gaussian redundancy I = -0.5 * log det(R) >= 0 (0 iff R = I)
    sign, logdet = np.linalg.slogdet(R)
    redundancy_nats = max(0.0, -0.5 * float(logdet)) if sign > 0 else float("inf")

    drowning_loss = max(0.0, gls_all - kish_all)
    drowning_loss_res = max(0.0, gls_res - kish_res)
    simple = _simple_baselines(eids, R, meta["active_data_factors"])

    sens: dict[str, dict[str, float]] = {}
    if include_sensitivity_regimes and tier_variances is None:
        for rname, tv in SENSITIVITY_REGIMES.items():
            _, R_s, _ = build_hierarchical_variance_kernel(
                graph,
                tier_variances=tv,
                include_inferred=include_inferred,
                include_contextual=include_contextual,
                extra_ancestry_edges=extra_ancestry_edges,
                foundation_weight_overrides=foundation_weight_overrides,
            )
            g_s, _ = _gls_optimal_count(R_s)
            k_s = _kish_equal_weight_count(R_s)
            if n_res > 0:
                g_sr, _ = _gls_optimal_count(R_s[np.ix_(res_idx, res_idx)])
            else:
                g_sr = 0.0
            sens[rname] = {
                "gls_optimal_n_eff": round(g_s, 4),
                "gls_optimal_resolved_only": round(g_sr, 4),
                "kish_equal_weight_n_eff": round(k_s, 4),
            }

    gls_range = (
        [
            min(v["gls_optimal_n_eff"] for v in sens.values()),
            max(v["gls_optimal_n_eff"] for v in sens.values()),
        ]
        if sens
        else [round(gls_all, 4), round(gls_all, 4)]
    )

    return {
        "schema_version": "estcheck.praxis.effective-evidence.v1",
        "apparent_studies_N": n,
        "resolved_studies_count": n_res,
        "unresolved_studies_count": n_unres,
        "gls_optimal_n_eff": round(gls_all, 4),
        "gls_optimal_resolved_only": round(gls_res, 4),
        "gls_unclamped_n_eff": round(float(gls_diag["n_eff_unclamped"]), 4),
        "gls_exceeds_n_suppressor_regime": bool(gls_diag["suppressor_regime"]),
        "nn_gls_effective_count": round(float(nn_diag["n_eff"]), 4),
        "nn_gls_weights_nonnegative": True,
        "gls_parameter_sensitivity_range": [round(gls_range[0], 4), round(gls_range[1], 4)],
        "kish_equal_weight_n_eff": round(kish_all, 4),
        "kish_equal_weight_resolved_only": round(kish_res, 4),
        "kish_drowning_loss": round(drowning_loss, 4),
        "kish_drowning_loss_resolved_only": round(drowning_loss_res, 4),
        "has_negative_gls_weights": bool(np.any(w_opt < -1e-6)),
        "gaussian_redundancy_nats": round(redundancy_nats, 4),
        "kernel_is_strictly_pd": bool(min_eig > 1e-9),
        "kernel_min_eigenvalue": round(min_eig, 8),
        "tier_variances": meta["tier_variances"],
        "simple_baselines": simple,
        "sensitivity_regimes": sens,
        "estimand_interpretation": {
            "gls_optimal_n_eff": (
                "Optimal inverse-covariance (BLUE) effective independent evidence count 1^T R^{-1} 1 "
                "under the hierarchical latent common-source variance-component model. Strictly monotone "
                "non-decreasing in added evidence and immune to majority-cluster drowning."
            ),
            "kish_equal_weight_n_eff": (
                "Equal-weight naive-aggregation efficiency N^2 / (1^T R 1). Measures how much independent "
                "signal an unweighted paper-count average retains; suffers majority-cluster drowning when "
                "one foundation dominates publication volume."
            ),
            "statistical_ess_caveat": (
                "Model-based structural effective evidence count under stated variance-component tiers; "
                "NOT a statistically validated meta-analytic ESS unless study effect covariances match R."
            ),
        },
    }


def simulate_praxis_foundation_removal(
    graph: EvidenceIndependenceGraph,
    *,
    remove_foundations: tuple[str, ...] = (),
    extra_ancestry_edges: list[tuple[str, str, float]] | None = None,
) -> dict[str, Any]:
    """Counterfactual foundation removal measured on strictly monotone GLS N_opt and surviving support."""
    parents_map = _resolve_foundation_ancestry_map(graph, extra_ancestry_edges)
    children_map: dict[str, set[str]] = defaultdict(set)
    for child, plist in parents_map.items():
        for par, _ow in plist:
            children_map[par].add(child)

    rem_expanded = set(remove_foundations)
    q = list(remove_foundations)
    while q:
        c = q.pop()
        for kid in children_map.get(c, ()):
            if kid not in rem_expanded:
                rem_expanded.add(kid)
                q.append(kid)

    before = compute_praxis_effective_evidence(graph, extra_ancestry_edges=extra_ancestry_edges, include_sensitivity_regimes=False)

    # Identify surviving studies (including transitive DERIVATIVE_EVIDENCE inheritance from build_hierarchical_variance_kernel)
    _eids_b, _R_b, meta_b = build_hierarchical_variance_kernel(
        graph,
        extra_ancestry_edges=extra_ancestry_edges,
    )
    inherited_data_factors = meta_b.get("active_data_factors") or {}
    base_primary = graph.evidence_to_foundations(include_inferred=True, include_contextual=False)
    surviving_g = EvidenceIndependenceGraph(graph_id=f"{graph.graph_id}:praxis_removed", claim_context=graph.claim_context)
    for fid, fnode in graph.foundations.items():
        if fid not in rem_expanded:
            surviving_g.add_foundation(fnode)

    collapsed_ids: list[str] = []
    for eid, enode in graph.evidence.items():
        fset = set(base_primary.get(eid, set())) | set((inherited_data_factors.get(eid) or {}).keys())
        # Expand each foundation to check if any ancestor was removed
        if fset:
            remaining_f = set()
            for fid in fset:
                ancs = set(_expand_foundation_to_ancestors(fid, parents_map).keys()) | {fid}
                if not (ancs & rem_expanded):
                    remaining_f.add(fid)
            if not remaining_f:
                collapsed_ids.append(eid)
                continue
        surviving_g.add_evidence(enode)

    for rel in graph.relations:
        if rel.source_id not in surviving_g.evidence and rel.source_id not in surviving_g.foundations:
            continue
        if rel.target_id in rem_expanded:
            continue
        if rel.target_id not in surviving_g.evidence and rel.target_id not in surviving_g.foundations:
            continue
        surviving_g.add_relation(rel)

    after = compute_praxis_effective_evidence(surviving_g, extra_ancestry_edges=extra_ancestry_edges, include_sensitivity_regimes=False)
    gls_before = before["gls_optimal_n_eff"]
    gls_after = after["gls_optimal_n_eff"]
    gls_res_before = before["gls_optimal_resolved_only"]
    gls_res_after = after["gls_optimal_resolved_only"]
    n_res_before = before["resolved_studies_count"]

    return {
        "removed_foundations": sorted(set(remove_foundations)),
        "transitively_removed_foundations": sorted(rem_expanded),
        "collapsed_studies_count": len(collapsed_ids),
        "collapsed_studies_sample": sorted(collapsed_ids)[:20],
        "resolved_studies_before": n_res_before,
        "collapse_fraction_of_resolved": round(len(collapsed_ids) / max(n_res_before, 1), 4),
        "gls_n_eff_before": gls_before,
        "gls_n_eff_after": gls_after,
        "gls_n_eff_loss": round(max(0.0, gls_before - gls_after), 4),
        "gls_n_eff_loss_fraction": round(max(0.0, gls_before - gls_after) / max(gls_before, 1e-9), 4),
        "gls_resolved_before": gls_res_before,
        "gls_resolved_after": gls_res_after,
        "monotone_gls_preserved": bool(gls_after <= gls_before + 1e-9 and gls_res_after <= gls_res_before + 1e-9),
        "structural_fragility_disclaimer": (
            "Quantifies graph-level loss of independent evidentiary foundations under counterfactual removal; "
            "structural fragility does NOT establish that the scientific claim is false."
        ),
    }
