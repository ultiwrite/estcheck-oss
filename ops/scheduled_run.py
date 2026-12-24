#!/usr/bin/env python3
"""One scheduled EstCheck cycle: collect, monitor, verify, publish, timestamp, back up.

This is the scheduler. It does not contain a second collection or monitoring
engine; every step calls the canonical CLI, so a change to the observation
pipeline cannot drift from what the schedule executes.

What it adds around those calls is the operational discipline a cron entry does
not have on its own:

- a single-instance lock, so a slow run and the next scheduled run cannot
  observe the same surfaces concurrently and call the result two observations;
- a stale-lock rule, because a killed process must not stop collection forever;
- per-step runtime limits and bounded retries, with failures classified rather
  than retried blindly;
- one execution receipt per cycle, appended to a JSONL ledger, including what
  was delivered and what failed.

Nothing here sends email. Notifications go to the signed local inbox until the
founder's hold is lifted.
"""
import argparse
import errno
try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
import json
import os
import platform
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CADENCE_HOURS = 24
STALE_LOCK_SECONDS = 3 * 3600
RECEIPTS_FILE = "execution-receipts.jsonl"
# One bounded record per selected entity, published with the cycle so an
# acquisition failure is diagnosable without repeating the acquisition.
ACQUISITION_OUTCOMES = "acquisition-outcomes.json"
RETRYABLE_EXIT = (4,)


def home() -> Path:
    return Path(os.environ.get("ESTCHECK_HOME", ROOT))


class RunLock:
    """A filesystem lock that a killed process cannot hold forever."""

    def __init__(self, path: Path, *, stale_after: int = STALE_LOCK_SECONDS):
        self.path = path
        self.stale_after = stale_after
        self.handle = None
        self.recovered_stale = False

    def acquire(self) -> dict:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for attempt in (1, 2):
            try:
                self.handle = open(self.path, "x")
            except OSError as exc:
                if exc.errno != errno.EEXIST:
                    raise
                owner = self._owner()
                age = self._age()
                if attempt == 1 and age is not None and age > self.stale_after:
                    self.path.unlink(missing_ok=True)
                    self.recovered_stale = True
                    continue
                return {"acquired": False, "owner": owner, "age_seconds": age,
                        "reason": "another run holds the lock"}
            break
        self.handle.write(json.dumps({"pid": os.getpid(), "started_at": _now(),
                                      "started_epoch": time.time()}) + "\n")
        self.handle.flush()
        os.fsync(self.handle.fileno())
        self._hold()
        return {"acquired": True, "recovered_stale": self.recovered_stale}

    def _hold(self):
        if fcntl is None:
            return
        try:
            fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            pass

    def _owner(self):
        try:
            return json.loads(self.path.read_text().splitlines()[0])
        except (OSError, ValueError, IndexError):
            return {"pid": None, "started_at": None}

    def _age(self):
        try:
            return time.time() - float(self._owner().get("started_epoch") or 0)
        except (TypeError, ValueError):
            return None

    def release(self):
        if self.handle is not None:
            try:
                self.handle.close()
            finally:
                self.path.unlink(missing_ok=True)
                self.handle = None


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def run_step(name: str, argv, *, timeout: int, attempts: int = 2) -> dict:
    """Run one canonical command, bounded in time and retried only when retryable."""
    record = {"step": name, "argv": argv, "attempts": [], "started_at": _now()}
    for attempt in range(1, attempts + 1):
        began = time.time()
        try:
            completed = subprocess.run(argv, cwd=str(ROOT), capture_output=True,
                                       text=True, timeout=timeout)
            code = completed.returncode
            detail = (completed.stdout or "").strip()[-600:]
            error = (completed.stderr or "").strip()[-400:]
            timed_out = False
        except subprocess.TimeoutExpired:
            code, detail, error, timed_out = 124, "", "runtime limit exceeded", True
        record["attempts"].append({"attempt": attempt, "exit": code,
                                   "seconds": round(time.time() - began, 1),
                                   "detail": detail, "error": error,
                                   "timed_out": timed_out})
        if code == 0:
            break
        retryable = timed_out or code in RETRYABLE_EXIT
        if not retryable or attempt == attempts:
            break
        time.sleep(min(30, 2 ** attempt))
    final = record["attempts"][-1]
    record["exit"] = final["exit"]
    record["ok"] = final["exit"] == 0
    record["timed_out"] = final["timed_out"]
    record["seconds"] = round(sum(a["seconds"] for a in record["attempts"]), 1)
    record["finished_at"] = _now()
    return record


def delivery_summary(python: str) -> dict:
    code = (
        "import json,sys;"
        "sys.path.insert(0, %r);"
        "from estcheck.ledger import Ledger;"
        "l=Ledger();"
        "d=l.monitor_deliveries(limit=1000);"
        "print(json.dumps({'deliveries': len(d),"
        "'delivered': sum(1 for r in d if r['status']=='delivered'),"
        "'failed': sum(1 for r in d if r['status']=='failed'),"
        "'suppressed': sum(1 for r in d if r['status']=='suppressed'),"
        "'duplicates_refused': sum(1 for r in d if r['status']=='delivered')-len({r['event_id'] for r in d if r['status']=='delivered'})}))" % str(ROOT)
    )
    try:
        completed = subprocess.run([python, "-c", code], capture_output=True, text=True,
                                   timeout=60, cwd=str(ROOT))
        if completed.returncode == 0:
            return json.loads(completed.stdout)
        return {"error": (completed.stderr or "").strip()[-300:]}
    except (subprocess.TimeoutExpired, ValueError) as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}


def ledger_counts(python: str) -> dict:
    code = (
        "import json,sys;"
        "sys.path.insert(0, %r);"
        "from estcheck.ledger import Ledger;"
        "print(json.dumps(Ledger().assets_summary()))" % str(ROOT))
    try:
        completed = subprocess.run([python, "-c", code], capture_output=True, text=True,
                                   timeout=60, cwd=str(ROOT))
        return json.loads(completed.stdout) if completed.returncode == 0 else {}
    except (subprocess.TimeoutExpired, ValueError):
        return {}


def append_receipt(receipt: dict) -> Path:
    path = home() / RECEIPTS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as handle:
        handle.write(json.dumps(receipt, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cohort", default=str(ROOT / "collection" / "cohort.json"))
    parser.add_argument("--limit-entities", type=int, default=12,
                        help="collection breadth per cycle; this is the cost knob, not a target")
    parser.add_argument("--max-requests", type=int, default=60)
    parser.add_argument("--max-items", type=int, default=40,
                        help="surfaces the cadence plan may select for this cycle")
    parser.add_argument("--timeout", type=int, default=900, help="per-step runtime limit")
    parser.add_argument("--skip-collect", action="store_true")
    parser.add_argument("--ignore-cadence", action="store_true",
                        help="collect the configured cohort instead of the due plan")
    parser.add_argument("--skip-anchor", action="store_true")
    parser.add_argument("--skip-backup", action="store_true")
    parser.add_argument("--tsa", default="https://timestamp.sectigo.com")
    parser.add_argument("--fallback-tsa", action="append", default=["http://timestamp.digicert.com"])
    parser.add_argument("--backup-dir", default=None)
    parser.add_argument("--dry-run", action="store_true", help="report the plan and exit")
    args = parser.parse_args()

    python = sys.executable
    lock = RunLock(home() / "scheduler.lock")
    acquired = lock.acquire()
    if not acquired.get("acquired"):
        receipt = {"receipt_version": 1, "run_id": uuid.uuid4().hex, "kind": "scheduled_run",
                   "started_at": _now(), "finished_at": _now(), "ok": False,
                   "skipped": "duplicate_run_prevented", "lock": acquired,
                   "note": "a previous run still holds the scheduler lock; nothing was executed"}
        path = append_receipt(receipt)
        print(json.dumps({**receipt, "receipt_file": str(path)}, indent=1))
        return 0

    receipt = {"receipt_version": 1, "run_id": uuid.uuid4().hex, "kind": "scheduled_run",
               "started_at": _now(), "cadence_hours": DEFAULT_CADENCE_HOURS,
               "owner": {"pid": os.getpid(), "host": platform.node()},
               "lock": {"acquired": True, "recovered_stale": lock.recovered_stale},
               "limits": {"step_timeout_seconds": args.timeout,
                          "max_requests": args.max_requests,
                          "entities_per_cycle": args.limit_entities},
               "steps": []}
    try:
        if args.dry_run:
            receipt["dry_run"] = True
            receipt["ok"] = True
            print(json.dumps(receipt, indent=1))
            return 0
        cohort_for_collect = args.cohort
        if not args.skip_collect:
            plan_path = home() / "schedule-plan.json"
            due_cohort = home() / "cohort-due.json"
            due_cohort.unlink(missing_ok=True)
            plan_step = run_step(
                "cadence-plan",
                [python, "ledger.py", "schedule", "--cohort", args.cohort,
                 "--max-items", str(args.max_items),
                 "--out", str(plan_path), "--cohort-out", str(due_cohort)],
                timeout=300)
            receipt["steps"].append(plan_step)
            receipt["cadence"] = {"plan_file": str(plan_path),
                                  "derived_cohort": str(due_cohort)}
            if plan_step["ok"] and due_cohort.exists() and not args.ignore_cadence:
                plan = json.loads(plan_path.read_text())
                receipt["cadence"].update({"due_count": plan["due_count"],
                                           "deferred_count": plan["deferred_count"],
                                           "truncated": plan["truncated"]})
                cohort_for_collect = str(due_cohort)
            else:
                receipt["cadence"]["fallback"] = "configured cohort"
            receipt["steps"].append(run_step(
                "collect",
                [python, "ledger.py", "collect", "--cohort", cohort_for_collect,
                 "--limit", str(args.limit_entities),
                 "--max-requests", str(args.max_requests),
                 "--outcomes", str(home() / ACQUISITION_OUTCOMES),
                 "--summary"],
                timeout=args.timeout))
        receipt["steps"].append(run_step(
            "monitors", [python, "ledger.py", "monitors", "run"], timeout=args.timeout))
        receipt["steps"].append(run_step(
            "verify", [python, "ledger.py", "verify", "--refresh-state"], timeout=300))
        verify_ok = next(s for s in receipt["steps"] if s["step"] == "verify")["ok"]
        if verify_ok and not args.skip_anchor:
            export_path = home() / "anchors" / f"export-{_now()[:10]}.json"
            export_path.parent.mkdir(parents=True, exist_ok=True)
            receipt["steps"].append(run_step(
                "export", [python, "ledger.py", "export", "--out", str(export_path)],
                timeout=300))
            receipt["steps"].append(run_step(
                "anchor-commit",
                [python, "ledger.py", "anchor-commit", "--export", str(export_path)],
                timeout=300))
            stamp_argv = [python, "ledger.py", "anchor-stamp", "--tsa", args.tsa]
            for fallback in args.fallback_tsa:
                stamp_argv += ["--fallback", fallback]
            receipt["steps"].append(run_step("anchor-stamp", stamp_argv, timeout=300,
                                             attempts=2))
        elif not verify_ok:
            receipt["steps"].append({"step": "anchor-commit", "ok": False, "exit": None,
                                     "skipped": "ledger did not verify; refusing to publish a bad head"})
        if not args.skip_backup:
            backup_dir = Path(args.backup_dir) if args.backup_dir else home() / "backups"
            backup_dir.mkdir(parents=True, exist_ok=True)
            receipt["steps"].append(run_step(
                "backup",
                [python, "ledger.py", "backup",
                 "--dest", str(backup_dir / f"ledger-{_now()[:10]}.db")],
                timeout=600))
        receipt["delivery"] = delivery_summary(python)
        receipt["assets"] = ledger_counts(python)
        receipt["ok"] = all(step.get("ok", False) for step in receipt["steps"])
    finally:
        lock.release()
        receipt["finished_at"] = _now()
        path = append_receipt(receipt)

    print(json.dumps({**receipt, "receipt_file": str(path),
                      "steps": [{k: s.get(k) for k in ("step", "ok", "exit", "seconds", "skipped")}
                                for s in receipt["steps"]]}, indent=1))
    return 0 if receipt.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
