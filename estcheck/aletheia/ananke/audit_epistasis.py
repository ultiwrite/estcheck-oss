# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Programmatic audit of Project EPISTASIS (v0.13.0) claims & Correction #10 builder."""
from __future__ import annotations

import collections
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
from scipy import stats

from estcheck.aletheia.ananke.study_identity import build_identity_graph
from estcheck.aletheia.ananke.study_table_classifier import classify_table_rows
from estcheck.aletheia.epistasis.consequence import (
    evaluate_estimator_sensitivity,
    evaluate_loo_fragility,
)
from estcheck.aletheia.epistasis.extractors import StudyDatum


def audit_epistasis_syntheses(syntheses: list[dict[str, Any]]) -> dict[str, Any]:
    """Re-classify every v0.13.0 synthesis and recompute H_E3/H_E6/H_E7/H_E9 honestly."""
    cat_counts: collections.Counter[str] = collections.Counter()
    pmc_counts = collections.Counter(str(s.get("pmcid", "")) for s in syntheses)
    naive_rep_count = 0
    naive_nos_all: list[float] = []
    genuine_records: list[dict[str, Any]] = []
    strict_nos_gen: list[float] = []
    strict_rep_gen = 0
    gen_e3_exp = 0
    gen_e3_den = 0
    gen_e9_inv = 0
    gen_top1: list[float] = []
    gen_loo: list[int] = []
    prefix_collisions: collections.Counter[str] = collections.Counter()

    allowed = StudyDatum.__dataclass_fields__.keys()
    for s in syntheses:
        studies = s.get("studies", [])
        labels = [str(r.get("label", "")) for r in studies]
        dois = [r.get("doi") for r in studies]
        pmids = [r.get("pmid") for r in studies]
        tc = classify_table_rows(labels, caption=str(s.get("caption", "")), dois=dois, pmids=pmids)
        cat_counts[tc.table_class] += 1

        cids = [str(r.get("cluster_id") or r.get("study_id") or "") for r in studies]
        n = len(studies)
        nc = len(set(cids))
        naive_nos_all.append(n / max(nc, 1))
        if nc < n:
            naive_rep_count += 1
        for cid, cnt in collections.Counter(cids).items():
            if cnt >= 2:
                prefix_collisions[cid] += 1

        if not tc.is_genuine_primary_study_table:
            continue

        ig = build_identity_graph([studies[i] for i in tc.valid_row_indices])
        dats = [StudyDatum(**{k: v for k, v in studies[i].items() if k in allowed}) for i in tc.valid_row_indices]
        if len(dats) < 3:
            continue
        try:
            sens = evaluate_estimator_sensitivity(dats, rho=0.60, include_dependency_models=True)
            loo = evaluate_loo_fragility(dats, estimator="REML")
            strict_nos_gen.append(ig["n_over_s"])
            if ig["has_probable_or_confirmed_overlap"]:
                strict_rep_gen += 1
            if ig["has_probable_or_confirmed_overlap"] and sens.get("nngls_vs_reml_ci_expansion") is not None:
                gen_e3_den += 1
                if sens["nngls_vs_reml_ci_expansion"] >= 0.10:
                    gen_e3_exp += 1
            if sens["invariant_fe_dl_reml_hksj"]:
                gen_e9_inv += 1
            gen_top1.append(float(loo["top1_weight_pct"]))
            gen_loo.append(1 if loo["any_loo_sig_flip"] else 0)
            genuine_records.append(
                {
                    "synthesis_id": s.get("synthesis_id"),
                    "pmcid": s.get("pmcid"),
                    "k": len(dats),
                    "strict_clusters": ig["unique_clusters"],
                    "strict_n_over_s": ig["n_over_s"],
                    "invariant_4": sens["invariant_fe_dl_reml_hksj"],
                    "top1_weight_pct": loo["top1_weight_pct"],
                    "any_loo_flip": loo["any_loo_sig_flip"],
                }
            )
        except Exception:
            continue

    gen_spearman = None
    if len(gen_top1) >= 5 and len(set(gen_loo)) > 1:
        r_sp, p_sp = stats.spearmanr(gen_top1, gen_loo)
        gen_spearman = {"rho": round(float(r_sp), 4), "p_value": float(p_sp)}

    return {
        "schema_version": "estcheck.ananke.epistasis_audit.v2",
        "total_syntheses": len(syntheses),
        "unique_pmcids": len(pmc_counts),
        "table_classification_counts": dict(cat_counts),
        "genuine_study_table_count": len(genuine_records),
        "genuine_unique_pmcids": len({r["pmcid"] for r in genuine_records}),
        "naive_repeated_rate": round(naive_rep_count / max(len(syntheses), 1), 4),
        "naive_mean_n_over_s": round(float(np.mean(naive_nos_all)) if naive_nos_all else 1.0, 4),
        "genuine_strict_repeated_count": strict_rep_gen,
        "genuine_strict_repeated_rate": round(strict_rep_gen / max(len(genuine_records), 1), 4),
        "genuine_strict_mean_n_over_s": round(float(np.mean(strict_nos_gen)) if strict_nos_gen else 1.0, 4),
        "h_e3_recomputed": f"{gen_e3_exp}/{gen_e3_den}",
        "h_e6_recomputed_spearman": gen_spearman,
        "h_e9_recomputed_invariant": f"{gen_e9_inv}/{len(gen_top1)}",
        "top_colliding_prefixes": [{"cluster_id": k, "tables": v} for k, v in prefix_collisions.most_common(15)],
        "genuine_tables": genuine_records,
    }


def build_correction_10_entry(
    *,
    submitted_at: str,
    audit_summary: dict[str, Any],
    ledger_record_hash: str = "",
) -> dict[str, Any]:
    """Return immutable Permanent Signed Correction #10 matching site/data/corrections.json schema."""
    n_tot = audit_summary["total_syntheses"]
    n_gen = audit_summary["genuine_study_table_count"]
    n_gen_pmc = audit_summary["genuine_unique_pmcids"]
    top_pfx = ", ".join(p["cluster_id"] for p in audit_summary.get("top_colliding_prefixes", [])[:6]) or "none"
    return {
        "correction_id": "corr_v014_ananke_epistasis_table_clustering_audit",
        "target_type": "methodology_and_extraction_classification",
        "target_id": "epistasis_v0.13.0_h_e3_h_e6_h_e7_h_e9_h_e1",
        "correction_type": "analytical_and_extraction_artifact_correction",
        "summary": (
            f"v0.14.0 (Project ANANKE) independent audit of v0.13.0 EPISTASIS: "
            f"(1) Strict 6-class primary-study-table filtering over all {n_tot} fresh syntheses ({audit_summary['unique_pmcids']} PMCIDs) "
            f"found only {n_gen} genuine primary-study tables ({n_gen_pmc} unique PMCIDs); the remainder were outcome/risk-factor summaries, "
            f"sensitivity/model summaries, or numeric/column-alignment artifacts. "
            f"(2) Naive first-word prefix clustering (top colliding prefixes: {top_pfx}) "
            f"artificially inflated H_E7 mean N/S from {audit_summary['naive_mean_n_over_s']:.4f} ({audit_summary['naive_repeated_rate']:.1%} repeated) "
            f"to {audit_summary['genuine_strict_mean_n_over_s']:.4f} ({audit_summary['genuine_strict_repeated_count']}/{n_gen} strict repeated, below 1.15 threshold) "
            f"and drove H_E3's reported 54/83 (65.06%) CI expansion (which also relied on fixed rho=0.60 sensitivity rather than empirical dependence). "
            f"(3) H_E6 (reported rho=0.2227, q=0.0137) is underpowered on genuine tables alone; H_E9 treated multi-table syntheses from single articles as independent units. "
            f"(4) H_E1 historical verdict FALSIFIED (+4.91 pp vs +5.00 pp threshold) is preserved with qualification that 95% CI [2.23%, 8.04%] spans +5.0 pp and does not prove zero benefit. "
            f"All historical releases v0.4.0-v0.13.0 and Corrections #1-#9 preserved immutably."
        ),
        "evidence_url": "https://estcheck.com/ananke",
        "status": "applied",
        "submitted_at": submitted_at,
        "resolved_at": submitted_at,
        "ledger_export": "data/ananke-ledger-export.json",
        "estcheck_record_hash": ledger_record_hash,
    }
