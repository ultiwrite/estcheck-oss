#!/usr/bin/env python3
"""A detached accumulation loop: the mechanism that makes time an input.

`ops/scheduled_run.py` executes one cycle correctly and refuses to overlap itself.
What it does not do is trigger itself. This process does that: it runs cycles on a
fixed interval, writes durable scheduling state, survives a killed child, and
stops on a signal or a stop file.

What this is and is not:

- it is independent of an interactive agent session: once detached it runs on its
  own clock and its own receipts;
- it is not infrastructure-independent. It dies with the host. Once the process
  ends, nothing resumes it, so `accumulation-state.json` records both the last and
  the next expected cycle and the operator can see the gap rather than infer it.

The interval is deliberately slow. Accumulation is bounded by politeness to
sources, not by how fast a loop can run.
"""
import argparse
import json
import os
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE_FILE = "accumulation-state.json"
LOCK_FILE = "accumulate.lock"
STOP_FILE = "accumulate.stop"
LOG_FILE = "accumulation-cycles.jsonl"


def home() -> Path:
    return Path(os.environ.get("ESTCHECK_HOME", ROOT))


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def read_state(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text())
    except (json.JSONDecodeError, OSError):
        return {}


def write_state(path: Path, state: dict) -> None:
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(state, indent=1, sort_keys=True) + "\n")
    os.replace(temp, path)


def acquire_lock(lock_path: Path) -> bool:
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(lock_path, "x")
    except FileExistsError:
        age = None
        try:
            age = time.time() - lock_path.stat().st_mtime
        except OSError:
            pass
        if age is not None and age > 6 * 3600:
            lock_path.unlink(missing_ok=True)
            return acquire_lock(lock_path)
        return False
    handle.write(json.dumps({"pid": os.getpid(), "started_at": now()}) + "\n")
    handle.flush()
    os.fsync(handle.fileno())
    handle.close()
    return True


class Loop:
    def __init__(self, args):
        self.args = args
        self.state_path = home() / STATE_FILE
        self.log_path = home() / LOG_FILE
        self.lock_path = home() / LOCK_FILE
        self.stop_path = home() / STOP_FILE
        self.run_id = uuid.uuid4().hex
        self.stopping = False

    def handle_signal(self, signum, _frame):
        self.stopping = True
        self.write({"last_signal": int(signum), "stopping": True})

    def write(self, extra: dict) -> dict:
        state = read_state(self.state_path)
        state.update(extra)
        state["run_id"] = self.run_id
        state["pid"] = os.getpid()
        state["updated_at"] = now()
        write_state(self.state_path, state)
        return state

    def cycle(self, index: int) -> dict:
        argv = [sys.executable, str(ROOT / "ops" / "scheduled_run.py"),
                "--max-requests", str(self.args.max_requests),
                "--limit-entities", str(self.args.limit_entities),
                "--max-items", str(self.args.max_items),
                "--timeout", str(self.args.step_timeout)]
        if self.args.skip_anchor:
            argv.append("--skip-anchor")
        started = time.time()
        record = {"cycle": index, "started_at": now(), "argv": argv[3:]}
        try:
            completed = subprocess.run(argv, cwd=str(ROOT), capture_output=True, text=True,
                                       timeout=self.args.cycle_timeout)
            record["exit"] = completed.returncode
            record["ok"] = completed.returncode == 0
            tail = (completed.stdout or "").strip().splitlines()[-3:]
            record["stdout_tail"] = tail
            if completed.returncode != 0:
                record["stderr_tail"] = (completed.stderr or "").strip().splitlines()[-5:]
        except subprocess.TimeoutExpired:
            record["exit"] = None
            record["ok"] = False
            record["timeout"] = True
        except Exception as exc:  # a broken child must not end the loop
            record["exit"] = None
            record["ok"] = False
            record["error"] = f"{type(exc).__name__}: {exc}"
        record["seconds"] = round(time.time() - started, 2)
        record["finished_at"] = now()
        with open(self.log_path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, sort_keys=True) + "\n")
        return record

    def run(self) -> int:
        if not acquire_lock(self.lock_path):
            print(json.dumps({"started": False,
                              "reason": "another accumulation loop holds the lock",
                              "state": read_state(self.state_path)}, indent=1))
            return 0
        signal.signal(signal.SIGTERM, self.handle_signal)
        signal.signal(signal.SIGINT, self.handle_signal)
        self.stop_path.unlink(missing_ok=True)
        self.write({"started_at": now(), "interval_seconds": self.args.interval_seconds,
                    "cycles_planned": self.args.cycles, "cycles_completed": 0,
                    "stopping": False})
        index = 0
        try:
            while not self.stopping:
                index += 1
                record = self.cycle(index)
                cycles = read_state(self.state_path).get("cycles_completed", 0) + 1
                next_at = time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                        time.gmtime(time.time() + self.args.interval_seconds))
                self.write({"cycles_completed": cycles,
                            "last_cycle": record,
                            "last_cycle_started_at": record["started_at"],
                            "last_cycle_ok": record["ok"],
                            "last_cycle_seconds": record["seconds"],
                            "next_cycle_at": next_at})
                if self.args.cycles and index >= self.args.cycles:
                    break
                deadline = time.time() + self.args.interval_seconds
                while time.time() < deadline and not self.stopping:
                    if self.stop_path.exists():
                        self.stopping = True
                        break
                    time.sleep(min(5, max(0.2, deadline - time.time())))
        finally:
            self.write({"finished_at": now(), "stopping": True, "next_cycle_at": None,
                        "cycles_completed": read_state(self.state_path).get("cycles_completed", 0)})
            self.lock_path.unlink(missing_ok=True)
        print(json.dumps(read_state(self.state_path), indent=1))
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--interval-seconds", type=int, default=300)
    parser.add_argument("--cycles", type=int, default=0, help="0 runs until signalled")
    parser.add_argument("--max-requests", type=int, default=20)
    parser.add_argument("--limit-entities", type=int, default=8)
    parser.add_argument("--max-items", type=int, default=12)
    parser.add_argument("--step-timeout", type=int, default=300)
    parser.add_argument("--cycle-timeout", type=int, default=900)
    parser.add_argument("--skip-anchor", action="store_true")
    parser.add_argument("--daemon", action="store_true",
                        help="detach from the controlling terminal before running")
    args = parser.parse_args()
    if args.daemon:
        if os.fork() > 0:
            print(json.dumps({"detached": True, "pid_note": "parent exiting",
                              "state_file": str(home() / STATE_FILE)}, indent=1))
            return 0
        os.setsid()
        devnull = os.open(os.devnull, os.O_RDWR)
        os.dup2(devnull, 0)
        log = os.open(str(home() / "accumulate.out"), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        os.dup2(log, 1)
        os.dup2(log, 2)
    return Loop(args).run()


if __name__ == "__main__":
    sys.exit(main())
