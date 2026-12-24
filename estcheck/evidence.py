"""Signed, versioned commercial evidence bundles.

A bundle composes the canonical primitives into one traceable artifact for an
agent or institution: what was observed, what was represented, what changed,
what is attested, what is fresh, and what remains unknown. It does not
re-derive any of those answers; it calls the modules that own them.

The bundle is signed under its own artifact domain so a signature minted for an
observation, receipt, attestation or outcome cannot be presented as a bundle
signature.
"""

import datetime
import json

from . import attestation as attestation_mod
from . import config, engine, observation as observation_mod, primitives, temporal, trust
from .ledger import Ledger, canonical_json, sha256_hex

BUNDLE_VERSION = 1
MAX_HISTORY = 500
DEFAULT_STALE_DAYS = 7

SOURCE_POLICY = {
    "rdap": ("public registry RDAP endpoint", observation_mod.LICENSE_PUBLIC_OBSERVATION,
             observation_mod.RETENTION_STANDARD),
    "crtsh": ("public certificate transparency logs", observation_mod.LICENSE_PUBLIC_OBSERVATION,
              observation_mod.RETENTION_STANDARD),
    "site": ("publicly reachable page", observation_mod.LICENSE_PERMITTED_EXCERPT,
             observation_mod.RETENTION_STANDARD),
    "ucp": ("publicly published profile", observation_mod.LICENSE_PERMITTED_EXCERPT,
            observation_mod.RETENTION_STANDARD),
    "fdic": ("public FDIC BankFind data", observation_mod.LICENSE_PUBLIC_OBSERVATION,
             observation_mod.RETENTION_STANDARD),
    "cfpb": ("retired source; no runtime request", observation_mod.LICENSE_LINK_ONLY,
             observation_mod.RETENTION_MINIMAL),
    "wayback": ("public Internet Archive capture", observation_mod.LICENSE_PERMITTED_EXCERPT,
                observation_mod.RETENTION_STANDARD),
}
_DEFAULT_POLICY = ("unspecified source; no new source may rely on this default",
                   observation_mod.LICENSE_DIGEST_ONLY, observation_mod.RETENTION_MINIMAL)


def _moment(at=None) -> datetime.datetime:
    text = config.validate_timestamp(at or config.utcnow(), "at")
    return datetime.datetime.strptime(text, config.TIMESTAMP_FORMAT).replace(
        tzinfo=datetime.timezone.utc)


def _event_time(source: str, payload: dict) -> tuple:
    if source == "rdap":
        value = (payload.get("events") or {}).get("registration")
        return value, temporal.PRECISION_EXACT if value else temporal.PRECISION_UNKNOWN
    if source == "crtsh":
        value = (payload.get("first_cert") or {}).get("not_before")
        return value, temporal.PRECISION_EXACT if value else temporal.PRECISION_UNKNOWN
    if source == "wayback":
        value = payload.get("timestamp") or payload.get("captured_at")
        return value, temporal.PRECISION_EXACT if value else temporal.PRECISION_UNKNOWN
    return None, temporal.PRECISION_UNKNOWN


def _applicable(source: str, payload: dict) -> tuple:
    if source == "crtsh":
        cert = payload.get("first_cert") or {}
        return cert.get("not_before"), cert.get("not_after"), "observed_certificate_validity"
    return None, None, None


def _source_policy(source: str) -> dict:
    authority, license_class, retention = SOURCE_POLICY.get(source, _DEFAULT_POLICY)
    return {"authorization": authority, "license_class": license_class,
            "retention_class": retention,
            "redistribution": ("digest and limited excerpt only"
                               if license_class != observation_mod.LICENSE_PUBLIC_OBSERVATION
                               else "public data retained as observation evidence")}


def _observation_view(row: dict, keyring: dict, correction_map: dict) -> dict:
    payload = row.get("payload") or {}
    auth = trust.record_authentication(row, keyring)
    outcome = engine.observation_outcome(row)
    event_time, precision = _event_time(row["source"], payload)
    from_time, to_time, basis = _applicable(row["source"], payload)
    try:
        temporal_block = temporal.build_temporal(
            event_time=event_time, event_precision=precision,
            retrieval_time=payload.get("fetched_at") or row["observed_at"],
            applicable_from=from_time, applicable_to=to_time,
            note="event_time is the source's assertion; it is not independently verified",
            uncertainty=([] if event_time else ["the source did not assert an event time"]))
    except ValueError:
        temporal_block = temporal.build_temporal(
            retrieval_time=payload.get("fetched_at") or row["observed_at"],
            note="a source timestamp was unusable and was omitted rather than approximated")
    return {
        "observation_id": row["id"],
        "record_hash": row["record_hash"],
        "source": row["source"],
        "observed_at": row["observed_at"],
        "fetched_at": payload.get("fetched_at"),
        "observation_outcome": outcome,
        "establishes_result": outcome in ("substantive", "not_found_scoped"),
        "provenance_class": row["provenance_class"],
        "evidence_quality": row["evidence_quality"],
        "fetch_route": {"method": row.get("fetch_method"), "http_status": row.get("http_status")},
        "content_digest": observation_mod.digest_text(canonical_json(payload)),
        "content_digest_algorithm": observation_mod.DIGEST_ALGORITHM,
        "temporal": temporal_block,
        "applicable_period_basis": basis,
        "source_policy": _source_policy(row["source"]),
        "authenticity": {"status": auth["status"], "signed": auth["signed"],
                         "key_id": auth["key_id"], "reason": auth["reason"]},
        "correction_ids": correction_map.get(row["id"], []),
        "failure_class": payload.get("failure_class"),
    }


def _attestations(ledger: Ledger, domain: str, at: str) -> list:
    out = []
    for row in ledger.attestations(subject=domain):
        state = attestation_mod.verify(row, ledger=ledger, at=at)
        out.append({
            "attestation_id": row.get("id"),
            "assertion_type": row.get("assertion_type"),
            "issuer": row.get("issuer"),
            "subject": row.get("subject"),
            "issued_at": row.get("issued_at"),
            "effective_from": row.get("effective_from"),
            "expires_at": row.get("expires_at"),
            "status": row.get("status"),
            "verification": {key: state.get(key) for key in
                             ("ok", "signature_valid", "record_hash_valid", "temporal_status",
                              "revoked", "superseded", "issuer_is_signer",
                              "establishes", "does_not_establish")},
        })
    return out


def _freshness(observations: list, at: datetime.datetime, stale_days: int) -> dict:
    answered = [item for item in observations if item["establishes_result"]]
    latest = max(answered, key=lambda item: item["observed_at"], default=None)
    age_days = None
    if latest:
        latest_moment = _moment(latest["observed_at"])
        age_days = round((at - latest_moment).total_seconds() / 86400.0, 3)
    per_source = {}
    for source in sorted({item["source"] for item in observations}):
        latest_source = max((item for item in observations if item["source"] == source),
                            key=lambda item: item["observed_at"])
        per_source[source] = latest_source["observation_outcome"]
    return {
        "latest_successful_observation": latest["observed_at"] if latest else None,
        "latest_source": latest["source"] if latest else None,
        "age_days": age_days,
        "stale_after_days": stale_days,
        "stale": (age_days is None) or age_days > stale_days,
        "per_source": per_source,
        "note": "stale is age against the stated window, not a finding about the counterparty",
    }


def build_bundle(ledger: Ledger, domain: str, *, at=None, stale_days: int = DEFAULT_STALE_DAYS,
                 history_limit: int = 100, sign: bool = True) -> dict:
    domain = config.normalize_domain(domain)
    if not domain:
        raise ValueError("a domain is required")
    moment = _moment(at)
    now = moment.strftime(config.TIMESTAMP_FORMAT)
    verdict = engine.verify_domain(ledger, domain)
    history = ledger.history_at(domain, now)
    keyring = ledger.keys.keyring()
    corrections = ledger.corrections(domain) if hasattr(ledger, "corrections") else []
    correction_map = {}
    for correction in corrections:
        if correction.get("linked_observation"):
            correction_map.setdefault(correction["linked_observation"], []).append(correction["id"])
    observations = [_observation_view(row, keyring, correction_map)
                    for row in history["observations"][::-1][:max(1, min(int(history_limit), MAX_HISTORY))]]
    current = primitives.run("current_evidence", ledger, domain=domain)
    changes = primitives.run("identify_changes", ledger, domain=domain, since=None,
                             consequential=None)
    contradictions = primitives.run("identify_contradictions", ledger, domain=domain)
    identity = primitives.run("resolve_identity", ledger, domain=domain)
    attestations = _attestations(ledger, domain, now)
    freshness = _freshness(observations, moment, stale_days)
    body = {
        "bundle_version": BUNDLE_VERSION,
        "schema_version": 1,
        "kind": "commercial_evidence_bundle",
        "generated_at": now,
        "subject": {"type": "domain", "value": domain},
        "ledger": {"ledger_id": ledger.ledger_id(), "chain_head": ledger.chain_head()},
        "verdict": {
            "value": verdict.get("verdict"),
            "semantics": verdict.get("verdict_semantics"),
            "material_flags": verdict.get("material_flags") or [],
            "unverified": verdict.get("unverified") or [],
        },
        "freshness": freshness,
        "observations": observations,
        "observation_count": len(observations),
        "assertions": history.get("assertions") or [],
        "assertion_count": len(history.get("assertions") or []),
        "attestations": attestations,
        "corrections": [{"correction_id": row["id"], "submitted_at": row["submitted_at"],
                         "subject": row["subject"], "detail": row["detail"],
                         "status": row["status"],
                         "linked_observation": row["linked_observation"]}
                        for row in corrections],
        "primitives": {
            "current_evidence": current,
            "identify_changes": changes,
            "identify_contradictions": contradictions,
            "resolve_identity": identity,
        },
        "time_semantics": {
            "event_time": "the source's assertion about when an underlying event occurred",
            "observed_at": "when EstCheck recorded the observation",
            "fetched_at": "when the source was retrieved",
            "applicable_period": "when the source's representation is stated to apply",
            "note": ("these are different clocks; none may be substituted for another, and a "
                     "source timestamp does not prove the event occurred then"),
        },
        "uncertainty": {
            "unverified": verdict.get("unverified") or [],
            "limitations": [
                "a signature proves EstCheck signed this bundle; it does not prove a source told the truth",
                "domain control does not establish legal identity, ownership or authority",
                "an observation failure is not evidence that a commercial entity disappeared",
                "absence of a change event means no difference was observed, not that nothing changed",
            ],
        },
        "evidence_references": {
            "observation_ids": sorted(item["observation_id"] for item in observations),
            "observation_record_hashes": sorted(item["record_hash"] for item in observations),
            "assertion_ids": sorted({item["id"] for item in (history.get("assertions") or [])}),
            "attestation_ids": sorted(item["attestation_id"] for item in attestations),
            "change_ids": sorted({item["id"] for item in
                                  ((changes.get("result") or {}).get("changes") or [])}),
        },
        "establishes": [
            "what EstCheck observed, when, from which source, and with what provenance",
            "which records are authenticated by a key this ledger holds",
            "what commercial representations were extracted and when they apply",
            "what changed between readings and what was attested",
        ],
        "does_not_establish": [
            "that the counterparty is legitimate, safe, solvent or will fulfil",
            "legal identity, sanctions clearance or fitness to transact",
            "that an unobserved change did not occur",
        ],
    }
    if sign and ledger.keys.available and ledger.keys._signing_capable():
        record_hash = sha256_hex(canonical_json(body))
        signature, key_id = trust.sign_artifact(ledger.keys, trust.ARTIFACT_EVIDENCE_BUNDLE,
                                                record_hash)
        body.update({"record_hash": record_hash, "signature": signature, "key_id": key_id,
                     "signature_scheme": trust.SIGNATURE_V2, "bundle_id": record_hash,
                     "signature_status": "signed"})
    else:
        body["bundle_id"] = sha256_hex(canonical_json(body))
        body["signature_status"] = "unsigned_signing_key_unavailable"
    return body


def verify_bundle(bundle: dict, *, ledger: Ledger | None = None,
                  public_key_pem: str | None = None) -> dict:
    if not isinstance(bundle, dict) or bundle.get("bundle_version") != BUNDLE_VERSION:
        return {"ok": False, "status": "unsupported_schema",
                "properties": {"schema_valid": False}}
    if bundle.get("signature_status") != "signed":
        return {"ok": False, "status": "missing_trust_material",
                "reason": "an unsigned bundle establishes no signer",
                "properties": {"schema_valid": True, "signature_valid": False}}
    body = {key: value for key, value in bundle.items()
            if key not in ("record_hash", "signature", "key_id", "signature_scheme",
                           "bundle_id", "signature_status")}
    hash_valid = sha256_hex(canonical_json(body)) == bundle.get("record_hash")
    keyring = ledger.keys.keyring() if ledger is not None else {}
    if public_key_pem:
        from cryptography.hazmat.primitives import serialization
        try:
            pub = serialization.load_pem_public_key(public_key_pem.encode())
        except (ValueError, TypeError):
            pub = None
        if pub is not None:
            pem = pub.public_bytes(serialization.Encoding.PEM,
                                   serialization.PublicFormat.SubjectPublicKeyInfo)
            keyring = {**keyring, sha256_hex(pem.decode())[:16]: pub}
    pub = keyring.get(bundle.get("key_id"))
    signature_valid = bool(pub) and trust.verify_artifact(
        pub, trust.ARTIFACT_EVIDENCE_BUNDLE, bundle.get("record_hash", ""),
        bundle.get("signature", ""), int(bundle.get("signature_scheme") or trust.SIGNATURE_V1))
    dependencies_ok = None
    if ledger is not None:
        failures = []
        for observation_id in (bundle.get("evidence_references") or {}).get("observation_ids") or []:
            row = ledger.conn.execute("SELECT 1 FROM observations WHERE id=?",
                                      (observation_id,)).fetchone()
            if row is None:
                failures.append(f"{observation_id} is not in this ledger")
        dependencies_ok = not failures
    ok = bool(hash_valid and signature_valid and dependencies_ok is not False)
    return {
        "ok": ok,
        "status": trust.STATUS_OK if ok else trust.STATUS_INTEGRITY_FAILURE,
        "bundle_id": bundle.get("bundle_id"),
        "properties": {
            "schema_valid": True,
            "hash_valid": hash_valid,
            "signature_valid": signature_valid,
            "key_available": pub is not None,
            "evidence_dependencies_valid": dependencies_ok,
        },
    }
