"""Buyer-side case control: bind a signed receipt and record review ownership.

The EstCheck finding (verdict, outcome) stays in the signed receipt. This
module records only the buyer's side of the control: which receipt is attached
to the case, who owns the exception, and the final disposition. Events are
append-only, hash-chained and signed; corrections are new events, never edits.
"""

import json
import re
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from . import trust, verdicts
from .ledger import SigningKeys, canonical_json, sha256_hex, strict_loads, utcnow
from .receipt import render_markdown, verify_receipt
from .trust import SIGNATURE_V1, SIGNATURE_V2

POLICY = {
    "policy_version": "buyer-control.v3",
    "max_receipt_age_hours": 24,
    "max_decision_skew_seconds": 300,
    "actions": ("attach", "escalate", "disposition"),
}

_CASE_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
_ACCEPTING = frozenset({"accepted", "approved"})
_GAP_STATUSES = frozenset({"UNAVAILABLE", "STALE", "ARCHIVED", "EXAMPLE"})
_EVENT_FIELDS = (
    "id", "case_ref", "action", "receipt_id", "receipt_hash", "actor", "owner", "reason",
    "disposition", "decided_at", "event_at", "policy_version", "prev_hash",
)


def _validate_case_ref(case_ref):
    if not isinstance(case_ref, str) or not _CASE_REF.fullmatch(case_ref):
        raise ValueError("case reference must be an opaque ID of up to 128 characters")
    return case_ref


def _validate_actor(actor):
    if not isinstance(actor, str) or not 1 <= len(actor) <= 128 or not actor.isprintable():
        raise ValueError("actor must be a printable name of up to 128 characters")
    return actor.strip()


def events(ledger, case_ref=None) -> list[dict]:
    q = "SELECT * FROM case_events"
    args = []
    if case_ref is not None:
        q += " WHERE case_ref=?"
        args.append(case_ref)
    q += " ORDER BY rowid ASC"
    return [dict(r) for r in ledger.conn.execute(q, args).fetchall()]


def _last_event(ledger) -> dict | None:
    row = ledger.conn.execute("SELECT * FROM case_events ORDER BY rowid DESC LIMIT 1").fetchone()
    return dict(row) if row else None


def _stored_receipt(ledger, receipt_id: str) -> dict:
    row = ledger.conn.execute("SELECT * FROM receipts WHERE id=?", (receipt_id,)).fetchone()
    if row is None:
        raise ValueError("unknown receipt id")
    return dict(row)


def _accepting(disposition) -> bool:
    return isinstance(disposition, str) and disposition.strip().casefold() in _ACCEPTING


def _not_established(payload: dict) -> list:
    limits = (payload.get("case_review") or {}).get("verification_limits") or {}
    named = [name for name, status in limits.items() if status == "NOT VERIFIED"]
    for element in payload.get("elements") or []:
        if isinstance(element, dict) and element.get("status") == "NOT VERIFIED":
            name = element.get("element")
            if name and name not in named:
                named.append(name)
    return named


def _source_gaps(payload: dict) -> list:
    sources = (payload.get("evidence") or {}).get("sources") or {}
    gaps = []
    for name, item in sources.items():
        if not isinstance(item, dict):
            continue
        if item.get("status") in _GAP_STATUSES:
            gaps.append(f"{name} {item['status']}")
        elif item.get("availability") == "unavailable":
            gaps.append(f"{name} UNAVAILABLE")
        elif item.get("observation_outcome") in ("source_unavailable", "circuit_open",
                                                 "rate_limited", "not_attempted", "retired"):
            gaps.append(f"{name} {str(item['observation_outcome']).upper()}")
    return gaps


def _site_gap(payload: dict) -> str | None:
    site = ((payload.get("evidence") or {}).get("sources") or {}).get("site")
    if not isinstance(site, dict):
        return None
    if site.get("status") in _GAP_STATUSES:
        return f"site {site['status']}"
    if site.get("availability") == "unavailable":
        return "site UNAVAILABLE"
    return None


def _acceptance_block(payload: dict, expired: bool) -> str | None:
    verdict = payload.get("verdict")
    if not verdicts.is_known(verdict):
        return "an unrecognised verdict cannot be recorded as an accepted result"
    if verdicts.is_abstention(verdict):
        return "an evidence gap cannot be recorded as an accepted result"
    if _site_gap(payload):
        return "a source gap cannot be recorded as an accepted result"
    if expired:
        return "an expired receipt cannot be recorded as an accepted result"
    return None


def record_event(ledger, case_ref, action, **fields) -> dict:
    # Selecting the current attachment and appending to the global chain are
    # one write transaction, including when separate CLI processes race.
    with ledger.conn:
        ledger.conn.execute("BEGIN IMMEDIATE")
        return _record_event(ledger, case_ref, action, **fields)


def _record_event(ledger, case_ref, action, *, actor, receipt_id=None, owner=None,
                  reason=None, disposition=None, decided_at=None, now=None) -> dict:
    case_ref = _validate_case_ref(case_ref)
    actor = _validate_actor(actor)
    if action not in POLICY["actions"]:
        raise ValueError("unknown case action: " + str(action))
    priors = events(ledger, case_ref)
    attached = [e for e in priors if e["action"] == "attach"]
    if action in ("escalate", "disposition") and not attached:
        raise ValueError("attach a signed receipt to the case before " + action)

    receipt_hash = None
    if action == "attach":
        if not receipt_id:
            raise ValueError("attach requires --receipt-id")
        row = _stored_receipt(ledger, receipt_id)
        payload = strict_loads(row["payload"])
        result = verify_receipt(payload, ledger=ledger)
        if not result.get("ok"):
            raise ValueError("receipt failed verification, refusing to attach: " + str(result.get("reason")))
        case = payload.get("case_review") or {}
        if case.get("case_reference") not in (None, case_ref):
            raise ValueError("receipt is bound to a different case reference")
        receipt_hash = payload["receipt_hash"]
    if action == "escalate" and not (owner and reason):
        raise ValueError("escalate requires --owner and --reason")
    event_at = now or utcnow()
    if action == "disposition":
        if not disposition:
            raise ValueError("disposition requires --disposition")
        if not receipt_id or receipt_id != attached[-1]["receipt_id"]:
            raise ValueError("disposition requires --receipt-id for the current attached receipt")
        current = case_state(ledger, case_ref, now=event_at)
        if not current.get("receipt_ok"):
            raise ValueError("receipt failed verification, refusing to record a disposition")
        if decided_at is not None:
            issued_raw = current["attached_receipt"].get("issued_at")
            try:
                decision_moment = datetime.fromisoformat(str(decided_at)).astimezone(UTC)
                issued_moment = datetime.fromisoformat(str(issued_raw)).astimezone(UTC)
                current_moment = datetime.fromisoformat(str(event_at)).astimezone(UTC)
            except (TypeError, ValueError) as exc:
                raise ValueError("decided_at must be an ISO-8601 timestamp") from exc
            if decision_moment < issued_moment:
                raise ValueError("decided_at cannot predate the receipt the decision relies on")
            if decision_moment > current_moment + timedelta(seconds=POLICY["max_decision_skew_seconds"]):
                raise ValueError("decided_at cannot be in the future")
        receipt_hash = attached[-1]["receipt_hash"]
        if _accepting(disposition):
            payload = strict_loads(_stored_receipt(ledger, receipt_id)["payload"])
            block = _acceptance_block(payload, current["expired"])
            if block:
                raise ValueError(block)
    prev = _last_event(ledger)
    prev_hash = prev["record_hash"] if prev else "0" * 64
    event = {
        "id": uuid.uuid4().hex,
        "case_ref": case_ref,
        "action": action,
        "receipt_id": receipt_id,
        "receipt_hash": receipt_hash,
        "actor": actor,
        "owner": owner,
        "reason": reason,
        "disposition": disposition,
        "decided_at": decided_at,
        "event_at": event_at,
        "policy_version": POLICY["policy_version"],
        "prev_hash": prev_hash,
    }
    record_hash = sha256_hex(prev_hash + canonical_json(event))
    if not (ledger.keys.available and ledger.keys._signing_capable()):
        raise ValueError("case event signing unavailable")
    ledger.keys.ensure_keypair()
    signature = ledger.keys.sign(
        trust.signing_digest(trust.ARTIFACT_CASE_EVENT, SIGNATURE_V2, record_hash))
    key_id = ledger.keys.key_id()
    if not signature or not key_id:
        raise ValueError("case event signing unavailable")
    event.update(record_hash=record_hash, signature=signature, key_id=key_id,
                 signature_version=SIGNATURE_V2)
    ledger.conn.execute(
        "INSERT INTO case_events (id, case_ref, action, receipt_id, receipt_hash, actor, owner,"
        " reason, disposition, decided_at, event_at, policy_version, prev_hash, record_hash,"
        " signature, key_id, signature_version)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        tuple(event[k] for k in ("id", "case_ref", "action", "receipt_id", "receipt_hash", "actor",
                                 "owner", "reason", "disposition", "decided_at", "event_at",
                                 "policy_version", "prev_hash", "record_hash", "signature", "key_id",
                                 "signature_version")),
    )
    return event


def _decision_projection(rows):
    attachment = None
    status = "no_receipt"
    current = None
    history = []
    for event in rows:
        if event["action"] == "attach":
            attachment = event
            current = None
            status = "awaiting_review"
        elif event["action"] == "disposition":
            item = {field: event[field] for field in ("receipt_id", "receipt_hash", "actor", "disposition")}
            item["decided_at"] = event["decided_at"] or event["event_at"]
            item["event_id"] = event["id"]
            if (attachment and item["receipt_id"] and item["receipt_hash"]
                    and all(item[field] == attachment[field] for field in ("receipt_id", "receipt_hash"))):
                status = item["binding"] = "bound"
                current = item
            else:
                status = item["binding"] = "unverified_legacy" if not item["receipt_id"] or not item["receipt_hash"] else "binding_mismatch"
                current = None
            history.append(item)
    return {
        "decision_status": status,
        "decision_history": history,
        "disposition": current["disposition"] if current else None,
        "decided_at": current["decided_at"] if current else None,
        "decision_actor": current["actor"] if current else None,
    }


def case_state(ledger, case_ref, now=None) -> dict:
    case_ref = _validate_case_ref(case_ref)
    evs = events(ledger, case_ref)
    state = {
        "case_ref": case_ref,
        "policy_version": POLICY["policy_version"],
        "attached_receipt": None,
        "expired": False,
        "review_owner": None,
        "escalation_reason": None,
        "disposition": None,
        "decided_at": None,
        "decision_actor": None,
        "finding": None,
        "receipt_ok": False,
        "not_established": [],
        "source_gaps": [],
        "check_accepted": False,
        "event_count": len(evs),
    }
    attach = next((e for e in reversed(evs) if e["action"] == "attach"), None)
    if attach is not None:
        row = ledger.conn.execute(
            "SELECT issued_at, domain, payload FROM receipts WHERE id=?", (attach["receipt_id"],)
        ).fetchone()
        state["attached_receipt"] = {
            "receipt_id": attach["receipt_id"],
            "receipt_hash": attach["receipt_hash"],
            "issued_at": row["issued_at"] if row else None,
            "domain": row["domain"] if row else None,
            "attached_at": attach["event_at"],
            "attached_by": attach["actor"],
        }
        if row and row["issued_at"]:
            moment = datetime.fromisoformat(now or utcnow()).astimezone(UTC)
            issued = datetime.fromisoformat(row["issued_at"]).astimezone(UTC)
            state["expired"] = moment - issued > timedelta(hours=POLICY["max_receipt_age_hours"])
        if row and row["payload"]:
            payload = strict_loads(row["payload"])
            checked = verify_receipt(payload, ledger=ledger)
            state["receipt_ok"] = bool(checked.get("ok")) and payload.get("receipt_hash") == attach["receipt_hash"]
            if state["receipt_ok"]:
                state["finding"] = payload.get("verdict")
                state["not_established"] = _not_established(payload)
                state["source_gaps"] = _source_gaps(payload)
    for e in evs:
        if e["action"] == "escalate":
            state["review_owner"] = e["owner"]
            state["escalation_reason"] = e["reason"]
    if state["review_owner"] and state["finding"] in verdicts.ABSTENTIONS:
        state["recommended_disposition"] = verdicts.DEFAULT_CASE_REVIEW_DISPOSITION
    state.update(_decision_projection(evs))
    verdict_state = verdicts.state_of(state["finding"]) if state["finding"] else verdicts.STATE_UNKNOWN
    accepting = _accepting(state["disposition"])
    allowed, reason = (verdicts.acceptance_allowed(state["finding"], state["disposition"])
                       if state["finding"] else (True, None))
    state["verdict_state"] = verdict_state
    state["receipt_verified"] = bool(state["receipt_ok"])
    state["evidence_sufficient"] = bool(state["receipt_ok"]) and verdict_state in (
        verdicts.STATE_SUFFICIENT_COHERENT, verdicts.STATE_SUFFICIENT_INCOHERENT)
    state["policy_acceptance_allowed"] = bool(
        state["receipt_verified"] and allowed and not state["expired"]
        and not any(gap.startswith("site ") for gap in state["source_gaps"]))
    state["human_accepted"] = bool(accepting and not state["expired"])
    state["check_accepted"] = bool(
        state["policy_acceptance_allowed"] and accepting and not state["expired"])
    if reason and accepting:
        state["acceptance_blocked_reason"] = reason
    return state


def verify_case_events(ledger) -> dict:
    keyring = ledger.keys.keyring()
    prev_hash = "0" * 64
    count = 0
    for e in events(ledger):
        fields = {k: e[k] for k in ("id", "case_ref", "action", "receipt_id", "receipt_hash", "actor",
                                    "owner", "reason", "disposition", "decided_at", "event_at",
                                    "policy_version", "prev_hash")}
        if e["prev_hash"] != prev_hash:
            return {"ok": False, "failed_at": e["id"], "reason": "chain_break"}
        if sha256_hex(prev_hash + canonical_json(fields)) != e["record_hash"]:
            return {"ok": False, "failed_at": e["id"], "reason": "record_hash_mismatch"}
        version = int(e.get("signature_version") or SIGNATURE_V1)
        if not trust.verify_artifact(keyring.get(e["key_id"]), trust.ARTIFACT_CASE_EVENT,
                                     e["record_hash"], e["signature"], version):
            return {"ok": False, "failed_at": e["id"], "reason": "signature_invalid",
                    "status": trust.STATUS_AUTHENTICATION_FAILURE}
        prev_hash = e["record_hash"]
        count += 1
    return {"ok": True, "status": trust.STATUS_OK, "checked": count,
            "policy_version": POLICY["policy_version"]}


def export_case(ledger, case_ref, out_dir: Path) -> dict:
    case_ref = _validate_case_ref(case_ref)
    # Read the case event snapshot once. Receipt envelopes are immutable.
    rows = events(ledger, case_ref)
    attaches = [e for e in rows if e["action"] == "attach"]
    if not attaches:
        raise ValueError("case has no attached receipt to export")
    current = attaches[-1]["receipt_id"]
    envelopes = {
        rid: strict_loads(_stored_receipt(ledger, rid)["payload"])
        for rid in dict.fromkeys(e["receipt_id"] for e in attaches)
    }
    payload = envelopes[current]
    exported = {
        "archive_version": 2, "policy": POLICY, "case_ref": case_ref, "events": rows,
        "prior_receipts": [envelope for rid, envelope in envelopes.items() if rid != current],
    }
    digest = _archive_digest(exported, payload)
    signature = ledger.keys.sign(
        trust.signing_digest(trust.ARTIFACT_CASE_ARCHIVE, SIGNATURE_V2, digest))
    key_id = ledger.keys.key_id()
    if not signature or not key_id:
        raise ValueError("case archive signing unavailable")
    exported["archive_proof"] = {"signature": signature, "key_id": key_id,
                                 "signature_version": SIGNATURE_V2}
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "receipt.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out_dir / "receipt.md").write_text(render_markdown(payload), encoding="utf-8")
    (out_dir / "case-events.json").write_text(
        json.dumps(exported, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out_dir / "policy.json").write_text(json.dumps(POLICY, indent=2) + "\n", encoding="utf-8")
    (out_dir / "collector_public_key.pem").write_text(ledger.keys.public_key_pem(), encoding="utf-8")
    return {"out": str(out_dir), "case_ref": case_ref, "receipt_id": payload["receipt_id"],
            "receipt_hash": payload["receipt_hash"], "events": len(rows), "expired": _expired(payload, utcnow())}


def _archive_digest(exported, current_receipt):
    unsigned = {k: v for k, v in exported.items() if k != "archive_proof"}
    # This attests to the issuer's case-only snapshot, not completeness of
    # the global chain, independent time, or the buyer's identity.
    return sha256_hex("estcheck:case-archive:v2:" + canonical_json({
        "snapshot": unsigned, "current_receipt": current_receipt,
    }))


def _expired(payload, now):
    issued_at = payload.get("issued_at")
    if not issued_at:
        return True
    moment = datetime.fromisoformat(now or utcnow()).astimezone(UTC)
    return moment - datetime.fromisoformat(issued_at).astimezone(UTC) > timedelta(
        hours=POLICY["max_receipt_age_hours"])


def _trusted_key(public_key_pem: str):
    try:
        pub = serialization.load_pem_public_key(public_key_pem.encode())
        if not isinstance(pub, Ed25519PublicKey):
            return None
        pem = pub.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    except (ValueError, TypeError, UnsupportedAlgorithm):
        return None
    return pub, sha256_hex(pem)[:16]


def replay_archived_case(bundle: Path, public_key_pem: str, *, case_ref: str | None = None, now=None) -> dict:
    """Read an exported case with a supplied public key and no ledger."""
    bundle = Path(bundle)
    try:
        payload = strict_loads((bundle / "receipt.json").read_text(encoding="utf-8"))
        exported = strict_loads((bundle / "case-events.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"ok": False, "reason": str(exc), "check_accepted": False}
    trusted = _trusted_key(public_key_pem)
    if trusted is None:
        return {"ok": False, "reason": "invalid_public_key", "check_accepted": False}
    pub, key_id = trusted
    receipt_ok = verify_receipt(payload, public_key_pem=public_key_pem).get("ok", False)
    rows = exported.get("events") if isinstance(exported, dict) else None
    if not isinstance(rows, list):
        return {"ok": False, "reason": "missing_case_events", "check_accepted": False}
    bundle_case = exported.get("case_ref")
    if case_ref is not None and bundle_case != case_ref:
        return {"ok": False, "reason": "case_ref_mismatch", "check_accepted": False}

    version = exported.get("archive_version")
    if not isinstance(bundle_case, str) or not _CASE_REF.fullmatch(bundle_case):
        return {"ok": False, "reason": "invalid_case_ref", "check_accepted": False}
    if version == 2:
        proof = exported.get("archive_proof")
        proof_version = int(proof.get("signature_version") or SIGNATURE_V1) if isinstance(proof, dict) else SIGNATURE_V1
        if (not isinstance(proof, dict) or proof.get("key_id") != key_id
                or not trust.verify_artifact(pub, trust.ARTIFACT_CASE_ARCHIVE,
                                             _archive_digest(exported, payload),
                                             proof.get("signature") or "", proof_version)):
            return {"ok": False, "reason": "archive_signature_invalid", "check_accepted": False}
    elif version is not None or "archive_proof" in exported or any(
        isinstance(row, dict) and row.get("policy_version") != "buyer-control.v1" for row in rows
    ):
        return {"ok": False, "reason": "archive_proof_required", "check_accepted": False}

    first_hash = "0" * 64
    attach = None
    for event in rows:
        if not isinstance(event, dict) or event.get("case_ref") != bundle_case:
            return {"ok": False, "reason": "case_event_mismatch", "check_accepted": False}
        fields = {key: event.get(key) for key in _EVENT_FIELDS}
        previous = event.get("prev_hash")
        if (not isinstance(previous, str)
                or (version is None and previous != first_hash)
                or event.get("key_id") != key_id):
            return {"ok": False, "reason": "case_event_chain_invalid", "check_accepted": False}
        signed = sha256_hex(previous + canonical_json(fields))
        event_version = int(event.get("signature_version") or SIGNATURE_V1)
        if (event.get("record_hash") != signed
                or not trust.verify_artifact(pub, trust.ARTIFACT_CASE_EVENT, signed,
                                             event.get("signature") or "", event_version)):
            return {"ok": False, "reason": "case_event_signature_invalid", "check_accepted": False}
        first_hash = signed
        if event["action"] == "attach":
            attach = event
    bound = bool(attach and attach["receipt_id"] == payload.get("receipt_id")
                 and attach["receipt_hash"] == payload.get("receipt_hash"))
    if not receipt_ok or not bound:
        return {"ok": False, "reason": "attached_receipt_invalid", "check_accepted": False}

    if version == 2:
        prior = exported.get("prior_receipts")
        if not isinstance(prior, list):
            return {"ok": False, "reason": "prior_receipts_missing", "check_accepted": False}
        proofs = {}
        for envelope in [payload, *prior]:
            if not isinstance(envelope, dict):
                return {"ok": False, "reason": "receipt_history_invalid", "check_accepted": False}
            rid = envelope.get("receipt_id")
            if ((envelope.get("case_review") or {}).get("case_reference") not in (None, bundle_case)
                    or not isinstance(rid, str) or rid in proofs
                    or not verify_receipt(envelope, public_key_pem=public_key_pem).get("ok")):
                return {"ok": False, "reason": "receipt_history_invalid", "check_accepted": False}
            proofs[rid] = envelope["receipt_hash"]
        if proofs != {row["receipt_id"]: row["receipt_hash"] for row in rows if row["action"] == "attach"}:
            return {"ok": False, "reason": "receipt_history_mismatch", "check_accepted": False}

    escalated = next((row for row in reversed(rows) if row["action"] == "escalate"), None)
    decision = _decision_projection(rows)
    expired = _expired(payload, now)
    gaps = _source_gaps(payload)
    finding = payload.get("verdict")
    return {
        "ok": True,
        "case_ref": bundle_case,
        "finding": finding,
        "review_owner": escalated["owner"] if escalated else None,
        "escalation_reason": escalated["reason"] if escalated else None,
        **decision,
        "not_established": _not_established(payload),
        "source_gaps": gaps,
        "expired": expired,
        "verdict_state": verdicts.state_of(finding),
        "evidence_sufficient": verdicts.state_of(finding) in (verdicts.STATE_SUFFICIENT_COHERENT,
                                                             verdicts.STATE_SUFFICIENT_INCOHERENT),
        "policy_acceptance_allowed": bool(
            verdicts.state_of(finding) in (verdicts.STATE_SUFFICIENT_COHERENT,
                                           verdicts.STATE_SUFFICIENT_INCOHERENT)
            and _accepting(decision["disposition"]) and not expired
            and _site_gap(payload) is None),
        "check_accepted": bool(
            version == 2 and _accepting(decision["disposition"]) and not expired
            and verdicts.state_of(finding) in (verdicts.STATE_SUFFICIENT_COHERENT,
                                               verdicts.STATE_SUFFICIENT_INCOHERENT)
            and _site_gap(payload) is None
        ),
    }
