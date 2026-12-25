# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""First-class evidence-independence graph and plausible-graph ensemble data structures."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from estcheck.aletheia.axioma import (
    AXIOMA_RELATION_TYPES,
    CONTEXTUAL_NON_SUFFICIENT_TYPES,
    DEFAULT_RELATION_COUPLING_WEIGHTS,
    EPISTEME_TO_AXIOMA_RELATION_MAP,
    EPISTEMIC_OBSERVATION_STATES,
    PRIMARY_EPISTEMIC_DEPENDENCE_TYPES,
)


def normalize_relation_type(rel_type: str) -> str:
    """Normalize an AXIOMA or legacy EPISTEME edge type into the canonical 17-class ontology."""
    rt = str(rel_type).strip().upper()
    if rt in AXIOMA_RELATION_TYPES:
        return rt
    if rt in EPISTEME_TO_AXIOMA_RELATION_MAP:
        return EPISTEME_TO_AXIOMA_RELATION_MAP[rt]
    raise ValueError(f"Unsupported relation_type {rel_type!r}; expected one of {AXIOMA_RELATION_TYPES}")


def normalize_epistemic_status(status: str) -> str:
    """Normalize legacy CONFIRMED/INFERRED/UNRESOLVED into OBSERVED/INFERRED/UNRESOLVED."""
    st = str(status).strip().upper()
    if st == "CONFIRMED":
        return "OBSERVED"
    if st in EPISTEMIC_OBSERVATION_STATES:
        return st
    raise ValueError(f"Unsupported epistemic_status {status!r}; expected one of {EPISTEMIC_OBSERVATION_STATES}")


@dataclass(frozen=True)
class EvidenceNode:
    """A scientific evidence item (study, systematic review, benchmark evaluation, claim)."""

    evidence_id: str
    title: str = ""
    doi: str | None = None
    pub_year: int | None = None
    domain: str = "general"
    study_type: str = "primary_study"
    is_retracted: bool = False
    retraction_year: int | None = None
    is_corrected: bool = False
    correction_year: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "evidence_id": self.evidence_id,
            "title": self.title,
            "doi": self.doi,
            "pub_year": self.pub_year,
            "domain": self.domain,
            "study_type": self.study_type,
            "is_retracted": self.is_retracted,
            "retraction_year": self.retraction_year,
            "is_corrected": self.is_corrected,
            "correction_year": self.correction_year,
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True)
class FoundationNode:
    """An underlying evidence foundation (cohort, dataset, benchmark, facility, pipeline, trial, paper)."""

    foundation_id: str
    foundation_type: str
    label: str = ""
    canonical_uri: str | None = None
    parent_foundation_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "foundation_id": self.foundation_id,
            "foundation_type": self.foundation_type,
            "label": self.label or self.foundation_id,
            "canonical_uri": self.canonical_uri,
            "parent_foundation_id": self.parent_foundation_id,
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True)
class DependencyRelation:
    """A typed, provenance-bearing dependency or corroboration relationship.

    Can link either:
    - an evidence node -> a foundation node (bipartite provenance edge), or
    - an evidence node -> another evidence node (direct derivation, replication,
      circularity, retraction/correction reliance, or contextual overlap).
    """

    source_id: str
    target_id: str
    relation_type: str
    epistemic_status: str = "OBSERVED"
    dependency_strength: float = 1.0
    uncertainty: float = 0.0
    provenance: str = "unspecified"
    extraction_method: str = "deterministic"
    valid_from: int | None = None
    valid_to: int | None = None
    disclosed_year: int | None = None
    evidence_excerpt: str = ""

    def __post_init__(self) -> None:
        rt = normalize_relation_type(self.relation_type)
        st = normalize_epistemic_status(self.epistemic_status)
        object.__setattr__(self, "relation_type", rt)
        object.__setattr__(self, "epistemic_status", st)
        if not (0.0 <= float(self.dependency_strength) <= 1.0):
            raise ValueError(f"dependency_strength must lie in [0, 1], got {self.dependency_strength}")
        if not (0.0 <= float(self.uncertainty) <= 1.0):
            raise ValueError(f"uncertainty must lie in [0, 1], got {self.uncertainty}")

    @property
    def is_primary_epistemic(self) -> bool:
        return self.relation_type in PRIMARY_EPISTEMIC_DEPENDENCE_TYPES

    @property
    def is_contextual_only(self) -> bool:
        return self.relation_type in CONTEXTUAL_NON_SUFFICIENT_TYPES

    @property
    def effective_weight(self) -> float:
        """Confidence-discounted strength for INFERRED edges; full strength for OBSERVED; 0 for UNRESOLVED."""
        if self.epistemic_status == "UNRESOLVED":
            return 0.0
        base = float(self.dependency_strength) * DEFAULT_RELATION_COUPLING_WEIGHTS.get(self.relation_type, 0.5)
        if self.epistemic_status == "INFERRED":
            return base * max(0.0, 1.0 - float(self.uncertainty))
        return base

    def is_visible_as_of(self, as_of_year: int) -> bool:
        """Strict hindsight-free visibility check: never leaks future disclosures."""
        if self.disclosed_year is not None and self.disclosed_year > as_of_year:
            return False
        if self.valid_from is not None and self.valid_from > as_of_year:
            return False
        return True

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "target_id": self.target_id,
            "relation_type": self.relation_type,
            "epistemic_status": self.epistemic_status,
            "dependency_strength": round(float(self.dependency_strength), 4),
            "uncertainty": round(float(self.uncertainty), 4),
            "provenance": self.provenance,
            "extraction_method": self.extraction_method,
            "valid_from": self.valid_from,
            "valid_to": self.valid_to,
            "disclosed_year": self.disclosed_year,
            "is_primary_epistemic": self.is_primary_epistemic,
            "is_contextual_only": self.is_contextual_only,
            "evidence_excerpt": self.evidence_excerpt,
        }


class EvidenceIndependenceGraph:
    """Canonical temporal, provenance-preserving graph of evidence items and foundations."""

    def __init__(self, *, graph_id: str = "axioma_graph", claim_context: str = "") -> None:
        self.graph_id = graph_id
        self.claim_context = claim_context
        self.evidence: dict[str, EvidenceNode] = {}
        self.foundations: dict[str, FoundationNode] = {}
        self.relations: list[DependencyRelation] = []

    def add_evidence(self, node: EvidenceNode) -> None:
        self.evidence[node.evidence_id] = node

    def add_foundation(self, node: FoundationNode) -> None:
        self.foundations[node.foundation_id] = node

    def add_relation(self, rel: DependencyRelation) -> None:
        self.relations.append(rel)

    def slice_as_of(self, as_of_year: int) -> "EvidenceIndependenceGraph":
        """Return a strictly hindsight-free temporal view masking future papers, edges, and notices."""
        out = EvidenceIndependenceGraph(
            graph_id=f"{self.graph_id}@as_of_{as_of_year}",
            claim_context=self.claim_context,
        )
        for fid, fnode in self.foundations.items():
            out.add_foundation(fnode)
        for eid, enode in self.evidence.items():
            if enode.pub_year is not None and enode.pub_year > as_of_year:
                continue
            # Mask retrospective retraction / correction status if disclosed after as_of_year (Vector 5 fix)
            vis_retracted = bool(
                enode.is_retracted
                and enode.retraction_year is not None
                and enode.retraction_year <= as_of_year
            )
            vis_corrected = bool(
                enode.is_corrected
                and enode.correction_year is not None
                and enode.correction_year <= as_of_year
            )
            out.add_evidence(
                EvidenceNode(
                    evidence_id=enode.evidence_id,
                    title=enode.title,
                    doi=enode.doi,
                    pub_year=enode.pub_year,
                    domain=enode.domain,
                    study_type=enode.study_type,
                    is_retracted=vis_retracted,
                    retraction_year=enode.retraction_year if vis_retracted else None,
                    is_corrected=vis_corrected,
                    correction_year=enode.correction_year if vis_corrected else None,
                    metadata=dict(enode.metadata),
                )
            )
        valid_ids = set(out.evidence.keys()) | set(out.foundations.keys())
        for rel in self.relations:
            if rel.source_id not in valid_ids or rel.target_id not in valid_ids:
                continue
            if not rel.is_visible_as_of(as_of_year):
                continue
            out.add_relation(rel)
        return out

    def evidence_to_foundations(
        self,
        *,
        include_inferred: bool = True,
        include_contextual: bool = False,
        foundation_types: set[str] | None = None,
    ) -> dict[str, set[str]]:
        """Project bipartite evidence -> foundation incidence under explicit epistemic filters."""
        mapping: dict[str, set[str]] = {eid: set() for eid in sorted(self.evidence)}
        for rel in self.relations:
            if rel.source_id not in self.evidence or rel.target_id not in self.foundations:
                continue
            if rel.epistemic_status == "UNRESOLVED":
                continue
            if rel.epistemic_status == "INFERRED" and not include_inferred:
                continue
            if rel.is_contextual_only and not include_contextual:
                continue
            if not rel.is_primary_epistemic and not (include_contextual and rel.is_contextual_only):
                continue
            if foundation_types is not None:
                ft = self.foundations[rel.target_id].foundation_type
                if ft not in foundation_types:
                    continue
            mapping[rel.source_id].add(rel.target_id)
        return mapping

    def summary(self) -> dict[str, Any]:
        by_status: dict[str, int] = defaultdict(int)
        by_type: dict[str, int] = defaultdict(int)
        for rel in self.relations:
            by_status[rel.epistemic_status] += 1
            by_type[rel.relation_type] += 1
        return {
            "graph_id": self.graph_id,
            "evidence_count": len(self.evidence),
            "foundation_count": len(self.foundations),
            "relation_count": len(self.relations),
            "observed_relations": by_status["OBSERVED"],
            "inferred_relations": by_status["INFERRED"],
            "unresolved_relations": by_status["UNRESOLVED"],
            "relations_by_type": dict(sorted(by_type.items())),
            "non_conflation_rule": (
                "SHARED_FUNDING, SHARED_AUTHORSHIP, and SHARED_INSTITUTIONAL_LINEAGE are tracked "
                "as contextual edges and excluded from primary epistemic coupling unless explicitly enabled."
            ),
        }

    @classmethod
    def from_pub_origins(
        cls,
        pub_origins: dict[str, set[str]],
        *,
        graph_id: str = "imported_origins",
        relation_type: str = "SHARED_COHORT",
        foundation_type: str = "cohort",
        epistemic_status: str = "OBSERVED",
        pub_years: dict[str, int] | None = None,
        pub_pipelines: dict[str, set[str]] | None = None,
        provenance: str = "imported_bipartite_incidence",
    ) -> "EvidenceIndependenceGraph":
        g = cls(graph_id=graph_id)
        years = pub_years or {}
        for pid in sorted(pub_origins):
            g.add_evidence(EvidenceNode(evidence_id=pid, pub_year=years.get(pid)))
            for oid in sorted(pub_origins[pid]):
                if oid not in g.foundations:
                    g.add_foundation(FoundationNode(foundation_id=oid, foundation_type=foundation_type, label=oid))
                g.add_relation(
                    DependencyRelation(
                        source_id=pid,
                        target_id=oid,
                        relation_type=relation_type,
                        epistemic_status=epistemic_status,
                        dependency_strength=1.0,
                        uncertainty=0.0 if epistemic_status == "OBSERVED" else 0.25,
                        provenance=provenance,
                    )
                )
        if pub_pipelines:
            for pid, pipes in sorted(pub_pipelines.items()):
                if pid not in g.evidence:
                    g.add_evidence(EvidenceNode(evidence_id=pid, pub_year=years.get(pid)))
                for pipe_id in sorted(pipes):
                    fid = f"pipeline:{pipe_id}" if not pipe_id.startswith("pipeline:") else pipe_id
                    if fid not in g.foundations:
                        g.add_foundation(FoundationNode(foundation_id=fid, foundation_type="software_pipeline", label=pipe_id))
                    g.add_relation(
                        DependencyRelation(
                            source_id=pid,
                            target_id=fid,
                            relation_type="SHARED_ANALYTICAL_PIPELINE",
                            epistemic_status=epistemic_status,
                            dependency_strength=1.0,
                            uncertainty=0.1,
                            provenance=provenance,
                        )
                    )
        return g


@dataclass
class PlausibleGraphEnsemble:
    """Represents multiple plausible dependency graphs when underlying records are incomplete."""

    ensemble_id: str
    graphs: dict[str, EvidenceIndependenceGraph]
    scenario_descriptions: dict[str, str]

    @classmethod
    def build_default(cls, base: EvidenceIndependenceGraph) -> "PlausibleGraphEnsemble":
        """Construct 4 canonical plausible realizations of an incomplete dependency graph.

        1. observed_only: Strictly OBSERVED primary epistemic dependencies (optimistic bound).
        2. observed_plus_inferred: Primary epistemic dependencies including confidence-weighted INFERRED edges.
        3. unresolved_clustered_worst_case: Maps all evidence nodes lacking any observed/inferred
           foundation onto the single most frequent observed foundation (conservative lower bound).
        4. contextual_ties_included: Sensitivity graph activating SHARED_FUNDING / AUTHORSHIP / INSTITUTION.
        """
        g_obs = EvidenceIndependenceGraph(graph_id=f"{base.graph_id}:observed_only", claim_context=base.claim_context)
        g_inf = EvidenceIndependenceGraph(graph_id=f"{base.graph_id}:observed_plus_inferred", claim_context=base.claim_context)
        g_cons = EvidenceIndependenceGraph(graph_id=f"{base.graph_id}:unresolved_clustered", claim_context=base.claim_context)
        g_ctx = EvidenceIndependenceGraph(graph_id=f"{base.graph_id}:contextual_sensitivity", claim_context=base.claim_context)

        for g in (g_obs, g_inf, g_cons, g_ctx):
            for en in base.evidence.values():
                g.add_evidence(en)
            for fn in base.foundations.values():
                g.add_foundation(fn)

        foundation_counts: dict[str, int] = defaultdict(int)
        resolved_eids: set[str] = set()
        for rel in base.relations:
            if rel.is_primary_epistemic and rel.epistemic_status == "OBSERVED":
                g_obs.add_relation(rel)
                g_inf.add_relation(rel)
                g_cons.add_relation(rel)
                g_ctx.add_relation(rel)
                if rel.target_id in base.foundations:
                    foundation_counts[rel.target_id] += 1
                    resolved_eids.add(rel.source_id)
            elif rel.is_primary_epistemic and rel.epistemic_status == "INFERRED":
                g_inf.add_relation(rel)
                g_cons.add_relation(rel)
                g_ctx.add_relation(rel)
                if rel.target_id in base.foundations:
                    foundation_counts[rel.target_id] += 1
                    resolved_eids.add(rel.source_id)
            elif rel.is_contextual_only and rel.epistemic_status != "UNRESOLVED":
                g_ctx.add_relation(rel)

        # Conservative unresolved clustering: link unresolved studies to dominant foundation
        if foundation_counts:
            dominant_fid = sorted(foundation_counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
            for eid in sorted(base.evidence):
                if eid not in resolved_eids:
                    g_cons.add_relation(
                        DependencyRelation(
                            source_id=eid,
                            target_id=dominant_fid,
                            relation_type="SHARED_DATASET",
                            epistemic_status="INFERRED",
                            dependency_strength=0.85,
                            uncertainty=0.50,
                            provenance="plausible_ensemble_conservative_unresolved_bound",
                        )
                    )

        return cls(
            ensemble_id=f"{base.graph_id}:ensemble",
            graphs={
                "observed_only": g_obs,
                "observed_plus_inferred": g_inf,
                "unresolved_clustered": g_cons,
                "contextual_sensitivity": g_ctx,
            },
            scenario_descriptions={
                "observed_only": "Strictly OBSERVED primary epistemic edges; excludes INFERRED and contextual ties.",
                "observed_plus_inferred": "Primary epistemic model including confidence-weighted INFERRED edges.",
                "unresolved_clustered": "Conservative lower bound assigning unresolved studies to the dominant foundation.",
                "contextual_sensitivity": "Sensitivity check activating SHARED_FUNDING / AUTHORSHIP / INSTITUTION ties.",
            },
        )
