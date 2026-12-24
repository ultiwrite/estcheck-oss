"""Canonical observation objects.

A retrieval is not an observation, and an observation is not a commercial
assertion. This module keeps those apart so that a failed fetch can never be
read as a business disappearing, and a successful fetch can never be read as
every statement on the page being true.

The seven objects:

    retrieval_attempt   what EstCheck did, and what the source answered
    retrieved_content   the bytes, or a permitted excerpt, with digests
    observation         one normalized source reading, tied to a ledger record
    assertion           one commercial representation extracted from a reading
    evidence            the signed record a consumer can rely on
    change_event        a difference between two readings, classified
    artifact            an issued, signed verification product

Only `evidence` is signed by the collector. Everything else describes or
interprets it.
"""

import hashlib
import html as html_mod
import re

from . import structure, temporal

NORMALIZATION_VERSION = "estcheck-normalize-1"
DIGEST_ALGORITHM = "sha256"

AVAILABILITY_STORED = "stored"
AVAILABILITY_EXCERPT = "excerpt"
AVAILABILITY_DIGEST_ONLY = "digest_only"
AVAILABILITY_DELETED = "deleted"

ACCESS_PUBLIC = "public"
ACCESS_TENANT_PRIVATE = "tenant_private"
ACCESS_RESTRICTED = "restricted"
ACCESS_CLASSES = (ACCESS_PUBLIC, ACCESS_TENANT_PRIVATE, ACCESS_RESTRICTED)

RETENTION_STANDARD = "standard"
RETENTION_EXTENDED = "extended"
RETENTION_MINIMAL = "minimal"
RETENTION_CLASSES = (RETENTION_STANDARD, RETENTION_EXTENDED, RETENTION_MINIMAL)

LICENSE_PUBLIC_OBSERVATION = "public_observation"
LICENSE_PERMITTED_EXCERPT = "permitted_excerpt"
LICENSE_LINK_ONLY = "link_only"
LICENSE_DIGEST_ONLY = "digest_only"
LICENSE_CLASSES = (LICENSE_PUBLIC_OBSERVATION, LICENSE_PERMITTED_EXCERPT,
                   LICENSE_LINK_ONLY, LICENSE_DIGEST_ONLY)

MAX_EXCERPT_CHARS = 20000

_SCRIPT = re.compile(r"<script\b.*?</script>|<style\b.*?</style>|<!--.*?-->", re.S | re.I)
_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")
_TRACKING = re.compile(r"[?&](utm_[a-z]+|gclid|fbclid|mc_[a-z]+|ref|source)=[^&\s\"']*", re.I)


def digest_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def digest_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def normalize_text(content: str) -> str:
    """Deterministic normalization used for change detection.

    Strips scripts, styles, comments, markup, tracking parameters and
    whitespace variance. It deliberately does not lowercase or stem: that
    would hide real wording changes such as a narrowed refund window.
    """
    if not isinstance(content, str):
        raise ValueError("content must be text")
    stripped = _SCRIPT.sub(" ", content)
    stripped = _TAG.sub(" ", stripped)
    stripped = html_mod.unescape(stripped)
    stripped = _TRACKING.sub("", stripped)
    return _WS.sub(" ", stripped).strip()


def raw_digest(content: str | bytes) -> str:
    if isinstance(content, str):
        return digest_text(content)
    if isinstance(content, bytes):
        return digest_bytes(content)
    raise ValueError("content must be text or bytes")


def normalized_digest(content: str) -> str:
    return digest_text(normalize_text(content))


def semantic_digest(assertions: list[dict]) -> str:
    """Digest of the extracted commercial representations, order-stable.

    Two pages with identical layout but different terms produce different
    semantic digests; two pages with different layout but identical terms
    produce the same one.
    """
    from .ledger import canonical_json
    normalized = sorted(
        ({"type": a.get("assertion_type"), "value": a.get("value")} for a in assertions),
        key=lambda item: (str(item["type"]), canonical_json(item["value"])))
    return digest_text(canonical_json(normalized))


def content_record(
    content: str,
    *,
    content_type: str = "text/html",
    access_class: str = ACCESS_PUBLIC,
    retention_class: str = RETENTION_STANDARD,
    license_class: str = LICENSE_PERMITTED_EXCERPT,
    assertions: list[dict] | None = None,
    excerpt_chars: int = 4000,
) -> dict:
    """Build the content object stored alongside an observation.

    The raw digest is always recorded. The body is stored only as a bounded
    excerpt under a stated licence and retention class; `digest_only` is the
    correct choice when retention is not permitted.
    """
    if access_class not in ACCESS_CLASSES:
        raise ValueError(f"unknown access_class: {access_class!r}")
    if retention_class not in RETENTION_CLASSES:
        raise ValueError(f"unknown retention_class: {retention_class!r}")
    if license_class not in LICENSE_CLASSES:
        raise ValueError(f"unknown license_class: {license_class!r}")
    normalized = normalize_text(content)
    rendered = structure.render(content)
    availability = AVAILABILITY_EXCERPT
    body = None
    body_format = None
    truncated = False
    if license_class == LICENSE_LINK_ONLY or retention_class == RETENTION_MINIMAL:
        availability = AVAILABILITY_DIGEST_ONLY
    else:
        kept = max(0, min(int(excerpt_chars), MAX_EXCERPT_CHARS))
        body = rendered[:kept]
        body_format = structure.RENDER_VERSION
        truncated = len(rendered) > kept
    return {
        "digest_algorithm": DIGEST_ALGORITHM,
        "raw_digest": raw_digest(content),
        "normalized_digest": digest_text(normalized),
        "semantic_digest": semantic_digest(assertions or []),
        "canonicalization_version": NORMALIZATION_VERSION,
        "content_type": content_type,
        "availability": availability,
        "body": body,
        "body_format": body_format,
        "body_truncated": truncated,
        "rendered_length": len(rendered),
        "byte_length": len(content.encode("utf-8")),
        "normalized_length": len(normalized),
        "retention_class": retention_class,
        "access_class": access_class,
        "license_class": license_class,
    }


def verify_content(record: dict, content: str) -> dict:
    """Recompute every digest and report each property separately.

    A matching raw digest establishes that these bytes are the bytes recorded.
    It establishes nothing about whether the source was truthful.
    """
    normalized = normalize_text(content)
    checks = {
        "raw_digest_matches": digest_text(content) == record.get("raw_digest"),
        "normalized_digest_matches": digest_text(normalized) == record.get("normalized_digest"),
        "algorithm_supported": record.get("digest_algorithm") == DIGEST_ALGORITHM,
        "canonicalization_supported": record.get("canonicalization_version") == NORMALIZATION_VERSION,
    }
    return {
        "content_present": True,
        "checks": checks,
        "content_digest_valid": all(checks.values()),
        "trust_note": ("a digest proves these bytes are the bytes recorded; it does not prove "
                       "the source told the truth or that the source was authentic"),
    }


def deleted_tombstone(record: dict, reason: str) -> dict:
    """Retain integrity metadata while honouring a deletion obligation."""
    if not str(reason or "").strip():
        raise ValueError("a deletion reason is required")
    kept = {key: record.get(key) for key in
            ("digest_algorithm", "raw_digest", "normalized_digest", "semantic_digest",
             "canonicalization_version", "content_type", "byte_length",
             "retention_class", "license_class")}
    kept["availability"] = AVAILABILITY_DELETED
    kept["access_class"] = ACCESS_RESTRICTED
    kept["body"] = None
    kept["deletion_reason"] = str(reason)[:240]
    return kept
