"""Corpus quality audit and transparent Historical Scarcity Index (v1).

Measures actual empirical characteristics of an EstCheck SQLite corpus rather
than raw record counts. Exposes every underlying sub-metric, explicit
uncertainty ranges, and sensitivity across multiple weighting schemes.
"""
from __future__ import annotations

import datetime
import hashlib
import math
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path

from .ledger import ledger_identity, utcnow
from .merkle import merkle_root

SCARCITY_VERSION = "estcheck.scarcity.v1"

# Four explicit weighting schemes for sensitivity testing (never hidden behind one score)
WEIGHT_PROFILES: dict[str, dict[str, float]] = {
    "balanced": {
        "temporal_depth": 0.20,
        "observation_uniqueness": 0.15,
        "materiality": 0.20,
        "alternative_source_scarcity": 0.15,
        "independent_provenance": 0.15,
        "commercial_relevance": 0.15,
    },
    "temporal_heavy": {
        "temporal_depth": 0.35,
        "observation_uniqueness": 0.10,
        "materiality": 0.20,
        "alternative_source_scarcity": 0.15,
        "independent_provenance": 0.10,
        "commercial_relevance": 0.10,
    },
    "provenance_heavy": {
        "temporal_depth": 0.15,
        "observation_uniqueness": 0.10,
        "materiality": 0.15,
        "alternative_source_scarcity": 0.15,
        "independent_provenance": 0.35,
        "commercial_relevance": 0.10,
    },
    "commercial_heavy": {
        "temporal_depth": 0.15,
        "observation_uniqueness": 0.10,
        "materiality": 0.30,
        "alternative_source_scarcity": 0.10,
        "independent_provenance": 0.10,
        "commercial_relevance": 0.25,
    },
}


def _parse_ts(ts: str | None) -> datetime.datetime | None:
    if not ts:
        return None
    try:
        clean = ts.replace("Z", "+00:00")
        return datetime.datetime.fromisoformat(clean)
    except ValueError:
        return None


def _hhi(counts: Counter) -> float:
    total = sum(counts.values())
    if total == 0:
        return 0.0
    return round(sum((c / total) ** 2 for c in counts.values()), 4)


def audit_corpus(
    db_path: Path | str,
    *,
    external_witness_count: int = 0,
    expected_cadence_hours: float = 24.0,
) -> dict:
    """Compute comprehensive Front E empirical quality & scarcity metrics on a SQLite ledger."""
    path = Path(db_path)
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "observations" not in tables:
            raise ValueError(f"database at {path} has no observations table")

        obs = conn.execute(
            "SELECT rowid, id, observed_at, domain, source, fetch_method, http_status, "
            "payload, evidence_quality, provenance_class, prev_hash, record_hash, signature, key_id "
            "FROM observations ORDER BY rowid ASC"
        ).fetchall()

        entities = (
            conn.execute("SELECT * FROM entities").fetchall()
            if "entities" in tables else []
        )
        changes = (
            conn.execute("SELECT * FROM commercial_changes").fetchall()
            if "commercial_changes" in tables else []
        )
        propositions = (
            conn.execute("SELECT * FROM commercial_propositions").fetchall()
            if "commercial_propositions" in tables else []
        )
        content_objects = (
            conn.execute("SELECT * FROM content_objects").fetchall()
            if "content_objects" in tables else []
        )
        anchors = (
            conn.execute("SELECT * FROM anchors").fetchall()
            if "anchors" in tables else []
        )
        anchor_ts = (
            conn.execute("SELECT * FROM anchor_timestamps").fetchall()
            if "anchor_timestamps" in tables else []
        )
    finally:
        conn.close()

    total_obs = len(obs)
    genesis_hash = obs[0]["record_hash"] if obs else "0" * 64
    lid = ledger_identity(genesis_hash)
    head_hash = obs[-1]["record_hash"] if obs else "0" * 64
    m_root = merkle_root([r["record_hash"] for r in obs])

    # 1. Domains & entity resolution
    domains = sorted({r["domain"] for r in obs if r["domain"]})
    domain_obs_counts = Counter(r["domain"] for r in obs if r["domain"])
    resolved_entities = len(entities)
    # Check if entities table has legal_name / verified identity fields
    entity_cols = set(entities[0].keys()) if entities else set()
    legal_named = 0
    if "legal_name" in entity_cols:
        legal_named = sum(1 for e in entities if e["legal_name"])
    elif "canonical_name" in entity_cols:
        legal_named = sum(1 for e in entities if e["canonical_name"])

    # 2. Uniqueness, exact duplicates, near duplicates (same domain+source+payload digest)
    payload_digests = []
    domain_source_payload = set()
    exact_dupes = 0
    near_dupes = 0
    by_domain_source: dict[tuple[str, str], list[str]] = defaultdict(list)
    for r in obs:
        p_hash = hashlib.sha256((r["payload"] or "").encode("utf-8")).hexdigest()
        payload_digests.append(p_hash)
        key = (r["domain"], r["source"], p_hash)
        if key in domain_source_payload:
            exact_dupes += 1
        else:
            domain_source_payload.add(key)
        # Near-duplicate proxy: identical normalized content digest on same (domain, source)
        by_domain_source[(r["domain"], r["source"])].append(p_hash)

    unique_payloads = len(domain_source_payload)
    norm_digests = Counter()
    if content_objects:
        co_cols = set(content_objects[0].keys())
        if "normalized_sha256" in co_cols:
            for co in content_objects:
                norm_digests[(co["domain"] if "domain" in co_cols else "", co["normalized_sha256"])] += 1
            near_dupes = sum(c - 1 for c in norm_digests.values() if c > 1)

    # 3. Temporal depth, collection continuity, missing intervals
    parsed_times = [dt for r in obs if (dt := _parse_ts(r["observed_at"])) is not None]
    parsed_times.sort()
    if len(parsed_times) >= 2:
        span_hours = (parsed_times[-1] - parsed_times[0]).total_seconds() / 3600.0
        gaps = []
        for a, b in zip(parsed_times, parsed_times[1:]):
            delta_h = (b - a).total_seconds() / 3600.0
            if delta_h > expected_cadence_hours:
                gaps.append({
                    "from": a.isoformat().replace("+00:00", "Z"),
                    "to": b.isoformat().replace("+00:00", "Z"),
                    "gap_hours": round(delta_h, 2),
                })
        obs_per_day = total_obs / max(span_hours / 24.0, 1e-6)
    else:
        span_hours = 0.0
        gaps = []
        obs_per_day = float(total_obs)

    per_domain_depths = []
    domain_times: dict[str, list[datetime.datetime]] = defaultdict(list)
    for r in obs:
        dt = _parse_ts(r["observed_at"])
        if dt and r["domain"]:
            domain_times[r["domain"]].append(dt)
    for d, dts in domain_times.items():
        dts.sort()
        per_domain_depths.append((dts[-1] - dts[0]).total_seconds() / 3600.0 if len(dts) >= 2 else 0.0)
    median_domain_depth_h = sorted(per_domain_depths)[len(per_domain_depths) // 2] if per_domain_depths else 0.0
    multi_reading_domains = sum(1 for c in domain_obs_counts.values() if c >= 2)

    # 4. Material changes & contradictions
    ch_cols = set(changes[0].keys()) if changes else set()
    consequential_changes = sum(1 for c in changes if "consequential" in ch_cols and c["consequential"])
    uncertain_changes = sum(1 for c in changes if "uncertain" in ch_cols and c["uncertain"])
    change_classes = Counter(c["change_class"] for c in changes if "change_class" in ch_cols)

    prop_cols = set(propositions[0].keys()) if propositions else set()
    contradictions = sum(
        1 for p in propositions
        if ("contradicted" in prop_cols and p["contradicted"])
        or ("status" in prop_cols and str(p["status"]).lower() == "contradicted")
    )

    # Disappeared / unavailable evidence (404/410 after prior 200 on same domain+source)
    status_seq: dict[tuple[str, str], list[int]] = defaultdict(list)
    for r in obs:
        if r["http_status"] is not None:
            status_seq[(r["domain"], r["source"])].append(int(r["http_status"]))
    disappeared_surfaces = sum(
        1 for seq in status_seq.values()
        if any(s == 200 for s in seq) and seq[-1] in (404, 410)
    )
    botwalled_or_restricted = sum(1 for r in obs if (r["http_status"] in (401, 403, 429)) or r["evidence_quality"] == "web_botwalled")

    # 5. Source concentration & independence
    source_counts = Counter(r["source"] for r in obs)
    fetch_counts = Counter(r["fetch_method"] for r in obs)
    quality_counts = Counter(r["evidence_quality"] for r in obs)
    source_hhi = _hhi(source_counts)

    # 6. Signed / unsigned & external witnessing coverage
    signed_obs = sum(1 for r in obs if r["signature"])
    unsigned_obs = total_obs - signed_obs
    signed_ratio = round(signed_obs / total_obs, 4) if total_obs else 0.0
    witnessed_anchors = len(anchor_ts) + int(external_witness_count)
    witness_coverage = 1.0 if (witnessed_anchors > 0 and total_obs > 0) else 0.0

    # 7. Historical Scarcity Index (transparent 6-component model, 0.0–1.0 each)
    # Temporal depth: log-scaled toward 90-day (2,160 h) institutional threshold
    c_temporal = round(min(1.0, math.log1p(span_hours) / math.log1p(2160.0)), 4) if span_hours > 0 else 0.0
    # Uniqueness: fraction of non-exact-duplicate observations
    c_uniqueness = round(unique_payloads / total_obs, 4) if total_obs else 0.0
    # Materiality: observed changes (consequential weighted 1.0, non-consequential 0.25) + contradictions
    material_signal = consequential_changes + 0.25 * max(0, len(changes) - consequential_changes) + contradictions
    c_materiality = round(min(1.0, material_signal / max(10.0, len(domains) * 0.5)), 4) if domains else 0.0
    # Alternative-source scarcity: disappeared surfaces + bot-walled/archived observations + multi-reading longitudinal ratio
    # Explicitly marks high uncertainty because Wayback/CDX live probing is not run inside offline audit
    non_trivial_capture = (disappeared_surfaces + botwalled_or_restricted) / max(1, total_obs)
    longitudinal_ratio = multi_reading_domains / max(1, len(domains))
    c_alt_scarcity = round(min(1.0, 0.6 * non_trivial_capture + 0.4 * longitudinal_ratio * c_temporal), 4)
    # Independent provenance strength: 50% Ed25519 signature coverage + 50% external RFC 3161/OTS witnessing
    c_provenance = round(0.5 * signed_ratio + 0.5 * witness_coverage, 4)
    # Commercial relevance: share of observations with extracted propositions / assertions across commercial surfaces
    prop_density = min(1.0, len(propositions) / max(1, total_obs))
    commercial_surface_ratio = sum(
        1 for r in obs if str(r["source"]).startswith("surface:") or r["source"] in ("site", "rdap", "fdic")
    ) / max(1, total_obs)
    c_commercial = round(0.5 * prop_density + 0.5 * commercial_surface_ratio, 4)

    components = {
        "temporal_depth": {
            "score": c_temporal,
            "basis": f"log-scaled corpus span ({round(span_hours, 2)}h / 2160h 90-day reference)",
            "uncertainty": "low (directly measured from observed_at)",
        },
        "observation_uniqueness": {
            "score": c_uniqueness,
            "basis": f"{unique_payloads} unique (domain, source, payload) tuples of {total_obs} observations",
            "uncertainty": "low (exact digest deduplication; near-duplicates reported separately)",
        },
        "materiality": {
            "score": c_materiality,
            "basis": f"{consequential_changes} consequential changes, {len(changes)} total changes, {contradictions} contradictions",
            "uncertainty": "medium (depends on deterministic extraction recall)",
        },
        "alternative_source_scarcity": {
            "score": c_alt_scarcity,
            "basis": f"{disappeared_surfaces} disappeared surfaces, {botwalled_or_restricted} bot-walled/restricted reads; live Wayback probe not executed offline",
            "uncertainty": "high (requires live archive comparison via substitution benchmark)",
        },
        "independent_provenance": {
            "score": c_provenance,
            "basis": f"signed_ratio={signed_ratio}, external_witnessed_commitments={witnessed_anchors}",
            "uncertainty": "low (cryptographically measurable)",
        },
        "commercial_relevance": {
            "score": c_commercial,
            "basis": f"{len(propositions)} extracted propositions across {len(domains)} domains",
            "uncertainty": "medium (requires buyer validation to confirm willingness to pay)",
        },
    }

    sensitivity = {}
    for profile_name, weights in WEIGHT_PROFILES.items():
        val = sum(components[k]["score"] * w for k, w in weights.items())
        sensitivity[profile_name] = round(val, 4)

    score_values = list(sensitivity.values())
    scarcity_summary = {
        "version": SCARCITY_VERSION,
        "components": components,
        "weight_sensitivity": sensitivity,
        "score_range": {"min": min(score_values), "max": max(score_values), "spread": round(max(score_values) - min(score_values), 4)},
        "research_disclaimer": (
            "Internal empirical research instrument, not a marketing metric. "
            "Inspect individual components and sensitivity spread rather than any single weighted number."
        ),
    }

    return {
        "format": "estcheck.corpus-audit.v1",
        "generated_at": utcnow(),
        "db_path": str(path),
        "lineage": {
            "ledger_id": lid,
            "head_hash": head_hash,
            "merkle_root": m_root,
            "record_count": total_obs,
        },
        "metrics": {
            "distinct_domains": len(domains),
            "resolved_entities_rows": resolved_entities,
            "entities_with_legal_name": legal_named,
            "entity_resolution_confidence": (
                "domain_only_unverified" if legal_named == 0 else "partial_self_reported"
            ),
            "total_observations": total_obs,
            "unique_observations": unique_payloads,
            "exact_duplicate_observations": exact_dupes,
            "near_duplicate_content_objects": near_dupes,
            "observations_per_day": round(obs_per_day, 2),
            "first_observed_at": parsed_times[0].isoformat().replace("+00:00", "Z") if parsed_times else None,
            "last_observed_at": parsed_times[-1].isoformat().replace("+00:00", "Z") if parsed_times else None,
            "historical_depth_hours": round(span_hours, 2),
            "median_domain_depth_hours": round(median_domain_depth_h, 2),
            "multi_reading_domains": multi_reading_domains,
            "missing_intervals_gt_cadence": len(gaps),
            "missing_intervals": gaps[:20],
            "total_changes": len(changes),
            "consequential_changes": consequential_changes,
            "uncertain_changes": uncertain_changes,
            "change_classes": dict(change_classes),
            "propositions_total": len(propositions),
            "contradictory_representations": contradictions,
            "disappeared_surfaces": disappeared_surfaces,
            "botwalled_or_restricted_reads": botwalled_or_restricted,
            "distinct_sources": len(source_counts),
            "source_distribution": dict(source_counts),
            "source_concentration_hhi": source_hhi,
            "fetch_methods": dict(fetch_counts),
            "evidence_quality_distribution": dict(quality_counts),
            "signed_observations": signed_obs,
            "unsigned_observations": unsigned_obs,
            "signed_coverage_ratio": signed_ratio,
            "internal_anchors": len(anchors),
            "externally_witnessed_commitments": witnessed_anchors,
            "recoverability_from_alt_sources": "unmeasured_offline_see_substitution_benchmark",
        },
        "historical_scarcity_index": scarcity_summary,
    }
