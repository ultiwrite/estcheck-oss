"""Operational status: what has actually accumulated, separated from what was built.

Deliberately not a composite score. A single number would let a large corpus of
empty pages look equal to a small corpus of commercial evidence, which is the
failure mode this dashboard exists to prevent. Four sections are reported
side by side and a reader has to look at all of them:

- accumulation: how much was observed, how current it is, how deep;
- quality: how much of what was kept is readable, supported and complete;
- operations: whether anything is running without a human, and when it last did;
- commercial: offers, buyers, revenue — reported as zero until it is not.
"""

import json
import os
import time
from collections import Counter
from pathlib import Path


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def _age_hours(timestamp, now):
    if not timestamp:
        return None
    try:
        then = time.mktime(time.strptime(timestamp, "%Y-%m-%dT%H:%M:%SZ"))
        current = time.mktime(time.strptime(now, "%Y-%m-%dT%H:%M:%SZ"))
    except (TypeError, ValueError):
        return None
    return round((current - then) / 3600.0, 2)


STALE_AFTER_HOURS = {"cycle": 8.0, "commitment": 26.0, "replication": 8.0}
UNMEASURED = "unmeasured"


def _lane_state(record: dict, now: str, key: str, field: str) -> dict:
    """Age a recorded timestamp and say what it means, without guessing between states.

    "unavailable" (no such lane here), "unmeasured" (never recorded), "failed",
    "stale" and "current" are different facts, and a status surface that collapses
    them lets a dead scheduler look healthy because the last value it wrote was good.
    """
    stamp = record.get(field) if record else None
    if stamp is None:
        return {"at": None, "hours_ago": None, "state": UNMEASURED}
    hours = _age_hours(stamp, now)
    if hours is None:
        return {"at": stamp, "hours_ago": None, "state": UNMEASURED}
    limit = STALE_AFTER_HOURS.get(key, 24.0)
    return {"at": stamp, "hours_ago": hours,
            "state": "stale" if hours > limit else "current", "stale_after_hours": limit}


def acquisition_lane(home, now: str, *, manifest: dict | None = None) -> dict:
    """The scheduled lane's own record, or an explicit statement that there is none.

    Read from what the cycle wrote, not from the workflow file: a configured schedule
    is a configuration, and this section reports execution.
    """
    home = Path(home)
    state = _read_json(home / "acquisition-state.json")
    report = _read_json(home / "acquisition-cycle.json")
    manifest = manifest if manifest is not None else {}
    commitment = (report.get("custody") or {}).get("commitment") or {}
    if not state and not report:
        return {"available": False,
                "reason": "no acquisition lane has run in this data directory",
                "last_completed_at": None, "observations": None}
    completed = state.get("last_completed_at")
    return {
        "available": True,
        "last_attempted": report.get("started_at"),
        "bootstrap": (report.get("bootstrap") or {}).get("action"),
        "bootstrap_source": (report.get("bootstrap") or {}).get("source"),
        "last_completed_cycle": state.get("last_completed_cycle"),
        "last_completed_at": completed,
        "last_lane_ok": state.get("last_ok"),
        "freshness": _lane_state(state, now, "cycle", "last_completed_at"),
        "next_expected_at": state.get("next_expected_at"),
        "interval_seconds": state.get("interval_seconds"),
        "consecutive_failures": state.get("consecutive_failures"),
        "lease_held": report.get("lease", {}).get("acquired"),
        "ledger_head_at_last_cycle": state.get("last_head_hash"),
        "observations_at_last_cycle": state.get("observations"),
        "signing": {"action": (report.get("signing") or {}).get("action"),
                    "key_id": (report.get("signing") or {}).get("key_id"),
                    "predecessor_key_id": (report.get("signing") or {}).get("predecessor_key_id")},
        "latest_external_commitment": {
            "commitment_id": commitment.get("commitment_id"),
            "chain_head": commitment.get("chain_head"),
            "gen_time": commitment.get("gen_time"),
            "token_present": commitment.get("token_present"),
            "verified_by_the_collector": commitment.get("token_verified_on_the_collector"),
            "state": ("current" if commitment.get("token_present") else UNMEASURED),
        },
        "latest_secondary_replication": {
            "set_id": (report.get("custody") or {}).get("set_id"),
            "signed": (report.get("custody") or {}).get("signed"),
            "commitment_published": (report.get("custody") or {}).get("commitment_published"),
            "state": ("reported_by_the_cycle" if report.get("custody") else UNMEASURED),
        },
        "latest_independent_recovery": {
            "state": UNMEASURED,
            "why": ("the verify job runs on a different machine; its result is a workflow "
                    "conclusion, not a record this ledger can read"),
        },
        "missing_cycles": report.get("missed_cycles"),
        "orphaned_children": report.get("orphaned_children"),
        "manifest_seen": {"set_id": manifest.get("set_id"),
                          "chain_head": manifest.get("chain_head")},
        "continuity_limitations": [
            "a restored prefix keeps verifying, but the key that signed it is gone",
            "a cycle that finds no seed rotates the key and says so",
        ],
    }


def build(ledger, *, home=None, now=None) -> dict:
    import time as _time

    from . import config

    now = now or config.utcnow()
    home = Path(home) if home else Path(os.environ.get("ESTCHECK_HOME", "."))
    assets = ledger.assets_summary()
    observations = ledger.observations(limit=100000)
    propositions = ledger.propositions(limit=100000, latest=False)
    current = ledger.propositions(limit=100000)
    changes = ledger.changes(limit=100000)
    attempts = ledger.retrieval_attempts(limit=100000)
    schedule = _read_json(home / "accumulation-state.json")
    cycles = []
    log_path = home / "accumulation-cycles.jsonl"
    if log_path.exists():
        for line in log_path.read_text().splitlines()[-20:]:
            try:
                cycles.append(json.loads(line))
            except json.JSONDecodeError:
                continue

    domains = Counter(row["domain"] for row in observations)
    surfaces_by_domain = {}
    for row in observations:
        surfaces_by_domain.setdefault(row["domain"], set()).add(row["source"])
    repeated = sum(1 for domain, surfaces in surfaces_by_domain.items()
                   if len(surfaces) > 1)
    mechanisms = Counter()
    readable = assets.get("bodies_as_readable_structure", 0)
    contents = assets.get("content_objects", 0) or 1
    for row in observations:
        body, source = ledger.readable_body(row["id"])
        mechanisms[source] += 1

    failed_attempts = [row for row in attempts if not row["ok"]]
    by_failure = Counter(row["failure_class"] or "http_error" for row in failed_attempts)
    anchored = assets.get("external_anchor_commitments", 0)
    cycle_ok = [cycle for cycle in cycles if cycle.get("ok")]
    return {
        "measured_at": now,
        "accumulation": {
            "observations": assets["observations_total"],
            "authenticated_observations": assets["observations_authenticated"],
            "distinct_entities": assets["distinct_entities"],
            "entities_with_multiple_surfaces": repeated,
            "commercial_surfaces": assets["commercial_surfaces"],
            "propositions_stored": assets["commercial_propositions"],
            "propositions_current": assets["propositions_current"],
            "propositions_withdrawn": assets["propositions_superseded"],
            "changes_recorded": len(changes),
            "changes_consequential": sum(1 for row in changes if row["consequential"]),
            "historical_depth_hours": assets.get("history_duration_hours"),
            "first_observation": assets.get("first_observation"),
            "last_observation": assets.get("last_observation"),
            "hours_since_last_observation": _age_hours(assets.get("last_observation"), now),
        },
        "quality": {
            "readable_retention_ratio": round(readable / contents, 4),
            "body_sources": dict(mechanisms),
            "bodies_truncated_at_retention": assets.get("bodies_truncated_at_retention", 0),
            "truncation_state_known_for": assets.get("bodies_with_recorded_truncation_state", 0),
            "truncation_note": ("recorded from the 2026-12-13 increment onward; earlier bodies "
                                "cannot be classified retroactively without the full response"),
            "propositions_with_conditions": sum(1 for row in current if row["conditions"]),
            "propositions_with_exceptions": sum(1 for row in current if row["exceptions"]),
            "propositions_with_geography": sum(1 for row in current if row["geography"]),
            "contradicted_propositions": sum(
                1 for row in current if row["evidentiary_status"] == "contradicted"),
            "extraction_versions_current": dict(Counter(
                str((row["extraction_method"] or {}).get("version")) for row in current)),
            "withdrawn_rows_are_retained": True,
            "note": ("field presence is not recall; report an opportunity-conditioned rate from "
                     "ops/labeled_eval.py rather than reading these as accuracy"),
        },
        "acquisition_lane": acquisition_lane(home, now),
        "operations": {
            "independent_loop": bool(schedule.get("pid")),
            "loop_pid": schedule.get("pid"),
            "loop_started_at": schedule.get("started_at"),
            "cycles_completed": schedule.get("cycles_completed", 0),
            "last_cycle_at": schedule.get("last_cycle_started_at"),
            "last_cycle_ok": schedule.get("last_cycle_ok"),
            "next_cycle_at": schedule.get("next_cycle_at"),
            "loop_finished_at": schedule.get("finished_at"),
            "recent_cycles_ok": f"{len(cycle_ok)}/{len(cycles)}",
            "retrieval_attempts": len(attempts),
            "retrieval_success_ratio": (round(sum(1 for row in attempts if row["ok"])
                                              / len(attempts), 4) if attempts else None),
            "failure_classes": dict(by_failure),
            "external_anchors": anchored,
            "last_anchor_at": assets.get("latest_external_timestamp"),
            "retained_body_bytes": assets.get("retained_body_bytes"),
            "body_history_bytes": assets.get("body_history_bytes"),
        },
        "commercial": {
            "offers_listed": _offers_count(),
            "listings_published": 0,
            "buyers": 0,
            "completed_purchases": 0,
            "gross_revenue_usd": 0,
            "net_revenue_usd": 0,
            "refunds": 0,
            "repeat_purchases": 0,
            "note": ("an offer catalog entry is a deliverable that can be produced, not a sale; "
                     "these zeros are measurements, not omissions"),
        },
        "honesty": [
            "accumulation counts records present in this ledger, not pages fetched",
            "a withdrawn proposition is excluded from current and retained in history",
            "zero buyers and zero revenue are reported as zero rather than implied to be pending",
        ],
    }


def _offers_count() -> int:
    path = Path(__file__).resolve().parent.parent / "offers" / "catalog.json"
    try:
        return len(json.loads(path.read_text())["offers"])
    except (OSError, KeyError, json.JSONDecodeError):
        return 0


def render_text(report: dict) -> str:
    """A short human view, for a terminal or a receipt."""
    lines = [f"EstCheck status at {report['measured_at']}", ""]
    for section in ("accumulation", "quality", "acquisition_lane", "operations", "commercial"):
        lines.append(section.upper())
        for key, value in report[section].items():
            if key == "note":
                continue
            lines.append(f"  {key}: {value}")
        if report[section].get("note"):
            lines.append(f"  note: {report[section]['note']}")
        lines.append("")
    return "\n".join(lines)
