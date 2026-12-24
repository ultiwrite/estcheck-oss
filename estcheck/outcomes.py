"""Authorized commercial transaction outcome records.

An outcome record states who asserted what, when, and on what evidence. A
self-reported assertion stays self-reported. It is never promoted to
provider-confirmed or mutually attested without an authenticated attestation
from the other party, and it is never published as an adverse public claim.

No payment credentials, card data, or unnecessary personal data are accepted.
"""

import datetime
import json
import re
import uuid

from . import attestation as attestation_mod
from . import config, trust
from .ledger import Ledger, canonical_json, sha256_hex

OUTCOME_VERSION = 1

OFFER_ACCEPTED = "offer_accepted"
ORDER_CONFIRMED = "order_confirmed"
PAYMENT_ACKNOWLEDGED = "payment_acknowledged"
SERVICE_DELIVERED = "service_delivered"
GOODS_FULFILLED = "goods_fulfilled"
REFUND_ISSUED = "refund_issued"
DISPUTE_INITIATED = "dispute_initiated"
DISPUTE_RESOLVED = "dispute_resolved"
SUBSCRIPTION_RENEWED = "subscription_renewed"
AGREEMENT_TERMINATED = "agreement_terminated"

OUTCOME_TYPES = (
    OFFER_ACCEPTED, ORDER_CONFIRMED, PAYMENT_ACKNOWLEDGED, SERVICE_DELIVERED,
    GOODS_FULFILLED, REFUND_ISSUED, DISPUTE_INITIATED, DISPUTE_RESOLVED,
    SUBSCRIPTION_RENEWED, AGREEMENT_TERMINATED,
)

SELF_REPORTED = "self_reported"
MUTUALLY_ATTESTED = "mutually_attested"
PROVIDER_CONFIRMED = "provider_confirmed"
INDEPENDENTLY_CONFIRMED = "independently_confirmed"
DISPUTED = "disputed"
UNVERIFIED = "unverified"

LEVELS = (SELF_REPORTED, MUTUALLY_ATTESTED, PROVIDER_CONFIRMED,
          INDEPENDENTLY_CONFIRMED, DISPUTED, UNVERIFIED)
CONFIRMED_LEVELS = frozenset({MUTUALLY_ATTESTED, PROVIDER_CONFIRMED,
                              INDEPENDENTLY_CONFIRMED})

STATUS_RECORDED = "recorded"
STATUS_CONFIRMED = "confirmed"
STATUS_DISPUTED = "disputed"

_CONFIRMING_TYPES = (attestation_mod.TYPE_ENTITY_REPRESENTATION,
                     attestation_mod.TYPE_SERVICE_CAPABILITY,
                     attestation_mod.TYPE_DOMAIN_CONTROL,
                     attestation_mod.TYPE_AFFILIATION)
_FORBIDDEN_DETAIL = re.compile(
    r"(card\s*(number|no)|cvv|cvc|pan\b|password|secret\s*key|private\s*key|api[_-]?key)",
    re.IGNORECASE)
_IDEMPOTENCY_RE = re.compile(r"[A-Za-z0-9._:-]{1,128}")


class OutcomeError(ValueError):
    pass


class OutcomeConflict(OutcomeError):
    def __init__(self, message, existing_id=None):
        super().__init__(message)
        self.existing_id = existing_id


def _moment(at=None) -> datetime.datetime:
    text = config.validate_timestamp(at or config.utcnow(), "at")
    return datetime.datetime.strptime(text, config.TIMESTAMP_FORMAT).replace(
        tzinfo=datetime.timezone.utc)


def _iso(moment: datetime.datetime) -> str:
    return moment.astimezone(datetime.timezone.utc).strftime(config.TIMESTAMP_FORMAT)


def _sign(ledger: Ledger, body: dict) -> dict:
    if not ledger.keys.available or not ledger.keys._signing_capable():
        raise OutcomeError("signing key unavailable; refusing to store an unsigned outcome")
    record_hash = sha256_hex(canonical_json(body))
    signature, key_id = trust.sign_artifact(ledger.keys, trust.ARTIFACT_COMMERCIAL_OUTCOME,
                                            record_hash, trust.SIGNATURE_V2)
    body.update({"record_hash": record_hash, "signature": signature, "key_id": key_id,
                 "signature_scheme": trust.SIGNATURE_V2})
    return body


def _validate_detail(detail) -> str:
    if not isinstance(detail, str):
        raise OutcomeError("detail must be a string")
    text = detail.strip()
    if not text or len(text) > 1000:
        raise OutcomeError("detail must be 1-1000 characters")
    if any(ord(char) < 32 and char not in "\t\n" for char in text):
        raise OutcomeError("detail contains control characters")
    if _FORBIDDEN_DETAIL.search(text):
        raise OutcomeError("detail appears to contain payment credentials or secrets; "
                           "those are never accepted")
    return text


def _request_digest(subject, outcome_type, detail, evidence_refs, asserted_level) -> str:
    return sha256_hex(canonical_json({
        "subject": subject, "outcome_type": outcome_type, "detail": detail,
        "evidence_refs": sorted(evidence_refs or []), "asserted_provenance": asserted_level,
    }))


def _load(ledger: Ledger, outcome_id: str) -> dict | None:
    row = ledger.conn.execute("SELECT payload FROM commercial_outcomes WHERE id=?",
                              (outcome_id,)).fetchone()
    if row is None:
        return None
    return {"id": outcome_id, **json.loads(row["payload"])}


def _events(ledger: Ledger, outcome_id: str) -> list:
    rows = ledger.conn.execute(
        "SELECT * FROM outcome_events WHERE outcome_id=? ORDER BY rowid ASC",
        (outcome_id,)).fetchall()
    return [{"event_id": row["id"], "event_type": row["event_type"],
             "event_at": row["event_at"], "actor": row["actor"],
             "attestation_id": row["attestation_id"], "level": row["level"],
             "payload": json.loads(row["payload"])} for row in rows]


def _effective(record: dict, events: list) -> tuple:
    level = record.get("provenance_level", UNVERIFIED)
    status = record.get("status", STATUS_RECORDED)
    for event in events:
        if event["event_type"] == "confirmed":
            level = event["level"]
            status = STATUS_CONFIRMED
        elif event["event_type"] == "disputed":
            level = DISPUTED
            status = STATUS_DISPUTED
    return level, status


def outcome_view(ledger: Ledger, outcome_id: str) -> dict | None:
    record = _load(ledger, outcome_id)
    if record is None:
        return None
    events = _events(ledger, outcome_id)
    level, status = _effective(record, events)
    return {
        "outcome_version": OUTCOME_VERSION,
        "outcome_id": record["id"],
        "outcome_type": record.get("outcome_type"),
        "subject": record.get("subject"),
        "detail": record.get("detail"),
        "recorded_at": record.get("recorded_at"),
        "submitter": record.get("submitter"),
        "asserted_provenance": record.get("asserted_provenance"),
        "downgrade_reason": record.get("downgrade_reason"),
        "provenance_level": level,
        "status": status,
        "public_claim_allowed": level in CONFIRMED_LEVELS and status != STATUS_DISPUTED,
        "evidence_refs": record.get("evidence_refs") or [],
        "attestation_ids": record.get("attestation_ids") or [],
        "confirmation_events": events,
        "establishes": [
            "who asserted this outcome, when, and what evidence they cited",
            "the provenance level the available authenticated artifacts support",
        ],
        "does_not_establish": [
            "that the outcome occurred merely because it was submitted",
            "payment settlement, delivery of goods, or the counterparty's conduct",
        ],
        "limitations": [
            "a self-reported outcome is one participant's assertion",
            "a disputed outcome is a contested record, not a finding of fault",
        ],
    }


def _resolve_level(ledger: Ledger, subject: str, asserted_level: str, attestation_id,
                   corroborating_attestation_id, at: datetime.datetime) -> tuple:
    if asserted_level == SELF_REPORTED:
        return SELF_REPORTED, None, []
    if asserted_level not in (PROVIDER_CONFIRMED, MUTUALLY_ATTESTED, INDEPENDENTLY_CONFIRMED):
        raise OutcomeError(f"asserted_provenance must be one of {LEVELS}")
    ids = [item for item in (attestation_id, corroborating_attestation_id) if item]
    issuers = set()
    for item in ids:
        row = ledger.attestation(item)
        if row is None:
            return UNVERIFIED, f"cited attestation {item} is not in this ledger", ids
        state = attestation_mod.verify(row, ledger=ledger, at=_iso(at))
        if not state.get("ok"):
            return UNVERIFIED, f"cited attestation {item} is {state.get('temporal_status') or 'not valid'}", ids
        if row.get("subject") != subject:
            return UNVERIFIED, "the cited attestation was issued for a different subject", ids
        if row.get("assertion_type") not in _CONFIRMING_TYPES:
            return UNVERIFIED, f"attestation type {row.get('assertion_type')} does not confirm an outcome", ids
        issuers.add(row.get("issuer"))
    if not issuers:
        return UNVERIFIED, "no attestation supports the asserted provenance", ids
    if asserted_level == PROVIDER_CONFIRMED:
        if subject in issuers:
            return PROVIDER_CONFIRMED, None, ids
        return UNVERIFIED, "the cited attestation was not issued by the subject counterparty", ids
    if asserted_level == MUTUALLY_ATTESTED:
        if len(issuers) >= 2:
            return MUTUALLY_ATTESTED, None, ids
        return UNVERIFIED, "mutual attestation requires valid attestations from two distinct issuers", ids
    if asserted_level == INDEPENDENTLY_CONFIRMED:
        if any(issuer != subject for issuer in issuers):
            return INDEPENDENTLY_CONFIRMED, None, ids
        return UNVERIFIED, "independent confirmation requires an issuer other than the subject", ids
    return UNVERIFIED, "unsupported provenance assertion", ids


def submit_outcome(ledger: Ledger, api_key: str, subject: str, outcome_type: str, detail: str,
                   *, submitter: str = "api-client", evidence_refs=None,
                   attestation_id=None, corroborating_attestation_id=None,
                   asserted_provenance: str = SELF_REPORTED,
                   idempotency_key=None, at=None) -> dict:
    if ledger.api_key(api_key) is None:
        raise OutcomeError("a valid API key is required to submit an outcome")
    subject = config.normalize_domain(subject)
    if not subject:
        raise OutcomeError("a valid subject domain is required")
    if outcome_type not in OUTCOME_TYPES:
        raise OutcomeError(f"unknown outcome_type: {outcome_type!r}")
    detail = _validate_detail(detail)
    if idempotency_key is not None and (not isinstance(idempotency_key, str)
                                        or not _IDEMPOTENCY_RE.fullmatch(idempotency_key)):
        raise OutcomeError("idempotency_key must be 1-128 ASCII letters, digits or ._: -")
    if not isinstance(submitter, str) or not 1 <= len(submitter.strip()) <= 200:
        raise OutcomeError("submitter must be 1-200 characters")
    if evidence_refs is not None and (not isinstance(evidence_refs, list)
                                      or len(evidence_refs) > 64):
        raise OutcomeError("evidence_refs must be a list of at most 64 record hashes")
    evidence_refs = [str(item)[:128] for item in (evidence_refs or [])]
    fingerprint = ledger._receipt_fingerprint(api_key)
    moment = _moment(at)
    digest = _request_digest(subject, outcome_type, detail, evidence_refs, asserted_provenance)
    if idempotency_key is not None:
        prior = ledger.conn.execute(
            "SELECT * FROM commercial_outcomes WHERE submitter_fingerprint=? AND idempotency_key=?",
            (fingerprint, idempotency_key)).fetchone()
        if prior is not None:
            if prior["request_digest"] != digest:
                raise OutcomeConflict("idempotency key was already used for a different outcome",
                                      prior["id"])
            view = outcome_view(ledger, prior["id"])
            view["idempotent_replay"] = True
            return view
    duplicate = ledger.conn.execute(
        "SELECT id FROM commercial_outcomes WHERE request_digest=? LIMIT 1", (digest,)).fetchone()
    if duplicate is not None:
        raise OutcomeConflict("an identical outcome submission already exists", duplicate["id"])
    level, downgrade_reason, used_attestations = _resolve_level(
        ledger, subject, asserted_provenance, attestation_id,
        corroborating_attestation_id, moment)
    body = {
        "outcome_version": OUTCOME_VERSION,
        "outcome_id": uuid.uuid4().hex,
        "subject": subject,
        "outcome_type": outcome_type,
        "detail": detail,
        "recorded_at": _iso(moment),
        "submitter": submitter.strip(),
        "submitter_fingerprint": fingerprint,
        "asserted_provenance": asserted_provenance,
        "provenance_level": level,
        "status": STATUS_RECORDED,
        "evidence_refs": evidence_refs,
        "attestation_ids": used_attestations,
        "downgrade_reason": downgrade_reason,
        "public_claim_allowed": level in CONFIRMED_LEVELS,
        "establishes": [
            "the submitting credential asserted this outcome at this time with this evidence",
            "the provenance level the presented artifacts support",
        ],
        "does_not_establish": [
            "that the outcome occurred merely because it was submitted",
            "payment settlement, delivery, or the counterparty's conduct",
        ],
        "limitations": [
            "no payment credentials are collected, stored or accepted",
            "an unverified or self-reported outcome is not a public adverse claim",
        ],
    }
    body = _sign(ledger, body)
    ledger.conn.execute(
        "INSERT INTO commercial_outcomes (id, recorded_at, subject, outcome_type, provenance_level,"
        " asserted_provenance, status, submitter, submitter_fingerprint, idempotency_key,"
        " request_digest, payload, record_hash, signature, key_id, signature_scheme)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (body["outcome_id"], body["recorded_at"], subject, outcome_type, level,
         asserted_provenance, STATUS_RECORDED, body["submitter"], fingerprint,
         idempotency_key, digest, canonical_json(body), body["record_hash"],
         body["signature"], body["key_id"], body["signature_scheme"]))
    ledger.conn.commit()
    return outcome_view(ledger, body["outcome_id"])


def record_outcome_event(ledger: Ledger, outcome_id: str, event_type: str, *, api_key: str,
                         actor: str, attestation_id=None, at=None) -> dict:
    if event_type not in ("confirmed", "disputed"):
        raise OutcomeError("event_type must be confirmed or disputed")
    if ledger.api_key(api_key) is None:
        raise OutcomeError("a valid API key is required")
    record = _load(ledger, outcome_id)
    if record is None:
        raise OutcomeError("no such outcome")
    if not isinstance(actor, str) or not 1 <= len(actor.strip()) <= 200:
        raise OutcomeError("actor must be 1-200 characters")
    moment = _moment(at)
    level = DISPUTED if event_type == "disputed" else None
    if event_type == "confirmed":
        if not attestation_id:
            raise OutcomeError("confirmation requires an attestation")
        row = ledger.attestation(attestation_id)
        if row is None:
            raise OutcomeError("the cited attestation is not in this ledger")
        state = attestation_mod.verify(row, ledger=ledger, at=_iso(moment))
        if not state.get("ok"):
            raise OutcomeError("the cited attestation is not valid at this time")
        if row.get("subject") != record.get("subject"):
            raise OutcomeError("confirmation requires an attestation issued for the same subject")
        if row.get("issuer") != record.get("subject"):
            raise OutcomeError("provider confirmation requires an attestation issued by the subject")
        level = PROVIDER_CONFIRMED
    body = {
        "event_version": 1,
        "event_id": uuid.uuid4().hex,
        "outcome_id": outcome_id,
        "event_type": event_type,
        "event_at": _iso(moment),
        "actor": actor.strip(),
        "attestation_id": attestation_id,
        "level": level,
    }
    body = _sign(ledger, body)
    ledger.conn.execute(
        "INSERT INTO outcome_events (id, outcome_id, event_type, event_at, actor, attestation_id,"
        " level, payload, record_hash, signature, key_id, signature_scheme)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (body["event_id"], outcome_id, event_type, body["event_at"], body["actor"],
         attestation_id, level, canonical_json(body), body["record_hash"],
         body["signature"], body["key_id"], body["signature_scheme"]))
    ledger.conn.commit()
    return outcome_view(ledger, outcome_id)


def list_outcomes(ledger: Ledger, subject: str | None = None, *,
                  public_only: bool = False, limit: int = 100) -> list:
    query = "SELECT id FROM commercial_outcomes"
    args = []
    if subject:
        query += " WHERE subject=?"
        args.append(config.normalize_domain(subject))
    query += " ORDER BY rowid DESC LIMIT ?"
    args.append(max(1, min(int(limit), 500)))
    views = []
    for row in ledger.conn.execute(query, args).fetchall():
        view = outcome_view(ledger, row["id"])
        if view is None:
            continue
        if public_only and not view["public_claim_allowed"]:
            continue
        views.append(view)
    return views
