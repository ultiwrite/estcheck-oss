"""Bounded collection cadence derived from observed behaviour.

A uniform schedule wastes requests on stable pages and starves volatile ones.
This module proposes which surfaces are due, using only facts the collector
already recorded:

- when a surface was last read;
- whether that read failed, and the recorded backoff;
- how often this entity's surfaces actually produced consequential changes;
- whether the reading produced a commercially meaningful assertion.

It produces a plan. It does not schedule itself, and it does not claim that a
cadence exists until a scheduler runs it.
"""

import time
from collections import Counter

from . import config

BASE_INTERVAL_DAYS = {
    "homepage": 7,
    "rdap": 30,
    "certificate": 30,
    "terms": 14,
    "privacy": 30,
    "refund": 14,
    "cancellation": 14,
    "pricing": 7,
    "service": 14,
    "api_docs": 7,
    "security": 14,
}

MIN_INTERVAL_DAYS = 1
MAX_INTERVAL_DAYS = 45

STRUCTURED_SURFACES = frozenset({"rdap", "certificate", "ucp", "wayback"})


def _retention_state(ledger, domain, source):
    """Whether the retained readings of a surface can be read at all.

    A reading that kept only page code is a coverage gap, not a stable surface:
    nothing can be extracted from it, so re-reading adds evidence the corpus does
    not have. Such a surface is retried once at high priority, and one that stays
    unreadable after that retry is reported as a persistent gap rather than being
    re-read every cycle.
    """
    rows = ledger.conn.execute(
        "SELECT c.body_format FROM observations o JOIN content_objects c"
        " ON c.observation_id = o.id WHERE o.domain = ? AND o.source = ?"
        " ORDER BY o.observed_at DESC LIMIT 3", (domain, source)).fetchall()
    unreadable = sum(1 for row in rows if not row["body_format"])
    return {"readings": len(rows), "unreadable_readings": unreadable,
            "gap": bool(rows) and unreadable == len(rows)}


def _age_days(timestamp, now):
    try:
        then = time.mktime(time.strptime(timestamp, config.TIMESTAMP_FORMAT))
        current = time.mktime(time.strptime(now, config.TIMESTAMP_FORMAT))
    except (TypeError, ValueError):
        return None
    return (current - then) / 86400.0


def _interval_days(ledger, domain, surface_type, consequential_changes):
    base = BASE_INTERVAL_DAYS.get(surface_type, 14)
    if consequential_changes >= 2:
        base = max(MIN_INTERVAL_DAYS, base / 2)
    elif consequential_changes == 0:
        base = min(MAX_INTERVAL_DAYS, base * 2)
    failures = ledger.conn.execute(
        "SELECT MAX(failures) AS f FROM surface_policy WHERE domain=? AND source LIKE ?",
        (config.normalize_domain(domain), f"surface:%")).fetchone()["f"]
    if failures and failures >= 2:
        base = min(MAX_INTERVAL_DAYS, base * 2)
    return base


def plan(ledger, cohort, *, now=None, max_items=40) -> dict:
    now = config.validate_timestamp(now or config.utcnow(), "now")
    changes = ledger.changes(limit=5000)
    consequential_by_domain = Counter(row["domain"] for row in changes
                                       if row["consequential"])
    due, deferred = [], []
    for entity in cohort.get("entities", []):
        domain = config.normalize_domain(entity["domain"])
        surfaces = list(entity.get("surfaces") or [])
        for surface_type in surfaces:
            source = f"surface:{surface_type}"
            policy = ledger.surface_due(domain, source, now)
            latest = ledger.observations(domain=domain, source=source, limit=1)
            last_at = latest[0]["observed_at"] if latest else None
            age = _age_days(last_at, now) if last_at else None
            interval = _interval_days(ledger, domain, surface_type,
                                      consequential_by_domain.get(domain, 0))
            retention = ({"gap": False, "unreadable_readings": 0}
                         if surface_type in STRUCTURED_SURFACES
                         else _retention_state(ledger, domain, source))
            entry = {"domain": domain, "surface_type": surface_type,
                     "last_observed_at": last_at,
                     "age_days": round(age, 2) if age is not None else None,
                     "interval_days": round(interval, 2),
                     "retention_gap": retention["gap"],
                     "consequential_changes": consequential_by_domain.get(domain, 0)}
            if not policy["due"]:
                entry["reason"] = policy["reason"]
                deferred.append(entry)
                continue
            if retention["gap"] and retention["unreadable_readings"] <= 1:
                entry["priority"] = 0
                entry["reason"] = "retained reading is not readable; rereading for coverage"
                due.append(entry)
            elif age is None:
                entry["priority"] = 0
                entry["reason"] = "never observed"
                due.append(entry)
            elif age >= interval:
                entry["priority"] = 1
                entry["reason"] = f"overdue by {round(age - interval, 2)} days"
                due.append(entry)
            else:
                entry["reason"] = f"next read in {round(interval - age, 2)} days"
                if retention["gap"]:
                    entry["reason"] += " (retention gap persists after rereading)"
                deferred.append(entry)
    due.sort(key=lambda item: (item["priority"], -(item["age_days"] or 0)))
    return {
        "as_of": now,
        "cohort": cohort.get("name"),
        "due_count": len(due),
        "deferred_count": len(deferred),
        "due": due[:max_items],
        "truncated": max(0, len(due) - max_items),
        "coverage_gap_reads": sum(1 for item in due if item.get("retention_gap")),
        "persistent_retention_gaps": sum(1 for item in deferred if item.get("retention_gap")),
        "deferred_reasons": {
            "backoff": sum(1 for item in deferred if "backing off" in item.get("reason", "")),
            "not_yet_due": sum(1 for item in deferred
                               if "next read" in item.get("reason", "")),
        },
        "note": ("this is a plan, not a schedule; recurrence exists only when a scheduler "
                 "executes it and that execution is observed"),
    }
