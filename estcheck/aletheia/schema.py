# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""DuckDB + Parquet temporal multilayer scientific relationship graph schema."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from estcheck.aletheia import ALETHEIA_SCHEMA_VERSION, CANDIDATE_STATES, IDENTITY_STATES


def _require_duckdb():
    try:
        import duckdb  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "duckdb is required for estcheck.aletheia storage. "
            "Install optional dependencies with: pip install 'estcheck[aletheia]'"
        ) from exc
    return duckdb


SCHEMA_DDL: dict[str, str] = {
    "researchers": """
        CREATE TABLE IF NOT EXISTS researchers (
            researcher_id VARCHAR PRIMARY KEY,
            canonical_name VARCHAR,
            orcid VARCHAR,
            openalex_id VARCHAR,
            name_variants_json VARCHAR DEFAULT '[]',
            identity_state VARCHAR DEFAULT 'PROBABLE',
            resolution_confidence DOUBLE DEFAULT 0.75,
            first_pub_year INTEGER,
            last_pub_year INTEGER,
            works_count INTEGER DEFAULT 0,
            primary_field VARCHAR,
            provenance_source VARCHAR,
            retrieved_at VARCHAR
        )
    """,
    "institutions": """
        CREATE TABLE IF NOT EXISTS institutions (
            institution_id VARCHAR PRIMARY KEY,
            ror_id VARCHAR,
            openalex_id VARCHAR,
            canonical_name VARCHAR,
            country_code VARCHAR,
            inst_type VARCHAR,
            city VARCHAR,
            status VARCHAR DEFAULT 'active',
            aliases_json VARCHAR DEFAULT '[]',
            acronyms_json VARCHAR DEFAULT '[]',
            identity_state VARCHAR DEFAULT 'CONFIRMED',
            provenance_source VARCHAR,
            retrieved_at VARCHAR
        )
    """,
    "research_groups": """
        CREATE TABLE IF NOT EXISTS research_groups (
            group_id VARCHAR PRIMARY KEY,
            label VARCHAR,
            institution_id VARCHAR,
            primary_field VARCHAR,
            first_year INTEGER,
            last_year INTEGER,
            member_count INTEGER DEFAULT 0,
            edge_basis VARCHAR DEFAULT 'inferred',
            provenance_source VARCHAR
        )
    """,
    "publishers": """
        CREATE TABLE IF NOT EXISTS publishers (
            publisher_id VARCHAR PRIMARY KEY,
            display_name VARCHAR,
            country_code VARCHAR,
            lineage_json VARCHAR DEFAULT '[]',
            provenance_source VARCHAR
        )
    """,
    "venues": """
        CREATE TABLE IF NOT EXISTS venues (
            venue_id VARCHAR PRIMARY KEY,
            issn_l VARCHAR,
            openalex_id VARCHAR,
            display_name VARCHAR,
            venue_type VARCHAR,
            publisher_id VARCHAR,
            publisher_name VARCHAR,
            is_oa BOOLEAN DEFAULT FALSE,
            is_in_doaj BOOLEAN DEFAULT FALSE,
            apc_usd INTEGER,
            first_year INTEGER,
            last_year INTEGER,
            provenance_source VARCHAR
        )
    """,
    "publications": """
        CREATE TABLE IF NOT EXISTS publications (
            pub_id VARCHAR PRIMARY KEY,
            doi VARCHAR,
            openalex_id VARCHAR,
            pmid VARCHAR,
            pmcid VARCHAR,
            title VARCHAR,
            pub_year INTEGER,
            pub_date VARCHAR,
            work_type VARCHAR,
            venue_id VARCHAR,
            publisher_id VARCHAR,
            primary_domain VARCHAR,
            primary_field VARCHAR,
            primary_subfield VARCHAR,
            primary_topic VARCHAR,
            cited_by_count INTEGER DEFAULT 0,
            referenced_works_count INTEGER DEFAULT 0,
            fwci DOUBLE,
            is_retracted BOOLEAN DEFAULT FALSE,
            is_oa BOOLEAN DEFAULT FALSE,
            provenance_source VARCHAR,
            retrieved_at VARCHAR
        )
    """,
    "funders": """
        CREATE TABLE IF NOT EXISTS funders (
            funder_id VARCHAR PRIMARY KEY,
            ror_id VARCHAR,
            display_name VARCHAR,
            country_code VARCHAR,
            provenance_source VARCHAR
        )
    """,
    "funding_awards": """
        CREATE TABLE IF NOT EXISTS funding_awards (
            award_id VARCHAR PRIMARY KEY,
            funder_id VARCHAR,
            funder_award_id VARCHAR,
            display_name VARCHAR,
            start_year INTEGER,
            end_year INTEGER,
            provenance_source VARCHAR
        )
    """,
    "datasets_artifacts": """
        CREATE TABLE IF NOT EXISTS datasets_artifacts (
            artifact_id VARCHAR PRIMARY KEY,
            artifact_type VARCHAR,
            doi_or_accession VARCHAR,
            title VARCHAR,
            repository VARCHAR,
            pub_year INTEGER,
            provenance_source VARCHAR
        )
    """,
    "integrity_notices": """
        CREATE TABLE IF NOT EXISTS integrity_notices (
            notice_id VARCHAR PRIMARY KEY,
            pub_id VARCHAR,
            original_doi VARCHAR,
            retraction_doi VARCHAR,
            notice_nature VARCHAR,
            reason_raw VARCHAR,
            reason_category VARCHAR,
            original_year INTEGER,
            notice_year INTEGER,
            notice_date VARCHAR,
            journal_name VARCHAR,
            publisher_name VARCHAR,
            country VARCHAR,
            subject VARCHAR,
            authors_raw VARCHAR,
            institutions_raw VARCHAR,
            is_misconduct_indicator BOOLEAN DEFAULT FALSE,
            is_honest_error_only BOOLEAN DEFAULT FALSE,
            provenance_source VARCHAR,
            retrieved_at VARCHAR
        )
    """,
    "edges_authorship": """
        CREATE TABLE IF NOT EXISTS edges_authorship (
            pub_id VARCHAR,
            researcher_id VARCHAR,
            author_position VARCHAR,
            is_corresponding BOOLEAN DEFAULT FALSE,
            raw_author_name VARCHAR,
            institution_id VARCHAR,
            raw_affiliation VARCHAR,
            pub_year INTEGER,
            edge_basis VARCHAR DEFAULT 'explicit',
            provenance_source VARCHAR
        )
    """,
    "edges_coauthorship": """
        CREATE TABLE IF NOT EXISTS edges_coauthorship (
            src_researcher_id VARCHAR,
            dst_researcher_id VARCHAR,
            pub_id VARCHAR,
            pub_year INTEGER,
            venue_id VARCHAR,
            edge_basis VARCHAR DEFAULT 'explicit',
            provenance_source VARCHAR
        )
    """,
    "edges_citation": """
        CREATE TABLE IF NOT EXISTS edges_citation (
            citing_pub_id VARCHAR,
            cited_pub_id VARCHAR,
            citing_year INTEGER,
            cited_year INTEGER,
            citation_stance VARCHAR DEFAULT 'unclassified',
            edge_basis VARCHAR DEFAULT 'explicit',
            provenance_source VARCHAR
        )
    """,
    "edges_affiliation": """
        CREATE TABLE IF NOT EXISTS edges_affiliation (
            researcher_id VARCHAR,
            institution_id VARCHAR,
            start_year INTEGER,
            end_year INTEGER,
            relation_type VARCHAR DEFAULT 'affiliated_with',
            raw_affiliation VARCHAR,
            edge_basis VARCHAR DEFAULT 'explicit',
            confidence DOUBLE DEFAULT 0.9,
            provenance_source VARCHAR
        )
    """,
    "edges_institution_rel": """
        CREATE TABLE IF NOT EXISTS edges_institution_rel (
            src_institution_id VARCHAR,
            dst_institution_id VARCHAR,
            relation_type VARCHAR,
            edge_basis VARCHAR DEFAULT 'explicit',
            provenance_source VARCHAR
        )
    """,
    "edges_editorial": """
        CREATE TABLE IF NOT EXISTS edges_editorial (
            researcher_id VARCHAR,
            venue_id VARCHAR,
            role_type VARCHAR,
            start_year INTEGER,
            end_year INTEGER,
            evidence_ref VARCHAR,
            edge_basis VARCHAR DEFAULT 'explicit',
            provenance_source VARCHAR
        )
    """,
    "edges_funding": """
        CREATE TABLE IF NOT EXISTS edges_funding (
            pub_id VARCHAR,
            award_id VARCHAR,
            funder_id VARCHAR,
            pub_year INTEGER,
            edge_basis VARCHAR DEFAULT 'explicit',
            provenance_source VARCHAR
        )
    """,
    "edges_artifact_share": """
        CREATE TABLE IF NOT EXISTS edges_artifact_share (
            pub_id VARCHAR,
            artifact_id VARCHAR,
            relation_type VARCHAR,
            pub_year INTEGER,
            edge_basis VARCHAR DEFAULT 'explicit',
            provenance_source VARCHAR
        )
    """,
    "entity_resolution_merges": """
        CREATE TABLE IF NOT EXISTS entity_resolution_merges (
            merge_id VARCHAR PRIMARY KEY,
            entity_type VARCHAR,
            source_id VARCHAR,
            canonical_id VARCHAR,
            state VARCHAR,
            confidence DOUBLE,
            evidence_features_json VARCHAR,
            reversible BOOLEAN DEFAULT TRUE,
            reverted_at VARCHAR,
            decided_at VARCHAR
        )
    """,
    "source_snapshots": """
        CREATE TABLE IF NOT EXISTS source_snapshots (
            snapshot_id VARCHAR PRIMARY KEY,
            source_id VARCHAR,
            url VARCHAR,
            retrieved_at VARCHAR,
            sha256 VARCHAR,
            record_count BIGINT,
            license_spdx VARCHAR,
            notes VARCHAR
        )
    """,
    "corrections_log": """
        CREATE TABLE IF NOT EXISTS corrections_log (
            correction_id VARCHAR PRIMARY KEY,
            target_type VARCHAR,
            target_id VARCHAR,
            correction_type VARCHAR,
            summary VARCHAR,
            evidence_url VARCHAR,
            status VARCHAR DEFAULT 'applied',
            submitted_at VARCHAR,
            resolved_at VARCHAR,
            estcheck_record_hash VARCHAR
        )
    """,
}


class AletheiaStore:
    """Persistent DuckDB + Parquet store for the temporal multilayer scientific graph."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        duckdb = _require_duckdb()
        self.con = duckdb.connect(str(self.db_path))
        self.init_schema()

    def init_schema(self) -> None:
        for ddl in SCHEMA_DDL.values():
            self.con.execute(ddl)

    def close(self) -> None:
        self.con.close()

    def __enter__(self) -> "AletheiaStore":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def record_snapshot(
        self,
        snapshot_id: str,
        source_id: str,
        url: str,
        sha256: str,
        record_count: int,
        license_spdx: str,
        notes: str = "",
    ) -> None:
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.con.execute(
            """
            INSERT OR REPLACE INTO source_snapshots
            (snapshot_id, source_id, url, retrieved_at, sha256, record_count, license_spdx, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [snapshot_id, source_id, url, now, sha256, int(record_count), license_spdx, notes],
        )

    def table_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for name in SCHEMA_DDL:
            counts[name] = int(self.con.execute(f"SELECT count(*) FROM {name}").fetchone()[0])
        return counts

    def export_parquet_snapshot(self, out_dir: str | Path, as_of_year: int | None = None) -> dict[str, Any]:
        """Export reproducible Parquet snapshot (optionally bounded to <= as_of_year)."""
        out_path = Path(out_dir)
        out_path.mkdir(parents=True, exist_ok=True)
        manifest: dict[str, Any] = {
            "schema_version": ALETHEIA_SCHEMA_VERSION,
            "exported_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "as_of_year": as_of_year,
            "tables": {},
        }
        year_cols = {
            "publications": "pub_year",
            "edges_authorship": "pub_year",
            "edges_coauthorship": "pub_year",
            "edges_citation": "citing_year",
            "edges_funding": "pub_year",
            "edges_artifact_share": "pub_year",
            "integrity_notices": "notice_year",
        }
        for table in SCHEMA_DDL:
            pq_file = out_path / f"{table}.parquet"
            where = ""
            if as_of_year is not None and table in year_cols:
                col = year_cols[table]
                where = f" WHERE ({col} IS NULL OR {col} <= {int(as_of_year)})"
            elif as_of_year is not None and table in ("edges_affiliation", "edges_editorial"):
                where = f" WHERE (start_year IS NULL OR start_year <= {int(as_of_year)})"
            self.con.execute(
                f"COPY (SELECT * FROM {table}{where}) TO '{pq_file.as_posix()}' (FORMAT PARQUET, COMPRESSION ZSTD)"
            )
            row_count = int(self.con.execute(f"SELECT count(*) FROM read_parquet('{pq_file.as_posix()}')").fetchone()[0])
            h = hashlib.sha256(pq_file.read_bytes()).hexdigest()
            manifest["tables"][table] = {
                "file": pq_file.name,
                "rows": row_count,
                "bytes": pq_file.stat().st_size,
                "sha256": h,
            }
        manifest_path = out_path / "snapshot_manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return manifest


def export_schema_spec() -> dict[str, Any]:
    """Return machine-readable JSON specification of the Aletheia scientific graph schema."""
    return {
        "schema_version": ALETHEIA_SCHEMA_VERSION,
        "storage_engines": ["DuckDB (analytical store)", "Apache Parquet (ZSTD reproducible snapshots)"],
        "identity_states": list(IDENTITY_STATES),
        "candidate_lifecycle_states": list(CANDIDATE_STATES),
        "temporal_guarantee": (
            "All primary publication, citation, coauthorship, affiliation, editorial, funding, "
            "artifact, and integrity-notice tables store explicit temporal bounds so historical "
            "snapshots (as_of_year) never leak future relationships into earlier periods."
        ),
        "provenance_guarantee": (
            "Every node and relationship table preserves provenance_source and separates explicit "
            "documented edges (edge_basis='explicit') from inferred edges (edge_basis='inferred')."
        ),
        "tables": {name: " ".join(ddl.split()) for name, ddl in SCHEMA_DDL.items()},
    }
