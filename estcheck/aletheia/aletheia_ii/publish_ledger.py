#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Commit Project ALETHEIA II (EstCheck v0.12.0) records to a fresh Ed25519 ledger,
prepend Permanent Signed Correction #9 to site/data/corrections.json (preserving #1-#8),
mint + verify a live Sectigo RFC 3161 TSA token over the exported ledger, and refresh
site/data/public_data_manifest.json.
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
RECEIPTS_DIR = Path("/home/antigravity/estcheck-aletheia-ii-receipts")
A2_DIR = Path("/home/antigravity/aletheia-data/aletheia_ii")
LEDGER_DB = A2_DIR / "aletheia_ii_ledger.db"
KEYS_DIR = A2_DIR / "keys"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _obtain_and_verify_sectigo_tsa(target_file: Path, out_tsr: Path) -> dict:
    tsq_path = A2_DIR / f"{target_file.name}.tsq"
    subprocess.run(
        ["openssl", "ts", "-query", "-data", str(target_file), "-sha256", "-cert", "-no_nonce", "-out", str(tsq_path)],
        check=True,
    )
    req = urllib.request.Request(
        "http://timestamp.sectigo.com",
        data=tsq_path.read_bytes(),
        headers={"Content-Type": "application/timestamp-query", "User-Agent": "EstCheck-ALETHEIA-II-TSA/0.12.0"},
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
        "release": "v0.12.0",
        "generated_at": now_iso,
        "file_count": len(entries),
        "files": entries,
    }
    (SITE_DATA / "public_data_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def main() -> None:
    A2_DIR.mkdir(parents=True, exist_ok=True)
    if LEDGER_DB.exists():
        LEDGER_DB.unlink()
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    audit = json.loads((RECEIPTS_DIR / "03_V011_AUDIT_METRICS.json").read_text(encoding="utf-8"))
    a = audit["axis_a_matched_controls"]
    b = audit["axis_b_temporal_ordering"]
    c4 = audit["axis_c_clustering_inference"]["h_a4_indirect_chains"]
    e = audit["axis_e_classification_validity"]

    # 1. Permanent Signed Correction #9 (qualifying v0.11.0 148/150, chronology, clustering & table-wrap)
    corr_summary = (
        f"v0.12.0 (Project ALETHEIA II) 6-axis independent audit of v0.11.0 ANAGNORISIS: "
        f"(1) Matched nonretracted primary controls in the exact same 10 G1 reviews showed G2 omission of "
        f"{a['matched_control_omissions']}/{a['matched_control_total']} ({100*a['matched_control_omit_rate']:.2f}%) "
        f"vs retracted {a['retracted_omissions']}/{a['retracted_total']} ({100*a['retracted_omit_rate']:.2f}%), "
        f"risk diff {a['risk_difference_pp']:+.2f} pp (Fisher p={a['fisher_exact_p']:.4f}) — omitting G0 is ordinary citation behavior, not uniquely retraction-driven concealment. "
        f"(2) Chronology: {b['buckets'].get('before_notice', 0)}/{b['n_chains']} G1 reviews were published BEFORE G0's retraction notice. "
        f"(3) Clustering: H_A4 ICC={c4['icc_raw']}, DEFF={c4['deff']}, cluster-adjusted N_eff={c4['n_eff']} (vs naive 150). "
        f"(4) Classification: {100*e['xml_corpus_passing_background_share']:.1f}% of v0.11.0 XML contexts were passing_background (absence != endorsement), "
        f"while chain_01 (PMC8380115, Surgisphere NEJM n=89,105) was a genuine quantitative <table-wrap> inclusion mislabeled as passing_background. "
        f"Historical releases v0.4.0-v0.11.0 and Corrections #1-#8 preserved immutably."
    )
    r_corr = commit_batch_to_estcheck_ledger(
        LEDGER_DB,
        object_type="aletheia_ii_integrity_correction",
        object_id="corr_v012_aletheia_ii_v011_audit",
        payload={
            "correction_id": "corr_v012_aletheia_ii_v011_audit",
            "audited_release": "v0.11.0-anagnorisis",
            "applied_in_release": "v0.12.0-aletheia-ii",
            "matched_controls": {
                "retracted": f"{a['retracted_omissions']}/{a['retracted_total']}",
                "control": f"{a['matched_control_omissions']}/{a['matched_control_total']}",
                "risk_diff_pp": a["risk_difference_pp"],
                "fisher_p": a["fisher_exact_p"],
            },
            "g1_temporal_buckets": b["buckets"],
            "h_a4_clustering": {"icc": c4["icc_raw"], "deff": c4["deff"], "n_eff": c4["n_eff"]},
            "tabular_misclassified_count": len(e["tabular_misclassified_as_passing_background"]),
            "summary": corr_summary,
        },
        source_url="https://estcheck.com/aletheia-ii",
    )

    # 2. Pre-Acquisition Preregistration + H_B1..H_B10 Empirical Program
    res_doc = json.loads((SITE_DATA / "aletheia_ii_research.json").read_text(encoding="utf-8"))
    r_emp = commit_batch_to_estcheck_ledger(
        LEDGER_DB,
        object_type="aletheia_ii_empirical_program",
        object_id="aletheia_ii_hb1_hb10_confirmatory_v012",
        payload={
            "preregistration_sha256": _sha256_file(SITE_DATA / "aletheia_ii_preregistration.json"),
            "preregistration_tsa_sha256": _sha256_file(SITE_DATA / "aletheia_ii_preregistration.tsr"),
            "preregistration_tsa_utc": res_doc["preregistration_tsa_timestamp_utc"],
            "corpus_totals": res_doc["corpus_totals"],
            "verdict_counts": res_doc["verdict_counts"],
            "hypotheses": [
                {"id": h["id"], "verdict": h["verdict"], "raw_p": h["raw_p_display"], "bh_q": h["bh_q_display"]}
                for h in res_doc["hypotheses"]
            ],
        },
        source_url="https://estcheck.com/aletheia-ii",
    )

    # 3. Counterfactual Meta-Analysis Reconstructions + Temporal Snapshots
    recons_doc = json.loads((SITE_DATA / "aletheia_ii_reconstructions.json").read_text(encoding="utf-8"))
    snaps_doc = json.loads((SITE_DATA / "aletheia_ii_temporal_snapshots.json").read_text(encoding="utf-8"))
    r_recon = commit_batch_to_estcheck_ledger(
        LEDGER_DB,
        object_type="aletheia_ii_counterfactual_reconstructions",
        object_id="aletheia_ii_pmc_reconstructions_v012",
        payload={
            "corpus_totals": recons_doc["corpus_totals"],
            "featured_pmcids": [c["pmcid"] for c in recons_doc["reconstructions"]],
            "temporal_snapshot_dates": snaps_doc["snapshot_dates"],
            "forward_masking_verified": snaps_doc["forward_masking_verified"],
        },
        source_url="https://estcheck.com/reconstruct",
    )

    # 4. EDBench v5.0 Evaluation
    edb5 = json.loads((SITE_DATA / "edbench_v5_results.json").read_text(encoding="utf-8"))
    r_edb5 = commit_batch_to_estcheck_ledger(
        LEDGER_DB,
        object_type="aletheia_ii_edbench_v5_evaluation",
        object_id="edbench_v5_624cases_conformance_v012",
        payload={
            "total_cases": edb5["total_cases"],
            "dev_cases": edb5["dev_cases"],
            "eval_cases": edb5["eval_cases"],
            "zero_leakage_verified": edb5["leakage_audit"]["zero_leakage_verified"],
            "baselines": {k: v["accuracy"] for k, v in edb5["baselines"].items()},
        },
        source_url="https://estcheck.com/aletheia-ii#edb5-heading",
    )

    # Export signed ledger & public key
    led = Ledger(db_path=LEDGER_DB, keys_dir=KEYS_DIR)
    export_path = SITE_DATA / "aletheia-ii-ledger-export.json"
    export_ledger(led, export_path)
    pub_pem = led.keys.public_key_pem()
    if isinstance(pub_pem, bytes):
        pub_pem = pub_pem.decode("utf-8")
    (SITE_DATA / "aletheia_ii_public_key.pem").write_text(pub_pem, encoding="utf-8")
    key_id = led.keys.key_id()
    led.close()

    # Prepend Correction #9 into site/data/corrections.json (strictly preserving #1-#8!)
    corr_file = SITE_DATA / "corrections.json"
    corr_reg = json.loads(corr_file.read_text(encoding="utf-8"))
    existing = [
        c for c in corr_reg.get("corrections", [])
        if c.get("correction_id") != "corr_v012_aletheia_ii_v011_audit"
    ]
    new_entry = {
        "correction_id": "corr_v012_aletheia_ii_v011_audit",
        "target_type": "methodology_and_control_baseline",
        "target_id": "anagnorisis_v0.11.0_indirect_omission_chronology_and_classification",
        "correction_type": "analytical_and_chronological_qualification",
        "summary": corr_summary,
        "evidence_url": "https://estcheck.com/aletheia-ii",
        "status": "applied",
        "submitted_at": now_iso,
        "resolved_at": now_iso,
        "ledger_export": "data/aletheia-ii-ledger-export.json",
        "estcheck_record_hash": r_corr["record_hash"],
    }
    corr_reg["generated_at"] = now_iso
    corr_reg["methodology_version"] = "0.12.0-aletheia-ii"
    corr_reg["corrections"] = [new_entry, *existing]
    corr_reg["count"] = len(corr_reg["corrections"])
    corr_file.write_text(json.dumps(corr_reg, indent=2) + "\n", encoding="utf-8")

    # Obtain & verify live Sectigo RFC 3161 TSA token over exported ledger
    tsa_receipt = _obtain_and_verify_sectigo_tsa(export_path, SITE_DATA / "aletheia-ii-ledger-export.tsr")

    summary = {
        "generated_at": now_iso,
        "key_id": key_id,
        "ledger_export": "site/data/aletheia-ii-ledger-export.json",
        "public_key_pem": "site/data/aletheia_ii_public_key.pem",
        "corrections_count": corr_reg["count"],
        "records": [
            {"id": "corr_v012", "seq": r_corr["record_seq"], "record_hash": r_corr["record_hash"]},
            {"id": "aletheia_ii_empirical", "seq": r_emp["record_seq"], "record_hash": r_emp["record_hash"]},
            {"id": "pmc_reconstructions", "seq": r_recon["record_seq"], "record_hash": r_recon["record_hash"]},
            {"id": "edbench_v5", "seq": r_edb5["record_seq"], "record_hash": r_edb5["record_hash"]},
        ],
        "sectigo_rfc3161_tsa": tsa_receipt,
    }
    (SITE_DATA / "aletheia_ii_ledger_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    manifest = _refresh_public_data_manifest(now_iso)
    summary["public_data_manifest_file_count"] = manifest["file_count"]
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
