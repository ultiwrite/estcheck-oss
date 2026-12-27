# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Lane S — New Quantitative Discovery Methods (with Counterexample Diagnostics).

Implements three formally specified methods from 04_MATHEMATICAL_METHODS.md:
  1. Extraction-Induced Fragility Gap (`extraction_fragility_gap`, ΔF_ext)
  2. Evidence Depreciation Curve (`evidence_depreciation_curve`, D(t) + survival half-life)
  3. Cross-Review Overlap-Adjusted Disagreement (`overlap_adjusted_disagreement`, Z_overlap)

Each method exposes explicit boundary conditions and counterexample checks.
"""

from __future__ import annotations

import math
from typing import Any


def _iv_pool_reml_simple(yi: list[float], vi: list[float]) -> tuple[float, float, list[float], float]:
    """Quick DL/IV random-effects pool returning (theta_hat, se_hat, weights, tau2)."""
    k = len(yi)
    w_fe = [1.0 / max(v, 1e-12) for v in vi]
    sw = sum(w_fe)
    mu_fe = sum(w * y for w, y in zip(w_fe, yi)) / sw
    q = sum(w * (y - mu_fe) ** 2 for w, y in zip(w_fe, yi))
    c = sw - sum(w * w for w in w_fe) / sw
    tau2 = max(0.0, (q - (k - 1)) / c) if c > 0 and k > 1 else 0.0
    w_re = [1.0 / max(v + tau2, 1e-12) for v in vi]
    sw_re = sum(w_re)
    mu_re = sum(w * y for w, y in zip(w_re, yi)) / sw_re
    se_re = math.sqrt(1.0 / sw_re)
    return mu_re, se_re, w_re, tau2


def extraction_fragility_gap(
    yi: list[float],
    vi_printed: list[float],
    sigma_ext: list[float],
    *,
    z_crit: float = 1.959963984540054,
) -> dict[str, Any]:
    """Quantify CI inflation and false null crossings caused purely by digitization noise.

    Counterexample built-in: when sigma_ext << SE_i (high-DPI vector SVG), ΔF_ext -> 0.
    """
    if len(yi) < 2 or len(yi) != len(vi_printed) or len(yi) != len(sigma_ext):
        raise ValueError("Mismatched or insufficient arrays for extraction_fragility_gap")
    mu_p, se_p, _, tau2_p = _iv_pool_reml_simple(yi, vi_printed)
    vi_geom = [vp + se * se for vp, se in zip(vi_printed, sigma_ext)]
    mu_g, se_g, _, tau2_g = _iv_pool_reml_simple(yi, vi_geom)

    lo_p, hi_p = mu_p - z_crit * se_p, mu_p + z_crit * se_p
    lo_g, hi_g = mu_g - z_crit * se_g, mu_g + z_crit * se_g
    sig_p = (lo_p > 0.0 or hi_p < 0.0)
    sig_g = (lo_g > 0.0 or hi_g < 0.0)
    width_p = hi_p - lo_p
    width_g = hi_g - lo_g
    delta_f = (width_g / width_p - 1.0) if width_p > 0 else 0.0

    return {
        "printed": {"est": mu_p, "se": se_p, "ci_lo": lo_p, "ci_hi": hi_p, "ci_width": width_p, "significant": sig_p, "tau2": tau2_p},
        "with_extraction_noise": {"est": mu_g, "se": se_g, "ci_lo": lo_g, "ci_hi": hi_g, "ci_width": width_g, "significant": sig_g, "tau2": tau2_g},
        "delta_f_ext_ci_inflation": delta_f,
        "induced_false_null_crossing": bool(sig_p and not sig_g),
        "max_sigma_ext_to_se_ratio": max(se / math.sqrt(max(vp, 1e-12)) for se, vp in zip(sigma_ext, vi_printed)),
    }


def evidence_depreciation_curve(
    yi: list[float],
    vi: list[float],
    removal_years: list[float | None],
    *,
    t0: float,
    horizon_years: int = 10,
) -> dict[str, Any]:
    """Compute baseline inverse-variance weight survival curve D(t) in [0, 1].

    Explicitly separates weight depreciation from conclusion reversal: a high-weight
    study whose effect equals the remaining pool produces D(t) drop with ~0 shift.
    """
    if len(yi) < 2 or len(yi) != len(vi) or len(yi) != len(removal_years):
        raise ValueError("Mismatched or insufficient arrays for evidence_depreciation_curve")
    base_mu, base_se, base_w, _ = _iv_pool_reml_simple(yi, vi)
    total_w = sum(base_w)
    points: list[dict[str, Any]] = []
    half_life: float | None = None

    for dt_yr in range(horizon_years + 1):
        t = t0 + dt_yr
        active_idx = [i for i, ry in enumerate(removal_years) if ry is None or ry > t]
        d_t = sum(base_w[i] for i in active_idx) / total_w if total_w > 0 else 0.0
        if half_life is None and d_t <= 0.5:
            half_life = float(dt_yr)
        if len(active_idx) >= 2:
            cur_mu, cur_se, _, _ = _iv_pool_reml_simple([yi[i] for i in active_idx], [vi[i] for i in active_idx])
            est_shift = abs(cur_mu - base_mu)
        elif len(active_idx) == 1:
            cur_mu = yi[active_idx[0]]
            est_shift = abs(cur_mu - base_mu)
        else:
            cur_mu = None
            est_shift = None
        points.append(
            {
                "year": t,
                "elapsed_years": dt_yr,
                "active_k": len(active_idx),
                "D_t": d_t,
                "pooled_est": cur_mu,
                "abs_est_shift": est_shift,
            }
        )

    final_d = points[-1]["D_t"]
    final_shift = points[-1]["abs_est_shift"]
    return {
        "t0": t0,
        "baseline_est": base_mu,
        "baseline_se": base_se,
        "final_D_t": final_d,
        "weight_depreciated_pct": (1.0 - final_d) * 100.0,
        "survival_half_life_years": half_life,
        "final_abs_est_shift": final_shift,
        "depreciation_without_reversal_counterexample": bool(final_d < 0.75 and final_shift is not None and final_shift < 0.05),
        "curve": points,
    }


def overlap_adjusted_disagreement(
    studies_a: dict[str, tuple[float, float]],  # study_key -> (yi, vi)
    studies_b: dict[str, tuple[float, float]],
    *,
    alpha: float = 0.05,
) -> dict[str, Any]:
    """Compare naive vs study-overlap-covariance-adjusted Z test between two reviews A and B.

    Reduces false "contradiction" flags when reviews share primary studies, while
    preserving genuine divergence from differing inclusion criteria or estimates.
    """
    if len(studies_a) < 2 or len(studies_b) < 2:
        raise ValueError("Each review needs >= 2 studies for overlap_adjusted_disagreement")
    keys_a = list(studies_a.keys())
    keys_b = list(studies_b.keys())
    mu_a, se_a, w_a_list, _ = _iv_pool_reml_simple([studies_a[k][0] for k in keys_a], [studies_a[k][1] for k in keys_a])
    mu_b, se_b, w_b_list, _ = _iv_pool_reml_simple([studies_b[k][0] for k in keys_b], [studies_b[k][1] for k in keys_b])
    sw_a = sum(w_a_list)
    sw_b = sum(w_b_list)
    wa = {k: w for k, w in zip(keys_a, w_a_list)}
    wb = {k: w for k, w in zip(keys_b, w_b_list)}

    overlap = sorted(set(keys_a) & set(keys_b))
    union_n = len(set(keys_a) | set(keys_b))
    jaccard = len(overlap) / max(union_n, 1)

    cov_ab = 0.0
    for k in overlap:
        va = studies_a[k][1]
        vb = studies_b[k][1]
        # Shared primary-study sampling variance contribution (conservative minimum if study reported differently)
        cov_ab += (wa[k] * wb[k] * min(va, vb)) / (sw_a * sw_b)

    diff = mu_a - mu_b
    var_naive = se_a * se_a + se_b * se_b
    var_adj = max(var_naive - 2.0 * cov_ab, 1e-12)
    z_naive = diff / math.sqrt(max(var_naive, 1e-12))
    z_adj = diff / math.sqrt(var_adj)

    # Normal two-sided p-value via erfc (zero external dependency)
    p_naive = math.erfc(abs(z_naive) / math.sqrt(2.0))
    p_adj = math.erfc(abs(z_adj) / math.sqrt(2.0))

    return {
        "n_a": len(studies_a),
        "n_b": len(studies_b),
        "n_overlap": len(overlap),
        "jaccard_overlap": jaccard,
        "est_a": mu_a,
        "est_b": mu_b,
        "diff": diff,
        "var_naive": var_naive,
        "cov_ab": cov_ab,
        "var_overlap_adjusted": var_adj,
        "z_naive": z_naive,
        "p_naive": p_naive,
        "z_overlap_adjusted": z_adj,
        "p_overlap_adjusted": p_adj,
        "naive_flags_disagreement": p_naive < alpha,
        "adjusted_flags_disagreement": p_adj < alpha,
        "variance_reduction_ratio": (1.0 - var_adj / var_naive) if var_naive > 0 else 0.0,
    }
