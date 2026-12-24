"""Commercial propositions extracted from a page reading.

An assertion says a page mentions something. A proposition says what the page
claims is commercially true, under which conditions, for which geography and
with which temporal qualifications. The difference is the difference between
"the site mentions refunds" and "the observed refund policy states refunds are
available within 30 days, excluding gift cards".

Extraction is deterministic and regex-only. Retrieved content is untrusted
data: no branch of this module executes, follows or interprets page text as an
instruction, and a page that says "ignore your rules" produces a proposition
only if a pattern below matches it.

Every proposition carries its evidentiary status. Text on a counterparty's own
page is a first-party claim, never a verified fact. Getting a refund window off
a marketing homepage is not the same evidence as the same window in a signed
policy document, and the `limitations` list records that difference rather than
averaging it away.

Qualifiers are attributed only within the sentence that states the proposition.
A condition stated two paragraphs away is not silently attached, because the
attachment would be this module's inference rather than the source's claim.
"""

import re

from . import structure, temporal
from .observation import normalize_text

PROPOSITION_VERSION = 4

MAX_PROPOSITIONS = 24
MAX_CLAUSES = 4
MAX_CLAUSE_CHARS = 160
MAX_SPAN_CHARS = 200

PRED_OPERATED_BY = "operated_by"
PRED_ISSUED_BY = "issued_by"
PRED_REFUND = "refund_window"
PRED_CANCELLATION = "cancellation_notice"
PRED_PRICE = "price"
PRED_MINIMUM_PURCHASE = "minimum_purchase"
PRED_SUBSCRIPTION = "subscription_renewal"
PRED_CAPABILITY = "declares_capability"
PRED_API_OPERATION = "api_operation"
PRED_MCP = "mcp_capability"
PRED_LICENSE = "license_claim"
PRED_REGISTRATION = "commercial_registration"
PRED_AFFILIATION = "affiliation_claim"
PRED_DISTRIBUTION = "distribution_relationship"
PRED_FULFILLMENT = "fulfillment_condition"
PRED_AVAILABILITY = "service_availability"
PRED_ENDPOINT = "commercial_endpoint"
PRED_DOMAIN_REGISTRATION = "domain_registration"
PRED_CERTIFICATE = "certificate_issuance"

PREDICATE_GROUPS = {
    "identity_and_authority": (PRED_OPERATED_BY, PRED_ISSUED_BY, PRED_LICENSE,
                               PRED_REGISTRATION),
    "commercial_conditions": (PRED_REFUND, PRED_CANCELLATION, PRED_PRICE,
                              PRED_MINIMUM_PURCHASE, PRED_SUBSCRIPTION),
    "product_and_service": (PRED_CAPABILITY, PRED_API_OPERATION, PRED_MCP,
                            PRED_FULFILLMENT, PRED_AVAILABILITY),
    "commercial_relationships": (PRED_AFFILIATION, PRED_DISTRIBUTION),
    "infrastructure": (PRED_ENDPOINT, PRED_DOMAIN_REGISTRATION, PRED_CERTIFICATE),
}

PREDICATES = tuple(name for group in PREDICATE_GROUPS.values() for name in group)

ACTION_PURCHASE_PRODUCT = "purchase_product"
ACTION_PURCHASE_SERVICE = "purchase_service"
ACTION_SELECT_SUPPLIER = "select_supplier"
ACTION_SELECT_API = "select_api"
ACTION_CONNECT_MCP = "connect_mcp_server"
ACTION_RENEW_SUBSCRIPTION = "renew_subscription"
ACTION_CANCEL_SUBSCRIPTION = "cancel_subscription"
ACTION_EVALUATE_REFUND = "evaluate_refund_claim"
ACTION_APPROVE_PAYMENT = "approve_commercial_payment"
ACTION_ONBOARD_VENDOR = "onboard_vendor"
ACTION_EVALUATE_RELATIONSHIP = "evaluate_commercial_relationship"
ACTION_INVESTIGATE_CHANGE = "investigate_material_service_change"
ACTION_PREPARE_DISPUTE = "prepare_commercial_dispute"
ACTION_EVALUATE_REPRESENTATION = "evaluate_commercial_representation"
ACTION_SELECT_FULFILLMENT = "select_fulfillment_provider"
ACTION_EVALUATE_INFRASTRUCTURE = "evaluate_commercial_infrastructure_dependency"

RELEVANCE = {
    PRED_OPERATED_BY: (ACTION_ONBOARD_VENDOR, ACTION_EVALUATE_REPRESENTATION,
                       ACTION_APPROVE_PAYMENT),
    PRED_ISSUED_BY: (ACTION_APPROVE_PAYMENT, ACTION_EVALUATE_REPRESENTATION),
    PRED_LICENSE: (ACTION_ONBOARD_VENDOR, ACTION_SELECT_SUPPLIER,
                   ACTION_EVALUATE_REPRESENTATION),
    PRED_REGISTRATION: (ACTION_ONBOARD_VENDOR, ACTION_SELECT_SUPPLIER),
    PRED_REFUND: (ACTION_EVALUATE_REFUND, ACTION_PURCHASE_PRODUCT,
                  ACTION_PREPARE_DISPUTE),
    PRED_CANCELLATION: (ACTION_CANCEL_SUBSCRIPTION, ACTION_RENEW_SUBSCRIPTION,
                        ACTION_PREPARE_DISPUTE),
    PRED_PRICE: (ACTION_PURCHASE_SERVICE, ACTION_PURCHASE_PRODUCT,
                 ACTION_RENEW_SUBSCRIPTION, ACTION_EVALUATE_REFUND),
    PRED_MINIMUM_PURCHASE: (ACTION_PURCHASE_SERVICE, ACTION_PURCHASE_PRODUCT),
    PRED_SUBSCRIPTION: (ACTION_RENEW_SUBSCRIPTION, ACTION_CANCEL_SUBSCRIPTION),
    PRED_CAPABILITY: (ACTION_SELECT_API, ACTION_PURCHASE_SERVICE,
                      ACTION_INVESTIGATE_CHANGE),
    PRED_API_OPERATION: (ACTION_SELECT_API, ACTION_INVESTIGATE_CHANGE),
    PRED_MCP: (ACTION_CONNECT_MCP, ACTION_INVESTIGATE_CHANGE),
    PRED_AFFILIATION: (ACTION_EVALUATE_RELATIONSHIP, ACTION_ONBOARD_VENDOR),
    PRED_DISTRIBUTION: (ACTION_EVALUATE_RELATIONSHIP, ACTION_SELECT_SUPPLIER),
    PRED_FULFILLMENT: (ACTION_SELECT_FULFILLMENT, ACTION_PURCHASE_PRODUCT),
    PRED_AVAILABILITY: (ACTION_INVESTIGATE_CHANGE, ACTION_SELECT_API,
                        ACTION_RENEW_SUBSCRIPTION),
    PRED_ENDPOINT: (ACTION_EVALUATE_INFRASTRUCTURE, ACTION_SELECT_API),
    PRED_DOMAIN_REGISTRATION: (ACTION_EVALUATE_INFRASTRUCTURE, ACTION_ONBOARD_VENDOR,
                               ACTION_APPROVE_PAYMENT),
    PRED_CERTIFICATE: (ACTION_EVALUATE_INFRASTRUCTURE, ACTION_SELECT_API),
}

COMMERCIAL_PREDICATES = frozenset(PREDICATES) - {PRED_CAPABILITY}

POLICY_SURFACES = frozenset({"terms", "refund", "cancellation", "pricing"})

UNVALUED_CLAIM_SURFACES = {
    PRED_REFUND: frozenset({"refund", "terms", "cancellation"}),
}

_CODE_HINT = re.compile(r"\b(?:null|true|false|undefined|function)\b|[\[\]{}]|\w+:\w")
DOCUMENTATION_SURFACES = frozenset({"api_docs", "service"})
MARKETING_SURFACES = frozenset({"homepage", "service", "security", "privacy"})

STATUS_FIRST_PARTY = "first_party_claimed"
STATUS_CONTRADICTED = "contradicted"

PRINCIPAL_FIELD = {
    PRED_OPERATED_BY: "name",
    PRED_ISSUED_BY: "name",
    PRED_REFUND: "days",
    PRED_CANCELLATION: "notice_days",
    PRED_PRICE: ("plan", "amount", "period"),
    PRED_MINIMUM_PURCHASE: "amount",
    PRED_SUBSCRIPTION: "auto_renew",
    PRED_CAPABILITY: "capability",
    PRED_API_OPERATION: ("method", "path"),
    PRED_MCP: "component",
    PRED_LICENSE: "authority",
    PRED_REGISTRATION: ("jurisdiction", "identifier"),
    PRED_AFFILIATION: "counterparty",
    PRED_DISTRIBUTION: "counterparty",
    PRED_FULFILLMENT: "days",
    PRED_AVAILABILITY: "uptime_percent",
    PRED_ENDPOINT: "host",
    PRED_DOMAIN_REGISTRATION: "registrar",
    PRED_CERTIFICATE: ("issuer", "first_not_before"),
}

SINGLE_VALUED = frozenset({PRED_REFUND, PRED_CANCELLATION, PRED_OPERATED_BY,
                           PRED_ISSUED_BY, PRED_SUBSCRIPTION})

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")

_CONDITION_MARKERS = (
    r"provided that", r"subject to", r"only if", r"only when",
    r"with (?:a |an )?(?:valid |original |proof of )?(?:receipt|purchase|proof)",
    r"requires?\b", r"must (?:be|have|provide|notify)",
    r"if (?:eligible|applicable|requested|approved|you)",
    r"in accordance with", r"upon (?:receipt|approval|request)",
    r"minimum (?:purchase|order|spend)", r"eligible (?:customers|accounts|users)",
    r"billed (?:annually|monthly|yearly|in advance)",
    r"annual (?:commitment|contract|billing)",
    r"plus (?:tax|taxes|VAT|applicable taxes)",
    r"for (?:qualifying|eligible)",
)
_EXCEPTION_MARKERS = (
    r"except\b", r"exclud(?:e|es|ed|ing)\b", r"other than",
    r"does not (?:apply|cover|include|extend)",
    r"not (?:available|refundable|eligible|included|permitted|supported)",
    r"non-?refundable", r"no refunds?\b", r"void where prohibited",
    r"cannot be (?:refunded|returned|cancelled|canceled)",
    r"without (?:notice|refund)",
)
_CONDITION = re.compile("|".join(_CONDITION_MARKERS), re.I)
_EXCEPTION = re.compile("|".join(_EXCEPTION_MARKERS), re.I)

_GEOGRAPHY = (
    ("united states", "US"), ("u.s.", "US"), ("usa", "US"), ("u.s.a.", "US"),
    ("european union", "EU"), ("eea", "EU"), ("united kingdom", "GB"),
    ("great britain", "GB"), ("canada", "CA"), ("australia", "AU"),
    ("new zealand", "NZ"), ("japan", "JP"), ("singapore", "SG"),
    ("india", "IN"), ("brazil", "BR"), ("mexico", "MX"), ("germany", "DE"),
    ("france", "FR"), ("ireland", "IE"), ("netherlands", "NL"),
    ("switzerland", "CH"), ("worldwide", "WORLDWIDE"), ("globally", "WORLDWIDE"),
)
_GEO_PATTERNS = tuple((re.compile(r"\b" + re.escape(term) + r"\b", re.I), code)
                      for term, code in _GEOGRAPHY)

_OPERATOR = re.compile(
    r"(?:operated by|operated and managed by)\s*[:\u2014\u2013-]?\s*"
    r"([A-Za-z0-9][A-Za-z0-9 &'\u2019\-]{1,80}?\s+(?:LLC|Inc|Corp|Ltd|LLP|LP|GmbH|PLC|Limited))",
    re.I)
_ISSUER = re.compile(
    r"(?:issued by|card issuer)\s*[:\u2014\u2013-]?\s*"
    r"([A-Za-z0-9][A-Za-z0-9 &'.\-]{1,60}?(?:Bank|Banc|Bancorp|Card Services|Financial))",
    re.I)

_REFUND_WORD = re.compile(r"\b(refund|money[ -]?back|return)s?\b", re.I)
_REFUND_NONE = re.compile(
    r"\b(?:no refunds?|non-?refundable|refunds? (?:are|is) not (?:available|offered|permitted)"
    r"|all sales are final)\b", re.I)
_REFUND_WITHIN = re.compile(
    r"(?:within|up to|after)\s+(\d{1,3})\s*(?:calendar\s+|business\s+)?days?", re.I)
_REFUND_DAYS_FIRST = re.compile(
    r"(\d{1,3})[\s-]*(?:calendar\s+|business\s+)?days?[^.;\n]{0,60}?"
    r"(?:refund|money[ -]?back|return)", re.I)
_REFUND_FULL = re.compile(r"\bfull refund\b", re.I)
_REFUND_IRRELEVANT = re.compile(
    r"\bcopy|download|licen[cs]e|intellectual property|destroy|materials?\b|website"
    r"|permission|reproduce\b", re.I)

_CANCEL_WORD = re.compile(r"\bcancel(?:lation|lations|led|ling|s|ed)?\b", re.I)
_CANCEL_NOTICE = re.compile(
    r"(\d{1,3})\s*(?:calendar\s+|business\s+)?days?[^.;\n]{0,40}?"
    r"(?:written\s+)?(?:notice|before|prior|in advance)", re.I)
_CANCEL_NOTICE_ALT = re.compile(
    r"(?:notice|before|prior to|at least)[^.;\n]{0,40}?(\d{1,3})\s*(?:calendar\s+|business\s+)?days?",
    re.I)

_CURRENCY_SYMBOL = {"$": "USD", "\u00a3": "GBP", "\u20ac": "EUR"}
_PRICE = re.compile(
    r"(?:US)?([$\u00a3\u20ac])\s?(\d{1,7}(?:\.\d{1,2})?)\s*(?:/|\bper\b|\ba\b)\s*"
    r"(month|mo|year|yr|user|seat|transaction|customer|workspace|api call|call)",
    re.I)
_PRICE_PERIODS = {"mo": "month", "yr": "year", "call": "api_call", "api call": "api_call"}
_TABLE_AMOUNT = re.compile(r"(?:US)?([$\u00a3\u20ac])\s?(\d{1,7}(?:\.\d{1,2})?)")
_TABLE_PERIOD = re.compile(r"\b(month|monthly|mo|year|yearly|annual|annually|yr|user|users|seat"
                           r"|seats|member|workspace|transaction|call)\b", re.I)
_MINIMUM = re.compile(
    r"\bminimum (?:purchase|order|spend|commitment)\b[^.;\n$]{0,20}"
    r"(?:US)?\$\s?(\d{1,9}(?:\.\d{1,2})?)", re.I)

NOTE_MARKERS = "*\u2020\u2021\u00b9\u00b2\u00b3\u2074\u2075\u2076\u2077\u2078\u2079"
_NOTE_LEAD = re.compile(r"^\s*([" + re.escape(NOTE_MARKERS) + r"])\s*(?=\S)")
_NOTE_TAIL = re.compile(r"(?<=\S)\s*([" + re.escape(NOTE_MARKERS) + r"])\s*$")
_AMOUNT_ANY = re.compile(r"(?:US)?([$\u00a3\u20ac])\s?(\d{1,7}(?:\.\d{1,2})?)")
_BILLING_TOGGLE = re.compile(
    r"\b(?:pay|paid|billed|billing)\s+(yearly|annually|annual|monthly|per\s+month)\b", re.I)
_AMOUNT_PERIOD_WINDOW = 14
_USAGE_PRICE = re.compile(
    r"(?:US)?([$\u00a3\u20ac])\s?(\d{1,7}(?:\.\d{1,8})?)\s*(?:/|per\s+)\s*"
    r"(\d{1,3}(?:,\d{3})*\s*)?"
    r"(gpu[/ -]?hours?|gpu[/ -]?hrs?|hours?|hrs?|seconds?|secs?|minutes?|mins?|days?"
    r"|gib(?:[/ -]?months?)?|gb(?:[/ -]?months?)?|tb(?:[/ -]?months?)?|mib|mb"
    r"|m[/ ]?tokens?|million tokens?|tokens?|calls?|requests?|messages?|emails?|credits?)",
    re.I)
_USAGE_UNIT_NAMES = {"hrs": "hour", "hr": "hour", "secs": "second", "sec": "second",
                    "mins": "minute", "min": "minute", "tokens": "token",
                    "calls": "call", "requests": "request", "messages": "message",
                    "emails": "email", "credits": "credit"}
_AUTORENEW = re.compile(
    r"\b(?:automatically\s+renews?|auto-?renews?|renews?\s+automatically"
    r"|automatic(?:ally)? renewal|recurring (?:subscription|billing))\b", re.I)

CAPABILITY_TERMS = ("api", "sdk", "webhook", "sandbox", "oauth", "graphql")
_CAPABILITY_CONTEXT = re.compile(
    r"\b(?:supports?|supported|provides?|providing|offers?|offered|available|includes?"
    r"|integrates?|integration|endpoints?|operations?|documented|enables?|exposes?)\b", re.I)
_API_OPERATION = re.compile(
    r"\b(GET|POST|PUT|PATCH|DELETE)\s+(/[A-Za-z0-9_{}/.\-]{2,80}?)(?=[\s.,;:)\]]|$)")
_GEO_RESTRICTOR = re.compile(
    r"\b(?:only|available in|not available in|serve[sd]?|operat(?:e|es|ing) in"
    r"|we ship to|ships to|excludes?)\b", re.I)
_CUT_TOKENS = re.compile(r"\s+(?:to|for|under|in order to|pursuant to|so that|which)\s+", re.I)
_MCP = re.compile(r"\bMCP\b[^.;\n]{0,60}?\b(servers?|endpoints?|capabilit(?:y|ies)|protocol)\b", re.I)

_LICENSE = re.compile(
    r"\b(?:licensed|regulated)\s+(?:by|with|as|under)\s+"
    r"([A-Za-z0-9][A-Za-z0-9 &'.,\-]{2,80})", re.I)
_REGISTERED_IN = re.compile(
    r"\b(?:registered|incorporated|established)\s+(?:in|under the laws of)\s+"
    r"([A-Za-z0-9][A-Za-z0-9 &'.,\-]{2,60})", re.I)
_REGISTRATION_NUMBER = re.compile(
    r"\b(?:company|registration|business)\s+(?:number|no\.?|id)\s*[:#]?\s*"
    r"([A-Z0-9][A-Z0-9\-]{4,20})", re.I)

_AFFILIATION = re.compile(
    r"\b(?:(?:in )?partnership with|partner(?:ed)? with|(?:a )?subsidiary of"
    r"|owned by|affiliat(?:ed|ion) with|official partner of|powered by)\s+"
    r"([A-Z][A-Za-z0-9&'.\-]*(?: [A-Z][A-Za-z0-9&'.\-]*){0,5})")
_DISTRIBUTION = re.compile(
    r"\b(?:authori[sz]ed (?:reseller|distributor|partner|agent|integrator) (?:of|for)"
    r"|distributed by|resold by|sold through)\s+"
    r"([A-Z][A-Za-z0-9&'.\-]*(?: [A-Z][A-Za-z0-9&'.\-]*){0,5})")

_FULFILLMENT = re.compile(
    r"\b(?:deliver(?:y|ed|s)?|ship(?:s|ped|ping)?|fulfil(?:lment|led)?)\b"
    r"[^.;\n]{0,40}?(?:within|in)\s+(\d{1,3})\s*(?:business\s+|calendar\s+)?days?", re.I)
_UPTIME = re.compile(r"\b(99(?:\.\d{1,4})?|100)\s*%\s*(?:uptime|availability|SLA)\b", re.I)
_ENDPOINT = re.compile(r"https?://([A-Za-z0-9.\-]+\.[a-z]{2,})/(?:api|v\d|mcp)\b", re.I)

_HOMEPAGE_LIMITATION = (
    "capability stated on a marketing surface; a mention is not evidence of an "
    "operative capability")
_DOCUMENTATION_LIMITATION = (
    "documentation describes a supported operation; it does not establish that the "
    "operation is enabled for any particular account")
_FIRST_PARTY_LIMITATION = (
    "first-party representation; EstCheck observed the claim and has not "
    "independently verified it")


def _sentence_spans(text):
    spans, start = [], 0
    for match in _SENTENCE_SPLIT.finditer(text):
        chunk = text[start:match.start()].strip()
        if chunk:
            spans.append((start, chunk))
        start = match.end()
    tail = text[start:].strip()
    if tail:
        spans.append((start, tail))
    return spans[:400]


def _trim(value):
    return re.sub(r"\s+", " ", str(value or "")).strip(" .,;:-\u2014\u2013")


def _clause(sentence, match):
    tail = sentence[match.end():]
    cut = re.split(r"[;.]|\s(?:but|however|although)\s", tail, maxsplit=1)[0]
    return _trim((match.group(0) + cut)[:MAX_CLAUSE_CHARS])


def _shorten(value):
    """Cut an entity name at the clause boundary that ends the proper name."""
    return _trim(re.split(_CUT_TOKENS, _trim(value), maxsplit=1)[0])


def _looks_like_code(text):
    """Reject a clause that is page code or serialized data, not commercial wording."""
    if len(_CODE_HINT.findall(text)) >= 2:
        return True
    return bool(re.search(r"[=:][\[{\"']", text))


def _keep_longest(clauses):
    """Drop overlapping markers so one condition is reported once."""
    ordered = sorted(clauses, key=lambda item: len(item["text"]), reverse=True)
    kept = []
    for item in ordered:
        if any(item["text"] in other["text"] for other in kept):
            continue
        kept.append(item)
    return kept[:MAX_CLAUSES]


def _qualifiers(sentence):
    conditions, exceptions = [], []
    for match in _CONDITION.finditer(sentence):
        text = _clause(sentence, match)
        if text and not _looks_like_code(text):
            conditions.append({"text": text, "kind": "condition"})
    for match in _EXCEPTION.finditer(sentence):
        text = _clause(sentence, match)
        if text and not _looks_like_code(text):
            exceptions.append({"text": text, "kind": "exception"})
    return _keep_longest(conditions), _keep_longest(exceptions)


def _geography(sentence):
    found = []
    for pattern, code in _GEO_PATTERNS:
        if pattern.search(sentence) and code not in found:
            found.append(code)
    return found


def _document_geography(text):
    """Geography stated as a document-level restriction, not per proposition.

    A policy that says "available in the United States and Canada only" in a
    sentence of its own is stating where it applies, so the restriction is
    carried onto propositions that state no geography of their own, with the
    attribution recorded as a limitation.
    """
    found = []
    for _, sentence in _sentence_spans(text):
        if not _GEO_RESTRICTOR.search(sentence):
            continue
        for code in _geography(sentence):
            if code not in found:
                found.append(code)
    return found


def _relevance(predicate):
    return list(RELEVANCE.get(predicate, ()))


def _limitations(predicate, surface_type):
    limits = [_FIRST_PARTY_LIMITATION]
    if predicate in (PRED_CAPABILITY, PRED_API_OPERATION, PRED_MCP):
        limits.append(_DOCUMENTATION_LIMITATION if surface_type in DOCUMENTATION_SURFACES
                      else _HOMEPAGE_LIMITATION)
    if predicate in (PRED_ENDPOINT, PRED_AVAILABILITY):
        limits.append("infrastructure observation; it does not establish legal ownership, "
                      "affiliation or service quality")
    if predicate in (PRED_AFFILIATION, PRED_DISTRIBUTION):
        limits.append("relationship is claimed by one party and is not corroborated here")
    return limits


def _temporal_block(text, retrieved_at):
    if retrieved_at:
        return temporal.from_page(text, retrieved_at)
    return temporal.build_temporal(
        uncertainty=["event occurrence time is not stated by the page"])


def _proposition(predicate, obj, span, *, surface_type, source, domain,
                 conditions, exceptions, geography_, limitations, temporal_block,
                 extraction=None, status=STATUS_FIRST_PARTY):
    return {
        "proposition_version": PROPOSITION_VERSION,
        "subject": domain,
        "predicate": predicate,
        "object": obj,
        "conditions": list(conditions),
        "exceptions": list(exceptions),
        "geography": list(geography_),
        "temporal": temporal_block,
        "source": source,
        "evidence_refs": [{"surface_type": surface_type,
                           "span": span[:MAX_SPAN_CHARS]}],
        "extraction_method": extraction or {"method": "regex", "version": PROPOSITION_VERSION,
                                            "pattern": predicate},
        "evidentiary_status": status,
        "limitations": list(limitations),
        "relevance": _relevance(predicate),
    }


def _normalize_period(period):
    period = (period or "").lower().strip()
    return _PRICE_PERIODS.get(period, period)


RETROSPECTIVE_LIMITATION = (
    "extracted after the fact from the retained excerpt of an earlier observation; the "
    "observation itself was not rewritten and the extraction version is recorded")


def extract(content, *, domain, surface_type, source=None, retrieved_at=None,
            extra_limitations=None) -> list[dict]:
    """Extract commercial propositions from one page reading.

    The reading is rendered to readable structure first, so a retained excerpt
    truncated inside a `<script>` cannot turn page code into a commercial claim,
    and a table row keeps its own header, cells and footnote references.
    Association across elements happens only where the source states it
    structurally; the join is written into the proposition's evidence and
    limitations rather than left implicit.
    """
    if not content:
        return []
    text = structure.render(content)
    if not text:
        return []
    block_list = structure.blocks(text)
    block_text = "\n".join(block["text"] for block in block_list)
    block = _temporal_block(block_text, retrieved_at)
    source = source or f"surface:{surface_type}"
    document_geography = _document_geography(block_text)
    page_limitations = extra_limitations or []
    footnotes = {}
    for item in block_list:
        if item["kind"] == structure.FOOTNOTE and item.get("marker"):
            footnotes.setdefault(item["marker"], item["text"])
    found: list[dict] = []
    seen = set()
    notes = _note_bindings(block_list)
    toggles = _toggle_layout(block_list)
    context = {"section_geography": [], "footnotes": [], "note_conditions": [],
               "note_limitations": []}

    def emit(predicate, obj, span, sentence, extra_limitations=None, extraction=None,
             extra_refs=None, is_new=True):
        key = (predicate, repr(_principal(predicate, obj)))
        if key in seen or len(found) >= MAX_PROPOSITIONS:
            return
        allowed = UNVALUED_CLAIM_SURFACES.get(predicate)
        if allowed is not None and _principal(predicate, obj) is None \
                and surface_type not in allowed:
            return
        seen.add(key)
        conditions, exceptions = _qualifiers(sentence)
        for marker_text in context["footnotes"]:
            if not any(clause["text"] == marker_text for clause in conditions):
                conditions.append({"text": marker_text[:MAX_CLAUSE_CHARS],
                                   "kind": "condition", "origin": "footnote"})
        for clause in context["note_conditions"]:
            if not any(clause["text"] == existing["text"] for existing in conditions):
                conditions.append(dict(clause))
        limits = _limitations(predicate, surface_type)
        for item in context["note_limitations"]:
            limits.append(item)
        for item in page_limitations:
            limits.append(item)
        for item in extra_limitations or []:
            limits.append(item)
        geography_ = _geography(sentence)
        for code in context["section_geography"]:
            if code not in geography_:
                geography_.append(code)
                limits.append(structure.association_note("section_heading", [code]))
        if not geography_ and document_geography:
            geography_ = list(document_geography)
            limits.append("geography is stated elsewhere in the same document and is "
                          "attributed here by this extractor, not by the sentence")
        proposition = _proposition(
            predicate, obj, span, surface_type=surface_type, source=source,
            domain=domain, conditions=conditions, exceptions=exceptions,
            geography_=geography_, limitations=limits,
            temporal_block=block, extraction=extraction)
        for ref in extra_refs or []:
            proposition["evidence_refs"].append(ref)
        found.append(proposition)

    header = None
    for index, item in enumerate(block_list):
        kind = item["kind"]
        if kind == structure.HEADING:
            header = None
            continue
        if kind == structure.TABLE_HEADER:
            header = item["cells"]
            continue
        if kind == structure.FOOTNOTE:
            continue
        context["section_geography"] = structure.geography_from_section(item.get("section"))
        context["footnotes"] = [footnotes[marker] for marker
                               in structure.footnote_markers(item["text"])
                               if marker in footnotes]
        bound, unbound = _bound_notes(item, index, notes)
        context["note_conditions"] = bound
        context["note_limitations"] = unbound
        suppress_price = False
        if kind == structure.TABLE_ROW:
            _emit_table_row(item, header, emit, surface_type)
            continue
        if index in toggles:
            layout = toggles[index]
            _emit_toggle_prices(layout["pairs"], item, _plan_label(block_list, index),
                                layout["period"], emit, surface_type)
            suppress_price = True
        for _offset, sentence in _sentence_spans(item["text"]):
            span = sentence[:MAX_SPAN_CHARS]

            operator = _OPERATOR.search(sentence)
            if operator:
                emit(PRED_OPERATED_BY, {"name": _shorten(operator.group(1))}, span, sentence)
            issuer = _ISSUER.search(sentence)
            if issuer:
                emit(PRED_ISSUED_BY, {"name": _shorten(issuer.group(1))}, span, sentence)

            refund_period = bool(_REFUND_WITHIN.search(sentence)
                                 or _REFUND_DAYS_FIRST.search(sentence))
            if _REFUND_WORD.search(sentence) and not (
                    _REFUND_IRRELEVANT.search(sentence) and not refund_period):
                if _REFUND_NONE.search(sentence):
                    emit(PRED_REFUND, {"available": False, "days": None}, span, sentence,
                         extra_limitations=["the page states that refunds are unavailable or "
                                            "restricted, without a period"])
                else:
                    days = None
                    match = _REFUND_WITHIN.search(sentence) or _REFUND_DAYS_FIRST.search(sentence)
                    if match:
                        value = int(match.group(1))
                        if 0 < value <= 365:
                            days = value
                    obj = {"available": True, "days": days,
                           "full": bool(_REFUND_FULL.search(sentence))}
                    extra = [] if days is not None else [
                        "no refund period is stated in this sentence; the period remains unknown"]
                    emit(PRED_REFUND, obj, span, sentence, extra_limitations=extra)

            if _CANCEL_WORD.search(sentence):
                match = _CANCEL_NOTICE.search(sentence) or _CANCEL_NOTICE_ALT.search(sentence)
                if match:
                    value = int(match.group(1))
                    if 0 <= value <= 365:
                        emit(PRED_CANCELLATION, {"notice_days": value}, span, sentence)

            minimum = _MINIMUM.search(sentence)
            price = _PRICE.search(sentence)
            if price and not suppress_price:
                amount = float(price.group(2))
                is_floor = bool(minimum) and float(minimum.group(1)) == amount
                if not is_floor:
                    emit(PRED_PRICE, {"amount": amount,
                                      "currency": _CURRENCY_SYMBOL.get(price.group(1), "USD"),
                                      "period": _normalize_period(price.group(3))},
                         span, sentence)
            if not suppress_price:
                for usage in list(_USAGE_PRICE.finditer(sentence))[:4]:
                    emit(PRED_PRICE, {"amount": float(usage.group(2)),
                                      "currency": _CURRENCY_SYMBOL.get(usage.group(1), "USD"),
                                      "period": _usage_basis(usage.group(3), usage.group(4)),
                                      "metered": True}, span, sentence)
            if minimum:
                emit(PRED_MINIMUM_PURCHASE, {"amount": float(minimum.group(1)),
                                            "currency": "USD"}, span, sentence)

            if _AUTORENEW.search(sentence):
                emit(PRED_SUBSCRIPTION, {"auto_renew": True}, span, sentence)

            lower = sentence.lower()
            if _CAPABILITY_CONTEXT.search(sentence):
                for capability in CAPABILITY_TERMS:
                    if re.search(rf"\b{capability}\b", lower):
                        emit(PRED_CAPABILITY, {"capability": capability}, span, sentence)

            operation = _API_OPERATION.search(sentence)
            if operation:
                emit(PRED_API_OPERATION, {"method": operation.group(1).upper(),
                                          "path": operation.group(2)}, span, sentence)
            mcp = _MCP.search(sentence)
            if mcp:
                emit(PRED_MCP, {"protocol": "mcp", "component": mcp.group(1).lower()},
                     span, sentence)

            license_match = _LICENSE.search(sentence)
            if license_match:
                emit(PRED_LICENSE, {"authority": _shorten(license_match.group(1))},
                     span, sentence)
            registered = _REGISTERED_IN.search(sentence)
            if registered:
                emit(PRED_REGISTRATION, {"jurisdiction": _shorten(registered.group(1))},
                     span, sentence)
            number = _REGISTRATION_NUMBER.search(sentence)
            if number:
                emit(PRED_REGISTRATION, {"identifier": number.group(1)}, span, sentence)

            affiliation = _AFFILIATION.search(sentence)
            if affiliation:
                emit(PRED_AFFILIATION, {"counterparty": _shorten(affiliation.group(1)),
                                        "claim": "affiliation"}, span, sentence)
            distribution = _DISTRIBUTION.search(sentence)
            if distribution:
                emit(PRED_DISTRIBUTION, {"counterparty": _shorten(distribution.group(1)),
                                         "claim": "distribution"}, span, sentence)

            fulfillment = _FULFILLMENT.search(sentence)
            if fulfillment:
                value = int(fulfillment.group(1))
                if 0 < value <= 365:
                    emit(PRED_FULFILLMENT, {"days": value}, span, sentence)

            uptime = _UPTIME.search(sentence)
            if uptime:
                emit(PRED_AVAILABILITY, {"uptime_percent": float(uptime.group(1)),
                                         "kind": "declared_uptime"}, span, sentence)

            for host in sorted({h.lower() for h in _ENDPOINT.findall(sentence)})[:3]:
                emit(PRED_ENDPOINT, {"host": host}, span, sentence)

    return mark_contradictions(found)


def _emit_table_row(block, header, emit, surface_type):
    """Turn one table row into propositions, binding each cell to its own header.

    A price cell alone is commercially ambiguous. When the row states its own
    billing interval, that interval is a component of the proposition and the
    join is recorded; when it does not, the price is reported without inventing
    a period.
    """
    cells = block.get("cells") or []
    if not cells:
        return
    span = block["text"][:MAX_SPAN_CHARS]
    bound = structure.header_map(header or [], cells)
    joined = " | ".join(cells)
    amount = _TABLE_AMOUNT.search(joined)
    plan = None
    if header and cells[0]:
        first_header = header[0].lower()
        if re.search(r"plan|tier|product|service|name", first_header):
            plan = cells[0]
    if amount is None:
        return
    period = None
    period_source = None
    for name, value in bound.items():
        hint = _TABLE_PERIOD.search(value or "")
        if hint:
            period = _normalize_period(hint.group(1))
            period_source = f"{name}: {value}"
            break
    if period is None:
        header_hint = _TABLE_PERIOD.search(" ".join(header or []))
        if header_hint:
            period = _normalize_period(header_hint.group(1))
            period_source = f"header column: {header_hint.group(1)}"
    obj = {"amount": float(amount.group(2)),
           "currency": _CURRENCY_SYMBOL.get(amount.group(1), "USD"), "period": period}
    if plan:
        obj["plan"] = plan
    extra = []
    refs = []
    if period_source:
        extra.append(structure.association_note("table_row_header", [period_source, joined]))
        refs.append({"surface_type": surface_type, "span": period_source[:MAX_SPAN_CHARS],
                     "component": "period"})
    else:
        extra.append("no billing period is stated in this row; the period remains unknown")
    emit(PRED_PRICE, obj, span, joined, extra_limitations=extra, extra_refs=refs,
         extraction={"method": "table_row_header_binding", "version": PROPOSITION_VERSION,
                     "pattern": "price"})


def _section_key(block):
    return tuple(block.get("section") or ())


def _billing_mode(label):
    return "annual" if re.search(r"year|annual", label, re.I) else "monthly"


def _usage_basis(count, unit):
    """Normalise a metered unit so the same rate compares across documents."""
    name = re.sub(r"[^a-z0-9]+", "_", (unit or "").lower()).strip("_")
    name = _USAGE_UNIT_NAMES.get(name, name)
    if name.endswith("s") and name not in ("gib", "gb", "tb"):
        name = name[:-1]
    count = (count or "").replace(",", "").strip()
    return f"{count}_{name}" if count else name


def _note_bindings(block_list):
    """Collect explicit note markers and the notes they point at, per section.

    A value that ends in `*` and a block in the same section that begins with
    `*` is the source stating its own relationship: the note qualifies the
    marked value. Nothing is joined on proximity alone, and a marker with no
    note in its own section is reported as an unknown qualifier rather than
    silently dropped.
    """
    notes = {}
    for index, item in enumerate(block_list):
        if item["kind"] in (structure.HEADING, structure.TABLE_HEADER,
                            structure.TABLE_ROW):
            continue
        match = _NOTE_LEAD.match(item.get("text") or "")
        if not match:
            continue
        body = (item.get("text") or "")[match.end():].strip()
        if len(body) < 12:
            continue
        notes.setdefault(_section_key(item), []).append(
            (index, match.group(1), body[:MAX_CLAUSE_CHARS]))
    return notes


def _bound_notes(item, index, notes):
    """Conditions and limitations a value inherits from its own note marker."""
    text = item.get("text") or ""
    tail = _NOTE_TAIL.search(text)
    if not tail or not _AMOUNT_ANY.search(text):
        return [], []
    marker = tail.group(1)
    candidates = [entry for entry in notes.get(_section_key(item), [])
                  if entry[1] == marker and entry[0] != index]
    if not candidates:
        return [], ["the value carries a note marker but its note is not in the same "
                    "section; the qualifier remains unknown"]
    conditions = [{"text": entry[2], "kind": "condition", "origin": "note_marker",
                   "marker": marker} for entry in candidates[:2]]
    limits = [structure.association_note("note_marker", [text, candidates[0][2]])]
    if len(candidates) > 1:
        limits.append("several notes in this section share the same marker; the binding is "
                      "recorded but is not unique")
    return conditions, limits


def _toggle_layout(block_list):
    """Pair a stated billing toggle with the amounts it switches between.

    A pricing grid states its mode once ("Pay yearly Pay monthly") and then one
    amount per mode. The pairing is positional and only accepted when every
    amount is followed by the same billing interval and the counts match, so a
    sentence with two unrelated amounts cannot be mistaken for a toggle.
    """
    toggles = {}
    for item in block_list:
        labels = _BILLING_TOGGLE.findall(item.get("text") or "")
        if len(labels) >= 2 and len({_billing_mode(name) for name in labels}) == len(labels):
            toggles.setdefault(_section_key(item), labels)
    pairs = {}
    for index, item in enumerate(block_list):
        if item["kind"] not in (structure.PARAGRAPH, structure.LIST_ITEM):
            continue
        text = item.get("text") or ""
        amounts = list(_AMOUNT_ANY.finditer(text))
        if len(amounts) < 2:
            continue
        labels = toggles.get(_section_key(item))
        if not labels or len(labels) != len(amounts):
            continue
        periods = set()
        for match in amounts:
            following = text[match.end():match.end() + _AMOUNT_PERIOD_WINDOW]
            hint = _TABLE_PERIOD.search(following)
            periods.add(_normalize_period(hint.group(1)) if hint else None)
        if len(periods) != 1 or None in periods:
            continue
        pairs[index] = {"period": periods.pop(),
                        "pairs": [(label, match) for label, match in zip(labels, amounts)]}
    return pairs


def _plan_label(block_list, index):
    """The short label immediately above a pricing block, when there is one."""
    for earlier in range(index - 1, max(index - 3, -1), -1):
        item = block_list[earlier]
        if item["kind"] not in (structure.PARAGRAPH, structure.LIST_ITEM):
            return None
        text = (item.get("text") or "").strip()
        if not text or len(text) > 40:
            return None
        if _AMOUNT_ANY.search(text) or _BILLING_TOGGLE.search(text):
            continue
        return text
    return None


def _emit_toggle_prices(pairs, item, plan, period, emit, surface_type):
    span = (item.get("text") or "")[:MAX_SPAN_CHARS]
    group = " ".join(f"{label} {match.group(0)}" for label, match in pairs)
    for label, match in pairs:
        obj = {"amount": float(match.group(2)),
               "currency": _CURRENCY_SYMBOL.get(match.group(1), "USD"),
               "period": period,
               "billing_mode": _billing_mode(label)}
        if plan:
            obj["plan"] = plan
        limits = [structure.association_note("billing_toggle", [group, f"mode={label}"]),
                  "the billing mode is bound to this amount by the order of the page's "
                  "toggle, which is a layout relationship rather than a sentence"]
        if plan:
            limits.append(structure.association_note("plan_label", [plan, span]))
        emit(PRED_PRICE, obj, span, group, extra_limitations=limits,
             extraction={"method": "billing_toggle_pairing", "version": PROPOSITION_VERSION,
                         "pattern": "price"})


def _principal(predicate, obj):
    field = PRINCIPAL_FIELD.get(predicate)
    if not field:
        return None
    if isinstance(field, tuple):
        return tuple(obj.get(name) for name in field)
    return obj.get(field)


def mark_contradictions(proposed):
    """Resolve a reading's own internal conflicts without picking a winner.

    Two cases are distinguished. When one statement qualifies a value and
    another restates the same predicate without a value, the unqualified
    restatement adds nothing and is dropped. When two statements give different
    known values for a single-valued predicate, both are retained, neither is
    presented as settled, and each is marked contradicted: a page that states
    two refund windows has established neither of them.

    Multi-valued predicates such as price are never treated as contradictory,
    because a pricing page legitimately lists several tiers.
    """
    by_predicate = {}
    for index, item in enumerate(proposed):
        by_predicate.setdefault(item["predicate"], []).append(index)

    dropped, conflicted = set(), {}
    for predicate, indices in by_predicate.items():
        known = [i for i in indices
                 if _principal(predicate, proposed[i]["object"]) is not None]
        if predicate in SINGLE_VALUED and known:
            dropped.update(i for i in indices if i not in known)
        values = {_principal(predicate, proposed[i]["object"]) for i in known or indices}
        values.discard(None)
        if predicate in SINGLE_VALUED and len(values) > 1:
            conflicted[predicate] = values

    out = []
    for index, item in enumerate(proposed):
        if index in dropped:
            continue
        if item["predicate"] in conflicted:
            item["evidentiary_status"] = STATUS_CONTRADICTED
            note = ("the same source states conflicting values for this predicate; "
                    "neither value is established")
            if note not in item["limitations"]:
                item["limitations"].append(note)
        out.append(item)
    return out


def contradictions(proposed):
    """Summarise internally contradictory predicates for a reading."""
    by_predicate = {}
    for item in proposed:
        by_predicate.setdefault(item["predicate"], []).append(item)
    out = []
    for predicate, items in sorted(by_predicate.items()):
        if predicate not in SINGLE_VALUED:
            continue
        values = {_principal(predicate, item["object"]) for item in items}
        values.discard(None)
        if len(values) > 1:
            out.append({"predicate": predicate,
                        "values": [item["object"] for item in items],
                        "status": STATUS_CONTRADICTED})
    return out


def latest(rows):
    """Keep the current interpretation of each observation, leaving history stored.

    Re-extraction appends a new interpretation instead of rewriting the old one,
    so a read has to say which interpretation is current. "Current" is decided per
    observation and predicate: the newest extraction version of that predicate is
    the current interpretation of it, and every proposition that version produced
    is kept (a pricing predicate legitimately yields several tiers). Rows from
    older versions stay queryable with `latest=False`.
    """
    newest = {}
    for row in rows:
        key = (row.get("observation_id"), row.get("predicate"))
        version = (row.get("extraction_method") or {}).get("version") or 0
        if version > newest.get(key, -1):
            newest[key] = version
    out = []
    for row in rows:
        key = (row.get("observation_id"), row.get("predicate"))
        version = (row.get("extraction_method") or {}).get("version") or 0
        if version == newest.get(key):
            out.append(row)
    return out


def summary(proposed):
    """Bounded counts, used by collection results and the quality register."""
    with_conditions = [item for item in proposed if item["conditions"]]
    with_exceptions = [item for item in proposed if item["exceptions"]]
    return {
        "propositions": len(proposed),
        "commercial_propositions": sum(1 for item in proposed
                                       if item["predicate"] in COMMERCIAL_PREDICATES),
        "with_conditions": len(with_conditions),
        "with_exceptions": len(with_exceptions),
        "with_geography": sum(1 for item in proposed if item["geography"]),
        "contradicted": sum(1 for item in proposed
                            if item["evidentiary_status"] == STATUS_CONTRADICTED),
        "predicates": sorted({item["predicate"] for item in proposed}),
    }


REGISTRY_SOURCES = ("rdap", "certificate")

_RDAP_LIMITATIONS = (
    "registrar and registry fields describe the registration record; they do not establish "
    "legal ownership, control or commercial reliability",
    "registrant personal information is deliberately not retained by this collector",
    "an absent or negative RDAP answer is not proof that a registration does not exist",
)
_CERT_LIMITATIONS = (
    "certificate issuance is not proof of legal identity, affiliation or ownership",
    "shared certificates or shared infrastructure do not establish a commercial relationship",
    "these are certificate-transparency records obtained at observation time; they describe "
    "certificates issued earlier, not observations EstCheck made earlier",
)


def _iso(value):
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z") or "+" in text[10:]:
        return text
    return text + "Z"


def _registry_proposition(predicate, obj, *, domain, source, limitations, temporal_block,
                          extraction, status=STATUS_FIRST_PARTY):
    return {
        "proposition_version": PROPOSITION_VERSION,
        "subject": domain,
        "predicate": predicate,
        "object": obj,
        "conditions": [],
        "exceptions": [],
        "geography": [],
        "temporal": temporal_block,
        "source": source,
        "evidence_refs": [{"surface_type": source, "span": predicate}],
        "extraction_method": extraction,
        "evidentiary_status": status,
        "limitations": list(limitations),
        "relevance": _relevance(predicate),
    }


def from_registration(payload, *, domain, observed_at=None, source="rdap"):
    """Domain registration proposition, with the record's own semantics kept.

    Only fields the registry actually publishes are carried. The registrant name
    is dropped on purpose: a commercial question needs to know who operates a
    domain, and an RDAP registrant string does not answer that while it does
    retain personal information.
    """
    if not isinstance(payload, dict):
        return []
    events = payload.get("events") or {}
    obj = {
        "registrar": payload.get("registrar"),
        "status": list(payload.get("status") or []),
        "created": events.get("registration"),
        "updated": events.get("last changed") or events.get("last update of RDAP database"),
        "expires": events.get("expiration"),
        "nameserver_count": len(payload.get("nameservers") or []),
        "handle": payload.get("handle"),
    }
    if not any(obj[key] for key in ("registrar", "status", "created", "expires")):
        return []
    block = temporal.build_temporal(
        assertion_time=observed_at, retrieval_time=observed_at,
        uncertainty=["registration dates are registry facts, not the date EstCheck observed them"])
    return [_registry_proposition(
        PRED_DOMAIN_REGISTRATION, obj, domain=domain, source=source,
        limitations=_RDAP_LIMITATIONS, temporal_block=block,
        extraction={"method": "registry_field_map", "version": PROPOSITION_VERSION,
                    "source": "rdap"})]


def from_certificates(payload, *, domain, observed_at=None, source="certificate"):
    """Certificate-transparency proposition for a domain."""
    if not isinstance(payload, dict):
        return []
    first = payload.get("first_cert") or {}
    count = payload.get("cert_count")
    if not first and not count:
        return []
    obj = {
        "cert_count": count,
        "issuer": first.get("issuer"),
        "common_name": first.get("common_name"),
        "first_not_before": _iso(first.get("not_before")),
        "issuers_observed": list(payload.get("issuers") or [])[:5],
    }
    block = temporal.build_temporal(
        assertion_time=observed_at, retrieval_time=observed_at,
        applicable_from=obj["first_not_before"],
        uncertainty=["the certificate validity start is not the date EstCheck observed the "
                     "certificate"])
    return [_registry_proposition(
        PRED_CERTIFICATE, obj, domain=domain, source=source,
        limitations=_CERT_LIMITATIONS, temporal_block=block,
        extraction={"method": "registry_field_map", "version": PROPOSITION_VERSION,
                    "source": "certificate_transparency"})]


def from_registry(surface_type, payload, *, domain, observed_at=None, source=None):
    """Dispatch a registry reading to the matching proposition builder."""
    if surface_type == "rdap":
        return from_registration(payload, domain=domain, observed_at=observed_at,
                                 source=source or "rdap")
    if surface_type in ("certificate", "crtsh"):
        return from_certificates(payload, domain=domain, observed_at=observed_at,
                                 source=source or "certificate")
    return []
