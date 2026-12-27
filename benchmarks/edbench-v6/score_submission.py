#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""EDBench v6.0 Zero-Import Pure-Stdlib Scorer (Project ANANKE, v0.14.0).

Scores submissions across four schema/smoke-test evidence-integrity tasks:
  1. table_classification       (exact-match accuracy, 6 classes)
  2. study_identity_resolution  (exact-match accuracy + hard-negative FMR)
  3. dependence_calibration     (exact-match accuracy)
  4. counterfactual_consequence (exact-match accuracy)

Zero imports from `estcheck`, `numpy`, or `scipy`.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any


def score_predictions(gold_path: Path, pred_path: Path) -> dict[str, Any]:
    gold = json.loads(gold_path.read_text(encoding="utf-8"))
    preds = json.loads(pred_path.read_text(encoding="utf-8"))
    pred_map = {r["case_id"]: r for r in preds.get("predictions", preds if isinstance(preds, list) else [])}

    by_task: dict[str, dict[str, int]] = {}
    hn_total = hn_fp = hn_missing = 0
    for item in gold["cases"]:
        t = item["task"]
        st = by_task.setdefault(t, {"total": 0, "correct": 0, "missing": 0})
        st["total"] += 1
        is_hn = t == "study_identity_resolution" and item.get("split_tag") == "hard_negative"
        if is_hn:
            hn_total += 1
        pr = pred_map.get(item["case_id"])
        if pr is None:
            st["missing"] += 1
            if is_hn:
                hn_missing += 1
            continue
        ok = str(pr.get("label", "")) == str(item["gold_label"])
        if ok:
            st["correct"] += 1
        if is_hn and str(pr.get("label", "")) in ("CONFIRMED_SAME_STUDY", "CONFIRMED_OVERLAPPING", "PROBABLE_OVERLAP"):
            hn_fp += 1

    task_acc = {
        t: {**st, "accuracy": round(st["correct"] / max(st["total"], 1), 4)}
        for t, st in by_task.items()
    }
    overall_correct = sum(st["correct"] for st in by_task.values())
    overall_total = sum(st["total"] for st in by_task.values())
    return {
        "benchmark": "edbench-v6.0-fixtures",
        "overall_accuracy": round(overall_correct / max(overall_total, 1), 4),
        "overall_correct": overall_correct,
        "overall_total": overall_total,
        "hard_negative_total": hn_total,
        "hard_negative_missing": hn_missing,
        "hard_negative_false_merge_rate": round(hn_fp / max(hn_total, 1), 4) if hn_total else None,
        "by_task": task_acc,
    }


def main() -> int:
    if len(sys.argv) != 3:
        print("Usage: python3 score_submission.py <gold.json> <predictions.json>", file=sys.stderr)
        return 2
    print(json.dumps(score_predictions(Path(sys.argv[1]), Path(sys.argv[2])), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
