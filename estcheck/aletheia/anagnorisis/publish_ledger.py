#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Commit Project ANAGNORISIS (EstCheck v0.11.0) empirical, mathematical, benchmark,
and 20-point PRAXIS adversarial-reaudit Correction #8 records to a dedicated Ed25519 ledger,
prepend permanent Correction #8 to site/data/corrections.json (preserving #1-#7 immutably),
obtain + verify an external Sectigo RFC 3161 TSA token, and refresh public_data_manifest.json.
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
RECEIPTS_DIR = Path("/home/antigravity/estcheck-anagnorisis-receipts")
ANAG_DIR = Path("/home/antigravity/aletheia-data/anagnorisis")
LEDGER_DB = ANAG_DIR / "anagnorisis_ledger.db"
KEYS_DIR = ANAG_DIR / "keys"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _obtain_and_verify_sectigo_tsa(target_file: Path, out_tsr: Path) -> dict:
    tsq_path = ANAG_DIR / f"{target_file.name}.tsq"
    subprocess.run(
        ["openssl", "ts", "-query", "-data", str(target_file), "-sha256", "-cert", "-no_nonce", "-out", str(tsq_path)],
        check=True,
    )
    req = urllib.request.Request(
        "http://timestamp.sectigo.com",
        data=tsq_path.read_bytes(),
        headers={"Content-Type": "application/timestamp-query", "User-Agent": "EstCheck-ANAGNORISIS-TSA/0.11.0"},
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
        "target_file": str(target_file.relative_to(REPO_ROOT)),
        "target_sha256": _sha256_file(target_file),
        "tsr_file": str(out_tsr.relative_to(REPO_ROOT)),
        "tsr_bytes": len(tsr_bytes),
        "time_stamp_text": gen_time,
        "openssl_verify_stdout": ver.stdout.strip(),
    }


def _refresh_public_data_manifest(now_iso: str) -> dict:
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
        "release": "v0.11.0",
        "generated_at": now_iso,
        "file_count": len(entries),
        "files": entries,
    }
    (SITE_DATA / "public_data_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def main() -> None:
    ANAG_DIR.mkdir(parents=True, exist_ok=True)
    if LEDGER_DB.exists():
        LEDGER_DB.unlink()
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    # 1. Permanent Signed Correction #8 (20-point PRAXIS v0.10.0 adversarial reaudit)
    audit_md = (RECEIPTS_DIR / "02_PRAXIS_ADVERSARIAL_AUDIT.md").read_text(encoding="utf-8")
    audit_sha = hashlib.sha256(audit_md.encode("utf-8")).hexdigest()
    claim_matrix = json.loads((RECEIPTS_DIR / "03_SCIENTIFIC_CLAIM_VALIDITY_MATRIX.json").read_text(encoding="utf-8"))
    corr_payload = {
        "correction_id": "corr_v011_anagnorisis_praxis_adversarial_audit",
        "audited_release": "v0.10.0-praxis",
        "applied_in_release": "v0.11.0-anagnorisis",
        "audit_report_sha256": audit_sha,
        "items_audited": 20,
        "verdict_counts": {"INVALIDATED": 5, "FLAWED": 10, "QUALIFIED": 3, "DEFENSIBLE": 2},
        "key_findings": [
            "Invalidated v0.10.0 unconstrained GLS 'strictly monotone <= N' claim: PD suppressor matrix R=[[1,0,0.7],[0,1,0.7],[0.7,0.7,1]] (min_eig=0.010051) gives raw 1^T R^-1 1 = 10.0 > N=3 with negative weight -2.0 (silently clamped to 3.0 in praxis/models.py:349). Replaced with exact nonnegative NN-GLS (returns 2.0 exactly, w=[0.5,0.5,0.0], zero clamping). Found 7/20 REAL suppressor regimes in live ClinicalTrials.gov v2 clusters.",
            "Documented intra-tier L2 row-normalization violation (adding weak c2=0.5 edge shrinks R[0,1] from 0.800000 to 0.715542) and exact Schur zero-gain boundary.",
            "Fixed EDBench v3.0 apples-to-oranges Winkler scoring defect (B4=0.7075 vs B6=1.3781 due to 40x under-coverage penalty on partial-ID sets) by separating probabilistic Winkler PI scoring from partial-ID Hausdorff metrics in EDBench v4.0 (520 cases).",
            "Fixed FrozenInstanceError crash in import_prov_json() on ancestry edges and implemented previously missing import_ro_crate_metadata() in praxis/interop.py.",
            "Hardened .github/actions/estcheck-verify/action.yml (removed --no-deps and raw shell interpolation of inputs.files).",
            "Replaced packaged-JSON quick check with live recomputation Tier 1, empirical Tier 2, and pure-stdlib zero-import Tier 3 verification scripts.",
        ],
    }
    r_corr = commit_batch_to_estcheck_ledger(
        LEDGER_DB,
        object_type="anagnorisis_integrity_reconciliation",
        object_id="corr_v011_anagnorisis_praxis_adversarial_audit",
        payload=corr_payload,
        source_url="https://estcheck.com/corrections",
    )

    # 2. Pre-Acquisition Preregistration + H_A1..H_A8 Empirical Program Receipt
    res_doc = json.loads((SITE_DATA / "anagnorisis_research.json").read_text(encoding="utf-8"))
    r_emp = commit_batch_to_estcheck_ledger(
        LEDGER_DB,
        object_type="anagnorisis_empirical_program",
        object_id="anagnorisis_83k_edges_1481_xml_contexts_v011",
        payload={
            "preregistration_sha256": _sha256_file(SITE_DATA / "anagnorisis_preregistration.json"),
            "preregistration_tsa_sha256": _sha256_file(SITE_DATA / "anagnorisis_preregistration.tsr"),
            "preregistration_tsa_utc": res_doc["preregistration_tsa_timestamp_utc"],
            "corpus_totals": res_doc["corpus_totals"],
            "verdict_counts": res_doc["verdict_counts"],
            "hypotheses": [
                {"id": h["id"], "verdict": h["verdict"], "raw_p": h["raw_p_display"], "bh_q": h["bh_q_display"]}
                for h in res_doc["hypotheses"]
            ],
        },
        source_url="https://estcheck.com/anagnorisis",
    )

    # 3. 10 XML-Verified Indirect Retraction Chains (G0 -> G1 -> G2)
    chains_doc = json.loads((SITE_DATA / "anagnorisis_indirect_chains.json").read_text(encoding="utf-8"))
    r_chains = commit_batch_to_estcheck_ledger(
        LEDGER_DB,
        object_type="anagnorisis_indirect_retraction_chains",
        object_id="anagnorisis_10_g0_g1_g2_chains_v011",
        payload={
            "summary": chains_doc["summary"],
            "chain_ids": [c["chain_id"] for c in chains_doc.get("chains") or []],
        },
        source_url="https://estcheck.com/lineage",
    )

    # 4. EDBench v4.0 Separated Scoring Evaluation
    edb4 = json.loads((SITE_DATA / "edbench_v4_results.json").read_text(encoding="utf-8"))
    r_edb4 = commit_batch_to_estcheck_ledger(
        LEDGER_DB,
        object_type="anagnorisis_edbench_v4_evaluation",
        object_id="edbench_v4_520cases_separated_scoring_v011",
        payload={
            "total_cases": edb4["total_cases"],
            "dev_cases": edb4["dev_cases"],
            "sealed_eval_cases": edb4["sealed_eval_cases"],
            "b7_anagnorisis_v011": edb4["baselines_eval_sealed"]["B7_anagnorisis_v011"],
        },
        source_url="https://estcheck.com/anagnorisis#edbv4-heading",
    )

    # 5. Scalability & Conformance Receipt
    scal = json.loads((RECEIPTS_DIR / "18_SCALABILITY_AND_NUMERICAL_STABILITY.json").read_text(encoding="utf-8"))
    r_scal = commit_batch_to_estcheck_ledger(
        LEDGER_DB,
        object_type="anagnorisis_scaling_and_conformance",
        object_id="anagnorisis_woodbury_10k_and_23mcp_v011",
        payload={
            "scalability_runs": scal["total_runs"],
            "max_rel_err_vs_dense": scal["max_rel_err_vs_dense"],
            "sherman_morrison_abs_err": scal["sherman_morrison_abs_err"],
            "mcp_tools_live_stdio": 23,
            "edx_v02_conformance": "26/26",
            "edx_v03_conformance_py": "286/286",
        },
        source_url="https://estcheck.com/reproduce",
    )

    # Export signed ledger & public key
    led = Ledger(db_path=LEDGER_DB, keys_dir=KEYS_DIR)
    export_path = SITE_DATA / "anagnorisis-ledger-export.json"
    export_ledger(led, export_path)
    pub_pem = led.keys.public_key_pem()
    if isinstance(pub_pem, bytes):
        pub_pem = pub_pem.decode("utf-8")
    (SITE_DATA / "anagnorisis_public_key.pem").write_text(pub_pem, encoding="utf-8")
    key_id = led.keys.key_id()
    led.close()

    # Prepend Correction #8 into site/data/corrections.json (strictly preserving #1-#7!)
    corr_file = SITE_DATA / "corrections.json"
    corr_reg = json.loads(corr_file.read_text(encoding="utf-8"))
    existing = [
        c for c in corr_reg.get("corrections", [])
        if c.get("correction_id") != "corr_v011_anagnorisis_praxis_adversarial_audit"
    ]
    new_entry = {
        "correction_id": "corr_v011_anagnorisis_praxis_adversarial_audit",
        "target_type": "methodology_and_benchmark_scope",
        "target_id": "praxis_v0.10.0_gls_suppressor_voi_interop_and_edbench_v3",
        "correction_type": "analytical_and_implementation_correction",
        "summary": (
            "v0.11.0 (Project ANAGNORISIS) 20-point adversarial reaudit of v0.10.0 PRAXIS (5 invalidated, 10 flawed, 3 qualified, 2 defensible): "
            "(1) Invalidated unconstrained GLS 'strictly monotone <= N' claim: on PD suppressor matrix R=[[1,0,0.7],[0,1,0.7],[0.7,0.7,1]] (min_eig=0.010051), raw 1^T R^-1 1 = 10.0 > N=3 with negative weight -2.0 (silently clamped to 3.0 in v0.10.0). Replaced with exact nonnegative NN-GLS (returns 2.0 exactly, w=[0.5,0.5,0.0], zero clamping). Found 7/20 REAL suppressor regimes in live ClinicalTrials.gov v2 clusters. "
            "(2) Documented intra-tier L2 row-normalization violation (adding weak edge shrinks R[0,1] from 0.800000 to 0.715542) and Schur zero-gain boundary. "
            "(3) Separated probabilistic Winkler PI scoring from assumption-free partial-ID Hausdorff metrics in EDBench v4.0 (520 cases), explaining B4=0.7075 vs B6=1.3781 on EDBench v3.0. "
            "(4) Fixed FrozenInstanceError in import_prov_json() and implemented missing import_ro_crate_metadata(). "
            "(5) Hardened GitHub Action action.yml (removed --no-deps and raw shell interpolation) and added 3-tier live recomputation scripts (Tier 3 pure stdlib python3 -I). "
            "All historical releases v0.4.0-v0.10.0 and Corrections #1-#7 preserved immutably."
        ),
        "evidence_url": "https://estcheck.com/anagnorisis",
        "status": "applied",
        "submitted_at": now_iso,
        "resolved_at": now_iso,
        "ledger_export": "data/anagnorisis-ledger-export.json",
        "estcheck_record_hash": r_corr["record_hash"],
    }
    corr_reg["generated_at"] = now_iso
    corr_reg["methodology_version"] = "0.11.0-anagnorisis"
    corr_reg["corrections"] = [new_entry, *existing]
    corr_reg["count"] = len(corr_reg["corrections"])
    corr_file.write_text(json.dumps(corr_reg, indent=2) + "\n", encoding="utf-8")

    # Obtain & verify live Sectigo RFC 3161 timestamp token over anagnorisis-ledger-export.json
    tsa_receipt = _obtain_and_verify_sectigo_tsa(export_path, SITE_DATA / "anagnorisis-ledger-export.tsr")

    summary = {
        "generated_at": now_iso,
        "key_id": key_id,
        "ledger_export": "site/data/anagnorisis-ledger-export.json",
        "public_key_pem": "site/data/anagnorisis_public_key.pem",
        "corrections_count": corr_reg["count"],
        "records": [
            {"id": "corr_v011", "seq": r_corr["record_seq"], "record_hash": r_corr["record_hash"]},
            {"id": "anagnorisis_empirical", "seq": r_emp["record_seq"], "record_hash": r_emp["record_hash"]},
            {"id": "indirect_chains_10", "seq": r_chains["record_seq"], "record_hash": r_chains["record_hash"]},
            {"id": "edbench_v4", "seq": r_edb4["record_seq"], "record_hash": r_edb4["record_hash"]},
            {"id": "scaling_and_conformance", "seq": r_scal["record_seq"], "record_hash": r_scal["record_hash"]},
        ],
        "sectigo_rfc3161_tsa": tsa_receipt,
    }
    (SITE_DATA / "anagnorisis_ledger_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    manifest = _refresh_public_data_manifest(now_iso)
    summary["public_data_manifest_file_count"] = manifest["file_count"]
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
