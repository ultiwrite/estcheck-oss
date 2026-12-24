import calendar
import json
import subprocess
import time
from pathlib import Path

from . import config, trust
from .ledger import (Ledger, anchor_claims, anchor_statement, canonical_json,
                     sha256_hex, utcnow)

OTS_STATES = ["local_stamp_request", "submitted", "calendar_accepted", "proof_retrieved", "independently_verified"]
OTS_TRANSITIONS = {
    "local_stamp_request": ["submitted"],
    "submitted": ["calendar_accepted", "local_stamp_request"],
    "calendar_accepted": ["proof_retrieved", "submitted"],
    "proof_retrieved": ["independently_verified", "calendar_accepted"],
    "independently_verified": [],
}
PENDING_STATES = {"local_stamp_request", "submitted", "calendar_accepted", "proof_retrieved"}

ANCHOR_FORMAT = "estcheck-anchor"


def _git(repo: Path, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)


def ots_transition(current: str, new: str) -> bool:
    return new in OTS_TRANSITIONS.get(current, [])


def is_externally_anchored(ots_state: str) -> bool:
    return ots_state == "independently_verified"


def log_key_rotation(repo: Path, rotation: dict) -> None:
    (repo / "keys").mkdir(parents=True, exist_ok=True)
    with open(repo / "keys" / "rotations.log", "a") as f:
        f.write(canonical_json({"logged_at": utcnow(), **rotation}) + "\n")


def _head_document(row: dict) -> dict:
    return {
        "format": ANCHOR_FORMAT,
        "format_version": int(row.get("format_version") or 1),
        "date": row["anchored_at"][:10],
        "ledger_id": json.loads(row["statement"])["ledger_id"] if row.get("statement") else None,
        "chain_head_records": int(row["chain_head"]),
        "anchored_at": row["anchored_at"],
        "head_hash": row["head_hash"],
        "previous_anchor_hash": row.get("previous_anchor_hash"),
        "statement": row.get("statement"),
        "statement_hash": row.get("statement_hash"),
        "signature_ed25519": row["signature"],
        "key_id": row["key_id"],
        "authenticated_fields": (["ledger_id", "chain_head", "head_hash", "anchored_at",
                                  "previous_anchor_hash", "format_version"]
                                 if int(row.get("format_version") or 1) >= 2 else ["head_hash"]),
    }


def publish_anchor(ledger: Ledger, repo_path=None) -> dict:
    repo = Path(repo_path) if repo_path else config.anchor_dir() / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    if not (repo / ".git").exists():
        _git(repo, "init", "-q")
        _git(repo, "config", "user.email", "collector@estcheck.local")
        _git(repo, "config", "user.name", "EstCheck Collector")
    head = ledger.chain_head()
    last = ledger.last_record()
    head_hash = last["record_hash"] if last else "0" * 64
    anchor_row = ledger.add_anchor(head, head_hash, ["local-git:" + str(repo), "ots:pending"])
    row = ledger.last_anchor()
    doc = _head_document(row)
    pub = ledger.keys.public_key_pem()
    (repo / "public_key.pem").write_text(pub)
    (repo / f"heads/{doc['date']}.json").parent.mkdir(parents=True, exist_ok=True)
    (repo / f"heads/{doc['date']}.json").write_text(json.dumps(doc, indent=2) + "\n")
    ots_req = {
        "file": f"heads/{doc['date']}.json",
        "digest_sha256": sha256_hex((repo / f"heads/{doc['date']}.json").read_text()),
        "status": "pending_ots_stamp",
        "ots_state": "local_stamp_request",
        "externally_anchored": False,
        "note": "OpenTimestamps stamp requires an OTS calendar; file carries the digest to be stamped. "
                "Only ots_state=independently_verified may be called externally anchored.",
    }
    (repo / f"heads/{doc['date']}.ots.json").write_text(json.dumps(ots_req, indent=2) + "\n")
    (repo / "heads/latest.json").write_text(json.dumps(doc, indent=2) + "\n")
    _git(repo, "add", "-A")
    commit = _git(repo, "commit", "-q", "-m", f"anchor {doc['date']} head={head_hash[:16]} records={head}")
    if commit.returncode != 0 and "nothing to commit" not in (commit.stdout + commit.stderr):
        raise RuntimeError(f"anchor commit failed: {commit.stderr}")
    with open(config.home() / config.ANCHORS_LOG, "a") as f:
        f.write(canonical_json({"anchored_at": doc["anchored_at"], "chain_head": head,
                               "head_hash": head_hash, "statement_hash": row.get("statement_hash"),
                               "signature": row["signature"], "key_id": row["key_id"],
                               "ledger_id": doc["ledger_id"], "repo": str(repo)}) + "\n")
    return {"anchor_id": anchor_row["id"], "date": doc["date"], "chain_head": head,
            "head_hash": head_hash, "signature": row["signature"], "key_id": row["key_id"],
            "format_version": doc["format_version"], "statement_hash": row.get("statement_hash"),
            "externally_anchored": False, "repo": str(repo)}


def verify_published_head(doc: dict, pub) -> dict:
    """Verify a published anchor document with an externally supplied key."""
    version = int(doc.get("format_version") or 1)
    result = {"format_version": version, "signature_ok": False, "authenticated_fields": ["head_hash"]}
    if version >= 2:
        statement = doc.get("statement")
        if not isinstance(statement, str):
            return {**result, "reason": "anchor document has no signed statement"}
        digest = sha256_hex(statement)
        if doc.get("statement_hash") != digest:
            return {**result, "reason": "anchor statement hash does not match its statement"}
        result["authenticated_fields"] = ["ledger_id", "chain_head", "head_hash", "anchored_at",
                                          "previous_anchor_hash", "format_version"]
        result["signature_ok"] = trust.verify_artifact(pub, trust.ARTIFACT_ANCHOR, digest,
                                                       doc.get("signature_ed25519", ""),
                                                       trust.SIGNATURE_V2)
        result["ledger_id"] = json.loads(statement).get("ledger_id")
    else:
        result["signature_ok"] = trust.verify_artifact(pub, trust.ARTIFACT_ANCHOR,
                                                       doc.get("head_hash", ""),
                                                       doc.get("signature_ed25519", ""),
                                                       trust.SIGNATURE_V1)
    result["ok"] = result["signature_ok"]
    if not result["ok"]:
        result.setdefault("reason", "anchor signature does not verify")
    return result


def anchor_lapse_alarm(ledger: Ledger, max_age_hours: float = 26.0, now: float | None = None) -> dict:
    """Report anchor freshness using only authenticated anchor information.

    An anchor whose signature does not verify, whose timestamp is in the future,
    or whose head no longer covers the ledger cannot clear the alarm.
    """
    now = now if now is not None else time.time()
    last = ledger.last_anchor()
    if last is None:
        return {"alarm": True, "reason": "no anchor has ever been published", "head_matches": False}
    from .ledger import anchor_claims
    claims = anchor_claims(last)
    version = trust.SIGNATURE_V2 if int(last.get("format_version") or 1) >= 2 else trust.SIGNATURE_V1
    pub = ledger.keys.keyring().get(last["key_id"])
    if pub is None:
        return {"alarm": True, "reason": "last anchor references a key this system does not hold",
                "last_anchor": last["anchored_at"], "head_matches": False}
    if not trust.verify_artifact(pub, trust.ARTIFACT_ANCHOR, anchor_statement(last),
                                 last["signature"], version):
        return {"alarm": True, "reason": "last anchor row fails signature verification",
                "last_anchor": last["anchored_at"], "head_matches": False}
    if not claims.get("authenticated"):
        return {"alarm": True, "head_matches": ledger.chain_head() == int(last["chain_head"]),
                "reason": "last anchor uses the legacy format, whose timestamp is unauthenticated; "
                          "publish a version 2 anchor",
                "last_anchor": last["anchored_at"], "timestamp_authenticated": False,
                "timestamp_trust": "local metadata: version 1 signs only the head hash"}
    for field in ("chain_head", "head_hash", "anchored_at"):
        if str(claims.get(field)) != str(last.get(field)):
            return {"alarm": True, "head_matches": False,
                    "reason": f"last anchor column '{field}' disagrees with its signed statement",
                    "last_anchor": last["anchored_at"], "timestamp_authenticated": False}
    if claims.get("ledger_id") != ledger.ledger_id():
        return {"alarm": True, "head_matches": False,
                "reason": "last anchor belongs to a different ledger identity",
                "last_anchor": last["anchored_at"], "timestamp_authenticated": True}
    try:
        stamped = calendar.timegm(time.strptime(claims["anchored_at"], "%Y-%m-%dT%H:%M:%SZ"))
    except (TypeError, ValueError):
        return {"alarm": True, "reason": "last anchor has an unparseable timestamp",
                "last_anchor": last["anchored_at"], "head_matches": False}
    age_hours = (now - stamped) / 3600.0
    head_matches = ledger.chain_head() == int(claims["chain_head"])
    unanchored = max(0, ledger.chain_head() - int(claims["chain_head"]))
    base = {"last_anchor": claims["anchored_at"], "age_hours": round(age_hours, 2),
            "head_matches": head_matches, "unanchored_records": unanchored,
            "timestamp_authenticated": True,
            "timestamp_trust": "authenticated anchor statement"}
    if age_hours < -1.0:
        return {"alarm": True, "reason": f"last anchor {claims['anchored_at']} is dated in the future", **base}
    if age_hours > max_age_hours:
        return {"alarm": True, "reason": f"last anchor {claims['anchored_at']} is {age_hours:.1f}h old (> {max_age_hours}h)", **base}
    return {"alarm": False, **base}


COMMITMENT_FORMAT = "estcheck-anchor-commitment"
COMMITMENT_VERSION = 1
COMMITMENT_SIGNED_FIELDS = ("commitment_signature", "commitment_key_id", "commitment_signature_version")


def commitment_body(commitment: dict) -> dict:
    return {k: v for k, v in commitment.items() if k not in COMMITMENT_SIGNED_FIELDS}


def build_commitment(ledger: Ledger, row: dict, *, export_sha256: str | None = None,
                     scope: str = "operator_ledger") -> dict:
    """The published artifact an external timestamp binds.

    Two signatures and no secrets: the anchor statement this ledger already
    signed, plus a signature over the whole document so a third party cannot
    graft a different export digest or observation count onto a real anchor.
    """
    claims = anchor_claims(row)
    first = ledger.conn.execute(
        "SELECT observed_at FROM observations ORDER BY rowid ASC LIMIT 1").fetchone()
    last = ledger.conn.execute(
        "SELECT observed_at FROM observations ORDER BY rowid DESC LIMIT 1").fetchone()
    commitment = {
        "format": COMMITMENT_FORMAT,
        "format_version": COMMITMENT_VERSION,
        "scope": scope,
        "ledger_id": claims.get("ledger_id"),
        "chain_head": int(claims.get("chain_head") or row["chain_head"]),
        "head_hash": claims.get("head_hash") or row["head_hash"],
        "anchored_at": claims.get("anchored_at") or row["anchored_at"],
        "previous_anchor_hash": claims.get("previous_anchor_hash"),
        "statement": row.get("statement"),
        "statement_hash": row.get("statement_hash"),
        "anchor_signature": row.get("signature"),
        "anchor_key_id": row.get("key_id"),
        "observation_count": int(row["chain_head"]),
        "first_observed_at": first["observed_at"] if first else None,
        "last_observed_at": last["observed_at"] if last else None,
        "export_sha256": export_sha256,
        "establishes": [
            "this ledger signed this chain position at this statement time",
            "a timestamp authority observed these exact bytes (see the companion token)",
        ],
        "does_not_establish": [
            "that any single observation is factually accurate",
            "that the operator published every commitment it produced",
        ],
    }
    body = commitment_body(commitment)
    digest = sha256_hex(canonical_json(body))
    commitment["commitment_signature_version"] = trust.SIGNATURE_V2
    commitment["commitment_key_id"] = ledger.keys.key_id()
    commitment["commitment_signature"] = ledger.keys.sign(
        trust.signing_digest(trust.ARTIFACT_ANCHOR_COMMITMENT, trust.SIGNATURE_V2, digest))
    return commitment


def verify_commitment_body(commitment: dict, pub) -> dict:
    """Check both signatures. Used here and reimplemented in the standalone verifier."""
    body = commitment_body(commitment)
    digest = sha256_hex(canonical_json(body))
    statement_ok = sha256_hex(commitment.get("statement") or "") == commitment.get("statement_hash")
    version = int(commitment.get("commitment_signature_version") or trust.SIGNATURE_V2)
    body_ok = trust.verify_artifact(pub, trust.ARTIFACT_ANCHOR_COMMITMENT, digest,
                                    commitment.get("commitment_signature", ""), version)
    anchor_ok = trust.verify_artifact(pub, trust.ARTIFACT_ANCHOR,
                                      commitment.get("statement_hash") or "",
                                      commitment.get("anchor_signature", ""), trust.SIGNATURE_V2)
    format_ok = commitment.get("format") == COMMITMENT_FORMAT
    ok = bool(format_ok and statement_ok and body_ok and anchor_ok)
    return {"ok": ok, "format_valid": bool(format_ok),
            "statement_hash_valid": bool(statement_ok),
            "body_signature_valid": bool(body_ok),
            "anchor_signature_valid": bool(anchor_ok),
            "reason": None if ok else "commitment does not verify"}


def publish_commitment(ledger: Ledger, repo_path=None, *, export_path=None,
                       scope: str = "operator_ledger") -> Path:
    """Write a uniquely named commitment into the anchor repository and commit it.

    A same-day re-anchor must not overwrite an earlier commitment: overwriting
    would invalidate the token already published for it. The head hash is part
    of the filename for that reason.
    """
    repo = Path(repo_path) if repo_path else config.anchor_dir() / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    if not (repo / ".git").exists():
        _git(repo, "init", "-q")
        _git(repo, "config", "user.email", "collector@estcheck.local")
        _git(repo, "config", "user.name", "EstCheck Collector")
    head = ledger.chain_head()
    last = ledger.last_record()
    head_hash = last["record_hash"] if last else "0" * 64
    ledger.add_anchor(head, head_hash, ["local-git:" + str(repo), "rfc3161:pending"])
    row = ledger.last_anchor()
    export_sha256 = sha256_hex(Path(export_path).read_text()) if export_path else None
    commitment = build_commitment(ledger, row, export_sha256=export_sha256, scope=scope)
    (repo / "heads").mkdir(parents=True, exist_ok=True)
    # A commitment is identified by its contents, not by the head it points at.
    # Re-anchoring an unchanged head produces a different statement, so it must
    # land in a new file: rewriting one whose token is already published would
    # silently invalidate that token.
    name = (f"{commitment['anchored_at'][:10]}-{(commitment['head_hash'] or '')[:12]}-"
            f"{(commitment['statement_hash'] or '')[:8]}.json")
    path = repo / "heads" / name
    rendered = json.dumps(commitment, indent=2) + "\n"
    if path.exists() and path.read_text() != rendered:
        raise RuntimeError(f"refusing to overwrite a published commitment: {path}")
    path.write_text(rendered)
    (repo / "public_key.pem").write_text(ledger.keys.public_key_pem())
    (repo / "heads/latest.json").write_text(json.dumps(commitment, indent=2) + "\n")
    _git(repo, "add", "-A")
    commit = _git(repo, "commit", "-q", "-m",
                  f"commitment {commitment['anchored_at']} head={commitment['head_hash'][:16]}"
                  f" records={commitment['chain_head']}")
    if commit.returncode != 0 and "nothing to commit" not in (commit.stdout + commit.stderr):
        raise RuntimeError(f"commitment commit failed: {commit.stderr}")
    return path


def timestamp_commitment(ledger: Ledger, path, *, tsa_url=None, cafile=None, timeout: int = 20,
                         submitter=None, fallbacks=()) -> dict:
    """Request, verify and publish an RFC 3161 token for one commitment file."""
    from . import timestamp as ts
    path = Path(path)
    kwargs = {"timeout": timeout}
    if tsa_url:
        kwargs["tsa_url"] = tsa_url
    if cafile:
        kwargs["cafile"] = cafile
    if submitter is not None:
        kwargs["submitter"] = submitter
    if fallbacks:
        kwargs["fallbacks"] = fallbacks
    result = ts.stamp(path, **kwargs)
    token_path = path.with_suffix(path.suffix + ".tsr")
    token_path.write_bytes(result["token"])
    evidence_path = path.with_name(path.name + ".rfc3161.json")
    evidence = dict(result["evidence"])
    evidence["ledger_id"] = json.loads(Path(path).read_text()).get("ledger_id")
    evidence_path.write_text(json.dumps(evidence, indent=2) + "\n")
    with open(config.home() / config.ANCHORS_LOG, "a") as handle:
        handle.write(canonical_json({
            "kind": "rfc3161", "commitment": path.name,
            "commitment_sha256": evidence["commitment_sha256"],
            "token_sha256": sha256_hex(result["token"].hex()),
            "gen_time": evidence["gen_time"], "serial": evidence["serial"],
            "tsa_url": evidence["tsa_url"], "verified": evidence["independently_timestamped"],
            "logged_at": utcnow()}) + "\n")
    ledger.record_anchor_timestamp(
        commitment_file=path.name, commitment_sha256=evidence["commitment_sha256"],
        tsa_url=evidence["tsa_url"], gen_time=evidence["gen_time"],
        verified=bool(evidence["independently_timestamped"]),
        token_file=token_path.name, token_sha256=sha256_hex(result["token"].hex()),
        serial=evidence["serial"], policy=evidence["policy"],
        detail=result["verification"].get("status"))
    repo = path.parent.parent
    _git(repo, "add", "-A")
    commit = _git(repo, "commit", "-q", "-m",
                  f"timestamp {path.name} gen={evidence['gen_time']}"
                  f" verified={evidence['independently_timestamped']}")
    if commit.returncode != 0 and "nothing to commit" not in (commit.stdout + commit.stderr):
        raise RuntimeError(f"timestamp commit failed: {commit.stderr}")
    return {"commitment": path.name, "token": token_path.name,
            "evidence": evidence_path.name, "gen_time": evidence["gen_time"],
            "tsa_url": evidence["tsa_url"], "serial": evidence["serial"],
            "independently_timestamped": evidence["independently_timestamped"],
            "verification": result["verification"].get("status"),
            "ok": result["ok"], "attempts": result["evidence"].get("attempts", [])}
