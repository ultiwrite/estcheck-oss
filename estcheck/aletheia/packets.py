# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Reproducible Investigative Lead Packets & EstCheck cryptographic ledger batch commitments.

Reuses EstCheck's existing Ed25519 + SHA-256 append-only SQLite ledger (`estcheck.store`,
`estcheck.keys`, `estcheck.signing`, `estcheck.merkle`, `estcheck.anchors`) without
inventing a parallel cryptographic system.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from estcheck.aletheia.graph import TemporalMultilayerGraph


def _canonical_sha256(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def build_investigative_lead_packet(
    *,
    network_id: str,
    campaign_id: str,
    investigative_question: str,
    g: TemporalMultilayerGraph,
    community_authors: set[str],
    reciprocal: dict[str, Any],
    dependency: dict[str, Any],
    multilayer: dict[str, Any],
    nominal_indep: dict[str, Any],
    temporal: dict[str, Any],
    editorial: dict[str, Any],
    integrity: dict[str, Any],
    inconsistencies: dict[str, Any],
    resilience: dict[str, Any],
    baseline_cmp: dict[str, Any],
    priority: dict[str, Any],
    corroboration: dict[str, Any] | None = None,
    source_snapshots: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Assemble a complete, reproducible Investigative Lead Packet (§22)."""
    members = sorted(a for a in community_authors if a in g.researchers)
    comm_pubs = sorted({pid for a in members for pid in g.author_pubs.get(a, ())})

    resolved_entities = {
        "researchers": [
            {
                "researcher_id": a,
                "canonical_name": g.researchers[a].get("canonical_name"),
                "orcid": g.researchers[a].get("orcid"),
                "identity_state": g.researchers[a].get("identity_state"),
                "resolution_confidence": g.researchers[a].get("resolution_confidence"),
                "works_in_subgraph": len(g.author_pubs.get(a, ())),
                "institutions": sorted(g.author_inst_years.get(a, {}).keys()),
            }
            for a in members[:30]
        ],
        "institutions": [
            {
                "institution_id": iid,
                "canonical_name": g.institutions.get(iid, {}).get("canonical_name") or iid,
                "ror_id": g.institutions.get(iid, {}).get("ror_id"),
                "country_code": g.institutions.get(iid, {}).get("country_code"),
            }
            for iid in sorted({i for a in members for i in g.author_inst_years.get(a, {}).keys()})[:20]
        ],
    }

    relevant_pubs = [
        {
            "pub_id": pid,
            "doi": g.publications[pid].get("doi"),
            "title": (g.publications[pid].get("title") or "")[:180],
            "pub_year": g.publications[pid].get("pub_year"),
            "venue": g.venues.get(g.publications[pid].get("venue_id") or "", {}).get("display_name"),
            "cited_by_count": g.publications[pid].get("cited_by_count"),
            "is_retracted": g.publications[pid].get("is_retracted"),
            "integrity_notices": g.integrity_notices.get(pid, []),
        }
        for pid in comm_pubs[:30]
    ]

    # Compact interactive graph export for estcheck.com Network Explorer
    vis_nodes = []
    for a in members[:25]:
        r = g.researchers[a]
        has_notice = any(pid in g.integrity_notices for pid in g.author_pubs.get(a, ()))
        vis_nodes.append(
            {
                "id": a,
                "label": r.get("canonical_name") or a,
                "type": "researcher",
                "identity_state": r.get("identity_state"),
                "orcid": r.get("orcid"),
                "works": len(g.author_pubs.get(a, ())),
                "has_integrity_notice": has_notice,
                "institutions": sorted(g.author_inst_years.get(a, {}).keys())[:3],
            }
        )
    vis_member_set = {n["id"] for n in vis_nodes}
    vis_edges = []
    for u in sorted(vis_member_set):
        for v, w in g.author_cites.get(u, {}).items():
            if v in vis_member_set and u != v and w > 0:
                yrs = g.author_cite_years.get((u, v), [])
                vis_edges.append(
                    {
                        "source": u,
                        "target": v,
                        "layer": "citation",
                        "directed": True,
                        "weight": w,
                        "first_year": min(yrs) if yrs else None,
                        "last_year": max(yrs) if yrs else None,
                        "provenance": "openalex_parquet_or_crossref",
                    }
                )
        for v, w in g.coauthor_weights.get(u, {}).items():
            if v in vis_member_set and u < v and w > 0:
                yrs = sorted(g.coauthor_years.get((u, v), set()))
                vis_edges.append(
                    {
                        "source": u,
                        "target": v,
                        "layer": "coauthorship",
                        "directed": False,
                        "weight": w,
                        "first_year": yrs[0] if yrs else None,
                        "last_year": yrs[-1] if yrs else None,
                        "provenance": "openalex_parquet_or_crossref",
                    }
                )
        for v in sorted(vis_member_set):
            if u < v:
                if set(g.author_inst_years.get(u, {}).keys()) & set(g.author_inst_years.get(v, {}).keys()):
                    vis_edges.append(
                        {
                            "source": u,
                            "target": v,
                            "layer": "affiliation",
                            "directed": False,
                            "weight": 1,
                            "provenance": "openalex_or_orcid_or_ror",
                        }
                    )
                if g.author_awards.get(u, set()) & g.author_awards.get(v, set()):
                    vis_edges.append(
                        {
                            "source": u,
                            "target": v,
                            "layer": "funding",
                            "directed": False,
                            "weight": 1,
                            "provenance": "openalex_or_crossref",
                        }
                    )

    alternative_interpretations = [
        "Tightly specialized niche subfield with a genuinely small global researcher population.",
        "Multi-year multi-site consortium or shared clinical/instrument facility naturally generating repeated coauthorship and cross-citation.",
        "Incomplete indexing of external citations or affiliations outside the sampled bibliographic snapshot.",
    ]
    if integrity.get("honest_error_only_notices", 0) > 0:
        alternative_interpretations.append(
            "One or more documented notices in this neighborhood are labeled as honest errors or publisher errors rather than misconduct."
        )

    unanswered_questions = [
        "Are incoming citations supportive, methodological, neutral, or critical in full-text context?",
        "Do shared datasets or experimental protocols reflect independent replication or secondary reuse of one underlying cohort?",
        "Do complete historical institutional employment records (beyond public ORCID/OpenAlex coverage) reveal additional or absent ties?",
    ]

    packet: dict[str, Any] = {
        "format": "estcheck.aletheia.lead-packet.v1",
        "network_id": network_id,
        "campaign_id": campaign_id,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "as_of_year": g.as_of_year,
        "candidate_state": priority["candidate_state"],
        "action_authorised": False,
        "is_misconduct_determination": False,
        "investigative_question": investigative_question,
        "resolved_entities": resolved_entities,
        "network_graph": {"nodes": vis_nodes, "edges": vis_edges},
        "relationship_chronology": temporal.get("yearly_series", []),
        "relevant_publications": relevant_pubs,
        "structural_measurements": {
            "reciprocal_citations": reciprocal,
            "credibility_dependency": dependency,
            "multilayer_reinforcement": multilayer,
            "nominal_independence_audit": nominal_indep,
            "temporal_coordination": temporal,
            "editorial_publishing": editorial,
            "integrity_event_propagation": integrity,
            "cross_entity_inconsistencies": inconsistencies,
            "network_resilience": resilience,
            "apparent_corroboration": corroboration,
        },
        "comparison_baseline": baseline_cmp,
        "investigative_prioritization": priority,
        "primary_source_references": source_snapshots or [],
        "known_data_limitations": [
            "Bibliographic metadata coverage is incomplete for non-DOI venues, unindexed books, and missing ORCID employment entries.",
            "Absence of an observed external citation or affiliation link in the snapshot does not prove non-existence.",
            "Structural convergence identifies an investigative direction, not participant intent or scientific fraud.",
        ],
        "alternative_interpretations": alternative_interpretations,
        "reproducible_methodology": {
            "package": "estcheck.aletheia",
            "schema_version": "estcheck.aletheia.network.v1",
            "community_algorithm": "igraph Leiden modularity partitioning over citation + coauthorship projection",
            "removal_stages": 6,
        },
        "unanswered_questions": unanswered_questions,
        "recommended_further_investigation": [
            "Verify non-CONFIRMED researcher identities against primary institutional directories and ORCID.",
            "Retrieve open-access full texts for high-centrality publications to classify citation stance and primary dataset provenance.",
            "Cross-check documented venue editorial boards for relevant publication years using primary journal archives.",
        ],
    }
    packet["content_sha256"] = _canonical_sha256(packet)
    return packet


def _cross_lang_json_normalize(obj: Any) -> Any:
    """Normalize integer-valued floats (1.0 -> 1) so Python json.dumps and JS WebCrypto canonicalJson match byte-for-byte."""
    if isinstance(obj, bool) or obj is None or isinstance(obj, (int, str)):
        return obj
    if isinstance(obj, float):
        return int(obj) if obj.is_integer() else obj
    if isinstance(obj, list):
        return [_cross_lang_json_normalize(x) for x in obj]
    if isinstance(obj, dict):
        return {str(k): _cross_lang_json_normalize(v) for k, v in obj.items()}
    return str(obj)


def commit_batch_to_estcheck_ledger(
    ledger_db_path: str | Path,
    *,
    object_type: str,
    object_id: str,
    payload: dict[str, Any],
    source_url: str = "https://estcheck.com/data",
    add_anchor: bool = True,
) -> dict[str, Any]:
    """Commit an Aletheia manifest, finding, benchmark, or correction into EstCheck's signed ledger.

    Uses batch commitments (manifests / findings / receipts) — never individually signs millions
    of raw citation edges. Preserves hash chaining, Ed25519 v2 signing, and RFC 6962 Merkle roots.
    """
    from estcheck import config, merkle
    from estcheck.ledger import Ledger

    db_path = Path(ledger_db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    keys_dir = db_path.parent / "keys"

    norm_payload = _cross_lang_json_normalize(payload)
    canonical_payload = {
        "aletheia_object_type": object_type,
        "object_id": object_id,
        "source_url": f"{source_url}#{object_type}:{object_id}",
        "content_sha256": _canonical_sha256(norm_payload),
        "summary": norm_payload,
    }
    ledger = Ledger(db_path=db_path, keys_dir=keys_dir)
    try:
        rec = ledger.append_observation(
            "aletheia.estcheck.com",
            f"aletheia:{object_type}",
            canonical_payload,
            evidence_quality="registry",
            provenance_class=config.PROVENANCE_LIVE,
            fetch_method="aletheia_batch",
            http_status=200,
        )
        chain_head = ledger.chain_head()
        if add_anchor:
            ledger.add_anchor(chain_head, rec["record_hash"], ["aletheia-batch"])
        ckpt = merkle.ledger_merkle_checkpoint(ledger.conn)
        root_hex = ckpt.get("root_hash") or ckpt.get("merkle_root")
        tree_size = int(ckpt.get("tree_size", chain_head))
        key_id = ledger.keys.key_id()
        pub_pem = ledger.keys.public_key_pem()
        lid = ledger.ledger_id()
    finally:
        ledger.close()

    return {
        "format": "estcheck.aletheia.verification-receipt.v1",
        "object_type": object_type,
        "object_id": object_id,
        "ledger_id": lid,
        "record_seq": chain_head,
        "record_id": rec["id"],
        "record_hash": rec["record_hash"],
        "prev_hash": rec["prev_hash"],
        "signature_version": rec.get("sig_version", 2),
        "key_id": key_id,
        "public_key_pem": pub_pem,
        "merkle_root_rfc6962": root_hex,
        "tree_size": tree_size,
        "content_sha256": canonical_payload["content_sha256"],
        "committed_at": rec.get("observed_at"),
        "verification_command": (
            f"estcheck --db {db_path.name} export --out export.json && "
            f"estcheck-verify export.json --public-key <pinned_public_key.pem>"
        ),
    }
