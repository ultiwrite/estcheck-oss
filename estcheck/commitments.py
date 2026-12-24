"""Reading the operator's published commitment index.

One loader, used by the REST transport, the CLI and the MCP server, so that the
answer to "which commitments exist and are they timestamped" cannot differ
between them. The index itself is produced by `ops/publish_commitments.py` from the
artefacts actually present; this module never invents an entry.
"""

import json
from pathlib import Path

from . import config

INDEX_FORMAT = "estcheck-commitments-index"
INDEX_VERSION = 1
REPO_INDEX = Path(__file__).resolve().parent.parent / "docs" / "anchors" / "index.json"


def index_path() -> Path | None:
    installed = config.home() / "commitments-index.json"
    for candidate in (installed, REPO_INDEX):
        if candidate.exists():
            return candidate
    return None


def load() -> dict:
    path = index_path()
    if path is not None:
        try:
            payload = json.loads(path.read_text())
        except ValueError:
            payload = None
        if isinstance(payload, dict) and payload.get("commitments") is not None:
            return {**payload, "source": str(path), "action_authorised": False}
    return {"format": INDEX_FORMAT, "format_version": INDEX_VERSION,
            "public_key_file": None, "public_key_fingerprint": None,
            "count": 0, "independently_timestamped": 0, "commitments": [],
            "note": "no commitment index has been published",
            "action_authorised": False}


def find(commitment_id: str) -> dict | None:
    for entry in load().get("commitments", []):
        if entry.get("id") == commitment_id:
            return entry
    return None


def verify(commitment_id: str, *, cafile: str | None = None) -> dict:
    """Verify one published commitment's external timestamp token.

    The token is checked against the CA bundle the caller trusts. The signature on
    the commitment is checked by `ops/verify_anchor.py`, which is deliberately
    independent of this package; this function answers the narrower question of
    whether an independent authority observed these bytes before `gen_time`.
    """
    entry = find(commitment_id)
    if entry is None:
        return {"ok": False, "status": "unknown_commitment", "commitment_id": commitment_id,
                "reason": "no published commitment with that identifier"}
    if not entry.get("token_file"):
        return {"ok": False, "status": "no_token", "commitment": entry,
                "reason": ("this commitment has no published timestamp token; it establishes "
                           "integrity only if a verifier checks its signature independently"),
                "establishes": [], "does_not_establish": ["existence before any particular time"]}
    from . import timestamp as ts
    root = Path(load()["source"]).parent
    commitment_file = root / entry["commitment_file"]
    token_file = root / entry["token_file"]
    if not commitment_file.exists() or not token_file.exists():
        return {"ok": False, "status": "artifact_missing", "commitment": entry,
                "reason": "the index names a file that is not present beside it"}
    result = ts.verify_commitment(commitment_file, token_file.read_bytes(), cafile=cafile)
    return {**result, "commitment_id": commitment_id,
            "chain_head": entry.get("chain_head"), "head_hash": entry.get("head_hash"),
            "observation_count": entry.get("observation_count"),
            "independently_timestamped": bool(entry.get("independently_timestamped")),
            "establishes": ["an independent authority observed these exact bytes before gen_time"]
            if result.get("ok") else [],
            "does_not_establish": ["when the underlying commercial event occurred",
                                   "that the contents of any record are accurate"]}
