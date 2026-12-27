# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""CLI Workflows for ALETHEIA II (v0.12.0): reconstruct, check-doi, temporal-diff."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from estcheck.aletheia.aletheia_ii.claim_lineage import classify_claim_dependence
from estcheck.aletheia.aletheia_ii.math_frontier import compute_mers
from estcheck.aletheia.aletheia_ii.meta_engine import StudyRecord, compare_counterfactual, pool_meta_analysis

REPO_ROOT = Path(__file__).resolve().parents[3]


def _load_studies_from_json(raw: dict[str, Any]) -> tuple[list[StudyRecord], str, set[str]]:
    scale = raw.get("scale", "generic")
    studies: list[StudyRecord] = []
    remove_ids: set[str] = set(raw.get("remove_ids", []))
    for i, s in enumerate(raw.get("studies", [])):
        sid = str(s.get("study_id") or s.get("id") or f"s{i+1}")
        lbl = str(s.get("label") or sid)
        ret = str(s.get("retraction_status") or ("retracted" if s.get("retracted") else "active"))
        cid = s.get("cluster_id") or s.get("cluster") or sid
        if s.get("retracted") and "remove_ids" not in raw:
            remove_ids.add(sid)
        if all(k in s for k in ("e1", "n1", "e2", "n2")) and s["e1"] is not None:
            rec = StudyRecord.from_binary_2x2(
                sid, lbl, float(s["e1"]), float(s["n1"]), float(s["e2"]), float(s["n2"]),
                measure="log_rr" if scale == "log_rr" else ("rd" if scale == "rd" else "log_or"),
                cluster_id=cid, retraction_status=ret,
            )
        elif all(k in s for k in ("effect", "ci_lo", "ci_hi")):
            rec = StudyRecord.from_effect_ci(
                sid, lbl, float(s["effect"]), float(s["ci_lo"]), float(s["ci_hi"]),
                scale=scale, cluster_id=cid, retraction_status=ret,
            )
        else:
            rec = StudyRecord(
                study_id=sid, label=lbl, yi=float(s["yi"]), vi=float(s["vi"]),
                cluster_id=cid, retraction_status=ret,
            )
        studies.append(rec)
    return studies, scale, remove_ids


def reconstruct_payload(input_json: str) -> dict[str, Any]:
    raw = json.loads(input_json) if isinstance(input_json, str) else input_json
    studies, scale, remove_ids = _load_studies_from_json(raw)
    if not studies:
        return {"ok": False, "error": "No studies provided"}
    base = {
        est: pool_meta_analysis(studies, estimator=est, scale=scale)
        for est in ("FE", "DL", "REML", "HKSJ", "NN-GLS-RE")
    }
    cf = compare_counterfactual(studies, remove_ids, scale=scale) if remove_ids else None
    mers_s = compute_mers(studies, estimator="REML", scale=scale, mode="study")
    mers_c = compute_mers(studies, estimator="REML", scale=scale, mode="cluster")
    return {
        "ok": True,
        "action_authorised": False,
        "scale": scale,
        "k_studies": len(studies),
        "s_clusters": len({s.cluster_id for s in studies}),
        "baseline": base,
        "counterfactual": cf,
        "mers_study": mers_s,
        "mers_cluster": mers_c,
        "limitations": [
            "Counterfactual removal measures structural sensitivity of the pooled estimate under specified data; it does not adjudicate underlying scientific truth."
        ],
    }


def claim_lineage_payload(
    excerpt: str,
    *,
    section: str = "",
    in_table: bool = False,
    in_pooled_model: bool = False,
    counterfactual_conclusion_changed: bool = False,
) -> dict[str, Any]:
    cl = classify_claim_dependence(
        excerpt,
        section=section,
        in_table=in_table,
        in_pooled_model=in_pooled_model,
        counterfactual_conclusion_changed=counterfactual_conclusion_changed,
    )
    return {
        "ok": True,
        "action_authorised": False,
        "level": cl.level,
        "rank": cl.rank,
        "is_substantive": cl.is_substantive,
        "is_quantitative": cl.is_quantitative,
        "is_retraction_aware": cl.is_retraction_aware,
        "is_critical": cl.is_critical,
        "matched_cues": list(cl.matched_cues),
        "confidence": cl.confidence,
        "rationale": cl.rationale,
    }


def temporal_diff_payload(from_date: str = "2018-12-31", to_date: str = "2026-12-25") -> dict[str, Any]:
    p = REPO_ROOT / "site/data/aletheia_ii_temporal_snapshots.json"
    if not p.exists():
        return {"ok": False, "error": "Temporal snapshots artifact not generated yet"}
    doc = json.loads(p.read_text())
    snaps = {s["cutoff_date"]: s for s in doc.get("snapshots", [])}
    s1 = snaps.get(from_date)
    s2 = snaps.get(to_date)
    if not s1 or not s2:
        return {"ok": False, "error": f"Unknown snapshot date; choose from {sorted(snaps.keys())}"}
    return {
        "ok": True,
        "action_authorised": False,
        "from_date": from_date,
        "to_date": to_date,
        "delta_rw_retractions": s2["cumulative_rw_retractions"] - s1["cumulative_rw_retractions"],
        "delta_rw_eocs": s2["cumulative_rw_eocs"] - s1["cumulative_rw_eocs"],
        "delta_g1_reviews": s2["cumulative_g1_reviews"] - s1["cumulative_g1_reviews"],
        "delta_g1_exposed": s2["cumulative_g1_citing_retracted_at_cutoff"] - s1["cumulative_g1_citing_retracted_at_cutoff"],
        "delta_g2_edges": s2["cumulative_g2_edges"] - s1["cumulative_g2_edges"],
        "from_snapshot": s1,
        "to_snapshot": s2,
        "note": "Forward-masked cumulative snapshots: notices after cutoff T are excluded at T.",
    }


def _check_doi_offline_or_live(doi: str, offline: bool = False) -> dict[str, Any]:
    d = doi.strip().lower()
    for pfx in ("https://doi.org/", "http://doi.org/", "doi:"):
        if d.startswith(pfx):
            d = d[len(pfx):]
    out: dict[str, Any] = {"ok": True, "doi": d, "found_in_local_reconstructions": False, "status": "not_flagged_in_local_cache"}
    p = REPO_ROOT / "site/data/aletheia_ii_reconstructions.json"
    if p.exists():
        doc = json.loads(p.read_text())
        for r in doc.get("reconstructions", []):
            if (r.get("doi") or "").lower() == d:
                out.update({"found_in_local_reconstructions": True, "pmcid": r["pmcid"], "retracted_rows_in_table": r["retracted_rows_in_table"], "status": "reconstructed_meta_analysis"})
                return out
            for s in r.get("studies", []):
                if (s.get("doi") or "").lower() == d:
                    out.update({"found_in_local_reconstructions": True, "parent_pmcid": r["pmcid"], "retraction_status": s["retraction_status"], "status": s["retraction_status"]})
                    return out
    if not offline:
        try:
            import requests

            r = requests.get(f"https://api.openalex.org/works/doi:{d}", params={"mailto": "research@estcheck.com"}, timeout=15)
            if r.status_code == 200:
                w = r.json()
                out["openalex_id"] = (w.get("id") or "").split("/")[-1]
                out["title"] = w.get("title")
                out["is_retracted"] = bool(w.get("is_retracted"))
                out["cited_by_count"] = w.get("cited_by_count")
                out["status"] = "retracted" if w.get("is_retracted") else "active_openalex"
        except Exception as exc:
            out["live_lookup_error"] = str(exc)
    return out


def cli_dispatch(argv: list[str]) -> int:
    cmd = argv[0]
    if cmd == "reconstruct":
        ap = argparse.ArgumentParser(prog="estcheck reconstruct")
        ap.add_argument("input_json", help="Path to JSON file with studies list")
        args = ap.parse_args(argv[1:])
        data = Path(args.input_json).read_text(encoding="utf-8")
        print(json.dumps(reconstruct_payload(data), indent=2))
        return 0
    if cmd == "check-doi":
        ap = argparse.ArgumentParser(prog="estcheck check-doi")
        ap.add_argument("doi", help="DOI to check")
        ap.add_argument("--offline", action="store_true")
        args = ap.parse_args(argv[1:])
        print(json.dumps(_check_doi_offline_or_live(args.doi, offline=args.offline), indent=2))
        return 0
    if cmd == "temporal-diff":
        ap = argparse.ArgumentParser(prog="estcheck temporal-diff")
        ap.add_argument("--from", dest="from_date", default="2018-12-31")
        ap.add_argument("--to", dest="to_date", default="2026-12-25")
        args = ap.parse_args(argv[1:])
        print(json.dumps(temporal_diff_payload(args.from_date, args.to_date), indent=2))
        return 0
    return 2
