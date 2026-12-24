"""Commercial change detection over stored observations.

A change event here is a difference between two readings of the same commercial
surface, classified by what it could mean for a commercial decision. It is not
a generic website monitor: cosmetic layout, tracking parameters, session
content and retrieval failures are separated from changes that alter terms,
price, capability, operator or availability.
"""

from . import assertions as assertions_mod
from . import propositions as propositions_mod

CLASS_TERMS = "terms"
CLASS_REFUND = "refund"
CLASS_CANCELLATION = "cancellation"
CLASS_PRICING = "pricing"
CLASS_CAPABILITY = "capability"
CLASS_OPERATOR = "operator"
CLASS_IDENTITY = "identity"
CLASS_AVAILABILITY = "availability"
CLASS_INFRASTRUCTURE = "infrastructure"
CLASS_ATTESTATION = "attestation"
CLASS_UNCERTAIN = "uncertain"

CHANGE_CLASSES = (CLASS_TERMS, CLASS_REFUND, CLASS_CANCELLATION, CLASS_PRICING,
                  CLASS_CAPABILITY, CLASS_OPERATOR, CLASS_IDENTITY, CLASS_AVAILABILITY,
                  CLASS_INFRASTRUCTURE, CLASS_ATTESTATION, CLASS_UNCERTAIN)

ASSERTION_CLASS = {
    assertions_mod.ASSERTION_REFUND: CLASS_REFUND,
    assertions_mod.ASSERTION_CANCELLATION: CLASS_CANCELLATION,
    assertions_mod.ASSERTION_PRICE: CLASS_PRICING,
    assertions_mod.ASSERTION_CAPABILITY: CLASS_CAPABILITY,
    assertions_mod.ASSERTION_OPERATOR: CLASS_OPERATOR,
    assertions_mod.ASSERTION_ISSUER: CLASS_IDENTITY,
    assertions_mod.ASSERTION_LICENSE: CLASS_IDENTITY,
    assertions_mod.ASSERTION_ENDPOINT: CLASS_CAPABILITY,
    assertions_mod.ASSERTION_SUBSCRIPTION: CLASS_TERMS,
    assertions_mod.ASSERTION_FOUNDING: CLASS_IDENTITY,
}

CONSEQUENTIAL = frozenset({CLASS_REFUND, CLASS_CANCELLATION, CLASS_PRICING,
                           CLASS_CAPABILITY, CLASS_OPERATOR, CLASS_IDENTITY})

PROPOSITION_CLASS = {
    propositions_mod.PRED_REFUND: CLASS_REFUND,
    propositions_mod.PRED_CANCELLATION: CLASS_CANCELLATION,
    propositions_mod.PRED_PRICE: CLASS_PRICING,
    propositions_mod.PRED_MINIMUM_PURCHASE: CLASS_PRICING,
    propositions_mod.PRED_SUBSCRIPTION: CLASS_TERMS,
    propositions_mod.PRED_CAPABILITY: CLASS_CAPABILITY,
    propositions_mod.PRED_API_OPERATION: CLASS_CAPABILITY,
    propositions_mod.PRED_MCP: CLASS_CAPABILITY,
    propositions_mod.PRED_ENDPOINT: CLASS_CAPABILITY,
    propositions_mod.PRED_OPERATED_BY: CLASS_OPERATOR,
    propositions_mod.PRED_ISSUED_BY: CLASS_IDENTITY,
    propositions_mod.PRED_LICENSE: CLASS_IDENTITY,
    propositions_mod.PRED_REGISTRATION: CLASS_IDENTITY,
    propositions_mod.PRED_AFFILIATION: CLASS_TERMS,
    propositions_mod.PRED_DISTRIBUTION: CLASS_TERMS,
    propositions_mod.PRED_FULFILLMENT: CLASS_TERMS,
    propositions_mod.PRED_AVAILABILITY: CLASS_AVAILABILITY,
}

WITHDRAWABLE = frozenset({propositions_mod.PRED_CAPABILITY,
                          propositions_mod.PRED_API_OPERATION,
                          propositions_mod.PRED_MCP,
                          propositions_mod.PRED_LICENSE,
                          propositions_mod.PRED_AFFILIATION,
                          propositions_mod.PRED_DISTRIBUTION})


def _index(items: list[dict]) -> dict:
    """Index assertions by (type, discriminator) so lists compare stably."""
    indexed = {}
    for item in items:
        kind = item.get("assertion_type")
        value = item.get("value") or {}
        if kind == assertions_mod.ASSERTION_CAPABILITY:
            key = (kind, value.get("capability"))
        elif kind == assertions_mod.ASSERTION_ENDPOINT:
            key = (kind, value.get("host"))
        else:
            key = (kind, None)
        indexed[key] = value
    return indexed


def _direction(kind: str, before, after) -> str | None:
    if kind in (assertions_mod.ASSERTION_REFUND, assertions_mod.ASSERTION_CANCELLATION):
        try:
            return "narrower" if after < before else "broader"
        except TypeError:
            return None
    if kind == assertions_mod.ASSERTION_PRICE:
        try:
            return "higher" if after > before else "lower"
        except TypeError:
            return None
    return None


def compare_assertions(previous: list[dict], current: list[dict]) -> list[dict]:
    """Assertion-level deltas. Co-occurrence is never treated as corroboration."""
    before, after = _index(previous), _index(current)
    deltas = []
    for key in sorted(set(before) | set(after), key=lambda k: (str(k[0]), str(k[1]))):
        old, new = before.get(key), after.get(key)
        if old == new:
            continue
        kind = key[0]
        change_class = ASSERTION_CLASS.get(kind, CLASS_TERMS)
        state = ("removed" if new is None else "added" if old is None else "changed")
        detail = {"assertion_type": kind, "discriminator": key[1], "state": state}
        if kind in (assertions_mod.ASSERTION_REFUND, assertions_mod.ASSERTION_CANCELLATION) \
                and state == "changed":
            field = "days" if kind == assertions_mod.ASSERTION_REFUND else "notice_days"
            direction = _direction(kind, (old or {}).get(field), (new or {}).get(field))
            detail["direction"] = direction
            detail["material"] = True
        elif kind == assertions_mod.ASSERTION_PRICE and state == "changed":
            detail["direction"] = _direction(kind, (old or {}).get("amount"),
                                             (new or {}).get("amount"))
            detail["material"] = True
        elif state == "removed" and kind in (assertions_mod.ASSERTION_CAPABILITY,
                                             assertions_mod.ASSERTION_ENDPOINT,
                                             assertions_mod.ASSERTION_LICENSE):
            detail["material"] = True
            detail["direction"] = "withdrawn"
        elif state == "added" and kind in (assertions_mod.ASSERTION_CAPABILITY,
                                           assertions_mod.ASSERTION_ENDPOINT,
                                           assertions_mod.ASSERTION_LICENSE):
            detail["material"] = False
            detail["direction"] = "added"
        else:
            detail["material"] = change_class in CONSEQUENTIAL
        detail["before"] = old
        detail["after"] = new
        detail["change_class"] = change_class
        deltas.append(detail)
    return deltas


def _index_propositions(items: list[dict]) -> dict:
    indexed = {}
    for item in items:
        predicate = item.get("predicate")
        if not predicate:
            continue
        indexed[(predicate, propositions_mod._principal(predicate,
                                                        item.get("object") or {}))] = item
    return indexed


def compare_propositions(previous: list[dict], current: list[dict]) -> list[dict]:
    """Proposition-level deltas, checked separately from assertions.

    Assertions record that a page mentioned something; propositions record what
    it claimed. A withdrawn API operation or a narrower refund window can be
    visible here while the assertion set is unchanged.
    """
    before, after = _index_propositions(previous or []), _index_propositions(current or [])
    removed = [key for key in before if key not in after]
    added = [key for key in after if key not in before]
    deltas, paired_removed, paired_added = _pair_value_changes(before, after, removed, added)
    for key in sorted(set(removed) - paired_removed, key=lambda k: (str(k[0]), str(k[1]))):
        predicate = key[0]
        change_class = PROPOSITION_CLASS.get(predicate, CLASS_TERMS)
        detail = {"predicate": predicate, "state": "removed",
                  "before": before[key].get("object"), "after": None,
                  "object": before[key].get("object"),
                  "change_class": change_class}
        if key[1] is None:
            detail["material"] = False
            detail["direction"] = "unstated"
            detail["note"] = ("one side of this comparison states no value for the predicate, so "
                              "the difference is added specificity rather than an established "
                              "commercial change")
        else:
            detail["material"] = predicate in WITHDRAWABLE or change_class in CONSEQUENTIAL
            detail["direction"] = "withdrawn" if predicate in WITHDRAWABLE else "gone"
        deltas.append(detail)
    for key in sorted(set(added) - paired_added, key=lambda k: (str(k[0]), str(k[1]))):
        predicate = key[0]
        change_class = PROPOSITION_CLASS.get(predicate, CLASS_TERMS)
        detail = {"predicate": predicate, "state": "added",
                  "before": None, "after": after[key].get("object"),
                  "object": after[key].get("object"),
                  "change_class": change_class}
        if key[1] is None:
            detail["material"] = False
            detail["direction"] = "newly_specified"
            detail["note"] = ("one side of this comparison states no value for the predicate, so "
                              "the difference is added specificity rather than an established "
                              "commercial change")
        else:
            detail["material"] = False
            detail["direction"] = "newly_observed"
            detail["note"] = ("a proposition seen for the first time may describe a long-standing "
                              "condition; its first observation is not its creation date")
        deltas.append(detail)
    return deltas


def _pair_value_changes(before, after, removed, added) -> tuple:
    """Bind a withdrawal and an addition of one predicate into one transition.

    Keying a proposition by its principal value means a changed value produced two
    records: the old value marked removed, the new value marked added. Nothing tied
    them together, so a refund window that moved from 30 days to 14 read as "a refund
    window was withdrawn" plus "a refund window was first observed", and a buyer
    could not see the transition at all.

    Pairing is only done where both sides state exactly one value for a predicate
    that is single-valued by definition. Two values on either side is the
    coexistence case, where choosing a pair would invent the transition.
    """
    deltas, paired_removed, paired_added = [], set(), set()
    gone_by_predicate, new_by_predicate = {}, {}
    for key in removed:
        gone_by_predicate.setdefault(key[0], []).append(key)
    for key in added:
        new_by_predicate.setdefault(key[0], []).append(key)
    for predicate, gone in gone_by_predicate.items():
        if predicate not in propositions_mod.SINGLE_VALUED:
            continue
        appeared = new_by_predicate.get(predicate) or []
        if len(gone) != 1 or len(appeared) != 1:
            continue
        old_key, new_key = gone[0], appeared[0]
        if old_key[1] is None or new_key[1] is None:
            # One side states no value at all. That is added specificity, not a value
            # that moved, and pairing it would turn "the page started stating a
            # period" into "the period changed".
            continue
        change_class = PROPOSITION_CLASS.get(predicate, CLASS_TERMS)
        deltas.append({
            "predicate": predicate,
            "state": "changed",
            "before": before[old_key].get("object"),
            "after": after[new_key].get("object"),
            "change_class": change_class,
            "material": True,
            "direction": "changed",
            "note": ("one surface states a different value for a single-valued condition "
                     "on two observations; the date of the change is not established by "
                     "this comparison, only that the earlier reading preceded the later"),
        })
        paired_removed.add(old_key)
        paired_added.add(new_key)
    return deltas, paired_removed, paired_added


def classify(
    *,
    previous: dict | None,
    current: dict | None,
    surface_type: str | None = None,
) -> dict | None:
    """Classify a transition between two readings of one surface.

    `previous` and `current` are stored readings with `assertions`, `raw_digest`,
    `normalized_digest` and `status`. A None `previous` means first observation
    (no change event). A None `current` means the surface could not be read, and
    that is an availability fact with explicit uncertainty, never a finding that
    a business disappeared.
    """
    if previous is None:
        return None

    if current is None:
        return {
            "change_class": CLASS_UNCERTAIN,
            "consequential": False,
            "uncertain": True,
            "detail": {"event": "retrieval_failed", "surface_type": surface_type,
                       "note": ("a failed retrieval is an operational fact; it does not "
                                "establish that the representation changed or that the "
                                "business ceased operating")},
        }

    prev_status, curr_status = previous.get("status"), current.get("status")
    if prev_status == 200 and curr_status != 200:
        if curr_status in (403, 429) or (curr_status or 0) >= 500:
            return {
                "change_class": CLASS_UNCERTAIN,
                "consequential": False,
                "uncertain": True,
                "detail": {"event": "surface_unreadable", "from_status": prev_status,
                           "to_status": curr_status, "surface_type": surface_type,
                           "note": "the surface could not be read; this is not a change finding"},
            }
        if curr_status == 404 or curr_status == 410:
            return {
                "change_class": CLASS_AVAILABILITY,
                "consequential": False,
                "uncertain": True,
                "detail": {"event": "surface_missing", "from_status": prev_status,
                           "to_status": curr_status, "surface_type": surface_type,
                           "note": ("the surface no longer answers at this location; the "
                                    "representation may have moved, been withdrawn, or be "
                                    "served differently to this collector")},
            }

    if previous.get("raw_digest") == current.get("raw_digest"):
        return None

    if previous.get("normalized_digest") == current.get("normalized_digest"):
        return {
            "change_class": CLASS_TERMS,
            "consequential": False,
            "uncertain": False,
            "detail": {"event": "raw_only_change", "surface_type": surface_type,
                       "note": "bytes differ but normalized content is identical"},
        }

    deltas = compare_assertions(previous.get("assertions") or [], current.get("assertions") or [])
    proposition_deltas = compare_propositions(previous.get("propositions") or [],
                                              current.get("propositions") or [])
    material = [d for d in deltas if d.get("material")]
    material_propositions = [d for d in proposition_deltas if d.get("material")]
    comparable = bool(previous.get("assertions") or current.get("assertions")
                      or previous.get("propositions") or current.get("propositions"))
    if not comparable:
        return {
            "change_class": CLASS_UNCERTAIN,
            "consequential": False,
            "uncertain": True,
            "detail": {"event": "content_changed_without_comparable_assertions",
                       "surface_type": surface_type,
                       "deltas": [],
                       "note": ("the bytes and the normalized text differ, but nothing "
                                "extractable was recorded on either side, so nothing was "
                                "compared and the commercial consequence is not established "
                                "in either direction")},
        }
    if not material and not material_propositions:
        return {
            "change_class": CLASS_TERMS,
            "consequential": False,
            "uncertain": False,
            "detail": {"event": "content_changed", "surface_type": surface_type,
                       "deltas": deltas,
                       "proposition_deltas": proposition_deltas[:20],
                       "note": "normalized content changed without a material assertion change"},
        }

    classes = sorted({d["change_class"] for d in material} |
                     {d["change_class"] for d in material_propositions})

    rotating = surface_type == "homepage" and set(classes) <= {CLASS_CAPABILITY}
    if rotating:
        return {
            "change_class": CLASS_CAPABILITY,
            "change_classes": classes,
            "consequential": False,
            "uncertain": True,
            "detail": {"event": "capability_change_on_rotating_surface",
                       "surface_type": surface_type,
                       "deltas": material,
                       "proposition_deltas": material_propositions[:20],
                       "requires_confirmation": True,
                       "note": ("promotional surfaces rotate capability wording between reads; "
                                "a capability change here is not evidence of a commercial "
                                "change until it persists across consecutive readings")},
        }

    return {
        "change_class": classes[0] if len(classes) == 1 else CLASS_TERMS,
        "change_classes": classes,
        "consequential": True,
        "uncertain": False,
        "detail": {"event": "material_assertion_change", "surface_type": surface_type,
                   "deltas": material,
                   "proposition_deltas": material_propositions[:20]},
    }
