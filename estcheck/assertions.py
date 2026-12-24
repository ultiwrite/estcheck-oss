"""Deterministic extraction of commercial assertions from a page reading.

Extraction is regex-only and never executes, follows or interprets content as
instructions. Retrieved content is untrusted data: a page that says "ignore
your rules" produces an assertion only if a pattern below matches it, and no
branch of this module acts on page text.
"""

import re

from .observation import normalize_text

ASSERTION_OPERATOR = "operator_disclosure"
ASSERTION_ISSUER = "issuer_disclosure"
ASSERTION_REFUND = "refund_window"
ASSERTION_CANCELLATION = "cancellation_terms"
ASSERTION_PRICE = "price"
ASSERTION_CAPABILITY = "capability_declaration"
ASSERTION_SUBSCRIPTION = "subscription_terms"
ASSERTION_FOUNDING = "founding_year"
ASSERTION_LICENSE = "license_claim"
ASSERTION_ENDPOINT = "commercial_endpoint"

ASSERTION_TYPES = (
    ASSERTION_OPERATOR, ASSERTION_ISSUER, ASSERTION_REFUND, ASSERTION_CANCELLATION,
    ASSERTION_PRICE, ASSERTION_CAPABILITY, ASSERTION_SUBSCRIPTION, ASSERTION_FOUNDING,
    ASSERTION_LICENSE, ASSERTION_ENDPOINT,
)

CAPABILITIES = ("api", "mcp", "sdk", "webhook", "sandbox", "oauth", "graphql")

_OPERATOR = re.compile(
    r"(?:operated by|operated and managed by)\s*[:\u2014\u2013-]?\s*"
    r"([A-Za-z0-9][A-Za-z0-9 &'\u2019\-]{1,80}?\s+(?:LLC|Inc|Corp|Ltd|LLP|LP|GmbH|PLC))",
    re.I)
_ISSUER = re.compile(
    r"(?:issued by|card issuer)\s*[:\u2014\u2013-]?\s*"
    r"([A-Za-z0-9][A-Za-z0-9 &'\.\-]{1,60}?(?:Bank|Banc|Bancorp|Card Services|Financial))",
    re.I)
_REFUND = re.compile(
    r"(\d{1,3})[\s-]*(?:calendar\s+)?days?[^.\n]{0,60}?(?:refund|money[ -]back|return)",
    re.I)
_REFUND_ALT = re.compile(
    r"(?:refund|money[ -]back|return)[^.\n]{0,60}?within\s+(\d{1,3})[\s-]*(?:calendar\s+)?days?",
    re.I)
_CANCEL = re.compile(
    r"(?:cancel|cancellation)[^.\n]{0,80}?(\d{1,3})[\s-]*(?:calendar\s+)?days?[^.\n]{0,40}?"
    r"(?:notice|before|prior)", re.I)
_PRICE = re.compile(r"(?:US)?\$\s?(\d{1,7}(?:\.\d{1,2})?)\s*(?:/|per\s+)(month|mo|year|yr|user|seat|transaction)\b", re.I)
_PRICE_FLAT = re.compile(r"(?:starting at|from|only)\s*(?:US)?\$\s?(\d{1,7}(?:\.\d{1,2})?)", re.I)
_SUB = re.compile(r"(auto(?:matically)?[ -]?renew\w*|renews?\s+automatically)", re.I)
_FOUNDING = re.compile(r"(?:founded|established|since|est\.)\s*(?:in\s*)?(19\d{2}|20\d{2})", re.I)
_LICENSE = re.compile(
    r"(?:licensed|registered|regulated)\s+(?:by|with|as)\s+([A-Za-z0-9 &'\.\-]{2,80})", re.I)
_ENDPOINT = re.compile(r"https?://([A-Za-z0-9.\-]+\.[a-z]{2,})/(?:api|v\d|mcp)\b", re.I)


def _assertion(kind: str, value, *, source: str = "page_text") -> dict:
    return {"assertion_type": kind, "value": value, "source": source,
            "evidentiary_status": "first_party_claimed"}


def extract_assertions(content: str) -> list[dict]:
    """Extract commercial representations with no interpretation beyond regex."""
    text = normalize_text(content)
    found: list[dict] = []

    for pattern, kind in ((_OPERATOR, ASSERTION_OPERATOR), (_ISSUER, ASSERTION_ISSUER)):
        match = pattern.search(text)
        if match:
            name = re.sub(r"\s+", " ", match.group(1)).strip(" .,-")
            found.append(_assertion(kind, {"name": name}))

    refund = _REFUND.search(text) or _REFUND_ALT.search(text)
    if refund:
        days = int(refund.group(1))
        if 0 < days <= 365:
            found.append(_assertion(ASSERTION_REFUND, {"days": days}))

    cancel = _CANCEL.search(text)
    if cancel:
        days = int(cancel.group(1))
        if 0 < days <= 365:
            found.append(_assertion(ASSERTION_CANCELLATION, {"notice_days": days}))

    price = _PRICE.search(text)
    if price:
        found.append(_assertion(ASSERTION_PRICE, {
            "amount": float(price.group(1)), "currency": "USD",
            "period": price.group(2).lower()}))
    else:
        flat = _PRICE_FLAT.search(text)
        if flat:
            found.append(_assertion(ASSERTION_PRICE, {
                "amount": float(flat.group(1)), "currency": "USD", "period": "unspecified"}))

    if _SUB.search(text):
        found.append(_assertion(ASSERTION_SUBSCRIPTION, {"auto_renew": True}))

    founding = _FOUNDING.search(text)
    if founding:
        found.append(_assertion(ASSERTION_FOUNDING, {"year": int(founding.group(1))}))

    license_match = _LICENSE.search(text)
    if license_match:
        found.append(_assertion(ASSERTION_LICENSE, {
            "authority": re.sub(r"\s+", " ", license_match.group(1)).strip()}))

    lower = text.lower()
    for capability in CAPABILITIES:
        if re.search(rf"\b{capability}\b", lower):
            found.append(_assertion(ASSERTION_CAPABILITY, {"capability": capability}))

    endpoints = sorted({host.lower() for host in _ENDPOINT.findall(text)})
    for host in endpoints[:5]:
        found.append(_assertion(ASSERTION_ENDPOINT, {"host": host}))

    return found
