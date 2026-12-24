# SPDX-License-Identifier: Apache-2.0
"""Controlled read-only interoperability boundary for external and affiliate consumers.

EstCheck operates as independent historical evidence infrastructure. Downstream
applications may consume EstCheck intelligence through this narrow, read-only
boundary without collapsing data ownership, credentials, commercial accounting,
telemetry, failure domains, or trust anchors.

Anti-circular-trust invariant:
- Every response carries a ``boundary`` block declaring ``shared_signing_authority: False``
  and ``shared_write_access: False``.
- When ``consumer_id`` belongs to the configured affiliate set (via
  ``affiliate_consumers`` or ``ESTCHECK_AFFILIATE_CONSUMERS``), responses set
  ``consumer_is_affiliate: True`` and attach a non-removable ``circular_trust_warning``
  requiring independent cryptographic verification and external witness checks.
"""
from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterable
from pathlib import Path

from . import merkle, provenance
from .ledger import utcnow

INTEROP_CONTRACT_VERSION = "estcheck.interop.v1"
AFFILIATE_CONSUMERS: frozenset[str] = frozenset()


def _configured_affiliates(extra: Iterable[str] | None = None) -> frozenset[str]:
    configured = set(AFFILIATE_CONSUMERS)
    env_raw = os.environ.get("ESTCHECK_AFFILIATE_CONSUMERS", "")
    for item in env_raw.split(","):
        cleaned = item.strip().lower()
        if cleaned:
            configured.add(cleaned)
    if extra is not None:
        for item in extra:
            cleaned = str(item).strip().lower()
            if cleaned:
                configured.add(cleaned)
    return frozenset(configured)


class InteropBoundaryError(RuntimeError):
    pass


class EstCheckConsumerClient:
    """Read-only controlled boundary for institutional or affiliate consumers.

    Accepts a read-only path to an authorized EstCheck SQLite corpus and enforces:
    - Separate consumer accounting label (``consumer_id``)
    - Read-only queries (never mutates the ledger, never holds signing keys)
    - Explicit anti-circular-trust disclosure for configured affiliate consumers
    """

    def __init__(
        self,
        *,
        db_path: Path | str,
        consumer_id: str,
        pinned_public_keys: dict[str, str] | None = None,
        affiliate_consumers: Iterable[str] | None = None,
    ):
        if not consumer_id or not consumer_id.strip():
            raise InteropBoundaryError("consumer_id is required for accounting and boundary isolation")
        self.db_path = Path(db_path)
        if not self.db_path.exists():
            raise InteropBoundaryError(f"authorized corpus not found at {self.db_path}")
        self.consumer_id = consumer_id.strip().lower()
        self.pinned_public_keys = dict(pinned_public_keys or {})
        self.affiliate_consumers = _configured_affiliates(affiliate_consumers)
        self.is_affiliate = self.consumer_id in self.affiliate_consumers

    def _envelope(self, operation: str, payload: dict) -> dict:
        return {
            "contract_version": INTEROP_CONTRACT_VERSION,
            "operation": operation,
            "served_at": utcnow(),
            "boundary": {
                "provider": "estcheck",
                "consumer_id": self.consumer_id,
                "consumer_is_affiliate": self.is_affiliate,
                "shared_signing_authority": False,
                "shared_write_access": False,
                "circular_trust_warning": (
                    "Consumer is an affiliate entity; EstCheck evidence must not be "
                    "presented as unaffiliated third-party validation without independent "
                    "cryptographic verification and external witness checks."
                    if self.is_affiliate else None
                ),
            },
            "data": payload,
        }

    def _connect_ro(self) -> sqlite3.Connection:
        conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        return conn

    def get_entity_history(self, domain: str, *, limit: int = 50) -> dict:
        conn = self._connect_ro()
        try:
            rows = conn.execute(
                "SELECT rowid, id, observed_at, domain, source, fetch_method, http_status, "
                "evidence_quality, provenance_class, record_hash, key_id, "
                "CASE WHEN signature IS NOT NULL AND signature != '' THEN 1 ELSE 0 END AS signed "
                "FROM observations WHERE domain = ? ORDER BY rowid ASC LIMIT ?",
                (domain.strip().lower(), int(limit)),
            ).fetchall()
            total_tree = conn.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
        finally:
            conn.close()
        return self._envelope(
            "entity_history",
            {
                "domain": domain.strip().lower(),
                "observation_count": len(rows),
                "corpus_size": total_tree,
                "observations": [dict(r) for r in rows],
            },
        )

    def get_material_changes(self, domain: str | None = None, *, consequential_only: bool = False) -> dict:
        conn = self._connect_ro()
        try:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "commercial_changes" not in tables:
                items = []
            else:
                sql = "SELECT * FROM commercial_changes WHERE 1=1"
                params: list = []
                if domain:
                    sql += " AND domain = ?"
                    params.append(domain.strip().lower())
                if consequential_only:
                    sql += " AND consequential = 1"
                sql += " ORDER BY detected_at DESC LIMIT 200"
                items = [dict(r) for r in conn.execute(sql, params).fetchall()]
        finally:
            conn.close()
        return self._envelope(
            "material_changes",
            {
                "domain": domain.strip().lower() if domain else None,
                "consequential_only": consequential_only,
                "count": len(items),
                "changes": items,
            },
        )

    def get_inclusion_proof(self, record_hash: str) -> dict:
        conn = self._connect_ro()
        try:
            rows = conn.execute("SELECT rowid, record_hash FROM observations ORDER BY rowid ASC").fetchall()
        finally:
            conn.close()
        leaves = [r["record_hash"] for r in rows]
        try:
            idx = leaves.index(record_hash)
        except ValueError as exc:
            raise InteropBoundaryError(f"record_hash {record_hash} not found in corpus") from exc
        proof = merkle.inclusion_proof(leaves, idx)
        return self._envelope("inclusion_proof", proof)

    def get_provenance_summary(self) -> dict:
        classification = provenance.classify_unsigned_records(self.db_path)
        trust_dims = provenance.trust_dimensions(
            cryptographic_integrity={
                "chain_linkage_intact": classification["chain_linkage_intact"],
                "signed_records": classification["total_signed"],
                "unsigned_records": classification["total_unsigned"],
            },
            collection_provenance={
                "has_unexplained_anomalies": classification["has_unexplained_anomalies"],
                "counts": classification["counts"],
            },
            temporal_witnessing={
                "status": "check_published_witness_artifacts",
                "note": "verify independently against published RFC 3161 / OTS commitments",
            },
        )
        return self._envelope(
            "provenance_summary",
            {
                "summary": {k: v for k, v in classification.items() if k != "unsigned_records"},
                "trust_dimensions": trust_dims,
            },
        )
