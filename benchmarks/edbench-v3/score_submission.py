#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""EDBench v3.0 — Zero-Dependency Standalone External Submission Scorer.

This script intentionally imports ONLY the Python 3 standard library (no `estcheck`
imports) so any external researcher, AI agent, or benchmark implementer can evaluate
a JSONL prediction file against `benchmarks/edbench-v3/eval.jsonl` or `dev.jsonl`
reproducibly.

Usage:
    python3 benchmarks/edbench-v3/score_submission.py \\
        --ground-truth benchmarks/edbench-v3/eval.jsonl \\
        --predictions path/to/predictions.jsonl \\
        [--out report.json]

Required JSONL schema for each line of `--predictions`:
    {
      "case_id": "edb3_...",
      "pred_label": "SHARED_DATA_OR_COHORT",
      "pred_interval": [1.0, 2.0],
      "pred_point": 1.25,
      "p_material_change": 0.92,
      "confidence": 0.88
    }
"""
from __future__ import annotations

import argparse
import json
import math
import random
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

VALID_LABELS: tuple[str, ...] = (
    "GENUINELY_INDEPENDENT",
    "SHARED_DATA_OR_COHORT",
    "DERIVATIVE_OR_OVERLAPPING_SYNTHESIS",
    "SHARED_METHOD_OR_BENCHMARK_ONLY",
    "CONTEXTUAL_TIES_ONLY",
    "SUPERSEDED_OR_WITHDRAWN",
    "UNRESOLVED_AMBIGUOUS",
    "NO_MATERIAL_DEPENDENCY_CHANGE",
)
VALID_LABEL_SET = frozenset(VALID_LABELS)


def winkler_interval_score(lower: float, upper: float, y: float, alpha: float = 0.05) -> float:
    """Strictly proper Winkler (1972) / Gneiting & Raftery (2007) interval score (lower is better)."""
    lo = min(float(lower), float(upper))
    hi = max(float(lower), float(upper))
    width = hi - lo
    pen = 0.0
    if y < lo:
        pen = (2.0 / alpha) * (lo - y)
    elif y > hi:
        pen = (2.0 / alpha) * (y - hi)
    return width + pen


def compute_aurc(correct_flags: list[int], confidences: list[float]) -> float:
    """Area Under Risk-Coverage Curve (lower is better; rewards calibrated abstention)."""
    n = len(correct_flags)
    if n == 0:
        return 0.0
    order = sorted(range(n), key=lambda i: (-confidences[i], i))
    cum_err = 0
    risks: list[float] = []
    for k, idx in enumerate(order, start=1):
        cum_err += 1 - int(correct_flags[idx])
        risks.append(cum_err / k)
    return sum(risks) / n


def cluster_bootstrap_ci(
    values: list[float],
    cluster_ids: list[str],
    *,
    n_boot: int = 1000,
    seed: int = 20261010,
) -> tuple[float, float]:
    """Nonparametric cluster-aware bootstrap 95% CI resampling whole clusters with replacement."""
    if not values:
        return (0.0, 0.0)
    by_cluster: dict[str, list[float]] = defaultdict(list)
    for v, cid in zip(values, cluster_ids):
        by_cluster[cid].append(float(v))
    keys = sorted(by_cluster.keys())
    k_n = len(keys)
    if k_n <= 1:
        m = sum(values) / len(values)
        return (round(m, 4), round(m, 4))
    rng = random.Random(seed)
    means: list[float] = []
    for _ in range(n_boot):
        total = 0.0
        cnt = 0
        for _ in range(k_n):
            vals = by_cluster[keys[rng.randrange(k_n)]]
            total += sum(vals)
            cnt += len(vals)
        means.append(total / max(cnt, 1))
    means.sort()
    lo = means[max(0, int(0.025 * n_boot))]
    hi = means[min(n_boot - 1, int(0.975 * n_boot))]
    return (round(lo, 4), round(hi, 4))


def score_predictions(
    gt_cases: list[dict[str, Any]],
    pred_rows: list[dict[str, Any]],
    *,
    alpha: float = 0.05,
    n_boot: int = 1000,
    seed: int = 20261010,
) -> dict[str, Any]:
    """Score external or internal predictions against EDBench v3.0 ground truth."""
    preds_by_id = {str(r["case_id"]): r for r in pred_rows}
    missing = [c["case_id"] for c in gt_cases if c["case_id"] not in preds_by_id]
    if missing:
        raise ValueError(f"Missing predictions for {len(missing)} cases, e.g. {missing[:5]}")

    exact_hits: list[float] = []
    accept_hits: list[float] = []
    winklers: list[float] = []
    widths: list[float] = []
    coverages: list[float] = []
    maes: list[float] = []
    briers: list[float] = []
    log_losses: list[float] = []
    confs: list[float] = []
    clusters: list[str] = []

    tp: Counter[str] = Counter()
    fp: Counter[str] = Counter()
    fn: Counter[str] = Counter()
    slice_hits: dict[str, list[float]] = defaultdict(list)
    slice_wink: dict[str, list[float]] = defaultdict(list)
    slice_mae: dict[str, list[float]] = defaultdict(list)
    prov_hits: dict[str, list[float]] = defaultdict(list)
    failures: list[dict[str, Any]] = []

    for case in gt_cases:
        cid = case["case_id"]
        gt = case["ground_truth"]
        pr = preds_by_id[cid]
        pred_lbl = str(pr["pred_label"])
        if pred_lbl not in VALID_LABEL_SET:
            raise ValueError(f"Invalid pred_label {pred_lbl!r} for {cid}")

        true_lbl = str(gt["primary_label"])
        acceptable = set(gt.get("acceptable_labels") or [true_lbl])
        ex = 1.0 if pred_lbl == true_lbl else 0.0
        ac = 1.0 if pred_lbl in acceptable else 0.0
        exact_hits.append(ex)
        accept_hits.append(ac)

        if pred_lbl == true_lbl:
            tp[true_lbl] += 1
        else:
            fp[pred_lbl] += 1
            fn[true_lbl] += 1

        # Interval & point scoring against exact ground-truth effective count
        y_true = float(gt["true_effective_independent_point"])
        p_iv = pr.get("pred_interval") or [pr.get("pred_point", 1.0), pr.get("pred_point", 1.0)]
        p_lo, p_hi = min(float(p_iv[0]), float(p_iv[1])), max(float(p_iv[0]), float(p_iv[1]))
        p_pt = float(pr.get("pred_point", 0.5 * (p_lo + p_hi)))

        ws = winkler_interval_score(p_lo, p_hi, y_true, alpha=alpha)
        cov = 1.0 if (p_lo <= y_true + 1e-6 and y_true <= p_hi + 1e-6) else 0.0
        mae = abs(p_pt - y_true)
        winklers.append(ws)
        widths.append(p_hi - p_lo)
        coverages.append(cov)
        maes.append(mae)

        # Calibration on binary material dependency change
        y_mat = 1.0 if bool(gt["material_dependency_change"]) else 0.0
        p_mat = min(1.0 - 1e-6, max(1e-6, float(pr.get("p_material_change", 0.5))))
        briers.append((p_mat - y_mat) ** 2)
        log_losses.append(-(y_mat * math.log(p_mat) + (1.0 - y_mat) * math.log(1.0 - p_mat)))

        conf = min(1.0, max(0.0, float(pr.get("confidence", 0.5))))
        confs.append(conf)
        cl = str(case.get("cluster_id") or cid)
        clusters.append(cl)

        sl = str(case.get("slice_name") or "unknown")
        slice_hits[sl].append(ex)
        slice_wink[sl].append(ws)
        slice_mae[sl].append(mae)
        prov_hits[str(case.get("label_provenance") or "unknown")].append(ex)

        if ex < 1.0:
            failures.append(
                {
                    "case_id": cid,
                    "slice": sl,
                    "true_label": true_lbl,
                    "pred_label": pred_lbl,
                    "true_point": y_true,
                    "pred_interval": [round(p_lo, 4), round(p_hi, 4)],
                    "winkler": round(ws, 4),
                }
            )

    n = len(gt_cases)
    per_class: dict[str, dict[str, float]] = {}
    f1_vals: list[float] = []
    for lbl in VALID_LABELS:
        support = tp[lbl] + fn[lbl]
        if support == 0 and fp[lbl] == 0:
            continue
        prec = tp[lbl] / max(tp[lbl] + fp[lbl], 1)
        rec = tp[lbl] / max(tp[lbl] + fn[lbl], 1)
        f1 = (2.0 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
        per_class[lbl] = {
            "support": support,
            "precision": round(prec, 4),
            "recall": round(rec, 4),
            "f1": round(f1, 4),
        }
        if support > 0:
            f1_vals.append(f1)

    by_slice = {
        sl: {
            "n": len(vals),
            "exact_accuracy": round(sum(vals) / len(vals), 4),
            "mean_winkler": round(sum(slice_wink[sl]) / len(slice_wink[sl]), 4),
            "mae": round(sum(slice_mae[sl]) / len(slice_mae[sl]), 4),
        }
        for sl, vals in sorted(slice_hits.items())
    }
    worst_slice_name = min(by_slice.keys(), key=lambda k: by_slice[k]["exact_accuracy"]) if by_slice else ""

    return {
        "schema_version": "estcheck.edbench-v3.score-report.v1",
        "n_cases": n,
        "n_clusters": len(set(clusters)),
        "exact_accuracy": round(sum(exact_hits) / max(n, 1), 4),
        "exact_accuracy_cluster_boot_95ci": list(cluster_bootstrap_ci(exact_hits, clusters, n_boot=n_boot, seed=seed)),
        "acceptable_accuracy": round(sum(accept_hits) / max(n, 1), 4),
        "macro_f1": round(sum(f1_vals) / max(len(f1_vals), 1), 4),
        "winkler_interval_score_alpha05": round(sum(winklers) / max(n, 1), 4),
        "winkler_cluster_boot_95ci": list(cluster_bootstrap_ci(winklers, clusters, n_boot=n_boot, seed=seed + 1)),
        "mean_interval_width": round(sum(widths) / max(n, 1), 4),
        "raw_interval_coverage": round(sum(coverages) / max(n, 1), 4),
        "mae_effective_count": round(sum(maes) / max(n, 1), 4),
        "brier_score": round(sum(briers) / max(n, 1), 4),
        "log_loss": round(sum(log_losses) / max(n, 1), 4),
        "selective_prediction_aurc": round(compute_aurc([int(x) for x in exact_hits], confs), 4),
        "worst_group_slice": worst_slice_name,
        "worst_group_accuracy": by_slice[worst_slice_name]["exact_accuracy"] if worst_slice_name else 0.0,
        "by_slice": by_slice,
        "by_label_provenance": {
            k: {"n": len(v), "exact_accuracy": round(sum(v) / len(v), 4)}
            for k, v in sorted(prov_hits.items())
        },
        "per_class": per_class,
        "n_failures": len(failures),
        "sample_failures": failures[:12],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Standalone zero-import EDBench v3.0 scorer.")
    parser.add_argument("--ground-truth", required=True, help="Path to eval.jsonl or dev.jsonl")
    parser.add_argument("--predictions", required=True, help="Path to submission JSONL")
    parser.add_argument("--alpha", type=float, default=0.05, help="Winkler miscoverage level (default 0.05)")
    parser.add_argument("--boot", type=int, default=1000, help="Cluster bootstrap resamples")
    parser.add_argument("--out", help="Optional output JSON path")
    args = parser.parse_args()

    gt = [json.loads(line) for line in Path(args.ground_truth).read_text(encoding="utf-8").splitlines() if line.strip()]
    preds = [json.loads(line) for line in Path(args.predictions).read_text(encoding="utf-8").splitlines() if line.strip()]
    rep = score_predictions(gt, preds, alpha=args.alpha, n_boot=args.boot)
    txt = json.dumps(rep, indent=2)
    if args.out:
        Path(args.out).write_text(txt + "\n", encoding="utf-8")
    print(txt)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
