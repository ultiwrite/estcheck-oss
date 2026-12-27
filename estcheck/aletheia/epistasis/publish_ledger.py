#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Commit Project EPISTASIS (EstCheck v0.13.0) records to a fresh Ed25519 Ledger #10,
mint + verify a live Sectigo RFC 3161 TSA token over the exported ledger, and refresh
site/data/public_data_manifest.json.

Preserves immutable Corrections #1–#9 untouched (no new correction issued unless a
substantive defect in a previously published result is discovered).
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
EP_DIR = Path("/home/antigravity/aletheia-data/epistasis")
LEDGER_DB = EP_DIR / "epistasis_ledger.db"
KEYS_DIR = EP_DIR / "keys"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _obtain_and_verify_sectigo_tsa(target_file: Path, out_tsr: Path) -> dict:
    tsq_path = EP_DIR / f"{target_file.name}.tsq"
    subprocess.run(
        ["openssl", "ts", "-query", "-data", str(target_file), "-sha256", "-cert", "-no_nonce", "-out", str(tsq_path)],
        check=True,
    )
    req = urllib.request.Request(
        "http://timestamp.sectigo.com",
        data=tsq_path.read_bytes(),
        headers={"Content-Type": "application/timestamp-query", "User-Agent": "EstCheck-EPISTASIS-TSA/0.13.0"},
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
        "release": "v0.13.0",
        "generated_at": now_iso,
        "file_count": len(entries),
        "files": entries,
    }
    (SITE_DATA / "public_data_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def main() -> None:
    EP_DIR.mkdir(parents=True, exist_ok=True)
    if LEDGER_DB.exists():
        LEDGER_DB.unlink()
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    research = json.loads((SITE_DATA / "epistasis_research.json").read_text(encoding="utf-8"))
    f = research["funnel"]
    vc = research["verdict_counts"]
    dev = research["dev_corpus_comparison"]
    tot = research["fresh_cohort_totals"]

    records = [
        {
            "packet_id": "EPISTASIS-001",
            "title": "Pre-Acquisition Frozen Preregistration (H_E1–H_E10)",
            "kind": "preregistration",
            "created_at": now_iso,
            "summary": f"Frozen preregistration SHA-256 {research['preregistration_sha256']} stamped at {research['preregistration_tsa_utc']} via Sectigo RFC 3161 TSA prior to fresh held-out acquisition.",
            "sha256": research["preregistration_sha256"],
        },
        {
            "packet_id": "EPISTASIS-002",
            "title": "Fresh Disjoint Held-Out Multi-Channel Acquisition Funnel",
            "kind": "acquisition_funnel",
            "created_at": now_iso,
            "summary": (
                f"Discovered {f['discovered_candidates']} OA meta-analysis PMCIDs via NCBI E-utilities; "
                f"acquired {f['xml_acquired']} disjoint PMC OA S3 bundles, parsed {f['xml_parsed']} XMLs, "
                f"downloaded {f['supp_files_downloaded']} real supplements (.csv/.xlsx/.docx/.pdf) and {f['zenodo_files_downloaded']} Zenodo files. "
                f"Combined yield: {f['combined_reconstructible_articles']}/{f['xml_parsed']} articles ({tot['syntheses_analyzed']} syntheses analyzed)."
            ),
            "funnel": f,
        },
        {
            "packet_id": "EPISTASIS-003",
            "title": "Dev Cache Multi-Scale Yield Lift (v0.12.0 → v0.13.0)",
            "kind": "extraction_validation",
            "created_at": now_iso,
            "summary": (
                f"On the 1,169 cached ALETHEIA II PMC XMLs: v0.12.0 strict parser recovered {dev['v012_strict_articles']} articles "
                f"vs v0.13.0 multi-scale extractor {dev['v013_multiscale_articles']} articles / {dev['v013_multiscale_syntheses']} syntheses "
                f"({dev['yield_ratio_dev']}x article lift)."
            ),
            "dev_corpus_comparison": dev,
        },
        {
            "packet_id": "EPISTASIS-004",
            "title": "Confirmatory Verdict Scorecard (H_E1–H_E10, BH-FDR α=0.05)",
            "kind": "confirmatory_results",
            "created_at": now_iso,
            "summary": f"SUPPORTED={vc['SUPPORTED']}, FALSIFIED={vc['FALSIFIED']}, INCONCLUSIVE={vc['INCONCLUSIVE']} across H_E1–H_E10 (B={research['permutation_replicates']}, seed={research['random_seed']}).",
            "verdict_counts": vc,
        },
        {
            "packet_id": "EPISTASIS-005",
            "title": "Pure-Stdlib Independent Reference & Adversarial Null Harness",
            "kind": "reproducibility_audit",
            "created_at": now_iso,
            "summary": "Zero-dependency pure-stdlib reference agrees with meta_engine across 54/54 assertions (max_diff=3.265e-09). 6-scenario adversarial null harness flagged 6/6 naive/biased methods and calibrated 6/6 corrected methods (FPR<=7.5%).",
        },
        {
            "packet_id": "EPISTASIS-006",
            "title": "Reinvestigation of v0.12.0 H_B9 Attenuation & Undated Caveat",
            "kind": "self_correction_audit",
            "created_at": now_iso,
            "summary": "Direct DuckDB recomputation confirms H_B9 attenuation across pooled K=51 (99.57%), seed-cluster mean (97.78%, 95% CI [94.42%, 100.0%]), and strictly post-notice K=13 (97.00%), while explicitly flagging 1,016/1,160 (87.6%) undated G1 reviews.",
        },
    ]

    committed = []
    for idx, rec in enumerate(records, start=1):
        res = commit_batch_to_estcheck_ledger(
            LEDGER_DB,
            object_type=f"epistasis_{rec['kind']}",
            object_id=rec["packet_id"],
            payload=rec,
            source_url="https://estcheck.com/epistasis",
        )
        committed.append({"id": rec["packet_id"], "seq": res["record_seq"], "record_hash": res["record_hash"]})

    led = Ledger(db_path=LEDGER_DB, keys_dir=KEYS_DIR)
    export_path = SITE_DATA / "epistasis-ledger-export.json"
    export_ledger(led, export_path)
    pub_pem = led.keys.public_key_pem()
    if isinstance(pub_pem, bytes):
        pub_pem = pub_pem.decode("utf-8")
    (SITE_DATA / "epistasis_public_key.pem").write_text(pub_pem, encoding="utf-8")
    key_id = led.keys.key_id()
    led.close()

    tsr_path = SITE_DATA / "epistasis-ledger-export.tsr"
    tsa_info = _obtain_and_verify_sectigo_tsa(export_path, tsr_path)

    summary = {
        "schema_version": "estcheck.epistasis.ledger_summary.v1",
        "ledger_number": 10,
        "release": "v0.13.0",
        "generated_at_utc": now_iso,
        "key_id": key_id,
        "records_committed": len(committed),
        "records": committed,
        "public_key_file": "site/data/epistasis_public_key.pem",
        "export_file": "site/data/epistasis-ledger-export.json",
        "export_sha256": _sha256_file(export_path),
        "sectigo_rfc3161_tsa": tsa_info,
    }
    (SITE_DATA / "epistasis_ledger_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    manifest = _refresh_public_data_manifest(now_iso)
    summary["public_data_manifest_file_count"] = manifest["file_count"]
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
