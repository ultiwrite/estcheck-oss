#!/usr/bin/env python3
"""Provider-neutral backup sync + integrity manifest.

Credentials come from env vars only. Without R2_* env vars set this performs a
LOCAL manifest write only and exits 0 with "offbox: not configured" — it never
claims off-box success without a real upload.

The manifest is signed with the collector key and binds every file to the ledger
state that file actually contains, so a restore can be checked against the file
rather than against a claim.
"""

import hashlib
import json
import os
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from estcheck import config, trust
from estcheck.ledger import Ledger, canonical_json, ledger_identity, strict_loads, utcnow

MANIFEST_VERSION = 2
MANIFEST_FORMAT = "estcheck-backup-manifest"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def file_head(path: Path) -> dict:
    """Read the ledger state a backup file actually holds, read-only."""
    conn = None
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        tables = {row["name"] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        if "observations" not in tables:
            return {"error": "not an EstCheck ledger"}
        count = conn.execute("SELECT COUNT(*) AS c FROM observations").fetchone()["c"]
        last = conn.execute(
            "SELECT record_hash FROM observations ORDER BY rowid DESC LIMIT 1").fetchone()
        first = conn.execute(
            "SELECT record_hash FROM observations ORDER BY rowid ASC LIMIT 1").fetchone()
        receipts = (conn.execute("SELECT COUNT(*) AS c FROM receipts").fetchone()["c"]
                    if "receipts" in tables else 0)
    except sqlite3.DatabaseError as exc:
        return {"error": f"unreadable: {type(exc).__name__}"}
    finally:
        if conn is not None:
            conn.close()
    return {"record_count": count,
            "head_hash": last["record_hash"] if last else "0" * 64,
            "ledger_id": ledger_identity(first["record_hash"] if first else "0" * 64),
            "receipt_count": receipts}


def write_manifest(backup_dir: Path, files: list, ledger: Ledger | None = None) -> dict:
    prev = "0" * 64
    manifest_path = backup_dir / "manifest.json"
    history = []
    if manifest_path.exists():
        try:
            previous = strict_loads(manifest_path.read_text())
            prev = previous.get("manifest_hash", prev)
            history = previous.get("previous", [])[-19:] + [
                {"manifest_hash": previous.get("manifest_hash"),
                 "written_at": previous.get("written_at"),
                 "signature": previous.get("signature")}]
        except (ValueError, OSError):
            pass
    entries = [{"file": path.name, "sha256": sha256_file(path),
                "ledger": file_head(path)} for path in files]
    live = ledger.backup_state() if ledger is not None else None
    body = {
        "format": MANIFEST_FORMAT,
        "format_version": MANIFEST_VERSION,
        "written_at": utcnow(),
        "entries": entries,
        "live_ledger": live,
        "previous_manifest_hash": prev,
        "previous": history,
    }
    body["manifest_hash"] = trust.sha256_hex(prev + canonical_json(body))
    if ledger is not None and ledger.keys.available and ledger.keys._signing_capable():
        ledger.keys.ensure_keypair()
        body["signature"] = ledger.keys.sign(
            trust.signing_digest(trust.ARTIFACT_BACKUP_MANIFEST, trust.SIGNATURE_V2,
                                 body["manifest_hash"]))
        body["key_id"] = ledger.keys.key_id()
        body["signature_version"] = trust.SIGNATURE_V2
    else:
        body["signature"] = ""
        body["key_id"] = ""
        body["signature_version"] = None
    manifest_path.write_text(json.dumps(body, indent=1))
    return body


def verify_manifest(manifest_path: Path, public_key_pem: str | None = None,
                    backup_dir: Path | None = None) -> dict:
    manifest = strict_loads(Path(manifest_path).read_text())
    body = {k: v for k, v in manifest.items() if k not in ("signature", "key_id", "signature_version")}
    expected = trust.sha256_hex(manifest.get("previous_manifest_hash", "0" * 64) + canonical_json(body))
    if expected != manifest.get("manifest_hash"):
        return {"ok": False, "status": trust.STATUS_INTEGRITY_FAILURE,
                "reason": "manifest hash does not match its contents"}
    properties = {"manifest_hash_valid": True, "signature_valid": False,
                  "files_present": True, "files_match": True, "ledger_binding_valid": True}
    if public_key_pem:
        from cryptography.hazmat.primitives import serialization
        pub = serialization.load_pem_public_key(public_key_pem.encode())
        if trust.key_fingerprint(public_key_pem) != manifest.get("key_id"):
            return {"ok": False, "status": trust.STATUS_AUTHENTICATION_FAILURE,
                    "reason": "manifest was signed by a different key", "properties": properties}
        properties["signature_valid"] = trust.verify_artifact(
            pub, trust.ARTIFACT_BACKUP_MANIFEST, manifest["manifest_hash"],
            manifest.get("signature", ""), int(manifest.get("signature_version") or 1))
        if not properties["signature_valid"]:
            return {"ok": False, "status": trust.STATUS_AUTHENTICATION_FAILURE,
                    "reason": "manifest signature does not verify", "properties": properties}
    directory = Path(backup_dir) if backup_dir else Path(manifest_path).parent
    for entry in manifest.get("entries", []):
        path = directory / entry["file"]
        if not path.exists():
            properties["files_present"] = False
            continue
        if sha256_file(path) != entry.get("sha256"):
            properties["files_match"] = False
            continue
        actual = file_head(path)
        recorded = entry.get("ledger") or {}
        if (actual.get("record_count") != recorded.get("record_count")
                or actual.get("head_hash") != recorded.get("head_hash")
                or actual.get("ledger_id") != recorded.get("ledger_id")):
            properties["ledger_binding_valid"] = False
    ok = (properties["manifest_hash_valid"] and properties["files_present"]
          and properties["files_match"] and properties["ledger_binding_valid"]
          and (not public_key_pem or properties["signature_valid"]))
    return {"ok": ok, "status": trust.STATUS_OK if ok else trust.STATUS_INTEGRITY_FAILURE,
            "properties": properties, "entries": len(manifest.get("entries", [])),
            "reason": None if ok else "manifest verification failed"}


def main() -> int:
    from estcheck import custody, s3_custody

    backup_dir = Path(os.environ.get("ESTCHECK_HOME", ".")) / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    files = sorted(backup_dir.glob("ledger-*.db"))
    with Ledger() as ledger:
        manifest = write_manifest(backup_dir, files, ledger)

        r2_s3 = all(os.environ.get(k) for k in ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID",
                                                "R2_SECRET_ACCESS_KEY", "R2_BUCKET"))
        b2_s3 = all(os.environ.get(k) for k in ("B2_REGION", "B2_KEY_ID",
                                                "B2_APPLICATION_KEY", "B2_BUCKET"))
        wrangler_bucket = os.environ.get("ESTCHECK_R2_WRANGLER_BUCKET")
        encrypt_key = os.environ.get(custody.ENCRYPTION_KEY_ENV)

        backends = []
        if r2_s3:
            backends.append(("cloudflare_r2", s3_custody.S3CompatibleBackend.from_env("r2")))
        elif wrangler_bucket:
            backends.append(("cloudflare_r2_wrangler", s3_custody.WranglerR2Backend(bucket=wrangler_bucket)))
        if b2_s3:
            backends.append(("backblaze_b2", s3_custody.S3CompatibleBackend.from_env("b2")))

        if not backends:
            print("offbox: not configured (local manifest only, hash",
                  manifest["manifest_hash"][:16] + "…)")
            return 0

        if not encrypt_key:
            print("offbox: refused — set ESTCHECK_BACKUP_KEY (64-hex AES-256-GCM key) "
                  "before uploading production ledger backups off-box", file=sys.stderr)
            return 2

        exit_code = 0
        for label, backend in backends:
            try:
                res = custody.write_set(
                    ledger,
                    backend,
                    encrypt_with=encrypt_key,
                    notes=f"automated sync_backup upload ({label})",
                )
                print(json.dumps({"offbox": label, "ok": bool(res.get("manifest_hash")),
                                  "set_id": res.get("set_id"),
                                  "manifest_hash": res.get("manifest_hash"),
                                  "encrypted": bool(res.get("encrypted"))}))
            except Exception as exc:
                print(json.dumps({"offbox": label, "ok": False,
                                  "error": f"{type(exc).__name__}: {exc}"}), file=sys.stderr)
                exit_code = 1
        return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
