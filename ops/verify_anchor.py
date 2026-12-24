#!/usr/bin/env python3
"""Independent verification of a published EstCheck commitment.

This file imports nothing from EstCheck, for the same reason verify_export.py
does not: a reviewer should be able to check an anchor without running or
trusting the operator's code.

It answers four separate questions and never blends them:

1. Authorship. Did the key the reviewer supplies sign this exact commitment?
2. Time. Did an independent timestamp authority observe these exact bytes
   before `gen_time`? Established only if the reviewer's own trust store
   accepts the authority's certificate chain.
3. Alteration. Does a supplied ledger export still hash to the commitment?
4. Rollback. Is this commitment earlier than, and linked to, a later one the
   reviewer already knows about?

Usage:
    python3 ops/verify_anchor.py docs/anchors/heads/2026-12-13-ab12cd34ef56.json \\
        --token docs/anchors/heads/2026-12-13-ab12cd34ef56.json.tsr \\
        --public-key docs/anchors/public_key.txt

    # add an export to check alteration, and later commitments to walk the chain
    python3 ops/verify_anchor.py <commitment> --token <token> --public-key <pem> \\
        --export evidence-export.json \\
        --later <next-commitment.json> --later <commitment-after-that.json>

Exit codes: 0 verified, 1 verification failed, 2 bad input, 3 missing trust material,
4 external timestamp unproven, 5 a supplied continuity check could not be established
(neither confirmed nor contradicted by the material provided).
"""
import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

try:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
except ImportError:
    print(json.dumps({"ok": False, "status": "missing_dependency",
                      "error": "the cryptography package is required"}))
    sys.exit(3)

COMMITMENT_FORMAT = "estcheck-anchor-commitment"
UNSIGNED_FIELDS = ("commitment_signature", "commitment_key_id", "commitment_signature_version")
ARTIFACT_ANCHOR = "anchor"
ARTIFACT_ANCHOR_COMMITMENT = "anchor-commitment"
CA_CANDIDATES = ("/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt",
                 "/etc/ssl/cert.pem", "/usr/local/etc/openssl/cert.pem")


def canonical_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(text) -> str:
    data = text.encode("utf-8") if isinstance(text, str) else text
    return hashlib.sha256(data).hexdigest()


def signing_digest(artifact: str, digest_hex: str) -> bytes:
    return bytes.fromhex(sha256_hex(f"estcheck:{artifact}:v2:{digest_hex}"))


def verify_signature(pub, artifact: str, digest_hex: str, signature_hex: str) -> bool:
    if not signature_hex:
        return False
    try:
        pub.verify(bytes.fromhex(signature_hex), signing_digest(artifact, digest_hex))
        return True
    except Exception:
        return False


def check_authorship(commitment: dict, pub, key_id: str | None) -> dict:
    body = {k: v for k, v in commitment.items() if k not in UNSIGNED_FIELDS}
    body_digest = sha256_hex(canonical_json(body))
    statement_ok = sha256_hex(commitment.get("statement") or "") == commitment.get("statement_hash")
    result = {
        "format_valid": commitment.get("format") == COMMITMENT_FORMAT,
        "statement_hash_valid": statement_ok,
        "body_signature_valid": verify_signature(
            pub, ARTIFACT_ANCHOR_COMMITMENT, body_digest, commitment.get("commitment_signature", "")),
        "anchor_signature_valid": verify_signature(
            pub, ARTIFACT_ANCHOR, commitment.get("statement_hash", ""),
            commitment.get("anchor_signature", "")),
        "declared_key_id": key_id,
        "signing_key_id": commitment.get("commitment_key_id"),
    }
    result["ok"] = all(result[k] for k in ("format_valid", "statement_hash_valid",
                                          "body_signature_valid", "anchor_signature_valid"))
    return result


def check_timestamp(commitment_path: Path, token_path: Path, cafile: str | None) -> dict:
    if shutil.which("openssl") is None:
        return {"ok": False, "status": "verifier_unavailable",
                "reason": "openssl is required to verify an RFC 3161 token"}
    trust_store = cafile or next((c for c in CA_CANDIDATES if Path(c).exists()), None)
    if trust_store is None:
        return {"ok": False, "status": "trust_store_unavailable",
                "reason": "supply --cafile with a bundle you trust"}
    if not token_path.exists():
        return {"ok": False, "status": "token_missing", "reason": f"no token at {token_path}"}
    with tempfile.TemporaryDirectory():
        verified = subprocess.run(["openssl", "ts", "-verify", "-in", str(token_path),
                                   "-data", str(commitment_path), "-CAfile", trust_store],
                                  capture_output=True, text=True)
        reply = subprocess.run(["openssl", "ts", "-reply", "-in", str(token_path), "-text"],
                               capture_output=True, text=True)
    gen_time = None
    serial = None
    for line in reply.stdout.splitlines():
        stripped = line.strip()
        if stripped.startswith("Time stamp:") and gen_time is None:
            gen_time = stripped.split(":", 1)[1].strip()
        if stripped.startswith("Serial number:") and serial is None:
            serial = stripped.split(":", 1)[1].strip()
    ok = verified.returncode == 0 and "Verification: OK" in (verified.stdout + verified.stderr)
    return {
        "ok": ok,
        "status": "verified" if ok else "verification_failed",
        "gen_time_utc": gen_time,
        "serial": serial,
        "trust_store": trust_store,
        "token_sha256": sha256_hex(token_path.read_bytes()),
        "detail": (verified.stdout + verified.stderr).strip()[:300],
    }


def check_alteration(commitment: dict, export_path: Path | None) -> dict:
    if export_path is None:
        return {"checked": False, "reason": "no export supplied"}
    if not export_path.exists():
        return {"checked": True, "ok": False, "reason": f"no export at {export_path}"}
    actual = sha256_hex(export_path.read_bytes())
    stated = commitment.get("export_sha256")
    if stated is None:
        return {"checked": True, "ok": False,
                "reason": "this commitment does not bind an export digest"}
    return {"checked": True, "ok": actual == stated, "export_sha256": actual,
            "commitment_export_sha256": stated,
            "reason": None if actual == stated else "the export is not the file this commitment covers"}


def check_rollback(commitment: dict, later_paths: list[Path]) -> dict:
    """Follow the published commitment chain forward from this commitment.

    Three different situations must not be reported the same way:

        a supplied commitment contradicts this one (the head moved backwards, or
        two different head hashes claim one chain position) -- a demonstrated
        failure;

        no supplied commitment links to this one -- the verifier holds no proof of
        continuity, which is an absence of evidence rather than evidence of
        tampering;

        a linked commitment continues forward -- continuity established across the
        steps actually supplied.
    """
    if not later_paths:
        return {"checked": False, "reason": "no later commitment supplied"}
    loaded = []
    for path in later_paths:
        if not path.exists():
            return {"checked": True, "ok": False, "reason": f"no commitment at {path}"}
        try:
            loaded.append((path, json.loads(path.read_text())))
        except ValueError:
            return {"checked": True, "ok": False,
                    "reason": f"not valid JSON: {path}"}

    earlier_head = int(commitment.get("chain_head") or 0)
    earlier_ledger = commitment.get("ledger_id")
    first_key = commitment.get("commitment_key_id") or commitment.get("anchor_key_id")
    result = {"checked": True, "earlier_chain_head": earlier_head,
              "earlier_ledger_id": earlier_ledger,
              "supplied": len(loaded), "later_links_to_earlier": False,
              "linked_steps": 0, "ledger_identity_changed": False,
              "signing_identity_changed": False,
              "signing_key_ids": [first_key] if first_key else []}

    current = commitment
    used = []
    remaining = list(loaded)
    while True:
        nexts = [(path, body) for path, body in remaining
                 if body.get("previous_anchor_hash") == current.get("statement_hash")]
        if not nexts:
            break
        path, body = nexts[0]
        next_head = int(body.get("chain_head") or 0)
        current_head = int(current.get("chain_head") or 0)
        ledger_id = body.get("ledger_id")
        if earlier_ledger and ledger_id and ledger_id != earlier_ledger:
            return {**result, "ok": False, "linked_steps": len(used),
                    "later_chain_head": next_head, "ledger_identity_changed": True,
                    "reached_ledger_id": ledger_id,
                    "reason": ("a commitment that links to this one names a different ledger "
                               "identity, so it continues another ledger rather than this one")}
        key_id = body.get("commitment_key_id") or body.get("anchor_key_id")
        if key_id and key_id not in result["signing_key_ids"]:
            if result["signing_key_ids"]:
                result["signing_identity_changed"] = True
            result["signing_key_ids"].append(key_id)
        if next_head < current_head:
            return {**result, "ok": False, "linked_steps": len(used) + 1,
                    "later_chain_head": next_head,
                    "reason": "a linked commitment moves the ledger backwards"}
        if next_head == current_head and body.get("head_hash") != current.get("head_hash"):
            return {**result, "ok": False, "linked_steps": len(used) + 1,
                    "later_chain_head": next_head,
                    "reason": ("two different head hashes claim the same chain position "
                               "(fork)")}
        remaining.remove((path, body))
        used.append(path.stem)
        current = body
        result["later_chain_head"] = next_head

    if used:
        return {**result, "ok": True, "later_links_to_earlier": True,
                "linked_steps": len(used), "linked_through": used,
                "reached_head_hash": current.get("head_hash"),
                "reached_ledger_id": current.get("ledger_id"),
                "reason": None}

    highest = max(int(body.get("chain_head") or 0) for _, body in loaded)
    if highest < earlier_head:
        return {**result, "ok": False, "later_chain_head": highest,
                "reason": "every supplied commitment is behind this one"}
    return {**result, "ok": None, "later_chain_head": highest,
            "reason": ("none of the supplied commitments links to this one; supply the "
                       "commitment published immediately after it, or accept that "
                       "continuity from this point is not established by the material held")}


def continuity_status(result: dict) -> str:
    """One machine-readable word for the outcome, so a gap is not read as a pass.

    The three established states are deliberately not ordered by suspicion: an
    unlinked commitment means the material held proves nothing either way, while a
    demonstrated rollback or fork means the material contradicts the claim.
    """
    if not result.get("checked"):
        return "not_checked"
    if result.get("ok") is True:
        return "continuity_established"
    if result.get("ok") is False:
        return "different_ledger_identity" if result.get("ledger_identity_changed") \
            else "demonstrated_rollback_or_fork"
    return "continuity_not_established"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("commitment", help="published commitment JSON")
    parser.add_argument("--token", help="RFC 3161 token published beside the commitment")
    parser.add_argument("--public-key", help="Ed25519 public key PEM the reviewer trusts")
    parser.add_argument("--cafile", help="CA bundle the reviewer trusts for the timestamp authority")
    parser.add_argument("--export", help="ledger export the commitment should bind")
    parser.add_argument("--later", action="append",
                        help="a commitment published after this one; repeat to supply a chain")
    args = parser.parse_args()

    path = Path(args.commitment)
    if not path.exists():
        print(json.dumps({"ok": False, "status": "bad_input",
                          "error": f"no commitment at {path}"}))
        return 2
    try:
        commitment = json.loads(path.read_text())
    except ValueError:
        print(json.dumps({"ok": False, "status": "bad_input",
                          "error": "commitment is not valid JSON"}))
        return 2

    report = {"commitment": str(path), "commitment_sha256": sha256_hex(path.read_bytes()),
              "ledger_id": commitment.get("ledger_id"),
              "chain_head": commitment.get("chain_head"),
              "head_hash": commitment.get("head_hash"),
              "observation_count": commitment.get("observation_count"),
              "first_observed_at": commitment.get("first_observed_at")}

    if args.public_key:
        pem = Path(args.public_key).read_text()
        try:
            pub = serialization.load_pem_public_key(pem.encode())
        except Exception as exc:
            print(json.dumps({"ok": False, "status": "bad_input",
                              "error": f"public key unreadable: {type(exc).__name__}"}))
            return 2
        if not isinstance(pub, Ed25519PublicKey):
            print(json.dumps({"ok": False, "status": "bad_input",
                              "error": "public key is not Ed25519 as required"}))
            return 2
        report["authorship"] = check_authorship(commitment, pub, sha256_hex(pem)[:16])
    else:
        report["authorship"] = {"ok": False, "reason": "no public key supplied; authorship unchecked"}

    report["timestamp"] = (check_timestamp(path, Path(args.token), args.cafile)
                           if args.token else
                           {"ok": False, "status": "not_supplied",
                            "reason": "no token supplied; external timestamp unproven"})
    report["alteration"] = check_alteration(commitment, Path(args.export) if args.export else None)
    report["rollback"] = check_rollback(commitment, [Path(item) for item in args.later or []])
    report["rollback"]["status"] = continuity_status(report["rollback"])

    report["establishes"] = [
        "the supplied key signed this exact commitment" if report["authorship"].get("ok") else None,
        "an independent authority observed these bytes before gen_time"
        if report["timestamp"].get("ok") else None,
        "the supplied export is the file this commitment covers"
        if report["alteration"].get("ok") else None,
        "the ledger continued forward from this commitment without rebuilding history"
        if report["rollback"].get("ok") else None,
    ]
    report["establishes_note"] = "nulls are properties this check did not establish"
    report["does_not_establish"] = [
        "that any observation in the ledger is factually accurate",
        "that the operator published every commitment it produced (a gap is a gap)",
    ]
    report["ok"] = bool(report["authorship"].get("ok") and report["timestamp"].get("ok"))

    clean = {k: v for k, v in report.items() if k != "establishes"}
    clean["establishes"] = [item for item in report["establishes"] if item]
    print(json.dumps(clean, indent=2))

    if not report["authorship"].get("ok"):
        reason = report["authorship"].get("reason")
        if reason and "no public key" in reason:
            return 3
        return 1
    if not report["timestamp"].get("ok"):
        return 4
    if report["alteration"].get("checked") and not report["alteration"].get("ok"):
        return 1
    if report["rollback"].get("checked") and report["rollback"].get("ok") is False:
        return 1
    if report["rollback"].get("checked") and report["rollback"].get("ok") is None:
        return 5
    return 0


if __name__ == "__main__":
    sys.exit(main())
