"""RFC 6962 Merkle Tree inclusion and append-only consistency proofs.

Adds selective, logarithmic-size cryptographic proofs over EstCheck's existing
append-only observation ledger without altering or invalidating the sequential
hash chain.

Construction (RFC 6962 Section 2.1 — Certificate Transparency):
- Empty tree root:      SHA-256(b"")
- Leaf hash:            MTH({d(0)}) = SHA-256(0x00 || d(0))
- Internal node hash:   MTH(D[n])   = SHA-256(0x01 || MTH(D[0:k]) || MTH(D[k:n]))
                        where k is the largest power of two strictly less than n.

Domain separation (0x00 for leaves, 0x01 for internal nodes) prevents second-
preimage attacks in which an internal node is presented as a leaf.

What inclusion & consistency proofs establish — and what they do NOT establish:
- Inclusion proof establishes: this exact leaf bytes / record hash sits at
  `leaf_index` in the committed tree of `tree_size` leaves whose root is `root`.
- Consistency proof establishes: the committed tree of `new_size` leaves is a
  strict append-only extension of the committed tree of `old_size` leaves.
- Neither proof establishes:
  1. that the underlying source observation is factually truthful;
  2. that disclosed results are a complete set of all relevant observations
     about a counterparty (selective disclosure can still omit other leaves);
  3. that no separate unpublished fork was shown to another party, unless
     the root is bound to an independently witnessed checkpoint.
"""
from __future__ import annotations

import hashlib
import json

MERKLE_FORMAT = "estcheck.merkle.proof.v1"
MERKLE_CONSTRUCTION = "rfc6962-sha256"
LEAF_PREFIX = b"\x00"
NODE_PREFIX = b"\x01"


def _to_bytes(leaf: bytes | str) -> bytes:
    if isinstance(leaf, bytes):
        return leaf
    return leaf.encode("utf-8")


def hash_leaf(data: bytes | str) -> bytes:
    return hashlib.sha256(LEAF_PREFIX + _to_bytes(data)).digest()


def hash_children(left: bytes, right: bytes) -> bytes:
    return hashlib.sha256(NODE_PREFIX + left + right).digest()


def largest_power_of_two_less_than(n: int) -> int:
    if n <= 1:
        return 0
    k = 1
    while (k << 1) < n:
        k <<= 1
    return k


def _mth(leaf_hashes: list[bytes]) -> bytes:
    n = len(leaf_hashes)
    if n == 0:
        return hashlib.sha256(b"").digest()
    if n == 1:
        return leaf_hashes[0]
    k = largest_power_of_two_less_than(n)
    return hash_children(_mth(leaf_hashes[:k]), _mth(leaf_hashes[k:]))


def merkle_root(leaves: list[bytes | str]) -> str:
    """Compute the RFC 6962 hex Merkle Tree Hash over raw leaf entries."""
    hashed = [hash_leaf(leaf) for leaf in leaves]
    return _mth(hashed).hex()


def _audit_path(m: int, leaf_hashes: list[bytes]) -> list[bytes]:
    n = len(leaf_hashes)
    if n <= 1:
        return []
    k = largest_power_of_two_less_than(n)
    if m < k:
        return _audit_path(m, leaf_hashes[:k]) + [_mth(leaf_hashes[k:])]
    return _audit_path(m - k, leaf_hashes[k:]) + [_mth(leaf_hashes[:k])]


def inclusion_proof(
    leaves: list[bytes | str],
    index: int,
    *,
    checkpoint_id: str | None = None,
    ledger_id: str | None = None,
) -> dict:
    """Generate a versioned RFC 6962 inclusion proof for `leaves[index]`."""
    n = len(leaves)
    if index < 0 or index >= n:
        raise ValueError(f"leaf index {index} out of range for tree_size {n}")
    hashed = [hash_leaf(leaf) for leaf in leaves]
    root = _mth(hashed).hex()
    path = [node.hex() for node in _audit_path(index, hashed)]
    leaf_raw = leaves[index]
    return {
        "format": MERKLE_FORMAT,
        "proof_type": "inclusion",
        "construction": MERKLE_CONSTRUCTION,
        "ledger_id": ledger_id,
        "checkpoint_id": checkpoint_id,
        "tree_size": n,
        "leaf_index": index,
        "leaf_hash": hashed[index].hex(),
        "leaf_value": leaf_raw if isinstance(leaf_raw, str) else leaf_raw.hex(),
        "merkle_root": root,
        "audit_path": path,
        "establishes": [
            "leaf_value is committed at leaf_index within the tree of tree_size leaves for merkle_root",
        ],
        "does_not_establish": [
            "completeness of disclosed records for a counterparty",
            "factual truth of the committed observation",
            "external temporal existence unless merkle_root is bound to an independently witnessed checkpoint",
        ],
    }


def verify_inclusion(
    *,
    leaf: bytes | str,
    leaf_index: int,
    tree_size: int,
    audit_path: list[str],
    expected_root: str,
) -> dict:
    """Independently verify an RFC 6962 inclusion proof."""
    if tree_size <= 0 or leaf_index < 0 or leaf_index >= tree_size:
        return {"ok": False, "reason": "invalid leaf_index or tree_size"}
    if not expected_root or len(expected_root) != 64:
        return {"ok": False, "reason": "invalid expected_root"}

    try:
        path_bytes = [bytes.fromhex(h) for h in audit_path]
        if any(len(h) != 32 for h in path_bytes):
            return {"ok": False, "reason": "audit path contains non-32-byte digest"}
    except ValueError:
        return {"ok": False, "reason": "audit path contains invalid hex"}

    fn = leaf_index
    sn = tree_size - 1
    r = hash_leaf(leaf)
    for p in path_bytes:
        if sn == 0:
            return {"ok": False, "reason": "audit path has unexpected trailing hashes"}
        if (fn & 1) == 1 or fn == sn:
            r = hash_children(p, r)
            while fn != 0 and (fn & 1) == 0:
                fn >>= 1
                sn >>= 1
        else:
            r = hash_children(r, p)
        fn >>= 1
        sn >>= 1

    if sn != 0:
        return {"ok": False, "reason": "audit path is incomplete"}

    computed = r.hex()
    ok = computed == expected_root.lower()
    return {
        "ok": ok,
        "computed_root": computed,
        "expected_root": expected_root.lower(),
        "leaf_index": leaf_index,
        "tree_size": tree_size,
        "reason": None if ok else "computed Merkle root does not match expected_root",
    }


def batch_inclusion_proof(
    leaves: list[bytes | str],
    indices: list[int],
    *,
    checkpoint_id: str | None = None,
    ledger_id: str | None = None,
) -> dict:
    """Generate independent inclusion proofs for multiple indices under one root."""
    unique_indices = sorted(set(indices))
    root = merkle_root(leaves)
    proofs = [
        inclusion_proof(leaves, idx, checkpoint_id=checkpoint_id, ledger_id=ledger_id)
        for idx in unique_indices
    ]
    return {
        "format": MERKLE_FORMAT,
        "proof_type": "batch_inclusion",
        "construction": MERKLE_CONSTRUCTION,
        "ledger_id": ledger_id,
        "checkpoint_id": checkpoint_id,
        "tree_size": len(leaves),
        "merkle_root": root,
        "count": len(proofs),
        "proofs": proofs,
        "does_not_establish": [
            "that these records are the only records matching a query (inclusion != completeness)",
            "factual truth of any record",
        ],
    }


def _subproof(m: int, leaf_hashes: list[bytes], complete: bool) -> list[bytes]:
    """RFC 6962 Section 2.1.2 SUBPROOF(m, D[n], b)."""
    n = len(leaf_hashes)
    if m == n:
        return [] if complete else [_mth(leaf_hashes)]
    k = largest_power_of_two_less_than(n)
    if m <= k:
        return _subproof(m, leaf_hashes[:k], complete) + [_mth(leaf_hashes[k:])]
    return _subproof(m - k, leaf_hashes[k:], False) + [_mth(leaf_hashes[:k])]


def consistency_proof(
    leaves: list[bytes | str],
    old_size: int,
    new_size: int | None = None,
    *,
    ledger_id: str | None = None,
) -> dict:
    """Generate an RFC 6962 append-only consistency proof from old_size to new_size."""
    target = len(leaves) if new_size is None else new_size
    if old_size < 0 or target < old_size or target > len(leaves):
        raise ValueError(f"invalid consistency bounds old_size={old_size}, new_size={target}, len={len(leaves)}")
    hashed = [hash_leaf(leaf) for leaf in leaves[:target]]
    old_root = _mth(hashed[:old_size]).hex()
    new_root = _mth(hashed).hex()
    if old_size == 0 or old_size == target:
        path: list[str] = []
    else:
        path = [node.hex() for node in _subproof(old_size, hashed, True)]
    return {
        "format": MERKLE_FORMAT,
        "proof_type": "consistency",
        "construction": MERKLE_CONSTRUCTION,
        "ledger_id": ledger_id,
        "old_size": old_size,
        "new_size": target,
        "old_root": old_root,
        "new_root": new_root,
        "consistency_path": path,
        "establishes": [
            "the tree of new_size leaves is an append-only extension of old_size leaves without rewriting history",
        ],
        "does_not_establish": [
            "that no separate split-view fork was shown to a different verifier",
            "factual truth of appended observations",
        ],
    }


def verify_consistency(
    *,
    old_size: int,
    new_size: int,
    old_root: str,
    new_root: str,
    consistency_path: list[str],
) -> dict:
    """Independently verify an RFC 6962 consistency proof (RFC 9162 §2.1.4.2)."""
    if old_size < 0 or new_size < old_size:
        return {"ok": False, "reason": "invalid old_size / new_size"}
    if old_size == 0:
        ok = (old_root.lower() == hashlib.sha256(b"").hexdigest()) and not consistency_path
        return {"ok": ok, "reason": None if ok else "empty old_size must match empty root with empty proof"}
    if old_size == new_size:
        ok = (old_root.lower() == new_root.lower()) and not consistency_path
        return {"ok": ok, "reason": None if ok else "equal sizes must have identical roots and empty proof"}
    if not consistency_path:
        return {"ok": False, "reason": "non-trivial consistency proof cannot be empty"}

    try:
        proof = [bytes.fromhex(h) for h in consistency_path]
        if any(len(h) != 32 for h in proof):
            return {"ok": False, "reason": "consistency path contains non-32-byte digest"}
        old_bytes = bytes.fromhex(old_root)
        new_bytes = bytes.fromhex(new_root)
    except ValueError:
        return {"ok": False, "reason": "invalid hex in consistency proof or roots"}

    # If old_size is an exact power of two, prepend old_root to the proof list per RFC 9162
    if (old_size & (old_size - 1)) == 0:
        proof = [old_bytes] + proof

    fn = old_size - 1
    sn = new_size - 1
    while (fn & 1) == 1:
        fn >>= 1
        sn >>= 1

    fr = proof[0]
    sr = proof[0]
    for c in proof[1:]:
        if sn == 0:
            return {"ok": False, "reason": "consistency proof has unexpected trailing hashes"}
        if (fn & 1) == 1 or fn == sn:
            fr = hash_children(c, fr)
            sr = hash_children(c, sr)
            while fn != 0 and (fn & 1) == 0:
                fn >>= 1
                sn >>= 1
        else:
            sr = hash_children(sr, c)
        fn >>= 1
        sn >>= 1

    if sn != 0:
        return {"ok": False, "reason": "consistency proof is incomplete"}

    old_ok = fr == old_bytes
    new_ok = sr == new_bytes
    ok = old_ok and new_ok
    return {
        "ok": ok,
        "old_root_matches": old_ok,
        "new_root_matches": new_ok,
        "old_size": old_size,
        "new_size": new_size,
        "reason": None if ok else "consistency proof failed to reconstruct old_root and/or new_root",
    }


def ledger_merkle_checkpoint(conn, *, ledger_id: str | None = None, checkpoint_id: str | None = None) -> dict:
    """Compute a Merkle checkpoint over all `observations.record_hash` in rowid order."""
    rows = conn.execute("SELECT rowid, record_hash, observed_at FROM observations ORDER BY rowid ASC").fetchall()
    leaves = [row[1] for row in rows]
    root = merkle_root(leaves)
    return {
        "format": "estcheck.merkle.checkpoint.v1",
        "construction": MERKLE_CONSTRUCTION,
        "ledger_id": ledger_id,
        "checkpoint_id": checkpoint_id,
        "tree_size": len(leaves),
        "head_hash": leaves[-1] if leaves else "0" * 64,
        "merkle_root": root,
        "first_observed_at": rows[0][2] if rows else None,
        "last_observed_at": rows[-1][2] if rows else None,
    }


def canonical_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
