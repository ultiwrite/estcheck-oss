"""Durable custody for accumulated observations.

A corpus that exists in one execution environment is one deletion away from
being a claim about data nobody can inspect. This module is the mechanism that
moves a corpus into custody and, more importantly, proves that what came back is
what was stored.

Three properties matter and are kept separate:

- **Completeness.** A backup set is only useful if every required object is
  present. A manifest lists them, and a restore verifies the list before it
  writes anything.
- **Integrity.** Each object is bound by digest and the manifest is signed and
  hash-chained, so an altered database, keyring or manifest is detected rather
  than restored.
- **Authority.** A restored environment can verify history but cannot sign new
  records. Recovery does not silently grant the power to forge the future.

The backend interface is deliberately small. `LocalDirectoryBackend` is a real,
usable volume; `MemoryBackend` exists for tests; `HTTPSObjectBackend` writes and
reads immutable objects through caller-supplied URLs so that no credential ever
lives in this repository. An object store is configuration, not a rewrite.
"""
import datetime
import hashlib
import json
import os
import secrets
import sqlite3
import time
from pathlib import Path

from . import config, trust
from .ledger import Ledger, canonical_json, ledger_identity, schema_drift, utcnow

SET_FORMAT = "estcheck-custody-set"
SET_VERSION = 1
MANIFEST_NAME = "manifest.json"
DATABASE_NAME = "ledger.db"
KEYRING_NAME = "ledger.db.keys.json"
REQUIRED_OBJECTS = (DATABASE_NAME, KEYRING_NAME)
OPTIONAL_OBJECTS = ("corpus-manifest.json", "commitments.json", "anchors.json")
DEFAULT_RETAIN = 3
ENCRYPTION_KEY_ENV = "ESTCHECK_BACKUP_KEY"


class CustodyError(Exception):
    pass


class IncompleteSet(CustodyError):
    def __init__(self, missing, set_id=None):
        self.missing = list(missing)
        self.set_id = set_id
        super().__init__("backup set is incomplete; missing: " + ", ".join(self.missing))


def sha256_hex(data) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


class MemoryBackend:
    """In-memory storage. Immutable writes are enforced like a real object store."""

    name = "memory"

    def __init__(self):
        self.objects: dict[str, bytes] = {}
        self.attempts = []

    def describe(self):
        return {"backend": self.name, "durable": False,
                "note": "process memory; nothing survives this process"}

    def put(self, key: str, data: bytes, *, immutable: bool = True) -> dict:
        self.attempts.append(("put", key))
        existing = self.objects.get(key)
        if existing is not None:
            if immutable and existing != data:
                raise CustodyError(f"refusing to overwrite immutable object {key}")
            return {"key": key, "sha256": sha256_hex(data), "written": False}
        self.objects[key] = bytes(data)
        return {"key": key, "sha256": sha256_hex(data), "written": True}

    def get(self, key: str) -> bytes:
        self.attempts.append(("get", key))
        if key not in self.objects:
            raise FileNotFoundError(key)
        return self.objects[key]

    def exists(self, key: str) -> bool:
        return key in self.objects

    def list(self, prefix: str = "") -> list[str]:
        return sorted(k for k in self.objects if k.startswith(prefix))

    def delete(self, key: str) -> bool:
        return self.objects.pop(key, None) is not None


class LocalDirectoryBackend:
    """A directory on a real volume. Writes are create-only, never overwrite."""

    name = "local_directory"

    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def describe(self):
        return {"backend": self.name, "root": str(self.root), "durable": True,
                "note": "durable only for as long as this volume exists"}

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if not str(path).startswith(str(self.root.resolve())):
            raise CustodyError(f"object key escapes the storage root: {key!r}")
        return path

    def put(self, key: str, data: bytes, *, immutable: bool = True) -> dict:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            if immutable and path.read_bytes() != data:
                raise CustodyError(f"refusing to overwrite immutable object {key}")
            return {"key": key, "sha256": sha256_hex(data), "written": False}
        tmp = path.with_name(path.name + ".part")
        with open(tmp, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
        return {"key": key, "sha256": sha256_hex(data), "written": True}

    def get(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def exists(self, key: str) -> bool:
        return self._path(key).exists()

    def list(self, prefix: str = "") -> list[str]:
        base = self._path(prefix) if prefix else self.root
        if base.is_file():
            return [prefix]
        return sorted(p.relative_to(self.root).as_posix() for p in base.rglob("*") if p.is_file())

    def delete(self, key: str) -> bool:
        path = self._path(key)
        if not path.exists():
            return False
        path.unlink()
        parent = path.parent
        if parent != self.root and not any(parent.iterdir()):
            parent.rmdir()
        return True


class HTTPSObjectBackend:
    """Immutable objects over HTTP, using URLs the caller authorises.

    This class never holds a credential: it is given a URL for a key by its
    caller, who decides how that URL is signed (pre-signed object URL, a scoped
    token gateway, or a founder-controlled endpoint). That keeps key material out
    of the repository and out of ordinary evidence exports.
    """

    name = "https"

    def __init__(self, *, write_url, read_url, timeout: int = 30):
        self.write_url = write_url
        self.read_url = read_url
        self.timeout = timeout

    def describe(self):
        return {"backend": self.name, "durable": True, "credentials_held": False,
                "note": "URLs are supplied by the caller; this object holds no secret"}

    def put(self, key: str, data: bytes, *, immutable: bool = True) -> dict:
        import urllib.error
        import urllib.request
        request = urllib.request.Request(self.write_url(key), data=data, method="PUT",
                                         headers={"Content-Type": "application/octet-stream",
                                                  "X-EstCheck-Immutable": "1" if immutable else "0",
                                                  "User-Agent": "estcheck-custody/1"})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                status = response.status
        except urllib.error.HTTPError as exc:
            raise CustodyError(f"object store refused {key}: HTTP {exc.code}") from exc
        except OSError as exc:
            raise CustodyError(f"object store unreachable for {key}: {type(exc).__name__}") from exc
        if status not in (200, 201, 204):
            raise CustodyError(f"object store returned HTTP {status} for {key}")
        return {"key": key, "sha256": sha256_hex(data), "written": status in (200, 201, 204)}

    def get(self, key: str) -> bytes:
        import urllib.error
        import urllib.request
        try:
            with urllib.request.urlopen(self.read_url(key), timeout=self.timeout) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise FileNotFoundError(key) from exc
            raise CustodyError(f"object store returned HTTP {exc.code} for {key}") from exc
        except OSError as exc:
            raise CustodyError(f"object store unreachable for {key}: {type(exc).__name__}") from exc

    def exists(self, key: str) -> bool:
        try:
            self.get(key)
            return True
        except FileNotFoundError:
            return False

    def list(self, prefix: str = "") -> list[str]:
        raise CustodyError("this backend cannot enumerate; supply a manifest reference instead")

    def delete(self, key: str) -> bool:
        raise CustodyError("deletion is not implemented for immutable object storage")


def encryption_key(explicit: str | None = None) -> bytes | None:
    raw = explicit or os.environ.get(ENCRYPTION_KEY_ENV)
    if not raw:
        return None
    try:
        key = bytes.fromhex(raw)
    except ValueError as exc:
        raise CustodyError("backup key must be hex-encoded") from exc
    if len(key) != 32:
        raise CustodyError("backup key must be 32 bytes (64 hex characters)")
    return key


def _encrypt(data: bytes, key: bytes) -> tuple[bytes, dict]:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    nonce = secrets.token_bytes(12)
    sealed = AESGCM(key).encrypt(nonce, data, None)
    return sealed, {"algorithm": "AES-256-GCM", "nonce": nonce.hex()}


def _decrypt(data: bytes, key: bytes, meta: dict) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    return AESGCM(key).decrypt(bytes.fromhex(meta["nonce"]), data, None)


def _object_name(name: str, encrypted: bool) -> str:
    return name + ".enc" if encrypted else name


def write_set(ledger: Ledger, backend, *, set_id: str | None = None, encrypt_with=None,
              notes: str | None = None, retain: int | None = None) -> dict:
    """Write one immutable backup set and return its verified manifest.

    The manifest is written last and lists every object with its digest, so a
    partially written set is detectable instead of looking complete.
    """
    key = encryption_key(encrypt_with)
    set_id = set_id or time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + "-" + secrets.token_hex(3)
    prefix = f"sets/{set_id}"
    if backend.exists(f"{prefix}/{MANIFEST_NAME}"):
        raise CustodyError(
            f"set {set_id} already exists; a backup set is immutable. Use a new set_id rather than"
            " rewriting one that may already be referenced by a commitment or a restore record.")
    staging = files_for_ledger(ledger)
    objects = []
    for name, data in staging.items():
        sealed, meta = (_encrypt(data, key) if key else (data, None))
        stored = _object_name(name, key is not None)
        result = backend.put(f"{prefix}/{stored}", sealed, immutable=True)
        entry = {"name": name, "stored_as": stored, "sha256": sha256_hex(data),
                 "size": len(data), "written": result.get("written", False)}
        if meta:
            entry["encryption"] = {**meta, "version": 1}
            entry["ciphertext_sha256"] = sha256_hex(sealed)
            entry["ciphertext_size"] = len(sealed)
        objects.append(entry)
    body = {
        "format": SET_FORMAT,
        "format_version": SET_VERSION,
        "set_id": set_id,
        "written_at": utcnow(),
        "written_epoch": time.time(),
        "ledger_id": ledger.ledger_id(),
        "chain_head": ledger.chain_head(),
        "head_hash": (ledger.last_record() or {}).get("record_hash", "0" * 64),
        "schema_version": ledger.backup_state()["schema_version"],
        "objects": objects,
        "required": list(REQUIRED_OBJECTS),
        "encrypted": key is not None,
        "contains_private_key": False,
        "notes": notes,
        "backend": backend.describe(),
        "establishes": [
            "these exact object bytes were written to this backend at this time",
            "the ledger in this set had this chain head when it was written",
        ],
        "does_not_establish": [
            "that the backend persists them; only an authorised second location does that",
            "that the observations inside are factually accurate",
        ],
    }
    body["manifest_hash"] = sha256_hex(canonical_json(body))
    if ledger.keys.available and ledger.keys._signing_capable():
        body["signature_version"] = trust.SIGNATURE_V2
        body["key_id"] = ledger.keys.key_id()
        body["signature"] = ledger.keys.sign(
            trust.signing_digest(trust.ARTIFACT_CUSTODY_MANIFEST, trust.SIGNATURE_V2,
                                 body["manifest_hash"]))
    else:
        body["signature_version"] = None
        body["key_id"] = ""
        body["signature"] = ""
    backend.put(f"{prefix}/{MANIFEST_NAME}", json.dumps(body, indent=1).encode(), immutable=True)
    result = {"set_id": set_id, "manifest_hash": body["manifest_hash"],
              "objects": len(objects), "encrypted": body["encrypted"],
              "backend": backend.name, "prefix": prefix,
              "chain_head": body["chain_head"], "head_hash": body["head_hash"],
              "signed": bool(body["signature"])}
    if retain:
        result["retention"] = prune(backend, keep=retain, dry_run=True)
    return result


def files_for_ledger(ledger: Ledger) -> dict:
    """The objects a complete, verifiable set needs and no more."""
    snapshot = Path(ledger.db_path).with_name(ledger.db_path.name + ".custody-tmp")
    dest = sqlite3.connect(str(snapshot))
    try:
        with dest:
            ledger.conn.backup(dest)
    finally:
        dest.close()
    data = snapshot.read_bytes()
    snapshot.unlink(missing_ok=True)
    keyring = ledger.public_keyring_document()
    if any("PRIVATE KEY" in pem for pem in keyring["public_keys"].values()):
        raise CustodyError("refusing to store private key material in a custody set")
    return {DATABASE_NAME: data,
            KEYRING_NAME: canonical_json(keyring).encode()}


def read_manifest(backend, set_id: str) -> dict:
    try:
        raw = backend.get(f"sets/{set_id}/{MANIFEST_NAME}")
    except FileNotFoundError as exc:
        raise CustodyError(f"no manifest for set {set_id}") from exc
    try:
        manifest = json.loads(raw)
    except ValueError as exc:
        raise CustodyError(f"manifest for set {set_id} is not valid JSON") from exc
    if manifest.get("format") != SET_FORMAT:
        raise CustodyError(f"set {set_id} is not an EstCheck custody set")
    return manifest


def verify_set(backend, set_id: str, *, public_key_pem: str | None = None,
               encryption=None) -> dict:
    """Report completeness, integrity and authorship of a stored set."""
    manifest = read_manifest(backend, set_id)
    body = {k: v for k, v in manifest.items()
            if k not in ("manifest_hash", "signature", "key_id", "signature_version")}
    properties = {
        "manifest_hash_valid": sha256_hex(canonical_json(body)) == manifest.get("manifest_hash"),
        "complete": True,
        "objects_intact": True,
        "signature_valid": None,
        "encryption_consistent": True,
    }
    missing, altered, undecryptable = [], [], []
    key = encryption_key(encryption) if manifest.get("encrypted") else None
    if manifest.get("encrypted") and key is None:
        return {"ok": False, "status": "encryption_key_missing", "set_id": set_id,
                "properties": properties,
                "reason": "this set is encrypted; supply the backup key to verify it"}
    for entry in manifest.get("objects", []):
        stored = entry["stored_as"]
        if not backend.exists(f"sets/{set_id}/{stored}"):
            missing.append(entry["name"])
            continue
        data = backend.get(f"sets/{set_id}/{stored}")
        if entry.get("encryption"):
            try:
                data = _decrypt(data, key, entry["encryption"])
            except Exception:
                undecryptable.append(entry["name"])
                continue
        if sha256_hex(data) != entry["sha256"]:
            altered.append(entry["name"])
    for required in manifest.get("required", REQUIRED_OBJECTS):
        if required not in {entry["name"] for entry in manifest.get("objects", [])}:
            missing.append(required)
    properties["complete"] = not missing
    properties["objects_intact"] = not altered and not undecryptable
    if manifest.get("encrypted") != (key is not None):
        properties["encryption_consistent"] = False
    if public_key_pem and manifest.get("signature"):
        from cryptography.hazmat.primitives import serialization
        public = serialization.load_pem_public_key(public_key_pem.encode())
        properties["signature_valid"] = trust.verify_artifact(
            public, trust.ARTIFACT_CUSTODY_MANIFEST, manifest["manifest_hash"],
            manifest["signature"], int(manifest.get("signature_version") or 1))
    ok = (properties["manifest_hash_valid"] and properties["complete"]
          and properties["objects_intact"] and properties["encryption_consistent"]
          and properties["signature_valid"] is not False)
    return {"ok": ok, "set_id": set_id, "properties": properties,
            "missing": missing, "altered": altered, "undecryptable": undecryptable,
            "chain_head": manifest.get("chain_head"), "head_hash": manifest.get("head_hash"),
            "written_at": manifest.get("written_at"),
            "signed": bool(manifest.get("signature")),
            "status": "ok" if ok else "verification_failed",
            "reason": None if ok else "the stored set does not satisfy its own manifest"}


def restore_set(backend, set_id: str, dest_home, *, encryption=None,
                public_key_pem: str | None = None, allow_rollback: bool = False) -> dict:
    """Restore a set into an isolated home, verify-only, and measure what came back.

    Nothing is written into the destination until the set has been verified, and
    the restored ledger is left unable to sign: recovery restores the ability to
    check history, not the authority to extend it.
    """
    verification = verify_set(backend, set_id, public_key_pem=public_key_pem,
                              encryption=encryption)
    if not verification["ok"]:
        return {"ok": False, "restored": False, "verification": verification,
                "reason": "refusing to restore a set that does not verify"}
    manifest = read_manifest(backend, set_id)
    dest = Path(dest_home)
    (dest / "backups").mkdir(parents=True, exist_ok=True)
    key = encryption_key(encryption) if manifest.get("encrypted") else None
    written = {}
    for entry in manifest["objects"]:
        data = backend.get(f"sets/{set_id}/{entry['stored_as']}")
        if entry.get("encryption"):
            data = _decrypt(data, key, entry["encryption"])
        if sha256_hex(data) != entry["sha256"]:
            return {"ok": False, "restored": False,
                    "reason": f"object {entry['name']} changed between verification and restore"}
        written[entry["name"]] = data
    db_path = dest / "backups" / DATABASE_NAME
    db_path.write_bytes(written[DATABASE_NAME])
    keys_path = dest / "backups" / KEYRING_NAME
    keys_path.write_bytes(written[KEYRING_NAME])
    previous = config.DEFAULT_HOME
    try:
        config.DEFAULT_HOME = dest
        ledger = Ledger(db_path=dest / "ledger.db", keys_dir=dest / "keys")
    finally:
        config.DEFAULT_HOME = previous
    try:
        result = ledger.restore(db_path, allow_rollback=allow_rollback)
        restored = {k: v for k, v in result.items() if k != "inspection"}
        verification_after = ledger.verify_chain()
        counts = table_counts(ledger)
        ok = bool(result.get("ok")) and bool(verification_after.get("ok"))
        return {"ok": ok, "restored": True, "set_id": set_id,
                "ledger_id": verification_after.get("ledger_id"),
                "chain_head": verification_after.get("checked"),
                "head_hash": verification_after.get("head_hash"),
                "signatures_ok": verification_after.get("signatures_ok"),
                "signatures_bad": verification_after.get("signatures_bad"),
                "unsigned_records": verification_after.get("unsigned_records"),
                "signing_capable": ledger.keys._signing_capable(),
                "matches_manifest_head": verification_after.get("head_hash") == manifest.get("head_hash"),
                "counts": counts, "home": str(dest),
                "reason": None if ok else (result.get("reason") or "restored ledger does not verify")}
    finally:
        ledger.close()


def table_counts(ledger: Ledger) -> dict:
    tables = ("observations", "content_objects", "commercial_assertions", "commercial_changes",
              "collection_runs", "retrieval_attempts", "entities", "attestations",
              "commercial_outcomes", "monitors", "monitor_events", "anchors",
              "anchor_timestamps", "corrections", "receipts")
    present = {row[0] for row in ledger.conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    return {t: (ledger.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                if t in present else None) for t in tables}


def list_sets(backend) -> list[dict]:
    keys = backend.list("sets")
    set_ids = sorted({k.split("/")[1] for k in keys if k.count("/") >= 1 and k.split("/")[1]})
    sets = []
    for set_id in set_ids:
        try:
            manifest = read_manifest(backend, set_id)
        except CustodyError:
            sets.append({"set_id": set_id, "manifest": "missing_or_unreadable"})
            continue
        sets.append({"set_id": set_id, "written_at": manifest.get("written_at"),
                     "written_epoch": manifest.get("written_epoch"),
                     "chain_head": manifest.get("chain_head"),
                     "objects": len(manifest.get("objects", [])),
                     "encrypted": manifest.get("encrypted"),
                     "signed": bool(manifest.get("signature"))})
    return sets


def prune(backend, *, keep: int = DEFAULT_RETAIN, dry_run: bool = True) -> dict:
    """Apply retention. The newest set is never deleted, and dry run is the default."""
    sets = [s for s in list_sets(backend) if s.get("written_at")]
    # Two sets written in the same second must still have a defined order, or
    # "keep the newest" could delete the newest.
    sets.sort(key=lambda s: (s.get("written_epoch") or 0.0, s["written_at"], s["set_id"]))
    doomed = sets[:-keep] if keep > 0 else sets[:-1]
    removed = []
    if not dry_run:
        for item in doomed:
            for key in backend.list(f"sets/{item['set_id']}"):
                backend.delete(key)
            removed.append(item["set_id"])
    return {"keep": keep, "total_sets": len(sets), "dry_run": dry_run,
            "would_remove": [s["set_id"] for s in doomed], "removed": removed,
            "note": "retention never deletes the newest set"}


COVERAGE_GAP_HOURS = 6.0
INDEPENDENT_INTERVALS_SHARE = 0.5
HEADS_DIR = Path(__file__).resolve().parent.parent / "docs" / "anchors" / "heads"


def _instant(value) -> float | None:
    if not value:
        return None
    text = str(value).replace("Z", "+00:00", 1)
    try:
        stamp = datetime.datetime.fromisoformat(text)
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=datetime.timezone.utc)
    return stamp.timestamp()


def _coverage(rows, gap_hours: float = COVERAGE_GAP_HOURS) -> dict:
    """The stretches actually covered, not the span between first and last reading.

    A corpus read for an hour, abandoned for a day and read again for an hour has a
    span of a day and a covered history of two hours. Reporting only the span would
    let a gap look like continuous observation, and the whole commercial value of
    the asset is that a condition was watched between two readings.
    """
    stamps = sorted({row["observed_at"] for row in rows if row["observed_at"]})
    if not stamps:
        return {"intervals": [], "gap_count": None, "covered_hours": None,
                "span_hours": None, "longest_gap_hours": None}
    intervals = [[stamps[0], stamps[0]]]
    gaps = []
    for stamp in stamps[1:]:
        earlier, later = _instant(intervals[-1][1]), _instant(stamp)
        if earlier is not None and later is not None and (later - earlier) / 3600.0 > gap_hours:
            gaps.append({"after": intervals[-1][1], "before": stamp,
                         "gap_hours": round((later - earlier) / 3600.0, 2)})
            intervals.append([stamp, stamp])
        else:
            intervals[-1][1] = stamp
    covered = 0.0
    for start, end in intervals:
        first, last = _instant(start), _instant(end)
        if first is not None and last is not None:
            covered += (last - first) / 3600.0
    span = None
    first, last = _instant(stamps[0]), _instant(stamps[-1])
    if first is not None and last is not None:
        span = round((last - first) / 3600.0, 2)
    return {
        "intervals": [{"from": start, "to": end} for start, end in intervals],
        "gap_count": len(gaps),
        "gaps": gaps,
        "covered_hours": round(covered, 2),
        "span_hours": span,
        "longest_gap_hours": max((gap["gap_hours"] for gap in gaps), default=0.0),
        "covered_share": (round(covered / span, 4) if span else None),
        "gap_threshold_hours": gap_hours,
        "interpretation": ("covered_hours is observation time; span_hours is elapsed time "
                           "between the first and last reading, gaps included"),
    }


def _table_names(conn) -> set:
    return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _scalar(conn, sql, args=()):
    try:
        value = conn.execute(sql, args).fetchone()[0]
    except sqlite3.DatabaseError:
        return None
    return None if value is None else int(value)


def _body_availability(conn, tables) -> dict:
    """How much retained evidence can actually be read by this build."""
    if "content_objects" not in tables:
        return {"content_objects": None, "readable_bodies": None,
                "reason": "this corpus has no content table"}
    representations = ("body_representations" in tables)
    return {
        "content_objects": _scalar(conn, "SELECT COUNT(*) FROM content_objects"),
        "bodies_present": _scalar(
            conn, "SELECT COUNT(*) FROM content_objects WHERE body IS NOT NULL AND body != ''"),
        "readable_bodies": _scalar(
            conn, "SELECT COUNT(*) FROM content_objects WHERE body_format IS NOT NULL"),
        "derived_representations": (_scalar(conn, "SELECT COUNT(*) FROM body_representations")
                                    if representations else 0),
        "truncated_at_retention": _scalar(
            conn, "SELECT COUNT(*) FROM content_objects WHERE body_truncated = 1"),
        "digest_only": _scalar(
            conn, "SELECT COUNT(*) FROM content_objects WHERE body IS NULL OR body = ''"),
    }


def _proposition_state(conn, tables) -> dict:
    """Stored interpretations, the current one per observation and predicate, and
    how many of those can be compared across readings at all.

    An unextractable condition is not an absent condition, so a corpus with few
    comparable propositions is reported as a coverage limitation rather than as a
    clean corpus that saw nothing.
    """
    if "commercial_propositions" not in tables:
        return {"stored": None, "current": None, "comparable": None,
                "reason": "this corpus has no proposition table"}
    from . import propositions as propositions_mod
    superseded = set()
    if "proposition_supersessions" in tables:
        superseded = {(row[0], row[1]) for row in conn.execute(
            "SELECT observation_id, extraction_version FROM proposition_supersessions")}
    rows = []
    for row in conn.execute("SELECT observation_id, predicate, object, extraction_method"
                            " FROM commercial_propositions"):
        try:
            extraction = json.loads(row["extraction_method"] or "{}")
        except ValueError:
            extraction = {}
        version = extraction.get("version") or 0
        if (row["observation_id"], version) in superseded:
            continue
        try:
            body = json.loads(row["object"] or "{}")
        except ValueError:
            body = {}
        rows.append({"observation_id": row["observation_id"], "predicate": row["predicate"],
                     "object": body if isinstance(body, dict) else {},
                     "extraction_method": extraction})
    current = propositions_mod.latest(rows)
    comparable = sum(1 for row in current
                     if propositions_mod._principal(row["predicate"], row["object"]) is not None)
    return {
        "stored": _scalar(conn, "SELECT COUNT(*) FROM commercial_propositions"),
        "readable": len(rows),
        "current": len(current),
        "comparable": comparable,
        "withdrawn": (len(rows) - len(current)) if rows else 0,
        "versions": sorted({(row["extraction_method"] or {}).get("version") or 0
                            for row in rows}),
    }


def _link_integrity(rows) -> dict:
    """Whether the stored records still link as one chain, read-only.

    This is link integrity, not authorship: recomputing each record hash and
    checking each signature is what `ledger.py verify` does, and claiming it here
    would be claiming a check that was not run.
    """
    broken = []
    previous = None
    for index, row in enumerate(rows):
        expected = previous["record_hash"] if previous is not None else "0" * 64
        if row["prev_hash"] != expected:
            broken.append({"index": index, "observed_at": row["observed_at"],
                           "expected_prev_hash": expected[:16],
                           "stored_prev_hash": (row["prev_hash"] or "")[:16]})
        previous = row
    return {"records": len(rows), "links_ok": not broken, "broken_links": broken,
            "head_hash": rows[-1]["record_hash"] if rows else None,
            "checked": "prev_hash linkage only; authorship is not rechecked here"}


def _published_commitments(ledger_id: str | None, heads_dir: Path = HEADS_DIR) -> dict:
    """Commitments published to this repository that name the same ledger identity.

    A commitment for a different ledger identity is not evidence about this corpus,
    so it is counted separately rather than matched by chain position.
    """
    empty = {"published": 0, "independently_timestamped": 0, "latest": None,
             "other_ledger_commitments_ignored": 0, "source": str(heads_dir)}
    if not heads_dir.exists():
        return {**empty, "source": None, "reason": "no published commitment directory"}
    matched, foreign = [], 0
    for path in sorted(heads_dir.glob("*.json")):
        if path.name.endswith(".rfc3161.json"):
            continue
        try:
            body = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        # A custody manifest and a cycle report both carry the ledger identity, and
        # counting them as commitments would inflate the number of externally
        # timestamped positions. Only the commitment format is a commitment.
        if not (body.get("format") == "estcheck-anchor-commitment"
                or ("statement_hash" in body and "chain_head" in body)):
            continue
        if ledger_id is None or body.get("ledger_id") != ledger_id:
            foreign += 1
            continue
        token = path.with_name(path.name + ".tsr")
        evidence = path.with_name(path.name + ".rfc3161.json")
        gen_time = None
        if evidence.exists():
            try:
                gen_time = json.loads(evidence.read_text()).get("gen_time")
            except ValueError:
                gen_time = None
        matched.append({"id": path.stem, "chain_head": body.get("chain_head"),
                        "head_hash": body.get("head_hash"),
                        "anchored_at": body.get("anchored_at"),
                        "token_present": token.exists(),
                        "independently_timestamped": bool(token.exists() and gen_time),
                        "gen_time": gen_time})
    matched.sort(key=lambda item: (item.get("chain_head") or 0, item.get("anchored_at") or ""))
    return {
        "published": len(matched),
        "independently_timestamped": sum(1 for item in matched if item["independently_timestamped"]),
        "latest": matched[-1] if matched else None,
        "other_ledger_commitments_ignored": foreign,
        "source": str(heads_dir),
    }


def _integrity_limitations(entry, bodies, proposition_state, links) -> list[str]:
    limitations = []
    if not entry["schema"]["compatible"]:
        limitations.append("schema drift: this build cannot read every table in the corpus")
    if links.get("broken_links"):
        limitations.append(
            f"{len(links['broken_links'])} record link(s) do not join; the corpus is not one "
            "intact chain as stored")
    unsigned = entry.get("observations", 0) - entry.get("signatures_present", 0)
    if unsigned:
        limitations.append(f"{unsigned} observation(s) carry no signature")
    if bodies.get("digest_only"):
        limitations.append(f"{bodies['digest_only']} retained reading(s) are digest-only and "
                           "cannot be read as evidence")
    if bodies.get("truncated_at_retention"):
        limitations.append(f"{bodies['truncated_at_retention']} retained reading(s) were "
                           "truncated at retention; their tail is not evidence anyone holds")
    if proposition_state.get("current") and not proposition_state.get("comparable"):
        limitations.append("no current proposition carries a comparable value; historical "
                           "comparison is not possible from this corpus alone")
    if not entry.get("commitments", {}).get("published"):
        limitations.append("no published commitment names this ledger identity, so nothing "
                           "outside this host attests to its head")
    return limitations


def inventory(paths, *, public_key_pem: str | None = None, heads_dir=None) -> dict:
    """Describe each corpus found on disk without assuming they are one corpus.

    Counts are never summed. Two corpora with the same source surfaces are not
    independent evidence, and only overlapping record hashes can show whether
    they are the same observations.

    A field this build cannot establish is reported as null with a reason, never as
    zero: an unreadable corpus and an empty one are different facts.
    """
    from cryptography.hazmat.primitives import serialization
    public = serialization.load_pem_public_key(public_key_pem.encode()) if public_key_pem else None
    corpora = []
    hashes: dict[str, list[str]] = {}
    for raw in paths:
        path = Path(raw)
        entry = {"path": str(path), "present": path.exists(),
                 "storage_location": "filesystem_path"}
        if not path.exists():
            entry.update({"status": "absent", "accessibility": "not_accessible",
                          "observations": None,
                          "reason": "no file at this path in this environment"})
            corpora.append(entry)
            continue
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            drift = schema_drift(conn)
            tables = {row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            entry["schema"] = {"compatible": not drift,
                               "drift": [{"table": d["table"], "missing": d["missing"]}
                                         for d in drift]}
            if "observations" not in tables or drift:
                entry.update({"status": "unreadable_by_this_build",
                              "accessibility": "present_but_unreadable",
                              "observations": None,
                              "known_tables": sorted(tables)})
                corpora.append(entry)
                continue
            rows = conn.execute(
                "SELECT record_hash, prev_hash, domain, source, observed_at, key_id,"
                " signature FROM observations ORDER BY rowid ASC").fetchall()
            first = rows[0] if rows else None
            ledger_id = ledger_identity(first["record_hash"] if first else "0" * 64)
            signed = sum(1 for r in rows if r["signature"])
            entry.update({
                "status": "readable",
                "accessibility": "read_only",
                "observations": len(rows),
                "unique_observations": len({r["record_hash"] for r in rows}),
                "ledger_id": ledger_id,
                "head_hash": rows[-1]["record_hash"] if rows else "0" * 64,
                "chain_head": len(rows),
                "first_observed_at": rows[0]["observed_at"] if rows else None,
                "last_observed_at": rows[-1]["observed_at"] if rows else None,
                "distinct_entities": len({r["domain"] for r in rows}),
                "distinct_sources": len({r["source"] for r in rows}),
                "key_ids": sorted({r["key_id"] for r in rows if r["key_id"]}),
                "signatures_present": signed,
                "signing_state": ("unsigned" if not signed else
                                  "signed" if signed == len(rows) else "partially_signed"),
            })
            entry["coverage"] = _coverage(rows)
            entry["bodies"] = _body_availability(conn, tables)
            entry["propositions"] = _proposition_state(conn, tables)
            entry["link_integrity"] = _link_integrity(rows)
            entry["commitments"] = _published_commitments(
                ledger_id, Path(heads_dir) if heads_dir else HEADS_DIR)
            published = entry["commitments"].get("latest") or {}
            entry["recovery"] = {
                "head_matches_published_commitment": bool(
                    published and published.get("head_hash") == entry["head_hash"]),
                "newest_published_chain_head": published.get("chain_head"),
                "verified_restore": None,
                "reason": ("a matching commitment shows the stored head was published; whether "
                           "this file was restored from a set and re-verified is a separate "
                           "claim, made by `custody restore` and not inferred here"),
            }
            if public is not None:
                entry["signatures_verified"] = sum(
                    1 for r in rows
                    if trust.verify_artifact(public, trust.ARTIFACT_OBSERVATION,
                                             r["record_hash"], r["signature"] or "",
                                             trust.SIGNATURE_V2))
            entry["integrity_limitations"] = _integrity_limitations(
                entry, entry["bodies"], entry["propositions"], entry["link_integrity"])
            for row in rows:
                hashes.setdefault(row["record_hash"], []).append(str(path))
        except sqlite3.DatabaseError as exc:
            entry.update({"status": "unreadable", "accessibility": "present_but_unreadable",
                          "reason": f"{type(exc).__name__}"})
        finally:
            conn.close()
        corpora.append(entry)
    readable = [c for c in corpora if c.get("status") == "readable"]
    shared = [h for h, where in hashes.items() if len(set(where)) > 1]
    raw_total = sum(c.get("observations") or 0 for c in readable)
    return {
        "format": "estcheck-corpus-inventory",
        "format_version": 2,
        "generated_at": utcnow(),
        "corpora": corpora,
        "readable_corpora": len(readable),
        "inaccessible_corpora": len(corpora) - len(readable),
        "shared_records": len(shared),
        "relationship": ("one shared lineage" if len({c["ledger_id"] for c in readable}) == 1
                         else "distinct ledger identities; counts are not additive"),
        "distinct_ledger_ids": sorted({c["ledger_id"] for c in readable}),
        "counts_are_not_summed": True,
        "federated_counts": {
            "raw_observations": raw_total,
            "unique_observations": len(hashes),
            "records_appearing_in_more_than_one_corpus": len(shared),
            "propositions_current": sum((c.get("propositions") or {}).get("current") or 0
                                        for c in readable),
            "propositions_comparable": sum((c.get("propositions") or {}).get("comparable") or 0
                                           for c in readable),
            "readable_retained_bodies": sum((c.get("bodies") or {}).get("readable_bodies") or 0
                                           for c in readable),
            "published_commitments": sum((c.get("commitments") or {}).get("published") or 0
                                        for c in readable),
            "independently_timestamped_commitments": sum(
                (c.get("commitments") or {}).get("independently_timestamped") or 0
                for c in readable),
            "note": ("raw_observations counts every reading including repeats; "
                     "unique_observations counts distinct record hashes. They are different "
                     "facts and only the second is evidence of distinct events."),
        },
        "aggregate_depth_is_not_coverage": True,
        "coverage_note": ("per-corpus coverage intervals are reported with their gaps; no total "
                          "hours are summed here, because two corpora read on different days "
                          "do not add up to continuous observation of either"),
        "note": ("Two corpora are independent evidence only if their records differ and their"
                 " sources differ; overlapping record hashes mean the same observation appears twice."),
    }
