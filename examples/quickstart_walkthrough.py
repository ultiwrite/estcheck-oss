#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""EstCheck 10-Step Independent Verification Walkthrough.

Runs entirely offline in a clean isolated temporary directory (no network,
no production database, no external account) and verifies all 10 core lifecycle
steps end to end:

  1. Verify EstCheck installation & package imports
  2. Generate independent Ed25519 signing keys
  3. Create synthetic evidence records (observations + extracted propositions)
  4. Sign and append records to the append-only hash-chained ledger
  5. Export evidence (public keys only; private key never exported)
  6. Verify exported evidence independently via zero-estcheck-import verify_export.py
  7. Detect deliberate tampering (mutated payload, wrong key, truncation rollback)
  8. Generate & verify RFC 6962 Merkle inclusion and consistency proofs (+ tamper check)
  9. Create an AES-256-GCM encrypted custody backup & restore into an isolated home
 10. Verify restored integrity, SQLite PRAGMA integrity, verify-only append refusal,
     and wrong-decryption-key rejection

Usage:
    python3 examples/quickstart_walkthrough.py [--json]
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def run_walkthrough() -> dict:
    report: dict = {"ok": False, "steps": []}

    def record(step_no: int, name: str, ok: bool, details: dict) -> None:
        report["steps"].append({"step": step_no, "name": name, "ok": ok, "details": details})
        if not ok:
            raise RuntimeError(f"Step {step_no} ({name}) failed: {details}")

    # Step 1: Verify installation & imports
    import estcheck
    from estcheck import anchor, cleanroom, config, custody, merkle, observation, propositions, receipt
    from estcheck.ledger import Ledger

    record(1, "install_and_import", True, {
        "package_version": estcheck.__version__,
        "python": sys.version.split()[0],
    })

    old_home = config.DEFAULT_HOME
    old_env = os.environ.get("ESTCHECK_HOME")

    try:
        with tempfile.TemporaryDirectory(prefix="estcheck-walkthrough-") as tmp:
            base = Path(tmp)
            node_home = base / "node-home"
            node_home.mkdir()
            os.environ["ESTCHECK_HOME"] = str(node_home)
            config.DEFAULT_HOME = node_home

            # Step 2: Generate independent Ed25519 signing keys
            ledger = Ledger(db_path=node_home / "ledger.db", keys_dir=node_home / "keys")
            try:
                pub_pem = ledger.keys.public_key_pem()
                key_id = ledger.keys.key_id()
                pub_file = base / "pinned_collector_key.pub.pem"
                pub_file.write_text(pub_pem, encoding="utf-8")
                record(2, "generate_independent_keys", bool(key_id and "BEGIN PUBLIC KEY" in pub_pem), {
                    "key_id": key_id,
                    "custody_state": ledger.keys.custody_state(),
                    "private_key_mode": oct((node_home / "keys" / "collector_ed25519.pem").stat().st_mode & 0o777),
                })

                # Step 3 & 4: Create, sign, and append synthetic evidence records
                docs = [
                    (
                        "acme-pay.example",
                        "rdap",
                        "registry",
                        "2026-12-01T08:00:00Z",
                        {"domain": "acme-pay.example", "events": {"registration": "2019-06-01T00:00:00Z"}},
                        None,
                    ),
                    (
                        "acme-pay.example",
                        "surface:pricing",
                        "web",
                        "2026-12-01T08:05:00Z",
                        None,
                        "<html><body><p>Pro plan is $49 per month, billed monthly. Refunds within 30 days. "
                        "Operated by Acme Pay Example LLC.</p></body></html>",
                    ),
                    (
                        "acme-pay.example",
                        "surface:pricing",
                        "web",
                        "2026-12-01T12:05:00Z",
                        None,
                        "<html><body><p>Pro plan is $69 per month, billed monthly. Refunds within 14 days. "
                        "Operated by Acme Pay Example LLC.</p></body></html>",
                    ),
                    (
                        "northstar-ai.example",
                        "surface:terms",
                        "web",
                        "2026-12-01T13:00:00Z",
                        None,
                        "<html><body><p>Enterprise plan is $199 per month, billed annually. "
                        "Supports Model Context Protocol (MCP) tools. Operated by Northstar AI Example Corp.</p></body></html>",
                    ),
                ]
                appended_hashes = []
                total_props = 0
                for domain, source, quality, obs_at, payload, html in docs:
                    if html is not None:
                        surface_type = source.split(":", 1)[1]
                        crec = observation.content_record(html, assertions=[])
                        props = propositions.extract(html, domain=domain, surface_type=surface_type, retrieved_at=obs_at)
                        row = ledger.append_observation(
                            domain,
                            source,
                            {
                                "surface_type": surface_type,
                                "url": f"https://{domain}/{surface_type}",
                                "status": 200,
                                "content_digest": crec["raw_digest"],
                                "proposition_count": len(props),
                            },
                            evidence_quality=quality,
                            provenance_class=config.PROVENANCE_LIVE,
                            fetch_method="synthetic",
                            http_status=200,
                            observed_at=obs_at,
                        )
                        ledger.store_content(row["id"], crec)
                        ledger.store_propositions(row["id"], domain, props)
                        total_props += len(props)
                    else:
                        row = ledger.append_observation(
                            domain,
                            source,
                            payload,
                            evidence_quality=quality,
                            provenance_class=config.PROVENANCE_LIVE,
                            fetch_method="synthetic",
                            http_status=200,
                            observed_at=obs_at,
                        )
                    appended_hashes.append(row["record_hash"])

                record(3, "create_evidence_records", len(appended_hashes) == 4 and total_props >= 4, {
                    "records_created": len(appended_hashes),
                    "propositions_extracted": total_props,
                })

                chain_check = ledger.verify_chain()
                head = ledger.last_record()
                ledger.add_anchor(ledger.chain_head(), head["record_hash"], ["local-walkthrough"])
                anchor_row = dict(ledger.conn.execute("SELECT * FROM anchors ORDER BY chain_head DESC LIMIT 1").fetchone())
                published_heads_dir = base / "published_heads"
                published_heads_dir.mkdir()
                (published_heads_dir / "head.json").write_text(
                    json.dumps(anchor.build_commitment(ledger, anchor_row), indent=2),
                    encoding="utf-8",
                )
                rcpt = receipt.issue_receipt(ledger, "acme-pay.example")
                rcpt_ver = receipt.verify_receipt(rcpt, public_key_pem=pub_pem)
                record(4, "sign_and_append_records", bool(chain_check["ok"] and chain_check["fully_authenticated"] and rcpt_ver["ok"]), {
                    "ledger_id": ledger.ledger_id(),
                    "chain_head": ledger.chain_head(),
                    "head_hash": head["record_hash"],
                    "receipt_id": rcpt["receipt_id"],
                    "receipt_verified": rcpt_ver["ok"],
                })

                # Step 5: Export evidence (public keys only)
                export_path = base / "evidence-export.json"
                cleanroom.export_ledger(ledger, export_path)
                export_text = export_path.read_text(encoding="utf-8")
                no_priv = "PRIVATE KEY" not in export_text
                record(5, "export_evidence", export_path.exists() and no_priv, {
                    "export_bytes": export_path.stat().st_size,
                    "contains_private_key": not no_priv,
                })

                # Step 6: Independent verification via standalone verify_export.py (zero estcheck imports)
                v_proc = subprocess.run(
                    [
                        sys.executable,
                        str(ROOT / "verify_export.py"),
                        str(export_path),
                        "--public-key", str(pub_file),
                        "--published-heads", str(published_heads_dir),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                v_out = json.loads(v_proc.stdout)
                record(6, "independent_verification", v_proc.returncode == 0 and v_out["ok"], {
                    "exit_code": v_proc.returncode,
                    "verification_mode": v_out.get("verification_mode"),
                    "records_authenticated": v_out.get("records_authenticated"),
                    "fully_authenticated": v_out.get("fully_authenticated"),
                    "published_rollback_detected": v_out.get("published_rollback_detected"),
                })

                # Step 7: Detect deliberate tampering (mutated payload, wrong key, truncation rollback)
                export_obj = json.loads(export_text)

                # 7a: Mutate payload of record #2
                tampered_payload = json.loads(export_text)
                tampered_payload["observations"][1]["payload"] = json.dumps({"tampered": True})
                tampered_path = base / "tampered-payload.json"
                tampered_path.write_text(json.dumps(tampered_payload), encoding="utf-8")
                t_proc = subprocess.run(
                    [sys.executable, str(ROOT / "verify_export.py"), str(tampered_path), "--public-key", str(pub_file)],
                    capture_output=True, text=True, timeout=30,
                )
                t_out = json.loads(t_proc.stdout)

                # 7b: Wrong public key
                other_home = base / "other-key-home"
                other_home.mkdir()
                with Ledger(db_path=other_home / "l.db", keys_dir=other_home / "keys") as other_ledger:
                    wrong_pub_file = base / "wrong_key.pub.pem"
                    wrong_pub_file.write_text(other_ledger.keys.public_key_pem(), encoding="utf-8")
                w_proc = subprocess.run(
                    [sys.executable, str(ROOT / "verify_export.py"), str(export_path), "--public-key", str(wrong_pub_file)],
                    capture_output=True, text=True, timeout=30,
                )
                w_out = json.loads(w_proc.stdout)

                # 7c: Truncate tail record against published head
                truncated = json.loads(export_text)
                truncated["observations"] = truncated["observations"][:-1]
                truncated["anchors"] = []
                trunc_path = base / "truncated.json"
                trunc_path.write_text(json.dumps(truncated), encoding="utf-8")
                r_proc = subprocess.run(
                    [
                        sys.executable, str(ROOT / "verify_export.py"), str(trunc_path),
                        "--public-key", str(pub_file),
                        "--published-heads", str(published_heads_dir),
                    ],
                    capture_output=True, text=True, timeout=30,
                )
                r_out = json.loads(r_proc.stdout)

                tamper_ok = (
                    t_proc.returncode == 1 and not t_out["ok"]
                    and w_proc.returncode == 1 and not w_out["ok"]
                    and r_proc.returncode == 1 and not r_out["ok"] and r_out.get("published_rollback_detected") is True
                )
                record(7, "detect_deliberate_tampering", tamper_ok, {
                    "mutated_payload_rejected": t_proc.returncode != 0 and not t_out["ok"],
                    "wrong_public_key_rejected": w_proc.returncode != 0 and not w_out["ok"],
                    "tail_truncation_rollback_detected": bool(r_out.get("published_rollback_detected")),
                })

                # Step 8: RFC 6962 Merkle inclusion + consistency proofs (+ tampered leaf check)
                leaves = [r["record_hash"] for r in export_obj["observations"]]
                inc = merkle.inclusion_proof(leaves, 2, ledger_id=ledger.ledger_id())
                inc_ver = merkle.verify_inclusion(
                    leaf=inc["leaf_value"],
                    leaf_index=inc["leaf_index"],
                    tree_size=inc["tree_size"],
                    audit_path=inc["audit_path"],
                    expected_root=inc["merkle_root"],
                )
                inc_forged = merkle.verify_inclusion(
                    leaf="f" * 64,
                    leaf_index=inc["leaf_index"],
                    tree_size=inc["tree_size"],
                    audit_path=inc["audit_path"],
                    expected_root=inc["merkle_root"],
                )
                cons = merkle.consistency_proof(leaves, old_size=2, new_size=4, ledger_id=ledger.ledger_id())
                cons_ver = merkle.verify_consistency(
                    old_size=cons["old_size"],
                    new_size=cons["new_size"],
                    old_root=cons["old_root"],
                    new_root=cons["new_root"],
                    consistency_path=cons["consistency_path"],
                )
                merkle_ok = bool(inc_ver["ok"] and not inc_forged["ok"] and cons_ver["ok"])
                record(8, "verify_merkle_proofs", merkle_ok, {
                    "merkle_root": inc["merkle_root"],
                    "inclusion_proof_valid": inc_ver["ok"],
                    "forged_leaf_rejected": not inc_forged["ok"],
                    "consistency_proof_valid": cons_ver["ok"],
                })

                # Step 9: AES-256-GCM encrypted custody backup & isolated restore
                custody_vol = base / "custody-volume"
                backend = custody.LocalDirectoryBackend(custody_vol)
                backup_key = secrets.token_hex(32)
                set_id = "walkthrough-set-001"
                write_res = custody.write_set(
                    ledger,
                    backend,
                    set_id=set_id,
                    encrypt_with=backup_key,
                    notes="walkthrough encrypted custody set",
                )
                restore_home = base / "restored-home"
                restore_res = custody.restore_set(
                    backend,
                    set_id,
                    restore_home,
                    public_key_pem=pub_pem,
                    encryption=backup_key,
                )
                record(9, "encrypted_backup_and_restore", bool(write_res.get("manifest_hash") and restore_res.get("ok")), {
                    "set_id": set_id,
                    "encryption": "AES-256-GCM",
                    "manifest_hash": write_res.get("manifest_hash"),
                    "restore_ok": restore_res.get("ok"),
                })

                # Step 10: Verify restored integrity, verify-only mode, and wrong-key refusal
                conn = sqlite3.connect(f"file:{restore_home / 'ledger.db'}?mode=ro", uri=True)
                try:
                    pragma_ok = conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                finally:
                    conn.close()

                config.DEFAULT_HOME = restore_home
                os.environ["ESTCHECK_HOME"] = str(restore_home)
                with Ledger(db_path=restore_home / "ledger.db", keys_dir=restore_home / "keys") as restored:
                    restored_verify = restored.verify_chain()
                    verify_only = not restored_verify.get("signing_capable")
                    append_refused = False
                    try:
                        restored.append_observation("tamper.example", "site", {"x": 1}, "web")
                    except RuntimeError:
                        append_refused = True

                # Wrong backup encryption key must fail decryption
                wrong_enc_key = secrets.token_hex(32)
                wrong_restore = custody.restore_set(
                    backend,
                    set_id,
                    base / "wrong-key-restore",
                    public_key_pem=pub_pem,
                    encryption=wrong_enc_key,
                )
                wrong_key_rejected = not wrong_restore.get("ok")

                step10_ok = bool(
                    pragma_ok
                    and restored_verify.get("ok")
                    and restored_verify.get("fully_authenticated")
                    and restored_verify.get("head_hash") == head["record_hash"]
                    and verify_only
                    and append_refused
                    and wrong_key_rejected
                )
                record(10, "verify_restored_integrity", step10_ok, {
                    "sqlite_pragma_integrity_ok": pragma_ok,
                    "restored_chain_ok": restored_verify.get("ok"),
                    "restored_records": restored_verify.get("checked"),
                    "head_matches_original": restored_verify.get("head_hash") == head["record_hash"],
                    "restored_is_verify_only": verify_only,
                    "append_refused_without_private_key": append_refused,
                    "wrong_backup_key_rejected": wrong_key_rejected,
                })
            finally:
                ledger.close()
    finally:
        config.DEFAULT_HOME = old_home
        if old_env is None:
            os.environ.pop("ESTCHECK_HOME", None)
        else:
            os.environ["ESTCHECK_HOME"] = old_env

    report["ok"] = all(s["ok"] for s in report["steps"])
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Run EstCheck's 10-step independent verification walkthrough")
    parser.add_argument("--json", action="store_true", help="output machine-readable JSON")
    args = parser.parse_args()

    result = run_walkthrough()
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        for s in result["steps"]:
            mark = "PASS" if s["ok"] else "FAIL"
            print(f"[{mark}] Step {s['step']:02d}: {s['name']}")
        print(f"\nALL {len(result['steps'])}/10 STEPS PASSED" if result["ok"] else "\nWALKTHROUGH FAILED")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
