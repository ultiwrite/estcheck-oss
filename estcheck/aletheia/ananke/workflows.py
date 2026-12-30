# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Unified CLI/MCP Workflow Contracts for Project ANANKE (EstCheck v0.14.0).

Provides:
  - `ananke_assess_payload(studies, rho=...)`
  - `ananke_resolve_identities_payload(studies)`
  - `run_demo_payload()` — self-contained 5-second offline demonstration using the
    classic 13-trial BCG dataset + synthetic duplicate/retracted sensitivity check.
  - `cli_dispatch(argv)` supporting `estcheck demo` and `estcheck ananke <op>`.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np

from estcheck.aletheia.aletheia_ii.meta_engine import StudyRecord, pool_meta_analysis
from estcheck.aletheia.ananke.empirical_dependence import (
    compute_threshold_distance_fragility,
    evaluate_dependence_sensitivity_curve,
    fit_cr2_rve,
    fit_three_level_reml,
)
from estcheck.aletheia.ananke.external_baselines import BCG_TRIALS, run_external_baseline_validation
from estcheck.aletheia.ananke.mers_v2 import compute_multi_granularity_mers
from estcheck.aletheia.ananke.study_identity import build_identity_graph, run_identity_benchmark
from estcheck.aletheia.ananke.study_table_classifier import classify_table_rows


def ananke_assess_payload(studies: list[dict[str, Any]], *, rho: float = 0.50) -> dict[str, Any]:
    """Run full ANANKE assessment: table classification, identity graph, 3L-REML, CR2-RVE,
    sensitivity curve, multi-granularity certified MERS, and Z_margin fragility.
    """
    if len(studies) < 2:
        return {"ok": False, "error": "At least 2 study rows required"}
    labels = [str(s.get("label", "")) for s in studies]
    dois = [s.get("doi") for s in studies]
    pmids = [s.get("pmid") for s in studies]
    tc = classify_table_rows(labels, dois=dois, pmids=pmids)
    dep = evaluate_dependence_sensitivity_curve(studies)
    mers = compute_multi_granularity_mers(studies, rho=rho)
    yi = np.array([float(s["yi"]) for s in studies], dtype=float)
    vi = np.maximum(np.array([float(s["vi"]) for s in studies], dtype=float), 1e-12)
    ig = build_identity_graph(studies)
    cids = ig["cluster_ids"]
    cr2 = fit_cr2_rve(yi, vi, cids, working_rho=rho)
    recs = [
        StudyRecord(
            study_id=str(s.get("study_id") or f"s_{i}"),
            label=str(s.get("label") or f"Study {i+1}"),
            yi=float(s["yi"]),
            vi=max(float(s["vi"]), 1e-12),
            cluster_id=cids[i],
            retraction_status=str(s.get("retraction_status") or "active"),
        )
        for i, s in enumerate(studies)
    ]
    reml = pool_meta_analysis(recs, estimator="REML")
    frag = compute_threshold_distance_fragility(reml["theta"], reml["se"])
    return {
        "ok": True,
        "schema_version": "estcheck.ananke.assess.v1",
        "table_classification": tc.to_dict(),
        "reml_naive": {k: round(reml[k], 6) if isinstance(reml.get(k), float) else reml.get(k) for k in ("theta", "se", "ci_lo", "ci_hi", "tau2", "i2")},
        "cr2_rve": cr2,
        "three_level_reml": dep["three_level_reml"],
        "empirical_rho_bounds": dep["empirical_rho_bounds"],
        "sensitivity_curve": dep["sensitivity_curve"],
        "conclusions_flip_across_rho": dep["conclusions_flip_across_rho"],
        "threshold_distance_fragility": frag,
        "certified_mers": mers,
        "interpretation_note": "Structural overlap or fragility does not imply scientific falsity or misconduct.",
    }


def ananke_resolve_identities_payload(studies: list[dict[str, Any]]) -> dict[str, Any]:
    """Resolve pairwise study-identity & overlap edges across candidate study rows."""
    return {
        "ok": True,
        "schema_version": "estcheck.ananke.identity.v1",
        **build_identity_graph(studies),
    }


def run_demo_payload() -> dict[str, Any]:
    """Zero-network 5-second demonstration for new researchers (`estcheck demo`)."""
    recs = [
        StudyRecord.from_binary_2x2(f"bcg_{i+1}", nm, tp, tp + tn, cp, cp + cn, measure="log_rr")
        for i, (nm, tp, tn, cp, cn) in enumerate(BCG_TRIALS)
    ]
    studies = [
        {
            "study_id": r.study_id,
            "label": r.label,
            "yi": r.yi,
            "vi": r.vi,
            "sample_size": r.sample_size,
            "retraction_status": "active",
        }
        for r in recs
    ]
    # Add 2 clearly synthetic overlapping rows to demonstrate CR2-RVE & identity resolution
    studies_dep = list(studies) + [
        {"study_id": "demo_dup_a", "label": "DemoTrial 2024 (UK Biobank)", "yi": -0.65, "vi": 0.08, "sample_size": 500},
        {"study_id": "demo_dup_b", "label": "DemoTrial 2024 (UK Biobank) PFS", "yi": -0.62, "vi": 0.09, "sample_size": 500},
    ]
    ext = run_external_baseline_validation()
    idb = run_identity_benchmark()
    assess = ananke_assess_payload(studies_dep, rho=0.60)
    bcg = pool_meta_analysis(recs, estimator="REML", scale="log_rr")  # the 13 real trials only
    return {
        "ok": bool(ext["all_passed"]),
        "demo": "estcheck-ananke-v0.14.0-offline-demo",
        "disclaimer": "DemoTrial 2024 rows are synthetic illustrations; BCG 13 trials are Colditz et al. (1994) / metadat::dat.bcg.",
        "external_baselines_passed": f"{ext['checks_passed']}/{ext['checks_total']}",
        "external_baselines_failed": [c for c in ext["checks"] if not c.get("ok")],
        "identity_benchmark_fmr": idb["false_merge_rate"],
        "bcg_reml": {k: round(bcg[k], 6) for k in ("theta", "se", "ci_lo", "ci_hi", "tau2")},
        "reml_with_synthetic_overlap": {k: assess["reml_naive"][k] for k in ("theta", "se", "ci_lo", "ci_hi", "tau2")},
        "cr2_with_synthetic_overlap": {k: assess["cr2_rve"][k] for k in ("theta", "se", "df_satterthwaite", "ci_lo", "ci_hi")},
        "detected_clusters": assess["three_level_reml"]["m_clusters"],
        "nominal_rows": assess["three_level_reml"]["k"],
        "next_steps": [
            "Run `estcheck review studies.csv` on your own evidence table (see docs/REVIEW_YOUR_TABLE.md).",
            "Explore interactive SVG forest plots & CR2 rho slider at https://estcheck.com/reconstruct",
            "Verify R metafor parity with examples/r_interop_metafor_bridge.R",
        ],
    }


def cli_dispatch(argv: list[str]) -> int:
    if not argv:
        return 1
    cmd = argv[0]
    if cmd == "demo":
        res = run_demo_payload()
        print(json.dumps(res, indent=2))
        return 0 if res["ok"] else 1
    if cmd == "ananke":
        parser = argparse.ArgumentParser(prog="estcheck ananke")
        sub = parser.add_subparsers(dest="op", required=True)
        p_a = sub.add_parser("assess", help="Run full ANANKE dependency + CR2 + MERS assessment on JSON study rows")
        p_a.add_argument("--input", required=True, help="Path to JSON file containing a list of study dicts or {'studies': [...]}")
        p_a.add_argument("--rho", type=float, default=0.50)
        p_id = sub.add_parser("resolve-identities", help="Resolve pairwise study identities")
        p_id.add_argument("--input", required=True)
        sub.add_parser("verify-baselines", help="Cross-check against statsmodels, published R metafor dat.bcg, and Bell-McCaffrey CR2")
        sub.add_parser("identity-benchmark", help="Run 60-pair hard-negative study-identity resolution benchmark")
        args = parser.parse_args(argv[1:])
        if args.op == "verify-baselines":
            res = run_external_baseline_validation()
            print(json.dumps(res, indent=2))
            return 0 if res["all_passed"] else 1
        if args.op == "identity-benchmark":
            print(json.dumps(run_identity_benchmark(), indent=2))
            return 0
        raw = json.loads(Path(args.input).read_text(encoding="utf-8"))
        studies = raw.get("studies", raw) if isinstance(raw, dict) else raw
        if args.op == "assess":
            print(json.dumps(ananke_assess_payload(studies, rho=args.rho), indent=2))
            return 0
        if args.op == "resolve-identities":
            print(json.dumps(ananke_resolve_identities_payload(studies), indent=2))
            return 0
    return 1
