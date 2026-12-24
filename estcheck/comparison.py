"""Cross-counterparty comparison over what the corpus actually asserts.

The temptation in a comparative product is to fill every column. This one does the
opposite: it reports what each counterparty documents, marks the rest unknown, and
publishes the unknown rate next to the finding. A buyer deciding whether to purchase
from a provider needs to know that nine of ten counterparts say nothing about a
refund window, because "silent" and "none" are different facts and only one of them
is a reason to walk away.

Three conditions are compared because the corpus holds enough of them to be useful
and they mean the same thing across providers: whether a refund right is documented
at all, whether paid plans renew automatically, and whether the counterparty
documents a machine-callable interface an agent could act through.

Prices are deliberately absent. Sixty-nine price propositions exist, and they are
per-month, per-seat, per-million-token, per-transaction and per-unit in currencies
that do not convert into each other. Comparing them would produce a table that looks
like intelligence and is not.
"""

PREDICATES = ("refund_window", "subscription_renewal", "mcp_capability")

SNAPSHOT = "comparative_snapshot"


def _rows(ledger, predicate: str) -> list[dict]:
    return ledger.propositions(None, predicate=predicate)


def coverage(ledger, domains: list[str] | None = None) -> dict:
    """How much was observed, per counterparty, and for how long.

    A comparison is only as good as the interval it sits in, so the interval is
    carried per counterparty rather than one timestamp for the whole table.
    """
    rows = ledger.conn.execute(
        "SELECT domain, COUNT(*) AS observations, COUNT(DISTINCT source) AS surfaces,"
        " MIN(observed_at) AS first_observed, MAX(observed_at) AS last_observed"
        " FROM observations GROUP BY domain").fetchall()
    entries = {}
    for row in rows:
        entries[row["domain"]] = {
            "observations": row["observations"], "surfaces": row["surfaces"],
            "first_observed": row["first_observed"], "last_observed": row["last_observed"],
            "span_hours": _hours(row["first_observed"], row["last_observed"]),
        }
    if domains:
        entries = {domain: entry for domain, entry in entries.items() if domain in set(domains)}
    return entries


def _hours(first, last):
    if not first or not last:
        return 0.0
    import datetime
    parse = datetime.datetime.fromisoformat
    try:
        start = parse(str(first).replace("Z", "+00:00"))
        end = parse(str(last).replace("Z", "+00:00"))
    except ValueError:
        return 0.0
    return round((end - start).total_seconds() / 3600, 2)


def _evidence(row: dict, source_urls: dict | None = None) -> dict:
    observation_id = row.get("observation_id")
    return {"observation_id": observation_id,
            "observed_at": (row.get("temporal") or {}).get("observed_at")
            or row.get("created_at"),
            "source": row.get("source"),
            "source_url": (source_urls or {}).get(observation_id),
            "evidentiary_status": row.get("evidentiary_status")}


def _source_urls(ledger, observation_ids: list) -> dict:
    """The page each cited observation actually read, so a buyer can check it.

    An observation identity resolves in the operator's ledger, which is not much use
    to someone outside it. The URL is the one thing a reader can fetch for themselves,
    and it carries no retained text.
    """
    import json

    wanted = [value for value in observation_ids if value]
    if not wanted:
        return {}
    placeholders = ",".join("?" for _ in wanted)
    rows = ledger.conn.execute(
        f"SELECT id, payload FROM observations WHERE id IN ({placeholders})",
        wanted).fetchall()
    urls = {}
    for row in rows:
        try:
            payload = json.loads(row["payload"])
        except (TypeError, ValueError):
            continue
        url = payload.get("url")
        if url:
            urls[row["id"]] = url
    return urls


def refund_state(row: dict) -> dict:
    """One refund statement, keeping a stated denial distinct from an absence.

    The extractor emits `available: false` only when the page says refunds are not
    available. That is an answer. A page that never mentions refunds produces no
    proposition at all, which is a different fact and must not render the same way:
    collapsing the two turns "GitHub says no refunds" into "refunds unknown" and
    turns an absence into a negative finding.
    """
    obj = row.get("object") or {}
    days = obj.get("days")
    return {"stated": True, "available": obj.get("available"),
            "window_days": days, "window_known": days is not None,
            "full_refund_stated": bool(obj.get("full")),
            "statements": 1, "negations_also_stated": False}


def renewal_state(row: dict) -> dict:
    obj = row.get("object") or {}
    value = obj.get("auto_renew")
    return {"documented": value is not None, "auto_renew": value}


def capability_state(row: dict) -> dict:
    obj = row.get("object") or {}
    return {"documented": True, "component": obj.get("component"),
            "protocol": obj.get("protocol")}


def _reduce_refunds(states: list[dict]) -> dict:
    """Pick the strongest statement without hiding a coexisting denial.

    A counterparty may legitimately say "refunds within 30 days" and "gift cards
    are non-refundable" on the same surface. Both are true, so the table carries the
    dated affirmative as the cell and records that a denial was also stated rather
    than choosing one and discarding the other.
    """
    affirmative = [s for s in states if s["available"] is True]
    denials = [s for s in states if s["available"] is False]
    chosen = next((s for s in affirmative if s["window_known"]), None)
    if chosen is None:
        chosen = (affirmative or denials or states)[0]
    chosen = dict(chosen)
    chosen["statements"] = len(states)
    chosen["negations_also_stated"] = bool(affirmative and denials)
    return chosen


def compare(ledger, domains: list[str] | None = None, *, predicates=PREDICATES) -> dict:
    """Build one comparative snapshot over the predicates the corpus can support."""
    wanted = set(domains) if domains else None
    cover = coverage(ledger, list(wanted) if wanted else None)
    collected: dict[str, dict] = {}

    def slot(domain):
        return collected.setdefault(domain, {"domain": domain, "refund": None,
                                             "refunds": [], "renewal": None,
                                             "capability": None, "evidence": []})

    per_predicate = {}
    for predicate in predicates:
        rows = [row for row in _rows(ledger, predicate)
                if not wanted or row.get("domain") in wanted]
        per_predicate[predicate] = len(rows)
        for row in rows:
            domain = row.get("domain")
            if not domain:
                continue
            entry = slot(domain)
            entry["evidence"].append({"predicate": predicate,
                                      "_observation_id": row.get("observation_id"),
                                      "row": row})
            if predicate == "refund_window":
                entry["refunds"].append(refund_state(row))
            elif predicate == "subscription_renewal":
                entry["renewal"] = renewal_state(row)
            elif predicate == "mcp_capability":
                state = capability_state(row)
                existing = entry["capability"]
                component = state.get("component")
                if existing:
                    seen = existing.get("components") or []
                    entry["capability"] = {
                        "documented": True,
                        "components": sorted({c for c in seen + [component] if c})}
                else:
                    entry["capability"] = {"documented": True,
                                           "components": [c for c in [component] if c]}

    urls = _source_urls(ledger, [item["_observation_id"]
                                 for entry in collected.values()
                                 for item in entry["evidence"]])
    for domain, entry in collected.items():
        entry["evidence"] = [{"predicate": item["predicate"],
                              **_evidence(item["row"], urls)}
                             for item in entry["evidence"]]
        refunds = entry.pop("refunds", [])
        if refunds:
            entry["refund"] = _reduce_refunds(refunds)
        entry["coverage"] = cover.get(domain, {"observations": 0, "surfaces": 0,
                                               "first_observed": None, "last_observed": None,
                                               "span_hours": 0.0})
        entry["evidence"] = entry["evidence"][:12]

    rows = [collected[domain] for domain in sorted(collected)]
    observed = sorted(cover)
    window = _window(cover)
    head = ledger.last_record()
    refunded = [r for r in rows if r["refund"]]
    available = [r for r in refunded if r["refund"]["available"] is True]
    denied = [r for r in refunded if r["refund"]["available"] is False]
    windowed = [r for r in available if r["refund"]["window_known"]]
    return {
        "format": "estcheck-comparison", "format_version": 1, "kind": SNAPSHOT,
        "ledger_id": ledger.ledger_id(),
        "corpus_head": {"ledger_id": ledger.ledger_id(), "chain_head": ledger.chain_head(),
                        "head_hash": head["record_hash"] if head else "0" * 64},
        "observed_through": ledger.conn.execute(
            "SELECT MAX(observed_at) AS m FROM observations").fetchone()["m"],
        "observation_window": window,
        "predicates": list(predicates),
        "counts": {
            "counterparties_observed": len(observed),
            "counterparties_in_table": len(rows),
            "counterparties_silent_on_all_three": len(observed) - len(rows),
            "with_refund_stated": len(refunded),
            "with_refund_available": len(available),
            "with_refund_denied": len(denied),
            "with_refund_window_known": len(windowed),
            "with_refund_denial_beside_an_offer": sum(
                1 for r in refunded if r["refund"]["negations_also_stated"]),
            "with_renewal_stated": sum(1 for r in rows if r["renewal"]),
            "with_capability_stated": sum(1 for r in rows if r["capability"]),
            "propositions_by_predicate": per_predicate,
        },
        "unknown_rates": {
            "refund_stated": _rate(len(observed), len(refunded),
                                   "every observed counterparty"),
            "refund_window": _rate(len(available), len(windowed),
                                   "counterparties stating a refund is available"),
            "renewal_terms": _rate(len(observed),
                                   sum(1 for r in rows if r["renewal"]),
                                   "every observed counterparty"),
            "agent_capability": _rate(len(observed),
                                      sum(1 for r in rows if r["capability"]),
                                      "every observed counterparty"),
            "denials_are_answers": {
                "count": len(denied),
                "note": ("these counterparties stated that refunds are not available; "
                         "that is an answer, so they are counted as speaking rather "
                         "than as unknown, and they are not counted as offering a "
                         "refund either")},
            "note": ("a counterparty with no row content here is one whose observed "
                     "surfaces did not state the condition; silence is not a denial and "
                     "is not a zero"),
        },
        "counterparties": rows,
        "establishes": [
            "what each listed counterparty stated about these conditions on the surfaces "
            "EstCheck observed during the window",
            "the observation identity behind every cell, so a reader can go and check it",
            "how many observed counterparties are silent on each condition, and how many "
            "stated the opposite of it",
        ],
        "does_not_establish": [
            "that a counterparty not documenting a condition does not offer it",
            "that a stated denial is the whole of a counterparty's refund policy: a denial "
            "observed on one surface does not speak for products that surface never covered",
            "that these terms are current after the observation window",
            "that prices are comparable: no price is shown, because units and currencies "
            "in this corpus do not convert into each other",
            "that the extraction captured every condition on every page",
            "that counterparties outside the table were equally observed; they were "
            "observed and said nothing that matched these three conditions",
        ],
    }


def _rate(total: int, found: int, basis: str) -> dict:
    return {"of": total, "found": found, "unknown": total - found,
            "unknown_fraction": round((total - found) / total, 3) if total else None,
            "basis": basis}


def _window(cover: dict) -> dict:
    firsts = [entry["first_observed"] for entry in cover.values() if entry["first_observed"]]
    lasts = [entry["last_observed"] for entry in cover.values() if entry["last_observed"]]
    if not firsts or not lasts:
        return {"first_observed": None, "last_observed": None, "span_hours": 0.0}
    return {"first_observed": min(firsts), "last_observed": max(lasts),
            "span_hours": _hours(min(firsts), max(lasts))}
