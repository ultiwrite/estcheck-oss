import hashlib
import json
import os
import sqlite3
import threading
import time
import uuid
from typing import Optional
from pathlib import Path

from . import config, trust
from .trust import SIGNATURE_V1, SIGNATURE_V2, sign_artifact, signing_digest, verify_artifact

SCHEMA_VERSION = 2
LEDGER_FORMAT_VERSION = 2

HISTORY_AS_OBSERVED = "as_observed"
HISTORY_RETROSPECTIVE = "retrospective"
HISTORY_MODES = (HISTORY_AS_OBSERVED, HISTORY_RETROSPECTIVE)

CANONICAL_SURFACES = frozenset({"homepage", "terms", "refund", "cancellation", "privacy",
                                "pricing", "service", "api_docs", "security"})


def _hours_between(first: Optional[str], last: Optional[str]) -> float:
    """Elapsed observed history, or 0.0 when there is nothing to measure."""
    if not first or not last:
        return 0.0
    try:
        began = time.strptime(first, "%Y-%m-%dT%H:%M:%SZ")
        ended = time.strptime(last, "%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError):
        return 0.0
    return round((time.mktime(ended) - time.mktime(began)) / 3600.0, 3)


def ledger_identity(genesis_hash: str) -> str:
    """Stable identity for a ledger lineage, derived from its genesis record."""
    return trust.sha256_hex("estcheck:ledger:v1:" + (genesis_hash or "0" * 64))


class SchemaIncompatible(RuntimeError):
    """A stored ledger has a table this build cannot read or migrate.

    Opening such a file used to fail inside `executescript` with a bare
    `no such column`, after some tables had already been created. The failure
    is real either way: an earlier lineage of this project wrote a different
    `attestations` table. Refusing loudly, before writing anything, keeps the
    operator's file intact and tells them what happened. This build never drops
    or rewrites a table it does not understand.
    """

    def __init__(self, problems: list[dict], db_path=None):
        self.problems = problems
        self.db_path = str(db_path) if db_path else None
        detail = "; ".join(
            f"{problem['table']} is missing {', '.join(problem['missing'])}"
            for problem in problems)
        super().__init__(
            (f"ledger schema is incompatible with this build ({detail}). "
             f"The file was not modified. Export or restore it with the build that wrote it, "
             f"or start a new ledger, then re-run. Inspect with: python3 ledger.py schema-check"))


def _declared_tables(schema: str) -> dict[str, list[str]]:
    """Table name to declared column names, read from the schema this file owns."""
    tables: dict[str, list[str]] = {}
    current = None
    for raw in schema.splitlines():
        line = raw.strip()
        if line.upper().startswith("CREATE TABLE IF NOT EXISTS"):
            current = line.split()[5].strip("(")
            tables[current] = []
            continue
        if current is None:
            continue
        if line.startswith(")"):
            current = None
            continue
        if line.upper().startswith(("PRIMARY KEY", "UNIQUE", "FOREIGN KEY", "CHECK", "CONSTRAINT")):
            continue
        name = line.split("(")[0].split()[0] if line.split() else ""
        if name:
            tables[current].append(name.strip('"`'))
    return tables


def schema_drift(conn: sqlite3.Connection) -> list[dict]:
    """Tables that exist but lack columns this build requires.

    Columns `_migrate` can add are not drift: they are the migration itself.
    """
    present = {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    migratable = {(table, column) for table, column, _ in Ledger.MIGRATIONS}
    declared = _declared_tables(SCHEMA)
    problems = []
    for table, columns in declared.items():
        if table not in present:
            continue
        existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        missing = [column for column in columns if column not in existing] if existing else columns
        missing = [column for column in missing if (table, column) not in migratable]
        if missing:
            problems.append({"table": table, "missing": missing,
                             "present": sorted(existing)})
    return problems

try:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import (
        Ed25519PrivateKey,
        Ed25519PublicKey,
    )
    _CRYPTO = True
except Exception:
    _CRYPTO = False


def canonical_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _no_duplicate_keys(pairs):
    seen = set()
    for k, _ in pairs:
        if k in seen:
            raise ValueError(f"duplicate JSON key in security-sensitive payload: {k!r}")
        seen.add(k)
    return dict(pairs)


def strict_loads(text: str):
    return json.loads(text, object_pairs_hook=_no_duplicate_keys)


def sha256_hex(data: str) -> str:
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


OBSERVATION_COLUMNS = (
    "id, observed_at, domain, source, fetch_method, http_status, payload,"
    " evidence_quality, provenance_class, negative_evidence, schema_version,"
    " prev_hash, record_hash, signature, key_id, signature_scheme"
)


UNHASHED_RECORD_FIELDS = ("record_hash", "signature", "key_id", "signature_scheme")


def observation_hash(record: dict) -> str:
    """Hash of the record body.

    The signature fields are excluded because they are derived from this hash.
    `signature_scheme` is also excluded: it selects the verification rule, so
    tampering with it can only cause verification to fail, never succeed.
    """
    fields = {key: value for key, value in record.items() if key not in UNHASHED_RECORD_FIELDS}
    return sha256_hex(record["prev_hash"] + canonical_json(fields))


def anchor_claims(row: dict) -> dict:
    """The anchor fields a verifier may rely on, taken from the signed statement.

    For version 2 every returned value comes from the statement that was signed.
    The database columns are only a cache; if they disagree with the statement the
    anchor is reported as tampered rather than trusted. Version 1 signed the head
    hash alone, so its other fields are returned with `authenticated: False`.
    """
    version = int(row.get("format_version") or 1)
    if version >= 2 and row.get("statement"):
        try:
            statement = json.loads(row["statement"])
        except (TypeError, ValueError):
            return {"authenticated": False, "reason": "anchor statement is not valid JSON"}
        return {
            "authenticated": True,
            "format_version": int(statement.get("format_version") or 2),
            "ledger_id": statement.get("ledger_id"),
            "chain_head": int(statement.get("chain_head")),
            "head_hash": statement.get("head_hash"),
            "anchored_at": statement.get("anchored_at"),
            "previous_anchor_hash": statement.get("previous_anchor_hash"),
        }
    return {"authenticated": False, "format_version": version,
            "chain_head": int(row.get("chain_head") or 0), "head_hash": row.get("head_hash"),
            "anchored_at": row.get("anchored_at"), "ledger_id": None,
            "previous_anchor_hash": None,
            "reason": "version 1 anchor authenticates only the head hash"}


def anchor_statement(row: dict) -> str:
    """The exact digest an anchor signature covers.

    Version 2 signs a versioned statement, so chain position and anchor time are
    authenticated. Version 1 signed the head hash alone; its other fields are
    reported as unauthenticated metadata rather than silently trusted.
    """
    if int(row.get("format_version") or 1) >= 2 and row.get("statement"):
        return trust.sha256_hex(row["statement"])
    return row["head_hash"]


def _max_logged_anchor_head():
    path = config.home() / config.ANCHORS_LOG
    if not path.exists():
        return None
    highest = None
    for line in path.read_text().splitlines():
        try:
            record = json.loads(line)
            count = int(record["chain_head"])
        except (ValueError, KeyError, TypeError):
            continue
        if highest is None or count > highest["chain_head"]:
            highest = {"chain_head": count, "head_hash": record.get("head_hash")}
    return highest


def utcnow() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


class SigningKeys:
    def __init__(self, keys_dir: Path):
        self.keys_dir = Path(keys_dir)
        self.keys_dir.mkdir(parents=True, exist_ok=True)
        self._priv = None
        self._pub = None

    @property
    def available(self) -> bool:
        return _CRYPTO

    def _paths(self):
        return self.keys_dir / "collector_ed25519.pem", self.keys_dir / "collector_ed25519.pub.pem"

    def _signing_capable(self) -> bool:
        """Whether this process can sign. Absent keys are a custody state, not a licence to skip signing."""
        if self._priv is not None:
            return True
        priv_path, pub_path = self._paths()
        if priv_path.exists():
            return True
        return not pub_path.exists()

    def custody_state(self) -> str:
        """Whether this environment may extend history, may only verify it, or holds nothing.

        A restored snapshot holds a public key and no private key: it must report
        `verify_only` rather than claiming it can sign, and an empty environment with
        no key material at all reports `absent` rather than either.
        """
        priv_path, pub_path = self._paths()
        if priv_path.exists() or self._priv is not None:
            return "signing"
        archived = list((self.keys_dir / "archive").glob("*.pub.pem")) \
            if (self.keys_dir / "archive").exists() else []
        if pub_path.exists() or archived:
            return "verify_only"
        return "absent"

    def _archive_dir(self):
        d = self.keys_dir / "archive"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def rotate(self) -> dict:
        if not _CRYPTO:
            raise RuntimeError("cryptography package unavailable; rotation impossible")
        priv_path, pub_path = self._paths()
        if not priv_path.exists():
            raise RuntimeError("no active private key to rotate from")
        old_pub = serialization.load_pem_public_key(pub_path.read_bytes())
        old_pem = old_pub.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        old_id = sha256_hex(old_pem.decode())[:16]
        (self._archive_dir() / f"{old_id}.pub.pem").write_text(old_pem.decode())
        os.chmod(self._archive_dir() / f"{old_id}.pub.pem", 0o644)
        self._priv = Ed25519PrivateKey.generate()
        priv_path.write_bytes(
            self._priv.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
            )
        )
        os.chmod(priv_path, 0o600)
        self._pub = self._priv.public_key()
        pub_path.write_bytes(
            self._pub.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        )
        new_id = self.key_id()
        return {"retired_key_id": old_id, "active_key_id": new_id}

    def keyring(self) -> dict:
        """Public keys for verifying history. Reading a keyring never creates one.

        `ensure_keypair` is what mints an identity, and an environment holding no
        key material must be able to read a ledger without being handed one. This
        previously called `ensure_keypair()` first, so a report-only command and a
        pack build each generated a fresh signing key in a restored, verify-only
        home and then published that key as the corpus's active one.
        """
        pubs = {}
        if self._pub is None:
            priv_path, pub_path = self._paths()
            if priv_path.exists() or pub_path.exists():
                self.ensure_keypair()
        if self._pub is not None:
            pem = self._pub.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
            pubs[sha256_hex(pem.decode())[:16]] = self._pub
        for p in sorted(self._archive_dir().glob("*.pub.pem")):
            pub = serialization.load_pem_public_key(p.read_bytes())
            pem = pub.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
            pubs[sha256_hex(pem.decode())[:16]] = pub
        return pubs

    def ensure_keypair(self):
        if not _CRYPTO:
            return False
        priv_path, pub_path = self._paths()
        if priv_path.exists():
            try:
                self._priv = serialization.load_pem_private_key(priv_path.read_bytes(), password=None)
            except Exception as e:
                raise RuntimeError(f"collector private key exists but is unreadable: {e}")
            self._pub = self._priv.public_key()
        elif pub_path.exists():
            self._pub = serialization.load_pem_public_key(pub_path.read_bytes())
            self._priv = None
            return False
        else:
            lock_path = self.keys_dir / "collector_ed25519.lock"
            deadline = time.time() + 10.0
            fd = None
            while fd is None:
                try:
                    fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                except FileExistsError:
                    if time.time() > deadline:
                        raise RuntimeError("timed out waiting for the key generation lock")
                    time.sleep(0.05)
            try:
                if priv_path.exists():
                    self._priv = serialization.load_pem_private_key(
                        priv_path.read_bytes(), password=None)
                    self._pub = self._priv.public_key()
                elif pub_path.exists():
                    self._pub = serialization.load_pem_public_key(pub_path.read_bytes())
                    self._priv = None
                    return False
                else:
                    self._priv = Ed25519PrivateKey.generate()
                    self._pub = self._priv.public_key()
                    priv_tmp = priv_path.with_suffix(".tmp")
                    priv_tmp.write_bytes(self._priv.private_bytes(
                        serialization.Encoding.PEM,
                        serialization.PrivateFormat.PKCS8,
                        serialization.NoEncryption(),
                    ))
                    os.chmod(priv_tmp, 0o600)
                    os.replace(priv_tmp, priv_path)
                    pub_tmp = pub_path.with_suffix(".tmp")
                    pub_tmp.write_bytes(self._pub.public_bytes(
                        serialization.Encoding.PEM,
                        serialization.PublicFormat.SubjectPublicKeyInfo,
                    ))
                    os.chmod(pub_tmp, 0o644)
                    os.replace(pub_tmp, pub_path)
            finally:
                os.close(fd)
                try:
                    os.unlink(lock_path)
                except FileNotFoundError:
                    pass
        return True

    def existing_key_id(self) -> str:
        """The active key id, or empty when this environment holds no key.

        Reports and pack builds ask this instead of `key_id`, because minting an
        identity to answer "which key signs here?" invents the answer.
        """
        if self._pub is None:
            priv_path, pub_path = self._paths()
            if priv_path.exists() or pub_path.exists():
                self.ensure_keypair()
        if self._pub is None:
            return ""
        pem = self._pub.public_bytes(serialization.Encoding.PEM,
                                     serialization.PublicFormat.SubjectPublicKeyInfo)
        return sha256_hex(pem.decode())[:16]

    def key_id(self) -> str:
        if self._pub is None:
            self.ensure_keypair()
        if self._pub is None:
            return ""
        pem = self._pub.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        return sha256_hex(pem.decode())[:16]

    def public_key_pem(self) -> str:
        if self._pub is None:
            self.ensure_keypair()
        return self._pub.public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        ).decode()

    def sign(self, record_hash: str) -> str:
        if self._priv is None:
            self.ensure_keypair()
        if self._priv is None:
            return ""
        return self._priv.sign(bytes.fromhex(record_hash)).hex()

    def verify(self, record_hash: str, signature_hex: str) -> bool:
        if not signature_hex:
            return False
        if self._pub is None:
            self.ensure_keypair()
        return self.verify_with(self._pub, record_hash, signature_hex)

    @staticmethod
    def verify_with(pub, record_hash: str, signature_hex: str) -> bool:
        if pub is None or not signature_hex:
            return False
        try:
            pub.verify(bytes.fromhex(signature_hex), bytes.fromhex(record_hash))
            return True
        except Exception:
            return False

    def verify_external(self, public_key_pem: str, digest: str, signature_hex: str,
                        version: int = trust.CURRENT_SIGNATURE_VERSION,
                        artifact: str = trust.ARTIFACT_OBSERVATION) -> bool:
        """Verify an artifact digest under an externally supplied public key.

        The artifact type and signature version are explicit: a signature minted
        in one domain (or under one convention) must not verify here by accident.
        """
        try:
            pub = serialization.load_pem_public_key(public_key_pem.encode())
        except (ValueError, TypeError):
            return False
        return verify_artifact(pub, artifact, digest, signature_hex, version)


SCHEMA = """
CREATE TABLE IF NOT EXISTS observations (
    id TEXT PRIMARY KEY,
    observed_at TEXT NOT NULL,
    domain TEXT NOT NULL,
    source TEXT NOT NULL,
    fetch_method TEXT,
    http_status INTEGER,
    payload TEXT NOT NULL,
    evidence_quality TEXT NOT NULL,
    provenance_class TEXT NOT NULL,
    negative_evidence TEXT,
    schema_version INTEGER NOT NULL,
    prev_hash TEXT NOT NULL,
    record_hash TEXT NOT NULL,
    signature TEXT NOT NULL DEFAULT '',
    key_id TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_obs_domain ON observations(domain);
CREATE INDEX IF NOT EXISTS idx_obs_source ON observations(source);
CREATE TABLE IF NOT EXISTS churn_events (
    id TEXT PRIMARY KEY,
    domain TEXT NOT NULL,
    event_type TEXT NOT NULL,
    detected_at TEXT NOT NULL,
    from_observation TEXT NOT NULL,
    to_observation TEXT NOT NULL,
    detail TEXT NOT NULL,
    severity TEXT NOT NULL DEFAULT 'material'
);
CREATE INDEX IF NOT EXISTS idx_churn_domain ON churn_events(domain);
CREATE TABLE IF NOT EXISTS entities (
    id TEXT PRIMARY KEY,
    entity_type TEXT NOT NULL,
    canonical_name TEXT NOT NULL,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    resolution_version INTEGER NOT NULL DEFAULT 1,
    UNIQUE(entity_type, canonical_name)
);
CREATE TABLE IF NOT EXISTS relationships (
    id TEXT PRIMARY KEY,
    from_entity TEXT NOT NULL,
    to_entity TEXT NOT NULL,
    rel_type TEXT NOT NULL,
    supporting_observation_ids TEXT NOT NULL,
    resolution_version INTEGER NOT NULL DEFAULT 1,
    confidence TEXT NOT NULL,
    effective_date TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS anchors (
    id TEXT PRIMARY KEY,
    anchored_at TEXT NOT NULL,
    chain_head INTEGER NOT NULL,
    head_hash TEXT NOT NULL,
    signature TEXT NOT NULL DEFAULT '',
    key_id TEXT NOT NULL DEFAULT '',
    destinations TEXT NOT NULL,
    format_version INTEGER NOT NULL DEFAULT 1,
    statement TEXT,
    statement_hash TEXT,
    previous_anchor_hash TEXT
);
CREATE TABLE IF NOT EXISTS corrections (
    id TEXT PRIMARY KEY,
    submitted_at TEXT NOT NULL,
    domain TEXT NOT NULL,
    claimant TEXT NOT NULL,
    subject TEXT NOT NULL,
    detail TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    linked_observation TEXT
);
CREATE TABLE IF NOT EXISTS outcomes (
    id TEXT PRIMARY KEY,
    recorded_at TEXT NOT NULL,
    domain TEXT NOT NULL,
    observation_id TEXT,
    outcome_type TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS api_keys (
    key TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    created_at TEXT NOT NULL,
    rate_limit_per_minute INTEGER NOT NULL DEFAULT 60,
    active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS usage_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    logged_at TEXT NOT NULL,
    api_key TEXT,
    domain TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    status INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS assessments (
    id TEXT PRIMARY KEY,
    assessed_at TEXT NOT NULL,
    domain TEXT NOT NULL,
    verdict TEXT NOT NULL,
    payload TEXT NOT NULL,
    evidence_record_hashes TEXT NOT NULL,
    prev_assessment_hash TEXT NOT NULL DEFAULT '',
    record_hash TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_assess_domain ON assessments(domain, assessed_at);
CREATE TABLE IF NOT EXISTS source_health (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    probed_at TEXT NOT NULL,
    source TEXT NOT NULL,
    domain TEXT NOT NULL,
    ok INTEGER NOT NULL,
    http_status INTEGER,
    latency_ms REAL,
    error TEXT
);
CREATE INDEX IF NOT EXISTS idx_health_source ON source_health(source, probed_at);
CREATE TABLE IF NOT EXISTS investigations (
    id TEXT PRIMARY KEY,
    domain TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    budget_questions INTEGER NOT NULL,
    questions_raised INTEGER NOT NULL DEFAULT 0,
    requests_made INTEGER NOT NULL DEFAULT 0,
    outcome TEXT NOT NULL DEFAULT 'unresolved'
);
CREATE TABLE IF NOT EXISTS questions (
    id TEXT PRIMARY KEY,
    investigation_id TEXT NOT NULL,
    domain TEXT NOT NULL,
    question TEXT NOT NULL,
    state TEXT NOT NULL,
    raised_at TEXT NOT NULL,
    resolved_at TEXT,
    evidence_observation_ids TEXT NOT NULL DEFAULT '[]',
    explanation TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_q_inv ON questions(investigation_id);
CREATE TABLE IF NOT EXISTS receipts (
    id TEXT PRIMARY KEY,
    issued_at TEXT NOT NULL,
    domain TEXT NOT NULL,
    receipt_hash TEXT NOT NULL,
    signature TEXT NOT NULL DEFAULT '',
    key_id TEXT NOT NULL DEFAULT '',
    payload TEXT NOT NULL,
    signature_version INTEGER NOT NULL DEFAULT 1,
    receipt_type TEXT NOT NULL DEFAULT 'domain_evidence',
    head_hash TEXT
);
CREATE INDEX IF NOT EXISTS idx_receipts_domain ON receipts(domain, issued_at);
-- Legacy and operator-local receipts have no HTTP delivery scope.
CREATE TABLE IF NOT EXISTS receipt_delivery (
    receipt_id TEXT PRIMARY KEY REFERENCES receipts(id),
    key_fingerprint TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS receipt_requests (
    key_fingerprint TEXT NOT NULL,
    request_key_hash TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    receipt_id TEXT NOT NULL UNIQUE REFERENCES receipt_delivery(receipt_id),
    PRIMARY KEY (key_fingerprint, request_key_hash)
);
CREATE TABLE IF NOT EXISTS receipt_corrections (
    predecessor_id TEXT PRIMARY KEY NOT NULL REFERENCES receipt_delivery(receipt_id),
    successor_id TEXT NOT NULL UNIQUE REFERENCES receipt_delivery(receipt_id)
);
-- Delivery and retrieval are not part of any signed artifact. They are
-- operational facts about the issuer's own execution, recorded separately so
-- they can never be mistaken for observation or issuance evidence.
CREATE TABLE IF NOT EXISTS receipt_delivery_events (
    id TEXT PRIMARY KEY,
    receipt_id TEXT NOT NULL REFERENCES receipts(id),
    event_type TEXT NOT NULL,
    event_at TEXT NOT NULL,
    channel TEXT,
    api_key_fingerprint TEXT
);
CREATE INDEX IF NOT EXISTS idx_delivery_events_receipt ON receipt_delivery_events(receipt_id, event_at);
CREATE TABLE IF NOT EXISTS case_events (
    id TEXT PRIMARY KEY,
    case_ref TEXT NOT NULL,
    action TEXT NOT NULL,
    receipt_id TEXT,
    receipt_hash TEXT,
    actor TEXT NOT NULL,
    owner TEXT,
    reason TEXT,
    disposition TEXT,
    decided_at TEXT,
    event_at TEXT NOT NULL,
    policy_version TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    record_hash TEXT NOT NULL,
    signature TEXT NOT NULL DEFAULT '',
    key_id TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_case_events_ref ON case_events(case_ref);

CREATE TABLE IF NOT EXISTS tenants (
    id TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    created_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active'
);
CREATE TABLE IF NOT EXISTS retrieval_attempts (
    id TEXT PRIMARY KEY,
    run_id TEXT,
    observation_id TEXT,
    tenant_id TEXT NOT NULL DEFAULT 'public',
    domain TEXT NOT NULL,
    source TEXT NOT NULL,
    url TEXT,
    method TEXT,
    attempted_at TEXT NOT NULL,
    http_status INTEGER,
    ok INTEGER NOT NULL,
    failure_class TEXT,
    error TEXT
);
CREATE INDEX IF NOT EXISTS idx_attempts_domain ON retrieval_attempts(domain, attempted_at);
CREATE TABLE IF NOT EXISTS content_objects (
    id TEXT PRIMARY KEY,
    observation_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL DEFAULT 'public',
    digest_algorithm TEXT NOT NULL,
    raw_digest TEXT NOT NULL,
    normalized_digest TEXT NOT NULL,
    semantic_digest TEXT NOT NULL,
    canonicalization_version TEXT NOT NULL,
    content_type TEXT NOT NULL,
    availability TEXT NOT NULL,
    body TEXT,
    byte_length INTEGER NOT NULL,
    normalized_length INTEGER,
    retention_class TEXT NOT NULL,
    access_class TEXT NOT NULL,
    license_class TEXT NOT NULL,
    stored_at TEXT NOT NULL,
    deletion_reason TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_content_observation ON content_objects(observation_id);
CREATE INDEX IF NOT EXISTS idx_content_digest ON content_objects(raw_digest);
CREATE TABLE IF NOT EXISTS commercial_assertions (
    id TEXT PRIMARY KEY,
    observation_id TEXT NOT NULL,
    domain TEXT NOT NULL,
    subject TEXT,
    assertion_type TEXT NOT NULL,
    value TEXT NOT NULL,
    temporal TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'claimed',
    tenant_id TEXT NOT NULL DEFAULT 'public',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_assertions_domain ON commercial_assertions(domain, assertion_type);
CREATE INDEX IF NOT EXISTS idx_assertions_obs ON commercial_assertions(observation_id);
CREATE TABLE IF NOT EXISTS commercial_changes (
    id TEXT PRIMARY KEY,
    domain TEXT NOT NULL,
    surface_type TEXT,
    change_class TEXT NOT NULL,
    consequential INTEGER NOT NULL,
    uncertain INTEGER NOT NULL,
    from_observation TEXT,
    to_observation TEXT,
    detail TEXT NOT NULL,
    detected_at TEXT NOT NULL,
    tenant_id TEXT NOT NULL DEFAULT 'public'
);
CREATE INDEX IF NOT EXISTS idx_changes_domain ON commercial_changes(domain, detected_at);
CREATE TABLE IF NOT EXISTS collection_runs (
    id TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    cohort TEXT NOT NULL,
    entities_attempted INTEGER NOT NULL DEFAULT 0,
    entities_observed INTEGER NOT NULL DEFAULT 0,
    requests INTEGER NOT NULL DEFAULT 0,
    stored INTEGER NOT NULL DEFAULT 0,
    skipped_unchanged INTEGER NOT NULL DEFAULT 0,
    failures INTEGER NOT NULL DEFAULT 0,
    changes INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'running'
);
CREATE TABLE IF NOT EXISTS key_events (
    id TEXT PRIMARY KEY,
    at TEXT NOT NULL,
    event TEXT NOT NULL,
    key_id TEXT NOT NULL,
    authorization_hash TEXT,
    detail TEXT
);

CREATE TABLE IF NOT EXISTS attestations (
    id TEXT PRIMARY KEY,
    issuer TEXT NOT NULL,
    subject TEXT NOT NULL,
    assertion_type TEXT NOT NULL,
    scope TEXT NOT NULL,
    evidence_refs TEXT NOT NULL,
    issued_at TEXT NOT NULL,
    effective_from TEXT,
    expires_at TEXT,
    supersedes TEXT,
    correction_of TEXT,
    status TEXT NOT NULL,
    revoked_at TEXT,
    revoked_reason TEXT,
    tenant_id TEXT NOT NULL DEFAULT 'public',
    signature TEXT NOT NULL DEFAULT '',
    key_id TEXT NOT NULL DEFAULT '',
    signature_version INTEGER NOT NULL DEFAULT 2,
    record_hash TEXT NOT NULL,
    body TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_attestations_subject ON attestations(subject, assertion_type);
CREATE TABLE IF NOT EXISTS domain_challenges (
    id TEXT PRIMARY KEY,
    domain TEXT NOT NULL,
    token_hash TEXT NOT NULL,
    issued_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    verified_at TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    attestation_id TEXT,
    tenant_id TEXT NOT NULL DEFAULT 'public'
);
CREATE TABLE IF NOT EXISTS monitors (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    domain TEXT NOT NULL,
    surfaces TEXT NOT NULL,
    policy TEXT,
    created_at TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    last_run_at TEXT
);
CREATE TABLE IF NOT EXISTS monitor_events (
    id TEXT PRIMARY KEY,
    monitor_id TEXT NOT NULL,
    change_id TEXT,
    created_at TEXT NOT NULL,
    note TEXT
);
CREATE INDEX IF NOT EXISTS idx_monitor_events ON monitor_events(monitor_id, created_at);
CREATE TABLE IF NOT EXISTS monitor_deliveries (
    id TEXT PRIMARY KEY,
    event_id TEXT NOT NULL,
    monitor_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    channel TEXT NOT NULL,
    recipient TEXT,
    status TEXT NOT NULL,
    attempted_at TEXT NOT NULL,
    detail TEXT,
    notification_hash TEXT,
    UNIQUE(event_id, channel)
);
CREATE INDEX IF NOT EXISTS idx_monitor_deliveries ON monitor_deliveries(monitor_id, attempted_at);
CREATE TABLE IF NOT EXISTS anchor_timestamps (
    id TEXT PRIMARY KEY,
    recorded_at TEXT NOT NULL,
    commitment_file TEXT NOT NULL,
    commitment_sha256 TEXT NOT NULL,
    token_file TEXT,
    token_sha256 TEXT,
    tsa_url TEXT NOT NULL,
    gen_time TEXT NOT NULL,
    serial TEXT,
    policy TEXT,
    verified INTEGER NOT NULL,
    verification_detail TEXT,
    UNIQUE(commitment_sha256, tsa_url)
);
CREATE INDEX IF NOT EXISTS idx_anchor_timestamps ON anchor_timestamps(gen_time);
CREATE TABLE IF NOT EXISTS commercial_outcomes (
    id TEXT PRIMARY KEY,
    recorded_at TEXT NOT NULL,
    subject TEXT NOT NULL,
    outcome_type TEXT NOT NULL,
    provenance_level TEXT NOT NULL,
    asserted_provenance TEXT NOT NULL,
    status TEXT NOT NULL,
    submitter TEXT NOT NULL,
    submitter_fingerprint TEXT NOT NULL,
    idempotency_key TEXT,
    request_digest TEXT NOT NULL,
    payload TEXT NOT NULL,
    record_hash TEXT NOT NULL,
    signature TEXT NOT NULL,
    key_id TEXT NOT NULL,
    signature_scheme INTEGER NOT NULL DEFAULT 2,
    UNIQUE(submitter_fingerprint, idempotency_key)
);
CREATE INDEX IF NOT EXISTS idx_commercial_outcomes_subject
    ON commercial_outcomes(subject, recorded_at);
CREATE TABLE IF NOT EXISTS outcome_events (
    id TEXT PRIMARY KEY,
    outcome_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    event_at TEXT NOT NULL,
    actor TEXT NOT NULL,
    attestation_id TEXT,
    level TEXT NOT NULL,
    payload TEXT NOT NULL,
    record_hash TEXT NOT NULL,
    signature TEXT NOT NULL,
    key_id TEXT NOT NULL,
    signature_scheme INTEGER NOT NULL DEFAULT 2
);
CREATE INDEX IF NOT EXISTS idx_outcome_events ON outcome_events(outcome_id, event_at);
CREATE TABLE IF NOT EXISTS robots_cache (
    domain TEXT PRIMARY KEY,
    fetched_at TEXT NOT NULL,
    body TEXT,
    status INTEGER
);
CREATE TABLE IF NOT EXISTS surface_policy (
    domain TEXT NOT NULL,
    source TEXT NOT NULL,
    last_status INTEGER,
    failures INTEGER NOT NULL DEFAULT 0,
    last_attempt_at TEXT,
    next_attempt_at TEXT,
    PRIMARY KEY(domain, source)
);
CREATE TABLE IF NOT EXISTS body_representations (
    id TEXT PRIMARY KEY,
    observation_id TEXT NOT NULL,
    representation_kind TEXT NOT NULL,
    body TEXT NOT NULL,
    digest TEXT NOT NULL,
    byte_length INTEGER NOT NULL,
    derived_from_format TEXT,
    derived_from_digest TEXT,
    extractor_version INTEGER,
    created_at TEXT NOT NULL,
    note TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_representation_unique
    ON body_representations(observation_id, representation_kind, digest);
CREATE INDEX IF NOT EXISTS idx_representation_obs
    ON body_representations(observation_id);
CREATE TABLE IF NOT EXISTS proposition_supersessions (
    id TEXT PRIMARY KEY,
    observation_id TEXT NOT NULL,
    extraction_version INTEGER NOT NULL,
    recorded_at TEXT NOT NULL,
    reason TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_supersede_obs
    ON proposition_supersessions(observation_id);
CREATE TABLE IF NOT EXISTS content_body_history (
    id TEXT PRIMARY KEY,
    observation_id TEXT NOT NULL,
    body TEXT,
    body_format TEXT,
    replaced_at TEXT NOT NULL,
    reason TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_body_history_obs
    ON content_body_history(observation_id);
CREATE TABLE IF NOT EXISTS commercial_propositions (
    id TEXT PRIMARY KEY,
    observation_id TEXT NOT NULL,
    domain TEXT NOT NULL,
    subject TEXT NOT NULL,
    predicate TEXT NOT NULL,
    object TEXT NOT NULL,
    conditions TEXT NOT NULL,
    exceptions TEXT NOT NULL,
    geography TEXT NOT NULL,
    temporal TEXT NOT NULL,
    source TEXT,
    evidence_refs TEXT NOT NULL,
    extraction_method TEXT NOT NULL,
    evidentiary_status TEXT NOT NULL,
    limitations TEXT NOT NULL,
    relevance TEXT NOT NULL,
    tenant_id TEXT NOT NULL DEFAULT 'public',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_propositions_domain
    ON commercial_propositions(domain, predicate, created_at);
CREATE INDEX IF NOT EXISTS idx_propositions_obs
    ON commercial_propositions(observation_id);
"""


def _source_event_time(source: str, payload: dict) -> tuple:
    """The time a source itself attaches to what it reports, where one exists.

    A registry record states a registration date and an archived capture carries
    its own timestamp. Ordinary page observations carry none: EstCheck saw the page
    at a moment, and the page did not say when what it said became true. Returning
    None for that case is the point - an undated record cannot be placed before a
    cutoff, so retrospective mode must not pretend it can.
    """
    name = source or ""
    if name.startswith("surface:"):
        name = name.split(":", 1)[1]
    if name == "rdap":
        return (payload.get("events") or {}).get("registration"), "registry_registration"
    if name == "crtsh":
        cert = payload.get("first_cert") or {}
        return cert.get("not_before"), "certificate_not_before"
    if name == "wayback":
        return payload.get("timestamp") or payload.get("captured_at"), "archive_capture"
    return None, None


EVENT_TIME_SUPPORT = {
    "registry_registration": {
        "fields": ("events",),
        "predicates": ("domain_registration",),
        "establishes": ("that the registry recorded a registration at this time, not the "
                        "rest of the record: the nameservers, registrar and status it "
                        "reports are as of when EstCheck read it"),
    },
    "certificate_not_before": {
        "fields": ("first_cert",),
        "predicates": ("certificate_issuance",),
        "establishes": ("that a certificate with this notBefore existed by then, not the "
                        "certificate set the host presents now"),
    },
    "archive_capture": {
        "fields": None,
        "predicates": None,
        "establishes": "the captured document as it read at the archive timestamp",
    },
}

# Payload keys that describe the observation rather than make a claim about the world.
OBSERVATION_METADATA_FIELDS = frozenset({
    "canonicalization_version", "content_digest", "normalized_digest", "excerpt",
    "excerpt_withheld", "excerpt_chars", "proposition_count", "proposition_summary",
    "assertion_count", "surface_type", "url", "status", "temporal", "retrieved_at",
    "semantic_digest",
})


PROPOSITION_EVENT_TIME = {
    "domain_registration": ("created", "registry_registration"),
    "certificate_issuance": ("not_before", "certificate_not_before"),
}


def _proposition_event_time(rows: list[dict]) -> tuple:
    """A date the record's own proposition states about the world.

    The registry date is not in the stored payload: the page payload keeps digests
    and a summary, and the registration date lives on the `domain_registration`
    proposition as `created`. Reading only the payload therefore found no date on
    any live record, and retrospective mode admitted nothing at all while holding
    forty-four propositions that each carried a registration year.
    """
    for row in rows:
        rule = PROPOSITION_EVENT_TIME.get(row.get("predicate") or "")
        if not rule:
            continue
        field, basis = rule
        value = (row.get("object") or {}).get(field)
        if value:
            return value, basis, field, row.get("predicate")
    return None, None, None, None


def retrospective_scope(basis: str | None, payload: dict, *,
                        established_by: str = "payload",
                        dated_field: str | None = None) -> dict:
    """What a source's own date actually places before the cutoff.

    A record admitted because one field carries an older date does not thereby
    become a description of that earlier moment. An RDAP record whose registration
    event predates the cutoff establishes a registration; its nameservers and
    registrar are present tense. Returning the record whole would let a reader take
    today's nameservers for the cutoff's.
    """
    rule = EVENT_TIME_SUPPORT.get(basis or "")
    unestablished = sorted(key for key in payload
                           if key not in OBSERVATION_METADATA_FIELDS)
    if rule is None:
        return {"basis": basis, "whole_record": False, "establishes": None,
                "established_by": established_by, "supported_fields": [],
                "predicates_supported": [], "not_established_at_cutoff": unestablished,
                "note": ("no rule exists for this date basis, so no part of this record is "
                         "placed before the cutoff")}
    if rule["fields"] is None:
        return {"basis": basis, "whole_record": True, "establishes": rule["establishes"],
                "established_by": established_by,
                "supported_fields": sorted(key for key in payload
                                           if key not in OBSERVATION_METADATA_FIELDS),
                "predicates_supported": None, "not_established_at_cutoff": [],
                "note": ("an archive capture dates the document itself, so everything it "
                         "contains belongs to the capture time")}
    if established_by != "payload":
        return {"basis": basis, "whole_record": False, "establishes": rule["establishes"],
                "established_by": established_by,
                "supported_fields": [dated_field] if dated_field else [],
                "predicates_supported": list(rule["predicates"]),
                "not_established_at_cutoff": unestablished,
                "note": ("this record is admitted for the one field its proposition dates; "
                         "everything else it reports is as of acquisition time")}
    return {"basis": basis, "whole_record": False, "establishes": rule["establishes"],
            "established_by": established_by,
            "supported_fields": [key for key in payload if key in rule["fields"]],
            "predicates_supported": list(rule["predicates"]),
            "not_established_at_cutoff": sorted(
                key for key in payload if key not in rule["fields"]
                and key not in OBSERVATION_METADATA_FIELDS),
            "note": ("this record is admitted for the field its source dates; the other "
                     "fields it reports are as of acquisition time")}


class Ledger:
    def __init__(self, db_path: Path | None = None, keys_dir: Path | None = None):
        self.db_path = Path(db_path) if db_path else config.db_path()
        self.keys_dir = Path(keys_dir) if keys_dir else config.keys_dir()
        self.keys = SigningKeys(self.keys_dir)
        self._write_lock = threading.RLock()
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False, timeout=30)
        self.conn.row_factory = sqlite3.Row
        deadline = time.time() + 20.0
        while True:
            try:
                self.conn.execute("PRAGMA journal_mode=WAL")
                self.conn.execute("PRAGMA busy_timeout=30000")
                drift = schema_drift(self.conn)
                if drift:
                    self.conn.close()
                    raise SchemaIncompatible(drift, self.db_path)
                self.conn.executescript(SCHEMA)
                self._migrate()
                self.conn.commit()
                break
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc).lower() and "busy" not in str(exc).lower():
                    raise
                if time.time() > deadline:
                    raise
                time.sleep(0.1)

    MIGRATIONS = (
        ("observations", "signature_scheme", "INTEGER NOT NULL DEFAULT 1"),
        ("anchors", "format_version", "INTEGER NOT NULL DEFAULT 1"),
        ("anchors", "statement", "TEXT"),
        ("anchors", "statement_hash", "TEXT"),
        ("anchors", "previous_anchor_hash", "TEXT"),
        ("receipts", "signature_version", "INTEGER NOT NULL DEFAULT 1"),
        ("receipts", "receipt_type", "TEXT NOT NULL DEFAULT 'domain_evidence'"),
        ("receipts", "head_hash", "TEXT"),
        ("case_events", "signature_version", "INTEGER NOT NULL DEFAULT 1"),
        ("api_keys", "tenant_id", "TEXT NOT NULL DEFAULT 'public'"),
        ("observations", "tenant_id", "TEXT NOT NULL DEFAULT 'public'"),
        ("content_objects", "etag", "TEXT"),
        ("content_objects", "last_modified", "TEXT"),
        ("content_objects", "body_format", "TEXT"),
        ("content_objects", "body_upgraded_at", "TEXT"),
        ("content_objects", "body_truncated", "INTEGER"),
    )

    def _migrate(self) -> dict:
        """Additive, idempotent schema migration. Never rewrites or deletes rows.

        Two processes may open the same fresh database at once, as the scheduler
        and a collection pass legitimately can. The column check and the ALTER
        are therefore not atomic on their own: another process can add the
        column between them. The write lock serialises the reads, and a
        duplicate-column answer means the migration was applied by someone else,
        which is the outcome this method wanted anyway.
        """
        applied = []
        in_transaction = self.conn.in_transaction
        if not in_transaction:
            self.conn.execute("BEGIN IMMEDIATE")
        try:
            for table, column, decl in self.MIGRATIONS:
                existing = {row["name"]
                            for row in self.conn.execute(f"PRAGMA table_info({table})")}
                if column in existing:
                    continue
                try:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
                except sqlite3.OperationalError as exc:
                    if "duplicate column name" in str(exc).lower():
                        continue
                    raise
                applied.append(f"{table}.{column}")
        finally:
            if not in_transaction:
                self.conn.commit()
        if applied:
            self.conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)",
                              ("schema_migrated_at", utcnow()))
            self.conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)",
                              ("schema_migrations", canonical_json(applied)))
        return {"applied": applied, "schema_version": SCHEMA_VERSION}

    def migration_report(self) -> dict:
        pending = []
        for table, column, _decl in self.MIGRATIONS:
            existing = {row["name"] for row in self.conn.execute(f"PRAGMA table_info({table})")}
            if column not in existing:
                pending.append(f"{table}.{column}")
        return {"schema_version": SCHEMA_VERSION, "pending": pending,
                "up_to_date": not pending,
                "last_migrated_at": self.get_meta("schema_migrated_at"),
                "applied_last_open": json.loads(self.get_meta("schema_migrations") or "[]")}

    def classify_history(self) -> dict:
        """Describe what the stored evidence actually establishes, record by record.

        Nothing is rewritten, signed or promoted. A record that cannot be
        authenticated stays visibly unauthenticated and keeps its place in the
        chain, because deleting it would destroy the evidence that it existed.
        """
        keyring = self.keys.keyring()
        rows = self.conn.execute("SELECT " + OBSERVATION_COLUMNS +
                                 " FROM observations ORDER BY rowid ASC").fetchall()
        classes = {}
        positions = {}
        first_signed = None
        for index, row in enumerate(rows, start=1):
            auth = trust.record_authentication(dict(row), keyring)
            status = auth["status"]
            if status == trust.EVIDENCE_AUTHENTICATED:
                if first_signed is None:
                    first_signed = index
                label = "authenticated"
            elif status == trust.EVIDENCE_LEGACY_UNSIGNED:
                label = ("legacy_unsigned_prefix" if first_signed is None
                         else "unauthenticated_after_signing")
            elif not auth.get("key_available"):
                label = "key_not_held_by_this_verifier"
            else:
                label = "invalid_signature"
            classes[label] = classes.get(label, 0) + 1
            positions.setdefault(label, []).append(index)
        chain = self.verify_chain()
        anchors = self.anchors()
        return {
            "ledger_id": self.ledger_id(),
            "record_count": len(rows),
            "classes": classes,
            "example_positions": {name: found[:10] for name, found in positions.items()},
            "hash_chain_valid": chain.get("hash_chain_valid"),
            "fully_authenticated": chain.get("fully_authenticated"),
            "anchor_count": len(anchors),
            "anchored_head_matches_current": bool(
                anchors and str(anchors[-1].get("head_hash")) == str(chain.get("head_hash"))),
            "note": ("records classed legacy_unsigned_prefix predate record signing and are "
                     "preserved as historical artifacts; they are never treated as authenticated "
                     "evidence and are never retroactively signed"),
        }

    def close(self):
        conn = getattr(self, "conn", None)
        if conn is not None:
            try:
                conn.close()
            finally:
                self.conn = None

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def set_meta(self, key: str, value: str):
        # A caller that already opened a write transaction owns the commit.
        # Committing here released SQLite's write reservation in the middle of
        # an issuance, which let a second connection build a second receipt and
        # could leave a receipt committed without its idempotency reservation.
        enclosing = self.conn.in_transaction
        self.conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", (key, value))
        if not enclosing:
            self.conn.commit()

    def get_meta(self, key: str, default=None):
        row = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def last_record(self):
        row = self.conn.execute(
            "SELECT * FROM observations ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
        return dict(row) if row else None

    def chain_head(self) -> int:
        row = self.conn.execute("SELECT COUNT(*) AS c FROM observations").fetchone()
        return row["c"]

    def append_observation(
        self,
        domain: str,
        source: str,
        payload: dict,
        evidence_quality: str,
        provenance_class: str = config.PROVENANCE_LIVE,
        fetch_method: str | None = None,
        http_status: int | None = None,
        negative_evidence: dict | None = None,
        observed_at: str | None = None,
    ) -> dict:
        """Append one signed record.

        The head read and the insert happen inside one BEGIN IMMEDIATE
        transaction, so a second process cannot read the same head and fork the
        chain. SQLite serialises writers across processes; the busy timeout
        absorbs short overlaps and the retry loop absorbs the rest.
        """
        attempts = 6
        for attempt in range(attempts):
            try:
                return self._append_observation_once(
                    domain, source, payload, evidence_quality, provenance_class,
                    fetch_method, http_status, negative_evidence, observed_at)
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc).lower() and "busy" not in str(exc).lower():
                    raise
                if attempt == attempts - 1:
                    raise
                time.sleep(0.15 * (attempt + 1))

    def _append_observation_once(
        self,
        domain: str,
        source: str,
        payload: dict,
        evidence_quality: str,
        provenance_class: str = config.PROVENANCE_LIVE,
        fetch_method: str | None = None,
        http_status: int | None = None,
        negative_evidence: dict | None = None,
        observed_at: str | None = None,
    ) -> dict:
        owned_transaction = not self.conn.in_transaction
        try:
            if owned_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            return self._append_in_transaction(
                domain, source, payload, evidence_quality, provenance_class,
                fetch_method, http_status, negative_evidence, observed_at)
        except Exception:
            if owned_transaction and self.conn.in_transaction:
                self.conn.rollback()
            raise
        finally:
            if owned_transaction and self.conn.in_transaction:
                self.conn.rollback()

    def _append_in_transaction(
        self, domain, source, payload, evidence_quality, provenance_class,
        fetch_method, http_status, negative_evidence, observed_at,
    ) -> dict:
        if evidence_quality not in config.EVIDENCE_QUALITY:
            raise ValueError(f"unknown evidence_quality: {evidence_quality}")
        if provenance_class not in (
            config.PROVENANCE_LIVE,
            config.PROVENANCE_ARCHIVED,
            config.PROVENANCE_RETROSPECTIVE,
        ):
            raise ValueError(f"unknown provenance_class: {provenance_class}")
        if observed_at is not None:
            observed_at = config.validate_timestamp(observed_at, "observed_at")
        prev = self.last_record()
        prev_hash = prev["record_hash"] if prev else "0" * 64
        record = {
            "id": uuid.uuid4().hex,
            "observed_at": observed_at or utcnow(),
            "domain": config.normalize_domain(domain),
            "source": source,
            "fetch_method": fetch_method,
            "http_status": http_status,
            "payload": payload,
            "evidence_quality": evidence_quality,
            "provenance_class": provenance_class,
            "negative_evidence": negative_evidence,
            "schema_version": SCHEMA_VERSION,
            "prev_hash": prev_hash,
        }
        record_hash = observation_hash(record)
        signature = ""
        key_id = ""
        scheme = SIGNATURE_V1
        if self.keys.available and not self.keys._signing_capable():
            raise RuntimeError("signing key unavailable; refusing to append an unsigned record")
        if self.keys.available and self.keys.ensure_keypair():
            signature, key_id = sign_artifact(self.keys, trust.ARTIFACT_OBSERVATION, record_hash, SIGNATURE_V2)
            scheme = SIGNATURE_V2
        self.conn.execute(
            """INSERT INTO observations
               (id, observed_at, domain, source, fetch_method, http_status, payload,
                evidence_quality, provenance_class, negative_evidence, schema_version,
                prev_hash, record_hash, signature, key_id, signature_scheme)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                record["id"], record["observed_at"], record["domain"], source, fetch_method,
                http_status, canonical_json(payload), evidence_quality, provenance_class,
                canonical_json(negative_evidence) if negative_evidence else None,
                SCHEMA_VERSION, prev_hash, record_hash, signature, key_id, scheme,
            ),
        )
        self.conn.commit()
        record["record_hash"] = record_hash
        record["signature"] = signature
        record["key_id"] = key_id
        record["signature_scheme"] = scheme
        return record

    def observations(self, domain: str | None = None, source: str | None = None,
                     limit: int = 1000, record_hashes: list[str] | None = None):
        q = "SELECT " + OBSERVATION_COLUMNS + " FROM observations"
        cond, args = [], []
        if domain:
            cond.append("domain=?")
            args.append(config.normalize_domain(domain))
        if source:
            cond.append("source=?")
            args.append(source)
        if record_hashes is not None:
            if not record_hashes:
                return []
            cond.append("record_hash IN (" + ",".join("?" for _ in record_hashes) + ")")
            args.extend(record_hashes)
        if cond:
            q += " WHERE " + " AND ".join(cond)
        q += " ORDER BY rowid DESC LIMIT ?"
        args.append(limit)
        rows = self.conn.execute(q, args).fetchall()
        out = []
        parse = strict_loads if record_hashes is not None else json.loads
        for r in rows:
            d = dict(r)
            d["payload"] = parse(d["payload"])
            if d["negative_evidence"]:
                d["negative_evidence"] = parse(d["negative_evidence"])
            out.append(d)
        return out


    def ensure_tenant(self, tenant_id: str, label: str | None = None) -> dict:
        tenant_id = str(tenant_id or "public")
        row = self.conn.execute("SELECT * FROM tenants WHERE id=?", (tenant_id,)).fetchone()
        if row:
            return dict(row)
        self.conn.execute(
            "INSERT INTO tenants(id, label, created_at, status) VALUES(?,?,?,?)",
            (tenant_id, label or tenant_id, utcnow(), "active"))
        self.conn.commit()
        return dict(self.conn.execute("SELECT * FROM tenants WHERE id=?", (tenant_id,)).fetchone())

    def record_retrieval_attempt(self, *, domain, source, url, method, attempted_at,
                                 http_status=None, ok=True, failure_class=None, error=None,
                                 run_id=None, observation_id=None, tenant_id="public") -> dict:
        attempt = {
            "id": uuid.uuid4().hex,
            "run_id": run_id,
            "observation_id": observation_id,
            "tenant_id": tenant_id,
            "domain": config.normalize_domain(domain),
            "source": source,
            "url": url,
            "method": method,
            "attempted_at": config.validate_timestamp(attempted_at, "attempted_at"),
            "http_status": http_status,
            "ok": 1 if ok else 0,
            "failure_class": failure_class,
            "error": (str(error)[:500] if error else None),
        }
        self.conn.execute(
            """INSERT INTO retrieval_attempts (id, run_id, observation_id, tenant_id, domain,
               source, url, method, attempted_at, http_status, ok, failure_class, error)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (attempt["id"], attempt["run_id"], attempt["observation_id"], attempt["tenant_id"],
             attempt["domain"], attempt["source"], attempt["url"], attempt["method"],
             attempt["attempted_at"], attempt["http_status"], attempt["ok"],
             attempt["failure_class"], attempt["error"]))
        self.conn.commit()
        return attempt

    def retrieval_attempts(self, domain=None, limit=1000, run_id=None):
        q, args = "SELECT * FROM retrieval_attempts", []
        cond = []
        if domain:
            cond.append("domain=?")
            args.append(config.normalize_domain(domain))
        if run_id:
            cond.append("run_id=?")
            args.append(run_id)
        if cond:
            q += " WHERE " + " AND ".join(cond)
        q += " ORDER BY rowid DESC LIMIT ?"
        args.append(limit)
        return [dict(r) for r in self.conn.execute(q, args).fetchall()]

    def robots_cached(self, domain, max_age_seconds=86400):
        row = self.conn.execute("SELECT * FROM robots_cache WHERE domain=?",
                                (config.normalize_domain(domain),)).fetchone()
        if not row:
            return None
        age = time.time() - time.mktime(time.strptime(row["fetched_at"],
                                                      config.TIMESTAMP_FORMAT))
        if age > max_age_seconds:
            return None
        return dict(row)

    def store_robots(self, domain, body, status, fetched_at=None):
        fetched_at = config.validate_timestamp(fetched_at or utcnow(), "fetched_at")
        self.conn.execute(
            "INSERT OR REPLACE INTO robots_cache(domain, fetched_at, body, status)"
            " VALUES (?,?,?,?)",
            (config.normalize_domain(domain), fetched_at, body, status))
        self.conn.commit()
        return {"domain": config.normalize_domain(domain), "fetched_at": fetched_at,
                "body": body, "status": status}

    def surface_due(self, domain, source, at=None):
        """Whether this surface should be requested now, and why not."""
        at = config.validate_timestamp(at or utcnow(), "at")
        row = self.conn.execute(
            "SELECT * FROM surface_policy WHERE domain=? AND source=?",
            (config.normalize_domain(domain), source)).fetchone()
        if not row:
            return {"due": True, "reason": "no recorded constraint"}
        if row["next_attempt_at"] and at < row["next_attempt_at"]:
            return {"due": False,
                    "reason": "backing off until " + str(row["next_attempt_at"]),
                    "next_attempt_at": row["next_attempt_at"],
                    "failures": row["failures"], "last_status": row["last_status"]}
        return {"due": True, "reason": "constraint elapsed", "failures": row["failures"]}

    def record_surface_result(self, domain, source, status, at=None,
                              backoff_seconds=0):
        at = config.validate_timestamp(at or utcnow(), "at")
        row = self.conn.execute(
            "SELECT * FROM surface_policy WHERE domain=? AND source=?",
            (config.normalize_domain(domain), source)).fetchone()
        failures = (row["failures"] if row else 0)
        if status == 200:
            failures = 0
        elif status in (403, 429) or (status or 0) >= 500 or status is None:
            failures += 1
        next_attempt = None
        if backoff_seconds and status != 200:
            next_attempt = time.strftime(
                config.TIMESTAMP_FORMAT, time.gmtime(time.time() + backoff_seconds))
        self.conn.execute(
            "INSERT OR REPLACE INTO surface_policy(domain, source, last_status, failures,"
            " last_attempt_at, next_attempt_at) VALUES (?,?,?,?,?,?)",
            (config.normalize_domain(domain), source, status, failures, at, next_attempt))
        self.conn.commit()
        return {"domain": domain, "source": source, "status": status,
                "failures": failures, "next_attempt_at": next_attempt}

    def backoff_seconds(self, domain, source):
        row = self.conn.execute(
            "SELECT failures, last_status FROM surface_policy WHERE domain=? AND source=?",
            (config.normalize_domain(domain), source)).fetchone()
        if not row:
            return 0
        failures = int(row["failures"] or 0)
        status = row["last_status"]
        if status in (403, 429):
            return min(12 * 3600 * (2 ** max(0, failures - 1)), 7 * 86400)
        if status is not None and int(status) >= 500:
            return min(3600 * (2 ** max(0, failures - 1)), 86400)
        if status in (404, 410):
            return 24 * 3600
        return 0

    def store_content(self, observation_id: str, record: dict, *, tenant_id="public") -> dict:
        """Persist digests and an excerpt for one observation.

        Re-storing identical bytes for the same observation is idempotent;
        different bytes are refused, because one observation has one content
        digest.
        """
        existing = self.conn.execute(
            "SELECT * FROM content_objects WHERE observation_id=?", (observation_id,)).fetchone()
        if existing:
            if existing["raw_digest"] != record.get("raw_digest"):
                raise ValueError("observation already has different content recorded")
            return dict(existing)
        if tenant_id != "public" and record.get("access_class") == "public":
            record = dict(record, access_class="tenant_private")
        row = {
            "id": uuid.uuid4().hex,
            "observation_id": observation_id,
            "tenant_id": tenant_id,
            "digest_algorithm": record["digest_algorithm"],
            "raw_digest": record["raw_digest"],
            "normalized_digest": record["normalized_digest"],
            "semantic_digest": record["semantic_digest"],
            "canonicalization_version": record["canonicalization_version"],
            "content_type": record["content_type"],
            "availability": record["availability"],
            "body": record.get("body"),
            "byte_length": record["byte_length"],
            "normalized_length": record.get("normalized_length"),
            "retention_class": record["retention_class"],
            "access_class": record["access_class"],
            "license_class": record["license_class"],
            "stored_at": utcnow(),
            "deletion_reason": None,
            "etag": record.get("etag"),
            "last_modified": record.get("last_modified"),
            "body_truncated": 1 if record.get("body_truncated") else 0,
        }
        self.conn.execute(
            """INSERT INTO content_objects (id, observation_id, tenant_id, digest_algorithm,
               raw_digest, normalized_digest, semantic_digest, canonicalization_version,
               content_type, availability, body, byte_length, normalized_length,
               retention_class, access_class, license_class, stored_at, deletion_reason,
               etag, last_modified, body_truncated)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (row["id"], row["observation_id"], row["tenant_id"], row["digest_algorithm"],
             row["raw_digest"], row["normalized_digest"], row["semantic_digest"],
             row["canonicalization_version"], row["content_type"], row["availability"],
             row["body"], row["byte_length"], row["normalized_length"],
             row["retention_class"], row["access_class"], row["license_class"],
             row["stored_at"], row["deletion_reason"], row["etag"],
             row["last_modified"], row["body_truncated"]))
        self.conn.commit()
        return row

    def upgrade_content_body(self, observation_id: str, record: dict, *, now=None) -> bool:
        """Replace a retained body with a fuller rendering of the *same* content.

        A legacy body is a truncated raw-markup excerpt; a rendering of the same
        retrieved content into readable structure preserves more of what was
        fetched. The upgrade is refused unless the raw digest or the normalised
        digest matches, so it can never substitute different content, and the
        body it replaces is copied into `content_body_history` first.
        """
        row = self.conn.execute(
            "SELECT * FROM content_objects WHERE observation_id=?", (observation_id,)).fetchone()
        if not row:
            return False
        same_bytes = row["raw_digest"] == record.get("raw_digest")
        same_content = row["normalized_digest"] == record.get("normalized_digest")
        if not (same_bytes or same_content):
            return False
        if row["body_format"] == record.get("body_format"):
            return False
        if not (record.get("body") or ""):
            return False
        stamp = now or utcnow()
        if row["body"]:
            self.conn.execute(
                "INSERT INTO content_body_history (id, observation_id, body, body_format,"
                " replaced_at, reason) VALUES (?,?,?,?,?,?)",
                (uuid.uuid4().hex, observation_id, row["body"], row["body_format"], stamp,
                 "replaced by a readable-structure rendering of the same retrieved bytes; "
                 "the earlier body is kept here in full"))
        self.conn.execute(
            "UPDATE content_objects SET body=?, body_format=?, body_upgraded_at=? "
            "WHERE observation_id=?",
            (record.get("body"), record.get("body_format"), stamp, observation_id))
        self.conn.commit()
        return True

    def store_body_representation(self, observation_id: str, *, kind: str, body: str,
                                  derived_from_format=None, derived_from_digest=None,
                                  extractor_version=None, note=None, now=None) -> bool:
        """Record a derived representation of already-retained bytes.

        The original body is never replaced. A representation is what a later
        renderer made of bytes that were retained earlier, and it says so: which
        format it came from, when it was produced, and which extractor version
        reads it. That distinction is the difference between repairing the corpus
        and pretending the corpus was always better than it was.
        """
        if not body:
            return False
        digest = trust.sha256_hex(body)
        existing = self.conn.execute(
            "SELECT 1 FROM body_representations WHERE observation_id=? AND"
            " representation_kind=? AND digest=?", (observation_id, kind, digest)).fetchone()
        if existing:
            return False
        self.conn.execute(
            "INSERT INTO body_representations (id, observation_id, representation_kind, body,"
            " digest, byte_length, derived_from_format, derived_from_digest, extractor_version,"
            " created_at, note) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (uuid.uuid4().hex, observation_id, kind, body, digest, len(body.encode("utf-8")),
             derived_from_format, derived_from_digest, extractor_version, now or utcnow(), note))
        self.conn.commit()
        return True

    def body_representations(self, observation_id: str) -> list[dict]:
        return [dict(row) for row in self.conn.execute(
            "SELECT * FROM body_representations WHERE observation_id=? ORDER BY rowid DESC",
            (observation_id,)).fetchall()]

    def readable_body(self, observation_id: str) -> tuple[str | None, str]:
        """The best body available for reading, with how it was obtained."""
        row = self.conn.execute(
            "SELECT body, body_format FROM content_objects WHERE observation_id=?",
            (observation_id,)).fetchone()
        if row is None:
            return None, "no_content_object"
        if row["body_format"]:
            return row["body"], "retained_readable_structure"
        representations = self.body_representations(observation_id)
        if representations:
            return representations[0]["body"], "derived_representation"
        if row["body"]:
            return row["body"], "legacy_body"
        return None, "empty_body"

    def content_body_history(self, observation_id: str) -> list[dict]:
        return [dict(row) for row in self.conn.execute(
            "SELECT * FROM content_body_history WHERE observation_id=? ORDER BY rowid",
            (observation_id,)).fetchall()]

    def content_object(self, observation_id: str, *, tenant_id="public") -> dict | None:
        """Read a content object under its access classification.

        A tenant-private object is invisible to another tenant. A deleted object
        returns its integrity metadata and an explicit tombstone, never the
        removed content.
        """
        row = self.conn.execute(
            "SELECT * FROM content_objects WHERE observation_id=?", (observation_id,)).fetchone()
        if not row:
            return None
        data = dict(row)
        if data["access_class"] == "tenant_private" and data["tenant_id"] != tenant_id:
            raise PermissionError("content is private to another tenant")
        if data["availability"] == "deleted":
            data["body"] = None
            data["tombstone"] = True
        return data

    def delete_content(self, observation_id: str, reason: str) -> dict:
        """Honour a deletion obligation while keeping lawful integrity metadata."""
        if not str(reason or "").strip():
            raise ValueError("a deletion reason is required")
        row = self.conn.execute(
            "SELECT * FROM content_objects WHERE observation_id=?", (observation_id,)).fetchone()
        if not row:
            raise KeyError("no content recorded for this observation")
        self.conn.execute(
            """UPDATE content_objects SET availability='deleted', body=NULL,
               access_class='restricted', deletion_reason=? WHERE observation_id=?""",
            (str(reason)[:240], observation_id))
        self.conn.commit()
        return self.content_object(observation_id)

    def store_assertions(self, observation_id: str, domain: str, assertions: list,
                         temporal_block: dict, *, subject=None, tenant_id="public") -> list[dict]:
        from . import temporal as temporal_mod
        temporal_mod.validate_temporal(temporal_block)
        stored = []
        for item in assertions:
            row = {
                "id": uuid.uuid4().hex,
                "observation_id": observation_id,
                "domain": config.normalize_domain(domain),
                "subject": subject,
                "assertion_type": item["assertion_type"],
                "value": canonical_json(item.get("value")),
                "temporal": canonical_json(temporal_block),
                "status": item.get("evidentiary_status", "first_party_claimed"),
                "tenant_id": tenant_id,
                "created_at": utcnow(),
            }
            self.conn.execute(
                """INSERT INTO commercial_assertions (id, observation_id, domain, subject,
                   assertion_type, value, temporal, status, tenant_id, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (row["id"], row["observation_id"], row["domain"], row["subject"],
                 row["assertion_type"], row["value"], row["temporal"], row["status"],
                 row["tenant_id"], row["created_at"]))
            row["value"] = item.get("value")
            row["temporal"] = temporal_block
            stored.append(row)
        self.conn.commit()
        return stored

    def assertions(self, domain=None, *, observation_id=None, assertion_type=None,
                   tenant_id="public", limit=2000):
        cond, args = [], []
        if domain:
            cond.append("domain=?")
            args.append(config.normalize_domain(domain))
        if observation_id:
            cond.append("observation_id=?")
            args.append(observation_id)
        if assertion_type:
            cond.append("assertion_type=?")
            args.append(assertion_type)
        q = "SELECT * FROM commercial_assertions"
        if cond:
            q += " WHERE " + " AND ".join(cond)
        q += " ORDER BY rowid DESC LIMIT ?"
        args.append(limit)
        out = []
        for row in self.conn.execute(q, args).fetchall():
            data = dict(row)
            if data["tenant_id"] != "public" and data["tenant_id"] != tenant_id:
                continue
            data["value"] = json.loads(data["value"])
            data["temporal"] = json.loads(data["temporal"])
            out.append(data)
        return out


    def store_propositions(self, observation_id: str, domain: str, propositions: list,
                           *, tenant_id="public") -> list[dict]:
        stored = []
        for proposition in propositions:
            row = {
                "id": uuid.uuid4().hex,
                "observation_id": observation_id,
                "domain": config.normalize_domain(domain),
                "subject": proposition["subject"],
                "predicate": proposition["predicate"],
                "object": canonical_json(proposition["object"]),
                "conditions": canonical_json(proposition.get("conditions") or []),
                "exceptions": canonical_json(proposition.get("exceptions") or []),
                "geography": canonical_json(proposition.get("geography") or []),
                "temporal": canonical_json(proposition["temporal"]),
                "source": proposition.get("source"),
                "evidence_refs": canonical_json(proposition.get("evidence_refs") or []),
                "extraction_method": canonical_json(proposition["extraction_method"]),
                "evidentiary_status": proposition["evidentiary_status"],
                "limitations": canonical_json(proposition.get("limitations") or []),
                "relevance": canonical_json(proposition.get("relevance") or []),
                "tenant_id": tenant_id,
                "created_at": utcnow(),
            }
            self.conn.execute(
                """INSERT INTO commercial_propositions (id, observation_id, domain, subject,
                   predicate, object, conditions, exceptions, geography, temporal, source,
                   evidence_refs, extraction_method, evidentiary_status, limitations, relevance,
                   tenant_id, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (row["id"], row["observation_id"], row["domain"], row["subject"],
                 row["predicate"], row["object"], row["conditions"], row["exceptions"],
                 row["geography"], row["temporal"], row["source"], row["evidence_refs"],
                 row["extraction_method"], row["evidentiary_status"], row["limitations"],
                 row["relevance"], row["tenant_id"], row["created_at"]))
            stored.append(proposition)
        self.conn.commit()
        return stored

    def propositions(self, domain=None, *, predicate=None, observation_id=None,
                     tenant_id="public", limit=5000, latest=True):
        cond, args = [], []
        if domain:
            cond.append("domain=?")
            args.append(config.normalize_domain(domain))
        if predicate:
            cond.append("predicate=?")
            args.append(predicate)
        if observation_id:
            cond.append("observation_id=?")
            args.append(observation_id)
        query = "SELECT * FROM commercial_propositions"
        if cond:
            query += " WHERE " + " AND ".join(cond)
        query += " ORDER BY rowid DESC LIMIT ?"
        args.append(limit)
        out = []
        for row in self.conn.execute(query, args).fetchall():
            data = dict(row)
            if data["tenant_id"] != "public" and data["tenant_id"] != tenant_id:
                continue
            for field in ("object", "conditions", "exceptions", "geography", "temporal",
                          "evidence_refs", "extraction_method", "limitations", "relevance"):
                data[field] = json.loads(data[field])
            out.append(data)
        superseded = {(row["observation_id"], row["extraction_version"])
                      for row in self.conn.execute(
                          "SELECT observation_id, extraction_version"
                          " FROM proposition_supersessions").fetchall()}
        if superseded:
            out = [row for row in out
                   if (row["observation_id"],
                       (row["extraction_method"] or {}).get("version") or 0) not in superseded]
        if latest:
            from . import propositions as propositions_mod
            out = propositions_mod.latest(out)
        return out

    def supersede_propositions(self, observation_id: str, *, below_version: int,
                               reason: str, now=None) -> int:
        """Record that older interpretations of a reading are no longer current.

        Re-extraction at a newer version may find nothing where an earlier version
        found something. Leaving the earlier row as "current" would present a claim
        the current extractor cannot support. The row is not deleted and not
        edited; the supersession is recorded beside it, so both the earlier
        interpretation and the fact that it stopped being current remain auditable.
        """
        stamp = now or utcnow()
        count = 0
        rows = self.conn.execute(
            "SELECT extraction_method FROM commercial_propositions"
            " WHERE observation_id=?", (observation_id,)).fetchall()
        seen = set()
        for row in rows:
            method = json.loads(row["extraction_method"] or "{}")
            version = method.get("version") or 0
            if version >= below_version or version in seen:
                continue
            already = self.conn.execute(
                "SELECT 1 FROM proposition_supersessions WHERE observation_id=?"
                " AND extraction_version=?", (observation_id, version)).fetchone()
            if already:
                seen.add(version)
                continue
            seen.add(version)
            self.conn.execute(
                "INSERT INTO proposition_supersessions (id, observation_id, extraction_version,"
                " recorded_at, reason) VALUES (?,?,?,?,?)",
                (uuid.uuid4().hex, observation_id, version, stamp, reason))
            count += 1
        if count:
            self.conn.commit()
        return count

    def record_change(self, *, domain, change_class, consequential, uncertain,
                      detail, detected_at, from_observation=None, to_observation=None,
                      surface_type=None, tenant_id="public") -> dict:
        row = {
            "id": uuid.uuid4().hex,
            "domain": config.normalize_domain(domain),
            "surface_type": surface_type,
            "change_class": change_class,
            "consequential": 1 if consequential else 0,
            "uncertain": 1 if uncertain else 0,
            "from_observation": from_observation,
            "to_observation": to_observation,
            "detail": canonical_json(detail),
            "detected_at": config.validate_timestamp(detected_at, "detected_at"),
            "tenant_id": tenant_id,
        }
        self.conn.execute(
            """INSERT INTO commercial_changes (id, domain, surface_type, change_class,
               consequential, uncertain, from_observation, to_observation, detail,
               detected_at, tenant_id) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (row["id"], row["domain"], row["surface_type"], row["change_class"],
             row["consequential"], row["uncertain"], row["from_observation"],
             row["to_observation"], row["detail"], row["detected_at"], row["tenant_id"]))
        self.conn.commit()
        row["detail"] = detail
        return row

    def changes(self, domain=None, *, since=None, consequential=None, tenant_id="public",
                limit=1000):
        cond, args = ["tenant_id=?"], [tenant_id]
        if domain:
            cond.append("domain=?")
            args.append(config.normalize_domain(domain))
        if since:
            cond.append("detected_at>=?")
            args.append(config.validate_timestamp(since, "since"))
        if consequential is not None:
            cond.append("consequential=?")
            args.append(1 if consequential else 0)
        q = ("SELECT * FROM commercial_changes WHERE " + " AND ".join(cond) +
             " ORDER BY detected_at ASC, rowid ASC LIMIT ?")
        args.append(limit)
        out = []
        for row in self.conn.execute(q, args).fetchall():
            data = dict(row)
            data["detail"] = json.loads(data["detail"])
            data["consequential"] = bool(data["consequential"])
            data["uncertain"] = bool(data["uncertain"])
            out.append(data)
        return out

    def history_at(self, domain: str, at: str, *, tenant_id="public",
                   since: str | None = None, until: str | None = None,
                   surface: str | None = None,
                   include_excerpt: bool = False,
                   mode: str = HISTORY_AS_OBSERVED) -> dict:
        """What EstCheck had actually recorded for a domain by `at`.

        Later-discovered records are excluded even if they describe an earlier
        event; the response states when each record entered the ledger so a
        consumer cannot mistake a recent discovery for contemporaneous
        knowledge. The window narrows what is returned without changing what was
        known by the instant, and the coverage block states what it did not see.

        `mode` chooses between two different questions. `as_observed` answers what
        had been recorded by the instant, which is the only question whose answer a
        decision made at that instant could have used. `retrospective` additionally
        admits records acquired later whose own source dates them before the cutoff,
        and marks each one as acquired after it. It does not admit undated records,
        because a page EstCheck fetched yesterday says nothing about last week.

        Retained text is withheld unless the caller asks for it. A historical
        response is a list of evidence references by default: what was observed,
        when, from where, with which digests. Republishing the retained excerpt
        of every observation answers a different question, discloses third-party
        document text, and is not needed to check that an observation exists.
        The withheld case still reports that text exists and how much, so the
        omission is visible rather than silent. Withholding is about the text, not
        the evidence: digests and evidence references are unaffected.
        """
        at = config.validate_timestamp(at, "at")
        since = config.validate_timestamp(since, "since") if since else None
        until = config.validate_timestamp(until, "until") if until else None
        if until and until > at:
            until = at
        if mode not in HISTORY_MODES:
            raise ValueError(f"unknown history mode: {mode!r}")
        retrospective = mode == HISTORY_RETROSPECTIVE
        query = ("SELECT " + OBSERVATION_COLUMNS +
                 " FROM observations WHERE domain=?")
        args = [config.normalize_domain(domain)]
        if not retrospective:
            query += " AND observed_at<=?"
            args.append(at)
        if since:
            query += " AND observed_at>=?"
            args.append(since)
        if until:
            query += " AND observed_at<=?"
            args.append(until)
        if surface:
            query += " AND source=?"
            args.append(surface)
        query += " ORDER BY observed_at ASC, rowid ASC"
        rows = self.conn.execute(query, args).fetchall()
        observations = []
        for row in rows:
            data = dict(row)
            data["payload"] = json.loads(data["payload"])
            if not include_excerpt:
                excerpt = data["payload"].pop("excerpt", None)
                if excerpt:
                    data["payload"]["excerpt_withheld"] = True
                    data["payload"]["excerpt_chars"] = len(str(excerpt))
            if data.get("negative_evidence"):
                data["negative_evidence"] = json.loads(data["negative_evidence"])
            observations.append(data)
        admitted_late = []
        if retrospective:
            kept, undated, late = [], 0, []
            for data in observations:
                if data["observed_at"] <= at:
                    data["knowledge"] = "known_by_cutoff"
                    kept.append(data)
                    continue
                event_time, basis = _source_event_time(data.get("source"), data.get("payload") or {})
                established_by, dated_field = "payload", None
                if not event_time:
                    late_time, late_basis, late_field, late_predicate = _proposition_event_time(
                        self.propositions(observation_id=data["id"]))
                    if late_time:
                        event_time, basis = late_time, late_basis
                        dated_field = late_field
                        established_by = f"proposition:{late_predicate}"
                try:
                    dated = bool(event_time) and config.validate_timestamp(
                        event_time, "event_time") <= at
                except ValueError:
                    dated = False
                if not dated:
                    undated += 1
                    continue
                data["knowledge"] = "acquired_after_cutoff"
                data["acquired_at"] = data["observed_at"]
                data["event_time"] = event_time
                data["event_time_basis"] = basis
                data["retrospective_scope"] = retrospective_scope(
                    basis, data.get("payload") or {}, established_by=established_by,
                    dated_field=dated_field)
                kept.append(data)
                scope = data["retrospective_scope"]
                late.append({"observation_id": data["id"],
                             "acquired_at": data["observed_at"],
                             "event_time": event_time, "event_time_basis": basis,
                             "source": data.get("source"),
                             "established_by": scope["established_by"],
                             "establishes": scope["establishes"],
                             "supported_fields": scope["supported_fields"],
                             "predicates_supported": scope["predicates_supported"],
                             "not_established_at_cutoff": scope["not_established_at_cutoff"]})
            kept.sort(key=lambda item: (item.get("observed_at") or "", item.get("id") or ""))
            observations = kept
            admitted_late = late
            late_count, undated_count = len(late), undated
        else:
            for data in observations:
                data["knowledge"] = "known_by_cutoff"
            late_count, undated_count = 0, 0
        from . import temporal as temporal_mod
        assertions = []
        for observation in observations:
            for item in self.assertions(observation_id=observation["id"], tenant_id=tenant_id):
                assertions.append({**item,
                                   "applicability": temporal_mod.applicability_at(
                                       item["temporal"], at)})
        covered = [row["observed_at"] for row in observations]
        covered_surfaces = {source.split(":", 1)[1] if source.startswith("surface:") else source
                            for source in (row["source"] for row in observations)}
        first_ever = self.conn.execute(
            "SELECT MIN(observed_at) AS c FROM observations WHERE domain=?",
            (config.normalize_domain(domain),)).fetchone()["c"]
        last_ever = self.conn.execute(
            "SELECT MAX(observed_at) AS c FROM observations WHERE domain=?",
            (config.normalize_domain(domain),)).fetchone()["c"]
        return {
            "domain": config.normalize_domain(domain),
            "as_of": at,
            "mode": mode,
            "retrospective": {
                "applied": retrospective,
                "records_acquired_after_cutoff": late_count,
                "undated_records_excluded": undated_count,
                "admitted": admitted_late,
                "records_dating_only_part_of_their_content": sum(
                    1 for item in admitted_late if item["not_established_at_cutoff"]),
                "note": ("records acquired after the cutoff are admitted only where the source "
                         "itself dates them before it, and each is labelled "
                         "acquired_after_cutoff; undated later records are excluded rather than "
                         "placed in a period they cannot be shown to belong to"),
                "scope_note": ("an admitted record is admitted for the field its source dates. "
                               "The rest of what that record reports - nameservers, registrar, "
                               "status - is as of acquisition time and is listed per record in "
                               "not_established_at_cutoff rather than presented as the cutoff's "
                               "state"),
            },
            "window": {"since": since, "until": until, "surface": surface},
            "observation_count": len(observations),
            "observations": observations,
            "assertions": assertions,
            "excerpt_policy": {
                "excerpts_included": bool(include_excerpt),
                "default": "withheld",
                "why": ("a retained excerpt is third-party document text; a history response "
                        "references evidence rather than republishing it"),
                "requesting": "ask for include_excerpt to receive the retained text",
            },
            "coverage": {
                "first_observation_ever": first_ever,
                "last_observation_ever": last_ever,
                "first_in_window": covered[0] if covered else None,
                "last_in_window": covered[-1] if covered else None,
                "surfaces_in_window": sorted(covered_surfaces),
                "surfaces_never_observed": sorted(CANONICAL_SURFACES - covered_surfaces),
            },
            "note": (("this is what had been recorded by the stated instant; a record "
                      "discovered later is not presented as known earlier, and an assertion's "
                      "applicable period is reported separately from when it was retrieved")
                     if not retrospective else
                     ("this answer mixes what was known by the instant with records retrieved "
                      "afterwards whose own source dates them before it; every such record is "
                      "labelled acquired_after_cutoff")),
            "limitations": [
                "absence of an observation is not evidence that a representation did not exist",
                "coverage begins at the first observation above and is not claimed to be complete",
                "a record discovered later is not presented as having been known earlier",
                ("retrospective mode still cannot date an undated record; a page observed "
                 "after the cutoff is not evidence about the cutoff") if retrospective
                else "as_observed mode excludes everything acquired after the cutoff",
            ],
        }

    def start_collection_run(self, cohort: str) -> dict:
        run = {"id": uuid.uuid4().hex, "started_at": utcnow(), "cohort": cohort}
        self.conn.execute(
            "INSERT INTO collection_runs (id, started_at, cohort, status) VALUES (?,?,?,?)",
            (run["id"], run["started_at"], cohort, "running"))
        self.conn.commit()
        return run

    def finish_collection_run(self, run_id: str, **counts) -> dict:
        fields = ("entities_attempted", "entities_observed", "requests", "stored",
                  "skipped_unchanged", "failures", "changes")
        values = {f: int(counts.get(f, 0)) for f in fields}
        self.conn.execute(
            "UPDATE collection_runs SET finished_at=?, status=?, " +
            ", ".join(f"{f}=?" for f in fields) + " WHERE id=?",
            [utcnow(), counts.get("status", "completed")] + [values[f] for f in fields] + [run_id])
        self.conn.commit()
        return dict(self.conn.execute("SELECT * FROM collection_runs WHERE id=?",
                                      (run_id,)).fetchone())

    def collection_runs(self, limit=50):
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM collection_runs ORDER BY started_at DESC LIMIT ?", (limit,)).fetchall()]

    def store_attestation(self, attestation: dict) -> dict:
        self.conn.execute(
            """INSERT INTO attestations (id, issuer, subject, assertion_type, scope,
               evidence_refs, issued_at, effective_from, expires_at, supersedes,
               correction_of, status, revoked_at, revoked_reason, tenant_id, signature,
               key_id, signature_version, record_hash, body)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (attestation["id"], attestation["issuer"], attestation["subject"],
             attestation["assertion_type"], canonical_json(attestation["scope"]),
             canonical_json(attestation["evidence_refs"]), attestation["issued_at"],
             attestation.get("effective_from"), attestation.get("expires_at"),
             attestation.get("supersedes"), attestation.get("correction_of"),
             attestation["status"], attestation.get("revoked_at"),
             attestation.get("revoked_reason"), attestation.get("tenant_id", "public"),
             attestation["signature"], attestation["key_id"],
             attestation["signature_version"], attestation["record_hash"],
             canonical_json(attestation)))
        self.conn.commit()
        return attestation

    def attestation(self, attestation_id: str) -> dict | None:
        row = self.conn.execute("SELECT body FROM attestations WHERE id=?",
                                (attestation_id,)).fetchone()
        return json.loads(row["body"]) if row else None

    def attestations(self, *, subject=None, assertion_type=None, status=None, limit=200):
        cond, args = [], []
        if subject:
            cond.append("subject=?")
            args.append(subject)
        if assertion_type:
            cond.append("assertion_type=?")
            args.append(assertion_type)
        if status:
            cond.append("status=?")
            args.append(status)
        q = "SELECT body FROM attestations"
        if cond:
            q += " WHERE " + " AND ".join(cond)
        q += " ORDER BY issued_at DESC LIMIT ?"
        args.append(limit)
        return [json.loads(r["body"]) for r in self.conn.execute(q, args).fetchall()]

    def mark_attestation(self, attestation_id: str, status: str, *, revoked_at=None,
                         revoked_reason=None, successor_id=None) -> dict:
        row = self.conn.execute("SELECT body FROM attestations WHERE id=?",
                                (attestation_id,)).fetchone()
        if not row:
            raise KeyError("unknown attestation")
        body = json.loads(row["body"])
        body["status"] = status
        if revoked_at:
            body["revoked_at"] = revoked_at
            body["revoked_reason"] = revoked_reason
        if successor_id:
            body["superseded_by"] = successor_id
        self.conn.execute(
            "UPDATE attestations SET status=?, revoked_at=?, revoked_reason=?, body=? WHERE id=?",
            (status, body.get("revoked_at"), body.get("revoked_reason"),
             canonical_json(body), attestation_id))
        self.conn.commit()
        return body

    def store_challenge(self, challenge: dict) -> dict:
        self.conn.execute(
            """INSERT INTO domain_challenges (id, domain, token_hash, issued_at,
               expires_at, verified_at, status, attestation_id, tenant_id)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (challenge["id"], challenge["domain"], challenge["token_hash"],
             challenge["issued_at"], challenge["expires_at"], challenge.get("verified_at"),
             challenge["status"], challenge.get("attestation_id"),
             challenge.get("tenant_id", "public")))
        self.conn.commit()
        return challenge

    def challenge(self, challenge_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM domain_challenges WHERE id=?",
                                (challenge_id,)).fetchone()
        return dict(row) if row else None

    def challenges(self, domain=None, limit=100):
        if domain:
            rows = self.conn.execute(
                "SELECT * FROM domain_challenges WHERE domain=? ORDER BY rowid DESC LIMIT ?",
                (config.normalize_domain(domain), limit)).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM domain_challenges ORDER BY rowid DESC LIMIT ?",
                (limit,)).fetchall()
        return [dict(r) for r in rows]

    def update_challenge(self, challenge_id: str, **fields) -> dict:
        allowed = {"verified_at", "status", "attestation_id"}
        sets, args = [], []
        for key, value in fields.items():
            if key not in allowed:
                raise ValueError(f"cannot update challenge field {key!r}")
            sets.append(f"{key}=?")
            args.append(value)
        if not sets:
            return self.challenge(challenge_id)
        args.append(challenge_id)
        self.conn.execute("UPDATE domain_challenges SET " + ", ".join(sets) + " WHERE id=?", args)
        self.conn.commit()
        return self.challenge(challenge_id)

    def create_monitor(self, tenant_id: str, domain: str, surfaces: list,
                       policy: dict | None = None) -> dict:
        self.ensure_tenant(tenant_id)
        monitor = {"id": uuid.uuid4().hex, "tenant_id": tenant_id,
                   "domain": config.normalize_domain(domain),
                   "surfaces": canonical_json(surfaces),
                   "policy": canonical_json(policy) if policy else None,
                   "created_at": utcnow(), "active": 1, "last_run_at": None}
        self.conn.execute(
            """INSERT INTO monitors (id, tenant_id, domain, surfaces, policy, created_at,
               active, last_run_at) VALUES (?,?,?,?,?,?,?,?)""",
            (monitor["id"], monitor["tenant_id"], monitor["domain"], monitor["surfaces"],
             monitor["policy"], monitor["created_at"], 1, None))
        self.conn.commit()
        return self._monitor_out(monitor)

    def _monitor_out(self, row: dict) -> dict:
        data = dict(row)
        data["surfaces"] = json.loads(data["surfaces"])
        data["policy"] = json.loads(data["policy"]) if data.get("policy") else None
        data["active"] = bool(data["active"])
        return data

    def monitors(self, tenant_id=None, limit=200):
        if tenant_id:
            rows = self.conn.execute(
                "SELECT * FROM monitors WHERE tenant_id=? ORDER BY rowid DESC LIMIT ?",
                (tenant_id, limit)).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM monitors ORDER BY rowid DESC LIMIT ?", (limit,)).fetchall()
        return [self._monitor_out(r) for r in rows]

    def add_monitor_event(self, monitor_id: str, change_id: str | None, note: str) -> dict:
        event = {"id": uuid.uuid4().hex, "monitor_id": monitor_id,
                 "change_id": change_id, "created_at": utcnow(), "note": note}
        self.conn.execute(
            "INSERT INTO monitor_events (id, monitor_id, change_id, created_at, note)"
            " VALUES (?,?,?,?,?)",
            (event["id"], event["monitor_id"], event["change_id"], event["created_at"],
             event["note"]))
        self.conn.execute("UPDATE monitors SET last_run_at=? WHERE id=?",
                          (event["created_at"], monitor_id))
        self.conn.commit()
        return event

    def record_monitor_delivery(self, event_id: str, monitor_id: str, tenant_id: str,
                                channel: str, status: str, *, recipient=None,
                                detail=None, notification_hash=None) -> dict:
        """Record one delivery attempt per (event, channel).

        The unique constraint is the duplicate-suppression rule: re-evaluating a
        monitor produces the same event only once, and a repeat delivery of that
        event to the same channel is refused rather than counted again. A
        delivery that failed is recorded as failed and may be retried by the
        caller, so an outage never becomes a silent success.
        """
        existing = self.conn.execute(
            "SELECT * FROM monitor_deliveries WHERE event_id=? AND channel=?",
            (event_id, channel)).fetchone()
        if existing is not None:
            return {**dict(existing), "duplicate": True}
        delivery = {"id": uuid.uuid4().hex, "event_id": event_id, "monitor_id": monitor_id,
                    "tenant_id": tenant_id, "channel": channel, "recipient": recipient,
                    "status": status, "attempted_at": utcnow(), "detail": detail,
                    "notification_hash": notification_hash, "duplicate": False}
        try:
            self.conn.execute(
                "INSERT INTO monitor_deliveries (id, event_id, monitor_id, tenant_id, channel,"
                " recipient, status, attempted_at, detail, notification_hash)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (delivery["id"], event_id, monitor_id, tenant_id, channel, recipient,
                 status, delivery["attempted_at"], detail, notification_hash))
        except sqlite3.IntegrityError:
            row = self.conn.execute(
                "SELECT * FROM monitor_deliveries WHERE event_id=? AND channel=?",
                (event_id, channel)).fetchone()
            return {**dict(row), "duplicate": True}
        self.conn.commit()
        return delivery

    def monitor_deliveries(self, *, monitor_id=None, tenant_id=None, limit=500):
        conditions, args = [], []
        if monitor_id:
            conditions.append("monitor_id=?")
            args.append(monitor_id)
        if tenant_id:
            conditions.append("tenant_id=?")
            args.append(tenant_id)
        query = "SELECT * FROM monitor_deliveries"
        if conditions:
            query += " WHERE " + " AND ".join(conditions)
        query += " ORDER BY attempted_at ASC LIMIT ?"
        args.append(limit)
        return [dict(row) for row in self.conn.execute(query, args).fetchall()]

    def monitor_events(self, monitor_id: str, limit=500):
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM monitor_events WHERE monitor_id=? ORDER BY created_at ASC LIMIT ?",
            (monitor_id, limit)).fetchall()]

    def record_anchor_timestamp(self, *, commitment_file: str, commitment_sha256: str,
                                tsa_url: str, gen_time: str, verified: bool,
                                token_file=None, token_sha256=None, serial=None,
                                policy=None, detail=None) -> dict:
        """Record that an independent authority stamped one commitment.

        A refused or unverified response is stored with verified=0 and is never
        counted as an external anchor. Re-timestamping the same commitment with
        the same authority is refused by the unique constraint rather than
        inflating the count.
        """
        existing = self.conn.execute(
            "SELECT * FROM anchor_timestamps WHERE commitment_sha256=? AND tsa_url=?",
            (commitment_sha256, tsa_url)).fetchone()
        if existing is not None:
            return {**dict(existing), "duplicate": True}
        record = {"id": uuid.uuid4().hex, "recorded_at": utcnow(),
                  "commitment_file": commitment_file,
                  "commitment_sha256": commitment_sha256, "token_file": token_file,
                  "token_sha256": token_sha256, "tsa_url": tsa_url, "gen_time": gen_time,
                  "serial": serial, "policy": policy, "verified": 1 if verified else 0,
                  "verification_detail": detail, "duplicate": False}
        self.conn.execute(
            "INSERT INTO anchor_timestamps (id, recorded_at, commitment_file, commitment_sha256,"
            " token_file, token_sha256, tsa_url, gen_time, serial, policy, verified,"
            " verification_detail) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (record["id"], record["recorded_at"], commitment_file, commitment_sha256,
             token_file, token_sha256, tsa_url, gen_time, serial, policy,
             record["verified"], detail))
        self.conn.commit()
        return record

    def anchor_timestamps(self, *, verified_only=True, limit=100):
        query = "SELECT * FROM anchor_timestamps"
        if verified_only:
            query += " WHERE verified=1"
        query += " ORDER BY gen_time ASC LIMIT ?"
        return [dict(row) for row in self.conn.execute(query, (limit,)).fetchall()]

    def assets_summary(self) -> dict:
        """Honest accounting of what has actually accumulated.

        Only records in this ledger count. Test fixtures, temporary databases
        and documentation are not assets and are not counted.
        """
        def scalar(q, args=()):
            return self.conn.execute(q, args).fetchone()[0]

        provenance = {row["provenance_class"]: row["c"]
                      for row in self.conn.execute(
                          "SELECT provenance_class, COUNT(*) AS c FROM observations"
                          " GROUP BY provenance_class").fetchall()}
        attested = 0
        keyring = self.keys.keyring()
        for row in self.conn.execute("SELECT " + OBSERVATION_COLUMNS +
                                     " FROM observations").fetchall():
            if trust.record_authentication(dict(row), keyring)["status"] == trust.EVIDENCE_AUTHENTICATED:
                attested += 1
        first = scalar("SELECT MIN(observed_at) FROM observations")
        last = scalar("SELECT MAX(observed_at) FROM observations")
        return {
            "observations_total": scalar("SELECT COUNT(*) FROM observations"),
            "observations_authenticated": attested,
            "observations_by_provenance": provenance,
            "distinct_entities": scalar("SELECT COUNT(DISTINCT domain) FROM observations"),
            "distinct_sources": scalar("SELECT COUNT(DISTINCT source) FROM observations"),
            "commercial_surfaces": scalar(
                "SELECT COUNT(DISTINCT domain || '|' || source) FROM observations"),
            "content_objects": scalar("SELECT COUNT(*) FROM content_objects"),
            "content_with_body": scalar(
                "SELECT COUNT(*) FROM content_objects WHERE availability IN ('stored','excerpt')"),
            "commercial_assertions": scalar("SELECT COUNT(*) FROM commercial_assertions"),
            "commercial_propositions": scalar("SELECT COUNT(*) FROM commercial_propositions"),
            "propositions_superseded": scalar(
                "SELECT COUNT(*) FROM commercial_propositions p WHERE EXISTS ("
                " SELECT 1 FROM proposition_supersessions s WHERE s.observation_id=p.observation_id"
                " AND s.extraction_version=json_extract(p.extraction_method,'$.version'))"),
            "propositions_current": scalar(
                "SELECT COUNT(*) FROM commercial_propositions p WHERE NOT EXISTS ("
                " SELECT 1 FROM proposition_supersessions s WHERE s.observation_id=p.observation_id"
                " AND s.extraction_version=json_extract(p.extraction_method,'$.version'))"),
            "retained_body_bytes": scalar(
                "SELECT COALESCE(SUM(LENGTH(body)),0) FROM content_objects"),
            "body_history_bytes": scalar(
                "SELECT COALESCE(SUM(LENGTH(body)),0) FROM content_body_history"),
            "bodies_as_readable_structure": scalar(
                "SELECT COUNT(*) FROM content_objects WHERE body_format IS NOT NULL"),
            "bodies_truncated_at_retention": scalar(
                "SELECT COUNT(*) FROM content_objects WHERE body_truncated = 1"),
            "bodies_with_recorded_truncation_state": scalar(
                "SELECT COUNT(*) FROM content_objects WHERE body_truncated IS NOT NULL"),
            "propositions_with_conditions": scalar(
                "SELECT COUNT(*) FROM commercial_propositions WHERE conditions != '[]'"),
            "propositions_with_exceptions": scalar(
                "SELECT COUNT(*) FROM commercial_propositions WHERE exceptions != '[]'"),
            "distinct_proposition_predicates": scalar(
                "SELECT COUNT(DISTINCT predicate) FROM commercial_propositions"),
            "contradicted_propositions": scalar(
                "SELECT COUNT(*) FROM commercial_propositions"
                " WHERE evidentiary_status='contradicted'"),
            "commercial_changes": scalar("SELECT COUNT(*) FROM commercial_changes"),
            "consequential_changes": scalar(
                "SELECT COUNT(*) FROM commercial_changes WHERE consequential=1"),
            "retrieval_attempts": scalar("SELECT COUNT(*) FROM retrieval_attempts"),
            "collection_runs": scalar("SELECT COUNT(*) FROM collection_runs"),
            "attestations_total": scalar("SELECT COUNT(*) FROM attestations"),
            "attestations_active": scalar(
                "SELECT COUNT(*) FROM attestations WHERE status='active'"),
            "attestations_revoked": scalar(
                "SELECT COUNT(*) FROM attestations WHERE status='revoked'"),
            "domain_challenges": scalar("SELECT COUNT(*) FROM domain_challenges"),
            "challenges_verified": scalar(
                "SELECT COUNT(*) FROM domain_challenges WHERE status='verified'"),
            "tenants": scalar("SELECT COUNT(*) FROM tenants"),
            "monitors": scalar("SELECT COUNT(*) FROM monitors"),
            "active_monitors": scalar("SELECT COUNT(*) FROM monitors WHERE active=1"),
            "monitor_events": scalar("SELECT COUNT(*) FROM monitor_events"),
            "monitor_deliveries": scalar("SELECT COUNT(*) FROM monitor_deliveries"),
            "notifications_delivered": scalar(
                "SELECT COUNT(*) FROM monitor_deliveries WHERE status='delivered'"),
            "failed_deliveries": scalar(
                "SELECT COUNT(*) FROM monitor_deliveries WHERE status='failed'"),
            "external_anchor_commitments": scalar(
                "SELECT COUNT(*) FROM anchor_timestamps WHERE verified=1"),
            "unverified_anchor_attempts": scalar(
                "SELECT COUNT(*) FROM anchor_timestamps WHERE verified=0"),
            "latest_external_timestamp": scalar(
                "SELECT MAX(gen_time) FROM anchor_timestamps WHERE verified=1"),
            "outcomes_total": scalar("SELECT COUNT(*) FROM commercial_outcomes"),
            "provider_confirmed_outcomes": scalar(
                "SELECT COUNT(*) FROM commercial_outcomes WHERE provenance_level='provider_confirmed'"),
            "mutually_attested_outcomes": scalar(
                "SELECT COUNT(*) FROM commercial_outcomes WHERE provenance_level='mutually_attested'"),
            "attestations_from_other_keys": scalar(
                "SELECT COUNT(*) FROM attestations WHERE key_id<>?",
                (self.keys.existing_key_id(),)),
            "api_keys_active": scalar("SELECT COUNT(*) FROM api_keys WHERE active=1"),
            "usage_records": scalar("SELECT COUNT(*) FROM usage_log"),
            "first_observation": first,
            "last_observation": last,
            "history_duration_hours": _hours_between(first, last),
            "accounting_note": ("counts are records actually present in this ledger; synthetic "
                                "fixtures, temporary test databases and documentation are not "
                                "counted, and an implemented schema is not an authenticated asset"),
        }

    def verify_chain(self, public_key_pem: str | None = None,
                     keyring: dict | None = None, check_anchors: bool = True) -> dict:
        """Verify the chain and report each property separately.

        `ok` is a compatibility aggregate: it is true only when every property
        this function claims to establish actually holds. Callers that need a
        specific guarantee must read that property, not `ok`.
        """
        rows = self.conn.execute("SELECT " + OBSERVATION_COLUMNS +
                                 " FROM observations ORDER BY rowid ASC").fetchall()
        ext_pub = None
        ext_key_id = None
        if public_key_pem:
            ext_pub = serialization.load_pem_public_key(public_key_pem.encode())
            pem = ext_pub.public_bytes(serialization.Encoding.PEM,
                                       serialization.PublicFormat.SubjectPublicKeyInfo)
            ext_key_id = trust.sha256_hex(pem.decode())[:16]
        keys = keyring if keyring is not None else ({} if ext_pub is not None else self.keys.keyring())
        if ext_pub is not None and ext_key_id not in keys:
            keys = {**keys, ext_key_id: ext_pub}

        prev = "0" * 64
        checked = 0
        first_authenticated_at = None
        sig_ok = sig_bad = sig_missing = sig_unknown_key = 0
        unsigned_positions = []
        invalid_positions = []
        for r in rows:
            try:
                payload = strict_loads(r["payload"])
                neg = strict_loads(r["negative_evidence"]) if r["negative_evidence"] else None
            except (json.JSONDecodeError, TypeError, ValueError):
                return self._chain_result(False, checked, prev, {
                    "reason": "malformed or ambiguous record payload (incl. duplicate keys)",
                    "failed_at": r["id"], "status": trust.STATUS_INTEGRITY_FAILURE,
                    "structure_valid": False}, sig_ok, sig_bad, sig_missing, sig_unknown_key,
                    ext_pub, unsigned_positions, invalid_positions)
            record = {
                "id": r["id"], "observed_at": r["observed_at"], "domain": r["domain"],
                "source": r["source"], "fetch_method": r["fetch_method"],
                "http_status": r["http_status"], "payload": payload,
                "evidence_quality": r["evidence_quality"],
                "provenance_class": r["provenance_class"], "negative_evidence": neg,
                "schema_version": r["schema_version"], "prev_hash": r["prev_hash"],
            }
            if r["prev_hash"] != prev or observation_hash(record) != r["record_hash"]:
                return self._chain_result(False, checked, prev, {
                    "reason": "hash mismatch or broken linkage", "failed_at": r["id"],
                    "status": trust.STATUS_INTEGRITY_FAILURE,
                    "structure_valid": False}, sig_ok, sig_bad, sig_missing,
                    sig_unknown_key, ext_pub, unsigned_positions, invalid_positions)
            prev = r["record_hash"]
            checked += 1
            auth = trust.record_authentication(dict(r), keys)
            if auth["status"] == trust.EVIDENCE_AUTHENTICATED:
                sig_ok += 1
                if first_authenticated_at is None:
                    first_authenticated_at = checked
            elif auth["status"] == trust.EVIDENCE_LEGACY_UNSIGNED:
                sig_missing += 1
                unsigned_positions.append(checked)
            elif not auth.get("key_available", True):
                sig_unknown_key += 1
                unsigned_positions.append(checked)
            else:
                sig_bad += 1
                invalid_positions.append(checked)

        tail_unsigned = bool(rows) and not rows[-1]["signature"]
        boundary = first_authenticated_at or (checked + 1)
        legacy_unsigned = [p for p in unsigned_positions if p < boundary]
        unsigned_after_signing = [p for p in unsigned_positions if p > boundary]
        auth_partial = sig_missing > 0 or sig_unknown_key > 0
        result = self._chain_result(True, checked, prev, {}, sig_ok, sig_bad, sig_missing,
                                    sig_unknown_key, ext_pub, unsigned_positions, invalid_positions)
        result["structure_valid"] = True
        result["hash_chain_valid"] = True
        result["record_signatures_valid"] = sig_bad == 0
        result["unsigned_records"] = len(unsigned_positions)
        result["legacy_unsigned_records"] = len(legacy_unsigned)
        result["legacy_unsigned_positions"] = legacy_unsigned[:20]
        result["unsigned_after_signing"] = len(unsigned_after_signing)
        result["unsigned_after_signing_positions"] = unsigned_after_signing[:20]
        result["fully_authenticated"] = bool(checked) and sig_ok == checked
        result["append_integrity_valid"] = not unsigned_after_signing and not tail_unsigned
        result["signature_tail"] = ("valid" if rows and rows[-1]["signature"] and not tail_unsigned
                                    else ("unsigned" if tail_unsigned else "empty_ledger"))
        problems = []
        if sig_bad:
            problems.append(f"{sig_bad} record signature(s) do not verify")
            result["status"] = trust.STATUS_INTEGRITY_FAILURE
        if unsigned_after_signing:
            problems.append(
                f"{len(unsigned_after_signing)} record(s) after the first signed record carry no signature")
            result["status"] = trust.STATUS_INTEGRITY_FAILURE
        if sig_unknown_key and ext_pub is None:
            problems.append(
                f"{sig_unknown_key} record(s) name a signing key this ledger never held")
            result["status"] = trust.STATUS_INTEGRITY_FAILURE
        if tail_unsigned and self.keys._signing_capable():
            problems.append("the newest record is unsigned although a signing key is present")
            result["status"] = trust.STATUS_INTEGRITY_FAILURE
        elif tail_unsigned:
            problems.append("the newest record is unsigned and no signing key is available")
            if not unsigned_after_signing:
                result["status"] = trust.STATUS_AUTHENTICATION_FAILURE
        if check_anchors:
            anchor_ok, anchor_reason, anchor_report = self._verify_anchors(rows, keys)
            result["anchor_checks"] = anchor_report
            result["anchors_valid"] = anchor_ok
            if not anchor_ok:
                problems.append(anchor_reason)
                result["status"] = trust.STATUS_INTEGRITY_FAILURE
        else:
            result["anchors_valid"] = None
        result["chain_authenticated"] = not auth_partial and not problems
        if problems:
            result["ok"] = False
            result["reason"] = "; ".join(problems)
        if result.get("status") == trust.STATUS_OK and auth_partial:
            result["status"] = trust.STATUS_AUTHENTICATION_FAILURE
        if auth_partial:
            result["note"] = ("hash chain is intact but not every record is authenticated; "
                              "this result does not establish that every record was signed")
        return result

    def _chain_result(self, ok, checked, head, extra, sig_ok, sig_bad, sig_missing,
                      sig_unknown, ext_pub, unsigned_positions, invalid_positions):
        result = {
            "ok": bool(ok) and sig_bad == 0,
            "status": trust.STATUS_OK,
            "checked": checked,
            "head_hash": head,
            "ledger_id": self.ledger_id(),
            "signatures_ok": sig_ok,
            "signatures_bad": sig_bad,
            "signatures_missing": sig_missing,
            "signatures_unknown_key": sig_unknown,
            "unsigned_positions": unsigned_positions[:20],
            "invalid_positions": invalid_positions[:20],
            "verified_with": "external_public_key" if ext_pub is not None else "keyring(active+archive)",
            "signing_capable": self.keys._signing_capable(),
            "generated_at": utcnow(),
        }
        result.update(extra)
        return result

    def ledger_id(self) -> str:
        row = self.conn.execute(
            "SELECT record_hash FROM observations ORDER BY rowid ASC LIMIT 1").fetchone()
        return ledger_identity(row["record_hash"] if row else "0" * 64)

    def _verify_anchors(self, rows, keys) -> tuple[bool, str | None, list]:
        """Check every stored anchor against the records actually present.

        The anchored head hash is the only security-relevant fact; its position is
        discovered from the chain rather than trusted from metadata, so rewriting
        `chain_head` cannot hide truncation.
        """
        positions = {row["record_hash"]: index + 1 for index, row in enumerate(rows)}
        report = []
        for row in self.anchors():
            claims = anchor_claims(row)
            entry = {"anchored_at": row["anchored_at"], "chain_head": row["chain_head"],
                     "head_hash": row["head_hash"], "format_version": row.get("format_version", 1),
                     "authenticated_fields": (["ledger_id", "chain_head", "head_hash", "anchored_at"]
                                              if claims.get("authenticated") else ["head_hash"])}
            pub = keys.get(row["key_id"])
            version = trust.SIGNATURE_V2 if int(row.get("format_version") or 1) >= 2 else trust.SIGNATURE_V1
            if pub is None:
                entry.update(ok=False, reason="anchor references an unknown signing key")
            elif not verify_artifact(pub, trust.ARTIFACT_ANCHOR, anchor_statement(row),
                                     row["signature"], version):
                entry.update(ok=False, reason="anchor signature does not verify")
            else:
                entry["signature_ok"] = True
            if claims.get("authenticated"):
                for field in ("chain_head", "head_hash", "anchored_at"):
                    if str(claims.get(field)) != str(row.get(field)):
                        entry.update(ok=False, reason=f"anchor column '{field}' disagrees with its signed statement")
                        break
                if claims.get("ledger_id") != self.ledger_id():
                    entry.update(ok=False, reason="anchor belongs to a different ledger identity")
            discovered = positions.get(claims.get("head_hash"))
            if discovered is None:
                entry.update(ok=False, reason=entry.get("reason") or "anchored head is not in the ledger (truncation)")
            else:
                entry["discovered_position"] = discovered
                if claims.get("authenticated") and int(claims["chain_head"]) != discovered:
                    entry.update(ok=False, reason="anchor chain position does not match its head hash")
                if entry.get("signature_ok") and entry.get("ok") is not False:
                    entry["ok"] = True
            report.append(entry)
            if not entry.get("ok"):
                return False, entry.get("reason") or "anchor verification failed", report
        logged = _max_logged_anchor_head() if hasattr(self, "conn") else None
        if logged is not None and logged["chain_head"] > len(rows):
            return False, "truncation: the published anchor log records more records than the ledger holds", report
        return True, None, report

    def verify_receipts(self) -> dict:
        from . import receipt as receipt_module
        checked = 0
        for row in self.receipts():
            payload = strict_loads(row["payload"])
            result = receipt_module.verify_receipt(payload, ledger=self)
            if not result.get("ok"):
                return {"ok": False, "status": trust.status_for(result.get("reason")),
                        "checked": checked, "failed_at": row["id"],
                        "reason": result.get("reason"), "details": result}
            checked += 1
        return {"ok": True, "status": trust.STATUS_OK, "checked": checked}
    def add_churn_event(self, domain, event_type, from_observation, to_observation, detail, severity=config.SEVERITY_MATERIAL, detected_at=None):
        cid = uuid.uuid4().hex
        self.conn.execute(
            """INSERT INTO churn_events (id, domain, event_type, detected_at, from_observation, to_observation, detail, severity)
               VALUES (?,?,?,?,?,?,?,?)""",
            (cid, config.normalize_domain(domain), event_type, detected_at or utcnow(), from_observation, to_observation,
             canonical_json(detail), severity),
        )
        self.conn.commit()
        return cid

    def churn_events(self, domain: str | None = None):
        q = "SELECT * FROM churn_events"
        args = []
        if domain:
            q += " WHERE domain=?"
            args.append(config.normalize_domain(domain))
        q += " ORDER BY detected_at ASC"
        rows = self.conn.execute(q, args).fetchall()
        return [dict(r) for r in rows]

    def add_anchor(self, chain_head: int, head_hash: str, destinations: list) -> dict:
        """Authenticate the current chain position.

        Anchoring a chain that does not currently verify would publish a
        signature over state the issuer cannot stand behind, so the chain is
        checked first. Anchor checks are excluded here only to avoid recursion.
        """
        if not (self.keys.available and self.keys.ensure_keypair()):
            raise RuntimeError("signing key unavailable; refusing to publish an unsigned anchor")
        current = self.verify_chain(check_anchors=False)
        if not current.get("ok"):
            raise RuntimeError(
                "refusing to anchor a ledger that does not verify: "
                + str(current.get("reason") or current.get("status")))
        if int(chain_head) != int(current["checked"]):
            raise RuntimeError("refusing to anchor a stale chain position")
        if str(head_hash) != str(current["head_hash"]):
            raise RuntimeError("refusing to anchor a head hash that is not the current head")
        aid = uuid.uuid4().hex
        anchored_at = utcnow()
        previous = self.last_anchor()
        previous_anchor_hash = previous.get("statement_hash") if previous else None
        statement = canonical_json({
            "format": "estcheck-anchor",
            "format_version": 2,
            "ledger_id": self.ledger_id(),
            "chain_head": int(chain_head),
            "head_hash": head_hash,
            "anchored_at": anchored_at,
            "previous_anchor_hash": previous_anchor_hash,
        })
        statement_hash = trust.sha256_hex(statement)
        signature = self.keys.sign(signing_digest(trust.ARTIFACT_ANCHOR, SIGNATURE_V2, statement_hash))
        key_id = self.keys.key_id()
        self.conn.execute(
            "INSERT INTO anchors (id, anchored_at, chain_head, head_hash, signature, key_id,"
            " destinations, format_version, statement, statement_hash, previous_anchor_hash)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (aid, anchored_at, chain_head, head_hash, signature, key_id,
             canonical_json(destinations), 2, statement, statement_hash, previous_anchor_hash),
        )
        self.conn.commit()
        return {"id": aid, "anchored_at": anchored_at, "chain_head": chain_head,
                "head_hash": head_hash, "signature": signature, "key_id": key_id,
                "format_version": 2, "statement_hash": statement_hash,
                "previous_anchor_hash": previous_anchor_hash}

    def anchors(self):
        rows = self.conn.execute("SELECT * FROM anchors ORDER BY anchored_at ASC").fetchall()
        return [dict(r) for r in rows]

    def last_anchor(self):
        row = self.conn.execute("SELECT * FROM anchors ORDER BY rowid DESC LIMIT 1").fetchone()
        return dict(row) if row else None

    def add_correction(self, domain, claimant, subject, detail, linked_observation=None) -> str:
        cid = uuid.uuid4().hex
        self.conn.execute(
            "INSERT INTO corrections (id, submitted_at, domain, claimant, subject, detail, status, linked_observation) VALUES (?,?,?,?,?,?,?,?)",
            (cid, utcnow(), config.normalize_domain(domain), claimant, subject, detail, "pending", linked_observation),
        )
        self.conn.commit()
        return cid

    def corrections(self, domain=None):
        q = "SELECT * FROM corrections"
        args = []
        if domain:
            q += " WHERE domain=?"
            args.append(config.normalize_domain(domain))
        q += " ORDER BY submitted_at ASC"
        return [dict(r) for r in self.conn.execute(q, args).fetchall()]

    def add_outcome(self, domain, outcome_type, detail, observation_id=None) -> str:
        oid = uuid.uuid4().hex
        self.conn.execute(
            "INSERT INTO outcomes (id, recorded_at, domain, observation_id, outcome_type, detail) VALUES (?,?,?,?,?,?)",
            (oid, utcnow(), config.normalize_domain(domain), observation_id, outcome_type, canonical_json(detail)),
        )
        self.conn.commit()
        return oid

    def add_api_key(self, key, label, rate_limit_per_minute=60) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO api_keys (key, label, created_at, rate_limit_per_minute, active) VALUES (?,?,?,?,1)",
            (key, label, utcnow(), rate_limit_per_minute),
        )
        self.conn.commit()

    def api_key(self, key):
        row = self.conn.execute("SELECT * FROM api_keys WHERE key=? AND active=1", (key,)).fetchone()
        return dict(row) if row else None

    def revoke_api_key(self, key) -> bool:
        cur = self.conn.execute("UPDATE api_keys SET active=0 WHERE key=?", (key,))
        self.conn.commit()
        return cur.rowcount > 0

    def log_usage(self, domain, endpoint, status, api_key=None):
        with self.conn:
            self._insert_usage(domain, endpoint, status, api_key)

    def _insert_usage(self, domain, endpoint, status, api_key):
        self.conn.execute(
            "INSERT INTO usage_log (logged_at, api_key, domain, endpoint, status) VALUES (?,?,?,?,?)",
            (utcnow(), api_key, config.normalize_domain(domain), endpoint, status),
        )

    def usage_count(self, api_key, since_seconds=60):
        cutoff = time.time() - since_seconds
        cutoff_str = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(cutoff))
        row = self.conn.execute(
            "SELECT COUNT(*) AS c FROM usage_log WHERE api_key=? AND logged_at>=?", (api_key, cutoff_str)
        ).fetchone()
        return row["c"]

    def upsert_entity(self, entity_type, canonical_name, seen_at) -> str:
        row = self.conn.execute(
            "SELECT id FROM entities WHERE entity_type=? AND canonical_name=?", (entity_type, canonical_name)
        ).fetchone()
        if row:
            self.conn.execute(
                "UPDATE entities SET last_seen=? WHERE id=?", (seen_at, row["id"])
            )
            self.conn.commit()
            return row["id"]
        eid = uuid.uuid4().hex
        self.conn.execute(
            "INSERT INTO entities (id, entity_type, canonical_name, first_seen, last_seen, resolution_version) VALUES (?,?,?,?,?,1)",
            (eid, entity_type, canonical_name, seen_at, seen_at),
        )
        self.conn.commit()
        return eid

    def add_relationship(self, from_entity, to_entity, rel_type, supporting_observation_ids, confidence, effective_date, resolution_version=1):
        rid = uuid.uuid4().hex
        self.conn.execute(
            """INSERT INTO relationships (id, from_entity, to_entity, rel_type, supporting_observation_ids, resolution_version, confidence, effective_date, active)
               VALUES (?,?,?,?,?,?,?,?,1)""",
            (rid, from_entity, to_entity, rel_type, canonical_json(supporting_observation_ids), resolution_version, confidence, effective_date),
        )
        self.conn.commit()
        return rid

    def relationships(self, domain_entity_id=None):
        q = "SELECT * FROM relationships WHERE active=1"
        args = []
        if domain_entity_id:
            q += " AND (from_entity=? OR to_entity=?)"
            args.extend([domain_entity_id, domain_entity_id])
        return [dict(r) for r in self.conn.execute(q, args).fetchall()]

    def entities(self, entity_type=None):
        q = "SELECT * FROM entities"
        args = []
        if entity_type:
            q += " WHERE entity_type=?"
            args.append(entity_type)
        return [dict(r) for r in self.conn.execute(q, args).fetchall()]

    def add_source_health(self, source, domain, ok, http_status=None, latency_ms=None, error=None):
        self.conn.execute(
            "INSERT INTO source_health (probed_at, source, domain, ok, http_status, latency_ms, error) VALUES (?,?,?,?,?,?,?)",
            (utcnow(), source, config.normalize_domain(domain), 1 if ok else 0, http_status, latency_ms, error),
        )
        self.conn.commit()

    def open_investigation(self, domain, budget_questions=6) -> str:
        import uuid
        iid = uuid.uuid4().hex
        self.conn.execute(
            "INSERT INTO investigations (id, domain, started_at, budget_questions) VALUES (?,?,?,?)",
            (iid, config.normalize_domain(domain), utcnow(), budget_questions))
        self.conn.commit()
        return iid

    def add_question(self, investigation_id, domain, question, state, explanation="", evidence_ids=None) -> str:
        import uuid
        qid = uuid.uuid4().hex
        self.conn.execute(
            "INSERT INTO questions (id, investigation_id, domain, question, state, raised_at, evidence_observation_ids, explanation) VALUES (?,?,?,?,?,?,?,?)",
            (qid, investigation_id, config.normalize_domain(domain), question, state, utcnow(),
             canonical_json(evidence_ids or []), explanation))
        self.conn.execute("UPDATE investigations SET questions_raised=questions_raised+1 WHERE id=?", (investigation_id,))
        self.conn.commit()
        return qid

    def update_question(self, question_id, state, explanation="", evidence_ids=None, resolved=True):
        self.conn.execute(
            "UPDATE questions SET state=?, explanation=?, evidence_observation_ids=?, resolved_at=? WHERE id=?",
            (state, explanation, canonical_json(evidence_ids or []), utcnow() if resolved else None, question_id))
        self.conn.commit()

    def note_request(self, investigation_id):
        self.conn.execute("UPDATE investigations SET requests_made=requests_made+1 WHERE id=?", (investigation_id,))
        self.conn.commit()

    def close_investigation(self, investigation_id, outcome):
        self.conn.execute("UPDATE investigations SET finished_at=?, outcome=? WHERE id=?", (utcnow(), outcome, investigation_id))
        self.conn.commit()

    def questions(self, domain=None, investigation_id=None):
        q = "SELECT * FROM questions"
        cond, args = [], []
        if domain:
            cond.append("domain=?"); args.append(config.normalize_domain(domain))
        if investigation_id:
            cond.append("investigation_id=?"); args.append(investigation_id)
        if cond:
            q += " WHERE " + " AND ".join(cond)
        q += " ORDER BY raised_at ASC"
        rows = self.conn.execute(q, args).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["evidence_observation_ids"] = json.loads(d["evidence_observation_ids"])
            out.append(d)
        return out

    def store_assessment(self, domain, verdict_text, payload, evidence_hashes) -> dict:
        import uuid
        prev = self.conn.execute("SELECT record_hash FROM assessments WHERE domain=? ORDER BY rowid DESC LIMIT 1", (config.normalize_domain(domain),)).fetchone()
        prev_hash = prev["record_hash"] if prev else "0" * 64
        aid = uuid.uuid4().hex
        rec = {"id": aid, "assessed_at": utcnow(), "domain": config.normalize_domain(domain), "verdict": verdict_text,
               "payload": payload, "evidence_record_hashes": evidence_hashes, "prev_assessment_hash": prev_hash}
        rh = sha256_hex(prev_hash + canonical_json(rec))
        self.conn.execute(
            "INSERT INTO assessments (id, assessed_at, domain, verdict, payload, evidence_record_hashes, prev_assessment_hash, record_hash) VALUES (?,?,?,?,?,?,?,?)",
            (aid, rec["assessed_at"], rec["domain"], verdict_text, canonical_json(payload),
             canonical_json(evidence_hashes), prev_hash, rh))
        self.conn.commit()
        return {"assessment_id": aid, "record_hash": rh}

    def assessment(self, assessment_id):
        row = self.conn.execute("SELECT * FROM assessments WHERE id=?", (assessment_id,)).fetchone()
        return dict(row) if row else None

    def assessments(self, domain=None):
        q = "SELECT * FROM assessments"
        args = []
        if domain:
            q += " WHERE domain=?"
            args.append(config.normalize_domain(domain))
        q += " ORDER BY rowid ASC"
        return [dict(r) for r in self.conn.execute(q, args).fetchall()]

    @staticmethod
    def _receipt_fingerprint(api_key: str) -> str:
        return sha256_hex("estcheck:receipt-delivery:v1:" + api_key)

    def _insert_receipt(self, receipt: dict, key_fingerprint: str | None) -> str:
        payload = canonical_json(receipt)
        evidence = receipt.get("evidence") or {}
        self.conn.execute(
            "INSERT INTO receipts (id, issued_at, domain, receipt_hash, signature, key_id,"
            " payload, signature_version, receipt_type, head_hash)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (receipt["receipt_id"], receipt["issued_at"], receipt["counterparty"]["domain"],
             receipt["receipt_hash"], receipt.get("signature", ""), receipt.get("key_id", ""),
             payload, int(receipt.get("signature_version") or 1),
             receipt.get("receipt_type") or "domain_evidence",
             evidence.get("head_hash")))
        if key_fingerprint is not None:
            self.conn.execute(
                "INSERT INTO receipt_delivery (receipt_id, key_fingerprint) VALUES (?,?)",
                (receipt["receipt_id"], key_fingerprint))
        return payload

    def store_receipt(self, receipt: dict, *, delivery_key: str | None = None) -> dict:
        with self.conn:
            self._insert_receipt(receipt, self._receipt_fingerprint(delivery_key) if delivery_key is not None else None)
            self.record_delivery_event(receipt["receipt_id"], "issued",
                                       channel="api" if delivery_key is not None else "local",
                                       api_key=delivery_key, commit=False)
        return {"receipt_id": receipt["receipt_id"], "receipt_hash": receipt["receipt_hash"]}

    def record_delivery_event(self, receipt_id: str, event_type: str, channel: str | None = None,
                              api_key: str | None = None, commit: bool = False) -> dict:
        """Record an issue or retrieval event.

        These are execution facts about EstCheck, not evidence about a
        counterparty, and they are not covered by any signature. They exist so
        that collection, issuance, delivery and decision times stay distinct.
        """
        if event_type not in ("issued", "retrieved"):
            raise ValueError("unknown delivery event type: " + str(event_type))
        event = {
            "id": uuid.uuid4().hex,
            "receipt_id": receipt_id,
            "event_type": event_type,
            "event_at": utcnow(),
            "channel": channel,
            "api_key_fingerprint": (self._receipt_fingerprint(api_key)
                                    if api_key is not None else None),
        }
        self.conn.execute(
            "INSERT INTO receipt_delivery_events (id, receipt_id, event_type, event_at,"
            " channel, api_key_fingerprint) VALUES (?,?,?,?,?,?)",
            (event["id"], receipt_id, event_type, event["event_at"], channel,
             event["api_key_fingerprint"]),
        )
        if commit:
            self.conn.commit()
        return event

    def delivery_events(self, receipt_id: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT id, receipt_id, event_type, event_at, channel, api_key_fingerprint"
            " FROM receipt_delivery_events WHERE receipt_id=? ORDER BY rowid ASC",
            (receipt_id,)).fetchall()
        return [dict(row) for row in rows]

    def issue_idempotent_receipt(self, api_key, request_key, domain, build, *, correction=None):
        # Build must only read stored observations and sign; no provider calls
        # or nested transactions while holding SQLite's write reservation.
        fingerprint = self._receipt_fingerprint(api_key)
        request_key_hash = sha256_hex("estcheck:receipt-request-key:v1:" + request_key)
        request = {"domain": domain, **(correction or {})}
        digest = sha256_hex("estcheck:receipt-request:v1:" + canonical_json(request))
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            credential = self.api_key(api_key)
            if credential is None:
                return 401, {"error": "valid API key required"}
            prior = self.conn.execute(
                "SELECT q.request_digest, r.payload FROM receipt_requests q "
                "JOIN receipts r ON r.id=q.receipt_id "
                "WHERE q.key_fingerprint=? AND q.request_key_hash=?",
                (fingerprint, request_key_hash),
            ).fetchone()
            if prior is not None:
                if prior["request_digest"] != digest:
                    return 409, {"error": "Idempotency-Key already used for a different receipt request"}
                return 200, prior["payload"].encode("utf-8")
            if self.usage_count(api_key, 60) >= credential["rate_limit_per_minute"]:
                return 429, {"error": "rate limit exceeded"}
            predecessor = None
            if correction is not None:
                # Never disclose receipts outside the active credential and requested domain.
                predecessor = self.conn.execute(
                    "SELECT r.id, r.receipt_hash FROM receipt_delivery d JOIN receipts r ON r.id=d.receipt_id "
                    "WHERE d.key_fingerprint=? AND r.domain=? AND r.id=?",
                    (fingerprint, domain, correction["supersedes_receipt_id"]),
                ).fetchone()
                if predecessor is None:
                    return 404, {"error": "receipt not found"}
                if self.conn.execute(
                    "SELECT 1 FROM receipt_corrections WHERE predecessor_id=?", (predecessor["id"],),
                ).fetchone() is not None:
                    return 409, {"error": "receipt already has a correction; use the current receipt"}
            if not self.observations(domain=domain, limit=1):
                return 404, {"error": "no observations on record; run a check before issuing a receipt"}
            if predecessor is None:
                receipt = build(self, domain)
            else:
                receipt = build(self, domain, correction={
                    "supersedes_receipt_id": predecessor["id"],
                    "supersedes_receipt_hash": predecessor["receipt_hash"],
                    "reason": correction["correction_reason"],
                })
            payload = self._insert_receipt(receipt, fingerprint)
            self.record_delivery_event(receipt["receipt_id"], "issued", channel="api",
                                       api_key=api_key, commit=False)
            if predecessor is not None:
                self.conn.execute(
                    "INSERT INTO receipt_corrections (predecessor_id, successor_id) VALUES (?,?)",
                    (predecessor["id"], receipt["receipt_id"]),
                )
            try:
                self.conn.execute(
                    "INSERT INTO receipt_requests (key_fingerprint, request_key_hash, request_digest, receipt_id) "
                    "VALUES (?,?,?,?)",
                    (fingerprint, request_key_hash, digest, receipt["receipt_id"]),
                )
            except sqlite3.IntegrityError:
                # Another writer reserved this idempotency key between our check
                # and our insert. The reservation that won owns the receipt.
                prior = self.conn.execute(
                    "SELECT q.request_digest, r.payload FROM receipt_requests q "
                    "JOIN receipts r ON r.id=q.receipt_id "
                    "WHERE q.key_fingerprint=? AND q.request_key_hash=?",
                    (fingerprint, request_key_hash),
                ).fetchone()
                if prior is None or prior["request_digest"] != digest:
                    return 409, {"error": "Idempotency-Key already used for a different receipt request"}
                return 200, prior["payload"].encode("utf-8")
            self._insert_usage(domain, "/v1/receipts", 201, api_key)
            return 201, payload.encode("utf-8")

    def delivered_receipt(self, receipt_id: str, api_key: str) -> str | None:
        row = self.conn.execute(
            "SELECT r.payload FROM receipts r JOIN receipt_delivery d ON d.receipt_id=r.id "
            "WHERE r.id=? AND d.key_fingerprint=? "
            "AND EXISTS (SELECT 1 FROM api_keys WHERE key=? AND active=1)",
            (receipt_id, self._receipt_fingerprint(api_key), api_key)).fetchone()
        return row["payload"] if row else None

    def receipts(self, domain=None) -> list:
        q = "SELECT * FROM receipts"
        args = []
        if domain:
            q += " WHERE domain=?"
            args.append(config.normalize_domain(domain))
        q += " ORDER BY rowid ASC"
        return [dict(r) for r in self.conn.execute(q, args).fetchall()]

    def verify_assessments(self, domain=None) -> dict:
        rows = self.assessments(domain)
        prev = "0" * 64
        for r in rows:
            rec = {"id": r["id"], "assessed_at": r["assessed_at"], "domain": r["domain"], "verdict": r["verdict"],
                   "payload": json.loads(r["payload"]), "evidence_record_hashes": json.loads(r["evidence_record_hashes"]),
                   "prev_assessment_hash": r["prev_assessment_hash"]}
            if r["prev_assessment_hash"] != prev or sha256_hex(r["prev_assessment_hash"] + canonical_json(rec)) != r["record_hash"]:
                return {"ok": False, "failed_at": r["id"]}
            prev = r["record_hash"]
        return {"ok": True, "checked": len(rows)}

    def health_class(self, source, since_hours=24) -> str:
        stats = self.source_health_stats(source=source, since_hours=since_hours)
        if not stats:
            return "not_yet_verified"
        s = stats[0]
        avail = s["availability"]
        if avail is None:
            return "not_yet_verified"
        if avail >= 0.99:
            return "healthy"
        if avail >= 0.5:
            return "degraded"
        if avail > 0:
            return "temporarily_unavailable"
        return "permanently_unavailable"

    def source_health_stats(self, source=None, since_hours=24):
        cutoff = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - since_hours * 3600))
        q = "SELECT source, COUNT(*) c, SUM(ok) ok, AVG(latency_ms) lat FROM source_health WHERE probed_at>=?"
        args = [cutoff]
        if source:
            q += " AND source=?"
            args.append(source)
        q += " GROUP BY source"
        rows = self.conn.execute(q, args).fetchall()
        out = []
        for r in rows:
            s = {"source": r["source"], "probes": r["c"], "successes": r["ok"] or 0,
                 "availability": round((r["ok"] or 0) / r["c"], 4) if r["c"] else None,
                 "avg_latency_ms": round(r["lat"], 1) if r["lat"] else None}
            out.append(s)
        return out

    def source_health_report(self, since_hours=24) -> list:
        report = []
        for s in self.source_health_stats(since_hours=since_hours):
            cls = self.health_class(s["source"], since_hours)
            report.append({**s, "health_class": cls})
        return report

    def backup(self, dest: Path):
        """Copy the ledger and the public half of its keyring.

        Records name the key that signed them. A backup that carries the
        database but not the public keys restores a ledger that can prove its
        hash chain but cannot authenticate a single record, which is not a
        recovered trust ledger. Only public keys are written here: the private
        signing key is deliberately not part of an ordinary backup file.
        """
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest_conn = sqlite3.connect(str(dest))
        try:
            with dest_conn:
                self.conn.backup(dest_conn)
        finally:
            dest_conn.close()
        (dest.parent / (dest.name + ".keys.json")).write_text(
            canonical_json(self.public_keyring_document()) + "\n")
        return str(dest)

    def public_keyring_document(self) -> dict:
        """Every public key needed to verify this ledger, and no private key."""
        keys = {}
        priv_path, pub_path = self.keys._paths()
        if pub_path.exists():
            keys[self.keys.key_id()] = pub_path.read_text()
        for path in sorted(self.keys._archive_dir().glob("*.pub.pem")):
            keys[path.name.split(".")[0]] = path.read_text()
        return {"format": "estcheck-public-keyring", "format_version": 1,
                "ledger_id": self.ledger_id(), "written_at": utcnow(),
                "active_key_id": self.keys.key_id() if pub_path.exists() else None,
                "public_keys": keys,
                "contains_private_key": False}

    def install_public_keyring(self, document: dict) -> dict:
        """Make a restored ledger able to verify history, not to sign new records."""
        installed = []
        active = document.get("active_key_id")
        for key_id, pem in (document.get("public_keys") or {}).items():
            if "PRIVATE KEY" in pem:
                raise ValueError("refusing to install a document that contains private key material")
            if key_id == active:
                target = self.keys.keys_dir / "collector_ed25519.pub.pem"
            else:
                target = self.keys._archive_dir() / f"{key_id}.pub.pem"
            target.write_text(pem)
            os.chmod(target, 0o644)
            installed.append(key_id)
        self.keys._pub = None
        return {"installed": installed, "active_key_id": active,
                "signing_capable": self.keys._signing_capable()}

    def backup_state(self) -> dict:
        head = self.last_record()
        anchor = self.last_anchor()
        return {"ledger_id": self.ledger_id(),
                "record_count": self.chain_head(),
                "head_hash": head["record_hash"] if head else "0" * 64,
                "receipt_count": self.conn.execute("SELECT COUNT(*) AS c FROM receipts").fetchone()["c"],
                "anchor": ({"chain_head": anchor["chain_head"], "head_hash": anchor["head_hash"],
                            "anchored_at": anchor["anchored_at"],
                            "format_version": anchor.get("format_version", 1)}
                           if anchor else None),
                "schema_version": SCHEMA_VERSION}

    @staticmethod
    def inspect_backup(path: Path) -> dict:
        """Verify a backup file without touching the live ledger."""
        path = Path(path)
        if not path.exists():
            return {"readable": False, "ok": False, "reason": "file not found"}
        conn = None
        try:
            conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            conn.row_factory = sqlite3.Row
            tables = {row["name"] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            if "observations" not in tables:
                return {"readable": True, "ok": False, "reason": "not an EstCheck ledger (no observations table)"}
            rows = conn.execute("SELECT " + OBSERVATION_COLUMNS +
                                " FROM observations ORDER BY rowid ASC").fetchall()
            prev = "0" * 64
            for row in rows:
                payload = strict_loads(row["payload"])
                neg = strict_loads(row["negative_evidence"]) if row["negative_evidence"] else None
                record = {"id": row["id"], "observed_at": row["observed_at"], "domain": row["domain"],
                          "source": row["source"], "fetch_method": row["fetch_method"],
                          "http_status": row["http_status"], "payload": payload,
                          "evidence_quality": row["evidence_quality"],
                          "provenance_class": row["provenance_class"],
                          "negative_evidence": neg, "schema_version": row["schema_version"],
                          "prev_hash": row["prev_hash"]}
                if row["prev_hash"] != prev or observation_hash(record) != row["record_hash"]:
                    return {"readable": True, "ok": False, "record_count": len(rows),
                            "reason": "hash chain does not verify inside the backup",
                            "failed_at": row["id"]}
                prev = row["record_hash"]
            ledger_ids = conn.execute(
                "SELECT record_hash FROM observations ORDER BY rowid ASC LIMIT 1").fetchone()
            return {"readable": True, "ok": True,
                    "record_count": len(rows),
                    "head_hash": prev,
                    "ledger_id": ledger_identity(ledger_ids["record_hash"] if ledger_ids else "0" * 64)}
        except Exception as exc:
            return {"readable": True, "ok": False, "reason": f"unreadable backup: {type(exc).__name__}"}
        finally:
            if conn is not None:
                conn.close()

    def restore(self, src: Path, allow_rollback: bool = False) -> dict:
        """Restore a backup without destroying the current state first.

        The backup is inspected, staged, and compared against the live ledger
        before anything is replaced. A restore that loses authenticated history
        is refused unless explicitly authorised, and the previous database is
        always preserved on disk.
        """
        from . import trust as trust_module
        src = Path(src)
        if not src.exists():
            raise FileNotFoundError(src)
        if src.resolve() == Path(self.db_path).resolve():
            return {"ok": False, "status": trust_module.STATUS_INVALID_INPUT,
                    "reason": "source is the live ledger; a restore needs a separate copy of it",
                    "restored": False, "src": str(src), "live": str(self.db_path)}
        before = self.backup_state()
        inspection = self.inspect_backup(src)
        if not inspection.get("ok"):
            return {"ok": False, "status": trust_module.STATUS_INTEGRITY_FAILURE,
                    "reason": "backup failed validation; live ledger left untouched",
                    "inspection": inspection, "restored": False}
        if inspection.get("ledger_id") != before["ledger_id"] and before["record_count"]:
            return {"ok": False, "status": trust_module.STATUS_INVALID_INPUT,
                    "reason": "backup belongs to a different ledger", "restored": False,
                    "inspection": inspection, "expected_ledger_id": before["ledger_id"]}
        regression = inspection["record_count"] < before["record_count"]
        if regression and not allow_rollback:
            return {"ok": False, "status": trust_module.STATUS_INTEGRITY_FAILURE,
                    "reason": "rollback refused: backup holds fewer records than the live ledger",
                    "restored": False, "rollback": True, "rollback_state": "refused",
                    "inspection": inspection,
                    "records_before": before["record_count"],
                    "records_in_backup": inspection["record_count"],
                    "hint": "re-run with --allow-rollback to record an authorised recovery"}
        snapshot = self._snapshot_current()
        self.conn.close()
        import shutil
        shutil.copy2(src, self.db_path)
        keyring_path = src.parent / (src.name + ".keys.json")
        keyring = None
        if keyring_path.exists():
            keyring = self.install_public_keyring(json.loads(keyring_path.read_text()))
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False, timeout=10)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA busy_timeout=10000")
        self._migrate()
        self.conn.commit()
        after = self.verify_chain()
        result = {**after, "restored": True, "inspection": inspection,
                  "records_before": before["record_count"],
                  "records_after": self.chain_head(),
                  "pre_restore_snapshot": snapshot,
                  "public_keyring": keyring,
                  "signing_capable": self.keys._signing_capable(),
                  "authorised_rollback": bool(regression and allow_rollback)}
        if regression:
            result["ok"] = False
            result["status"] = trust_module.STATUS_INTEGRITY_FAILURE
            result["rollback"] = True
            result["reason"] = "restored an older state under explicit authorisation"
        return result

    def _snapshot_current(self) -> str:
        stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        target = Path(str(self.db_path) + f".pre-restore-{stamp}.db")
        dest = sqlite3.connect(str(target))
        try:
            with dest:
                self.conn.backup(dest)
        finally:
            dest.close()
        return str(target)

    def integrity_state(self, max_age_seconds: int = 300, refresh: bool = False) -> dict:
        """Cached chain verification with explicit freshness.

        A cached result describes the head it actually verified and nothing more. It
        is discarded when the chain moved, when the ledger identity changed or when
        the record count disagrees, because reusing it would report integrity for a
        chain that was never checked -- which is exactly the state a restored
        snapshot arrives in.
        """
        if not refresh:
            cached = self.get_meta("integrity_state")
            if cached:
                try:
                    state = json.loads(cached)
                except ValueError:
                    state = None
                if state and self._cache_describes_current_chain(state):
                    age = time.time() - float(state.get("checked_at_epoch", 0))
                    state["age_seconds"] = round(age, 1)
                    state["fresh"] = age <= max_age_seconds
                    state["signing_capable"] = self.keys._signing_capable()
                    return state
        result = self.verify_chain()
        state = {
            "ok": bool(result.get("ok")),
            "status": result.get("status"),
            "checked_at": utcnow(),
            "checked_at_epoch": time.time(),
            "checked": result.get("checked"),
            "head_hash": result.get("head_hash"),
            "ledger_id": result.get("ledger_id"),
            "chain_authenticated": result.get("chain_authenticated"),
            "signing_capable": result.get("signing_capable"),
            "reason": result.get("reason"),
            "unsigned_records": result.get("unsigned_records"),
            "unsigned_after_signing": result.get("unsigned_after_signing"),
            "legacy_unsigned_records": result.get("legacy_unsigned_records"),
            "fully_authenticated": result.get("fully_authenticated"),
            "anchors_valid": result.get("anchors_valid"),
            "age_seconds": 0.0,
            "fresh": True,
        }
        self.set_meta("integrity_state", canonical_json(state))
        return state

    def activate_signing(self, authorization: str) -> dict:
        """The explicit transition from verify-only recovery to operational signing.

        A restored environment holds public keys and nothing else, so it cannot
        extend history. Making it operational requires the private key to be put
        in place by whoever is authorised to hold it, and requires a stated
        authorisation. This records the transition instead of performing one
        silently, and it cannot create a key.
        """
        state = self.keys.custody_state()
        priv_path, pub_path = self.keys._paths()
        if not isinstance(authorization, str) or len(authorization.strip()) < 8:
            return {"ok": False, "status": "refused",
                    "reason": "an explicit authorisation reference is required to activate signing",
                    "custody_state": state}
        if state == "verify_only" and not priv_path.exists():
            self._record_key_event("activation_refused", "", authorization,
                                   "private key is not present; verify-only custody retained")
            return {"ok": False, "status": "verify_only",
                    "reason": ("this keyring holds public keys only. Place the private signing key at"
                               " " + str(priv_path) + " from its authorised custody location, then"
                               " re-run activation. No key was created."),
                    "custody_state": state, "public_key_path": str(pub_path)}
        if state not in ("signing", "absent"):
            return {"ok": False, "status": "unavailable", "reason": "signing backend unavailable",
                    "custody_state": state}
        if state == "absent":
            return {"ok": False, "status": "absent",
                    "reason": "no key exists; generate one deliberately rather than by recovery",
                    "custody_state": state}
        self.keys.ensure_keypair()
        if not self.keys._signing_capable():
            return {"ok": False, "status": "verify_only", "custody_state": self.keys.custody_state(),
                    "reason": "private key present but not loadable"}
        self._record_key_event("activation", self.keys.key_id(), authorization,
                               "signing activated from an authorised custody location")
        return {"ok": True, "status": "signing", "custody_state": self.keys.custody_state(),
                "key_id": self.keys.key_id(), "authorization_recorded": True}


    def _record_key_event(self, event: str, key_id: str, authorization: str, detail: str) -> dict:
        record = {"id": uuid.uuid4().hex, "at": utcnow(), "event": event,
                  "key_id": key_id, "authorization_hash": sha256_hex(str(authorization)),
                  "detail": detail}
        self.conn.execute(
            "INSERT INTO key_events (id, at, event, key_id, authorization_hash, detail)"
            " VALUES (?,?,?,?,?,?)",
            (record["id"], record["at"], event, key_id, record["authorization_hash"], detail))
        self.conn.commit()
        return record


    def key_events(self, limit=100) -> list[dict]:
        return [dict(row) for row in self.conn.execute(
            "SELECT id, at, event, key_id, authorization_hash, detail FROM key_events"
            " ORDER BY at ASC LIMIT ?", (limit,)).fetchall()]


    def _cache_describes_current_chain(self, state: dict) -> bool:
        last = self.last_record()
        current_head = last["record_hash"] if last else None
        return (state.get("head_hash") == current_head
                and int(state.get("checked") or 0) == int(self.chain_head() or 0)
                and state.get("ledger_id") == self.ledger_id())

    def integrity_blocks_issuance(self, max_age_seconds: int = 300,
                                  refresh: bool = True) -> tuple[bool, dict]:
        """Gate artifact issuance on a freshly verified ledger.

        A cached result is adequate for a health probe but not for producing a
        new authenticated artifact: a ledger can break in the seconds after a
        successful check. Issuance therefore reverifies by default.
        """
        state = self.integrity_state(max_age_seconds=max_age_seconds, refresh=refresh)
        blocked = not (state.get("ok") and state.get("fresh") and state.get("signing_capable"))
        return blocked, state


_WRITE_METHODS = (
    "append_observation", "store_content", "delete_content", "store_assertions",
    "record_change", "record_retrieval_attempt", "store_attestation",
    "mark_attestation", "store_challenge", "update_challenge", "create_monitor",
    "add_monitor_event", "record_monitor_delivery", "record_anchor_timestamp",
    "start_collection_run", "finish_collection_run",
    "ensure_tenant", "upsert_entity", "add_relationship", "add_correction",
    "record_outcome", "add_api_key", "revoke_api_key", "log_usage",
)


def _serialize_writes(cls):
    """One connection, one write lock.

    SQLite with check_same_thread=False lets several threads share the
    connection, but a chain append reads the previous head and then writes. Two
    concurrent appends can therefore link to the same predecessor, silently
    forking the chain. Every write method takes this lock, so the head read and
    the insert are one critical section and the keypair is never generated by
    two threads at once.
    """
    for name in _WRITE_METHODS:
        method = getattr(cls, name, None)
        if method is None or getattr(method, "_write_serialized", False):
            continue

        def make(fn):
            def wrapper(self, *args, **kwargs):
                with self._write_lock:
                    return fn(self, *args, **kwargs)
            wrapper._write_serialized = True
            wrapper.__name__ = fn.__name__
            return wrapper

        setattr(cls, name, make(method))
    return cls


_serialize_writes(Ledger)
