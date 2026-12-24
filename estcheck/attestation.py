"""Authenticated commercial attestations.

An attestation records that an identified party made a particular
representation at a particular time. It is not independent verification of the
asserted fact:

    a domain-control challenge shows control of the domain under the challenge
    conditions, not legal ownership;

    an affiliation attestation shows the party asserted the affiliation, not
    that the affiliation is true;

    an attestation with a valid signature shows the signing key signed these
    bytes, not that the signer was honest.

Every verification result states those limits explicitly, and reports
`issuer_is_signer` separately from `signature_valid`, because EstCheck typically
witnesses a participant's representation rather than authoring it.
"""

import hmac
import time
import uuid

from . import config, netguard, trust
from .ledger import canonical_json
from .trust import sha256_hex

ATTESTATION_VERSION = 1

TYPE_DOMAIN_CONTROL = "domain_control"
TYPE_ENTITY_REPRESENTATION = "entity_representation"
TYPE_SERVICE_CAPABILITY = "service_capability"
TYPE_AFFILIATION = "affiliation"
TYPE_AGENT_DELEGATION = "agent_delegation"
TYPE_ENDPOINT_CONTROL = "endpoint_control"
TYPE_CORRECTION = "correction"
TYPE_REVOCATION = "revocation"

TYPES = (TYPE_DOMAIN_CONTROL, TYPE_ENTITY_REPRESENTATION, TYPE_SERVICE_CAPABILITY,
         TYPE_AFFILIATION, TYPE_AGENT_DELEGATION, TYPE_ENDPOINT_CONTROL,
         TYPE_CORRECTION, TYPE_REVOCATION)

STATUS_ACTIVE = "active"
STATUS_REVOKED = "revoked"
STATUS_CORRECTED = "corrected"
STATUS_SUPERSEDED = "superseded"

CHALLENGE_PATH = "/.well-known/estcheck-challenge.txt"
CHALLENGE_TTL_HOURS = 72
MAX_EVIDENCE_REFS = 50
MAX_SCOPE_BYTES = 8192

_SIGNED_FIELDS = ("attestation_version", "id", "issuer", "subject", "assertion_type",
                  "scope", "evidence_refs", "issued_at", "effective_from", "expires_at",
                  "supersedes", "correction_of", "status", "tenant_id")


def _statement(attestation: dict) -> dict:
    return {key: attestation.get(key) for key in _SIGNED_FIELDS}


def _validate(issuer, subject, assertion_type, scope, evidence_refs) -> None:
    if not str(issuer or "").strip():
        raise ValueError("issuer is required")
    if not str(subject or "").strip():
        raise ValueError("subject is required")
    if assertion_type not in TYPES:
        raise ValueError(f"unknown attestation type: {assertion_type!r}")
    if not isinstance(scope, dict) or not scope:
        raise ValueError("scope must be a non-empty object")
    if len(canonical_json(scope).encode("utf-8")) > MAX_SCOPE_BYTES:
        raise ValueError(f"scope exceeds {MAX_SCOPE_BYTES} bytes")
    if not isinstance(evidence_refs, list) or not evidence_refs:
        raise ValueError("an attestation requires at least one evidence reference")
    if len(evidence_refs) > MAX_EVIDENCE_REFS:
        raise ValueError(f"at most {MAX_EVIDENCE_REFS} evidence references are accepted")


def issue(ledger, *, issuer, subject, assertion_type, scope, evidence_refs,
          issued_at=None, effective_from=None, expires_at=None,
          supersedes=None, correction_of=None, tenant_id="public") -> dict:
    """Issue and sign an attestation with the ledger's collector key.

    `issuer` names the party whose representation this is; the signature is the
    collector's, which is why verification reports `issuer_is_signer`.
    """
    _validate(issuer, subject, assertion_type, scope, evidence_refs)
    issued_at = config.validate_timestamp(issued_at or config.utcnow(), "issued_at")
    for field, value in (("effective_from", effective_from), ("expires_at", expires_at)):
        if value:
            config.validate_timestamp(value, field)
    if effective_from and expires_at and expires_at < effective_from:
        raise ValueError("expires_at precedes effective_from")
    if supersedes and not ledger.attestation(supersedes):
        raise ValueError("supersedes names an unknown attestation")
    if correction_of and not ledger.attestation(correction_of):
        raise ValueError("correction_of names an unknown attestation")
    if not ledger.keys.available or not ledger.keys._signing_capable():
        raise RuntimeError("a usable signing key is required to issue an attestation")

    attestation = {
        "attestation_version": ATTESTATION_VERSION,
        "id": uuid.uuid4().hex,
        "issuer": str(issuer).strip(),
        "subject": str(subject).strip(),
        "assertion_type": assertion_type,
        "scope": scope,
        "evidence_refs": list(evidence_refs),
        "issued_at": issued_at,
        "effective_from": effective_from,
        "expires_at": expires_at,
        "supersedes": supersedes,
        "correction_of": correction_of,
        "status": STATUS_ACTIVE,
        "tenant_id": tenant_id,
    }
    record_hash = sha256_hex(canonical_json(_statement(attestation)))
    signature, key_id = trust.sign_artifact(ledger.keys, trust.ARTIFACT_ATTESTATION, record_hash)
    attestation.update({"record_hash": record_hash, "signature": signature,
                        "key_id": key_id, "signature_version": trust.SIGNATURE_V2})
    ledger.store_attestation(attestation)
    if supersedes:
        ledger.mark_attestation(supersedes, STATUS_SUPERSEDED, successor_id=attestation["id"])
    if correction_of:
        ledger.mark_attestation(correction_of, STATUS_CORRECTED, successor_id=attestation["id"])
    return attestation


def verify(attestation: dict, *, ledger=None, public_key_pem=None, at=None,
           check_store=True) -> dict:
    """Verify an attestation and report each property separately."""
    at = config.validate_timestamp(at or config.utcnow(), "at")
    problems, not_established = [], []
    try:
        if int(attestation.get("attestation_version") or 0) < 1:
            raise ValueError("missing attestation_version")
        _validate(attestation.get("issuer"), attestation.get("subject"),
                  attestation.get("assertion_type"), attestation.get("scope") or {},
                  attestation.get("evidence_refs") or [])
        structure_valid = True
    except (ValueError, TypeError) as exc:
        structure_valid = False
        problems.append(f"structure: {exc}")

    stored = None
    if ledger is not None and attestation.get("id"):
        stored = ledger.attestation(attestation["id"])
    status = (stored or attestation).get("status")

    signature_valid = False
    key_id = attestation.get("key_id") or ""
    if ledger is not None and structure_valid:
        pub = ledger.keys.keyring().get(key_id)
        signature_valid = bool(pub) and trust.verify_artifact(
            pub, trust.ARTIFACT_ATTESTATION, attestation.get("record_hash", ""),
            attestation.get("signature", ""),
            int(attestation.get("signature_version") or trust.SIGNATURE_V1))
    elif public_key_pem and structure_valid:
        from cryptography.hazmat.primitives import serialization
        try:
            pub = serialization.load_pem_public_key(public_key_pem.encode())
        except (ValueError, TypeError):
            pub = None
        signature_valid = pub is not None and trust.verify_artifact(
            pub, trust.ARTIFACT_ATTESTATION, attestation.get("record_hash", ""),
            attestation.get("signature", ""),
            int(attestation.get("signature_version") or trust.SIGNATURE_V1))
    if not signature_valid:
        problems.append("signature does not verify under a key this verifier holds")

    record_hash_valid = structure_valid and attestation.get("record_hash") == \
        sha256_hex(canonical_json(_statement(attestation)))
    if structure_valid and not record_hash_valid:
        problems.append("statement hash does not match the signed fields")

    effective_from = attestation.get("effective_from")
    expires_at = attestation.get("expires_at")
    if effective_from and at < effective_from:
        temporal_status = "not_yet_effective"
    elif expires_at and at >= expires_at:
        temporal_status = "expired"
    else:
        temporal_status = "in_period"
    revoked = status == STATUS_REVOKED
    superseded = status in (STATUS_SUPERSEDED, STATUS_CORRECTED)
    if revoked:
        problems.append("attestation is revoked")
    if superseded:
        problems.append(f"attestation is {status}")

    issuer_is_signer = bool(attestation.get("issuer_signed"))
    not_established.append("the truth of the asserted fact")
    not_established.append("that the signer was authorised to speak for the issuer"
                           if not issuer_is_signer else "that the issuer's statement was accurate")
    if attestation.get("assertion_type") == TYPE_DOMAIN_CONTROL:
        not_established.append("legal ownership of the domain or institutional authority")

    ok = bool(structure_valid and signature_valid and record_hash_valid
               and temporal_status == "in_period" and not revoked and not superseded)
    if ledger is not None and check_store and stored is None:
        ok = False
        problems.append("attestation is not present in this ledger")
    return {
        "attestation_id": attestation.get("id"),
        "structure_valid": structure_valid,
        "record_hash_valid": record_hash_valid,
        "signature_valid": signature_valid,
        "signature_version": int(attestation.get("signature_version") or 1),
        "key_id": key_id,
        "issuer_authenticated": signature_valid,
        "issuer_is_signer": issuer_is_signer,
        "stored": stored is not None,
        "status": status,
        "revoked": revoked,
        "superseded": superseded,
        "temporal_status": temporal_status,
        "checked_at": at,
        "ok": ok,
        "problems": problems,
        "establishes": [f"the holder of key {key_id} signed this statement",
                        "the represented assertion and scope, as recorded at issuance"],
        "does_not_establish": not_established,
        "trust_note": ("an attestation records a representation made by an identified party at a "
                       "particular time; it is not independent verification of the asserted fact"),
    }


def revoke(ledger, attestation_id: str, reason: str, *, at=None, actor=None) -> dict:
    if not str(reason or "").strip():
        raise ValueError("a revocation reason is required")
    original = ledger.attestation(attestation_id)
    if original is None:
        raise KeyError("unknown attestation")
    if original.get("status") == STATUS_REVOKED:
        raise ValueError("attestation is already revoked")
    revocation = issue(
        ledger, issuer=actor or original.get("issuer") or "estcheck",
        subject=original["subject"], assertion_type=TYPE_REVOCATION,
        scope={"revokes": attestation_id, "reason": str(reason)[:240]},
        evidence_refs=[attestation_id],
        issued_at=at, tenant_id=original.get("tenant_id", "public"))
    ledger.mark_attestation(attestation_id, STATUS_REVOKED,
                            revoked_at=revocation["issued_at"],
                            revoked_reason=str(reason)[:240],
                            successor_id=revocation["id"])
    revocation["revokes"] = attestation_id
    return revocation


def correct(ledger, attestation_id: str, *, scope: dict, evidence_refs: list,
            reason: str, at=None, effective_from=None, expires_at=None) -> dict:
    if not str(reason or "").strip():
        raise ValueError("a correction reason is required")
    original = ledger.attestation(attestation_id)
    if original is None:
        raise KeyError("unknown attestation")
    corrected = issue(
        ledger, issuer=original["issuer"], subject=original["subject"],
        assertion_type=original["assertion_type"], scope=scope,
        evidence_refs=evidence_refs, issued_at=at, correction_of=attestation_id,
        effective_from=effective_from, expires_at=expires_at,
        tenant_id=original.get("tenant_id", "public"))
    corrected["correction_reason"] = str(reason)[:240]
    return corrected


def create_challenge(ledger, domain: str, *, ttl_hours=CHALLENGE_TTL_HOURS,
                     tenant_id="public") -> dict:
    """Create a domain-control challenge. The token is returned once, never stored."""
    domain = config.normalize_domain(domain)
    if not domain:
        raise ValueError("domain is required")
    token = uuid.uuid4().hex + uuid.uuid4().hex
    now = time.time()
    challenge = {
        "id": uuid.uuid4().hex,
        "domain": domain,
        "token_hash": sha256_hex(token),
        "issued_at": config.utcnow(),
        "expires_at": time.strftime(config.TIMESTAMP_FORMAT,
                                    time.gmtime(now + ttl_hours * 3600)),
        "verified_at": None,
        "status": "pending",
        "attestation_id": None,
        "tenant_id": tenant_id,
    }
    ledger.store_challenge(challenge)
    return {**challenge, "token": token, "instructions":
            f"publish the token as plain text at https://{domain}{CHALLENGE_PATH}",
            "limit": ("a successful challenge establishes control of this domain under these "
                      "challenge conditions; it does not establish legal ownership, "
                      "institutional authority, or commercial reliability")}


def verify_challenge(ledger, challenge_id: str, token: str, *, fetcher=None, at=None) -> dict:
    """Fetch the well-known file and, on a constant-time match, issue a
    domain-control attestation.

    A mismatch, an unavailable file, a redirect off-domain or an expired
    challenge produces an explicit failure and issues nothing.
    """
    challenge = ledger.challenge(challenge_id)
    if challenge is None:
        return {"verified": False, "reason": "unknown challenge"}
    at = config.validate_timestamp(at or config.utcnow(), "at")
    if challenge["status"] != "pending":
        return {"verified": False, "reason": f"challenge is {challenge['status']}"}
    if at >= challenge["expires_at"]:
        ledger.update_challenge(challenge_id, status="expired")
        return {"verified": False, "reason": "challenge expired"}
    if not hmac.compare_digest(sha256_hex(token or ""), challenge["token_hash"]):
        return {"verified": False, "reason": "token does not match the issued challenge"}

    url = f"https://{challenge['domain']}{CHALLENGE_PATH}"
    try:
        if fetcher is not None:
            response = fetcher(url)
        else:
            response = netguard.safe_get(url, timeout=15)
    except Exception as exc:
        ledger.record_retrieval_attempt(
            domain=challenge["domain"], source="domain_challenge", url=url,
            method="well-known", attempted_at=at, ok=False,
            failure_class="unavailable", error=f"{type(exc).__name__}: {exc}",
            tenant_id=challenge.get("tenant_id", "public"))
        return {"verified": False, "reason": f"challenge file unavailable: {type(exc).__name__}"}

    status = getattr(response, "status_code", None)
    text = getattr(response, "text", "") or ""
    ledger.record_retrieval_attempt(
        domain=challenge["domain"], source="domain_challenge", url=url,
        method="well-known", attempted_at=at, http_status=status, ok=status == 200,
        failure_class=None if status == 200 else "unavailable",
        tenant_id=challenge.get("tenant_id", "public"))
    if status != 200:
        return {"verified": False, "reason": f"challenge file returned HTTP {status}"}
    if not hmac.compare_digest(text.strip(), token.strip()):
        return {"verified": False, "reason": "published token does not match"}

    from . import observation
    content = observation.content_record(text, content_type="text/plain",
                                         license_class=observation.LICENSE_DIGEST_ONLY)
    attestation = issue(
        ledger, issuer=challenge["domain"], subject=challenge["domain"],
        assertion_type=TYPE_DOMAIN_CONTROL,
        scope={"domain": challenge["domain"], "challenge_id": challenge_id,
               "method": "well-known-file", "path": CHALLENGE_PATH,
               "content_digest": content["raw_digest"],
               "canonicalization_version": content["canonicalization_version"]},
        evidence_refs=[challenge_id],
        issued_at=at, tenant_id=challenge.get("tenant_id", "public"))
    ledger.update_challenge(challenge_id, status="verified", verified_at=at,
                            attestation_id=attestation["id"])
    return {"verified": True, "attestation": attestation, "challenge_id": challenge_id,
            "establishes": ["control of the domain served this token at this time"],
            "does_not_establish": ["legal ownership of the domain",
                                   "institutional authority to bind the organization",
                                   "commercial reliability"]}
