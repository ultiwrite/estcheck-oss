"""Canonical verdict vocabulary and decision-state classification.

Presentation strings differ between the domain receipt and the website-operator
case receipt. What must never differ is how the underlying state is interpreted.
Every module asks this module instead of comparing literal strings, and an
unrecognised verdict is a distinct state that cannot be accepted.
"""

from . import config

DOMAIN_COHERENT = config.VERDICT_COHERENT
DOMAIN_INCOHERENT = config.VERDICT_INCOHERENT
DOMAIN_INSUFFICIENT = config.VERDICT_INSUFFICIENT

CASE_NAME_COMPLETE = "NAME CHECK COMPLETE"
CASE_REVIEW_REQUIRED = "REVIEW REQUIRED"
CASE_CROSS_CHECK_REQUIRED = "CROSS CHECK REQUIRED"
CASE_INSUFFICIENT = "INSUFFICIENT EVIDENCE"

DOMAIN_VERDICTS = frozenset({DOMAIN_COHERENT, DOMAIN_INCOHERENT, DOMAIN_INSUFFICIENT})
CASE_VERDICTS = frozenset({CASE_NAME_COMPLETE, CASE_REVIEW_REQUIRED,
                           CASE_CROSS_CHECK_REQUIRED, CASE_INSUFFICIENT})
ALL_VERDICTS = DOMAIN_VERDICTS | CASE_VERDICTS

DEFAULT_CASE_REVIEW_DISPOSITION = "renew review escalation"

STATE_SUFFICIENT_COHERENT = "sufficient_coherent"
STATE_SUFFICIENT_INCOHERENT = "sufficient_incoherent"
STATE_INSUFFICIENT = "insufficient"
STATE_UNKNOWN = "unknown"

ABSTENTIONS = frozenset({DOMAIN_INSUFFICIENT, CASE_INSUFFICIENT})

ACCEPTING_DISPOSITIONS = frozenset({"accepted", "approved"})

RECEIPT_TYPES = {
    "domain_evidence": DOMAIN_VERDICTS,
    "case_website_operator": CASE_VERDICTS,
}


def is_known(verdict) -> bool:
    return isinstance(verdict, str) and verdict in ALL_VERDICTS


def is_abstention(verdict) -> bool:
    return isinstance(verdict, str) and verdict in ABSTENTIONS


def state_of(verdict) -> str:
    if not is_known(verdict):
        return STATE_UNKNOWN
    if verdict in ABSTENTIONS:
        return STATE_INSUFFICIENT
    if verdict == DOMAIN_INCOHERENT:
        return STATE_SUFFICIENT_INCOHERENT
    return STATE_SUFFICIENT_COHERENT


def receipt_type_of(receipt: dict) -> str | None:
    declared = receipt.get("receipt_type")
    if declared in RECEIPT_TYPES:
        return declared
    if declared is not None:
        return None
    if isinstance(receipt.get("case_review"), dict) or receipt.get("verdict") in CASE_VERDICTS:
        return "case_website_operator"
    if receipt.get("verdict") in DOMAIN_VERDICTS:
        return "domain_evidence"
    return None


def verdict_allowed(receipt_type: str | None, verdict) -> bool:
    allowed = RECEIPT_TYPES.get(receipt_type)
    return bool(allowed) and verdict in allowed


def is_accepting(disposition) -> bool:
    return isinstance(disposition, str) and disposition.strip().casefold() in ACCEPTING_DISPOSITIONS


def acceptance_allowed(verdict, disposition) -> tuple[bool, str | None]:
    """Whether a customer disposition may be recorded as an accepted result."""
    if not is_accepting(disposition):
        return True, None
    if is_abstention(verdict):
        return False, "an evidence gap cannot be recorded as an accepted result"
    if not is_known(verdict):
        return False, "an unrecognised verdict cannot be recorded as an accepted result"
    return True, None
