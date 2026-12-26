#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Zero-import standalone scorer for EDBench v4.0.

Strictly separates:
  1. Probabilistic prediction interval quality (Winkler S_0.05 + empirical coverage)
  2. Partial-identification set quality (exact containment, mean width, Hausdorff distance to [L*, U*])
  3. Retraction / temporal-gate accuracy
  4. Multilingual 9-language extraction accuracy
"""
import json
import sys
from pathlib import Path


def winkler_score(y: float, lo: float, hi: float, alpha: float = 0.05) -> float:
    width = max(0.0, hi - lo)
    if y < lo:
        return width + (2.0 / alpha) * (lo - y)
    if y > hi:
        return width + (2.0 / alpha) * (y - hi)
    return width


def hausdorff_1d(a: list, b: list) -> float:
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]))


def score(gold_rows: list, pred_rows: list) -> dict:
    pmap = {p["case_id"]: p for p in pred_rows}
    n = len(gold_rows)
    if n == 0:
        return {"error": "empty"}
    cov = 0
    w_sum = 0.0
    w_wid = 0.0
    id_exact = 0
    id_contain = 0
    h_sum = 0.0
    id_wid = 0.0
    ret_ok = 0
    ret_n = 0
    ml_ok = 0
    ml_n = 0
    exact_pt = 0
    for g in gold_rows:
        p = pmap.get(g["case_id"])
        if not p:
            continue
        y = float(g["gold_true_origins"])
        plo, phi = float(p["pred_interval"][0]), float(p["pred_interval"][1])
        if plo - 1e-6 <= y <= phi + 1e-6:
            cov += 1
        w_sum += winkler_score(y, plo, phi, 0.05)
        w_wid += max(0.0, phi - plo)
        if abs(float(p["point_pred"]) - y) <= 0.5:
            exact_pt += 1

        gl, gh = float(g["gold_partial_id_set"][0]), float(g["gold_partial_id_set"][1])
        il, ih = float(p["partial_id_set"][0]), float(p["partial_id_set"][1])
        hd = hausdorff_1d([gl, gh], [il, ih])
        h_sum += hd
        id_wid += max(0.0, ih - il)
        if hd <= 1e-6:
            id_exact += 1
        if il - 1e-6 <= gl and gh <= ih + 1e-6:
            id_contain += 1

        if g["slice"] in ("retraction_and_indirect_chain", "temporal_cutoff_trap"):
            ret_n += 1
            if bool(p.get("retraction_exposed")) == bool(g["gold_retraction_exposed"]):
                ret_ok += 1
        if g["slice"] == "multilingual_9lang_extraction":
            ml_n += 1
            if bool(p.get("ml_extracted_ok")) == bool(g.get("gold_has_registry", True)):
                ml_ok += 1

    return {
        "n_cases": n,
        "point_accuracy_within_0_5": round(exact_pt / n, 4),
        "probabilistic_interval_metrics": {
            "coverage_95": round(cov / n, 4),
            "mean_width": round(w_wid / n, 4),
            "winkler_score_0_05": round(w_sum / n, 4),
        },
        "partial_identification_set_metrics": {
            "exact_set_match": round(id_exact / n, 4),
            "containment_rate": round(id_contain / n, 4),
            "mean_width": round(id_wid / n, 4),
            "mean_hausdorff_distance": round(h_sum / n, 4),
        },
        "retraction_temporal_gate_accuracy": round(ret_ok / max(ret_n, 1), 4),
        "multilingual_9lang_accuracy": round(ml_ok / max(ml_n, 1), 4),
    }


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("Usage: score_submission.py <gold.jsonl> <preds.jsonl>", file=sys.stderr)
        sys.exit(2)
    gold = [json.loads(line) for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines() if line.strip()]
    preds = [json.loads(line) for line in Path(sys.argv[2]).read_text(encoding="utf-8").splitlines() if line.strip()]
    print(json.dumps(score(gold, preds), indent=2))
