#!/usr/bin/env python3
"""Operational status for the acquisition lane, from records rather than intent.

This exists because a configured schedule is not evidence that a scheduler ran.
It reads the checkpoint the cycle publishes with the corpus and answers three
questions that are easy to confuse:

- did anything acquire recently, and how far behind is the clock;
- is the gap the schedule's fault or the source's;
- what can this environment not measure at all.

Exit codes: 0 current, 1 stale, 2 no usable checkpoint, 3 misconfigured input.

Usage:
    python3 ops/acquisition_status.py --state .estcheck-home/acquisition-state.json
    python3 ops/acquisition_status.py --state s.json --json
"""
import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path


def parse_instant(value):
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def describe(state, *, now=None, warn_after_intervals=3.0):
    now = now or datetime.now(timezone.utc)
    last = parse_instant(state.get("last_completed_at"))
    interval_seconds = state.get("interval_seconds") or 21600
    interval_hours = interval_seconds / 3600.0
    expected_next = parse_instant(state.get("next_expected_at"))
    if expected_next is None and last is not None:
        expected_next = last + timedelta(seconds=interval_seconds)
    status = {
        "cycle": state.get("last_completed_cycle"),
        "last_completed_at": state.get("last_completed_at"),
        "last_ok": state.get("last_ok"),
        "consecutive_failures": state.get("consecutive_failures"),
        "interval_hours": round(interval_hours, 2),
        "next_expected_at": (expected_next.strftime("%Y-%m-%dT%H:%M:%SZ")
                             if expected_next else None),
        "observations": state.get("observations"),
        "head_hash": state.get("last_head_hash"),
    }
    if last is None:
        status.update({"state": "unmeasured", "hours_since": None,
                       "reason": "the checkpoint records no completed cycle"})
        return status
    hours = (now - last).total_seconds() / 3600.0
    if hours <= interval_hours * 1.25:
        verdict = "current"
    elif hours <= interval_hours * warn_after_intervals:
        verdict = "late"
    else:
        verdict = "stale"
    missed = 0
    if expected_next is not None and now > expected_next:
        # The first window that passed without a cycle is already missed; dividing the
        # overdue time alone would report zero for an hour late and hide it.
        missed = 1 + int((now - expected_next).total_seconds() // interval_seconds)
    status.update({
        "hours_since": round(hours, 2),
        "state": verdict,
        "missed_windows": missed,
        "stale_after_hours": round(interval_hours * warn_after_intervals, 2),
        "reason": {
            "current": "the last completed cycle is inside its interval",
            "late": "the last completed cycle is late but inside the alarm window",
            "stale": "no completed cycle inside the alarm window; the clock is not advancing",
        }[verdict],
    })
    if state.get("last_ok") is False:
        status["reason"] = "the last recorded cycle did not verify, whatever its age"
    return status


def render(status):
    lines = [f"acquisition lane: {status.get('state')}"]
    for key in ("cycle", "last_completed_at", "hours_since", "interval_hours",
                "next_expected_at", "missed_windows", "last_ok", "consecutive_failures",
                "observations", "head_hash", "reason"):
        if key in status and status[key] is not None:
            lines.append(f"  {key}: {status[key]}")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--state", default=None,
                        help="cycle checkpoint (default: $ESTCHECK_HOME/acquisition-state.json)")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--warn-after-intervals", type=float, default=3.0,
                        help="how many intervals late counts as stale (default 3)")
    parser.add_argument("--allow-stale", action="store_true",
                        help="report staleness but exit 0, for a diagnostic run")
    args = parser.parse_args()

    import os
    path = Path(args.state) if args.state else Path(
        os.environ.get("ESTCHECK_HOME", ".")) / "acquisition-state.json"
    if not path.exists():
        status = {"state": "unavailable", "path": str(path),
                  "reason": "no cycle checkpoint exists in this data directory"}
        print(json.dumps(status, indent=1) if args.json else render(status))
        return 2
    try:
        state = json.loads(path.read_text())
    except ValueError as exc:
        status = {"state": "unreadable", "path": str(path), "reason": str(exc)}
        print(json.dumps(status, indent=1) if args.json else render(status))
        return 2
    status = describe(state, warn_after_intervals=args.warn_after_intervals)
    status["path"] = str(path)
    print(json.dumps(status, indent=1) if args.json else render(status))
    if status["state"] == "stale" and not args.allow_stale:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
