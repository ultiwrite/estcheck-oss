#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Tier 2 — Recompute all public counterfactual reconstructions via meta_engine."""

from __future__ import annotations

import json
from pathlib import Path

from estcheck.aletheia.aletheia_ii.meta_engine import StudyRecord, compare_counterfactual, pool_meta_analysis

REPO_ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    doc = json.loads((REPO_ROOT / "site/data/aletheia_ii_reconstructions.json").read_text())
    cases = doc["reconstructions"]
    max_err = 0.0
    checked = 0
    for c in cases:
        recs = [
            StudyRecord(s["study_id"], s["label"], float(s["yi"]), float(s["vi"]), cluster_id=s["cluster_id"], retraction_status=s["retraction_status"])
            for s in c["studies"]
        ]
        reml = pool_meta_analysis(recs, estimator="REML", scale=c["scale"])
        err = abs(reml["theta"] - float(c["baseline"]["REML"]["theta"]))
        max_err = max(max_err, err)
        checked += 1
        ret_ids = {r.study_id for r in recs if r.retraction_status == "retracted"}
        if ret_ids and c.get("counterfactual_remove_retracted"):
            cf = compare_counterfactual(recs, ret_ids, scale=c["scale"])
            if cf.get("status") == "ok":
                err_cf = abs(cf["summary_reml"]["abs_effect_change"] - float(c["counterfactual_remove_retracted"]["abs_effect_change"]))
                max_err = max(max_err, err_cf)
    ok = max_err < 1e-4 and checked > 0
    print(json.dumps({"tier": 2, "cases_recomputed": checked, "max_abs_err": max_err, "ok": ok}, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
