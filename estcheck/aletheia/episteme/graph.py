# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Typed Evidence Dependency Graph and DuckDB schema extensions for Project EPISTEME."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from estcheck.aletheia.episteme import (
    CITATION_CONTEXT_CLASSES,
    DEPENDENCY_EDGE_TYPES,
    DEPENDENCY_STATES,
    EPISTEME_SCHEMA_VERSION,
    ORIGIN_TYPES,
)

EPISTEME_DDL = """
CREATE TABLE IF NOT EXISTS episteme_evidence_origins (
    origin_id VARCHAR PRIMARY KEY,
    origin_type VARCHAR NOT NULL,
    canonical_name VARCHAR NOT NULL,
    repository VARCHAR,
    parent_origin_id VARCHAR,
    first_seen_year INTEGER,
    metadata_json VARCHAR,
    provenance_source VARCHAR NOT NULL,
    retrieved_at VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS episteme_dependency_edges (
    edge_id VARCHAR PRIMARY KEY,
    src_id VARCHAR NOT NULL,
    dst_id VARCHAR NOT NULL,
    edge_type VARCHAR NOT NULL,
    dependency_state VARCHAR NOT NULL,
    extraction_method VARCHAR NOT NULL,
    source_provenance VARCHAR NOT NULL,
    temporal_year INTEGER,
    confidence DOUBLE NOT NULL,
    evidence_excerpt VARCHAR,
    metadata_json VARCHAR
);

CREATE TABLE IF NOT EXISTS episteme_citation_contexts (
    context_id VARCHAR PRIMARY KEY,
    citing_pub_id VARCHAR NOT NULL,
    cited_pub_id VARCHAR NOT NULL,
    citing_year INTEGER,
    notice_year INTEGER,
    context_class VARCHAR NOT NULL,
    confidence DOUBLE NOT NULL,
    extraction_method VARCHAR NOT NULL,
    trigger_cues_json VARCHAR,
    provenance_source VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS episteme_campaign_runs (
    campaign_id VARCHAR PRIMARY KEY,
    campaign_name VARCHAR NOT NULL,
    executed_at VARCHAR NOT NULL,
    as_of_year INTEGER,
    corpus_size INTEGER,
    summary_json VARCHAR NOT NULL,
    estcheck_record_hash VARCHAR
);
"""


def ensure_episteme_tables(con: Any) -> None:
    """Create Project EPISTEME tables idempotently inside an AletheiaStore DuckDB connection."""
    con.execute(EPISTEME_DDL)


def export_dependency_schema() -> dict[str, Any]:
    """Return the machine-readable Project EPISTEME typed evidence-dependency schema."""
    return {
        "schema_version": EPISTEME_SCHEMA_VERSION,
        "parent_schema": "estcheck.aletheia.network.v1",
        "license": "Apache-2.0",
        "epistemic_contract": {
            "dependency_equals_misconduct": False,
            "dependency_equals_invalidity": False,
            "requires_provenance_per_edge": True,
            "distinguishes_confirmed_inferred_unresolved": True,
        },
        "seven_non_interchangeable_quantities": [
            "publication_count",
            "citation_count",
            "independent_evidence_count",
            "independent_data_origin_count",
            "independent_methodological_count",
            "independent_institutional_count",
            "independent_replication_count",
        ],
        "origin_types": list(ORIGIN_TYPES),
        "dependency_edge_types": list(DEPENDENCY_EDGE_TYPES),
        "dependency_states": list(DEPENDENCY_STATES),
        "citation_context_classes": list(CITATION_CONTEXT_CLASSES),
        "tables": {
            "episteme_evidence_origins": [
                "origin_id", "origin_type", "canonical_name", "repository",
                "parent_origin_id", "first_seen_year", "metadata_json",
                "provenance_source", "retrieved_at",
            ],
            "episteme_dependency_edges": [
                "edge_id", "src_id", "dst_id", "edge_type", "dependency_state",
                "extraction_method", "source_provenance", "temporal_year",
                "confidence", "evidence_excerpt", "metadata_json",
            ],
            "episteme_citation_contexts": [
                "context_id", "citing_pub_id", "cited_pub_id", "citing_year",
                "notice_year", "context_class", "confidence", "extraction_method",
                "trigger_cues_json", "provenance_source",
            ],
            "episteme_campaign_runs": [
                "campaign_id", "campaign_name", "executed_at", "as_of_year",
                "corpus_size", "summary_json", "estcheck_record_hash",
            ],
        },
    }


@dataclass
class DependencyEdge:
    src_id: str
    dst_id: str
    edge_type: str
    dependency_state: str
    extraction_method: str
    source_provenance: str
    temporal_year: int | None = None
    confidence: float = 0.85
    evidence_excerpt: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def validate(self) -> None:
        if self.edge_type not in DEPENDENCY_EDGE_TYPES:
            raise ValueError(f"Unknown Episteme edge_type: {self.edge_type}")
        if self.dependency_state not in DEPENDENCY_STATES:
            raise ValueError(f"Unknown Episteme dependency_state: {self.dependency_state}")
        if not (0.0 <= self.confidence <= 1.0):
            raise ValueError(f"Invalid confidence: {self.confidence}")


@dataclass
class EvidenceDependencyGraph:
    """In-memory typed bipartite & publication-level evidence-dependency graph."""

    as_of_year: int | None = None
    publications: dict[str, dict[str, Any]] = field(default_factory=dict)
    origins: dict[str, dict[str, Any]] = field(default_factory=dict)
    edges: list[DependencyEdge] = field(default_factory=list)
    pub_to_origins: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    origin_to_pubs: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    pub_to_pipelines: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    pub_to_institutions: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))

    def add_publication(self, pub_id: str, **meta: Any) -> None:
        yr = meta.get("pub_year")
        if self.as_of_year is not None and yr is not None and int(yr) > self.as_of_year:
            return
        self.publications[pub_id] = {"pub_id": pub_id, **meta}

    def add_origin(
        self,
        origin_id: str,
        origin_type: str,
        canonical_name: str,
        *,
        repository: str | None = None,
        parent_origin_id: str | None = None,
        first_seen_year: int | None = None,
        provenance_source: str = "episteme_extractor",
        **meta: Any,
    ) -> None:
        if origin_id not in self.origins:
            self.origins[origin_id] = {
                "origin_id": origin_id,
                "origin_type": origin_type,
                "canonical_name": canonical_name,
                "repository": repository,
                "parent_origin_id": parent_origin_id,
                "first_seen_year": first_seen_year,
                "provenance_source": provenance_source,
                **meta,
            }

    def add_edge(self, edge: DependencyEdge) -> None:
        edge.validate()
        if self.as_of_year is not None and edge.temporal_year is not None and edge.temporal_year > self.as_of_year:
            return
        self.edges.append(edge)
        if edge.src_id in self.publications and edge.dst_id in self.origins:
            otype = self.origins[edge.dst_id].get("origin_type")
            if otype in ("software_pipeline", "eval_harness", "model_family"):
                self.pub_to_pipelines[edge.src_id].add(edge.dst_id)
            elif otype == "institution_lineage":
                self.pub_to_institutions[edge.src_id].add(edge.dst_id)
            else:
                self.pub_to_origins[edge.src_id].add(edge.dst_id)
                self.origin_to_pubs[edge.dst_id].add(edge.src_id)

    def summary(self) -> dict[str, Any]:
        by_type: dict[str, int] = defaultdict(int)
        by_state: dict[str, int] = defaultdict(int)
        for e in self.edges:
            by_type[e.edge_type] += 1
            by_state[e.dependency_state] += 1
        return {
            "as_of_year": self.as_of_year,
            "publications": len(self.publications),
            "evidence_origins": len(self.origins),
            "dependency_edges": len(self.edges),
            "edges_by_type": dict(by_type),
            "edges_by_state": dict(by_state),
        }

    def persist_to_duckdb(self, con: Any) -> dict[str, int]:
        """Persist origins and typed dependency edges into DuckDB tables."""
        import hashlib
        import json

        ensure_episteme_tables(con)
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        o_count = 0
        for oid, meta in self.origins.items():
            con.execute(
                """
                INSERT OR REPLACE INTO episteme_evidence_origins
                (origin_id, origin_type, canonical_name, repository, parent_origin_id,
                 first_seen_year, metadata_json, provenance_source, retrieved_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    oid,
                    meta.get("origin_type", "public_dataset"),
                    meta.get("canonical_name", oid),
                    meta.get("repository"),
                    meta.get("parent_origin_id"),
                    meta.get("first_seen_year"),
                    json.dumps({k: v for k, v in meta.items() if k not in ("origin_id", "origin_type", "canonical_name", "repository", "parent_origin_id", "first_seen_year", "provenance_source")}),
                    meta.get("provenance_source", "episteme_extractor"),
                    now,
                ],
            )
            o_count += 1
        e_count = 0
        for e in self.edges:
            eid = hashlib.sha256(
                f"{e.src_id}|{e.dst_id}|{e.edge_type}|{e.temporal_year}|{e.extraction_method}".encode("utf-8")
            ).hexdigest()[:24]
            con.execute(
                """
                INSERT OR REPLACE INTO episteme_dependency_edges
                (edge_id, src_id, dst_id, edge_type, dependency_state, extraction_method,
                 source_provenance, temporal_year, confidence, evidence_excerpt, metadata_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    eid,
                    e.src_id,
                    e.dst_id,
                    e.edge_type,
                    e.dependency_state,
                    e.extraction_method,
                    e.source_provenance,
                    e.temporal_year,
                    float(e.confidence),
                    (e.evidence_excerpt or "")[:240],
                    json.dumps(e.metadata),
                ],
            )
            e_count += 1
        return {"origins_persisted": o_count, "edges_persisted": e_count}
