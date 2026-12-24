"""Temporal semantics for the commercial facts EstCheck records.

The four process clocks T1-T4 (observation, issuance, delivery, decision) are
defined by the receipt layer and are not redefined here. What this module adds
is the timing of the *commercial fact itself*: when the underlying event
occurred, when a source asserted it, when a representation says it applies, and
how uncertain each of those is.

Nothing here substitutes one clock for another. An observation retrieved today
may describe an event from years ago. A policy published today may become
effective next month. A representation may have expired while remaining
retrievable. An unknown occurrence time stays unknown.
"""

import re

from . import config

TEMPORAL_VERSION = 1

PRECISION_EXACT = "exact"
PRECISION_DAY = "day"
PRECISION_MONTH = "month"
PRECISION_YEAR = "year"
PRECISION_UNKNOWN = "unknown"
PRECISIONS = (PRECISION_EXACT, PRECISION_DAY, PRECISION_MONTH, PRECISION_YEAR, PRECISION_UNKNOWN)

APPLICABLE = "applicable"
NOT_YET_EFFECTIVE = "not_yet_effective"
EXPIRED = "expired"
UNKNOWN = "unknown"
NO_STATED_PERIOD = "no_stated_period"

CURRENT = "current"
STALE = "stale"
CURRENCY_UNKNOWN = "unknown"

MAX_UNCERTAINTY_NOTES = 10
MAX_NOTE_LENGTH = 240

_TIMESTAMP_FIELDS = ("event_time", "assertion_time", "publication_time",
                     "retrieval_time", "applicable_from", "applicable_to",
                     "expires_at")


def _note(value: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError("temporal uncertainty note must not be empty")
    if len(text) > MAX_NOTE_LENGTH:
        raise ValueError(f"temporal uncertainty note exceeds {MAX_NOTE_LENGTH} characters")
    return text


def build_temporal(
    *,
    event_time: str | None = None,
    event_precision: str | None = None,
    assertion_time: str | None = None,
    publication_time: str | None = None,
    retrieval_time: str | None = None,
    applicable_from: str | None = None,
    applicable_to: str | None = None,
    expires_at: str | None = None,
    uncertainty: list[str] | None = None,
    note: str | None = None,
) -> dict:
    """Build a validated temporal block.

    Every timestamp is optional. A caller that cannot legitimately establish a
    timestamp must omit it rather than pass an approximation: the omission is
    the fact the model records.
    """
    block = {"temporal_version": TEMPORAL_VERSION}
    for field in _TIMESTAMP_FIELDS:
        value = locals()[field]
        block[field] = config.validate_timestamp(value, field) if value else None

    if event_time is None:
        precision = event_precision or PRECISION_UNKNOWN
        if precision != PRECISION_UNKNOWN:
            raise ValueError("event_precision requires an event_time")
    else:
        precision = event_precision or PRECISION_EXACT
        if precision == PRECISION_UNKNOWN:
            raise ValueError("event_precision 'unknown' contradicts a known event_time")
    if precision not in PRECISIONS:
        raise ValueError(f"unknown event_precision: {precision!r}")
    block["event_precision"] = precision

    if block["applicable_from"] and block["applicable_to"] \
            and block["applicable_to"] < block["applicable_from"]:
        raise ValueError("applicable_to precedes applicable_from")

    notes = list(uncertainty or [])
    if len(notes) > MAX_UNCERTAINTY_NOTES:
        raise ValueError(f"at most {MAX_UNCERTAINTY_NOTES} uncertainty notes are accepted")
    block["uncertainty"] = [_note(item) for item in notes]
    block["note"] = _note(note) if note else None

    if block["event_time"] and block["retrieval_time"] \
            and block["event_time"] == block["retrieval_time"]:
        block["uncertainty"].append(
            "event_time and retrieval_time are identical; equality alone does not establish "
            "that the event occurred at retrieval time")
    return block


def validate_temporal(block: dict) -> dict:
    """Validate a temporal block read back from storage or an external artifact."""
    if not isinstance(block, dict):
        raise ValueError("temporal block must be an object")
    version = int(block.get("temporal_version") or 0)
    if version < 1:
        raise ValueError("temporal block is missing a version")
    for field in _TIMESTAMP_FIELDS:
        value = block.get(field)
        if value:
            config.validate_timestamp(value, field)
    precision = block.get("event_precision") or PRECISION_UNKNOWN
    if precision not in PRECISIONS:
        raise ValueError(f"unknown event_precision: {precision!r}")
    if block.get("event_time") and precision == PRECISION_UNKNOWN:
        raise ValueError("event_precision 'unknown' contradicts a known event_time")
    if not block.get("event_time") and precision != PRECISION_UNKNOWN:
        raise ValueError("event_precision requires an event_time")
    uncertainty = block.get("uncertainty") or []
    if not isinstance(uncertainty, list) or len(uncertainty) > MAX_UNCERTAINTY_NOTES:
        raise ValueError("temporal uncertainty must be a bounded list")
    for item in uncertainty:
        _note(item)
    return block


def applicability_at(block: dict, at: str) -> dict:
    """Did the representation claim to govern `at`?

    Returns a status plus the reason. `no_stated_period` is not the same as
    `applicable`: a page with no effective dates does not claim to govern any
    particular period, and it does not claim not to.
    """
    at = config.validate_timestamp(at, "at")
    validate_temporal(block)
    start, end, expires = block.get("applicable_from"), block.get("applicable_to"), block.get("expires_at")
    if start and at < start:
        return {"status": NOT_YET_EFFECTIVE, "at": at,
                "reason": f"applicable_from is {start}"}
    if end and at > end:
        return {"status": EXPIRED, "at": at,
                "reason": f"applicable_to was {end}"}
    if expires and at >= expires:
        return {"status": EXPIRED, "at": at,
                "reason": f"expires_at was {expires}"}
    if start or end or expires:
        return {"status": APPLICABLE, "at": at,
                "reason": "inside the stated period" if (start or end) else "within expiry"}
    return {"status": NO_STATED_PERIOD, "at": at,
            "reason": "the representation states no applicable period"}


def currency(block: dict, now: str, max_age_days: int) -> dict:
    """Freshness of the retrieval, never of the underlying event.

    A freshly retrieved page describing a 2019 policy is current evidence about
    2019; it is not evidence about today's policy terms, which is what
    applicability_at answers separately.
    """
    validate_temporal(block)
    retrieved = block.get("retrieval_time") or block.get("assertion_time")
    if not retrieved:
        return {"status": CURRENCY_UNKNOWN, "age_days": None,
                "reason": "no retrieval time is recorded"}
    import time as _time
    def parse(ts):
        return _time.mktime(_time.strptime(ts, config.TIMESTAMP_FORMAT))
    age_days = (parse(now) - parse(retrieved)) / 86400.0
    if age_days < 0:
        return {"status": CURRENCY_UNKNOWN, "age_days": round(age_days, 3),
                "reason": "retrieval time is in the future relative to the comparison instant"}
    status = CURRENT if age_days <= max_age_days else STALE
    return {"status": status, "age_days": round(age_days, 3),
            "max_age_days": max_age_days, "retrieved_at": retrieved}


def describe(block: dict) -> str:
    """Human-readable temporal statement used in reports and receipts."""
    validate_temporal(block)
    parts = []
    if block.get("event_time"):
        parts.append(f"event {block['event_time']} (precision {block['event_precision']})")
    else:
        parts.append("event time unknown")
    if block.get("assertion_time"):
        parts.append(f"asserted {block['assertion_time']}")
    if block.get("retrieval_time"):
        parts.append(f"retrieved {block['retrieval_time']}")
    if block.get("applicable_from") or block.get("applicable_to"):
        parts.append("applies {0} to {1}".format(block.get("applicable_from") or "unknown",
                                                 block.get("applicable_to") or "open"))
    if block.get("expires_at"):
        parts.append(f"expires {block['expires_at']}")
    if block.get("uncertainty"):
        parts.append("uncertainty: " + "; ".join(block["uncertainty"]))
    return "; ".join(parts)


def from_page(content: str, retrieved_at: str) -> dict:
    """Best-effort temporal block for a page reading.

    The event time is deliberately left unknown: a page states when it applies,
    not when the policy was actually adopted. Datable effective/expiry language
    is placed in the applicable period, where it belongs.
    """
    from .observation import normalize_text
    text = normalize_text(content)
    start = _date_after(text, r"effective(?:\s+(?:as\s+of|on|from))?")
    end = _date_after(text, r"(?:valid|applies)\s+(?:until|through)")
    expires = _date_after(text, r"(?:expires|expiry|expiration)(?:\s+(?:on|date))?")
    return build_temporal(
        assertion_time=retrieved_at,
        retrieval_time=retrieved_at,
        applicable_from=start,
        applicable_to=end,
        expires_at=expires,
        uncertainty=["event occurrence time is not stated by the page"] if start else
                    ["no effective or applicable period is stated by the page"],
    )


_MONTHS = {name: index for index, name in enumerate(
    ("january", "february", "march", "april", "may", "june", "july",
     "august", "september", "october", "november", "december"), start=1)}


def _date_after(text: str, label_pattern: str) -> str | None:
    label = re.search(label_pattern, text, re.I)
    if not label:
        return None
    window = text[label.end():label.end() + 60]
    iso = re.search(r"\b(20\d{2})-(\d{2})-(\d{2})\b", window)
    if iso:
        return f"{iso.group(1)}-{iso.group(2)}-{iso.group(3)}T00:00:00Z"
    named = re.search(r"\b(" + "|".join(_MONTHS) + r")\s+(\d{1,2}),?\s+(20\d{2})\b", window, re.I)
    if named:
        month = _MONTHS[named.group(1).lower()]
        return f"{named.group(3)}-{month:02d}-{int(named.group(2)):02d}T00:00:00Z"
    return None
