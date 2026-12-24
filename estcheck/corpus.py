"""Portable preservation of the accumulated commercial observation corpus.

A ledger database on one filesystem is not preserved. This module produces a
portable corpus directory, a signed manifest that binds every file and every
count, and a restore path that rebuilds the corpus into a fresh ledger so the
chain, signatures and record hashes can be re-verified without the original
machine.

It deliberately excludes material that is not evidence: API keys, usage logs,
delivery fingerprints, receipts scoped to private buyers and case-control
events. Those are not part of the public observation corpus and are not needed
to verify it.

The manifest is signed by the collector key, but a verifier must supply the
public key out of band. A corpus that carries its own key establishes internal
consistency only; it cannot establish who issued it. That refusal to self-anchor
is the same rule the clean-room verifier follows.
"""

import json
import uuid
from pathlib import Path

from . import config, trust
from .ledger import Ledger, canonical_json, observation_hash
from .trust import sha256_hex

CORPUS_VERSION = 1
MANIFEST_NAME = "manifest.json"
CORPUS_NAME = "corpus.json"
ANCHORS_NAME = "anchors.json"
SIGNATURE_NAME = "manifest.sig.json"
PUBLIC_KEY_NAME = "public_key.pem"
README_NAME = "RESTORE.md"

EXPORTED_TABLES = (
    "observations", "content_objects", "commercial_assertions", "commercial_changes",
    "retrieval_attempts", "collection_runs", "entities", "relationships",
    "attestations", "domain_challenges", "anchors",
)

OBSERVATION_FIELDS = (
    "id", "observed_at", "domain", "source", "fetch_method", "http_status", "payload",
    "evidence_quality", "provenance_class", "negative_evidence", "schema_version",
    "prev_hash", "record_hash", "signature", "key_id", "signature_scheme",
)


def _rows(ledger, table):
    if table == "observations":
        cursor = ledger.conn.execute(
            "SELECT " + ", ".join(OBSERVATION_FIELDS) + " FROM observations ORDER BY rowid ASC")
    elif table == "anchors":
        cursor = ledger.conn.execute("SELECT * FROM anchors ORDER BY rowid ASC")
    else:
        cursor = ledger.conn.execute(f"SELECT * FROM {table} ORDER BY rowid ASC")
    return [dict(row) for row in cursor.fetchall()]


def _counts(tables):
    return {name: len(rows) for name, rows in tables.items()}


def export_corpus(ledger, out_dir, *, include_content=True) -> dict:
    """Write a portable corpus directory and a signed manifest."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    tables = {name: _rows(ledger, name) for name in EXPORTED_TABLES}

    if not include_content:
        for row in tables.get("content_objects", []):
            row["body"] = None
            row["availability"] = "digest_only"

    chain = ledger.verify_chain()
    head_row = ledger.last_record()
    payload = {
        "corpus_version": CORPUS_VERSION,
        "ledger_id": ledger.ledger_id(),
        "format_version": 2,
        "exported_at": config.utcnow(),
        "head_hash": head_row["record_hash"] if head_row else "0" * 64,
        "head_count": len(tables["observations"]),
        "tables": tables,
        "excluded": ["api_keys", "usage_log", "receipt_requests", "receipt_delivery",
                     "receipt_delivery_events", "case_events", "assessments", "receipts"],
        "exclusion_reason": ("credentials, buyer-scoped receipts and case-control records are "
                             "not part of the observation corpus and are not needed to verify it"),
    }
    corpus_path = out / CORPUS_NAME
    corpus_path.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True),
                           encoding="utf-8")
    (out / ANCHORS_NAME).write_text(
        json.dumps(tables.get("anchors", []), ensure_ascii=False, sort_keys=True),
        encoding="utf-8")
    public_pem = ledger.keys.public_key_pem()
    (out / PUBLIC_KEY_NAME).write_text(public_pem, encoding="utf-8")

    files = {}
    for name in (CORPUS_NAME, ANCHORS_NAME, PUBLIC_KEY_NAME):
        data = (out / name).read_bytes()
        files[name] = {"sha256": sha256_hex(data.decode("utf-8")), "bytes": len(data)}

    manifest = {
        "corpus_version": CORPUS_VERSION,
        "ledger_id": payload["ledger_id"],
        "created_at": payload["exported_at"],
        "head_hash": payload["head_hash"],
        "head_count": payload["head_count"],
        "counts": {name: len(rows) for name, rows in tables.items()},
        "files": files,
        "chain_verifies_at_export": bool(chain.get("ok")),
        "chain_properties": {key: chain.get(key) for key in
                             ("hash_chain_valid", "fully_authenticated", "head_hash")},
    }
    statement_digest = sha256_hex(canonical_json(manifest))
    signature = None
    key_id = None
    if ledger.keys.available and ledger.keys.ensure_keypair():
        signature, key_id = trust.sign_artifact(
            ledger.keys, trust.ARTIFACT_CORPUS_MANIFEST, statement_digest)
    (out / MANIFEST_NAME).write_text(json.dumps(manifest, ensure_ascii=False, sort_keys=True),
                                     encoding="utf-8")
    (out / SIGNATURE_NAME).write_text(json.dumps({
        "statement_digest": statement_digest,
        "signature": signature,
        "key_id": key_id,
        "signature_version": trust.SIGNATURE_V2,
        "artifact": trust.ARTIFACT_CORPUS_MANIFEST,
    }, indent=2, sort_keys=True), encoding="utf-8")
    (out / README_NAME).write_text(_restore_instructions(manifest), encoding="utf-8")
    return {"directory": str(out), "manifest": manifest, "signature": signature,
            "key_id": key_id, "statement_digest": statement_digest}


def _restore_instructions(manifest) -> str:
    return f"""# Corpus recovery

Corpus version {manifest['corpus_version']}; ledger `{manifest['ledger_id']}`;
head `{manifest['head_hash']}`; records `{manifest['head_count']}`.

1. Obtain `public_key.pem` through a channel independent of this directory.
2. Verify the manifest and every file digest:

   `python3 ledger.py corpus verify <this-dir> --public-key public_key.pem`

   Without `--public-key` the result is internal consistency only and is
   reported as `unknown_issuer`.
3. Restore into a fresh ledger and re-verify the chain:

   `python3 ledger.py corpus restore <this-dir> --dest <new-empty-dir> --public-key public_key.pem`

4. Reconstruct history, e.g.:

   `ESTCHECK_HOME=<new-empty-dir> python3 ledger.py history <domain> --at <instant>`

A corpus that only verifies against its own embedded key proves the files were
not altered after export. It does not prove who exported them.
"""


def verify_corpus(path, *, public_key_pem=None, expected_head=None) -> dict:
    """Verify a corpus directory without trusting its embedded key."""
    root = Path(path)
    problems = []
    try:
        manifest = json.loads((root / MANIFEST_NAME).read_text(encoding="utf-8"))
        corpus = json.loads((root / CORPUS_NAME).read_text(encoding="utf-8"))
        anchors = json.loads((root / ANCHORS_NAME).read_text(encoding="utf-8"))
        signature_block = json.loads((root / SIGNATURE_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"ok": False, "problems": [f"unreadable corpus: {exc}"],
                "mode": trust.MODE_UNKNOWN_ISSUER}

    file_checks = {}
    for name, expected in (manifest.get("files") or {}).items():
        try:
            data = (root / name).read_bytes()
        except OSError:
            file_checks[name] = {"present": False, "digest_matches": False}
            problems.append(f"missing file: {name}")
            continue
        matches = sha256_hex(data.decode("utf-8")) == expected.get("sha256")
        file_checks[name] = {"present": True, "digest_matches": matches,
                             "bytes": len(data),
                             "expected_bytes": expected.get("bytes")}
        if not matches:
            problems.append(f"digest mismatch: {name}")

    counts = {name: len(rows) for name, rows in (corpus.get("tables") or {}).items()}
    counts_match = counts == (manifest.get("counts") or {})
    if not counts_match:
        problems.append("table counts do not match the manifest")

    head_hash = corpus.get("head_hash")
    head_matches = head_hash == manifest.get("head_hash")
    if not head_matches:
        problems.append("corpus head hash does not match the manifest")

    statement_digest = sha256_hex(canonical_json(manifest))
    signature_valid = False
    if signature_block.get("statement_digest") != statement_digest:
        problems.append("manifest statement digest does not match")
    elif public_key_pem:
        from cryptography.hazmat.primitives import serialization
        try:
            pub = serialization.load_pem_public_key(public_key_pem.encode())
            signature_valid = trust.verify_artifact(
                pub, trust.ARTIFACT_CORPUS_MANIFEST, statement_digest,
                signature_block.get("signature") or "",
                int(signature_block.get("signature_version") or trust.SIGNATURE_V1))
        except (ValueError, TypeError):
            signature_valid = False
        if not signature_valid:
            problems.append("manifest signature does not verify under the supplied key")
    else:
        problems.append("no external public key supplied: issuer cannot be established")

    chain = _recompute_chain(corpus.get("tables", {}).get("observations") or [],
                             public_key_pem=public_key_pem)
    if not chain["hash_chain_valid"]:
        problems.append("recomputed hash chain is broken")
    if chain["head_hash"] != head_hash:
        problems.append("recomputed head hash differs from the manifest")
    if expected_head and head_hash != expected_head:
        problems.append("corpus head does not match the externally known head")

    ok = bool(not problems and signature_valid and chain["hash_chain_valid"])
    return {
        "ok": ok,
        "mode": (trust.MODE_EXTERNAL if public_key_pem else trust.MODE_UNKNOWN_ISSUER),
        "ledger_id": corpus.get("ledger_id"),
        "created_at": manifest.get("created_at"),
        "head_hash": head_hash,
        "head_count": manifest.get("head_count"),
        "counts": counts,
        "counts_match": counts_match,
        "file_checks": file_checks,
        "signature_valid": signature_valid,
        "chain": chain,
        "anchors_present": len(anchors),
        "problems": problems,
        "establishes": (["the exported bytes are the bytes described by the manifest",
                         "the records link into one hash chain with these signatures",
                         "the corpus is internally consistent and untruncated relative to its manifest"]
                        if ok else []),
        "does_not_establish": [
            "that any observation is true because it is signed",
            "that nothing was deleted before export, without an external head commitment",
            "that the exporter was authorised, when no external key is supplied",
        ],
        "limitations": [
            "manifest counts detect truncation only relative to the manifest itself",
            "an external head commitment or published anchor is required to detect a wholly re-forged corpus",
        ],
    }


def _recompute_chain(rows, *, public_key_pem=None) -> dict:
    from cryptography.hazmat.primitives import serialization
    pub = None
    if public_key_pem:
        try:
            pub = serialization.load_pem_public_key(public_key_pem.encode())
        except (ValueError, TypeError):
            pub = None
    prev = "0" * 64
    signed = 0
    bad = 0
    ordered = rows
    for index, row in enumerate(ordered):
        record = {key: row.get(key) for key in OBSERVATION_FIELDS if key != "signature_scheme"}
        record["payload"] = json.loads(record["payload"]) if isinstance(record["payload"], str) else record["payload"]
        record["negative_evidence"] = (json.loads(record["negative_evidence"])
                                       if isinstance(record.get("negative_evidence"), str)
                                       else record.get("negative_evidence"))
        if observation_hash(record) != row.get("record_hash"):
            bad += 1
        if row.get("prev_hash") != prev:
            bad += 1
        if pub is not None and row.get("signature"):
            if trust.verify_artifact(pub, trust.ARTIFACT_OBSERVATION, row["record_hash"],
                                     row["signature"],
                                     int(row.get("signature_scheme") or trust.SIGNATURE_V1)):
                signed += 1
        prev = row.get("record_hash") or prev
    return {"hash_chain_valid": bad == 0,
            "problems": bad,
            "records": len(ordered),
            "head_hash": prev,
            "signatures_verified": signed}


def restore_corpus(path, dest_dir, *, public_key_pem=None) -> dict:
    """Rebuild the exported corpus into an empty ledger and re-verify it."""
    root = Path(path)
    dest = Path(dest_dir)
    dest.mkdir(parents=True, exist_ok=True)
    if any(dest.iterdir()):
        raise ValueError("restore destination must be empty")
    corpus = json.loads((root / CORPUS_NAME).read_text(encoding="utf-8"))
    tables = corpus.get("tables") or {}
    ledger = Ledger(db_path=dest / config.DB_NAME, keys_dir=dest / config.KEYS_DIR)
    try:
        for row in tables.get("observations", []):
            ledger.conn.execute(
                "INSERT INTO observations (" + ", ".join(OBSERVATION_FIELDS) + ") VALUES (" +
                ",".join("?" for _ in OBSERVATION_FIELDS) + ")",
                [row.get(field) for field in OBSERVATION_FIELDS])
        for table in ("content_objects", "commercial_assertions", "commercial_changes",
                      "retrieval_attempts", "collection_runs", "entities", "relationships",
                      "attestations", "domain_challenges", "anchors"):
            rows = tables.get(table) or []
            if not rows:
                continue
            columns = list(rows[0].keys())
            ledger.conn.executemany(
                f"INSERT INTO {table} (" + ", ".join(columns) + ") VALUES (" +
                ",".join("?" for _ in columns) + ")",
                [[row.get(c) for c in columns] for row in rows])
        ledger.conn.commit()
        verification = ledger.verify_chain(public_key_pem=public_key_pem)
        return {
            "ok": bool(verification.get("ok")),
            "destination": str(dest),
            "observations": len(tables.get("observations") or []),
            "content_objects": len(tables.get("content_objects") or []),
            "assertions": len(tables.get("commercial_assertions") or []),
            "changes": len(tables.get("commercial_changes") or []),
            "chain": {key: verification.get(key) for key in
                      ("ok", "hash_chain_valid", "fully_authenticated", "reason")},
            "note": ("the restored ledger is the exported corpus; verifying it proves the chain "
                     "and signatures survived the move, not that the observations were true"),
        }
    finally:
        ledger.close()
