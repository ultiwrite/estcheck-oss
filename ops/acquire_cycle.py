#!/usr/bin/env python3
"""One acquisition cycle that is safe to run on infrastructure the operator does not own.

`ops/scheduled_run.py` already executes one correct cycle: lock, per-step timeouts,
bounded retries, receipts. What it cannot do is survive the host. `ops/accumulate_loop.py`
solved that by staying alive in a detached process, which is exactly the architecture
that lost the corpus: the process died with the machine, and nothing restarted it.

This script is the cycle as a *replaceable unit*. It is started by a durable scheduler
(GitHub Actions today), given an empty machine, and must rebuild enough state to
continue the same ledger and leave behind custody the next cycle can resume from:

- a *bootstrap*: restore the newest custody set this repository holds, so a fresh runner
  continues the corpus instead of starting a second one;
- an *expiring lease* naming the cycle, so two overlapping runners cannot both append;
- an *idempotent cycle identifier*, so a re-run of the same window is a no-op rather than
  a duplicate observation;
- *bounded children*: every subprocess runs in its own process group, is killed as a
  group on timeout, and is reaped before the cycle reports. Orphans are counted and
  reported, because the previous host failure was an exhaustion of exactly that resource;
- a *durable checkpoint* recording the last completed cycle and the next expected one, so
  a missed cycle is visible as a gap rather than inferred from silence;
- an *exit code* that distinguishes "ran and verified" from "ran and did not verify".

It does not schedule itself. Nothing here claims persistence beyond what the scheduler
that invoked it actually provides.
"""
import argparse
import base64
import hashlib
import json
import os
import platform
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import sqlite3

LEASE_FILE = "acquire.lease.json"
STATE_FILE = "acquisition-state.json"
REPORT_FILE = "acquisition-cycle.json"
CUSTODY_DIR = "custody"
COMMITMENT_FILE = "commitment.json"
OUTCOMES_FILE = "acquisition-outcomes.json"
DEFAULT_INTERVAL_SECONDS = 6 * 3600
EXIT_INTEGRITY = 1
EXIT_USAGE = 2
EXIT_LOCKED = 5


def now_iso(epoch=None) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch if epoch is not None else time.time()))


def home() -> Path:
    return Path(os.environ.get("ESTCHECK_HOME", ROOT))


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {} if default is None else default


def write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(payload, indent=1, sort_keys=True) + "\n")
    os.replace(temp, path)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def cycle_identifier(explicit: str | None, interval: int, epoch: float | None = None) -> str:
    """A window identifier, not a random id: the same window cannot append twice."""
    if explicit:
        return explicit
    epoch = time.time() if epoch is None else epoch
    slot = int(epoch // interval)
    return "cycle-" + time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(slot * interval))


class Lease:
    """An exclusive, expiring claim on the corpus for one cycle."""

    def __init__(self, path: Path, cycle_id: str, ttl_seconds: int):
        self.path = path
        self.cycle_id = cycle_id
        self.ttl = ttl_seconds
        self.held = False

    def _current(self) -> dict:
        return read_json(self.path, {})

    def acquire(self) -> dict:
        existing = self._current()
        if existing:
            expires = existing.get("expires_epoch") or 0
            if existing.get("cycle_id") == self.cycle_id and existing.get("pid") == os.getpid():
                self.held = True
                return {"acquired": True, "reason": "re-entrant", "owner": existing}
            if float(expires) > time.time():
                if existing.get("cycle_id") == self.cycle_id:
                    return {"acquired": False, "reason": "cycle already running",
                            "owner": existing, "expired": False}
                return {"acquired": False, "reason": "another cycle holds an unexpired lease",
                        "owner": existing, "expired": False}
        stolen = existing if existing else None
        payload = {"cycle_id": self.cycle_id, "pid": os.getpid(), "host": platform.node(),
                   "started_at": now_iso(), "started_epoch": time.time(),
                   "expires_epoch": time.time() + self.ttl,
                   "lease_seconds": self.ttl,
                   "replaced": ({"cycle_id": stolen.get("cycle_id"),
                                 "expired_at": now_iso(stolen.get("expires_epoch"))}
                                if stolen else None)}
        write_json(self.path, payload)
        self.held = True
        return {"acquired": True, "reason": "stolen-expired" if stolen else "free",
                "owner": payload, "expired": bool(stolen)}

    def renew(self) -> None:
        if not self.held:
            return
        payload = self._current()
        payload["expires_epoch"] = time.time() + self.ttl
        payload["renewed_at"] = now_iso()
        write_json(self.path, payload)

    def release(self) -> None:
        if self.held:
            payload = self._current()
            if payload.get("cycle_id") == self.cycle_id and payload.get("pid") == os.getpid():
                self.path.unlink(missing_ok=True)
        self.held = False


def descendants() -> list[int]:
    """Pids whose parent is this process: children that were not reaped."""
    found = []
    proc = Path("/proc")
    if not proc.exists():
        return found
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text()
            fields = stat[stat.rindex(")") + 2:].split()
            if int(fields[1]) == os.getpid():
                found.append(int(entry.name))
        except (OSError, ValueError, IndexError):
            continue
    return found


def run_bounded(argv, timeout: int, env: dict) -> dict:
    """Run one child in its own process group and reap the whole group on timeout."""
    began = time.monotonic()
    record = {"argv": argv, "timeout_seconds": timeout}
    popen_kwargs = dict(cwd=str(ROOT), stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, text=True, env=env)
    if os.name == "nt":
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        popen_kwargs["start_new_session"] = True
        popen_kwargs["close_fds"] = True
    try:
        proc = subprocess.Popen(argv, **popen_kwargs)
    except OSError as exc:
        record.update({"ok": False, "error": f"spawn failed: {exc}", "returncode": None})
        return record
    timed_out = False
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        if hasattr(os, "killpg"):
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                proc.kill()
        else:
            proc.kill()
        try:
            out, err = proc.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            out, err = "", ""
    elapsed = round(time.monotonic() - began, 2)
    residual = []
    if hasattr(os, "killpg"):
        try:
            os.killpg(proc.pid, 0)
            residual = ["process group still alive after run"]
        except OSError:
            pass
    record.update({"ok": (proc.returncode == 0) and not timed_out,
                   "returncode": proc.returncode, "timed_out": timed_out,
                   "elapsed_seconds": elapsed,
                   "stdout": out or "",
                   "stderr": err or "",
                   "stdout_tail": (out or "").strip()[-800:],
                   "stderr_tail": (err or "").strip()[-800:],
                   "group_residual": residual,
                   "children_reaped": not descendants()})
    return record


def install_signing_key(keys_dir: Path) -> dict:
    """Restore or generate the collector key, and say which happened.

    The seed is supplied by the scheduler through the environment. It is never
    written anywhere except the private key file this ledger already uses, and
    it is never echoed into a report.
    """
    keys_dir.mkdir(parents=True, exist_ok=True)
    priv = keys_dir / "collector_ed25519.pem"
    pub = keys_dir / "collector_ed25519.pub.pem"
    seed_b64 = os.environ.get("ESTCHECK_KEY_SEED_B64", "").strip()
    state = {"action": None, "key_id": None, "secret_present": bool(seed_b64),
             "predecessor_key_id": None}
    if not priv.exists() and pub.exists():
        predecessor = hashlib.sha256(pub.read_bytes()).hexdigest()[:16]
        archive = keys_dir / "archive"
        archive.mkdir(parents=True, exist_ok=True)
        (archive / f"{predecessor}.pub.pem").write_bytes(pub.read_bytes())
        os.chmod(archive / f"{predecessor}.pub.pem", 0o644)
        state["predecessor_key_id"] = predecessor
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives import serialization
    except ImportError:
        state["action"] = "cryptography-unavailable"
        state["signing_capable"] = priv.exists()
        return state
    if seed_b64:
        key = Ed25519PrivateKey.from_private_bytes(base64.b64decode(seed_b64))
        priv.write_bytes(key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption()))
        os.chmod(priv, 0o600)
        pub.write_bytes(key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
        state["action"] = "installed-from-secret"
    elif priv.exists():
        state["action"] = "reused-existing"
    else:
        key = Ed25519PrivateKey.generate()
        priv.write_bytes(key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption()))
        os.chmod(priv, 0o600)
        pub.write_bytes(key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
        state["action"] = "generated-ephemeral"
    if pub.exists():
        state["key_id"] = hashlib.sha256(pub.read_bytes()).hexdigest()[:16]
    state["signing_capable"] = priv.exists()
    return state


def restore_bootstrap(baseline: Path, target_home: Path) -> dict:
    """Continue the existing corpus instead of starting a second one.

    The keyring install happens on every path, not only the copy path: a corpus
    that arrives as two downloaded files already has a database, and skipping the
    install there produced a ledger whose first 90 records named a key nothing on
    the runner held.
    """
    db = target_home / "ledger.db"
    result = {"action": "kept-existing", "source": str(db)}
    if not db.exists():
        candidate = (Path(baseline) / "ledger.db") if baseline else None
        if candidate is not None and candidate.exists():
            shutil.copy2(candidate, db)
            companion = candidate.parent / (candidate.name + ".keys.json")
            if companion.exists():
                shutil.copy2(companion, target_home / (db.name + ".keys.json"))
            result = {"action": "restored-from-baseline", "source": str(candidate),
                      "sha256": sha256_file(db)}
        else:
            return {"action": "empty-ledger", "source": None, "keyring": None}
    companion = target_home / (db.name + ".keys.json")
    result["keyring"] = install_keyring(companion) if companion.exists() else None
    result["keyring_merged"] = merge_baseline_keyring(baseline)
    result["head"] = ledger_facts(target_home).get("head_record_hash")
    return result


def merge_baseline_keyring(baseline: Path | None) -> dict | None:
    """Union the committed keyring into whatever the runner restored.

    A custody set published by a run that could not authenticate a prefix will
    carry only the keys that run held. The committed baseline remembers the keys
    of the earlier segments, so it is merged in rather than trusted either way.
    """
    if not baseline:
        return None
    companion = Path(baseline) / "ledger.db.keys.json"
    if not companion.exists():
        return None
    try:
        return install_keyring_document(json.loads(companion.read_text()), home() / "keys")
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}


def install_keyring(companion: Path) -> dict:
    """Make the restored ledger able to authenticate its own history.

    Copying the public keyring file next to the database is not enough: the
    verification keyring is read from the keys directory, so a bootstrap that
    only copies files restores a ledger that can prove its hash chain and cannot
    authenticate one record.
    """
    try:
        return install_keyring_document(json.loads(companion.read_text()), home() / "keys")
    except Exception as exc:  # a failed install must be reported, not swallowed
        return {"installed": [], "error": f"{type(exc).__name__}: {exc}"}


def install_keyring_document(document: dict, keys_dir: Path) -> dict:
    """Add every published public key to the keyring, never replacing one.

    Installing is additive on purpose. A custody set can legitimately arrive with
    an active key that is not the one this runner holds, and the committed baseline
    can know keys a published set forgot. Overwriting the active key in either
    direction drops the key that signed part of the history, which leaves those
    records unauthenticated without changing a byte of them.

    Key ids are derived from the key material, not from the label a document used.
    """
    keys_dir = Path(keys_dir)
    (keys_dir / "archive").mkdir(parents=True, exist_ok=True)
    local_pub = keys_dir / "collector_ed25519.pub.pem"
    published = dict(document.get("public_keys") or {})
    entries = {}
    for pem in published.values():
        if "PRIVATE KEY" in pem:
            raise ValueError("refusing to install a document holding private key material")
        entries[hashlib.sha256(pem.encode()).hexdigest()[:16]] = pem

    if local_pub.exists():
        local_active = hashlib.sha256(local_pub.read_bytes()).hexdigest()[:16]
    else:
        declared = document.get("active_key_id")
        declared_pem = published.get(declared)
        if declared_pem is None:
            local_active = None
        else:
            local_pub.write_bytes(declared_pem.encode("utf-8"))
            os.chmod(local_pub, 0o644)
            local_active = hashlib.sha256(declared_pem.encode("utf-8")).hexdigest()[:16]

    archived = []
    for key_id, pem in entries.items():
        if key_id == local_active:
            continue
        target = keys_dir / "archive" / f"{key_id}.pub.pem"
        target.write_bytes(pem.encode("utf-8"))
        os.chmod(target, 0o644)
        archived.append(key_id)
    return {"installed": sorted(entries) or ([local_active] if local_active else []),
            "archived": sorted(archived), "active_key_id": local_active,
            "signing_capable": (keys_dir / "collector_ed25519.pem").exists()}


def ledger_facts(home_path: Path) -> dict:
    db = home_path / "ledger.db"
    if not db.exists():
        return {"present": False}
    conn = None
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        count = conn.execute("SELECT COUNT(*) AS c FROM observations").fetchone()["c"]
        first = conn.execute("SELECT observed_at FROM observations ORDER BY rowid ASC LIMIT 1").fetchone()
        last = conn.execute("SELECT observed_at FROM observations ORDER BY rowid DESC LIMIT 1").fetchone()
        head = conn.execute("SELECT record_hash FROM observations ORDER BY rowid DESC LIMIT 1").fetchone()
        entities = conn.execute("SELECT COUNT(DISTINCT domain) AS c FROM observations").fetchone()["c"]
        truncated = conn.execute(
            "SELECT COUNT(*) AS c FROM content_objects WHERE body_truncated = 1").fetchone()["c"]
        return {"present": True, "observations": count,
                "entities": entities,
                "first_observed_at": first["observed_at"] if first else None,
                "last_observed_at": last["observed_at"] if last else None,
                "head_record_hash": head["record_hash"] if head else None,
                "retention_truncated": truncated}
    except sqlite3.Error as exc:
        return {"present": True, "error": str(exc)}
    finally:
        if conn is not None:
            conn.close()


def missed_cycles(state: dict, interval: int, now_epoch: float) -> dict:
    last = state.get("last_completed_epoch")
    if not last:
        return {"known": False, "reason": "no completed cycle recorded on this host"}
    expected = float(last) + interval
    overdue = max(0, int(now_epoch - expected))
    return {"known": True, "last_completed_at": state.get("last_completed_at"),
            "expected_next_at": now_iso(expected),
            "overdue_seconds": overdue,
            "missed_windows": int(overdue // interval),
            "missed": overdue > 0}


def newest_commitment(home_path: Path) -> tuple[Path, dict] | None:
    """The highest chain position the collector committed to on this host.

    The cycle itself calls `scheduled_run`, which anchors the head and requests an
    RFC 3161 token. Those artefacts landed in the run directory and stopped there:
    the ledger row records the token's digest and serial, but nothing a third party
    can re-verify. A commitment whose token is not replicated is an assertion about
    a timestamp rather than a timestamp anyone can check, so the token travels with
    the ledger from here on.
    """
    heads = home_path / "anchors" / "repo" / "heads"
    if not heads.exists():
        return None
    best = None
    for path in sorted(heads.glob("*.json")):
        if path.name.endswith(".rfc3161.json"):
            continue
        try:
            body = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        head = int(body.get("chain_head") or 0)
        if best is None or head > best[0]:
            best = (head, path, body)
    if best is None:
        return None
    return best[1], best[2]


def replicate_commitment(home_path: Path, dest_dir: Path) -> dict | None:
    """Copy the newest commitment and its token beside the ledger it covers."""
    found = newest_commitment(home_path)
    if found is None:
        return None
    path, body = found
    names = [path.name]
    shutil.copy2(path, dest_dir / path.name)
    token = path.with_name(path.name + ".tsr")
    evidence = path.with_name(path.name + ".rfc3161.json")
    stamp = {}
    if token.exists():
        shutil.copy2(token, dest_dir / token.name)
        names.append(token.name)
    if evidence.exists():
        shutil.copy2(evidence, dest_dir / evidence.name)
        names.append(evidence.name)
        try:
            stamp = json.loads(evidence.read_text())
        except ValueError:
            stamp = {}
    verification = stamp.get("verification") or {}
    return {
        "commitment_id": path.stem,
        "files": names,
        "ledger_id": body.get("ledger_id"),
        "chain_head": body.get("chain_head"),
        "head_hash": body.get("head_hash"),
        "statement_hash": body.get("statement_hash"),
        "anchor_key_id": body.get("anchor_key_id"),
        "token_present": token.exists(),
        "gen_time": stamp.get("gen_time"),
        "tsa_url": stamp.get("tsa_url"),
        "serial": stamp.get("serial"),
        "token_verified_on_the_collector": bool(verification.get("ok")),
        "establishes": (["an independent authority observed these exact commitment bytes before "
                         "gen_time"] if token.exists() else []),
        "verify": (f"python3 ops/verify_anchor.py {path.name} --token {path.name}.tsr "
                   "--public-key <the active PEM from ledger.db.keys.json>") if token.exists() else None,
    }

def carry_state(home_path: Path, dest_dir: Path) -> dict | None:
    """Publish the cycle checkpoint with the corpus.

    The checkpoint is what tells the next run whether a window was missed. It lived
    only in the data directory, and a fresh runner starts with no data directory at
    all, so every cycle reported "no completed cycle recorded on this host" and a
    missed window could never be detected. Carrying it in the set makes the next
    cycle able to say when it was last here.
    """
    source = home_path / STATE_FILE
    if not source.exists():
        return None
    shutil.copy2(source, dest_dir / STATE_FILE)
    return {"file": STATE_FILE, "sha256": sha256_file(dest_dir / STATE_FILE)}


def carry_outcomes(home_path: Path, dest_dir: Path) -> dict | None:
    """Publish the per-entity acquisition record beside the set.

    The collect step printed counts and discarded the per-entity detail, so a
    counterparty that failed could only be diagnosed by repeating the acquisition.
    The file is carried next to the signed manifest rather than inside it: it is
    operational record, not part of what a restore needs, and rewriting a manifest
    that is already signed would break the signature that makes the set checkable.
    """
    source = home_path / OUTCOMES_FILE
    if not source.exists():
        return None
    shutil.copy2(source, dest_dir / OUTCOMES_FILE)
    return {"file": OUTCOMES_FILE, "sha256": sha256_file(dest_dir / OUTCOMES_FILE),
            "covered_by_manifest": False}


def custody_export(home_path: Path, cycle_id: str, report: dict) -> dict:
    """Write one immutable custody set through the canonical custody module.

    `estcheck.custody` owns backup-set format, immutability, manifest signing and
    verification. This cycle does not reimplement any of it: it only decides where
    the volume is and when a set is due.
    """
    from estcheck import custody
    from estcheck.ledger import Ledger

    backend = custody.LocalDirectoryBackend(home_path / CUSTODY_DIR)
    ledger = Ledger()
    try:
        result = custody.write_set(ledger, backend, set_id=cycle_id,
                                   notes=f"acquisition cycle {cycle_id} on {platform.node()}")
    except custody.CustodyError as exc:
        return {"written": False, "reason": str(exc)}
    finally:
        ledger.close()
    prefix = result.get("prefix")
    directory = home_path / CUSTODY_DIR / prefix if prefix else None
    commitment = replicate_commitment(home_path, directory) if directory else None
    state_carried = carry_state(home_path, directory) if directory else None
    outcomes_carried = carry_outcomes(home_path, directory) if directory else None
    if directory is not None:
        write_json(directory / COMMITMENT_FILE, {
            "format": "estcheck-cycle-commitment",
            "format_version": 1,
            "cycle_id": cycle_id,
            "written_at": now_iso(),
            "commitment": commitment,
            "manifest": {"file": "manifest.json",
                         "manifest_hash": result.get("manifest_hash"),
                         "signed": result.get("signed")},
            "state": state_carried,
            "note": ("the custody manifest is produced and signed by "
                     "estcheck/custody.py; this sidecar carries the commitment and "
                     "its token beside it, because rewriting a manifest that is "
                     "already signed would break its signature"),
        })
    return {"written": True, "dir": str(directory) if directory else None,
            "set_id": result.get("set_id"), "manifest_hash": result.get("manifest_hash"),
            "signed": result.get("signed"), "objects": result.get("objects"),
            "head_hash": result.get("head_hash"), "chain_head": result.get("chain_head"),
            "commitment": commitment,
            "commitment_published": bool(commitment and commitment.get("token_present")),
            "state_carried": state_carried,
            "outcomes_carried": outcomes_carried}


def main() -> int:
    parser = argparse.ArgumentParser(description="One bounded, leased, idempotent acquisition cycle.")
    parser.add_argument("--home", default=None)
    parser.add_argument("--baseline", default=None)
    parser.add_argument("--cycle-id", default=None)
    parser.add_argument("--interval-hours", type=float, default=DEFAULT_INTERVAL_SECONDS / 3600)
    parser.add_argument("--lease-minutes", type=int, default=60)
    parser.add_argument("--limit-entities", type=int, default=10)
    parser.add_argument("--max-requests", type=int, default=40)
    parser.add_argument("--max-items", type=int, default=40)
    parser.add_argument("--step-timeout", type=int, default=600)
    parser.add_argument("--deadline-minutes", type=float, default=35)
    parser.add_argument("--skip-collect", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--report", default=None)
    args = parser.parse_args()

    if args.home:
        os.environ["ESTCHECK_HOME"] = args.home
    home_path = home()
    home_path.mkdir(parents=True, exist_ok=True)
    interval = max(1, int(args.interval_hours * 3600))
    started = time.monotonic()
    cycle_id = cycle_identifier(args.cycle_id, interval)
    state_path = home_path / STATE_FILE
    state = read_json(state_path, {})
    report_path = Path(args.report) if args.report else home_path / REPORT_FILE

    if not args.force and state.get("last_completed_cycle") == cycle_id:
        payload = {"ok": True, "skipped": True, "cycle_id": cycle_id,
                   "reason": "this cycle already completed on this corpus; nothing appended",
                   "previous_report": str(report_path)}
        print(json.dumps(payload, indent=1))
        return 0

    lease = Lease(home_path / LEASE_FILE, cycle_id, args.lease_minutes * 60)
    claimed = lease.acquire()
    if not claimed["acquired"]:
        payload = {"ok": False, "cycle_id": cycle_id, "lease": claimed,
                   "reason": claimed["reason"],
                   "note": "a second writer is refused rather than serialised; the corpus is append-only"}
        print(json.dumps(payload, indent=1))
        write_json(report_path.with_suffix(".refused.json"), payload)
        return EXIT_LOCKED

    env = dict(os.environ)
    env["ESTCHECK_HOME"] = str(home_path)
    python = sys.executable
    steps = {}
    try:
        bootstrap = restore_bootstrap(Path(args.baseline) if args.baseline else None, home_path)
        keys = install_signing_key(home_path / "keys")

        if not args.skip_collect:
            steps["collect"] = run_bounded(
                [python, "ops/scheduled_run.py",
                 "--limit-entities", str(args.limit_entities),
                 "--max-requests", str(args.max_requests),
                 "--max-items", str(args.max_items),
                 "--timeout", str(args.step_timeout),
                 # The cadence plan narrows the candidate set to the surfaces it
                 # considers due, which for an unobserved cohort is the wrong
                 # question: it asked "what is stale" when the answer needs to be
                 # "what has never been seen". Collection orders by need itself -
                 # never observed, then stalest - so the plan only shrank the pool
                 # to a set that was mostly already known. Breadth first until the
                 # cohort is covered; staleness ordering takes over naturally once
                 # it is.
                 "--ignore-cadence"],
                min(args.step_timeout * 3, int(args.deadline_minutes * 60)), env)
            lease.renew()
        over_deadline = time.monotonic() - started > args.deadline_minutes * 60
        if over_deadline:
            steps["verify"] = {"ok": False, "skipped": True,
                               "reason": "deadline reached before verification"}
        else:
            steps["verify"] = run_bounded(
                [python, "ledger.py", "verify"], 300, env)

        facts = ledger_facts(home_path)
        verified = {}
        try:
            verified = json.loads(steps["verify"].get("stdout") or "{}")
        except ValueError:
            verified = {"ok": False, "reason": "verification output was not JSON"}
        for step in steps.values():
            step.pop("stdout", None)
            step.pop("stderr", None)
        checked = verified.get("checked") or 0
        integrity_ok = bool(verified.get("ok")) and (
            bool(verified.get("fully_authenticated")) or checked == 0)
        bits = {"ok": verified.get("ok"),
                "fully_authenticated": verified.get("fully_authenticated"),
                "checked": verified.get("checked"),
                "head_hash": verified.get("head_hash"),
                "signing_capable": verified.get("signing_capable"),
                "reason": verified.get("reason")}

        report = {
            "ok": integrity_ok,
            "cycle_id": cycle_id,
            "started_at": now_iso(),
            "home": str(home_path),
            "host": platform.node(),
            "bootstrap": bootstrap,
            "signing": keys,
            "lease": claimed,
            "steps": steps,
            "integrity": bits,
            "ledger": facts,
            "missed_cycles": missed_cycles(state, interval, time.time()),
            "elapsed_seconds": round(time.monotonic() - started, 2),
            "orphaned_children": descendants(),
            "concurrency": {"mode": "single-writer lease",
                            "lease_seconds": args.lease_minutes * 60,
                            "children_bounded": True},
        }
        lease.renew()
        # The checkpoint is written before the custody set is exported, because the
        # export is what carries it. Written afterwards, as it was, a fresh runner
        # exported a set with no state file every single time: the checkpoint never
        # travelled, so the next cycle had nothing to compare against and every
        # report said "no completed cycle recorded on this host" while unobserved
        # hours accumulated invisibly.
        failures = 0 if integrity_ok else int(state.get("consecutive_failures") or 0) + 1
        state.update({"last_completed_cycle": cycle_id,
                      "last_completed_at": report["started_at"],
                      "last_completed_epoch": time.time(),
                      "last_ok": integrity_ok,
                      "consecutive_failures": failures,
                      "last_head_hash": bits.get("head_hash"),
                      "observations": facts.get("observations"),
                      "next_expected_at": now_iso(time.time() + interval),
                      "interval_seconds": interval})
        write_json(state_path, state)
        report["custody"] = custody_export(home_path, cycle_id, report)
        write_json(report_path, report)
        home_report = home_path / REPORT_FILE
        if home_report != report_path:
            write_json(home_report, report)
        print(json.dumps(report, indent=1))
        return 0 if integrity_ok else EXIT_INTEGRITY
    finally:
        lease.release()


if __name__ == "__main__":
    sys.exit(main())
