"""Historical Information Asymmetry Engine & Longitudinal Intelligence Objects (Section 6).

Constructs structured longitudinal intelligence objects per counterparty rather
than isolated point-in-time snapshots, and answers all 11 evidentiary questions
for every material change while strictly separating observed facts from inferred
commercial implications and never claiming exact change times when only
observation intervals exist.
"""
from __future__ import annotations

import datetime
import json
import sqlite3
from collections import defaultdict
from pathlib import Path

from . import merkle
from .ledger import ledger_identity, utcnow

LONGITUDINAL_OBJECT_FORMAT = "estcheck.longitudinal-intelligence.v1"


def _interval_hours(start_iso: str | None, end_iso: str | None) -> float | None:
    if not start_iso or not end_iso:
        return None
    try:
        a = datetime.datetime.fromisoformat(start_iso.replace("Z", "+00:00"))
        b = datetime.datetime.fromisoformat(end_iso.replace("Z", "+00:00"))
        return round(abs((b - a).total_seconds()) / 3600.0, 3)
    except ValueError:
        return None


def _institutional_consumers_for(change_class: str, surface: str) -> list[str]:
    cls = (change_class or "").lower()
    surf = (surface or "").lower()
    if "prohibited" in cls or "acceptable" in surf or "restricted" in surf:
        return ["merchant_acquirers", "payment_facilitators", "sponsor_banks", "risk_underwriters"]
    if "pricing" in cls or "fee" in surf:
        return ["procurement_teams", "payment_ops", "merchant_acquirers", "fintech_finance"]
    if "refund" in surf or "chargeback" in cls or "dispute" in cls:
        return ["chargeback_dispute_teams", "acquirer_risk", "card_network_compliance"]
    if "regulatory" in cls or "enforcement" in surf:
        return ["bank_compliance_officers", "aml_investigators", "third_party_risk_teams"]
    return ["third_party_risk_teams", "commercial_due_diligence_providers", "procurement_agents"]


def _commercial_implication(change_class: str, consequential: bool) -> dict:
    if not consequential:
        return {
            "observed_fact": "Normalized text changed without altering tracked commercial propositions.",
            "inferred_implication": "Likely informational copy or layout edit; low immediate underwriting consequence.",
            "inference_confidence": "low_informational",
        }
    return {
        "observed_fact": f"A consequential {change_class} proposition changed between consecutive observations.",
        "inferred_implication": (
            "Counterparty commercial terms, eligibility, or fee structure shifted after prior review; "
            "existing underwriting or vendor-risk assumptions may now be stale."
        ),
        "inference_confidence": "inferred_from_observed_proposition_delta_verify_contract_text",
    }


def analyze_change_asymmetry(
    *,
    domain: str,
    entity_name: str | None,
    surface: str,
    change_class: str,
    consequential: bool,
    prev_representation: dict | str | None,
    current_representation: dict | str | None,
    prev_last_observed_at: str | None,
    new_first_observed_at: str | None,
    supporting_evidence: list[dict],
    retention_rights: str = "public_observation",
    external_recoverability: str = "untested_run_irrecoverability_lab",
) -> dict:
    """Answer all 11 Section 6 historical information asymmetry questions cleanly."""
    implication = _commercial_implication(change_class, consequential)
    return {
        "schema": "estcheck.change-asymmetry.v1",
        "observed_facts": {
            "previous_representation": prev_representation,
            "current_representation": current_representation,
            "previous_last_observed_at": prev_last_observed_at,
            "new_first_observed_at": new_first_observed_at,
            "uncertainty_interval": {
                "lower_bound_utc": prev_last_observed_at,
                "upper_bound_utc": new_first_observed_at,
                "width_hours": _interval_hours(prev_last_observed_at, new_first_observed_at),
                "semantics": "change occurred somewhere within [lower_bound_utc, upper_bound_utc]; exact publisher edit instant is NOT claimed",
            },
            "supporting_evidence": supporting_evidence,
            "responsible_entity": {
                "domain": domain,
                "label": entity_name or domain,
                "legal_identity_verified": False,
            },
        },
        "inferred_analysis": {
            "commercial_consequence": implication,
            "external_recoverability": external_recoverability,
            "retention_and_redistribution_rights": {
                "license_class": retention_rights,
                "raw_body_redistribution_permitted": False,
                "digests_and_bounded_propositions_permitted": True,
            },
            "relevant_institutions": _institutional_consumers_for(change_class, surface),
        },
    }


def build_longitudinal_object(db_path: Path | str, domain: str) -> dict:
    """Assemble a Longitudinal Intelligence Object for one counterparty from an EstCheck SQLite ledger."""
    clean_domain = domain.strip().lower()
    conn = sqlite3.connect(f"file:{Path(db_path)}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        all_rows = conn.execute("SELECT rowid, record_hash FROM observations ORDER BY rowid ASC").fetchall()
        leaves = [r["record_hash"] for r in all_rows]
        lid = ledger_identity(leaves[0]) if leaves else ledger_identity("0" * 64)
        m_root = merkle.merkle_root(leaves)

        obs = conn.execute(
            "SELECT rowid, id, observed_at, source, fetch_method, http_status, "
            "evidence_quality, provenance_class, record_hash, signature, key_id "
            "FROM observations WHERE domain = ? ORDER BY rowid ASC",
            (clean_domain,),
        ).fetchall()

        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        entity_row = None
        if "entities" in tables:
            ent_cols = {r[1] for r in conn.execute("PRAGMA table_info(entities)")}
            if "domain" in ent_cols:
                entity_row = conn.execute("SELECT * FROM entities WHERE domain = ? LIMIT 1", (clean_domain,)).fetchone()
            elif "entity_identifiers" in tables:
                id_cols = {r[1] for r in conn.execute("PRAGMA table_info(entity_identifiers)")}
                val_col = "value" if "value" in id_cols else ("identifier" if "identifier" in id_cols else None)
                if val_col and "entity_id" in id_cols:
                    entity_row = conn.execute(
                        f"SELECT e.* FROM entities e JOIN entity_identifiers i ON e.id = i.entity_id "
                        f"WHERE lower(i.{val_col}) = ? LIMIT 1",
                        (clean_domain,),
                    ).fetchone()
            if entity_row is None and "canonical_name" in ent_cols:
                entity_row = conn.execute(
                    "SELECT * FROM entities WHERE lower(canonical_name) = ? OR lower(id) = ? LIMIT 1",
                    (clean_domain, clean_domain),
                ).fetchone()
        changes = (
            conn.execute(
                "SELECT * FROM commercial_changes WHERE domain = ? ORDER BY detected_at ASC",
                (clean_domain,),
            ).fetchall()
            if "commercial_changes" in tables else []
        )
        propositions = (
            conn.execute(
                "SELECT * FROM commercial_propositions WHERE domain = ? ORDER BY rowid ASC",
                (clean_domain,),
            ).fetchall()
            if "commercial_propositions" in tables else []
        )
        anchors_ts = (
            conn.execute("SELECT COUNT(*) FROM anchor_timestamps").fetchone()[0]
            if "anchor_timestamps" in tables else 0
        )
    finally:
        conn.close()

    obs_by_id = {r["id"]: dict(r) for r in obs}
    obs_by_hash = {r["record_hash"]: dict(r) for r in obs}

    # Detect disappeared surfaces (200 followed by 404/410)
    status_history: dict[str, list[tuple[str, int | None]]] = defaultdict(list)
    for r in obs:
        status_history[r["source"]].append((r["observed_at"], r["http_status"]))
    disappeared = [
        {"surface": s, "last_seen_200": max(t for t, st in seq if st == 200), "disappeared_at": seq[-1][0], "final_status": seq[-1][1]}
        for s, seq in status_history.items()
        if any(st == 200 for _, st in seq) and seq[-1][1] in (404, 410)
    ]

    # Build structured change asymmetry records
    change_records = []
    for ch in changes:
        ch_d = dict(ch)
        from_obs = obs_by_id.get(ch_d.get("from_observation")) or obs_by_hash.get(ch_d.get("from_observation"))
        to_obs = obs_by_id.get(ch_d.get("to_observation")) or obs_by_hash.get(ch_d.get("to_observation"))
        supporting = []
        for label, item in (("previous", from_obs), ("current", to_obs)):
            if item:
                supporting.append({
                    "role": label,
                    "observation_id": item["id"],
                    "observed_at": item["observed_at"],
                    "record_hash": item["record_hash"],
                    "signed": bool(item["signature"]),
                })
        change_records.append(
            analyze_change_asymmetry(
                domain=clean_domain,
                entity_name=dict(entity_row).get("canonical_name") if entity_row else None,
                surface=ch_d.get("surface_type") or "unknown",
                change_class=ch_d.get("change_class") or "unknown",
                consequential=bool(ch_d.get("consequential")),
                prev_representation=ch_d.get("from_observation"),
                current_representation=ch_d.get("to_observation"),
                prev_last_observed_at=from_obs["observed_at"] if from_obs else None,
                new_first_observed_at=to_obs["observed_at"] if to_obs else ch_d.get("detected_at"),
                supporting_evidence=supporting,
            )
        )

    # Latest Merkle inclusion proof for the counterparty's most recent observation
    latest_proof = None
    if obs and obs[-1]["record_hash"] in leaves:
        idx = leaves.index(obs[-1]["record_hash"])
        latest_proof = merkle.inclusion_proof(leaves, idx, ledger_id=lid)

    return {
        "format": LONGITUDINAL_OBJECT_FORMAT,
        "generated_at": utcnow(),
        "lineage": {"ledger_id": lid, "tree_size": len(leaves), "merkle_root": m_root},
        "entity_identity_history": {
            "domain": clean_domain,
            "entity_record": dict(entity_row) if entity_row else None,
            "legal_identity_verified": False,
            "note": "Domain continuity and publisher labels do not constitute corporate registry verification.",
        },
        "evidence_continuity": {
            "observation_count": len(obs),
            "first_observed_at": obs[0]["observed_at"] if obs else None,
            "last_observed_at": obs[-1]["observed_at"] if obs else None,
            "span_hours": _interval_hours(obs[0]["observed_at"], obs[-1]["observed_at"]) if len(obs) >= 2 else 0.0,
            "surfaces_observed": sorted(status_history.keys()),
            "signed_observations": sum(1 for r in obs if r["signature"]),
        },
        "commercial_proposition_history": {
            "total_propositions": len(propositions),
            "sample_propositions": [dict(p) for p in propositions[:15]],
        },
        "material_change_chronology": {
            "total_changes": len(change_records),
            "consequential_changes": sum(1 for c in changes if dict(c).get("consequential")),
            "records": change_records,
        },
        "contradictory_representations": [
            dict(p) for p in propositions if dict(p).get("contradicted")
        ],
        "source_disappearance": disappeared,
        "independent_witness_coverage": {
            "corpus_rfc3161_commitments": anchors_ts,
            "latest_observation_merkle_proof": latest_proof,
        },
        "historical_uncertainty": [
            "Changes are bounded by observation intervals; intermediate edits between readings are unobserved.",
            "External recoverability must be measured empirically via ops/irrecoverability_lab.py.",
        ],
    }
