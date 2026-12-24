"""Measured intelligence quality, separated from collection activity.

Activity counts (requests, rows, runs) say that the collector ran. They do not
say that the corpus is useful. This module reports both, and keeps the
distinction explicit:

- activity metrics describe work performed;
- usefulness metrics describe evidence that could support a commercial decision;
- reliability metrics describe retrieval, extraction and evidentiary reliability
  as three different things, because a reachable page can be wrong and an
  unreachable page can belong to an honest business.
"""

import time
from collections import Counter, defaultdict

from . import config, observation, propositions, temporal, trust

COMMERCIAL_ASSERTIONS = frozenset({
    "refund_window", "cancellation_terms", "price", "subscription_terms",
    "operator_disclosure", "issuer_disclosure", "license_claim",
    "commercial_endpoint",
})
SOFT_ASSERTIONS = frozenset({"capability_declaration", "founding_year"})

RETRIEVAL_CLASSES = ("ok", "unchanged", "blocked", "not_found", "server_error",
                     "network_error", "other")


def _days_between(earlier, later):
    if not earlier or not later:
        return None
    try:
        a = time.mktime(time.strptime(earlier, config.TIMESTAMP_FORMAT))
        b = time.mktime(time.strptime(later, config.TIMESTAMP_FORMAT))
        return round((b - a) / 86400.0, 2)
    except ValueError:
        return None


def _retrieval_class(row):
    status = row.get("http_status")
    if row.get("ok") and status in (200, None):
        return "ok"
    if status == 304:
        return "unchanged"
    if status in (401, 403, 429):
        return "blocked"
    if status in (404, 410):
        return "not_found"
    if status is not None and status >= 500:
        return "server_error"
    if row.get("failure_class") in ("unavailable",) or row.get("error"):
        return "network_error"
    return "other"


def source_reliability(ledger, since=None) -> dict:
    """Retrieval reliability per source, never conflated with truthfulness."""
    attempts = [row for row in ledger.retrieval_attempts(limit=100000)
                if not since or row["attempted_at"] >= since]
    by_source = defaultdict(lambda: Counter())
    for row in attempts:
        by_source[row["source"]][_retrieval_class(row)] += 1
    out = {}
    for source, counts in sorted(by_source.items()):
        total = sum(counts.values())
        answered = counts["ok"] + counts["unchanged"]
        out[source] = {
            "attempts": total,
            "by_class": dict(counts),
            "retrieval_reliability": round(answered / total, 4) if total else None,
            "limitation": ("retrieval reliability is not source truthfulness and not extraction "
                           "fidelity; an accessible source may publish inaccurate claims"),
        }
    return out


def extraction_reliability(ledger) -> dict:
    """How often a stored reading yielded a commercially usable assertion."""
    observations = ledger.observations(limit=100000)
    assertion_rows = ledger.assertions(limit=100000)
    by_observation = Counter(row["observation_id"] for row in assertion_rows)
    commercial = Counter(row["observation_id"] for row in assertion_rows
                         if row["assertion_type"] in COMMERCIAL_ASSERTIONS)
    total = len(observations)
    return {
        "observations": total,
        "with_any_assertion": sum(1 for row in observations if by_observation[row["id"]]),
        "with_commercial_assertion": sum(1 for row in observations if commercial[row["id"]]),
        "yield_rate": round(sum(1 for row in observations if commercial[row["id"]]) / total, 4)
        if total else None,
        "assertion_counts": dict(Counter(row["assertion_type"] for row in assertion_rows)),
        "limitation": ("a reading with no commercial assertion may still be useful; a reading "
                       "with many capability mentions may be marketing prose"),
    }


def report(ledger, now=None) -> dict:
    now = config.validate_timestamp(now or config.utcnow(), "now")
    assets = ledger.assets_summary()
    observations = ledger.observations(limit=100000)
    assertions = ledger.assertions(limit=100000)
    changes = ledger.changes(limit=100000)
    runs = ledger.collection_runs(limit=200)
    reliability = source_reliability(ledger)
    extraction = extraction_reliability(ledger)

    proposition_rows = ledger.propositions(limit=100000)
    propositions_by_domain = defaultdict(int)
    predicates = Counter(row["predicate"] for row in proposition_rows)
    for row in proposition_rows:
        propositions_by_domain[row["domain"]] += 1

    commercial_by_entity = defaultdict(int)
    for row in assertions:
        if row["assertion_type"] in COMMERCIAL_ASSERTIONS:
            commercial_by_entity[row["domain"]] += 1
    entities = {row["domain"] for row in observations}
    meaningful = sorted(d for d in entities if commercial_by_entity.get(d))
    insufficient = sorted(entities - set(meaningful))

    latest_by_domain = {}
    for row in observations:
        current = latest_by_domain.get(row["domain"])
        if current is None or row["observed_at"] > current["observed_at"]:
            latest_by_domain[row["domain"]] = row
    stale = []
    for domain, row in latest_by_domain.items():
        block = temporal.build_temporal(retrieval_time=row["observed_at"],
                                        assertion_time=row["observed_at"])
        age = temporal.currency(block, now, 30)
        if age["status"] == temporal.STALE:
            stale.append({"domain": domain, "age_days": age["age_days"]})

    consequential = [row for row in changes if row["consequential"]]
    last_run = runs[0] if runs else None
    return {
        "measured_at": now,
        "activity": {
            "observations": assets["observations_total"],
            "authenticated_observations": assets["observations_authenticated"],
            "retrieval_attempts": assets["retrieval_attempts"],
            "collection_runs": assets["collection_runs"],
            "changes_recorded": assets["commercial_changes"],
            "last_run": last_run["started_at"] if last_run else None,
            "last_run_skipped_unchanged": last_run["skipped_unchanged"] if last_run else None,
        },
        "usefulness": {
            "entities_with_meaningful_evidence": len(meaningful),
            "entities_with_insufficient_evidence": len(insufficient),
            "meaningful_entities": meaningful[:50],
            "insufficient_entities": insufficient[:50],
            "assertions_total": len(assertions),
            "assertions_commercial": sum(1 for a in assertions
                                         if a["assertion_type"] in COMMERCIAL_ASSERTIONS),
            "assertions_soft": sum(1 for a in assertions
                                   if a["assertion_type"] in SOFT_ASSERTIONS),
            "requests_per_useful_observation": (
                round(assets["retrieval_attempts"] / extraction["with_commercial_assertion"], 2)
                if extraction["with_commercial_assertion"] else None),
            "distinct_source_origins": assets["distinct_sources"],
            "distinct_assertion_types": len({a["assertion_type"] for a in assertions}),
            "propositions_total": len(proposition_rows),
            "propositions_commercial": sum(1 for row in proposition_rows
                                           if row["predicate"] in propositions.COMMERCIAL_PREDICATES),
            "propositions_with_conditions": sum(1 for row in proposition_rows
                                                if row["conditions"]),
            "propositions_with_exceptions": sum(1 for row in proposition_rows
                                                if row["exceptions"]),
            "propositions_with_geography": sum(1 for row in proposition_rows
                                               if row["geography"]),
            "propositions_current": assets["propositions_current"],
            "propositions_superseded": assets["propositions_superseded"],
            "contradicted_propositions": sum(
                1 for row in proposition_rows
                if row["evidentiary_status"] == propositions.STATUS_CONTRADICTED),
            "entities_with_propositions": len(propositions_by_domain),
            "distinct_proposition_predicates": len(predicates),
            "proposition_extraction_versions": {
                str(row["v"]): row["c"] for row in ledger.conn.execute(
                    "SELECT json_extract(extraction_method, '$.version') AS v,"
                    " COUNT(*) AS c FROM commercial_propositions GROUP BY v").fetchall()},
            "proposition_predicates": dict(predicates.most_common()),
            "requests_per_proposition": (
                round(assets["retrieval_attempts"] / len(proposition_rows), 2)
                if proposition_rows else None),
            "proposition_note": ("propositions express a claim with its conditions, geography "
                                 "and evidentiary status; assertions record that a topic was "
                                 "mentioned"),
        },
        "changes": {
            "total": len(changes),
            "consequential": len(consequential),
            "informational": len(changes) - len(consequential),
            "uncertain": sum(1 for c in changes if c["uncertain"]),
            "corrected": "not tracked as a field; a corrected classification is appended, not rewritten",
        },
        "freshness": {
            "stale_entities": len(stale),
            "examples": stale[:10],
            "window_days": 30,
        },
        "reliability": {"retrieval": reliability, "extraction": extraction},
        "coverage": {
            "historical_days": _days_between(assets["first_observation"], now),
            "first_observation": assets["first_observation"],
            "last_observation": assets["last_observation"],
            "entities": len(entities),
            "surfaces": assets["commercial_surfaces"],
        },
        "attestations": {
            "total": assets["attestations_total"],
            "active": assets["attestations_active"],
            "note": "an implemented attestation schema is not an authenticated relationship",
        },
        "honesty": [
            "activity counts are not commercial usefulness",
            "retrieval reliability is not source truthfulness",
            "a signed observation is not an independently verified source claim",
            "controlled test fixtures are not counted here; only this ledger's records are",
        ],
    }
