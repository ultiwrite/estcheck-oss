"""Trust primitives shared by every signed artifact.

One place decides how an artifact is named in a signing domain, what version of
the signing convention it uses, and how a verifier reports what it established.
Nothing here claims that a signature makes an external claim true: these
primitives only bind an artifact to a key, under a named domain, at a version.
"""

import hashlib

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

ARTIFACT_OBSERVATION = "observation"
ARTIFACT_RECEIPT = "receipt"
ARTIFACT_ANCHOR = "anchor"
ARTIFACT_CASE_EVENT = "case-event"
ARTIFACT_CASE_ARCHIVE = "case-archive"
ARTIFACT_BACKUP_MANIFEST = "backup-manifest"
ARTIFACT_CASE_BATCH_MANIFEST = "case-batch-manifest"
ARTIFACT_ATTESTATION = "attestation"
ARTIFACT_EVIDENCE_BUNDLE = "evidence-bundle"
ARTIFACT_COMMERCIAL_OUTCOME = "commercial-outcome"
ARTIFACT_CORPUS_MANIFEST = "corpus-manifest"
ARTIFACT_ANCHOR_COMMITMENT = "anchor-commitment"
ARTIFACT_CUSTODY_MANIFEST = "custody-manifest"
ARTIFACT_MONITOR_NOTIFICATION = "monitor-notification"

SIGNATURE_V1 = 1
SIGNATURE_V2 = 2
CURRENT_SIGNATURE_VERSION = SIGNATURE_V2
SUPPORTED_SIGNATURE_VERSIONS = (SIGNATURE_V1, SIGNATURE_V2)

MODE_EXTERNAL = "externally_anchored"
MODE_TRUST_STORE = "trust_store"
MODE_STRUCTURAL = "structural_only"
MODE_UNKNOWN_ISSUER = "unknown_issuer"

REASON_KEY_UNAVAILABLE = "signature key is not available to this verifier"

EVIDENCE_AUTHENTICATED = "authenticated"
EVIDENCE_LEGACY_UNSIGNED = "legacy_unsigned"
EVIDENCE_INVALID = "invalid"
EVIDENCE_ABSENT = "absent"

STATUS_OK = "ok"
STATUS_INTEGRITY_FAILURE = "integrity_failure"
STATUS_AUTHENTICATION_FAILURE = "authentication_failure"
STATUS_MISSING_TRUST = "missing_trust_material"
STATUS_INVALID_INPUT = "invalid_input"
STATUS_OPERATIONAL_ERROR = "operational_error"

EXIT_OK = 0
EXIT_INTEGRITY = 1
EXIT_USAGE = 2
EXIT_TRUST = 3
EXIT_OPERATIONAL = 4

_EXIT_BY_STATUS = {
    STATUS_OK: EXIT_OK,
    STATUS_INTEGRITY_FAILURE: EXIT_INTEGRITY,
    STATUS_AUTHENTICATION_FAILURE: EXIT_INTEGRITY,
    STATUS_MISSING_TRUST: EXIT_TRUST,
    STATUS_INVALID_INPUT: EXIT_USAGE,
    STATUS_OPERATIONAL_ERROR: EXIT_OPERATIONAL,
}


def sha256_hex(data: str) -> str:
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def signing_digest(artifact: str, version: int, digest_hex: str) -> str:
    """The exact 32-byte digest a key signs for this artifact.

    Version 1 signed the artifact digest directly. Version 2 prefixes a fixed
    domain string so a signature minted for one artifact type cannot be
    presented as a signature for another.
    """
    if version == SIGNATURE_V1:
        return digest_hex
    if version not in SUPPORTED_SIGNATURE_VERSIONS:
        raise ValueError(f"unsupported signature version: {version!r}")
    return sha256_hex(f"estcheck:{artifact}:v{version}:{digest_hex}")


def sign_artifact(keys, artifact: str, digest_hex: str,
                  version: int = CURRENT_SIGNATURE_VERSION) -> tuple[str, str]:
    """Return (signature_hex, key_id) for an artifact digest."""
    message = signing_digest(artifact, version, digest_hex)
    return keys.sign(message), keys.key_id()


def verify_artifact(pub, artifact: str, digest_hex: str, signature_hex: str,
                    version: int = CURRENT_SIGNATURE_VERSION) -> bool:
    if pub is None or not signature_hex:
        return False
    if not isinstance(pub, Ed25519PublicKey):
        return False
    if version not in SUPPORTED_SIGNATURE_VERSIONS:
        return False
    try:
        pub.verify(bytes.fromhex(signature_hex), bytes.fromhex(signing_digest(artifact, version, digest_hex)))
        return True
    except Exception:
        return False


def key_fingerprint(pem: str) -> str:
    return sha256_hex(pem)[:16]


def status_for(reason: str | None) -> str:
    if reason is None:
        return STATUS_OK
    text = str(reason).lower()
    if "trust" in text or "public key" in text or "unknown key" in text or "no_verification_key" in text:
        return STATUS_MISSING_TRUST
    if "invalid" in text and ("input" in text or "domain" in text or "request" in text):
        return STATUS_INVALID_INPUT
    if "operational" in text or "unavailable" in text or "busy" in text:
        return STATUS_OPERATIONAL_ERROR
    return STATUS_INTEGRITY_FAILURE


def exit_code_for(result: dict) -> int:
    if result.get("exit_code") is not None:
        return int(result["exit_code"])
    if result.get("ok"):
        return EXIT_OK
    return _EXIT_BY_STATUS.get(result.get("status") or status_for(result.get("reason")), EXIT_INTEGRITY)


def record_authentication(row: dict, keyring: dict) -> dict:
    """Classify one stored observation record.

    A record is authenticated only when a signature is present, the key is
    known, and the signature verifies under this artifact's signing domain.
    Everything else is reported as exactly what it is.
    """
    signature = row.get("signature") or ""
    key_id = row.get("key_id") or ""
    scheme = int(row.get("signature_scheme") or SIGNATURE_V1)
    record_hash = row.get("record_hash") or ""
    if not signature:
        return {"status": EVIDENCE_LEGACY_UNSIGNED, "signed": False, "key_id": key_id,
                "signature_version": scheme, "key_available": True,
                "reason": "record carries no signature"}
    pub = keyring.get(key_id)
    if pub is None:
        return {"status": EVIDENCE_INVALID, "signed": False, "key_id": key_id,
                "signature_version": scheme, "key_available": False,
                "reason": REASON_KEY_UNAVAILABLE}
    if not verify_artifact(pub, ARTIFACT_OBSERVATION, record_hash, signature, scheme):
        return {"status": EVIDENCE_INVALID, "signed": False, "key_id": key_id,
                "signature_version": scheme, "key_available": True,
                "reason": "signature does not verify"}
    return {"status": EVIDENCE_AUTHENTICATED, "signed": True, "key_id": key_id,
            "signature_version": scheme, "key_available": True, "reason": None}


def all_authenticated(rows: list[dict], keyring: dict) -> tuple[bool, list[dict]]:
    details = [record_authentication(row, keyring) for row in rows]
    return all(item["status"] == EVIDENCE_AUTHENTICATED for item in details), details
