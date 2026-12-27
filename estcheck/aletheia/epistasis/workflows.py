# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Lane P — Unified EPISTASIS Workflow Contracts (shared by CLI, MCP, and API).

Exposes canonical, JSON-serializable workflow functions:
  - reconstruct_evidence
  - compare_reconstructions
  - evaluate_study_influence
  - evaluate_dependency_sensitivity
  - apply_published_correction
  - trace_correction_propagation
  - export_reproduction_receipt
  - verify_reproduction_receipt
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from typing import Any

from estcheck.aletheia.epistasis.certified_mers import compute_certified_mers
from estcheck.aletheia.epistasis.consequence import (
    apply_counterfactual_perturbation,
    evaluate_estimator_sensitivity,
    evaluate_loo_fragility,
)
from estcheck.aletheia.epistasis.discovery_methods import (
    extraction_fragility_gap,
    overlap_adjusted_disagreement,
)
from estcheck.aletheia.epistasis.extractors import StudyDatum
from estcheck.aletheia.epistasis.propagation import (
    apply_published_correction as _apply_corr,
    trace_correction_propagation as _trace_prop,
)


def _coerce_studies(items: list[dict[str, Any]], default_scale: str = "generic") -> list[StudyDatum]:
    out: list[StudyDatum] = []
    for idx, d in enumerate(items):
        out.append(
            StudyDatum(
                study_id=str(d.get("study_id") or f"s_{idx}"),
                label=str(d.get("label") or f"Study {idx + 1}"),
                yi=float(d["yi"]),
                vi=max(float(d["vi"]), 1e-12),
                estimand_scale=str(d.get("estimand_scale") or default_scale),
                source_provenance=str(d.get("source_provenance") or "xml_table_printed"),
                value_origin=str(d.get("value_origin") or "printed"),
                extraction_uncertainty_se=float(d.get("extraction_uncertainty_se") or 0.0),
                cluster_id=str(d.get("cluster_id") or d.get("study_id") or f"s_{idx}"),
                retraction_status=str(d.get("retraction_status") or "active"),
                doi=d.get("doi"),
                pub_year=d.get("pub_year"),
            )
        )
    return out


def reconstruct_evidence(payload: dict[str, Any]) -> dict[str, Any]:
    """Reconstruct scale-locked meta-analysis with multi-estimator sensitivity and extraction gap."""
    scale = str(payload.get("estimand_scale") or "generic")
    studies = _coerce_studies(payload.get("studies", []), default_scale=scale)
    rho = float(payload.get("rho", 0.60))
    sens = evaluate_estimator_sensitivity(studies, rho=rho, include_dependency_models=True)
    sig_ext = [s.extraction_uncertainty_se for s in studies]
    gap = extraction_fragility_gap([s.yi for s in studies], [s.vi for s in studies], sig_ext) if any(x > 0 for x in sig_ext) else None
    return {
        "schema_version": "estcheck.epistasis.reconstruct.v1",
        "synthesis": sens,
        "extraction_fragility_gap": gap,
    }


def compare_reconstructions(payload: dict[str, Any]) -> dict[str, Any]:
    """Compare two reconstructions using overlap-covariance-adjusted disagreement Z_overlap."""
    a = {str(s["study_id"]): (float(s["yi"]), max(float(s["vi"]), 1e-12)) for s in payload["review_a"]}
    b = {str(s["study_id"]): (float(s["yi"]), max(float(s["vi"]), 1e-12)) for s in payload["review_b"]}
    return {
        "schema_version": "estcheck.epistasis.compare.v1",
        **overlap_adjusted_disagreement(a, b, alpha=float(payload.get("alpha", 0.05))),
    }


def evaluate_study_influence(payload: dict[str, Any]) -> dict[str, Any]:
    """Evaluate LOO influence, top-1 weight concentration, and provenance-certified MERS."""
    scale = str(payload.get("estimand_scale") or "generic")
    studies = _coerce_studies(payload.get("studies", []), default_scale=scale)
    loo = evaluate_loo_fragility(studies, estimator=str(payload.get("estimator", "REML")))
    mers = compute_certified_mers(
        [s.study_id for s in studies],
        [s.yi for s in studies],
        [s.vi for s in studies],
        max_depth=int(payload.get("max_depth", 4)),
        max_evals=int(payload.get("max_evals", 1200)),
    )
    return {
        "schema_version": "estcheck.epistasis.influence.v1",
        "loo": loo,
        "certified_mers": mers,
    }


def evaluate_dependency_sensitivity(payload: dict[str, Any]) -> dict[str, Any]:
    """Evaluate counterfactual removal/deduplication across correlation levels rho."""
    scale = str(payload.get("estimand_scale") or "generic")
    studies = _coerce_studies(payload.get("studies", []), default_scale=scale)
    rhos = [float(r) for r in payload.get("rhos", [0.0, 0.3, 0.6, 0.85])]
    by_rho = {f"{r:.2f}": evaluate_estimator_sensitivity(studies, rho=r, include_dependency_models=True)["estimators"].get("NN-GLS-RE") for r in rhos}
    dedup = apply_counterfactual_perturbation(studies, mode="deduplicate_clusters", estimator="REML")
    return {
        "schema_version": "estcheck.epistasis.dependency_sensitivity.v1",
        "n_nominal": len(studies),
        "n_unique_clusters": len({s.cluster_id for s in studies}),
        "nn_gls_by_rho": by_rho,
        "deduplicated_counterfactual": dedup,
    }


def apply_published_correction(payload: dict[str, Any]) -> dict[str, Any]:
    return _apply_corr(
        payload["synthesis"],
        target_doi=str(payload["target_doi"]),
        notice_type=str(payload.get("notice_type", "correction")),
        notice_date=str(payload["notice_date"]),
        notice_doi=str(payload.get("notice_doi", "")),
        replacement_yi=payload.get("replacement_yi"),
        replacement_vi=payload.get("replacement_vi"),
        rationale=str(payload.get("rationale", "")),
    )


def trace_correction_propagation(payload: dict[str, Any]) -> dict[str, Any]:
    return _trace_prop(
        notice_doi=str(payload["notice_doi"]),
        notice_date=payload.get("notice_date"),
        notice_type=str(payload.get("notice_type", "retraction")),
        downstream_records=list(payload.get("downstream_records", [])),
    )


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def export_reproduction_receipt(
    *,
    tier: str,
    release_version: str,
    checks: list[dict[str, Any]],
    elapsed_seconds: float,
    environment: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Export a self-hashed, deterministic reproduction receipt JSON."""
    body = {
        "schema_version": "estcheck.reproduction_receipt.v1",
        "tier": tier,
        "release_version": release_version,
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "elapsed_seconds": round(elapsed_seconds, 3),
        "all_passed": all(bool(c.get("passed")) for c in checks),
        "n_checks": len(checks),
        "n_passed": sum(1 for c in checks if c.get("passed")),
        "environment": environment or {},
        "checks": checks,
    }
    digest = hashlib.sha256(_canonical_json(body).encode("utf-8")).hexdigest()
    body["receipt_sha256"] = digest
    return body


def verify_reproduction_receipt(receipt: dict[str, Any]) -> dict[str, Any]:
    """Verify integrity hash and check completeness of an exported reproduction receipt."""
    claimed = receipt.get("receipt_sha256")
    if not claimed or not isinstance(claimed, str):
        return {"valid": False, "reason": "missing_receipt_sha256"}
    body = {k: v for k, v in receipt.items() if k != "receipt_sha256"}
    computed = hashlib.sha256(_canonical_json(body).encode("utf-8")).hexdigest()
    if computed != claimed:
        return {"valid": False, "reason": "hash_mismatch", "claimed": claimed, "computed": computed}
    return {
        "valid": True,
        "receipt_sha256": computed,
        "tier": receipt.get("tier"),
        "release_version": receipt.get("release_version"),
        "all_passed": bool(receipt.get("all_passed")),
        "n_passed": receipt.get("n_passed"),
        "n_checks": receipt.get("n_checks"),
    }


def dispatch_operation(operation: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Unified router across all EPISTASIS v0.13.0 workflow contracts."""
    handlers = {
        "reconstruct_evidence": reconstruct_evidence,
        "compare_reconstructions": compare_reconstructions,
        "evaluate_study_influence": evaluate_study_influence,
        "evaluate_dependency_sensitivity": evaluate_dependency_sensitivity,
        "apply_published_correction": apply_published_correction,
        "trace_correction_propagation": trace_correction_propagation,
        "verify_reproduction_receipt": verify_reproduction_receipt,
    }
    if operation not in handlers:
        raise ValueError(f"Unknown EPISTASIS operation: {operation!r}; valid={sorted(handlers)}")
    return handlers[operation](payload)


def cli_dispatch(argv: list[str]) -> int:
    """CLI handler for `estcheck epistasis <operation> <json_path_or_->`."""
    import sys

    if len(argv) < 2 or argv[1] in ("-h", "--help"):
        print(
            "Usage: estcheck epistasis <reconstruct_evidence|compare_reconstructions|"
            "evaluate_study_influence|evaluate_dependency_sensitivity|"
            "apply_published_correction|trace_correction_propagation|"
            "verify_reproduction_receipt> <input.json | ->"
        )
        return 0
    op = argv[1]
    src = argv[2] if len(argv) >= 3 else "-"
    if src == "-":
        raw = sys.stdin.read()
    else:
        from pathlib import Path

        raw = Path(src).read_text(encoding="utf-8")
    payload = json.loads(raw)
    out = dispatch_operation(op, payload)
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0
