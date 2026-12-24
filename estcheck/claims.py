import re
from html import unescape

ISSUER_PATTERNS = [
    r"(?:issued by|issuer)\s*[:\-]?\s*([A-Z][A-Za-z&\.\' ]{2,60}(?:Bank|Banc|Bancorp|Card Services|Financial))",
    r"([A-Z][A-Za-z&\.\' ]{2,60}Bank)\s+(?:is the issuer|issued by)",
    r"cards?\s+(?:are\s+)?issued by\s+([A-Z][A-Za-z&\.\' ]{2,60})",
]
FOUNDING_PATTERNS = [
    r"(?:founded|established|since|est\.)\s*(?:in\s*)?(19\d{2}|20\d{2})",
    r"(\d{4})\s*[–—-]\s*(?:present|today|now)",
]
FEE_PATTERNS = [
    r"(\d+(?:\.\d{1,2})?)\s*%\s*(?:fee|service fee|processing fee)",
    r"\$\s*(\d+(?:\.\d{2})?)\s*(?:fee|per transaction|activation fee)",
]
ADDRESS_PATTERNS = [
    r"(\d{2,6}\s+[A-Z][A-Za-z0-9\.\' ]{3,60},\s*[A-Z]{2}\s+\d{5}(?:-\d{4})?)",
]
OPERATOR_PATTERNS = [
    r"(?:operated by|operated and managed by)\s*([A-Z][A-Za-z0-9&\.\-']{2,40}(?:\s+[A-Z][A-Za-z0-9&\.\-']{2,40}){0,3})",
    r"([A-Z][A-Za-z0-9&\.\-]{2,40}(?:\s+[A-Z][A-Za-z0-9&\.\-]{2,40}){0,3}\s+(?:LLC|Inc\.?|Corp\.?|Ltd\.?|GmbH|S\.A\.))",
]
EXPLICIT_OPERATOR = re.compile(
    r"(?:^|[.!?]\s+)(?:(?:this|the) (?:website|site|store|platform) is )?"
    r"(?:operated by|operated and managed by)\s*[:—–-]?\s*"
    r"([A-Za-z0-9][A-Za-z0-9 &'’\-]{0,100}?\s+(?:LLC|Inc|Corp|Ltd|LLP|LP|GmbH))"
    r"(?=\s*[,.!?;]|$)",
    re.IGNORECASE,
)

UCP_PATTERNS = [
    r"/\.well-known/ucp",
    r"ucp[-_ ]?profile",
]


def _first(patterns, text):
    for p in patterns:
        m = re.search(p, text, re.IGNORECASE)
        if m:
            return re.sub(r"\s+", " ", m.group(1)).strip()
    return None


def _visible_text(html: str) -> str:
    text = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html, flags=re.S | re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text)


def explicit_operators(html: str) -> list[str]:
    html = re.sub(r"<!--.*?-->", " ", html, flags=re.S)
    blocks = re.sub(r"</(?:p|div|li|footer|section|h[1-6])\s*>|<br\b[^>]*>", ". ", html, flags=re.I)
    text = re.sub(r"\s+", " ", unescape(_visible_text(blocks))).strip()
    return EXPLICIT_OPERATOR.findall(text)


def extract_claims(html: str, domain: str) -> dict:
    text = _visible_text(html)
    claims = {
        "domain": domain,
        "claimed_issuer": _first(ISSUER_PATTERNS, text),
        "claimed_founding_year": _first(FOUNDING_PATTERNS, text),
        "claimed_fees": _first(FEE_PATTERNS, text),
        "claimed_address": _first(ADDRESS_PATTERNS, text),
        "claimed_operator": _first(OPERATOR_PATTERNS, text),
        "mentions_ucp": bool(re.search(r"ucp", text, re.IGNORECASE)),
    }
    return claims


def extract_ucp_profile(html: str, domain: str) -> dict:
    text = re.sub(r"<[^>]+>", " ", html)
    return {
        "domain": domain,
        "ucp_detected": bool(re.search(r"\.well-known/ucp|ucp[-_ ]?profile|agent.?commerce", text, re.IGNORECASE)),
        "key_ids": re.findall(r'"(?:key_?id|kid)"\s*:\s*"([^"]{8,128})"', text),
        "payment_handlers": re.findall(r'"(?:payment_?handler|handler)"\s*:\s*"([^"]{3,200})"', text),
        "endpoints": sorted(set(re.findall(r'https?://([A-Za-z0-9.-]+\.[a-z]{2,})', text))),
    }
