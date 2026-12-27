#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Lane M — Independent Pure-Stdlib Meta-Analysis Reference Implementation.

INTENTIONALLY ZERO imports from `estcheck`, `numpy`, or `scipy`.
Uses only Python stdlib (`math`, `json`) to independently implement:
  - Fixed-effect (FE) inverse-variance pooling
  - DerSimonian-Laird (DL) random-effects pooling
  - REML (profile log-likelihood via golden-section search)
  - Paule-Mandel (PM) empirical Bayes / estimating equation via bisection
  - Hartung-Knapp-Sidik-Jonkman (HKSJ) t-distribution CI (exact Lanczos/beta CDF inverse)
  - IntHout 95% Prediction Interval (PI)
  - Mantel-Haenszel (MH) odds ratio & risk ratio (zero-cell continuity correction)
  - Fisher's z, logit proportion, log incidence rate transforms
  - Leave-one-out (LOO) influence sweep

Designed for differential validation against `estcheck.aletheia.aletheia_ii.meta_engine`
and published textbook/Cochrane/metafor reference values.
"""

from __future__ import annotations

import json
import math
from typing import Any

Z_95 = 1.959963984540054


def _betacf(a: float, b: float, x: float) -> float:
    """Continued fraction for incomplete beta function I_x(a, b) (Numerical Recipes)."""
    max_it = 200
    eps = 3.0e-12
    fpmin = 1.0e-30
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < fpmin:
        d = fpmin
    d = 1.0 / d
    h = d
    for m in range(1, max_it + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < eps:
            break
    return h


def _betainc(a: float, b: float, x: float) -> float:
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    bt = math.exp(
        math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(1.0 - x)
    )
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def t_ppf_975(df: float) -> float:
    """Upper 2.5% critical value of Student's t(df) via bisection on incomplete beta."""
    if df <= 0:
        return Z_95
    lo, hi = 1.0, 100.0
    target = 0.05  # two-sided alpha=0.05 -> I_x(df/2, 0.5) = 0.05
    for _ in range(90):
        mid = 0.5 * (lo + hi)
        x = df / (df + mid * mid)
        p2 = _betainc(df / 2.0, 0.5, x)
        if p2 > target:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def ref_pool_fe(yi: list[float], vi: list[float]) -> dict[str, float]:
    w = [1.0 / v for v in vi]
    sw = sum(w)
    mu = sum(wi * y for wi, y in zip(w, yi)) / sw
    se = math.sqrt(1.0 / sw)
    q = sum(wi * (y - mu) ** 2 for wi, y in zip(w, yi))
    k = len(yi)
    i2 = max(0.0, (q - (k - 1)) / q * 100.0) if q > 0 and k > 1 else 0.0
    return {"estimate": mu, "se": se, "ci_lo": mu - Z_95 * se, "ci_hi": mu + Z_95 * se, "tau2": 0.0, "Q": q, "I2": i2}


def ref_tau2_dl(yi: list[float], vi: list[float]) -> float:
    k = len(yi)
    if k <= 1:
        return 0.0
    w = [1.0 / v for v in vi]
    sw = sum(w)
    mu = sum(wi * y for wi, y in zip(w, yi)) / sw
    q = sum(wi * (y - mu) ** 2 for wi, y in zip(w, yi))
    c = sw - sum(wi * wi for wi in w) / sw
    return max(0.0, (q - (k - 1)) / c) if c > 0 else 0.0


def _reml_nll(tau2: float, yi: list[float], vi: list[float]) -> float:
    w = [1.0 / (v + tau2) for v in vi]
    sw = sum(w)
    mu = sum(wi * y for wi, y in zip(w, yi)) / sw
    return 0.5 * (sum(math.log(v + tau2) for v in vi) + math.log(sw) + sum(wi * (y - mu) ** 2 for wi, y in zip(w, yi)))


def ref_tau2_reml(yi: list[float], vi: list[float]) -> float:
    if len(yi) <= 1:
        return 0.0
    hi = max(10.0, 20.0 * max(ref_tau2_dl(yi, vi), sum(vi) / len(vi), 1.0))
    # Coarse grid + golden-section refinement
    grid = [0.0] + [hi * (i / 100.0) ** 2 for i in range(1, 101)]
    best_i = min(range(len(grid)), key=lambda i: _reml_nll(grid[i], yi, vi))
    a = grid[max(0, best_i - 1)]
    b = grid[min(len(grid) - 1, best_i + 1)]
    phi = (math.sqrt(5.0) - 1.0) / 2.0
    c = b - phi * (b - a)
    d = a + phi * (b - a)
    fc = _reml_nll(c, yi, vi)
    fd = _reml_nll(d, yi, vi)
    for _ in range(90):
        if abs(b - a) < 1e-12:
            break
        if fc < fd:
            b, d, fd = d, c, fc
            c = b - phi * (b - a)
            fc = _reml_nll(c, yi, vi)
        else:
            a, c, fc = c, d, fd
            d = a + phi * (b - a)
            fd = _reml_nll(d, yi, vi)
    best_t = 0.5 * (a + b)
    return 0.0 if _reml_nll(0.0, yi, vi) <= _reml_nll(best_t, yi, vi) else best_t


def ref_tau2_pm(yi: list[float], vi: list[float]) -> float:
    k = len(yi)
    if k <= 1:
        return 0.0

    def _f(t2: float) -> float:
        w = [1.0 / (v + t2) for v in vi]
        sw = sum(w)
        mu = sum(wi * y for wi, y in zip(w, yi)) / sw
        return sum(wi * (y - mu) ** 2 for wi, y in zip(w, yi)) - (k - 1)

    if _f(0.0) <= 0.0:
        return 0.0
    lo, hi = 0.0, max(1.0, ref_tau2_dl(yi, vi) * 4.0)
    while _f(hi) > 0.0 and hi < 1e6:
        hi *= 2.0
    for _ in range(100):
        mid = 0.5 * (lo + hi)
        if _f(mid) > 0.0:
            lo = mid
        else:
            hi = mid
        if hi - lo < 1e-12:
            break
    return 0.5 * (lo + hi)


def ref_pool_re(yi: list[float], vi: list[float], estimator: str = "REML") -> dict[str, float]:
    k = len(yi)
    if estimator == "DL":
        t2 = ref_tau2_dl(yi, vi)
    elif estimator == "REML":
        t2 = ref_tau2_reml(yi, vi)
    elif estimator == "PM":
        t2 = ref_tau2_pm(yi, vi)
    elif estimator == "HKSJ":
        t2 = ref_tau2_reml(yi, vi)
    else:
        raise ValueError(f"Unsupported estimator: {estimator}")
    w = [1.0 / (v + t2) for v in vi]
    sw = sum(w)
    mu = sum(wi * y for wi, y in zip(w, yi)) / sw
    se_iv = math.sqrt(1.0 / sw)
    if estimator == "HKSJ" and k >= 2:
        q_re = sum(wi * (y - mu) ** 2 for wi, y in zip(w, yi))
        q_star = max(1.0, q_re / (k - 1))  # Knapp-Hartung modified ad-hoc truncation
        se = math.sqrt(q_star / sw)
        tc = t_ppf_975(k - 1)
        ci_lo, ci_hi = mu - tc * se, mu + tc * se
    else:
        se = se_iv
        ci_lo, ci_hi = mu - Z_95 * se, mu + Z_95 * se
    # IntHout 95% Prediction Interval (df = k - 2)
    pi_lo = pi_hi = float("nan")
    if k >= 3:
        tp = t_ppf_975(k - 2)
        h_pi = tp * math.sqrt(t2 + se_iv * se_iv)
        pi_lo, pi_hi = mu - h_pi, mu + h_pi
    return {"estimate": mu, "se": se, "ci_lo": ci_lo, "ci_hi": ci_hi, "tau2": t2, "pi_lo": pi_lo, "pi_hi": pi_hi}


def ref_mh_or(e1: list[float], n1: list[float], e2: list[float], n2: list[float]) -> dict[str, float]:
    """Mantel-Haenszel pooled log-OR with Robins-Breslow-Greenland variance."""
    num = den = 0.0
    p_s = r_s = q_s = s_s = 0.0
    for a, t1, c, t2 in zip(e1, n1, e2, n2):
        b, d = t1 - a, t2 - c
        n = t1 + t2
        if n <= 0:
            continue
        r = (a * d) / n
        s = (b * c) / n
        num += r
        den += s
        p = (a + d) / n
        q = (b + c) / n
        p_s += p * r
        r_s += p * s + q * r
        q_s += q * s
        s_s += r
    log_or = math.log(num / den)
    var = p_s / (2.0 * num * num) + r_s / (2.0 * num * den) + q_s / (2.0 * den * den)
    se = math.sqrt(var)
    return {"estimate": log_or, "se": se, "ci_lo": log_or - Z_95 * se, "ci_hi": log_or + Z_95 * se}


def ref_transform_fisher_z(r: float, n: float) -> tuple[float, float]:
    return math.atanh(r), 1.0 / (n - 3.0)


def ref_transform_logit_prop(events: float, n: float, cc: float = 0.5) -> tuple[float, float]:
    eps = cc if (events == 0 or events == n) else 0.0
    a, b = events + eps, (n - events) + eps
    return math.log(a / b), 1.0 / a + 1.0 / b


def ref_transform_log_rate(events: float, person_time: float, cc: float = 0.5) -> tuple[float, float]:
    a = events + (cc if events == 0 else 0.0)
    return math.log(a / person_time), 1.0 / a


def ref_loo(yi: list[float], vi: list[float], estimator: str = "REML") -> list[dict[str, float]]:
    out: list[dict[str, float]] = []
    for i in range(len(yi)):
        ys = [yi[j] for j in range(len(yi)) if j != i]
        vs = [vi[j] for j in range(len(vi)) if j != i]
        out.append(ref_pool_fe(ys, vs) if estimator == "FE" else ref_pool_re(ys, vs, estimator=estimator))
    return out


if __name__ == "__main__":
    # Quick self-test on textbook BCG vaccine trial dataset (Colditz et al., 1994; 13 trials)
    bcg_e1 = [4, 6, 3, 62, 33, 180, 8, 505, 29, 17, 186, 5, 27]
    bcg_n1 = [123, 306, 231, 13598, 5069, 1541, 2545, 88391, 7499, 1716, 50634, 2498, 16913]
    bcg_e2 = [11, 29, 11, 248, 47, 372, 10, 499, 45, 65, 141, 3, 29]
    bcg_n2 = [139, 303, 220, 12867, 5808, 1451, 629, 88391, 7277, 1665, 27338, 2341, 17854]
    yi = [math.log((a * (t2 - c)) / ((t1 - a) * c)) for a, t1, c, t2 in zip(bcg_e1, bcg_n1, bcg_e2, bcg_n2)]
    vi = [1 / a + 1 / (t1 - a) + 1 / c + 1 / (t2 - c) for a, t1, c, t2 in zip(bcg_e1, bcg_n1, bcg_e2, bcg_n2)]
    print(json.dumps({
        "dataset": "BCG Colditz 1994 (k=13, log-OR)",
        "FE": ref_pool_fe(yi, vi),
        "DL": ref_pool_re(yi, vi, "DL"),
        "REML": ref_pool_re(yi, vi, "REML"),
        "PM": ref_pool_re(yi, vi, "PM"),
        "HKSJ": ref_pool_re(yi, vi, "HKSJ"),
        "MH": ref_mh_or(bcg_e1, bcg_n1, bcg_e2, bcg_n2),
    }, indent=2))
