# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Counterfactual Meta-Analysis & Evidence Removal Engine (ALETHEIA II, v0.12.0).

Supports:
  - Binary 2x2 studies (e1, n1, e2, n2) -> log-OR, log-RR, RD, plus exact Mantel-Haenszel pooled estimator
  - Continuous studies (m1, sd1, n1, m2, sd2, n2) -> MD, Hedges' g (exact small-sample J correction)
  - Generic effect-size studies (yi, vi) or (effect, ci_lo, ci_hi, scale)
  - Pooling estimators: FE, DL, REML (profile log-likelihood), PM (Paule-Mandel),
    HKSJ (Hartung-Knapp-Sidik-Jonkman t-CI), GLS-RE, and NN-GLS-RE (nonnegative weights)
  - Diagnostics: Q, p_Q, I^2, tau^2, 95% Prediction Interval, LOO, LOCO (leave-one-cluster-out),
    Cook's distance, DFBETAS
  - Counterfactual removal analysis comparing original vs counterfactual subsets across all estimators.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Literal

import numpy as np
from scipy import optimize, stats

from estcheck.aletheia.anagnorisis.math_foundations import nn_gls_effective_count

ScaleType = Literal["log_or", "log_rr", "rd", "md", "smd", "generic", "log_hr"]
EstimatorType = Literal["FE", "DL", "REML", "PM", "HKSJ", "GLS-RE", "NN-GLS-RE", "MH"]


@dataclass(frozen=True)
class StudyRecord:
    """Normalized primary study record for meta-analysis reconstruction."""

    study_id: str
    label: str
    yi: float
    vi: float
    cluster_id: str | None = None
    retraction_status: str = "active"  # active | retracted | expression_of_concern | corrected
    sample_size: float | None = None
    e1: float | None = None
    n1: float | None = None
    e2: float | None = None
    n2: float | None = None
    doi: str | None = None
    pmid: str | None = None
    pub_year: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def se(self) -> float:
        return math.sqrt(max(self.vi, 1e-18))

    @classmethod
    def from_binary_2x2(
        cls,
        study_id: str,
        label: str,
        e1: float,
        n1: float,
        e2: float,
        n2: float,
        *,
        measure: Literal["log_or", "log_rr", "rd"] = "log_or",
        continuity_correction: float = 0.5,
        cluster_id: str | None = None,
        retraction_status: str = "active",
        doi: str | None = None,
        pmid: str | None = None,
        pub_year: int | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> "StudyRecord":
        if n1 <= 0 or n2 <= 0:
            raise ValueError(f"Group totals must be positive for {study_id}")
        a, b = float(e1), float(n1 - e1)
        c, d = float(e2), float(n2 - e2)
        if b < 0 or d < 0 or a < 0 or c < 0:
            raise ValueError(f"Invalid 2x2 counts for {study_id}: ({a},{b},{c},{d})")
        if measure in ("log_or", "log_rr") and (a == 0 or b == 0 or c == 0 or d == 0):
            cc = continuity_correction
            a_c, b_c, c_c, d_c = a + cc, b + cc, c + cc, d + cc
            n1_c, n2_c = n1 + 2 * cc, n2 + 2 * cc
        else:
            a_c, b_c, c_c, d_c = a, b, c, d
            n1_c, n2_c = n1, n2

        if measure == "log_or":
            yi = math.log((a_c * d_c) / (b_c * c_c))
            vi = 1.0 / a_c + 1.0 / b_c + 1.0 / c_c + 1.0 / d_c
        elif measure == "log_rr":
            yi = math.log((a_c / n1_c) / (c_c / n2_c))
            vi = 1.0 / a_c - 1.0 / n1_c + 1.0 / c_c - 1.0 / n2_c
        elif measure == "rd":
            p1, p2 = a / n1, c / n2
            yi = p1 - p2
            vi = max((p1 * (1.0 - p1)) / n1 + (p2 * (1.0 - p2)) / n2, 1e-12)
        else:
            raise ValueError(f"Unsupported binary measure: {measure}")

        return cls(
            study_id=study_id,
            label=label,
            yi=yi,
            vi=vi,
            cluster_id=cluster_id or study_id,
            retraction_status=retraction_status,
            sample_size=float(n1 + n2),
            e1=a,
            n1=float(n1),
            e2=c,
            n2=float(n2),
            doi=doi,
            pmid=pmid,
            pub_year=pub_year,
            metadata=metadata or {},
        )

    @classmethod
    def from_continuous(
        cls,
        study_id: str,
        label: str,
        m1: float,
        sd1: float,
        n1: float,
        m2: float,
        sd2: float,
        n2: float,
        *,
        measure: Literal["md", "smd"] = "smd",
        cluster_id: str | None = None,
        retraction_status: str = "active",
        doi: str | None = None,
        pmid: str | None = None,
        pub_year: int | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> "StudyRecord":
        if n1 < 2 or n2 < 2 or sd1 < 0 or sd2 < 0:
            raise ValueError(f"Invalid continuous inputs for {study_id}")
        if measure == "md":
            yi = m1 - m2
            vi = (sd1 * sd1) / n1 + (sd2 * sd2) / n2
        elif measure == "smd":
            df = n1 + n2 - 2.0
            sp2 = ((n1 - 1.0) * sd1 * sd1 + (n2 - 1.0) * sd2 * sd2) / df
            sp = math.sqrt(max(sp2, 1e-15))
            d_cohen = (m1 - m2) / sp
            # Exact Hedges' g correction factor J(df) using log-gamma for numerical stability
            j_corr = math.exp(
                math.lgamma(df / 2.0) - math.log(math.sqrt(df / 2.0)) - math.lgamma((df - 1.0) / 2.0)
            )
            yi = j_corr * d_cohen
            vi = (n1 + n2) / (n1 * n2) + (yi * yi) / (2.0 * (n1 + n2))
        else:
            raise ValueError(f"Unsupported continuous measure: {measure}")
        return cls(
            study_id=study_id,
            label=label,
            yi=yi,
            vi=max(vi, 1e-12),
            cluster_id=cluster_id or study_id,
            retraction_status=retraction_status,
            sample_size=float(n1 + n2),
            doi=doi,
            pmid=pmid,
            pub_year=pub_year,
            metadata=metadata or {},
        )

    @classmethod
    def from_effect_ci(
        cls,
        study_id: str,
        label: str,
        effect: float,
        ci_lo: float,
        ci_hi: float,
        *,
        scale: ScaleType = "log_or",
        z_crit: float = 1.959963984540054,
        cluster_id: str | None = None,
        retraction_status: str = "active",
        sample_size: float | None = None,
        doi: str | None = None,
        pmid: str | None = None,
        pub_year: int | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> "StudyRecord":
        if ci_hi <= ci_lo:
            raise ValueError(f"ci_hi must exceed ci_lo for {study_id}: {ci_lo}..{ci_hi}")
        if scale in ("log_or", "log_rr", "log_hr"):
            if effect <= 0 or ci_lo <= 0 or ci_hi <= 0:
                raise ValueError(f"Ratio scale {scale} requires positive effect & CI for {study_id}")
            yi = math.log(effect)
            se = (math.log(ci_hi) - math.log(ci_lo)) / (2.0 * z_crit)
        else:
            yi = float(effect)
            se = (ci_hi - ci_lo) / (2.0 * z_crit)
        if se <= 0 or not math.isfinite(se) or not math.isfinite(yi):
            raise ValueError(f"Non-finite effect/SE for {study_id}")
        return cls(
            study_id=study_id,
            label=label,
            yi=yi,
            vi=se * se,
            cluster_id=cluster_id or study_id,
            retraction_status=retraction_status,
            sample_size=sample_size,
            doi=doi,
            pmid=pmid,
            pub_year=pub_year,
            metadata=metadata or {},
        )


def _cochrans_q(yi: np.ndarray, vi: np.ndarray) -> tuple[float, float, float, float]:
    w = 1.0 / np.maximum(vi, 1e-18)
    theta_fe = float(np.sum(w * yi) / np.sum(w))
    q = float(np.sum(w * (yi - theta_fe) ** 2))
    df = len(yi) - 1
    p_q = float(stats.chi2.sf(q, df)) if df >= 1 else 1.0
    i2 = max(0.0, (q - df) / q * 100.0) if (df >= 1 and q > 0) else 0.0
    c = float(np.sum(w) - np.sum(w * w) / np.sum(w))
    return q, p_q, i2, c


def _tau2_dl(yi: np.ndarray, vi: np.ndarray) -> float:
    k = len(yi)
    if k <= 1:
        return 0.0
    q, _p_q, _i2, c = _cochrans_q(yi, vi)
    if c <= 1e-18:
        return 0.0
    return max(0.0, (q - (k - 1)) / c)


def _tau2_reml(yi: np.ndarray, vi: np.ndarray) -> float:
    """Exact REML tau^2 via profile restricted log-likelihood optimization."""
    k = len(yi)
    if k <= 1:
        return 0.0
    dl = _tau2_dl(yi, vi)
    upper = max(10.0 * dl + 1.0, float(np.var(yi)) * 20.0 + 1.0, 10.0)

    def neg_reml_ll(tau2: float) -> float:
        w = 1.0 / (vi + tau2)
        sw = float(np.sum(w))
        mu = float(np.sum(w * yi) / sw)
        return 0.5 * (float(np.sum(np.log(vi + tau2))) + math.log(sw) + float(np.sum(w * (yi - mu) ** 2)))

    def reml_grad(tau2: float) -> float:
        w = 1.0 / (vi + tau2)
        sw = float(np.sum(w))
        mu = float(np.sum(w * yi) / sw)
        return 0.5 * (float(np.sum(w)) - float(np.sum(w * w)) / sw - float(np.sum(w * w * (yi - mu) ** 2)))

    # If derivative at 0 is >= 0 and ll0 is lowest, boundary 0 is exact optimum
    res = optimize.minimize_scalar(neg_reml_ll, bounds=(0.0, upper), method="bounded", options={"xatol": 1e-12})
    best_t2 = float(res.x)
    best_val = float(res.fun)
    ll0 = neg_reml_ll(0.0)
    if ll0 <= best_val + 1e-14 and reml_grad(0.0) >= -1e-12:
        return 0.0
    # Refine interior optimum to <1e-12 via analytic score root-finding or analytic L-BFGS-B
    lo = max(0.0, best_t2 * 0.5 - 1e-6)
    hi = best_t2 * 1.5 + 1e-4
    if reml_grad(lo) < 0.0 and reml_grad(hi) > 0.0:
        return max(0.0, float(optimize.brentq(reml_grad, lo, hi, xtol=1e-14, rtol=1e-14)))
    res2 = optimize.minimize(
        lambda x: neg_reml_ll(float(x[0])),
        x0=[best_t2],
        jac=lambda x: np.array([reml_grad(float(x[0]))]),
        bounds=[(0.0, upper * 5.0)],
        method="L-BFGS-B",
        options={"ftol": 1e-15, "gtol": 1e-13},
    )
    if float(res2.fun) < best_val and float(res2.fun) < ll0:
        return max(0.0, float(res2.x[0]))
    return max(0.0, best_t2)


def _tau2_pm(yi: np.ndarray, vi: np.ndarray) -> float:
    """Exact Paule-Mandel empirical Bayes tau^2 solving Q(tau^2) = k - 1."""
    k = len(yi)
    if k <= 1:
        return 0.0
    target = float(k - 1)

    def f(tau2: float) -> float:
        w = 1.0 / (vi + tau2)
        mu = float(np.sum(w * yi) / np.sum(w))
        return float(np.sum(w * (yi - mu) ** 2)) - target

    if f(0.0) <= 0.0:
        return 0.0
    hi = max(_tau2_dl(yi, vi) * 2.0 + 1.0, float(np.var(yi)) * 10.0 + 1.0)
    while f(hi) > 0.0 and hi < 1e8:
        hi *= 4.0
    if f(hi) > 0.0:
        return hi
    return max(0.0, float(optimize.brentq(f, 0.0, hi, xtol=1e-12, rtol=1e-12)))


def build_cluster_correlation_matrix(
    studies: list[StudyRecord],
    *,
    within_cluster_rho: float = 0.5,
) -> np.ndarray:
    """Construct block-diagonal PSD correlation matrix R from cluster_id memberships."""
    k = len(studies)
    R = np.eye(k, dtype=float)
    rho = max(0.0, min(0.9999, float(within_cluster_rho)))
    for i in range(k):
        ci = studies[i].cluster_id or studies[i].study_id
        for j in range(i + 1, k):
            cj = studies[j].cluster_id or studies[j].study_id
            if ci == cj:
                R[i, j] = R[j, i] = rho
    return R


def mantel_haenszel_pool(
    studies: list[StudyRecord],
    *,
    measure: Literal["log_or", "log_rr"] = "log_or",
    alpha: float = 0.05,
) -> dict[str, Any]:
    """Exact Mantel-Haenszel pooled estimator (Robins-Breslow-Greenland variance for OR)."""
    if not studies or any(s.e1 is None or s.n1 is None or s.e2 is None or s.n2 is None for s in studies):
        raise ValueError("Mantel-Haenszel requires 2x2 counts (e1, n1, e2, n2) for all studies")
    z = float(stats.norm.ppf(1.0 - alpha / 2.0))
    if measure == "log_or":
        R_sum = 0.0
        S_sum = 0.0
        PR = PS = QR = QS = 0.0
        for s in studies:
            a, b = float(s.e1), float(s.n1 - s.e1)
            c, d = float(s.e2), float(s.n2 - s.e2)
            N = a + b + c + d
            if N <= 0:
                continue
            r_i = (a * d) / N
            s_i = (b * c) / N
            p_i = (a + d) / N
            q_i = (b + c) / N
            R_sum += r_i
            S_sum += s_i
            PR += p_i * r_i
            PS += p_i * s_i
            QR += q_i * r_i
            QS += q_i * s_i
        if R_sum <= 0 or S_sum <= 0:
            raise ValueError("Degenerate zero Mantel-Haenszel margin")
        theta = math.log(R_sum / S_sum)
        # Robins-Breslow-Greenland (1986) variance estimator
        var = PR / (2.0 * R_sum * R_sum) + (PS + QR) / (2.0 * R_sum * S_sum) + QS / (2.0 * S_sum * S_sum)
        se = math.sqrt(max(var, 1e-18))
    else:
        num = den = v_num = 0.0
        for s in studies:
            a, n1 = float(s.e1), float(s.n1)
            c, n2 = float(s.e2), float(s.n2)
            N = n1 + n2
            if N <= 0:
                continue
            num += (a * n2) / N
            den += (c * n1) / N
            v_num += ((a + c) * n1 * n2 - a * c * N) / (N * N)
        if num <= 0 or den <= 0:
            raise ValueError("Degenerate zero Mantel-Haenszel RR margin")
        theta = math.log(num / den)
        var = v_num / (num * den)
        se = math.sqrt(max(var, 1e-18))

    ci_lo = theta - z * se
    ci_hi = theta + z * se
    z_stat = theta / se
    p_val = float(2.0 * stats.norm.sf(abs(z_stat)))
    return {
        "estimator": "MH",
        "k": len(studies),
        "theta": theta,
        "se": se,
        "ci_lo": ci_lo,
        "ci_hi": ci_hi,
        "exp_theta": math.exp(theta),
        "exp_ci_lo": math.exp(ci_lo),
        "exp_ci_hi": math.exp(ci_hi),
        "p_value": p_val,
        "significant_at_alpha": bool(ci_lo > 0.0 or ci_hi < 0.0),
    }


def pool_meta_analysis(
    studies: list[StudyRecord],
    *,
    estimator: EstimatorType = "REML",
    scale: ScaleType = "generic",
    alpha: float = 0.05,
    corr_matrix: np.ndarray | None = None,
    within_cluster_rho: float = 0.5,
) -> dict[str, Any]:
    """Run a single meta-analysis estimator with full heterogeneity and interval diagnostics."""
    k = len(studies)
    if k == 0:
        raise ValueError("Cannot pool empty study list")
    if estimator == "MH":
        if scale not in ("log_or", "log_rr"):
            raise ValueError(f"Mantel-Haenszel requires scale in ('log_or', 'log_rr'), got {scale!r}")
        return mantel_haenszel_pool(studies, measure=scale, alpha=alpha)

    yi = np.array([s.yi for s in studies], dtype=float)
    vi = np.maximum(np.array([s.vi for s in studies], dtype=float), 1e-18)
    z_crit = float(stats.norm.ppf(1.0 - alpha / 2.0))
    q, p_q, i2, _c = _cochrans_q(yi, vi)

    if k == 1:
        se = float(math.sqrt(vi[0]))
        theta = float(yi[0])
        ci_lo, ci_hi = theta - z_crit * se, theta + z_crit * se
        return {
            "estimator": estimator,
            "scale": scale,
            "k": 1,
            "theta": theta,
            "se": se,
            "ci_lo": ci_lo,
            "ci_hi": ci_hi,
            "pi_lo": ci_lo,
            "pi_hi": ci_hi,
            "tau2": 0.0,
            "q": 0.0,
            "p_q": 1.0,
            "i2": 0.0,
            "p_value": float(2.0 * stats.norm.sf(abs(theta / se))),
            "significant_at_alpha": bool(ci_lo > 0.0 or ci_hi < 0.0),
            "weights_pct": [100.0],
            "n_eff_weights": 1.0,
            "exp_theta": math.exp(theta) if scale.startswith("log_") else None,
            "exp_ci_lo": math.exp(ci_lo) if scale.startswith("log_") else None,
            "exp_ci_hi": math.exp(ci_hi) if scale.startswith("log_") else None,
        }

    if estimator == "FE":
        tau2 = 0.0
    elif estimator in ("DL",):
        tau2 = _tau2_dl(yi, vi)
    elif estimator in ("REML", "HKSJ", "GLS-RE", "NN-GLS-RE"):
        tau2 = _tau2_reml(yi, vi)
    elif estimator == "PM":
        tau2 = _tau2_pm(yi, vi)
    else:
        raise ValueError(f"Unknown estimator: {estimator}")

    if estimator in ("GLS-RE", "NN-GLS-RE"):
        R = corr_matrix if corr_matrix is not None else build_cluster_correlation_matrix(studies, within_cluster_rho=within_cluster_rho)
        R = 0.5 * (R + R.T)
        # Sampling covariance: diag(se) R diag(se) + tau2 * I (between-study heterogeneity independent across studies)
        se_vec = np.sqrt(vi)
        Sigma = np.outer(se_vec, se_vec) * R + np.diag(np.full(k, tau2))
        # Ensure strict PD for inversion
        min_eig = float(np.min(np.linalg.eigvalsh(Sigma)))
        if min_eig <= 1e-12:
            Sigma = Sigma + np.eye(k) * (1e-10 - min_eig)
        if estimator == "GLS-RE":
            ones = np.ones(k)
            inv_s_1 = np.linalg.solve(Sigma, ones)
            denom = float(np.sum(inv_s_1))
            w_norm = inv_s_1 / denom
            theta = float(w_norm @ yi)
            var_theta = 1.0 / denom
            se = math.sqrt(max(var_theta, 1e-18))
            has_neg = bool(np.any(w_norm < -1e-9))
        else:
            # Exact nonnegative minimum-variance weighting over Sigma
            nn = nn_gls_effective_count(Sigma / float(np.max(np.diag(Sigma))))
            w_norm = np.array(nn["weights"], dtype=float)
            theta = float(w_norm @ yi)
            var_theta = float(w_norm @ (Sigma @ w_norm))
            se = math.sqrt(max(var_theta, 1e-18))
            has_neg = False
        ci_lo = theta - z_crit * se
        ci_hi = theta + z_crit * se
        z_stat = theta / se
        p_val = float(2.0 * stats.norm.sf(abs(z_stat)))
        weights_pct = [float(x * 100.0) for x in w_norm]
        nn_eff = 1.0 / max(float(np.sum(w_norm * w_norm)), 1e-12)
        extra = {"has_negative_weights": has_neg, "nn_gls_corr_n_eff": float(nn_gls_effective_count(R)["n_eff"])}
    else:
        w = 1.0 / (vi + tau2)
        sw = float(np.sum(w))
        w_norm = w / sw
        theta = float(np.sum(w_norm * yi))
        se_std = math.sqrt(1.0 / sw)
        if estimator == "HKSJ":
            # Hartung-Knapp-Sidik-Jonkman with Knapp-Hartung ad-hoc modification max(1, q_hk)
            q_hk = float(np.sum(w * (yi - theta) ** 2)) / (k - 1)
            q_hk_mod = max(1.0, q_hk)
            se = math.sqrt(q_hk_mod / sw)
            t_crit = float(stats.t.ppf(1.0 - alpha / 2.0, df=k - 1))
            ci_lo = theta - t_crit * se
            ci_hi = theta + t_crit * se
            p_val = float(2.0 * stats.t.sf(abs(theta / se), df=k - 1))
            extra = {"q_hksj": q_hk, "q_hksj_modified": q_hk_mod, "df": k - 1}
        else:
            se = se_std
            ci_lo = theta - z_crit * se
            ci_hi = theta + z_crit * se
            p_val = float(2.0 * stats.norm.sf(abs(theta / se)))
            extra = {}
        weights_pct = [float(x * 100.0) for x in w_norm]
        nn_eff = 1.0 / max(float(np.sum(w_norm * w_norm)), 1e-12)

    # 95% Prediction Interval (IntHout et al. 2016: t_{k-2} * sqrt(tau2 + se^2))
    if k >= 3 and tau2 > 0:
        t_pi = float(stats.t.ppf(1.0 - alpha / 2.0, df=k - 2))
        pi_half = t_pi * math.sqrt(tau2 + se * se)
        pi_lo, pi_hi = theta - pi_half, theta + pi_half
    else:
        pi_lo, pi_hi = ci_lo, ci_hi

    out = {
        "estimator": estimator,
        "scale": scale,
        "k": k,
        "theta": theta,
        "se": se,
        "ci_lo": ci_lo,
        "ci_hi": ci_hi,
        "pi_lo": pi_lo,
        "pi_hi": pi_hi,
        "tau2": tau2,
        "q": q,
        "p_q": p_q,
        "i2": i2,
        "p_value": p_val,
        "significant_at_alpha": bool(ci_lo > 0.0 or ci_hi < 0.0),
        "weights_pct": weights_pct,
        "n_eff_weights": nn_eff,
        "exp_theta": math.exp(theta) if scale.startswith("log_") else None,
        "exp_ci_lo": math.exp(ci_lo) if scale.startswith("log_") else None,
        "exp_ci_hi": math.exp(ci_hi) if scale.startswith("log_") else None,
        "exp_pi_lo": math.exp(pi_lo) if scale.startswith("log_") else None,
        "exp_pi_hi": math.exp(pi_hi) if scale.startswith("log_") else None,
    }
    out.update(extra)
    return out


def compute_influence_diagnostics(
    studies: list[StudyRecord],
    *,
    estimator: EstimatorType = "REML",
    scale: ScaleType = "generic",
    alpha: float = 0.05,
) -> list[dict[str, Any]]:
    """Leave-one-out (LOO), DFBETAS, Cook's distance, and per-study significance flip."""
    full = pool_meta_analysis(studies, estimator=estimator, scale=scale, alpha=alpha)
    th0, se0, sig0 = full["theta"], full["se"], full["significant_at_alpha"]
    rows: list[dict[str, Any]] = []
    if len(studies) <= 1:
        return rows
    for i, s in enumerate(studies):
        sub = [x for j, x in enumerate(studies) if j != i]
        r = pool_meta_analysis(sub, estimator=estimator, scale=scale, alpha=alpha)
        diff = th0 - r["theta"]
        dfbetas = diff / max(r["se"], 1e-12)
        cooks_d = (diff * diff) / max(se0 * se0, 1e-12)
        rows.append(
            {
                "study_id": s.study_id,
                "label": s.label,
                "retraction_status": s.retraction_status,
                "weight_pct": full["weights_pct"][i],
                "theta_without": r["theta"],
                "ci_lo_without": r["ci_lo"],
                "ci_hi_without": r["ci_hi"],
                "i2_without": r["i2"],
                "tau2_without": r["tau2"],
                "delta_theta": r["theta"] - th0,
                "dfbetas": dfbetas,
                "cooks_d": cooks_d,
                "ci_crosses_null_flip": bool(r["significant_at_alpha"] != sig0),
                "direction_reversal": bool(th0 != 0.0 and r["theta"] != 0.0 and (th0 > 0) != (r["theta"] > 0)),
            }
        )
    return rows


def compute_loco_diagnostics(
    studies: list[StudyRecord],
    *,
    estimator: EstimatorType = "REML",
    scale: ScaleType = "generic",
    alpha: float = 0.05,
) -> list[dict[str, Any]]:
    """Leave-one-dependency-cluster-out (LOCO) influence analysis."""
    clusters = sorted({s.cluster_id or s.study_id for s in studies})
    if len(clusters) <= 1:
        return []
    full = pool_meta_analysis(studies, estimator=estimator, scale=scale, alpha=alpha)
    out = []
    for cid in clusters:
        sub = [s for s in studies if (s.cluster_id or s.study_id) != cid]
        if not sub:
            continue
        r = pool_meta_analysis(sub, estimator=estimator, scale=scale, alpha=alpha)
        out.append(
            {
                "cluster_id": cid,
                "studies_removed": len(studies) - len(sub),
                "theta_without": r["theta"],
                "delta_theta": r["theta"] - full["theta"],
                "ci_crosses_null_flip": bool(r["significant_at_alpha"] != full["significant_at_alpha"]),
                "direction_reversal": bool(
                    full["theta"] != 0.0 and r["theta"] != 0.0 and (full["theta"] > 0) != (r["theta"] > 0)
                ),
                "delta_i2": r["i2"] - full["i2"],
            }
        )
    out.sort(key=lambda x: abs(x["delta_theta"]), reverse=True)
    return out


def compare_counterfactual(
    studies: list[StudyRecord],
    remove_ids: set[str],
    *,
    scale: ScaleType = "generic",
    estimators: tuple[EstimatorType, ...] = ("FE", "DL", "REML", "HKSJ"),
    alpha: float = 0.05,
    rel_change_threshold: float = 0.10,
    abs_change_threshold: float = 0.10,
    i2_change_threshold: float = 15.0,
) -> dict[str, Any]:
    """Compare original vs counterfactual study set across multiple estimators."""
    kept = [s for s in studies if s.study_id not in remove_ids]
    removed = [s for s in studies if s.study_id in remove_ids]
    if not kept:
        return {
            "status": "all_studies_removed",
            "k_original": len(studies),
            "k_counterfactual": 0,
            "removed_count": len(removed),
            "removed_ids": sorted(remove_ids),
        }

    per_est: dict[str, Any] = {}
    for est in estimators:
        orig = pool_meta_analysis(studies, estimator=est, scale=scale, alpha=alpha)
        cf = pool_meta_analysis(kept, estimator=est, scale=scale, alpha=alpha)
        abs_delta = cf["theta"] - orig["theta"]
        rel_pct = (abs_delta / abs(orig["theta"]) * 100.0) if abs(orig["theta"]) > 1e-12 else 0.0
        sig_flip = bool(orig["significant_at_alpha"] != cf["significant_at_alpha"])
        dir_flip = bool(orig["theta"] != 0.0 and cf["theta"] != 0.0 and (orig["theta"] > 0) != (cf["theta"] > 0))
        d_i2 = cf["i2"] - orig["i2"]
        d_tau2 = cf["tau2"] - orig["tau2"]
        material = bool(
            sig_flip
            or dir_flip
            or abs(rel_pct) >= rel_change_threshold * 100.0
            or abs(abs_delta) >= abs_change_threshold
            or abs(d_i2) >= i2_change_threshold
        )
        per_est[est] = {
            "original": orig,
            "counterfactual": cf,
            "abs_effect_change": abs_delta,
            "relative_effect_change_pct": rel_pct,
            "ci_crosses_null_flip": sig_flip,
            "direction_reversal": dir_flip,
            "delta_i2": d_i2,
            "delta_tau2": d_tau2,
            "conclusion_materially_changed": material,
        }

    primary = per_est["REML"] if "REML" in per_est else next(iter(per_est.values()))
    return {
        "status": "ok",
        "k_original": len(studies),
        "k_counterfactual": len(kept),
        "removed_count": len(removed),
        "removed_ids": [s.study_id for s in removed],
        "removed_weight_pct_reml": sum(
            primary["original"]["weights_pct"][i]
            for i, s in enumerate(studies)
            if s.study_id in remove_ids
        ),
        "estimators": per_est,
        "summary_reml": {
            "abs_effect_change": primary["abs_effect_change"],
            "relative_effect_change_pct": primary["relative_effect_change_pct"],
            "ci_crosses_null_flip": primary["ci_crosses_null_flip"],
            "direction_reversal": primary["direction_reversal"],
            "delta_i2": primary["delta_i2"],
            "delta_tau2": primary["delta_tau2"],
            "conclusion_materially_changed": primary["conclusion_materially_changed"],
        },
    }
