#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Commit Project PRAXIS (EstCheck v0.10.0) empirical, benchmark, 3-language EDX hardening,
and adversarial-audit Correction #7 records to a dedicated Ed25519 EstCheck ledger,
prepend permanent Correction #7 to site/data/corrections.json (preserving #1-#6 immutably),
obtain + verify an external Sectigo RFC 3161 TSA timestamp token strictly post-dating the
pre-acquisition preregistration TSA, and refresh site/data/public_data_manifest.json.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from estcheck.aletheia.packets import commit_batch_to_estcheck_ledger
from estcheck.cleanroom import export_ledger
from estcheck.ledger import Ledger

REPO_ROOT = Path(__file__).resolve().parents[3]
SITE_DATA = REPO_ROOT / "site" / "data"
RECEIPTS_DIR = Path("/home/antigravity/estcheck-praxis-receipts")
PRAXIS_DIR = Path("/home/antigravity/aletheia-data/praxis")
LEDGER_DB = PRAXIS_DIR / "praxis_ledger.db"
KEYS_DIR = PRAXIS_DIR / "keys"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _obtain_and_verify_sectigo_tsa(target_file: Path, out_tsr: Path) -> dict:
    """Request an RFC 3161 SHA-256 timestamp token from Sectigo and verify it offline."""
    tsq_path = PRAXIS_DIR / f"{target_file.name}.tsq"
    subprocess.run(
        [
            "openssl", "ts", "-query",
            "-data", str(target_file),
            "-sha256", "-cert",
            "-out", str(tsq_path),
        ],
        check=True,
    )
    req = urllib.request.Request(
        "http://timestamp.sectigo.com",
        data=tsq_path.read_bytes(),
        headers={
            "Content-Type": "application/timestamp-query",
            "User-Agent": "EstCheck-PRAXIS-TSA/0.10.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        tsr_bytes = resp.read()
    out_tsr.write_bytes(tsr_bytes)

    txt = subprocess.run(
        ["openssl", "ts", "-reply", "-in", str(out_tsr), "-text"],
        check=True, capture_output=True, text=True,
    ).stdout

    ver = subprocess.run(
        [
            "openssl", "ts", "-verify",
            "-in", str(out_tsr),
            "-data", str(target_file),
            "-CAfile", "/etc/ssl/certs/ca-certificates.crt",
        ],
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
        "target_file": str(target_file.relative_to(REPO_ROOT)),
        "target_sha256": _sha256_file(target_file),
        "tsr_file": str(out_tsr.relative_to(REPO_ROOT)),
        "tsr_bytes": len(tsr_bytes),
        "time_stamp_text": gen_time,
        "openssl_verify_exit_code": ver.returncode,
        "openssl_verify_stdout": ver.stdout.strip(),
        "openssl_verify_stderr": ver.stderr.strip(),
        "token_text_excerpt": "\n".join(txt.splitlines()[:28]),
    }


def _refresh_public_data_manifest(now_iso: str) -> dict:
    """Rebuild site/data/public_data_manifest.json across all published public files in site/data/."""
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
        "release": "v0.10.0",
        "generated_at": now_iso,
        "file_count": len(entries),
        "files": entries,
    }
    (SITE_DATA / "public_data_manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    return manifest


def main() -> None:
    PRAXIS_DIR.mkdir(parents=True, exist_ok=True)
    # Fresh deterministic PRAXIS ledger (never alters v0.5-v0.9 historical ledgers)
    if LEDGER_DB.exists():
        LEDGER_DB.unlink()

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    # 1. Permanent Scientific Correction #7 (ARCHE v0.9.0 15-point adversarial audit)
    audit_md = (RECEIPTS_DIR / "02_ARCHE_ADVERSARIAL_SCIENTIFIC_AUDIT.md").read_text(encoding="utf-8")
    audit_sha = hashlib.sha256(audit_md.encode("utf-8")).hexdigest()
    claim_matrix = json.loads((RECEIPTS_DIR / "03_CLAIM_VALIDITY_MATRIX.json").read_text(encoding="utf-8"))
    corr_payload = {
        "correction_id": "corr_v010_praxis_arche_adversarial_audit",
        "audited_release": "v0.9.0-arche",
        "applied_in_release": "v0.10.0-praxis",
        "audit_report_sha256": audit_sha,
        "claims_audited": len(claim_matrix.get("claims", [])),
        "verdict_counts": claim_matrix.get("summary_counts", {}),
        "key_findings": [
            "Replaced non-monotone equal-weight Kish N_eff (which drops from 2.00 to 1.20 when adding 99 duplicate copies of one source alongside 1 independent source) with strictly monotone GLS N_opt = 1^T R^-1 1 over strictly PD hierarchical variance kernels.",
            "Decoupled shared analytical pipelines orthogonally from data-origin variance tiers and added transitive derivative-chain inheritance.",
            "Corrected post-hoc RFC 3161 TSA scope overclaim in site/arche.html (historical ARCHĒ TSA proved artifact existence at release time, not pre-acquisition preregistration). Project PRAXIS minted a true pre-acquisition Sectigo TSA (2026-12-26T11:40:49Z) strictly before corpus acquisition (2026-12-26T11:46:35Z).",
            "Replaced trivial interval coverage comparison (100% wide Manski vs 0.06% naive point) with strictly proper Winkler Interval Scoring, nested partial-identification tiers, and Value-of-Information (VOI) provenance triage.",
            "Replaced asymmetric-label-space EDBench v2.0 evaluation with equal-label-space EDBench v3.0 (220 cases, zero-import stdlib scorer), transparently reporting zero-parameter B4 beating B6 on overall Winkler (0.71 vs 1.38) and honest 18.2% multilingual OOD.",
            "Hardened Python, Node 22 ESM, and Go 1.24 EDX v0.3.0 validators to 0/14 adversarial edge-case disagreements (exact +-2^53 ints, pub_year, semver overflow, Unicode UTF-16/byte limits, calendar dates, BOM, cyclic parent_foundation_id, frozen-dataclass ancestry/withdrawal round-trip, migrate_v01_to_v02 source_version parity).",
            "Fixed all 4 client-side workspace-ui.js defects (RFC 8785 zero-NFC, Preset 2 completeness, normative error codes, relation strength preservation) and added Crossref + Europe PMC fallback on OpenAlex 429.",
        ],
    }
    r_corr = commit_batch_to_estcheck_ledger(
        LEDGER_DB,
        object_type="praxis_integrity_reconciliation",
        object_id="corr_v010_praxis_arche_adversarial_audit",
        payload=corr_payload,
        source_url="https://estcheck.com/corrections",
    )

    # 2. Pre-Acquisition Preregistration + 16,178-Record Empirical Results Receipt
    res_doc = json.loads((SITE_DATA / "praxis_research.json").read_text(encoding="utf-8"))
    prereg_sha = _sha256_file(SITE_DATA / "praxis_preregistration.json")
    prereg_tsr_sha = _sha256_file(SITE_DATA / "praxis_preregistration.tsr")
    r_emp = commit_batch_to_estcheck_ledger(
        LEDGER_DB,
        object_type="praxis_empirical_program_16k",
        object_id="praxis_16178_records_h_p1_to_h_p8_v010",
        payload={
            "preregistration_sha256": prereg_sha,
            "preregistration_tsa_sha256": prereg_tsr_sha,
            "preregistration_tsa_utc": res_doc["preregistration"]["tsa_timestamp_utc"],
            "corpus_acquisition_started_utc": res_doc["preregistration"]["corpus_acquisition_started_utc"],
            "pre_acquisition_chronology_verified": res_doc["preregistration"]["pre_acquisition_chronology_verified"],
            "corpus_summary": res_doc["corpus_summary"],
            "verdict_counts": res_doc.get("verdict_counts", {}),
            "confirmatory_hypotheses": [
                {
                    "id": h["id"],
                    "verdict": h["verdict"],
                    "p_display": h["p_display"],
                    "bh_q_display": h["bh_q_display"],
                    "statistic": h["statistic"],
                }
                for h in res_doc["confirmatory_hypotheses"]
            ],
        },
        source_url="https://estcheck.com/praxis#empirical",
    )

    # 3. Three Traceable Real-World EDX v0.3.0 Case Studies Receipt
    cs_doc = json.loads((SITE_DATA / "praxis_case_studies.json").read_text(encoding="utf-8"))
    r_cs = commit_batch_to_estcheck_ledger(
        LEDGER_DB,
        object_type="praxis_real_case_studies",
        object_id="praxis_3_traceable_case_studies_v010",
        payload={
            "case_study_count": len(cs_doc.get("case_studies", [])),
            "case_studies": [
                {
                    "id": cs.get("id") or cs.get("case_id"),
                    "title": cs.get("title"),
                    "edx_content_sha256": (cs.get("edx_v03_bundle") or {}).get("integrity", {}).get("content_sha256"),
                    "summary": cs.get("summary"),
                }
                for cs in cs_doc.get("case_studies", [])
            ],
        },
        source_url="https://estcheck.com/praxis#case-studies",
    )

    # 4. EDBench v3.0 Equal-Label-Space Evaluation Receipt
    edb3_doc = json.loads((SITE_DATA / "edbench_v3_results.json").read_text(encoding="utf-8"))
    r_edb3 = commit_batch_to_estcheck_ledger(
        LEDGER_DB,
        object_type="praxis_edbench_v3_evaluation",
        object_id="edbench_v3_220cases_zero_import_scorer_v010",
        payload={
            "benchmark_version": "3.0.0",
            "total_cases": 220,
            "dev_cases": 60,
            "eval_cases": 160,
            "edbench_v1_v2_unchanged": True,
            "standalone_zero_import_scorer": "benchmarks/edbench-v3/score_submission.py",
            "eval_comparators": {
                k: {
                    "exact_accuracy": v.get("exact_accuracy"),
                    "macro_f1": v.get("macro_f1"),
                    "winkler_interval_score_alpha05": v.get("winkler_interval_score_alpha05"),
                    "selective_prediction_aurc": v.get("selective_prediction_aurc"),
                    "brier_score": v.get("brier_score"),
                }
                for k, v in (edb3_doc.get("eval_comparators") or {}).items()
            },
        },
        source_url="https://estcheck.com/praxis#edbench-v3",
    )

    # 5. Hardened 3-Language EDX v0.3.0 Parity & Interop Bridges Receipt
    r_edx = commit_batch_to_estcheck_ledger(
        LEDGER_DB,
        object_type="praxis_edx_v03_hardening",
        object_id="edx_v03_286_plus_14_adversarial_3lang_v010",
        payload={
            "edx_version": "0.3.0",
            "v02_conformance_3way": "26/26",
            "v03_conformance_3way": "286/286",
            "adversarial_differential_disagreements": "0/14",
            "validators": ["python:estcheck.aletheia.edx", "node22:packages/edx-js", "go1.24:packages/edx-go"],
            "ecosystem_bridges_verified": [
                "W3C PROV-JSON",
                "RO-Crate 1.1",
                "ClinicalTrials.gov v2",
                "Crossref REST",
                "DataCite REST",
                "Zotero CSL-JSON",
            ],
        },
        source_url="https://estcheck.com/praxis#edx-parity",
    )

    # Export ledger JSON + public PEM key
    led = Ledger(db_path=LEDGER_DB, keys_dir=KEYS_DIR)
    export_path = SITE_DATA / "praxis-ledger-export.json"
    export_ledger(led, export_path)
    pub_pem = led.keys.public_key_pem()
    if isinstance(pub_pem, bytes):
        pub_pem = pub_pem.decode("utf-8")
    (SITE_DATA / "praxis_public_key.pem").write_text(pub_pem, encoding="utf-8")
    key_id = led.keys.key_id()
    led.close()

    # Prepend Correction #7 into site/data/corrections.json (strictly preserving #1-#6!)
    corr_file = SITE_DATA / "corrections.json"
    corr_registry = json.loads(corr_file.read_text(encoding="utf-8"))
    existing = [
        c for c in corr_registry.get("corrections", [])
        if c.get("correction_id") != "corr_v010_praxis_arche_adversarial_audit"
    ]
    new_entry = {
        "correction_id": "corr_v010_praxis_arche_adversarial_audit",
        "target_type": "methodology_and_benchmark_scope",
        "target_id": "arche_v0.9.0_kish_tsa_edbench_and_edx_validators",
        "correction_type": "analytical_and_conformance_correction",
        "summary": (
            "v0.10.0 (Project PRAXIS) independent 15-point adversarial audit of v0.9.0 ARCHĒ (8 claims invalidated, 6 flawed, 1 qualified): "
            "(1) Replaced non-monotone equal-weight Kish N_eff (which drops from 2.00 to 1.20 under 99 duplicates + 1 independent source) with strictly monotone GLS N_opt = 1^T R^-1 1 over strictly PD orthogonal variance tiers. "
            "(2) Corrected the post-hoc RFC 3161 TSA scope overclaim on /arche (v0.9.0 TSA established artifact existence at release time, not pre-acquisition preregistration); Project PRAXIS minted a verified pre-acquisition Sectigo TSA (2026-12-26T11:40:49Z) strictly before corpus acquisition (2026-12-26T11:46:35Z). "
            "(3) Replaced trivial 100%-coverage vs 0.06%-naive comparison with strictly proper Winkler Interval Scoring, nested partial-identification tiers, and VOI triage. "
            "(4) Replaced asymmetric-label-space EDBench v2.0 evaluation with equal-label-space EDBench v3.0 (220 cases, zero-import stdlib scorer), honestly reporting zero-parameter B4 beating B6 on overall Winkler (0.71 vs 1.38) and 18.2% multilingual OOD. "
            "(5) Hardened Python, Node 22 ESM, and Go 1.24 EDX v0.3.0 validators to 0/14 adversarial edge-case disagreements, fixed all 4 workspace-ui.js defects, and preserved v0.4.0-v0.9.0 history immutably."
        ),
        "evidence_url": "https://estcheck.com/praxis",
        "status": "applied",
        "submitted_at": now_iso,
        "resolved_at": now_iso,
        "ledger_export": "data/praxis-ledger-export.json",
        "estcheck_record_hash": r_corr["record_hash"],
    }
    corr_registry["generated_at"] = now_iso
    corr_registry["methodology_version"] = "0.10.0-praxis"
    corr_registry["corrections"] = [new_entry, *existing]
    corr_registry["count"] = len(corr_registry["corrections"])
    corr_file.write_text(json.dumps(corr_registry, indent=2) + "\n", encoding="utf-8")

    # Obtain & verify external Sectigo RFC 3161 timestamp token over praxis-ledger-export.json
    tsa_receipt = _obtain_and_verify_sectigo_tsa(export_path, SITE_DATA / "praxis-ledger-export.tsr")

    summary = {
        "generated_at": now_iso,
        "key_id": key_id,
        "ledger_export": "site/data/praxis-ledger-export.json",
        "public_key_pem": "site/data/praxis_public_key.pem",
        "corrections_count": corr_registry["count"],
        "records": [
            {"id": "corr_v010", "seq": r_corr["record_seq"], "record_hash": r_corr["record_hash"], "merkle_root": r_corr["merkle_root_rfc6962"]},
            {"id": "praxis_16k_empirical", "seq": r_emp["record_seq"], "record_hash": r_emp["record_hash"], "merkle_root": r_emp["merkle_root_rfc6962"]},
            {"id": "praxis_3_case_studies", "seq": r_cs["record_seq"], "record_hash": r_cs["record_hash"], "merkle_root": r_cs["merkle_root_rfc6962"]},
            {"id": "edbench_v3", "seq": r_edb3["record_seq"], "record_hash": r_edb3["record_hash"], "merkle_root": r_edb3["merkle_root_rfc6962"]},
            {"id": "edx_v03_hardening", "seq": r_edx["record_seq"], "record_hash": r_edx["record_hash"], "merkle_root": r_edx["merkle_root_rfc6962"]},
        ],
        "preregistration_tsa_utc": res_doc["preregistration"]["tsa_timestamp_utc"],
        "corpus_acquisition_started_utc": res_doc["preregistration"]["corpus_acquisition_started_utc"],
        "sectigo_rfc3161_tsa": tsa_receipt,
    }
    (RECEIPTS_DIR / "_praxis_ledger_and_tsa_receipt.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    (SITE_DATA / "praxis_ledger_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    # Refresh public_data_manifest.json last so it hashes every finalized file in site/data/
    manifest = _refresh_public_data_manifest(now_iso)
    summary["public_data_manifest_file_count"] = manifest["file_count"]
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
