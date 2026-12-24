"""What a changed assertion is about, and whether it actually settled.

Two different problems live here.

The first is consequence: a changed sentence about a marketing phrase and a changed
sentence about a transaction limit are both "changes", and a buyer needs to know
which one they are holding. The vocabulary below is deliberately categorical. There
are no severity scores, because a number invented to rank a refund window against a
licence statement tells a buyer nothing they can act on.

The second is oscillation. An assertion that appears and disappears across
observations may be a commercial change, or it may be a page that renders
differently depending on geography, session, experiment assignment or how much of
it the fetcher received. The distinguishing evidence is whether a state recurs: a
capability added once and withdrawn once is ambiguous, but a capability that is
added, withdrawn and added again has not changed three times - it is unstable, and
reporting it as three changes would be false in a way that is easy to sell and hard
to defend.
"""

CONSEQUENCE_PRICING = "pricing"
CONSEQUENCE_FEES = "fees"
CONSEQUENCE_REFUND = "refund_conditions"
CONSEQUENCE_CANCELLATION = "cancellation_conditions"
CONSEQUENCE_RENEWAL = "renewal_conditions"
CONSEQUENCE_ELIGIBILITY = "eligibility_or_restriction"
CONSEQUENCE_PAYMENT = "payment_methods"
CONSEQUENCE_USAGE = "usage_limits"
CONSEQUENCE_IDENTITY = "counterparty_identity"
CONSEQUENCE_CAPABILITY = "product_capability"
CONSEQUENCE_AVAILABILITY = "product_availability"
CONSEQUENCE_CONTRACT = "contractual_terms"
CONSEQUENCE_UNCERTAIN = "uncertain_consequence"

CONSEQUENCES = (CONSEQUENCE_PRICING, CONSEQUENCE_FEES, CONSEQUENCE_REFUND,
                CONSEQUENCE_CANCELLATION, CONSEQUENCE_RENEWAL, CONSEQUENCE_ELIGIBILITY,
                CONSEQUENCE_PAYMENT, CONSEQUENCE_USAGE, CONSEQUENCE_IDENTITY,
                CONSEQUENCE_CAPABILITY, CONSEQUENCE_AVAILABILITY, CONSEQUENCE_CONTRACT,
                CONSEQUENCE_UNCERTAIN)

_TOKEN_MAP = (
    ("price", CONSEQUENCE_PRICING), ("pricing", CONSEQUENCE_PRICING),
    ("amount", CONSEQUENCE_PRICING), ("rate", CONSEQUENCE_PRICING),
    ("fee", CONSEQUENCE_FEES), ("charge", CONSEQUENCE_FEES),
    ("refund", CONSEQUENCE_REFUND),
    ("cancel", CONSEQUENCE_CANCELLATION),
    ("renew", CONSEQUENCE_RENEWAL), ("subscription", CONSEQUENCE_RENEWAL),
    ("eligib", CONSEQUENCE_ELIGIBILITY), ("restrict", CONSEQUENCE_ELIGIBILITY),
    ("jurisdiction", CONSEQUENCE_ELIGIBILITY), ("geograph", CONSEQUENCE_ELIGIBILITY),
    ("payment", CONSEQUENCE_PAYMENT), ("instrument", CONSEQUENCE_PAYMENT),
    ("usage", CONSEQUENCE_USAGE), ("quota", CONSEQUENCE_USAGE),
    ("limit", CONSEQUENCE_USAGE),
    ("licen", CONSEQUENCE_IDENTITY), ("registration", CONSEQUENCE_IDENTITY),
    ("identity", CONSEQUENCE_IDENTITY), ("operator", CONSEQUENCE_IDENTITY),
    ("capabilit", CONSEQUENCE_CAPABILITY), ("feature", CONSEQUENCE_CAPABILITY),
    ("availab", CONSEQUENCE_AVAILABILITY), ("discontinu", CONSEQUENCE_AVAILABILITY),
    ("term", CONSEQUENCE_CONTRACT), ("polic", CONSEQUENCE_CONTRACT),
    ("contract", CONSEQUENCE_CONTRACT),
)


def consequence_of(*labels) -> str:
    """Map whatever the comparison called the thing to a commercial consequence.

    Labels arrive as change_class, assertion_type and predicate, in that order of
    usefulness. An unrecognised label is `uncertain_consequence` rather than a
    guess, because a wrong category is worse than an admitted one.
    """
    for label in labels:
        text = str(label or "").lower()
        if not text:
            continue
        for token, consequence in _TOKEN_MAP:
            if token in text:
                return consequence
    return CONSEQUENCE_UNCERTAIN


def _key(domain, surface, delta):
    kind = delta.get("assertion_type") or delta.get("predicate")
    return (domain, surface, kind, delta.get("discriminator"))


def _value(delta, side):
    payload = delta.get(side)
    if payload is None:
        return None
    if isinstance(payload, dict):
        for field in ("capability", "authority", "identifier", "value", "amount", "name"):
            if field in payload:
                return f"{field}:{payload[field]}"
        return repr(sorted(payload.items()))
    return str(payload)


# A state a surface can be in besides stating a value: not stating that predicate.
ABSENT = "__absent__"


def observed_states(change_rows) -> dict:
    """Every state a surface was seen in, per assertion key, in observation order.

    Each change contributes its `before` and `after` states; replaying them in the
    order they were observed reconstructs what the surface was seen saying, which is
    the only basis on which "it changed" and "it flickered" can be told apart.

    Absence is a state. Dropping it meant a value that appeared and disappeared was
    replayed as a sequence of identical presences, so a price that flickered four
    times on a homepage was reported as four settled pricing changes. Presence and
    absence are the two states a page actually alternates between, and a return to
    either one is a return.
    """
    states: dict = {}
    for row in change_rows:
        detail = row.get("detail") or {}
        for group in ("deltas", "proposition_deltas"):
            for delta in detail.get(group) or []:
                key = _key(row.get("domain"), row.get("surface_type"), delta)
                bucket = states.setdefault(key, [])
                _record_state(bucket, _value(delta, "before"))
                _record_state(bucket, _value(delta, "after"))
    return states


def _record_state(bucket: list, value) -> None:
    state = ABSENT if value is None else value
    if not bucket or bucket[-1] != state:
        bucket.append(state)


def oscillating_keys(change_rows) -> set:
    """Keys whose observed states return to a value they had already left.

    A stated value that recurs is a return. Absence is tracked as a state because a
    flickering predicate alternating presence and absence otherwise replays as a row
    of identical presences, but absence recurring on its own is not enough to call a
    key unstable: one appearance followed by one removal is an ambiguous withdrawal,
    not a surface contradicting itself, and the two deserve different answers.
    """
    unstable = set()
    for key, values in observed_states(change_rows).items():
        seen = set()
        for value in values:
            if value == ABSENT:
                continue
            if value in seen:
                unstable.add(key)
                break
            seen.add(value)
    return unstable


def annotate(change_rows) -> list[dict]:
    """Add a commercial consequence and an oscillation verdict to each change.

    Returns new dicts; the stored change rows are never rewritten, so the historical
    record keeps saying exactly what was recorded at the time.
    """
    unstable = oscillating_keys(change_rows)
    annotated = []
    for row in change_rows:
        detail = row.get("detail") or {}
        deltas = detail.get("deltas") or []
        proposition_deltas = detail.get("proposition_deltas") or []
        subjects = []
        for delta in deltas:
            subjects.append(consequence_of(delta.get("change_class"),
                                           delta.get("assertion_type"),
                                           delta.get("discriminator")))
        for delta in proposition_deltas:
            subjects.append(consequence_of(delta.get("change_class"),
                                           delta.get("predicate")))
        if not subjects:
            subjects.append(consequence_of(row.get("change_class")))
        order = {name: index for index, name in enumerate(CONSEQUENCES)}
        subjects = sorted(set(subjects), key=lambda name: order.get(name, len(order)))
        keys = [_key(row.get("domain"), row.get("surface_type"), delta) for delta in deltas]
        flickering = sorted({key for key in keys if key in unstable})
        material = any(delta.get("material") for delta in deltas) or any(
            delta.get("material") for delta in proposition_deltas)
        if flickering:
            verdict = "oscillating_assertion"
        elif material:
            verdict = "settled_change"
        else:
            verdict = "unconfirmed_change"
        annotated.append({
            "change_id": row.get("id"),
            "domain": row.get("domain"),
            "surface": row.get("surface_type"),
            "consequences": subjects,
            "verdict": verdict,
            "material_delta": bool(material),
            "oscillating_keys": [list(key) for key in flickering],
            "note": {
                "oscillating_assertion": (
                    "this assertion was seen to return to a state it had already left, "
                    "so the surface is presenting it inconsistently; it is reported as "
                    "instability rather than as a commercial change"),
                "settled_change": (
                    "the assertion moved and has not been seen to move back; what it "
                    "does not establish is when the new state took effect"),
                "unconfirmed_change": (
                    "content differs but no assertion is marked material in either "
                    "direction, so no commercial consequence is claimed"),
            }[verdict],
        })
    return annotated
