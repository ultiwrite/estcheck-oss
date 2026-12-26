# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Project ANAGNORISIS — Dependency Typology, Unit of Analysis & Estimand Independence.

Explicitly separates:
- Structural connection (co-authorship, citation proximity, shared funding, institutional lineage)
- Statistical/epistemic dependence (shared observations, shared cohort, reused dataset,
  shared pipeline/benchmark, derivative analysis, retraction/correction reliance)
- Positive corroboration (direct replication, conceptual replication, independent corroboration)
- Unit of analysis (publication, study, dataset, cohort, experiment, effect_estimate, claim,
  evidence_generating_process)
- Estimand-level dependence modifier (two studies sharing a cohort MAY be statistically independent
  for disjoint non-overlapping subgroups, and two studies using distinct cohorts MAY be dependent
  if estimating via the same mis-specified instrument/reference panel).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from estcheck.aletheia.axioma import (
    AXIOMA_RELATION_TYPES,
    CONTEXTUAL_NON_SUFFICIENT_TYPES,
    CORROBORATION_RELATION_TYPES,
    PRIMARY_EPISTEMIC_DEPENDENCE_TYPES,
)

UNITS_OF_ANALYSIS: tuple[str, ...] = (
    "publication",
    "study",
    "dataset",
    "cohort",
    "experiment",
    "effect_estimate",
    "claim",
    "evidence_generating_process",
)


@dataclass(frozen=True)
class RelationTypologyEntry:
    relation_type: str
    category: str  # "statistical_epistemic_dependence" | "structural_contextual_connection" | "corroboration_relation"
    induces_error_correlation: str  # "yes_strong" | "yes_moderate" | "conditional_on_estimand" | "no_by_itself" | "reduces_uncertainty"
    typical_unit_of_analysis: str
    variance_tier: str | None
    default_kernel_included: bool
    estimand_modifier_note: str
    non_conflation_rule: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "relation_type": self.relation_type,
            "category": self.category,
            "induces_error_correlation": self.induces_error_correlation,
            "typical_unit_of_analysis": self.typical_unit_of_analysis,
            "variance_tier": self.variance_tier,
            "default_kernel_included": self.default_kernel_included,
            "estimand_modifier_note": self.estimand_modifier_note,
            "non_conflation_rule": self.non_conflation_rule,
        }


DEPENDENCY_TYPOLOGY: dict[str, RelationTypologyEntry] = {
    "SHARED_COHORT": RelationTypologyEntry(
        "SHARED_COHORT",
        "statistical_epistemic_dependence",
        "yes_strong",
        "cohort",
        "data_cohort",
        True,
        "Non-overlapping subgroups (e.g., disjoint age/sex/recruitment wave strata) can reduce correlation near 0.",
        "Distinct from publication count; multiple cohort papers are NOT independent population draws.",
    ),
    "SHARED_DATASET": RelationTypologyEntry(
        "SHARED_DATASET",
        "statistical_epistemic_dependence",
        "yes_strong",
        "dataset",
        "data_cohort",
        True,
        "Disjoint train/test partitions or separate outcome waves reduce correlation relative to identical sample reuse.",
        "Derivative subsets inherit parent dataset ancestry.",
    ),
    "DERIVATIVE_EVIDENCE": RelationTypologyEntry(
        "DERIVATIVE_EVIDENCE",
        "statistical_epistemic_dependence",
        "yes_strong",
        "publication",
        "data_cohort",
        True,
        "Meta-analyses, umbrella reviews, and secondary reanalyses add synthesis value, NOT new primary observations.",
        "Transitively inherits underlying primary study foundations and retraction status.",
    ),
    "CIRCULAR_SUPPORT": RelationTypologyEntry(
        "CIRCULAR_SUPPORT",
        "statistical_epistemic_dependence",
        "yes_strong",
        "claim",
        "data_cohort",
        True,
        "Claim cites itself indirectly via intermediary review/opinion chains.",
        "Provides zero net new independent evidence.",
    ),
    "RETRACTION_DEPENDENCY": RelationTypologyEntry(
        "RETRACTION_DEPENDENCY",
        "statistical_epistemic_dependence",
        "yes_strong",
        "evidence_generating_process",
        "data_cohort",
        True,
        "Only affects estimands that rely on the retracted data/result; critical/historical citations are excluded.",
        "Distinguish notice_date vs citing_pub_date and direct vs indirect (G0->G1->G2) reliance.",
    ),
    "CORRECTION_DEPENDENCY": RelationTypologyEntry(
        "CORRECTION_DEPENDENCY",
        "statistical_epistemic_dependence",
        "conditional_on_estimand",
        "effect_estimate",
        "method_pipeline",
        True,
        "Minor typographical errata do not invalidate effect estimates; numeric/sample corrections modify covariance.",
        "Must never be pooled blindly with full retractions.",
    ),
    "REUSED_BENCHMARK": RelationTypologyEntry(
        "REUSED_BENCHMARK",
        "statistical_epistemic_dependence",
        "yes_moderate",
        "experiment",
        "benchmark_infra",
        True,
        "Two model families evaluated on identical benchmark items share item-level variance and potential contamination.",
        "Shared benchmark name does NOT imply invalid evaluation, only correlated evaluation error.",
    ),
    "SHARED_EXPERIMENTAL_INFRASTRUCTURE": RelationTypologyEntry(
        "SHARED_EXPERIMENTAL_INFRASTRUCTURE",
        "statistical_epistemic_dependence",
        "yes_moderate",
        "experiment",
        "benchmark_infra",
        True,
        "Shared assay, instrument, or lab platform induces systematic calibration correlation.",
        "Does not imply shared participant/sample identity unless SHARED_COHORT/DATASET is also present.",
    ),
    "SHARED_ANALYTICAL_PIPELINE": RelationTypologyEntry(
        "SHARED_ANALYTICAL_PIPELINE",
        "statistical_epistemic_dependence",
        "conditional_on_estimand",
        "evidence_generating_process",
        "method_pipeline",
        True,
        "Independent datasets analyzed through the same code share bug/specification risk, not sampling variance.",
        "Should NOT be given the same coupling weight as shared raw data.",
    ),
    "REUSED_METHOD_ASSUMPTION": RelationTypologyEntry(
        "REUSED_METHOD_ASSUMPTION",
        "statistical_epistemic_dependence",
        "conditional_on_estimand",
        "claim",
        "method_pipeline",
        True,
        "Identical identifying assumptions (e.g., exclusion restriction in Mendelian randomization) couple bias.",
        "Distinct from raw data overlap.",
    ),
    "SHARED_FOUNDATIONAL_REF": RelationTypologyEntry(
        "SHARED_FOUNDATIONAL_REF",
        "statistical_epistemic_dependence",
        "conditional_on_estimand",
        "claim",
        "foundational_ref",
        True,
        "Common theoretical/prior citation couples model framing weakly unless acting as a parameter input.",
        "Citation co-occurrence alone is weak evidence of statistical dependence.",
    ),
    "SHARED_FUNDING": RelationTypologyEntry(
        "SHARED_FUNDING",
        "structural_contextual_connection",
        "no_by_itself",
        "study",
        "contextual",
        False,
        "Potential incentive correlation; NEVER automatically treated as data/statistical dependence.",
        "Strictly excluded from primary epistemic kernels; opt-in sensitivity branch only.",
    ),
    "SHARED_INSTITUTIONAL_LINEAGE": RelationTypologyEntry(
        "SHARED_INSTITUTIONAL_LINEAGE",
        "structural_contextual_connection",
        "no_by_itself",
        "study",
        "contextual",
        False,
        "Shared university/department can reflect collaboration context without shared samples.",
        "Strictly excluded from primary epistemic kernels; opt-in sensitivity branch only.",
    ),
    "SHARED_AUTHORSHIP": RelationTypologyEntry(
        "SHARED_AUTHORSHIP",
        "structural_contextual_connection",
        "no_by_itself",
        "study",
        "contextual",
        False,
        "Same author can run genuinely independent replications on distinct datasets.",
        "Strictly excluded from primary epistemic kernels; opt-in sensitivity branch only.",
    ),
    "DIRECT_REPLICATION": RelationTypologyEntry(
        "DIRECT_REPLICATION",
        "corroboration_relation",
        "reduces_uncertainty",
        "experiment",
        None,
        False,
        "New independent sample testing same protocol; shares methodological assumption risk only.",
        "Positive corroboration, NOT dependence penalty.",
    ),
    "CONCEPTUAL_REPLICATION": RelationTypologyEntry(
        "CONCEPTUAL_REPLICATION",
        "corroboration_relation",
        "reduces_uncertainty",
        "claim",
        None,
        False,
        "Distinct data AND distinct operationalization testing the same underlying hypothesis.",
        "Strongest form of independent corroboration.",
    ),
    "INDEPENDENT_CORROBORATION": RelationTypologyEntry(
        "INDEPENDENT_CORROBORATION",
        "corroboration_relation",
        "reduces_uncertainty",
        "claim",
        None,
        False,
        "No observable shared data, cohort, pipeline, or benchmark foundation.",
        "Negative control for dependency tests.",
    ),
}


def validate_typology_completeness() -> dict[str, Any]:
    """Verify exact 1:1 alignment with canonical 17-class AXIOMA ontology."""
    missing = set(AXIOMA_RELATION_TYPES) - set(DEPENDENCY_TYPOLOGY.keys())
    extra = set(DEPENDENCY_TYPOLOGY.keys()) - set(AXIOMA_RELATION_TYPES)
    epistemic_ok = all(
        DEPENDENCY_TYPOLOGY[k].default_kernel_included for k in PRIMARY_EPISTEMIC_DEPENDENCE_TYPES
    )
    contextual_ok = all(
        not DEPENDENCY_TYPOLOGY[k].default_kernel_included for k in CONTEXTUAL_NON_SUFFICIENT_TYPES
    )
    corrob_ok = all(
        not DEPENDENCY_TYPOLOGY[k].default_kernel_included for k in CORROBORATION_RELATION_TYPES
    )
    return {
        "total_classes": len(DEPENDENCY_TYPOLOGY),
        "missing": sorted(missing),
        "extra": sorted(extra),
        "epistemic_count": len(PRIMARY_EPISTEMIC_DEPENDENCE_TYPES),
        "contextual_count": len(CONTEXTUAL_NON_SUFFICIENT_TYPES),
        "corroboration_count": len(CORROBORATION_RELATION_TYPES),
        "primary_excluded_contextual": contextual_ok,
        "all_invariants_valid": bool(not missing and not extra and epistemic_ok and contextual_ok and corrob_ok),
    }


def evaluate_estimand_independence(
    relation_type: str,
    *,
    unit_of_analysis: str = "study",
    disjoint_population_strata: bool = False,
    disjoint_outcome_variables: bool = False,
    same_reference_panel_or_instrument: bool = False,
    retraction_notice_precedes_citing: bool | None = None,
    citation_stance: str = "unknown",
) -> dict[str, Any]:
    """Determine whether a structural edge induces statistical dependence FOR A GIVEN ESTIMAND."""
    if unit_of_analysis not in UNITS_OF_ANALYSIS:
        raise ValueError(f"Unsupported unit_of_analysis {unit_of_analysis!r}; expected {UNITS_OF_ANALYSIS}")
    entry = DEPENDENCY_TYPOLOGY.get(relation_type)
    if entry is None:
        raise ValueError(f"Unknown relation_type {relation_type!r}")

    if entry.category == "structural_contextual_connection":
        return {
            "relation_type": relation_type,
            "unit_of_analysis": unit_of_analysis,
            "effective_dependence_class": "STRUCTURAL_CONNECTION_ONLY",
            "coupling_multiplier": 0.0,
            "rationale": entry.non_conflation_rule,
        }

    if entry.category == "corroboration_relation":
        return {
            "relation_type": relation_type,
            "unit_of_analysis": unit_of_analysis,
            "effective_dependence_class": "CORROBORATIVE_INDEPENDENCE",
            "coupling_multiplier": 0.0,
            "rationale": entry.estimand_modifier_note,
        }

    # Special retraction/correction gating
    if relation_type == "RETRACTION_DEPENDENCY":
        if citation_stance in ("critical_rebuttal", "retraction_notice", "historical_context"):
            return {
                "relation_type": relation_type,
                "unit_of_analysis": unit_of_analysis,
                "effective_dependence_class": "NON_RELIANT_CITATION",
                "coupling_multiplier": 0.0,
                "rationale": f"Citation stance={citation_stance!r} does not rely on retracted finding as support.",
            }
        if retraction_notice_precedes_citing is False:
            return {
                "relation_type": relation_type,
                "unit_of_analysis": unit_of_analysis,
                "effective_dependence_class": "PRE_RETRACTION_UNAVAILABLE_DISCLOSURE",
                "coupling_multiplier": 0.0,
                "rationale": "Notice was not yet published when citing paper was published (no temporal leakage).",
            }

    # Estimand-level modifiers for data/cohort overlap
    mult = 1.0
    notes: list[str] = []
    if relation_type in ("SHARED_COHORT", "SHARED_DATASET"):
        if disjoint_population_strata:
            mult *= 0.15 if same_reference_panel_or_instrument else 0.05
            notes.append("disjoint_population_strata drastically reduces sampling correlation")
        if disjoint_outcome_variables:
            mult *= 0.50
            notes.append("disjoint_outcome_variables reduces residual error correlation")
    if same_reference_panel_or_instrument and mult < 1.0:
        mult = max(mult, 0.35)
        notes.append("shared reference panel/instrument retains systematic bias coupling")

    cls = "STATISTICAL_DEPENDENCE" if mult >= 0.5 else ("WEAK_DEPENDENCE" if mult > 0.0 else "ESTIMAND_INDEPENDENT")
    return {
        "relation_type": relation_type,
        "unit_of_analysis": unit_of_analysis,
        "effective_dependence_class": cls,
        "coupling_multiplier": round(mult, 4),
        "rationale": "; ".join(notes) if notes else entry.estimand_modifier_note,
    }
