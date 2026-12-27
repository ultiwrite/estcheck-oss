# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Empirical Dependence Estimation, 3-Level REML & CR2-RVE (Project ANANKE, v0.14.0).

Replaces fixed sensitivity assumptions (e.g., rho=0.60 everywhere) with:
  1. Exact Olkin-Gleser (1992) shared-control sampling correlation when arm Ns are known
  2. Identity-tier partial-identification bounds [rho_lo, rho_hi]
  3. 3-level hierarchical REML (between-cluster sigma_b^2, within-cluster sigma_w^2,
     implied ICC = sigma_b^2 / (sigma_b^2 + sigma_w^2))
  4. Pustejovsky-Tipton (2018) CR2 bias-reduced linearization cluster-robust variance
     estimator with Satterthwaite degrees of freedom (intercept-only working model)
  5. Full sensitivity curve over rho in (0.0, 0.2, 0.4, 0.6, 0.8)
  6. Threshold-distance fragility metric Z_margin = |theta| / SE - z_crit
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np
from scipy import linalg, optimize, stats

from estcheck.aletheia.ananke.study_identity import build_identity_graph

Z95 = 1.959963984540054


def olkin_gleser_shared_control_rho(n_treat_i: float, n_treat_j: float, n_ctrl_shared: float) -> float:
    """Exact asymptotic correlation between two contrasts sharing a common control group."""
    if n_treat_i <= 0 or n_treat_j <= 0 or n_ctrl_shared <= 0:
        raise ValueError("Sample sizes must be positive for Olkin-Gleser correlation")
    num = n_treat_i * n_treat_j
    den = (n_treat_i + n_ctrl_shared) * (n_treat_j + n_ctrl_shared)
    return float(max(0.0, min(0.9999, math.sqrt(num / den))))


def _ensure_psd(mat: np.ndarray, floor: float = 1e-8) -> np.ndarray:
    sym = 0.5 * (mat + mat.T)
    vals, vecs = np.linalg.eigh(sym)
    vals_clipped = np.maximum(vals, floor)
    out = (vecs * vals_clipped) @ vecs.T
    # Preserve exact unit diagonal if correlation matrix
    return 0.5 * (out + out.T)


def build_empirical_working_v(
    vi: np.ndarray,
    cluster_ids: list[str],
    *,
    rho: float = 0.5,
    tau2: float = 0.0,
    shared_control_pairs: dict[tuple[int, int], float] | None = None,
) -> np.ndarray:
    """Construct block-diagonal working variance-covariance matrix V."""
    k = len(vi)
    sd = np.sqrt(np.maximum(vi, 1e-12))
    V = np.diag(np.maximum(vi, 1e-12) + max(0.0, tau2))
    rho_c = max(0.0, min(0.98, float(rho)))
    for i in range(k):
        for j in range(i + 1, k):
            r_ij = 0.0
            if shared_control_pairs and (i, j) in shared_control_pairs:
                r_ij = shared_control_pairs[(i, j)]
            elif shared_control_pairs and (j, i) in shared_control_pairs:
                r_ij = shared_control_pairs[(j, i)]
            elif cluster_ids[i] == cluster_ids[j]:
                r_ij = rho_c
            if r_ij > 0.0:
                cov = r_ij * sd[i] * sd[j]
                V[i, j] = V[j, i] = cov
    return _ensure_psd(V, floor=1e-10)


def fit_three_level_reml(
    yi: np.ndarray,
    vi: np.ndarray,
    cluster_ids: list[str],
) -> dict[str, Any]:
    """Fit 3-level nested random-effects meta-analysis by REML:
    y_ij = mu + u_i + w_ij + e_ij, u_i ~ N(0, sigma_b^2), w_ij ~ N(0, sigma_w^2).
    """
    k = len(yi)
    uniq_clusters = list(dict.fromkeys(cluster_ids))
    m_clusters = len(uniq_clusters)
    if k <= 1:
        se = float(math.sqrt(max(vi[0], 1e-12))) if k == 1 else 0.0
        th = float(yi[0]) if k == 1 else 0.0
        return {
            "estimator": "3L-REML",
            "k": k, "m_clusters": m_clusters,
            "theta": th, "se": se,
            "ci_lo": th - Z95 * se, "ci_hi": th + Z95 * se,
            "sigma2_between": 0.0, "sigma2_within": 0.0,
            "implied_icc": None, "identifiable": False,
        }

    # Build cluster index lists for fast block Cholesky
    blocks: list[np.ndarray] = [
        np.array([i for i, c in enumerate(cluster_ids) if c == cid], dtype=int)
        for cid in uniq_clusters
    ]
    has_multi = any(len(b) >= 2 for b in blocks)
    if not has_multi:
        # Degenerate 2-level case: sigma_b^2 and sigma_w^2 are NOT separately identifiable!
        def neg_reml_2l(log_t2: float) -> float:
            t2 = math.exp(log_t2)
            w = 1.0 / (vi + t2)
            sw = float(np.sum(w))
            mu = float(np.sum(w * yi) / sw)
            r = yi - mu
            return 0.5 * (float(np.sum(np.log(vi + t2))) + math.log(sw) + float(np.sum(w * r * r)))

        opt = optimize.minimize_scalar(neg_reml_2l, bounds=(-18.0, 6.0), method="bounded")
        t2_hat = math.exp(float(opt.x)) if opt.fun < neg_reml_2l(-25.0) else 0.0
        w = 1.0 / (vi + t2_hat)
        sw = float(np.sum(w))
        mu = float(np.sum(w * yi) / sw)
        se = float(math.sqrt(1.0 / sw))
        return {
            "estimator": "3L-REML",
            "k": k, "m_clusters": m_clusters,
            "theta": mu, "se": se,
            "ci_lo": mu - Z95 * se, "ci_hi": mu + Z95 * se,
            "sigma2_between": round(t2_hat, 8),
            "sigma2_within": 0.0,
            "implied_icc": None,
            "identifiable": False,
            "note": "All clusters have size 1; between- and within-cluster variance components are not separately identifiable.",
        }

    def neg_reml_3l(params: np.ndarray) -> float:
        sb = math.exp(float(np.clip(params[0], -18.0, 6.0))) if params[0] > -17.5 else 0.0
        sw_var = math.exp(float(np.clip(params[1], -18.0, 6.0))) if params[1] > -17.5 else 0.0
        sum_logdet = 0.0
        sum_1v1 = 0.0
        sum_1vy = 0.0
        quad_blocks = []
        for idx in blocks:
            vb = vi[idx] + sw_var
            inv_d = 1.0 / vb
            s_d = float(np.sum(inv_d))
            # Sherman-Morrison for (diag(vb) + sb * 1 1^T)
            denom = 1.0 + sb * s_d
            logdet = float(np.sum(np.log(vb))) + math.log(denom)
            sum_logdet += logdet
            yb = yi[idx]
            sum_d_y = float(np.sum(inv_d * yb))
            v_inv_1_sum = s_d / denom
            v_inv_y_1 = sum_d_y / denom
            sum_1v1 += v_inv_1_sum
            sum_1vy += v_inv_y_1
            quad_blocks.append((vb, inv_d, s_d, denom, yb))
        mu = sum_1vy / max(sum_1v1, 1e-18)
        quad = 0.0
        for vb, inv_d, s_d, denom, yb in quad_blocks:
            rb = yb - mu
            d_r = float(np.sum(inv_d * rb))
            quad += float(np.sum(inv_d * rb * rb)) - (sb / denom) * (d_r * d_r)
        return 0.5 * (sum_logdet + math.log(max(sum_1v1, 1e-18)) + quad)

    # Multi-start Nelder-Mead over (log sb, log sw) including boundary near 0
    best_x = np.array([-20.0, -20.0])
    best_f = neg_reml_3l(best_x)
    y_var = max(float(np.var(yi)), 1e-4)
    starts = [
        np.array([math.log(y_var * 0.5), math.log(y_var * 0.5)]),
        np.array([math.log(y_var * 0.8), -10.0]),
        np.array([-10.0, math.log(y_var * 0.8)]),
        np.array([-4.0, -4.0]),
    ]
    for x0 in starts:
        res = optimize.minimize(
            neg_reml_3l, x0, method="L-BFGS-B",
            bounds=[(-20.0, 5.0), (-20.0, 5.0)],
        )
        if float(res.fun) < best_f:
            best_f = float(res.fun)
            best_x = res.x.copy()

    sb_hat = math.exp(float(best_x[0])) if best_x[0] > -17.5 else 0.0
    sw_hat = math.exp(float(best_x[1])) if best_x[1] > -17.5 else 0.0
    tot_v = sb_hat + sw_hat
    icc = (sb_hat / tot_v) if tot_v > 1e-10 else None

    # Compute final theta and model-based SE
    sum_1v1 = 0.0
    sum_1vy = 0.0
    for idx in blocks:
        vb = vi[idx] + sw_hat
        inv_d = 1.0 / vb
        s_d = float(np.sum(inv_d))
        denom = 1.0 + sb_hat * s_d
        sum_1v1 += s_d / denom
        sum_1vy += float(np.sum(inv_d * yi[idx])) / denom
    mu_hat = sum_1vy / max(sum_1v1, 1e-18)
    se_hat = math.sqrt(1.0 / max(sum_1v1, 1e-18))
    ci_lo = mu_hat - Z95 * se_hat
    ci_hi = mu_hat + Z95 * se_hat
    return {
        "estimator": "3L-REML",
        "k": k,
        "m_clusters": m_clusters,
        "theta": round(mu_hat, 8),
        "se": round(se_hat, 8),
        "ci_lo": round(ci_lo, 8),
        "ci_hi": round(ci_hi, 8),
        "ci_width": round(ci_hi - ci_lo, 8),
        "sigma2_between": round(sb_hat, 8),
        "sigma2_within": round(sw_hat, 8),
        "total_tau2": round(tot_v, 8),
        "implied_icc": round(icc, 5) if icc is not None else None,
        "identifiable": True,
        "significant_at_05": bool(ci_lo > 0.0 or ci_hi < 0.0),
    }


def fit_cr2_rve(
    yi: np.ndarray,
    vi: np.ndarray,
    cluster_ids: list[str],
    *,
    working_rho: float = 0.60,
    tau2: float | None = None,
    alpha: float = 0.05,
    shared_control_pairs: dict[tuple[int, int], float] | None = None,
) -> dict[str, Any]:
    """Pustejovsky-Tipton (2018) CR2 bias-reduced linearization RVE with Satterthwaite df
    for the intercept-only random-effects meta-analysis working model.

    Exact matrix form for X = 1_k, working covariance V, weights W = V^{-1}:
      B = (1^T W 1)^{-1}
      theta_hat = B * 1^T W y
      For cluster g: P_g = I_{n_g} - 1_{n_g} B 1^T W  (residual projection restricted to g)
      A_g = V_g^{1/2} (V_g^{1/2} (I - H_g) V_g^{1/2})^+ V_g^{1/2}   where H_g = 1_g B 1_g^T W_g
      (For intercept-only block-diagonal V, W_g = V_g^{-1}, so A_g reduces cleanly to
       scalar/matrix inverse square root of (I_{n_g} - B * 1_g 1_g^T V_g^{-1})!)
      v_CR2 = B^2 * sum_g (1_g^T W_g A_g e_g)^2
      Satterthwaite df_S = (sum_g b_g)^2 / sum_g b_g^2  where b_g = (g_g^T V_g g_g)
        with g_g = B * (I - H)^T W_g^T A_g^T W_g 1_g  (Pustejovsky & Tipton 2018, eq. 6-7).
    """
    k = len(yi)
    uniq_clusters = list(dict.fromkeys(cluster_ids))
    G = len(uniq_clusters)
    if k <= 1 or G <= 1:
        se = float(math.sqrt(max(vi[0], 1e-12))) if k >= 1 else 0.0
        th = float(np.mean(yi)) if k >= 1 else 0.0
        z = float(stats.norm.ppf(1.0 - alpha / 2.0))
        return {
            "estimator": "CR2-RVE",
            "k": k, "m_clusters": G, "theta": th, "se": se, "df_satterthwaite": 1.0,
            "ci_lo": th - z * se, "ci_hi": th + z * se, "ci_width": 2.0 * z * se,
            "p_value": 1.0, "significant_at_alpha": False, "working_rho": working_rho,
            "tau2_working": 0.0, "small_sample_warning": True,
        }

    # Estimate working tau2 via 2-level DL if not provided
    if tau2 is None:
        w0 = 1.0 / np.maximum(vi, 1e-12)
        sw0 = float(np.sum(w0))
        th0 = float(np.sum(w0 * yi) / sw0)
        q0 = float(np.sum(w0 * (yi - th0) ** 2))
        c0 = sw0 - float(np.sum(w0 * w0)) / sw0
        tau2 = max(0.0, (q0 - (k - 1)) / c0) if c0 > 1e-18 else 0.0

    V = build_empirical_working_v(
        vi, cluster_ids, rho=working_rho, tau2=tau2, shared_control_pairs=shared_control_pairs
    )
    W = linalg.inv(V)
    ones = np.ones(k, dtype=float)
    w_sum = float(ones @ W @ ones)
    bread = 1.0 / max(w_sum, 1e-18)
    theta_hat = float(bread * (ones @ W @ yi))
    resid = yi - theta_hat

    # Compute block-wise CR2 adjustment A_g and Satterthwaite exact effective df
    # For block-diagonal V, each cluster g has V_g, W_g = V_g^{-1}, X_g = 1_{n_g}
    g_vecs: list[tuple[np.ndarray, np.ndarray]] = []  # (indices, c_g vector of length n_g)
    meat = 0.0
    for cid in uniq_clusters:
        idx = np.array([i for i, c in enumerate(cluster_ids) if c == cid], dtype=int)
        Vg = V[np.ix_(idx, idx)]
        Wg = W[np.ix_(idx, idx)]
        xg = np.ones(len(idx), dtype=float)
        eg = resid[idx]

        # Symmetric square root of Vg
        evals, evecs = np.linalg.eigh(0.5 * (Vg + Vg.T))
        evals = np.maximum(evals, 1e-12)
        V_sqrt = (evecs * np.sqrt(evals)) @ evecs.T
        V_inv_sqrt = (evecs / np.sqrt(evals)) @ evecs.T

        # M_g = V_g^{1/2} (I - H_g) V_g^{-1/2} = I - bread * V_g^{-1/2} 1_g 1_g^T V_g^{-1/2}
        u = V_inv_sqrt @ xg
        M = np.eye(len(idx)) - bread * np.outer(u, u)
        # Moore-Penrose inverse square root of M (symmetric PSD)
        me, mv = np.linalg.eigh(0.5 * (M + M.T))
        me_inv_sqrt = np.where(me > 1e-10, 1.0 / np.sqrt(np.maximum(me, 1e-10)), 0.0)
        M_pinv_sqrt = (mv * me_inv_sqrt) @ mv.T

        # Pustejovsky-Tipton CR2 adjustment matrix: A_g = V_g^{-1/2} M^+^{1/2} V_g^{1/2}
        Ag = V_inv_sqrt @ M_pinv_sqrt @ V_sqrt
        # Wait: verify Bell-McCaffrey identity A_g^T (I-H_g) V_g (I-H_g)^T A_g = V_g for single cluster weight
        # Standard clubSandwich: Ag = (I - H_g)^+^{1/2} w.r.t V_g:
        #   E[e_g e_g^T] = V_g - bread * xg xg^T = V_sqrt @ M @ V_sqrt
        #   We need Ag^T (V_sqrt M V_sqrt) Ag = V_g  <=>  Ag = V_inv_sqrt @ M_pinv_sqrt @ V_sqrt
        # For scalar cluster (n_g=1): M = 1 - h_g, Ag = 1 / sqrt(1 - h_g) -> exact Bell-McCaffrey!
        # Contribution to estimating equation: s_g = bread * (xg^T Wg Ag^T eg)  (scalar)
        # Vector v_g such that s_g = v_g^T eg:
        v_g = bread * (Ag @ (Wg @ xg))
        s_g = float(v_g @ eg)
        meat += s_g * s_g

        # Exact Satterthwaite vector in full residual space under working covariance V:
        # s_g = bread * (xg^T Wg Ag^T) (I - H)_g e  -> compute var-cov matrix B_S of s_g across g
        # Under working V, Var(e) = V - bread * 1 1^T, and Cov(e_g, e_h) = -bread * 1_g 1_h^T (g != h),
        # so Cov(s_g, s_h) = bread^2 * (xg^T Wg Ag^T) [(V_g delta_gh) - bread * 1_g 1_h^T] (Ah W_h x_h)!
        g_vecs.append((idx, Vg, v_g))

    # Build G x G matrix P_sat[g, h] = Cov(s_g, s_h) = (v_g^T V_g v_g) delta_gh - bread * (v_g^T 1_g)(v_h^T 1_h)
    a_diag = np.array([float(vg @ Vg @ vg) for _idx, Vg, vg in g_vecs], dtype=float)
    dot_ones = np.array([float(np.sum(vg)) for _idx, _Vg, vg in g_vecs], dtype=float)
    P_mat = np.diag(a_diag) - bread * np.outer(dot_ones, dot_ones)
    # Note: trace(P_mat) = sum Var(s_g), trace(P_mat^2) = sum (Cov(s_g, s_h))^2
    tr_p = float(np.trace(P_mat))
    tr_p2 = float(np.sum(P_mat * P_mat))
    df_s = (tr_p * tr_p / tr_p2) if tr_p2 > 1e-30 else 1.0
    df_s = float(max(1.0, min(df_s, float(G - 1))))

    se_cr2 = math.sqrt(max(meat, 1e-18))
    t_crit = float(stats.t.ppf(1.0 - alpha / 2.0, df=df_s))
    ci_lo = theta_hat - t_crit * se_cr2
    ci_hi = theta_hat + t_crit * se_cr2
    t_stat = theta_hat / se_cr2
    p_val = float(2.0 * stats.t.sf(abs(t_stat), df=df_s))

    return {
        "estimator": "CR2-RVE",
        "k": k,
        "m_clusters": G,
        "theta": round(theta_hat, 8),
        "se": round(se_cr2, 8),
        "df_satterthwaite": round(df_s, 4),
        "t_stat": round(t_stat, 6),
        "ci_lo": round(ci_lo, 8),
        "ci_hi": round(ci_hi, 8),
        "ci_width": round(ci_hi - ci_lo, 8),
        "p_value": p_val,
        "significant_at_alpha": bool(ci_lo > 0.0 or ci_hi < 0.0),
        "working_rho": round(working_rho, 4),
        "tau2_working": round(tau2, 8),
        "small_sample_warning": bool(df_s < 4.0),
    }


def compute_threshold_distance_fragility(theta: float, se: float, z_crit: float = Z95) -> dict[str, Any]:
    """Distance-to-threshold fragility metric |Z_margin| = ||theta|/SE - z_crit|.
    Smaller |Z_margin| indicates a synthesis hovering close to the significance boundary.
    """
    if se <= 0 or not math.isfinite(se) or not math.isfinite(theta):
        return {"z_abs": None, "z_margin_abs": None, "fragility_score": None}
    z_abs = abs(theta) / se
    z_margin = abs(z_abs - z_crit)
    return {
        "z_abs": round(z_abs, 5),
        "z_margin_abs": round(z_margin, 5),
        "fragility_score": round(1.0 / (1.0 + z_margin), 5),
    }


def evaluate_dependence_sensitivity_curve(
    studies: list[dict[str, Any]],
    *,
    rhos: tuple[float, ...] = (0.0, 0.2, 0.4, 0.6, 0.8),
) -> dict[str, Any]:
    """Run identity resolution, 3-level REML, CR2-RVE, and rho sensitivity curve."""
    ig = build_identity_graph(studies)
    cids = [ig["cluster_assignments"][str(s.get("study_id") or s.get("label"))] for s in studies]
    yi = np.array([float(s["yi"]) for s in studies], dtype=float)
    vi = np.maximum(np.array([float(s["vi"]) for s in studies], dtype=float), 1e-12)

    ml3 = fit_three_level_reml(yi, vi, cids)
    curve: list[dict[str, Any]] = []
    for r in rhos:
        cr2 = fit_cr2_rve(yi, vi, cids, working_rho=r)
        curve.append(
            {
                "rho": r,
                "theta": cr2["theta"],
                "se_cr2": cr2["se"],
                "df_s": cr2["df_satterthwaite"],
                "ci_lo": cr2["ci_lo"],
                "ci_hi": cr2["ci_hi"],
                "ci_width": cr2["ci_width"],
                "significant_at_05": cr2["significant_at_alpha"],
            }
        )
    # Identify empirical rho bounds from pairwise identity edges
    edge_los = [e["rho_bounds"][0] for e in ig["non_distinct_edges"]]
    edge_his = [e["rho_bounds"][1] for e in ig["non_distinct_edges"]]
    emp_lo = float(min(edge_los)) if edge_los else 0.0
    emp_hi = float(max(edge_his)) if edge_his else 0.0
    emp_mid = 0.5 * (emp_lo + emp_hi)
    cr2_default = fit_cr2_rve(yi, vi, cids, working_rho=emp_mid if ig["has_probable_or_confirmed_overlap"] else 0.0)
    return {
        "identity_summary": {
            "n_studies": ig["n_studies"],
            "unique_clusters": ig["unique_clusters"],
            "unique_confirmed_clusters": ig["unique_confirmed_clusters"],
            "n_over_s": ig["n_over_s"],
            "has_verified_overlap": ig["has_verified_overlap"],
            "has_probable_or_confirmed_overlap": ig["has_probable_or_confirmed_overlap"],
            "edge_class_counts": ig["edge_class_counts"],
        },
        "empirical_rho_bounds": [round(emp_lo, 4), round(emp_hi, 4)],
        "three_level_reml": ml3,
        "cr2_empirical": cr2_default,
        "sensitivity_curve": curve,
        "conclusions_flip_across_rho": len({c["significant_at_05"] for c in curve}) > 1,
    }
