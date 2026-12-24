# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Authoritative public corrections register backed by EstCheck's signed append-only ledger."""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from estcheck.aletheia.packets import commit_batch_to_estcheck_ledger
from estcheck.aletheia.schema import AletheiaStore

VALID_CORRECTION_TYPES = (
    "entity_identity_correction",
    "relationship_record_correction",
    "additional_source_evidence",
    "methodology_challenge",
    "missing_context",
    "analytical_error_correction",
    "subsequent_documented_outcome",
)


def submit_and_apply_correction(
    store: AletheiaStore,
    ledger_db_path: str | Path,
    *,
    target_type: str,
    target_id: str,
    correction_type: str,
    summary: str,
    evidence_url: str,
    status: str = "applied",
) -> dict[str, Any]:
    """Record a public correction in DuckDB AND commit it to EstCheck's signed ledger."""
    if correction_type not in VALID_CORRECTION_TYPES:
        raise ValueError(f"Unsupported correction_type {correction_type!r}; expected one of {VALID_CORRECTION_TYPES}")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    cid = "corr_" + hashlib.sha256(f"{target_type}:{target_id}:{correction_type}:{summary}:{now}".encode()).hexdigest()[:16]

    payload = {
        "correction_id": cid,
        "target_type": target_type,
        "target_id": target_id,
        "correction_type": correction_type,
        "summary": summary,
        "evidence_url": evidence_url,
        "status": status,
        "submitted_at": now,
    }
    receipt = commit_batch_to_estcheck_ledger(
        ledger_db_path,
        object_type="correction_event",
        object_id=cid,
        payload=payload,
        source_url="https://estcheck.com/corrections",
    )

    store.con.execute(
        """
        INSERT OR REPLACE INTO corrections_log
        (correction_id, target_type, target_id, correction_type, summary, evidence_url,
         status, submitted_at, resolved_at, estcheck_record_hash)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            cid,
            target_type,
            target_id,
            correction_type,
            summary,
            evidence_url,
            status,
            now,
            now if status == "applied" else None,
            receipt["record_hash"],
        ],
    )
    return {"correction": payload, "estcheck_receipt": receipt}


def list_authoritative_corrections(store: AletheiaStore) -> list[dict[str, Any]]:
    rows = store.con.execute(
        """
        SELECT correction_id, target_type, target_id, correction_type, summary,
               evidence_url, status, submitted_at, resolved_at, estcheck_record_hash
        FROM corrections_log
        ORDER BY submitted_at DESC
        """
    ).fetchall()
    return [
        {
            "correction_id": r[0],
            "target_type": r[1],
            "target_id": r[2],
            "correction_type": r[3],
            "summary": r[4],
            "evidence_url": r[5],
            "status": r[6],
            "submitted_at": r[7],
            "resolved_at": r[8],
            "estcheck_record_hash": r[9],
        }
        for r in rows
    ]


def apply_corrections_overlay(
    leads: list[dict[str, Any]],
    corrections: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Propagate applied corrections authoritatively into published lead packets & API projections."""
    by_target: dict[str, list[dict[str, Any]]] = {}
    for c in corrections:
        by_target.setdefault(c["target_id"], []).append(c)

    out: list[dict[str, Any]] = []
    for lead in leads:
        copied = dict(lead)
        matched = by_target.get(lead["network_id"], [])
        copied["authoritative_corrections"] = matched
        if any(c["status"] == "applied" and c["correction_type"] == "analytical_error_correction" for c in matched):
            copied["candidate_state"] = "CORRECTED"
        out.append(copied)
    return out
