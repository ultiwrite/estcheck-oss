# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Project AXIOMA — First-class Scientific Evidence Independence & Assessment Engine.

Extends EstCheck Project EPISTEME with:
1. Canonical 17-class typed evidence-dependency representation separating OBSERVED
   dependencies from INFERRED and UNRESOLVED relationships, with explicit strength,
   uncertainty, provenance, and temporal validity.
2. Strict non-conflation rule: contextual social/organizational ties (SHARED_FUNDING,
   SHARED_AUTHORSHIP, SHARED_INSTITUTIONAL_LINEAGE) never establish scientific
   dependence on their own and are excluded from primary epistemic kernels unless
   explicitly requested in sensitivity branches.
3. Plausible Dependency Graph Ensembles for honest uncertainty intervals under
   incomplete or noisy bibliographic records.
4. Canonical 7-question dependency-adjusted evidence assessment workflow.
"""

from __future__ import annotations

AXIOMA_SCHEMA_VERSION = "estcheck.axioma.independence.v1"

# Complete 17-class canonical evidence-dependency taxonomy (Phase III)
AXIOMA_RELATION_TYPES = (
    "SHARED_DATASET",
    "SHARED_COHORT",
    "SHARED_EXPERIMENTAL_INFRASTRUCTURE",
    "SHARED_ANALYTICAL_PIPELINE",
    "SHARED_FUNDING",
    "SHARED_INSTITUTIONAL_LINEAGE",
    "SHARED_AUTHORSHIP",
    "REUSED_METHOD_ASSUMPTION",
    "REUSED_BENCHMARK",
    "SHARED_FOUNDATIONAL_REF",
    "DIRECT_REPLICATION",
    "CONCEPTUAL_REPLICATION",
    "INDEPENDENT_CORROBORATION",
    "DERIVATIVE_EVIDENCE",
    "CIRCULAR_SUPPORT",
    "RETRACTION_DEPENDENCY",
    "CORRECTION_DEPENDENCY",
)

# Epistemic dependence classes that directly couple evidentiary foundations
PRIMARY_EPISTEMIC_DEPENDENCE_TYPES = frozenset(
    {
        "SHARED_DATASET",
        "SHARED_COHORT",
        "SHARED_EXPERIMENTAL_INFRASTRUCTURE",
        "SHARED_ANALYTICAL_PIPELINE",
        "REUSED_METHOD_ASSUMPTION",
        "REUSED_BENCHMARK",
        "SHARED_FOUNDATIONAL_REF",
        "DERIVATIVE_EVIDENCE",
        "CIRCULAR_SUPPORT",
        "RETRACTION_DEPENDENCY",
        "CORRECTION_DEPENDENCY",
    }
)

# Contextual ties that do NOT by themselves establish scientific dependence
CONTEXTUAL_NON_SUFFICIENT_TYPES = frozenset(
    {
        "SHARED_FUNDING",
        "SHARED_INSTITUTIONAL_LINEAGE",
        "SHARED_AUTHORSHIP",
    }
)

# Positive corroborative / replication relations (distinct from dependency)
CORROBORATION_RELATION_TYPES = frozenset(
    {
        "DIRECT_REPLICATION",
        "CONCEPTUAL_REPLICATION",
        "INDEPENDENT_CORROBORATION",
    }
)

# Default structural coupling weights when constructing a pairwise kernel R_ij
# Contextual ties strictly default to 0.0 in primary epistemic mode.
DEFAULT_RELATION_COUPLING_WEIGHTS: dict[str, float] = {
    "SHARED_DATASET": 0.90,
    "SHARED_COHORT": 0.95,
    "SHARED_EXPERIMENTAL_INFRASTRUCTURE": 0.65,
    "SHARED_ANALYTICAL_PIPELINE": 0.35,
    "SHARED_FUNDING": 0.0,
    "SHARED_INSTITUTIONAL_LINEAGE": 0.0,
    "SHARED_AUTHORSHIP": 0.0,
    "REUSED_METHOD_ASSUMPTION": 0.50,
    "REUSED_BENCHMARK": 0.85,
    "SHARED_FOUNDATIONAL_REF": 0.40,
    "DIRECT_REPLICATION": 0.15,
    "CONCEPTUAL_REPLICATION": 0.05,
    "INDEPENDENT_CORROBORATION": 0.0,
    "DERIVATIVE_EVIDENCE": 0.95,
    "CIRCULAR_SUPPORT": 1.00,
    "RETRACTION_DEPENDENCY": 1.00,
    "CORRECTION_DEPENDENCY": 0.50,
}

# Sensitivity weights used ONLY when explicitly probing social/contextual tie impact
CONTEXTUAL_SENSITIVITY_WEIGHTS: dict[str, float] = {
    "SHARED_FUNDING": 0.20,
    "SHARED_INSTITUTIONAL_LINEAGE": 0.25,
    "SHARED_AUTHORSHIP": 0.30,
}

EPISTEMIC_OBSERVATION_STATES = (
    "OBSERVED",
    "INFERRED",
    "UNRESOLVED",
)

# Backward-compatible mapping from v0.6.0 EPISTEME edge names -> AXIOMA canonical classes
EPISTEME_TO_AXIOMA_RELATION_MAP: dict[str, str] = {
    "SHARED_COHORT": "SHARED_COHORT",
    "SHARED_PUBLIC_DATASET": "SHARED_DATASET",
    "SHARED_EXPERIMENTAL_SAMPLE": "SHARED_EXPERIMENTAL_INFRASTRUCTURE",
    "REUSED_CONTROL_GROUP": "SHARED_COHORT",
    "OVERLAPPING_POPULATION": "SHARED_COHORT",
    "SHARED_SOFTWARE_PIPELINE": "SHARED_ANALYTICAL_PIPELINE",
    "SHARED_IV_SOURCE": "REUSED_METHOD_ASSUMPTION",
    "SHARED_METHOD_ASSUMPTION": "REUSED_METHOD_ASSUMPTION",
    "SHARED_BENCHMARK": "REUSED_BENCHMARK",
    "SHARED_LAB_FACILITY": "SHARED_EXPERIMENTAL_INFRASTRUCTURE",
    "SHARED_FUNDING": "SHARED_FUNDING",
    "SHARED_FOUNDATIONAL_REF": "SHARED_FOUNDATIONAL_REF",
    "DERIVATIVE_ANALYSIS": "DERIVATIVE_EVIDENCE",
    "META_ANALYSIS_OVERLAP": "DERIVATIVE_EVIDENCE",
    "INDEPENDENT_REPLICATION": "INDEPENDENT_CORROBORATION",
    "CONTRADICTORY_EVIDENCE": "INDEPENDENT_CORROBORATION",
    "INTEGRITY_NOTICE_LINK": "RETRACTION_DEPENDENCY",
}

from estcheck.aletheia.axioma.model import (  # noqa: E402
    DependencyRelation,
    EvidenceIndependenceGraph,
    EvidenceNode,
    FoundationNode,
    PlausibleGraphEnsemble,
)

try:
    from estcheck.aletheia.axioma.assessment import (  # noqa: E402
        assess_evidence_independence,
        compare_evidence_collections,
        compute_decomposed_replication_independence,
        compute_jackknife_cca,
        compute_kish_effective_count,
        compute_mass_conserving_origin_credit,
        simulate_foundation_perturbation,
    )
except ImportError:  # pragma: no cover - core install without optional [aletheia] numpy extra
    pass

__all__ = [
    "AXIOMA_RELATION_TYPES",
    "AXIOMA_SCHEMA_VERSION",
    "CONTEXTUAL_NON_SUFFICIENT_TYPES",
    "CONTEXTUAL_SENSITIVITY_WEIGHTS",
    "CORROBORATION_RELATION_TYPES",
    "DEFAULT_RELATION_COUPLING_WEIGHTS",
    "EPISTEME_TO_AXIOMA_RELATION_MAP",
    "EPISTEMIC_OBSERVATION_STATES",
    "PRIMARY_EPISTEMIC_DEPENDENCE_TYPES",
    "DependencyRelation",
    "EvidenceIndependenceGraph",
    "EvidenceNode",
    "FoundationNode",
    "PlausibleGraphEnsemble",
    "assess_evidence_independence",
    "compare_evidence_collections",
    "compute_decomposed_replication_independence",
    "compute_jackknife_cca",
    "compute_kish_effective_count",
    "compute_mass_conserving_origin_credit",
    "simulate_foundation_perturbation",
]
