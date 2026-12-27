# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Lane D — Scientific Consequence & Counterfactual Perturbation Engine.

Wraps `estcheck.aletheia.aletheia_ii.meta_engine` with:
  - Strict estimand scale lock (refuses heterogeneous pooling)
  - Counterfactual modes: remove_study, remove_retracted, remove_corrected,
    deduplicate_clusters, remove_unresolved_provenance, replace_superseded
  - Multi-estimator invariance across FE, DL, REML, PM, HKSJ, GLS-RE, NN-GLS-RE, MH
  - Explicit separation between statistical significance flips and practically
    material effect shifts (|Δ| >= 0.10 abs OR >= 10% relative).
"""

from __future__ import annotations

import math
from typing import Any

from estcheck.aletheia.aletheia_ii.meta_engine import (
    StudyRecord,
    compare_counterfactual,
    compute_influence_diagnostics,
    pool_meta_analysis,
)
from estcheck.aletheia.epistasis.extractors import (
    StudyDatum,
    enforce_scale_lock,
)

CORE_ESTIMATORS = ("FE", "DL", "REML", "PM", "HKSJ")
DEP_ESTIMATORS = ("GLS-RE", "NN-GLS-RE")


def to_study_record(d: StudyDatum) -> StudyRecord:
    return StudyRecord(
        study_id=d.study_id,
        label=d.label,
        yi=float(d.yi),
        vi=max(float(d.vi), 1e-12),
        cluster_id=d.cluster_id or d.study_id,
        retraction_status=d.retraction_status,
        sample_size=d.sample_size,
        e1=d.e1,
        n1=d.n1,
        e2=d.e2,
        n2=d.n2,
        doi=d.doi,
        pmid=d.pmid,
        pub_year=d.pub_year,
        metadata={
            "estimand_scale": d.estimand_scale,
            "source_provenance": d.source_provenance,
            "value_origin": d.value_origin,
            "extraction_uncertainty_se": d.extraction_uncertainty_se,
        },
    )


def _is_material_shift(est_orig: float, est_cf: float, abs_tol: float = 0.10, rel_tol: float = 0.10) -> tuple[bool, float, float | None]:
    abs_delta = abs(est_cf - est_orig)
    rel_delta = (abs_delta / abs(est_orig)) if abs(est_orig) > 1e-9 else None
    material = (abs_delta >= abs_tol) or (rel_delta is not None and rel_delta >= rel_tol)
    return material, abs_delta, rel_delta


def _classify_conclusion(est: float, ci_lo: float, ci_hi: float) -> str:
    if ci_lo > 0.0:
        return "sig_pos"
    if ci_hi < 0.0:
        return "sig_neg"
    return "null"


def _norm_fit(r: dict[str, Any]) -> dict[str, Any]:
    out = dict(r)
    if "theta" in out and "estimate" not in out:
        out["estimate"] = out["theta"]
    if "i2" in out and "I2" not in out:
        out["I2"] = out["i2"]
    return out


def evaluate_estimator_sensitivity(
    studies: list[StudyDatum],
    *,
    rho: float = 0.60,
    include_dependency_models: bool = True,
) -> dict[str, Any]:
    """Fit all core and optional dependency-aware estimators on a scale-locked study set."""
    scale = enforce_scale_lock(studies)
    recs = [to_study_record(s) for s in studies]
    results: dict[str, Any] = {}
    has_2x2 = all(r.e1 is not None and r.n1 is not None and r.e2 is not None and r.n2 is not None for r in recs)

    for est_name in CORE_ESTIMATORS:
        try:
            r = _norm_fit(pool_meta_analysis(recs, estimator=est_name))
            r["conclusion"] = _classify_conclusion(r["estimate"], r["ci_lo"], r["ci_hi"])
            r["ci_width"] = r["ci_hi"] - r["ci_lo"]
            results[est_name] = r
        except Exception as exc:
            results[est_name] = {"error": str(exc)}

    if include_dependency_models:
        for est_name in DEP_ESTIMATORS:
            try:
                r = _norm_fit(pool_meta_analysis(recs, estimator=est_name, within_cluster_rho=rho))
                r["conclusion"] = _classify_conclusion(r["estimate"], r["ci_lo"], r["ci_hi"])
                r["ci_width"] = r["ci_hi"] - r["ci_lo"]
                results[est_name] = r
            except Exception as exc:
                results[est_name] = {"error": str(exc)}

    if has_2x2 and scale in ("log_or", "log_rr"):
        try:
            r = _norm_fit(pool_meta_analysis(recs, estimator="MH", scale=scale))
            r["conclusion"] = _classify_conclusion(r["estimate"], r["ci_lo"], r["ci_hi"])
            r["ci_width"] = r["ci_hi"] - r["ci_lo"]
            results["MH"] = r
        except Exception as exc:
            results["MH"] = {"error": str(exc)}

    # Check invariance across FE, DL, REML, HKSJ
    four = ["FE", "DL", "REML", "HKSJ"]
    concls = [results[m].get("conclusion") for m in four if m in results and "conclusion" in results[m]]
    invariant_4 = (len(concls) == 4 and len(set(concls)) == 1)

    # Check dependency CI width expansion (NN-GLS-RE vs REML)
    reml_w = results.get("REML", {}).get("ci_width")
    nngls_w = results.get("NN-GLS-RE", {}).get("ci_width")
    ci_expansion_ratio = (
        (nngls_w / reml_w - 1.0)
        if (reml_w and nngls_w and reml_w > 0)
        else None
    )

    n_nominal = len(recs)
    n_clusters = len({r.cluster_id for r in recs})

    return {
        "estimand_scale": scale,
        "k": n_nominal,
        "unique_clusters": n_clusters,
        "n_over_s": n_nominal / max(n_clusters, 1),
        "has_repeated_clusters": n_clusters < n_nominal,
        "estimators": results,
        "invariant_fe_dl_reml_hksj": invariant_4,
        "nngls_vs_reml_ci_expansion": ci_expansion_ratio,
    }


def apply_counterfactual_perturbation(
    studies: list[StudyDatum],
    *,
    mode: str = "remove_study",
    remove_ids: list[str] | None = None,
    replacements: dict[str, tuple[float, float]] | None = None,
    estimator: str = "REML",
    rho: float = 0.60,
    abs_tol: float = 0.10,
    rel_tol: float = 0.10,
) -> dict[str, Any]:
    """Run one explicit counterfactual intervention and compare statistical vs material shifts."""
    scale = enforce_scale_lock(studies)
    orig_recs = [to_study_record(s) for s in studies]
    remove_set: set[str] = set(remove_ids or [])

    if mode == "remove_retracted":
        remove_set = {s.study_id for s in studies if s.retraction_status == "retracted"}
    elif mode == "remove_corrected":
        remove_set = {s.study_id for s in studies if s.retraction_status in ("retracted", "corrected", "expression_of_concern")}
    elif mode == "remove_unresolved_provenance":
        remove_set = {s.study_id for s in studies if not s.doi and s.value_origin == "geometric"}
    elif mode == "deduplicate_clusters":
        seen_c: set[str] = set()
        for s in sorted(studies, key=lambda x: x.vi):
            cid = s.cluster_id or s.study_id
            if cid in seen_c:
                remove_set.add(s.study_id)
            else:
                seen_c.add(cid)
    elif mode == "replace_superseded" and replacements:
        cf_recs: list[StudyRecord] = []
        for s in studies:
            if s.study_id in replacements:
                ny, nv = replacements[s.study_id]
                cf_recs.append(
                    StudyRecord(
                        study_id=s.study_id,
                        label=f"{s.label} [corrected]",
                        yi=float(ny),
                        vi=max(float(nv), 1e-12),
                        cluster_id=s.cluster_id or s.study_id,
                        retraction_status="corrected",
                        doi=s.doi,
                        pub_year=s.pub_year,
                    )
                )
            else:
                cf_recs.append(to_study_record(s))
        orig_fit = _norm_fit(pool_meta_analysis(orig_recs, estimator=estimator, within_cluster_rho=rho))
        cf_fit = _norm_fit(pool_meta_analysis(cf_recs, estimator=estimator, within_cluster_rho=rho))
        mat, ad, rd = _is_material_shift(orig_fit["estimate"], cf_fit["estimate"], abs_tol, rel_tol)
        co = _classify_conclusion(orig_fit["estimate"], orig_fit["ci_lo"], orig_fit["ci_hi"])
        cc = _classify_conclusion(cf_fit["estimate"], cf_fit["ci_lo"], cf_fit["ci_hi"])
        return {
            "mode": mode,
            "estimand_scale": scale,
            "estimator": estimator,
            "k_original": len(orig_recs),
            "k_counterfactual": len(cf_recs),
            "replaced_ids": sorted(replacements.keys()),
            "original": orig_fit,
            "counterfactual": cf_fit,
            "conclusion_original": co,
            "conclusion_counterfactual": cc,
            "statistical_flip": co != cc,
            "sign_flip": (orig_fit["estimate"] * cf_fit["estimate"]) < 0,
            "material_shift": mat,
            "abs_delta": ad,
            "rel_delta": rd,
        }

    # Removal modes
    orig_fit = _norm_fit(pool_meta_analysis(orig_recs, estimator=estimator, within_cluster_rho=rho))
    if not remove_set:
        return {
            "mode": mode,
            "estimand_scale": scale,
            "estimator": estimator,
            "k_original": len(orig_recs),
            "k_counterfactual": len(orig_recs),
            "removed_ids": [],
            "original": orig_fit,
            "counterfactual": orig_fit,
            "statistical_flip": False,
            "sign_flip": False,
            "material_shift": False,
            "abs_delta": 0.0,
            "rel_delta": 0.0,
        }

    kept_recs = [r for r in orig_recs if r.study_id not in remove_set]
    if len(kept_recs) < 2:
        return {
            "mode": mode,
            "estimand_scale": scale,
            "estimator": estimator,
            "k_original": len(orig_recs),
            "k_counterfactual": len(kept_recs),
            "removed_ids": sorted(remove_set),
            "status": "INSUFFICIENT_REMAINING_STUDIES",
            "original": orig_fit,
            "counterfactual": None,
            "statistical_flip": None,
            "sign_flip": None,
            "material_shift": None,
        }
    cf_fit = _norm_fit(pool_meta_analysis(kept_recs, estimator=estimator, within_cluster_rho=rho))
    mat, ad, rd = _is_material_shift(orig_fit["estimate"], cf_fit["estimate"], abs_tol, rel_tol)
    co = _classify_conclusion(orig_fit["estimate"], orig_fit["ci_lo"], orig_fit["ci_hi"])
    cc = _classify_conclusion(cf_fit["estimate"], cf_fit["ci_lo"], cf_fit["ci_hi"])
    return {
        "mode": mode,
        "estimand_scale": scale,
        "estimator": estimator,
        "k_original": len(orig_recs),
        "k_counterfactual": len(kept_recs),
        "removed_ids": sorted(remove_set),
        "original": orig_fit,
        "counterfactual": cf_fit,
        "conclusion_original": co,
        "conclusion_counterfactual": cc,
        "statistical_flip": co != cc,
        "sign_flip": (orig_fit["estimate"] * cf_fit["estimate"]) < 0,
        "material_shift": mat,
        "abs_delta": ad,
        "rel_delta": rd,
    }


def evaluate_loo_fragility(studies: list[StudyDatum], *, estimator: str = "REML") -> dict[str, Any]:
    """Compute leave-one-out conclusion flips, top-1 weight concentration, and influence."""
    scale = enforce_scale_lock(studies)
    recs = [to_study_record(s) for s in studies]
    orig = _norm_fit(pool_meta_analysis(recs, estimator=estimator))
    orig_c = _classify_conclusion(orig["estimate"], orig["ci_lo"], orig["ci_hi"])
    loo_rows = compute_influence_diagnostics(recs)
    weights = orig.get("weights_pct", [])
    top1_weight_pct = max(weights) if weights else 0.0
    any_sig_flip = False
    any_sign_flip = False
    max_abs_delta = 0.0
    for row in loo_rows:
        est = row.get("theta_without", orig["estimate"])
        lo = row.get("ci_lo_without", orig["ci_lo"])
        hi = row.get("ci_hi_without", orig["ci_hi"])
        if _classify_conclusion(est, lo, hi) != orig_c or row.get("ci_crosses_null_flip"):
            any_sig_flip = True
        if est * orig["estimate"] < 0 or row.get("direction_reversal"):
            any_sign_flip = True
        max_abs_delta = max(max_abs_delta, abs(est - orig["estimate"]))
    return {
        "estimand_scale": scale,
        "k": len(recs),
        "estimator": estimator,
        "top1_weight_pct": top1_weight_pct,
        "any_loo_sig_flip": any_sig_flip,
        "any_loo_sign_flip": any_sign_flip,
        "max_loo_abs_delta": max_abs_delta,
        "original": orig,
        "leave_one_out": loo_rows,
    }
