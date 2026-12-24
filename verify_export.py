#!/usr/bin/env python3
"""Independent verification of an EstCheck evidence export.

This file imports nothing from EstCheck. It exists so a reviewer can establish
what an export does and does not prove without running, trusting, or importing
the issuer's code. It recomputes the chain, re-derives every hash from the
record fields, verifies signatures under a key the reviewer supplies, and
checks anchor statements against the records actually present.

Usage:
    python3 verify_export.py export.json --public-key collector_public_key.pem
    python3 verify_export.py export.json --public-key key.pem --published-heads anchors/repo/heads

Exit codes: 0 verified, 1 verification failed, 2 bad input, 3 missing trust material.
"""

import argparse
import hashlib
import json
import sys
from pathlib import Path

try:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
except ImportError:
    print(json.dumps({"ok": False, "status": "missing_dependency",
                      "error": "the cryptography package is required"}))
    sys.exit(3)

UNHASHED_RECORD_FIELDS = ("record_hash", "signature", "key_id", "signature_scheme")
ARTIFACT_OBSERVATION = "observation"
ARTIFACT_ANCHOR = "anchor"


def canonical_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def strict_loads(text: str):
    def no_duplicates(pairs):
        seen = set()
        for key, _ in pairs:
            if key in seen:
                raise ValueError(f"duplicate JSON key: {key!r}")
            seen.add(key)
        return dict(pairs)

    return json.loads(text, object_pairs_hook=no_duplicates)


def signing_digest(artifact: str, version: int, digest_hex: str) -> str:
    if version == 1:
        return digest_hex
    return sha256_hex(f"estcheck:{artifact}:v{version}:{digest_hex}")


def load_public_key(path: Path):
    try:
        key = serialization.load_pem_public_key(path.read_bytes())
    except (ValueError, TypeError, OSError):
        return None
    return key if isinstance(key, Ed25519PublicKey) else None


def load_keys(paths):
    keys = {}
    for path in paths:
        key = load_public_key(Path(path))
        if key is None:
            continue
        pem = key.public_bytes(serialization.Encoding.PEM,
                               serialization.PublicFormat.SubjectPublicKeyInfo).decode()
        keys[sha256_hex(pem)[:16]] = key
    return keys


def verify_signature(key, artifact, digest_hex, signature_hex, version) -> bool:
    if key is None or not signature_hex:
        return False
    try:
        key.verify(bytes.fromhex(signature_hex),
                   bytes.fromhex(signing_digest(artifact, int(version), digest_hex)))
        return True
    except Exception:
        return False


def record_body(row: dict) -> dict:
    body = {key: value for key, value in row.items() if key not in UNHASHED_RECORD_FIELDS}
    if isinstance(body.get("payload"), str):
        body["payload"] = strict_loads(body["payload"])
    if isinstance(body.get("negative_evidence"), str) and body["negative_evidence"]:
        body["negative_evidence"] = strict_loads(body["negative_evidence"])
    return body


def verify(export: dict, keys: dict, published_heads: list) -> dict:
    problems = []
    observations = export.get("observations")
    if not isinstance(observations, list):
        return {"ok": False, "status": "invalid_input", "reason": "observations is not a list"}

    previous = "0" * 64
    authenticated = 0
    positions = {}
    unsigned_positions = []
    for index, row in enumerate(observations, start=1):
        try:
            body = record_body(row)
        except ValueError as exc:
            problems.append(f"record {index} is not unambiguous JSON: {exc}")
            break
        expected = sha256_hex(body["prev_hash"] + canonical_json(body))
        if row.get("prev_hash") != previous or row.get("record_hash") != expected:
            problems.append(f"record {index} hash or linkage does not recompute")
            break
        previous = row["record_hash"]
        positions[row["record_hash"]] = index
        key = keys.get(row.get("key_id") or "")
        if verify_signature(key, ARTIFACT_OBSERVATION, row["record_hash"],
                            row.get("signature"), row.get("signature_scheme") or 1):
            authenticated += 1
        else:
            unsigned_positions.append(index)

    genesis = observations[0]["record_hash"] if observations else "0" * 64
    ledger_id = sha256_hex("estcheck:ledger:v1:" + genesis)
    if export.get("ledger_id") not in (None, ledger_id):
        problems.append("export ledger_id does not match its genesis record")

    anchor_report = []
    for row in export.get("anchors") or []:
        entry = {"chain_head": row.get("chain_head"), "head_hash": row.get("head_hash"),
                 "anchored_at": row.get("anchored_at")}
        version = int(row.get("format_version") or 1)
        statement = row.get("statement")
        if version >= 2 and statement:
            digest = sha256_hex(statement)
            try:
                claims = strict_loads(statement)
            except ValueError as exc:
                problems.append(f"anchor statement is not unambiguous JSON: {exc}")
                anchor_report.append({**entry, "ok": False})
                continue
            for field in ("chain_head", "head_hash", "anchored_at", "ledger_id"):
                if str(claims.get(field)) != str(row.get(field) if field != "ledger_id" else ledger_id):
                    problems.append(f"anchor column {field!r} disagrees with its signed statement")
            entry.update(authenticated_fields=["ledger_id", "chain_head", "head_hash", "anchored_at"])
            head = claims.get("head_hash")
        else:
            digest = row.get("head_hash")
            head = row.get("head_hash")
            entry.update(authenticated_fields=["head_hash"],
                         note="version 1 anchor: position and time are not authenticated")
        key = keys.get(row.get("key_id") or "")
        entry["signature_valid"] = verify_signature(key, ARTIFACT_ANCHOR, digest,
                                                    row.get("signature"), version)
        if not entry["signature_valid"]:
            problems.append("anchor signature does not verify under the supplied key")
        if head not in positions:
            problems.append("an anchored head is not present in this export (truncation)")
            entry["head_present"] = False
        else:
            entry["head_present"] = True
            entry["discovered_position"] = positions[head]
        anchor_report.append(entry)

    rollback = None
    if published_heads:
        best = max((int(h.get("chain_head") or 0) for h in published_heads), default=0)
        rollback = len(observations) < best
        if rollback:
            problems.append(f"export holds {len(observations)} records but {best} were published")

    ok = not problems and bool(observations) and bool(keys) and authenticated == len(observations)
    return {
        "ok": ok,
        "status": "ok" if ok else "integrity_failure" if problems else "authentication_failure",
        "ledger_id": ledger_id,
        "record_count": len(observations),
        "head_hash": previous,
        "records_authenticated": authenticated,
        "fully_authenticated": bool(observations) and authenticated == len(observations),
        "unauthenticated_positions": unsigned_positions[:20],
        "anchors": anchor_report,
        "published_rollback_detected": rollback,
        "problems": problems,
        "established": (["the exported records form an unbroken chain",
                         "each authenticated record was signed by a key you supplied",
                         "each verified anchor statement covers the position it claims"]
                        if ok else []),
        "not_established": [
            "that any source told the truth",
            "that no records were omitted outside this export",
            "that the signer acted honestly",
            "rollback resistance, unless you supplied a published head from outside this export",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify an EstCheck evidence export independently")
    parser.add_argument("export")
    parser.add_argument("--public-key", action="append", required=True,
                        help="trusted Ed25519 public key PEM; repeat for rotated keys")
    parser.add_argument("--published-heads", help="directory of previously published head JSON files")
    args = parser.parse_args()

    try:
        export = strict_loads(Path(args.export).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "status": "invalid_input", "error": str(exc)}, indent=2))
        return 2

    keys = load_keys(args.public_key)
    if not keys:
        print(json.dumps({"ok": False, "status": "missing_trust_material",
                          "error": "no usable Ed25519 public key was supplied"}, indent=2))
        return 3

    heads = []
    if args.published_heads:
        for path in sorted(Path(args.published_heads).glob("*.json")):
            try:
                heads.append(strict_loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue

    result = verify(export, keys, heads)
    result["verification_mode"] = "externally_anchored"
    result["trust_anchor"] = sorted(keys)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
