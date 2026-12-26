# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Project ANAGNORISIS — Mathematical Foundations of Effective Independent Evidence.

Directly addresses the five mathematical defects found in the v0.10.0 PRAXIS reaudit:
1. Unconstrained GLS Suppressor Paradox:
   When a strictly positive-definite correlation matrix R has a bridge/suppressor study
   (e.g., R = [[1, 0, 0.7], [0, 1, 0.7], [0.7, 0.7, 1]], min_eig = 0.010051 > 0),
   unconstrained GLS assigns NEGATIVE weights w = [1.5, 1.5, -2.0] and yields
   1^T R^{-1} 1 = 10.0 > N = 3! v0.10.0 silently clamped this to 3.0.
2. Nonnegative Constrained Minimum-Variance Weighting (NN-GLS):
   N_{NN-GLS}(R) = 1 / min_{w >= 0, 1^T w = 1} w^T R w.
   Because w >= 0 is enforced, for any correlation matrix R with entries in [0, 1]:
     - 1 <= N_Kish(R) <= N_{NN-GLS}(R) <= min(N, N_{GLS,unclamped}(R))
     - On the suppressor example, NN-GLS assigns w = [0.5, 0.5, 0.0] and returns 2.0 exactly.
     - On 100 UKB (rho=0.95) + 1 FinnGen, NN-GLS returns 2.0521 (immune to drowning).
     - NEVER requires clamping, NEVER produces negative evidence weights.
3. Exact Schur Complement Increment Diagnostic:
   Delta N(R, r) = (1 - r^T R^{-1} 1)^2 / (1 - r^T R^{-1} r)
   Explicitly classifies STRICT_INCREASE, ZERO_GAIN_BOUNDARY, SUPPRESSOR_NEGATIVE_WEIGHT,
   NEAR_COLLINEAR_UNSTABLE, and NON_PD_VIOLATION — correcting v0.10.0's overclaimed
   "strictly monotone" wording (it is non-decreasing with fixed R, and can even decrease
   under intra-tier rescaling when R itself changes).
4. Intra-Tier Rescaling Violation Witness:
   Explicit helper detecting when adding an edge changes existing submatrix correlations R_old.
5. Eight-Paradigm Estimator Comparison Table:
   Compares Kish, Unconstrained GLS (unclamped + suppressor flag), NN-GLS, Unique-Origin S,
   DerSimonian-Laird random-effects effective count, Robust Covariance Uncertainty Set,
   Manski partial-ID bounds, and Spectral effective rank (Roy & Vetterli 2007).
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from estcheck.aletheia.axioma.model import EvidenceIndependenceGraph
from estcheck.aletheia.praxis.models import (
    SENSITIVITY_REGIMES,
    build_hierarchical_variance_kernel,
)


def _project_onto_simplex(v: np.ndarray) -> np.ndarray:
    """Exact Euclidean projection onto the probability simplex {w >= 0 : sum(w) = 1}.

    Duchi et al. (2008), O(n log n).
    """
    n = v.shape[0]
    if n == 0:
        return v.copy()
    if n == 1:
        return np.array([1.0], dtype=float)
    u = np.sort(v)[::-1]
    cssv = np.cumsum(u) - 1.0
    ind = np.arange(1, n + 1, dtype=float)
    cond = u - cssv / ind > 0
    rho = int(np.nonzero(cond)[0][-1]) if np.any(cond) else 0
    theta = cssv[rho] / float(rho + 1)
    w = np.maximum(v - theta, 0.0)
    s = float(np.sum(w))
    return w / s if s > 0 else np.full(n, 1.0 / n, dtype=float)


def nn_gls_effective_count(
    R: np.ndarray,
    *,
    tol: float = 1e-11,
    max_iter: int = 10000,
    cross_check_scipy: bool = False,
) -> dict[str, Any]:
    """Compute exact Nonnegative Constrained Minimum-Variance Effective Evidence Count.

    Solves:
        min_w   w^T R w
        s.t.    w_i >= 0,  sum_i w_i = 1
    and returns N_{NN-GLS}(R) = 1 / (w*^T R w*).

    Uses pure-NumPy adaptive-restart FISTA with exact Euclidean simplex projection.
    For small/medium matrices (or when cross_check_scipy=True), also supports exact
    KKT residual verification and optional SLSQP cross-check.
    """
    R = np.asarray(R, dtype=float)
    n = R.shape[0]
    if n == 0:
        return {
            "n_eff": 0.0,
            "min_variance": 0.0,
            "weights": [],
            "active_support_count": 0,
            "kkt_violation": 0.0,
            "converged": True,
            "iterations": 0,
            "method": "empty",
        }
    if n == 1:
        return {
            "n_eff": 1.0,
            "min_variance": float(R[0, 0]),
            "weights": [1.0],
            "active_support_count": 1,
            "kkt_violation": 0.0,
            "converged": True,
            "iterations": 0,
            "method": "trivial",
        }

    # Symmetrize for numerical hygiene
    Rs = 0.5 * (R + R.T)
    # Tight upper bound on Lipschitz constant L = lambda_max(Rs) via power iteration
    # (for correlation matrices, L <= n; power iteration gives tighter step sizes).
    if n <= 256:
        L = float(np.max(np.linalg.eigvalsh(Rs)))
    else:
        v = np.full(n, 1.0 / math.sqrt(n), dtype=float)
        for _ in range(40):
            v_new = Rs @ v
            nrm = float(np.linalg.norm(v_new))
            if nrm <= 1e-15:
                break
            v = v_new / nrm
        L = float(v @ (Rs @ v)) * 1.02
    L = max(L, 1e-9)
    step = 1.0 / L

    # Smart warm start: try unconstrained GLS if nonnegative, else equal weights
    w = np.full(n, 1.0 / n, dtype=float)
    try:
        sol = np.linalg.solve(Rs, np.ones(n, dtype=float))
        denom = float(np.sum(sol))
        if denom > 0 and np.all(sol >= -1e-12):
            w_gls = np.maximum(sol, 0.0)
            w_gls /= float(np.sum(w_gls))
            g_gls = Rs @ w_gls
            lam_gls = float(w_gls @ g_gls)
            kkt_gls = float(np.max(lam_gls - g_gls))
            if kkt_gls <= tol:
                var = max(float(w_gls @ g_gls), 1e-15)
                out = {
                    "n_eff": 1.0 / var,
                    "min_variance": var,
                    "weights": [float(x) for x in w_gls],
                    "active_support_count": int(np.sum(w_gls > 1e-9)),
                    "kkt_violation": max(0.0, kkt_gls),
                    "converged": True,
                    "iterations": 0,
                    "method": "exact_interior_gls",
                }
                if cross_check_scipy:
                    out["scipy_cross_check"] = _scipy_nn_gls_crosscheck(Rs, out["n_eff"])
                return out
            w = w_gls
    except np.linalg.LinAlgError:
        pass

    # Adaptive-restart FISTA on the probability simplex (objective: 0.5 * w^T Rs w, grad: Rs w)
    y = w.copy()
    t = 1.0
    kkt_viol = float("inf")
    iters = 0
    for k in range(1, max_iter + 1):
        iters = k
        gy = Rs @ y
        w_next = _project_onto_simplex(y - step * gy)
        # Check gradient-based KKT violation at w_next
        g = Rs @ w_next
        lam = float(w_next @ g)
        # Complementary slackness & dual feasibility: g_i >= lam for all i, and g_i == lam when w_i > 0
        dual_gap = float(np.max(lam - g))
        active = w_next > 1e-12
        comp_gap = float(np.max(np.abs(g[active] - lam))) if np.any(active) else 0.0
        kkt_viol = max(0.0, dual_gap, comp_gap)
        if kkt_viol <= tol:
            w = w_next
            break
        # O'Donoghue-Candès adaptive gradient restart
        if float(np.dot(y - w_next, w_next - w)) > 0.0:
            t = 1.0
            y = w_next.copy()
        else:
            t_next = 0.5 * (1.0 + math.sqrt(1.0 + 4.0 * t * t))
            y = w_next + ((t - 1.0) / t_next) * (w_next - w)
            t = t_next
        w = w_next

    g_final = Rs @ w
    var_final = max(float(w @ g_final), 1e-15)
    # Clean exact tiny numerical noise while keeping sum == 1
    w_clean = np.where(w < 1e-14, 0.0, w)
    s_clean = float(np.sum(w_clean))
    if s_clean > 0:
        w_clean /= s_clean
        var_final = max(float(w_clean @ (Rs @ w_clean)), 1e-15)

    out = {
        "n_eff": 1.0 / var_final,
        "min_variance": var_final,
        "weights": [float(x) for x in w_clean],
        "active_support_count": int(np.sum(w_clean > 1e-9)),
        "kkt_violation": kkt_viol,
        "converged": bool(kkt_viol <= max(tol, 1e-7)),
        "iterations": iters,
        "method": "fista_simplex_qp",
    }
    if cross_check_scipy:
        out["scipy_cross_check"] = _scipy_nn_gls_crosscheck(Rs, out["n_eff"])
    return out


def _scipy_nn_gls_crosscheck(Rs: np.ndarray, fista_n_eff: float) -> dict[str, Any]:
    """Optional cross-check against scipy SLSQP."""
    try:
        from scipy.optimize import minimize

        n = Rs.shape[0]
        x0 = np.full(n, 1.0 / n, dtype=float)
        res = minimize(
            lambda w: 0.5 * float(w @ (Rs @ w)),
            x0,
            jac=lambda w: Rs @ w,
            method="SLSQP",
            bounds=[(0.0, 1.0)] * n,
            constraints=[{"type": "eq", "fun": lambda w: float(np.sum(w) - 1.0), "jac": lambda _w: np.ones(n)}],
            options={"ftol": 1e-14, "maxiter": 500},
        )
        var = max(float(res.x @ (Rs @ res.x)), 1e-15)
        sp_n_eff = 1.0 / var
        return {
            "available": True,
            "success": bool(res.success),
            "scipy_n_eff": sp_n_eff,
            "abs_diff": abs(sp_n_eff - fista_n_eff),
            "rel_diff": abs(sp_n_eff - fista_n_eff) / max(sp_n_eff, 1e-12),
        }
    except Exception as exc:
        return {"available": False, "error": str(exc)}


def gls_unclamped_diagnostic(R: np.ndarray) -> dict[str, Any]:
    """Compute UNCLAMPED GLS effective count 1^T R^{-1} 1 and flag suppressor paradoxes."""
    R = np.asarray(R, dtype=float)
    n = R.shape[0]
    if n == 0:
        return {
            "n_eff_unclamped": 0.0,
            "n_eff_clamped_to_n": 0.0,
            "weights": [],
            "has_negative_weights": False,
            "min_weight": 0.0,
            "exceeds_n": False,
            "suppressor_regime": False,
            "min_eigenvalue": 0.0,
            "condition_number": 0.0,
            "is_pd": True,
        }
    Rs = 0.5 * (R + R.T)
    eigs = np.linalg.eigvalsh(Rs)
    min_eig = float(eigs[0])
    max_eig = float(eigs[-1])
    is_pd = bool(min_eig > 1e-12)
    cond = float(max_eig / max(abs(min_eig), 1e-15))
    ones = np.ones(n, dtype=float)
    try:
        sol = np.linalg.solve(Rs, ones)
    except np.linalg.LinAlgError:
        sol = np.linalg.pinv(Rs, rcond=1e-12) @ ones
    n_raw = float(np.dot(ones, sol))
    w_raw = sol / n_raw if abs(n_raw) > 1e-15 else np.zeros(n, dtype=float)
    has_neg = bool(np.any(w_raw < -1e-9))
    exceeds_n = bool(n_raw > float(n) + 1e-9)
    return {
        "n_eff_unclamped": n_raw,
        "n_eff_clamped_to_n": max(1.0, min(float(n), n_raw)),
        "weights": [float(x) for x in w_raw],
        "has_negative_weights": has_neg,
        "min_weight": float(np.min(w_raw)),
        "exceeds_n": exceeds_n,
        "suppressor_regime": bool(has_neg or exceeds_n),
        "min_eigenvalue": min_eig,
        "condition_number": cond,
        "is_pd": is_pd,
    }


def schur_increment_diagnostic(
    R: np.ndarray,
    r: np.ndarray,
    *,
    zero_tol: float = 1e-6,
    collinear_tol: float = 1e-4,
) -> dict[str, Any]:
    """Exact Schur complement increment diagnostic for adding a new observation with correlation vector r.

    Under a FIXED positive-definite R (assuming existing off-diagonal entries of R do NOT change):
        R_new = [[R, r], [r^T, 1]]
        schur_s = 1 - r^T R^{-1} r  (must be > 0 for R_new to remain strictly PD)
        numerator = 1 - r^T R^{-1} 1
        Delta N(R, r) = numerator^2 / schur_s >= 0

    Classifies the regime honestly:
      - NON_PD_VIOLATION: schur_s <= 0 (r is infeasible for a valid correlation matrix)
      - NEAR_COLLINEAR_UNSTABLE: 0 < schur_s < collinear_tol (numerical blow-up risk)
      - SUPPRESSOR_NEGATIVE_WEIGHT: numerator < -zero_tol (new observation gets negative GLS weight
        or pushes existing weights negative, risking N_GLS > N!)
      - ZERO_GAIN_BOUNDARY: |numerator| <= zero_tol (Delta N = 0; disproves "strict" monotonicity)
      - STRICT_INCREASE: numerator > zero_tol and well-conditioned
    """
    R = np.asarray(R, dtype=float)
    r = np.asarray(r, dtype=float).reshape(-1)
    n = R.shape[0]
    if r.shape[0] != n:
        raise ValueError(f"Expected r of length {n}, got {r.shape[0]}")
    if n == 0:
        return {
            "delta_n_gls": 1.0,
            "n_gls_before": 0.0,
            "n_gls_after": 1.0,
            "schur_complement_s": 1.0,
            "numerator_1_minus_rT_Rinv_1": 1.0,
            "new_obs_raw_weight_unnormalized": 1.0,
            "new_obs_normalized_weight": 1.0,
            "regime": "STRICT_INCREASE",
            "strictly_positive_gain": True,
            "caveat": "Fixed-R theorem only; intra-tier rescaling can violate fixed-R assumption.",
        }

    Rs = 0.5 * (R + R.T)
    ones = np.ones(n, dtype=float)
    Rinv_1 = np.linalg.solve(Rs, ones)
    Rinv_r = np.linalg.solve(Rs, r)
    n_before = float(np.dot(ones, Rinv_1))
    schur_s = float(1.0 - np.dot(r, Rinv_r))
    numer = float(1.0 - np.dot(r, Rinv_1))

    if schur_s <= 1e-12:
        return {
            "delta_n_gls": None,
            "n_gls_before": n_before,
            "n_gls_after": None,
            "schur_complement_s": schur_s,
            "numerator_1_minus_rT_Rinv_1": numer,
            "new_obs_raw_weight_unnormalized": None,
            "new_obs_normalized_weight": None,
            "regime": "NON_PD_VIOLATION",
            "strictly_positive_gain": False,
            "caveat": "Augmented matrix is NOT strictly positive definite (schur_s <= 0).",
        }

    delta_n = (numer * numer) / schur_s
    n_after = n_before + delta_n
    w_new_raw = numer / schur_s
    w_new_norm = w_new_raw / n_after if abs(n_after) > 1e-15 else 0.0
    # Check full augmented weight vector for negative entries
    w_old_unnorm = Rinv_1 - w_new_raw * Rinv_r
    any_neg_weight = bool(w_new_raw < -1e-9 or np.any(w_old_unnorm < -1e-9))

    if schur_s < collinear_tol:
        regime = "NEAR_COLLINEAR_UNSTABLE"
    elif any_neg_weight or n_after > float(n + 1) + 1e-9:
        regime = "SUPPRESSOR_NEGATIVE_WEIGHT"
    elif abs(numer) <= zero_tol or delta_n <= zero_tol:
        regime = "ZERO_GAIN_BOUNDARY"
    else:
        regime = "STRICT_INCREASE"

    return {
        "delta_n_gls": delta_n,
        "n_gls_before": n_before,
        "n_gls_after": n_after,
        "schur_complement_s": schur_s,
        "numerator_1_minus_rT_Rinv_1": numer,
        "new_obs_raw_weight_unnormalized": w_new_raw,
        "new_obs_normalized_weight": w_new_norm,
        "any_negative_augmented_weight": any_neg_weight,
        "exceeds_n_plus_1": bool(n_after > float(n + 1) + 1e-9),
        "regime": regime,
        "strictly_positive_gain": bool(delta_n > zero_tol),
        "caveat": (
            "Applies ONLY when existing correlation submatrix R is held fixed. "
            "In hierarchical kernels with intra-tier L2 row normalization, adding a second "
            "foundation edge to an existing study can shrink R[i,j] and alter monotonicity."
        ),
    }


def spectral_effective_rank(R: np.ndarray) -> float:
    """Roy & Vetterli (2007) entropy-based effective rank: exp(-sum p_i log p_i)."""
    n = R.shape[0]
    if n == 0:
        return 0.0
    eigs = np.maximum(np.linalg.eigvalsh(0.5 * (R + R.T)), 0.0)
    s = float(np.sum(eigs))
    if s <= 1e-15:
        return 0.0
    p = eigs / s
    p = p[p > 1e-15]
    return float(math.exp(-float(np.sum(p * np.log(p)))))


def dersimonian_laird_effective_count(
    R: np.ndarray,
    *,
    effect_sizes: np.ndarray | None = None,
    within_variances: np.ndarray | None = None,
) -> dict[str, Any]:
    """Compare structural kernel R against a hierarchical random-effects model.

    If effect_sizes and within_variances are supplied, estimates between-study
    heterogeneity tau^2 via DerSimonian-Laird (1986) and computes the effective
    number of studies N_RE = sum(1 / (v_i + tau^2)) * mean(v_i).
    Otherwise computes the canonical equal-variance random-effects discount for
    intraclass correlation ICC = mean off-diagonal R_ij.
    """
    n = R.shape[0]
    if n == 0:
        return {"n_eff_re": 0.0, "mode": "empty", "tau_sq_or_icc": 0.0}
    if n == 1:
        return {"n_eff_re": 1.0, "mode": "trivial", "tau_sq_or_icc": 0.0}

    if effect_sizes is not None and within_variances is not None:
        y = np.asarray(effect_sizes, dtype=float)
        v = np.maximum(np.asarray(within_variances, dtype=float), 1e-12)
        w = 1.0 / v
        mu_fe = float(np.sum(w * y) / np.sum(w))
        q = float(np.sum(w * (y - mu_fe) ** 2))
        df = n - 1
        c = float(np.sum(w) - np.sum(w * w) / np.sum(w))
        tau_sq = max(0.0, (q - df) / max(c, 1e-12))
        w_re = 1.0 / (v + tau_sq)
        # Scale-free effective count relative to mean within-study precision
        n_eff_re = float(np.sum(w_re) * float(np.mean(v)))
        return {
            "n_eff_re": max(1.0, min(float(n), n_eff_re)),
            "mode": "dersimonian_laird_observed_effects",
            "cochran_q": q,
            "tau_sq": tau_sq,
            "i_squared": max(0.0, (q - df) / max(q, 1e-12)),
        }

    # No empirical effect estimates available: report explicit variance-component ICC approximation
    mask = ~np.eye(n, dtype=bool)
    mean_rho = float(np.mean(R[mask]))
    # Equal-correlation Kish equivalent (highlights that scalar RE/ICC alone ignores cluster imbalance)
    n_eff_icc = float(n) / (1.0 + (n - 1) * max(0.0, mean_rho))
    return {
        "n_eff_re": n_eff_icc,
        "mode": "equal_variance_icc_proxy_no_effects",
        "tau_sq_or_icc": mean_rho,
        "note": "No effect sizes/variances supplied; reduces to exchangeable ICC approximation.",
    }


def kish_equal_weight_count(R: np.ndarray) -> float:
    n = R.shape[0]
    if n == 0:
        return 0.0
    s = float(np.sum(R))
    return (n * n) / s if s > 0.0 else float(n)


def detect_intra_tier_rescaling_violation() -> dict[str, Any]:
    """Canonical constructive counterexample demonstrating PRAXIS defect A2.

    Adding a second, weaker edge in the same data_cohort tier to study s1 shrinks
    R[s1, s2] from 0.800000 to 0.715542 (delta = -0.084458) due to L2 row normalization.
    """
    from estcheck.aletheia.axioma.model import DependencyRelation, EvidenceNode, FoundationNode

    g1 = EvidenceIndependenceGraph(graph_id="rescaling_before")
    g1.add_evidence(EvidenceNode("s1", "Study 1"))
    g1.add_evidence(EvidenceNode("s2", "Study 2"))
    g1.add_foundation(FoundationNode("c1", "cohort", "Cohort 1"))
    g1.add_relation(DependencyRelation("s1", "c1", "SHARED_COHORT", "OBSERVED", 1.0))
    g1.add_relation(DependencyRelation("s2", "c1", "SHARED_COHORT", "OBSERVED", 1.0))
    _, R1, _ = build_hierarchical_variance_kernel(g1)

    g2 = EvidenceIndependenceGraph(graph_id="rescaling_after")
    g2.add_evidence(EvidenceNode("s1", "Study 1"))
    g2.add_evidence(EvidenceNode("s2", "Study 2"))
    g2.add_foundation(FoundationNode("c1", "cohort", "Cohort 1"))
    g2.add_foundation(FoundationNode("c2", "cohort", "Cohort 2"))
    g2.add_relation(DependencyRelation("s1", "c1", "SHARED_COHORT", "OBSERVED", 1.0))
    g2.add_relation(DependencyRelation("s2", "c1", "SHARED_COHORT", "OBSERVED", 1.0))
    g2.add_relation(DependencyRelation("s1", "c2", "SHARED_COHORT", "OBSERVED", 0.5))
    _, R2, _ = build_hierarchical_variance_kernel(g2)

    r_before = float(R1[0, 1])
    r_after = float(R2[0, 1])
    return {
        "r_s1_s2_before": round(r_before, 6),
        "r_s1_s2_after": round(r_after, 6),
        "delta_r": round(r_after - r_before, 6),
        "violates_fixed_matrix_assumption": bool(abs(r_after - r_before) > 1e-6),
        "explanation": (
            "Adding a second data_cohort edge (c2, strength=0.5) to s1 rescales row s1 "
            "via sqrt(max_w / sum(w^2)) = sqrt(1 / 1.25) = 0.894427, reducing R[s1, s2] "
            "even though the overlap on c1 was unchanged."
        ),
    }


def suppressor_paradox_witness() -> dict[str, Any]:
    """Canonical 3-study strictly PD suppressor/bridge matrix (PRAXIS defect A/B)."""
    R = np.array(
        [
            [1.0, 0.0, 0.7],
            [0.0, 1.0, 0.7],
            [0.7, 0.7, 1.0],
        ],
        dtype=float,
    )
    gls = gls_unclamped_diagnostic(R)
    nn = nn_gls_effective_count(R, cross_check_scipy=True)
    kish = kish_equal_weight_count(R)
    return {
        "matrix": R.tolist(),
        "apparent_N": 3,
        "kish_n_eff": round(kish, 6),
        "gls_unclamped_n_eff": round(gls["n_eff_unclamped"], 6),
        "gls_raw_weights": [round(w, 6) for w in gls["weights"]],
        "gls_exceeds_n": gls["exceeds_n"],
        "gls_has_negative_weights": gls["has_negative_weights"],
        "min_eigenvalue": round(gls["min_eigenvalue"], 6),
        "is_strictly_pd": gls["is_pd"],
        "nn_gls_n_eff": round(nn["n_eff"], 6),
        "nn_gls_weights": [round(w, 6) for w in nn["weights"]],
        "nn_gls_kkt_violation": nn["kkt_violation"],
        "scipy_cross_check": nn.get("scipy_cross_check"),
        "spectral_effective_rank": round(spectral_effective_rank(R), 6),
    }


def compare_effective_evidence_estimators(
    graph: EvidenceIndependenceGraph,
    *,
    effect_sizes: np.ndarray | None = None,
    within_variances: np.ndarray | None = None,
) -> dict[str, Any]:
    """Compare all 8 effective-evidence estimator paradigms on the same graph."""
    eids, R, meta = build_hierarchical_variance_kernel(graph)
    n = len(eids)
    if n == 0:
        return {"apparent_N": 0, "estimators": {}}

    kish = kish_equal_weight_count(R)
    gls = gls_unclamped_diagnostic(R)
    nn = nn_gls_effective_count(R)
    re = dersimonian_laird_effective_count(R, effect_sizes=effect_sizes, within_variances=within_variances)
    erank = spectral_effective_rank(R)

    active_df = meta["active_data_factors"]
    s_unique = len({fid for m in active_df.values() for fid in m})
    n_res_data = sum(1 for eid in eids if active_df.get(eid))
    n_unres_data = n - n_res_data
    manski_lo = float(s_unique) if (s_unique > 0 or n_unres_data == 0) else 1.0
    manski_hi = float(s_unique + n_unres_data)

    # Robust covariance uncertainty set across low/default/high coupling regimes
    nn_regimes: dict[str, float] = {}
    gls_regimes: dict[str, float] = {}
    for rname, tv in SENSITIVITY_REGIMES.items():
        _, R_s, _ = build_hierarchical_variance_kernel(graph, tier_variances=tv)
        nn_regimes[rname] = round(nn_gls_effective_count(R_s)["n_eff"], 4)
        gls_regimes[rname] = round(gls_unclamped_diagnostic(R_s)["n_eff_unclamped"], 4)

    robust_lo = min(nn_regimes.values())
    robust_hi = max(nn_regimes.values())

    # Ordering sanity check: 1 <= Kish <= NN-GLS <= min(N, GLS_unclamped)
    ordering_ok = bool(
        (1.0 - 1e-6 <= kish <= nn["n_eff"] + 1e-5)
        and (nn["n_eff"] <= float(n) + 1e-5)
        and (nn["n_eff"] <= gls["n_eff_unclamped"] + 1e-5)
    )

    return {
        "apparent_N": n,
        "resolved_data_studies": n_res_data,
        "unresolved_data_studies": n_unres_data,
        "ordering_invariant_holds": ordering_ok,
        "estimators": {
            "1_equal_weight_kish": {
                "value": round(kish, 4),
                "question_answered": "How much independent signal does an unweighted paper count retain?",
                "limitation": "Suffers majority-cluster drowning (non-monotone under imbalanced clusters).",
            },
            "2_unconstrained_gls": {
                "value_unclamped": round(gls["n_eff_unclamped"], 4),
                "value_clamped_to_n": round(gls["n_eff_clamped_to_n"], 4),
                "suppressor_regime": gls["suppressor_regime"],
                "has_negative_weights": gls["has_negative_weights"],
                "question_answered": "Precision of BLUE under exact known covariance R.",
                "limitation": "Can assign negative weights and exceed N via suppressor cancellation.",
            },
            "3_nn_gls": {
                "value": round(nn["n_eff"], 4),
                "active_support_count": nn["active_support_count"],
                "all_weights_nonnegative": True,
                "kkt_violation": nn["kkt_violation"],
                "question_answered": "Maximum effective evidence count achievable with nonnegative study weights.",
                "limitation": "Model-based structural count unless R matches true effect covariance.",
            },
            "4_unique_origin_count_S": {
                "value": s_unique,
                "question_answered": "How many distinct named primary data foundations are observed?",
                "limitation": "Ignores partial overlap and unresolved studies.",
            },
            "5_hierarchical_random_effects": {
                "value": round(re["n_eff_re"], 4),
                "mode": re["mode"],
                "question_answered": "Between-study heterogeneity-adjusted effective count when effect estimates exist.",
                "limitation": "Requires observed effect sizes and sampling variances; otherwise collapses to ICC.",
            },
            "6_robust_covariance_uncertainty_set": {
                "nn_gls_interval": [robust_lo, robust_hi],
                "nn_gls_by_regime": nn_regimes,
                "gls_unclamped_by_regime": gls_regimes,
                "question_answered": "Sensitivity envelope across low/moderate/high coupling assumptions.",
                "limitation": "Reflects chosen parameter grid, not full nonparametric covariance uncertainty.",
            },
            "7_manski_partial_id_bounds": {
                "interval": [round(manski_lo, 4), round(manski_hi, 4)],
                "question_answered": "Assumption-free structural origin-count bounds under missing provenance.",
                "limitation": "Worst-case bounds can be wide; NOT a probabilistic prediction interval.",
            },
            "8_spectral_effective_rank": {
                "value": round(erank, 4),
                "question_answered": "Entropy-based effective dimensionality of the correlation matrix R.",
                "limitation": "Invariant to sign/weighting; sensitive to small residual noise eigenvalues.",
            },
        },
        "impossibility_note": (
            "No single scalar simultaneously answers: (a) publication count, (b) unique origin count, "
            "(c) unweighted retention, (d) nonnegative BLUE precision, (e) heterogeneity-adjusted ESS, "
            "and (f) worst-case missing-provenance bounds. EstCheck reports the full vector explicitly."
        ),
    }
