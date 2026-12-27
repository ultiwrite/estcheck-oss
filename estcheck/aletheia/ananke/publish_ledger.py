#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Commit Project ANANKE (EstCheck v0.14.0) records & Permanent Signed Correction #10
to a fresh Ed25519 Ledger #11, mint + verify a live Sectigo RFC 3161 TSA token over the
exported ledger, prepend Correction #10 to site/data/corrections.json (preserving #1-#9
immutably), and refresh site/data/public_data_manifest.json.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import urllib.request
from datetime import datetime, timezone
import os
from pathlib import Path
from typing import Any

from estcheck.aletheia.ananke.audit_epistasis import build_correction_10_entry
from estcheck.aletheia.packets import commit_batch_to_estcheck_ledger
from estcheck.cleanroom import export_ledger
from estcheck.ledger import Ledger

REPO_ROOT = Path(__file__).resolve().parents[3]
SITE_DATA = REPO_ROOT / "site" / "data"
AK_DIR = Path(os.environ.get("ESTCHECK_ANANKE_DATA_DIR", str(Path.home() / "aletheia-data" / "ananke")))
LEDGER_DB = AK_DIR / "ananke_ledger.db"
KEYS_DIR = AK_DIR / "keys"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _obtain_and_verify_sectigo_tsa(target_file: Path, out_tsr: Path) -> dict[str, Any]:
    AK_DIR.mkdir(parents=True, exist_ok=True)
    tsq_path = AK_DIR / f"{target_file.name}.tsq"
    subprocess.run(
        ["openssl", "ts", "-query", "-data", str(target_file), "-sha256", "-cert", "-no_nonce", "-out", str(tsq_path)],
        check=True,
    )
    req = urllib.request.Request(
        "http://timestamp.sectigo.com",
        data=tsq_path.read_bytes(),
        headers={"Content-Type": "application/timestamp-query", "User-Agent": "EstCheck-ANANKE-TSA/0.14.0"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        tsr_bytes = resp.read()
    out_tsr.write_bytes(tsr_bytes)
    txt = subprocess.run(["openssl", "ts", "-reply", "-in", str(out_tsr), "-text"], check=True, capture_output=True, text=True).stdout
    ver = subprocess.run(
        ["openssl", "ts", "-verify", "-in", str(out_tsr), "-data", str(target_file), "-CAfile", "/etc/ssl/certs/ca-certificates.crt"],
        capture_output=True, text=True,
    )
    if ver.returncode != 0 or "Verification: OK" not in ver.stdout:
        raise RuntimeError(f"Sectigo TSA verification failed: {ver.stdout} {ver.stderr}")
    gen_time = ""
    for line in txt.splitlines():
        if line.strip().startswith("Time stamp:"):
            gen_time = line.split("Time stamp:", 1)[1].strip()
            break
    return {
        "tsa_url": "http://timestamp.sectigo.com",
        "target_file": f"site/data/{target_file.name}",
        "target_sha256": _sha256_file(target_file),
        "tsr_file": f"site/data/{out_tsr.name}",
        "tsr_bytes": len(tsr_bytes),
        "time_stamp_text": gen_time,
        "openssl_verify_stdout": ver.stdout.strip(),
    }


def _refresh_public_data_manifest(now_iso: str) -> dict[str, Any]:
    entries = []
    for fp in sorted(SITE_DATA.iterdir()):
        if not fp.is_file() or fp.name == "public_data_manifest.json":
            continue
        entries.append(
            {
                "filename": fp.name,
                "path": f"/data/{fp.name}",
                "bytes": fp.stat().st_size,
                "sha256": _sha256_file(fp),
            }
        )
    manifest = {
        "schema_version": "estcheck.public-data-manifest.v1",
        "release": "v0.14.0",
        "generated_at": now_iso,
        "file_count": len(entries),
        "files": entries,
    }
    (SITE_DATA / "public_data_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def main() -> None:
    AK_DIR.mkdir(parents=True, exist_ok=True)
    if LEDGER_DB.exists():
        LEDGER_DB.unlink()
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    research = json.loads((SITE_DATA / "ananke_research.json").read_text(encoding="utf-8"))
    ep_aud = research["epistasis_audit_summary"]
    vc = research["verdict_counts"]
    co = research["cohorts"]
    ptsa = research["prospective_registry_tsa"]
    ext = research["external_baselines"]
    idb = research["identity_benchmark"]
    adv = research["adversarial_v2_summary"]

    records = [
        {
            "packet_id": "ANANKE-001",
            "title": "Permanent Signed Correction #10 — EPISTASIS v0.13.0 Table & Clustering Audit",
            "kind": "self_correction",
            "created_at": now_iso,
            "summary": (
                f"Strict 6-class primary-study-table filtering over 131 v0.13.0 syntheses found only "
                f"{ep_aud['genuine_study_table_count']} genuine tables ({ep_aud['genuine_unique_pmcids']} PMCIDs). "
                f"Naive prefix clustering inflated H_E7 mean N/S {ep_aud['naive_mean_n_over_s']:.4f} -> {ep_aud['genuine_strict_mean_n_over_s']:.4f} "
                f"and drove H_E3 54/83 (65.06%) -> {ep_aud['h_e3_recomputed']}. Historical v0.4.0-v0.13.0 and Corrections #1-#9 preserved immutably."
            ),
            "epistasis_audit": ep_aud,
        },
        {
            "packet_id": "ANANKE-002",
            "title": "Pre-Acquisition Frozen Preregistration (H_AK1–H_AK12)",
            "kind": "preregistration",
            "created_at": now_iso,
            "summary": f"Frozen preregistration SHA-256 {research['preregistration_sha256']} stamped at {research['preregistration_tsa_utc']} via Sectigo RFC 3161 TSA strictly prior to ANANKE confirmatory acquisition.",
            "sha256": research["preregistration_sha256"],
        },
        {
            "packet_id": "ANANKE-003",
            "title": "4-Channel Cohort Summary (Natural Disjoint, Retraction-Enriched, Natural Experiments, Historical)",
            "kind": "acquisition_and_extraction",
            "created_at": now_iso,
            "summary": (
                f"Natural disjoint indexed={co['natural_fresh']['candidate_ids_disjoint']}, acquired={co['natural_fresh']['xml_acquired']} XMLs + {co['natural_fresh']['supps_downloaded']} supps "
                f"-> {co['natural_fresh']['genuine_primary_study_syntheses']} genuine syntheses. "
                f"Retraction-enriched parsed={co['retraction_enriched']['xml_parsed']} XMLs -> {co['retraction_enriched']['rw_xref_table_hits']} RW <xref> table hits, "
                f"{co['retraction_enriched']['pooled_flagged_rows_total']} pooled flagged rows across {co['retraction_enriched']['syntheses_with_pooled_flagged_rows']} genuine syntheses."
            ),
            "cohorts": co,
        },
        {
            "packet_id": "ANANKE-004",
            "title": "Confirmatory Verdict Scorecard (H_AK1–H_AK11 BH-FDR α=0.05; H_AK12 Prospective Locked)",
            "kind": "confirmatory_results",
            "created_at": now_iso,
            "summary": (
                f"SUPPORTED={vc['SUPPORTED']}, FALSIFIED={vc['FALSIFIED']}, INCONCLUSIVE={vc['INCONCLUSIVE']}, "
                f"PROSPECTIVE_LOCKED={vc['PROSPECTIVE_LOCKED_PENDING_FUTURE_OUTCOMES']}."
            ),
            "verdict_counts": vc,
        },
        {
            "packet_id": "ANANKE-005",
            "title": "External Baseline Validation, Identity Benchmark & 16-Scenario Adversarial Harness",
            "kind": "verification_audit",
            "created_at": now_iso,
            "summary": (
                f"External baselines (statsmodels live + published R metafor dat.bcg + Bell-McCaffrey CR2): "
                f"{ext['checks_passed']}/{ext['checks_total']} passed. Identity benchmark hard-negative FMR={idb['false_merge_rate']:.1%} "
                f"({idb['false_merges']}/{idb['n_hard_negatives']}), recall={idb['tp_recall']:.1%}. "
                f"16-scenario adversarial_v2 passed={adv['h_ak10_passed']}."
            ),
        },
        {
            "packet_id": "ANANKE-006",
            "title": "Sectigo RFC 3161 TSA Prospective Fragility Registry (H_AK12, 2027–2029)",
            "kind": "prospective_registry",
            "created_at": now_iso,
            "summary": f"Locked top fragile 2024–2026 syntheses under Sectigo TSA ({ptsa['time_stamp_text']}, SHA-256 {ptsa['target_sha256']}) pending future 2027–2029 retractions/corrections.",
            "target_sha256": ptsa["target_sha256"],
        },
    ]

    committed = []
    corr_record_hash = ""
    for rec in records:
        res = commit_batch_to_estcheck_ledger(
            LEDGER_DB,
            object_type=f"ananke_{rec['kind']}",
            object_id=rec["packet_id"],
            payload=rec,
            source_url="https://estcheck.com/ananke",
        )
        committed.append({"id": rec["packet_id"], "seq": res["record_seq"], "record_hash": res["record_hash"]})
        if rec["packet_id"] == "ANANKE-001":
            corr_record_hash = res["record_hash"]

    led = Ledger(db_path=LEDGER_DB, keys_dir=KEYS_DIR)
    export_path = SITE_DATA / "ananke-ledger-export.json"
    export_ledger(led, export_path)
    pub_pem = led.keys.public_key_pem()
    if isinstance(pub_pem, bytes):
        pub_pem = pub_pem.decode("utf-8")
    (SITE_DATA / "ananke_public_key.pem").write_text(pub_pem, encoding="utf-8")
    key_id = led.keys.key_id()
    led.close()

    tsr_path = SITE_DATA / "ananke-ledger-export.tsr"
    tsa_info = _obtain_and_verify_sectigo_tsa(export_path, tsr_path)

    # Prepend Permanent Signed Correction #10 to site/data/corrections.json (preserving #1-#9 verbatim!)
    corr_path = SITE_DATA / "corrections.json"
    corr_doc = json.loads(corr_path.read_text(encoding="utf-8"))
    corr_10 = build_correction_10_entry(
        submitted_at=now_iso,
        audit_summary=ep_aud,
        ledger_record_hash=corr_record_hash,
    )
    existing = [c for c in corr_doc["corrections"] if c.get("correction_id") != corr_10["correction_id"]]
    corr_doc["corrections"] = [corr_10] + existing
    corr_doc["count"] = len(corr_doc["corrections"])
    corr_doc["generated_at"] = now_iso
    corr_doc["methodology_version"] = "0.14.0-ananke"
    corr_path.write_text(json.dumps(corr_doc, indent=2) + "\n", encoding="utf-8")

    summary = {
        "schema_version": "estcheck.ananke.ledger_summary.v1",
        "ledger_number": 11,
        "correction_number": 10,
        "release": "v0.14.0",
        "generated_at_utc": now_iso,
        "key_id": key_id,
        "records_committed": len(committed),
        "records": committed,
        "public_key_file": "site/data/ananke_public_key.pem",
        "export_file": "site/data/ananke-ledger-export.json",
        "export_sha256": _sha256_file(export_path),
        "sectigo_rfc3161_tsa": tsa_info,
    }
    (SITE_DATA / "ananke_ledger_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    manifest = _refresh_public_data_manifest(now_iso)
    summary["public_data_manifest_file_count"] = manifest["file_count"]
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
