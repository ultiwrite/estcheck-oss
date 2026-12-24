#!/usr/bin/env python3
"""Restore a backup into an isolated home and measure what actually came back.

A backup file existing is not recoverability. This runs the recovery an operator
would run on a replacement machine: an empty data directory, one backup file, the
ledger code, and nothing else. It then compares the restored ledger against the
manifest written at backup time and, when supplied, against a published
commitment that was timestamped by an independent authority.

"Completeness" here is per table. A restore that brings back observations but
loses attestations, outcomes or corrections is reported as incomplete rather
than as a success, because a partially restored trust ledger is not a ledger.

Usage:
    python3 ops/restore_exercise.py --backup backups/ledger-2026-12-13.db \
        --manifest backups/manifest.json \
        --commitment docs/anchors/heads/2026-12-13-e8b009fc1a62.json \
        --out recovery-report.json
"""
import argparse
import json
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

TABLES = ("observations", "content_objects", "commercial_assertions", "commercial_changes",
          "collection_runs", "retrieval_attempts", "entities", "relationships", "attestations",
          "domain_challenges", "commercial_outcomes", "outcome_events", "monitors",
          "monitor_events", "receipts", "corrections", "anchors", "case_events", "api_keys")


def counts(db_path: Path) -> dict:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        present = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        result = {}
        for table in TABLES:
            if table not in present:
                result[table] = None
                continue
            result[table] = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        return result
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--backup", required=True, help="backup file to restore")
    parser.add_argument("--manifest", help="manifest written beside the backup")
    parser.add_argument("--commitment", help="published commitment the ledger should match")
    parser.add_argument("--out", help="write the report here as well")
    args = parser.parse_args()

    backup = Path(args.backup)
    if not backup.exists():
        print(json.dumps({"ok": False, "status": "bad_input",
                          "error": f"no backup at {backup}"}))
        return 2

    report = {"backup": str(backup), "backup_sha256": _sha256(backup),
              "restored_into": None,
              "isolation": "empty data directory, the backup set as the only input"}
    companion = backup.parent / (backup.name + ".keys.json")
    report["backup_set"] = [backup.name] + ([companion.name] if companion.exists() else [])
    report["private_key_in_backup_set"] = _contains_private_key(companion)

    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        staged = home / "backups" / backup.name
        staged.parent.mkdir(parents=True)
        shutil.copy2(backup, staged)
        keyring = backup.parent / (backup.name + ".keys.json")
        staged_keyring = None
        if keyring.exists():
            staged_keyring = staged.parent / keyring.name
            shutil.copy2(keyring, staged_keyring)
        report["restored_into"] = str(home)

        from estcheck import config
        from estcheck.ledger import Ledger
        config.DEFAULT_HOME = home
        ledger = Ledger()
        try:
            result = ledger.restore(staged)
            report["restore"] = {k: v for k, v in result.items() if k != "inspection"}
            report["restore_ok"] = bool(result.get("ok"))
            if not result.get("ok"):
                return _finish(report, args.out, 1)
            verification = ledger.verify_chain()
            report["chain"] = {k: verification.get(k) for k in
                               ("ok", "status", "checked", "head_hash", "ledger_id",
                                "signatures_ok", "signatures_bad", "unsigned_records",
                                "legacy_unsigned_records")}
            report["restored_counts"] = counts(Path(home) / "ledger.db")
            restored_head = verification.get("head_hash")
            restored_count = verification.get("checked")
        finally:
            ledger.close()

        if args.manifest:
            manifest = json.loads(Path(args.manifest).read_text())
            entry = next((e for e in manifest.get("entries", [])
                          if e.get("file") == backup.name), None)
            if entry is None:
                report["manifest"] = {"ok": False, "reason": "backup is not listed in the manifest"}
            else:
                expected = entry.get("ledger") or {}
                report["manifest"] = {
                    "ok": (expected.get("record_count") == restored_count
                           and expected.get("head_hash") == restored_head
                           and expected.get("ledger_id") == report["chain"]["ledger_id"]),
                    "expected_record_count": expected.get("record_count"),
                    "expected_head_hash": expected.get("head_hash"),
                    "expected_ledger_id": expected.get("ledger_id"),
                }
                original = Path(args.manifest).parent / backup.name
                if original.exists():
                    report["manifest"]["counts_match_live_backup"] = (
                        counts(original) == report["restored_counts"])

        if args.commitment:
            commitment = json.loads(Path(args.commitment).read_text())
            report["commitment"] = {
                "file": Path(args.commitment).name,
                "commitment_chain_head": commitment.get("chain_head"),
                "commitment_head_hash": commitment.get("head_hash"),
                "ledger_id_matches": commitment.get("ledger_id") == report["chain"]["ledger_id"],
                "head_matches": commitment.get("head_hash") == restored_head,
                "count_matches": commitment.get("chain_head") == restored_count,
                "scope": commitment.get("scope"),
            }
            report["commitment"]["ok"] = all(
                report["commitment"][k] for k in ("ledger_id_matches", "head_matches",
                                                  "count_matches"))

        losses = [table for table, value in report["restored_counts"].items()
                  if value is None]
        report["tables_absent_after_restore"] = losses
        report["completeness"] = {
            "all_schema_tables_present": not losses,
            "chain_verified": bool(report["chain"]["ok"]),
            "matches_backup_manifest": bool(report.get("manifest", {}).get("ok", True)),
            "matches_published_commitment": bool(report.get("commitment", {}).get("ok", True)),
        }
        report["measures"] = (
            "a restore from one file into an empty home, with no access to the original"
            " data directory; anything the backup did not contain cannot be reported as recovered")
        code = 0 if all(report["completeness"].values()) else 1
        return _finish(report, args.out, code)


def _contains_private_key(path: Path) -> bool:
    if not path.exists():
        return False
    text = path.read_text(errors="replace")
    return "PRIVATE KEY" in text


def _sha256(path: Path) -> str:
    import hashlib
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _finish(report: dict, out: str | None, code: int) -> int:
    print(json.dumps(report, indent=2))
    if out:
        Path(out).write_text(json.dumps(report, indent=2) + "\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
