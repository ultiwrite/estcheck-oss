import os
import pathlib
import time
import unicodedata

DEFAULT_HOME = pathlib.Path(os.environ.get("ESTCHECK_HOME", ".")).resolve()

DB_NAME = "ledger.db"
KEYS_DIR = "keys"
ANCHOR_DIR = "anchors"
DAILY_LOG = "daily.log"
ANCHORS_LOG = "anchors.log"

VERDICT_COHERENT = "COHERENT"
VERDICT_INCOHERENT = "INCOHERENT"
VERDICT_INSUFFICIENT = "INSUFFICIENT COSTLY EVIDENCE"

PROVENANCE_LIVE = "live_observed"
PROVENANCE_ARCHIVED = "independently_archived"
PROVENANCE_RETROSPECTIVE = "retrospectively_reconstructed"

EVIDENCE_QUALITY = ("registry", "log", "web", "web_botwalled", "profile")

SEVERITY_COSMETIC = "cosmetic"
SEVERITY_MATERIAL = "material"

METHODOLOGY_VERSION = "estcheck-methodology-1.0"
RECEIPT_SCHEMA_VERSION = 1
RECEIPT_DISCLAIMER = (
    "This receipt documents the evidence available at assessment time and the defined process followed. "
    "It does not guarantee counterparty performance, payment safety, fulfillment, solvency, or future behavior, "
    "and it is not a transfer or assumption of liability."
)


TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def normalize_domain(domain: str) -> str:
    """One rendered name has exactly one stored form.

    Case folding alone is not enough: the same domain can arrive composed or
    decomposed from different sources, which would otherwise create two
    distinct ledgers for one counterparty. NFC normalization collapses them
    before any hash is computed.
    """
    return unicodedata.normalize("NFC", str(domain or "").strip().lower())


def validate_timestamp(value: str, field: str = "timestamp") -> str:
    """Accept only a canonical UTC instant; anything else is rejected.

    A timestamp that cannot be parsed would otherwise be stored verbatim and
    later sorted as an opaque string, which is how observation order and
    tenure arithmetic silently drift.
    """
    text = str(value or "")
    try:
        parsed = time.strptime(text, TIMESTAMP_FORMAT)
    except ValueError as exc:
        raise ValueError(f"{field} must be a UTC timestamp like 2026-12-12T00:00:00Z") from exc
    if time.strftime(TIMESTAMP_FORMAT, parsed) != text:
        raise ValueError(f"{field} must be a canonical UTC timestamp")
    return text


def utcnow() -> str:
    return time.strftime(TIMESTAMP_FORMAT, time.gmtime())


def home() -> pathlib.Path:
    return DEFAULT_HOME


def db_path() -> pathlib.Path:
    return home() / DB_NAME


def keys_dir() -> pathlib.Path:
    p = home() / KEYS_DIR
    p.mkdir(parents=True, exist_ok=True)
    return p


def anchor_dir() -> pathlib.Path:
    p = home() / ANCHOR_DIR
    p.mkdir(parents=True, exist_ok=True)
    return p
