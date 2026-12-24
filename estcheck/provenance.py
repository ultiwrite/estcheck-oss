"""Unsigned-record provenance classification, append-only legacy attestations,
and eight-dimension programmatic trust semantics.

Enforces two core institutional invariants:
1. Original bytes and historical unsigned status are NEVER rewritten or
   retroactively signed as contemporaneous. Present-day review attestations
   are separate append-only objects citing the original record_hash and
   recording the actual attestation timestamp.
2. Cryptographic integrity, collection provenance, temporal witnessing,
   source authenticity, observation accuracy, entity resolution confidence,
   interpretation confidence, and disclosure completeness are always reported
   as distinct dimensions and never collapsed into a single pass/fail badge.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

from . import trust
from .ledger import canonical_json, utcnow

PROVENANCE_LEGACY_PRE_SIGNING = "legacy_pre_signing"
PROVENANCE_LEGACY_IMPORT = "legacy_import"
PROVENANCE_POST_SIGNING_ANOMALY = "post_signing_anomaly"
PROVENANCE_AUTHENTICATED = "authenticated"
PROVENANCE_UNVERIFIED_KEY = "signed_unknown_key"
PROVENANCE_INVALID_SIGNATURE = "invalid_signature"

LEGACY_ATTESTATION_FORMAT = "estcheck.attestation.legacy-review.v1"
ARTIFACT_LEGACY_ATTESTATION = "legacy-review-attestation"


def classify_unsigned_records(db_path: Path | str, *, keyring: dict | None = None) -> dict:
    """Read-only forensic classification of every observation record's signing provenance.

    Distinguishes:
    - `authenticated` / `signed_unknown_key` / `invalid_signature` (when keyring provided)
    - `legacy_pre_signing`: unsigned prefix strictly preceding the first signed record
    - `legacy_import`: unsigned record carrying retrospective/archived import provenance
    - `post_signing_anomaly`: unexplained unsigned record occurring after signing began
    Also reports whether each unsigned record is transitively covered by a later
    signed record in the hash chain.
    """
    path = Path(db_path)
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT rowid, id, observed_at, domain, source, fetch_method, "
            "provenance_class, prev_hash, record_hash, signature, key_id, signature_scheme "
            "FROM observations ORDER BY rowid ASC"
        ).fetchall()
    finally:
        conn.close()

    first_signed_pos = None
    last_signed_pos = None
    for idx, row in enumerate(rows, start=1):
        if row["signature"]:
            if first_signed_pos is None:
                first_signed_pos = idx
            last_signed_pos = idx

    counts = {
        PROVENANCE_AUTHENTICATED: 0,
        PROVENANCE_UNVERIFIED_KEY: 0,
        PROVENANCE_INVALID_SIGNATURE: 0,
        PROVENANCE_LEGACY_PRE_SIGNING: 0,
        PROVENANCE_LEGACY_IMPORT: 0,
        PROVENANCE_POST_SIGNING_ANOMALY: 0,
    }
    unsigned_details = []
    chain_broken_positions = []
    expected_prev = "0" * 64

    for idx, row in enumerate(rows, start=1):
        if row["prev_hash"] != expected_prev:
            chain_broken_positions.append(idx)
        expected_prev = row["record_hash"]

        sig = row["signature"] or ""
        if sig:
            if keyring is not None:
                auth = trust.record_authentication(dict(row), keyring)
                if auth["status"] == trust.EVIDENCE_AUTHENTICATED:
                    counts[PROVENANCE_AUTHENTICATED] += 1
                elif not auth["key_available"]:
                    counts[PROVENANCE_UNVERIFIED_KEY] += 1
                else:
                    counts[PROVENANCE_INVALID_SIGNATURE] += 1
            else:
                counts[PROVENANCE_AUTHENTICATED] += 1
            continue

        # Record is unsigned — classify honestly without modifying it
        prov = (row["provenance_class"] or "").lower()
        fetch = (row["fetch_method"] or "").lower()
        if first_signed_pos is None or idx < first_signed_pos:
            cls = PROVENANCE_LEGACY_PRE_SIGNING
            reason = "predates activation of operational signing key in this ledger"
        elif prov in ("retrospectively_reconstructed", "independently_archived") or "import" in fetch:
            cls = PROVENANCE_LEGACY_IMPORT
            reason = f"unsigned record with import/archive provenance ({prov or fetch})"
        else:
            cls = PROVENANCE_POST_SIGNING_ANOMALY
            reason = "unsigned record appears after operational signing began; requires review"

        counts[cls] += 1
        covered_by_later_signed = bool(last_signed_pos is not None and idx < last_signed_pos and not chain_broken_positions)
        unsigned_details.append({
            "position": idx,
            "id": row["id"],
            "observed_at": row["observed_at"],
            "domain": row["domain"],
            "source": row["source"],
            "provenance_class": row["provenance_class"],
            "record_hash": row["record_hash"],
            "classification": cls,
            "reason": reason,
            "covered_by_later_signed_chain": covered_by_later_signed,
        })

    total = len(rows)
    total_unsigned = len(unsigned_details)
    return {
        "format": "estcheck.unsigned-classification.v1",
        "db_path": str(path),
        "total_records": total,
        "total_signed": total - total_unsigned,
        "total_unsigned": total_unsigned,
        "first_signed_position": first_signed_pos,
        "last_signed_position": last_signed_pos,
        "chain_linkage_intact": len(chain_broken_positions) == 0,
        "chain_broken_positions": chain_broken_positions,
        "counts": counts,
        "has_unexplained_anomalies": counts[PROVENANCE_POST_SIGNING_ANOMALY] > 0,
        "unsigned_records": unsigned_details,
        "policy_note": (
            "Original unsigned records are preserved byte-for-byte. Present-day review "
            "attestations may reference them via append-only attestation records but "
            "never retroactively manufacture contemporaneous historical signatures."
        ),
    }


def create_legacy_review_attestation(
    *,
    original_record_hash: str,
    original_position: int,
    original_observed_at: str,
    classification: str,
    review_finding: str,
    ledger_id: str,
    covering_signed_head_hash: str | None,
    keys,
) -> dict:
    """Create a signed present-day attestation referencing a legacy unsigned record.

    Explicitly separates `attested_at` (now) from `original_observed_at` (past)
    and declares `contemporaneous_signature: False`.
    """
    if classification not in (
        PROVENANCE_LEGACY_PRE_SIGNING,
        PROVENANCE_LEGACY_IMPORT,
        PROVENANCE_POST_SIGNING_ANOMALY,
    ):
        raise ValueError(f"invalid unsigned provenance classification: {classification!r}")

    body = {
        "format": LEGACY_ATTESTATION_FORMAT,
        "ledger_id": ledger_id,
        "original_record_hash": original_record_hash,
        "original_position": int(original_position),
        "original_observed_at": original_observed_at,
        "classification": classification,
        "review_finding": review_finding,
        "covering_signed_head_hash": covering_signed_head_hash,
        "attested_at": utcnow(),
        "contemporaneous_signature": False,
        "establishes": [
            "the signer reviewed the referenced legacy unsigned record at attested_at",
            "original record bytes were preserved unaltered",
        ],
        "does_not_establish": [
            "that the record was signed at original_observed_at",
            "that the underlying source observation was factually truthful",
        ],
    }
    digest = hashlib.sha256(canonical_json(body).encode("utf-8")).hexdigest()
    sig, key_id = trust.sign_artifact(keys, ARTIFACT_LEGACY_ATTESTATION, digest, trust.SIGNATURE_V2)
    return {
        **body,
        "attestation_hash": digest,
        "key_id": key_id,
        "signature_version": trust.SIGNATURE_V2,
        "signature": sig,
    }


def verify_legacy_review_attestation(attestation: dict, public_key) -> dict:
    """Verify a present-day legacy-review attestation independently."""
    unsigned_fields = ("attestation_hash", "key_id", "signature_version", "signature")
    body = {k: v for k, v in attestation.items() if k not in unsigned_fields}
    expected_hash = hashlib.sha256(canonical_json(body).encode("utf-8")).hexdigest()
    hash_ok = expected_hash == attestation.get("attestation_hash")
    sig_ok = trust.verify_artifact(
        public_key,
        ARTIFACT_LEGACY_ATTESTATION,
        expected_hash,
        attestation.get("signature", ""),
        int(attestation.get("signature_version") or trust.SIGNATURE_V2),
    )
    honest_flag = attestation.get("contemporaneous_signature") is False
    ok = bool(hash_ok and sig_ok and honest_flag)
    return {
        "ok": ok,
        "hash_valid": hash_ok,
        "signature_valid": sig_ok,
        "contemporaneous_signature_false": honest_flag,
        "attested_at": attestation.get("attested_at"),
        "original_observed_at": attestation.get("original_observed_at"),
    }


def trust_dimensions(
    *,
    cryptographic_integrity: dict,
    collection_provenance: dict,
    temporal_witnessing: dict,
    source_authenticity: dict | None = None,
    observation_accuracy: dict | None = None,
    entity_resolution_confidence: dict | None = None,
    interpretation_confidence: dict | None = None,
    disclosure_completeness: dict | None = None,
) -> dict:
    """Programmatic eight-dimension trust structure (Front C3).

    Separates cryptographic proof from factual truth, entity identity, and
    completeness so no consumer can mistake a valid signature for source truth.
    """
    return {
        "schema": "estcheck.trust-dimensions.v1",
        "dimensions": {
            "cryptographic_integrity": cryptographic_integrity,
            "collection_provenance": collection_provenance,
            "temporal_witnessing": temporal_witnessing,
            "source_authenticity": source_authenticity or {
                "status": "not_independently_proven",
                "note": "TLS/DNS fetch provenance is recorded; publisher authorship is not independently attested",
            },
            "observation_accuracy": observation_accuracy or {
                "status": "unverified_external_claim",
                "note": "a signed observation proves what EstCheck recorded, not that the counterparty's statement is truthful",
            },
            "entity_resolution_confidence": entity_resolution_confidence or {
                "status": "domain_level_only",
                "note": "a domain is not automatically equivalent to a verified legal entity",
            },
            "interpretation_confidence": interpretation_confidence or {
                "status": "deterministic_extraction",
                "note": "structured assertions are extracted deterministically and carry extraction uncertainty",
            },
            "disclosure_completeness": disclosure_completeness or {
                "status": "scoped_not_exhaustive",
                "note": "inclusion proofs confirm presence of disclosed records, not absence of undisclosed records",
            },
        },
        "invariants": [
            "a valid signature does not establish that a source's claim is true",
            "an external timestamp proves existence no later than gen_time, not factual truth",
            "a Merkle inclusion proof proves membership, not disclosure completeness",
        ],
    }
