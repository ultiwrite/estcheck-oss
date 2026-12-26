# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Proper interval and probabilistic scoring rules for evidence-dependency evaluation.

Replaces apples-to-apples-invalid coverage-only comparisons (such as ARCHĒ v0.9.0's comparison of
wide interval coverage against narrow point-estimate tolerance) with strictly proper scoring rules:
- Winkler / Gneiting-Raftery Interval Score S_alpha([L, U], y)
- Brier Score and Binary Log-Loss
- Selective Prediction / Abstention Risk-Coverage Curve (AURC)
- Cluster-Aware Nonparametric Bootstrap 95% Confidence Intervals
"""

from __future__ import annotations

import math
import random
from collections import defaultdict
from typing import Any, Callable, Sequence


def winkler_interval_score(
    lower: float,
    upper: float,
    truth: float,
    *,
    alpha: float = 0.05,
) -> float:
    """Strictly proper Winkler / Gneiting-Raftery (2007) Interval Score at nominal level (1 - alpha).

    S_alpha([L, U], y) = (U - L) + (2 / alpha) * max(0, L - y) + (2 / alpha) * max(0, y - U).

    Lower is strictly better. Trivial ultra-wide intervals (e.g., [1, N]) are directly penalized
    by their width (U - L), while overconfident point intervals [p, p] that miss y pay the
    (2 / alpha) * distance miscoverage penalty.
    """
    if not (0.0 < alpha < 1.0):
        raise ValueError(f"alpha must lie in (0, 1), got {alpha}")
    lo = float(min(lower, upper))
    hi = float(max(lower, upper))
    y = float(truth)
    width = hi - lo
    below = max(0.0, lo - y)
    above = max(0.0, y - hi)
    return width + (2.0 / alpha) * (below + above)


def evaluate_interval_predictions(
    intervals: Sequence[tuple[float, float]],
    truths: Sequence[float],
    *,
    alpha: float = 0.05,
    normalizers: Sequence[float] | None = None,
) -> dict[str, Any]:
    """Evaluate a sequence of [lower, upper] interval predictions against scalar truths.

    Returns mean Winkler Interval Score (both raw and optionally normalized by N), empirical coverage,
    mean sharpness (width), mean miscoverage penalty, and fraction of intervals wider than 50% of N.
    """
    if len(intervals) != len(truths):
        raise ValueError("intervals and truths must have identical lengths")
    m = len(truths)
    if m == 0:
        return {
            "n": 0,
            "alpha": alpha,
            "empirical_coverage": 0.0,
            "mean_width": 0.0,
            "mean_width_fraction": None,
            "mean_miscoverage_penalty": 0.0,
            "mean_winkler_score": 0.0,
            "mean_normalized_winkler_score": None,
            "trivial_wide_fraction_ge_50pct": None,
        }

    covered = 0
    widths: list[float] = []
    penalties: list[float] = []
    scores: list[float] = []
    norm_widths: list[float] = []
    norm_scores: list[float] = []
    trivial_wide = 0

    for idx, ((lo_raw, hi_raw), y_raw) in enumerate(zip(intervals, truths)):
        lo = float(min(lo_raw, hi_raw))
        hi = float(max(lo_raw, hi_raw))
        y = float(y_raw)
        w = hi - lo
        pen = (2.0 / alpha) * (max(0.0, lo - y) + max(0.0, y - hi))
        sc = w + pen
        if lo - 1e-9 <= y <= hi + 1e-9:
            covered += 1
        widths.append(w)
        penalties.append(pen)
        scores.append(sc)
        if normalizers is not None:
            denom = max(float(normalizers[idx]), 1e-9)
            nw = w / denom
            norm_widths.append(nw)
            norm_scores.append(sc / denom)
            if nw >= 0.50:
                trivial_wide += 1

    return {
        "n": m,
        "alpha": alpha,
        "empirical_coverage": round(covered / m, 4),
        "mean_width": round(sum(widths) / m, 4),
        "mean_width_fraction": round(sum(norm_widths) / m, 4) if norm_widths else None,
        "mean_miscoverage_penalty": round(sum(penalties) / m, 4),
        "mean_winkler_score": round(sum(scores) / m, 4),
        "mean_normalized_winkler_score": round(sum(norm_scores) / m, 4) if norm_scores else None,
        "trivial_wide_fraction_ge_50pct": round(trivial_wide / m, 4) if normalizers is not None else None,
    }


def brier_score(probs: Sequence[float], labels: Sequence[int | bool]) -> float:
    if len(probs) != len(labels) or not probs:
        return 0.0
    total = sum((float(p) - (1.0 if y else 0.0)) ** 2 for p, y in zip(probs, labels))
    return round(total / len(probs), 6)


def binary_log_loss(probs: Sequence[float], labels: Sequence[int | bool], *, eps: float = 1e-6) -> float:
    if len(probs) != len(labels) or not probs:
        return 0.0
    total = 0.0
    for p_raw, y_raw in zip(probs, labels):
        p = min(1.0 - eps, max(eps, float(p_raw)))
        y = 1.0 if y_raw else 0.0
        total += -(y * math.log(p) + (1.0 - y) * math.log(1.0 - p))
    return round(total / len(probs), 6)


def selective_risk_coverage(
    confidences: Sequence[float],
    correct: Sequence[bool],
    abstained: Sequence[bool] | None = None,
) -> dict[str, Any]:
    """Compute selective prediction (abstention) metrics and Area Under Risk-Coverage Curve (AURC).

    Lower AURC is better: a well-calibrated system abstains on uncertain/ambiguous cases first so
    selective error rate stays low on covered cases.
    """
    n = len(confidences)
    if n == 0 or len(correct) != n:
        return {
            "n": 0,
            "answered_coverage": 0.0,
            "selective_accuracy": 0.0,
            "overall_accuracy_counting_abstention_wrong": 0.0,
            "aurc": 0.0,
            "curve_sample": [],
        }

    abs_flags = list(abstained) if abstained is not None else [False] * n
    answered_idx = [i for i in range(n) if not abs_flags[i]]
    ans_cov = len(answered_idx) / n
    sel_acc = (sum(1 for i in answered_idx if correct[i]) / len(answered_idx)) if answered_idx else 0.0
    overall_acc = sum(1 for i in range(n) if (not abs_flags[i] and correct[i])) / n

    # Sort all items descending by confidence (abstained items placed at the lowest confidence tail)
    order = sorted(
        range(n),
        key=lambda i: (0 if abs_flags[i] else 1, float(confidences[i])),
        reverse=True,
    )
    cum_err = 0
    risks: list[float] = []
    curve: list[dict[str, float]] = []
    for k, idx in enumerate(order, start=1):
        if not correct[idx]:
            cum_err += 1
        risk = cum_err / k
        risks.append(risk)
        if k in {max(1, int(round(q * n))) for q in (0.2, 0.4, 0.6, 0.8, 1.0)}:
            curve.append({"coverage": round(k / n, 4), "selective_risk": round(risk, 4)})
    aurc = sum(risks) / n
    return {
        "n": n,
        "answered_coverage": round(ans_cov, 4),
        "selective_accuracy": round(sel_acc, 4),
        "overall_accuracy_counting_abstention_wrong": round(overall_acc, 4),
        "aurc": round(aurc, 4),
        "curve_sample": curve,
    }


def cluster_bootstrap_ci(
    items: Sequence[Any],
    stat_fn: Callable[[Sequence[Any]], float],
    *,
    cluster_fn: Callable[[Any], str] | None = None,
    n_boot: int = 1000,
    alpha: float = 0.05,
    seed: int = 20261001,
) -> dict[str, Any]:
    """Cluster-aware nonparametric bootstrap confidence interval.

    Resamples whole clusters with replacement (preserving within-cluster correlation) when
    `cluster_fn` is provided, falling back to i.i.d. item resampling otherwise.
    """
    if not items:
        return {"point": 0.0, "ci": [0.0, 0.0], "n_clusters": 0, "n_boot": n_boot}

    point = float(stat_fn(items))
    groups_map: dict[str, list[Any]] = defaultdict(list)
    if cluster_fn is None:
        for i, it in enumerate(items):
            groups_map[str(i)].append(it)
    else:
        for it in items:
            groups_map[str(cluster_fn(it))].append(it)

    cluster_keys = sorted(groups_map.keys())
    k_clusters = len(cluster_keys)
    if k_clusters < 2 or n_boot <= 0:
        return {"point": round(point, 4), "ci": [round(point, 4), round(point, 4)], "n_clusters": k_clusters, "n_boot": 0}

    rng = random.Random(seed)
    boot_vals: list[float] = []
    for _ in range(n_boot):
        sampled: list[Any] = []
        for _c in range(k_clusters):
            ck = cluster_keys[rng.randrange(k_clusters)]
            sampled.extend(groups_map[ck])
        boot_vals.append(float(stat_fn(sampled)))
    boot_vals.sort()
    lo_idx = max(0, min(len(boot_vals) - 1, int(math.floor((alpha / 2.0) * len(boot_vals)))))
    hi_idx = max(0, min(len(boot_vals) - 1, int(math.ceil((1.0 - alpha / 2.0) * len(boot_vals))) - 1))
    return {
        "point": round(point, 4),
        "ci": [round(boot_vals[lo_idx], 4), round(boot_vals[hi_idx], 4)],
        "n_clusters": k_clusters,
        "n_boot": n_boot,
    }
