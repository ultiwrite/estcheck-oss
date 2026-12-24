"""Independent verification of an evidence export.

The trust anchor is supplied by the verifier, never by the artifact. An export
that carries its own public keys is structurally checkable, but that establishes
only internal consistency: it cannot establish who issued the records, because
the artifact chose its own issuer.
"""

import json
from pathlib import Path

from . import trust
from .ledger import anchor_claims, anchor_statement, canonical_json, sha256_hex, strict_loads
from .trust import SIGNATURE_V1, SIGNATURE_V2


def export_ledger(ledger, out_path: Path) -> dict:
    obs = ledger.conn.execute(
        "SELECT id, observed_at, domain, source, fetch_method, http_status, payload,"
        " evidence_quality, provenance_class, negative_evidence, schema_version,"
        " prev_hash, record_hash, signature, key_id, signature_scheme"
        " FROM observations ORDER BY rowid ASC").fetchall()
    anchors = ledger.anchors()
    keys = {}
    for key_id, pub in ledger.keys.keyring().items():
        from cryptography.hazmat.primitives import serialization
        keys[key_id] = pub.public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        ).decode()
    export = {
        "format": "estcheck-evidence-export",
        "format_version": 2,
        "ledger_id": ledger.ledger_id(),
        "exported_at": ledger.get_meta("exported_at") or None,
        "record_count": len(obs),
        "head_hash": obs[-1]["record_hash"] if obs else "0" * 64,
        "observations": [dict(r) for r in obs],
        "anchors": anchors,
        "public_keys": keys,
        "note": ("public_keys are provided for structural checking only; a verifier "
                 "establishes issuer authenticity only by supplying its own trust anchor"),
    }
    Path(out_path).write_text(json.dumps(export, indent=2, ensure_ascii=False))
    return export


def _pub_from_pem(pem: str):
    from cryptography.hazmat.primitives import serialization
    try:
        return serialization.load_pem_public_key(pem.encode())
    except Exception:
        return None


def verify_export(export: dict, external_pubs: dict | None = None,
                  published_anchors: list | None = None,
                  allow_structural_only: bool = False) -> dict:
    """Verify an export and name the trust mode the result rests on.

    `ok` is true only when the caller supplied the trust anchor. Structural-only
    verification is available but never reports `ok`, because it cannot establish
    who issued the artifact.
    """
    obs = export.get("observations", [])
    if not isinstance(obs, list):
        return {"ok": False, "status": trust.STATUS_INVALID_INPUT,
                "reason": "export malformed: observations not a list",
                "verification_mode": trust.MODE_STRUCTURAL}
    embedded_ids = set()
    for key_id, pem in (export.get("public_keys") or {}).items():
        if isinstance(pem, str) and _pub_from_pem(pem) is not None:
            embedded_ids.add(key_id)
    supplied = {}
    for key_id, pem in (external_pubs or {}).items():
        pub = _pub_from_pem(pem) if isinstance(pem, str) else None
        if pub is not None:
            supplied[key_id] = pub
    mode = trust.MODE_EXTERNAL if supplied else (
        trust.MODE_STRUCTURAL if allow_structural_only else trust.MODE_UNKNOWN_ISSUER)
    embedded = {key_id: _pub_from_pem(pem) for key_id, pem in (export.get("public_keys") or {}).items()
                if isinstance(pem, str)}
    embedded = {key_id: pub for key_id, pub in embedded.items() if pub is not None}
    if supplied:
        pubs = dict(supplied)
        ignored = sorted(set(embedded) - set(supplied))
    else:
        pubs = dict(embedded)
        ignored = []
    prev = "0" * 64
    checked = 0
    sig_ok = sig_bad = sig_missing = sig_unknown_key = 0
    verified_with_trust_anchor = 0
    invalid_positions = []
    for r in obs:
        try:
            payload = strict_loads(r["payload"]) if isinstance(r.get("payload"), str) else r.get("payload")
            neg = strict_loads(r["negative_evidence"]) if r.get("negative_evidence") else None
        except (json.JSONDecodeError, TypeError, ValueError):
            return {"ok": False, "status": trust.STATUS_INTEGRITY_FAILURE, "checked": checked,
                    "failed_at": r.get("id"), "verification_mode": mode,
                    "reason": "malformed or ambiguous record payload (incl. duplicate keys)"}
        try:
            record = {
                "id": r["id"], "observed_at": r["observed_at"], "domain": r["domain"], "source": r["source"],
                "fetch_method": r["fetch_method"], "http_status": r["http_status"],
                "payload": payload,
                "evidence_quality": r["evidence_quality"], "provenance_class": r["provenance_class"],
                "negative_evidence": neg,
                "schema_version": r["schema_version"], "prev_hash": r["prev_hash"],
            }
        except (KeyError, TypeError):
            return {"ok": False, "status": trust.STATUS_INTEGRITY_FAILURE, "checked": checked,
                    "failed_at": r.get("id"), "verification_mode": mode,
                    "reason": "record missing required fields"}
        if r["prev_hash"] != prev or sha256_hex(r["prev_hash"] + canonical_json(record)) != r["record_hash"]:
            return {"ok": False, "status": trust.STATUS_INTEGRITY_FAILURE, "checked": checked,
                    "failed_at": r["id"], "verification_mode": mode,
                    "reason": "hash mismatch or broken linkage"}
        prev = r["record_hash"]
        checked += 1
        signature = r.get("signature", "")
        key_id = r.get("key_id", "")
        version = int(r.get("signature_scheme") or SIGNATURE_V1)
        if signature:
            pub = pubs.get(key_id)
            if pub is None:
                sig_unknown_key += 1
                invalid_positions.append(checked)
            elif trust.verify_artifact(pub, trust.ARTIFACT_OBSERVATION, r["record_hash"], signature, version):
                sig_ok += 1
                if key_id in supplied:
                    verified_with_trust_anchor += 1
            else:
                sig_bad += 1
                invalid_positions.append(checked)
        else:
            sig_missing += 1
    anchors = export.get("anchors", [])
    anchor_checks = []
    last_count = 0
    for anchor in sorted(anchors, key=lambda x: x["chain_head"]):
        claims = anchor_claims(anchor)
        count = int(anchor["chain_head"])
        entry = {"date": (anchor.get("anchored_at") or "")[:10], "format_version": claims.get("format_version"),
                 "authenticated_fields": (["ledger_id", "chain_head", "head_hash", "anchored_at"]
                                          if claims.get("authenticated") else ["head_hash"])}
        if count > checked:
            entry.update(ok=False, reason="anchor exceeds record count (truncation)")
            anchor_checks.append(entry)
            continue
        if count <= last_count and count != int(anchors[0]["chain_head"]):
            entry.update(ok=False, reason="anchor rollback")
            anchor_checks.append(entry)
            continue
        last_count = count
        actual_head = obs[count - 1]["record_hash"] if count > 0 else "0" * 64
        head_ok = actual_head == claims.get("head_hash")
        pub = pubs.get(anchor.get("key_id", ""))
        version = SIGNATURE_V2 if int(anchor.get("format_version") or 1) >= 2 else SIGNATURE_V1
        signature_ok = bool(pub) and trust.verify_artifact(
            pub, trust.ARTIFACT_ANCHOR, anchor_statement(anchor), anchor.get("signature") or "", version)
        entry.update(ok=head_ok and signature_ok, head_matches=head_ok,
                     signature_ok=signature_ok,
                     signature_verified_with_trust_anchor=(anchor.get("key_id") in supplied))
        anchor_checks.append(entry)
    anchors_ok = all(entry["ok"] for entry in anchor_checks) if anchor_checks else None
    rollback = None
    if published_anchors:
        pub_max = max(int(a.get("chain_head", a.get("chain_head_records", 0))) for a in published_anchors)
        exp_max = max((int(a["chain_head"]) for a in anchors), default=0)
        rollback = pub_max > exp_max
        if rollback:
            anchors_ok = False
    unsigned_tail = bool(obs) and not obs[-1].get("signature")
    properties = {
        "structure_valid": True,
        "hash_chain_valid": True,
        "record_signatures_valid": sig_bad == 0 and sig_unknown_key == 0,
        "unsigned_tail": unsigned_tail,
        "anchors_valid": anchors_ok,
        "issuer_authenticated": (mode == trust.MODE_EXTERNAL and checked > 0
                                 and verified_with_trust_anchor == checked),
        "trust_anchor_external": bool(supplied),
        "embedded_keys_ignored": ignored,
        "rollback_detected": rollback,
    }
    problems = []
    if sig_bad:
        problems.append(f"{sig_bad} record signature(s) do not verify")
    if sig_unknown_key:
        problems.append(f"{sig_unknown_key} record signature(s) use keys the verifier does not hold")
    if unsigned_tail:
        problems.append("the newest record is unsigned")
    if anchors_ok is False:
        problems.append("anchor verification failed")
    if rollback:
        problems.append("the published anchors are ahead of this export")
    ok = (mode == trust.MODE_EXTERNAL and not problems
          and verified_with_trust_anchor == checked and checked > 0)
    limitations = []
    if not supplied:
        limitations.append("no external trust anchor was supplied: this result establishes internal "
                           "consistency only and cannot establish who issued the records")
    if ignored:
        limitations.append("the export carries keys the verifier did not supply; they were ignored: "
                           + ", ".join(ignored))
    elif embedded_ids and not supplied:
        limitations.append("the export carries its own public keys; structural checks use them, "
                           "which establishes consistency but not issuer authenticity")
    limitations.append("anchor publication is local unless an independently published head is supplied")
    return {
        "ok": ok,
        "status": (trust.STATUS_OK if ok else
                   (trust.STATUS_MISSING_TRUST if not supplied else trust.STATUS_INTEGRITY_FAILURE)),
        "verification_mode": mode,
        "structural_only": mode != trust.MODE_EXTERNAL,
        "trust_anchor_supplied": bool(supplied),
        "properties": properties,
        "record_count": checked,
        "head_hash": prev,
        "ledger_id": export.get("ledger_id"),
        "signatures_ok": sig_ok,
        "signatures_bad": sig_bad,
        "signatures_missing": sig_missing,
        "signatures_unknown_key": sig_unknown_key,
        "signatures_verified_with_trust_anchor": verified_with_trust_anchor,
        "invalid_positions": invalid_positions[:20],
        "anchors_checked": len(anchor_checks),
        "anchors_ok": anchors_ok,
        "anchor_details": anchor_checks,
        "anchor_rollback_detected": rollback,
        "reason": "; ".join(problems) if problems else None,
        "limitations": limitations,
        "verified_with": ("clean-room: export plus externally supplied trust anchor"
                          if supplied else "clean-room: structural consistency only"),
    }
