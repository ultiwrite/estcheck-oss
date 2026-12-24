# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Interpretable investigative prioritization and candidate lifecycle state machine.

CRITICAL DESIGN RULE:
  Prioritization determines where investigative resources are most likely to produce
  reproducible discoveries — it is NEVER a public fraud probability or misconduct score.
  All component dimensions remain inspectable individually.
"""

from __future__ import annotations

from typing import Any

from estcheck.aletheia import CANDIDATE_STATES


def score_investigative_priority(
    *,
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
    confirmed_identity_share: float,
) -> dict[str, Any]:
    """Compute transparent, decomposed investigative-priority components and initial lifecycle state."""
    b_metrics = baseline_cmp.get("metrics") or {}

    # Decomposed interpretable dimensions in [0, 1]
    z_vals = [
        max(0.0, float(b_metrics.get(k, {}).get("z_score", 0.0)))
        for k in ("weighted_reciprocity", "internal_dependency_ratio", "multilayer_convergence_index", "burst_z_max", "notice_rate")
    ]
    structural_deviation = min(1.0, sum(z_vals) / 10.0)
    layer_breadth = min(1.0, float(multilayer.get("active_layer_count", 0)) / 5.0)
    temporal_persistence = min(1.0, float(temporal.get("span_years", 0)) / 8.0) * (
        0.5 + 0.5 * min(1.0, float(temporal.get("author_window_synchronization_rate", 0.0)))
    )
    identity_confidence = max(0.0, min(1.0, confirmed_identity_share))
    inconsistency_signal = min(1.0, float(inconsistencies.get("inconsistency_count", 0)) / 5.0)
    integrity_context = min(1.0, float(integrity.get("noticed_publications", 0)) / 3.0)
    hidden_tie_signal = float(nominal_indep.get("hidden_tie_rate", 0.0))
    dependency_fragility = (
        0.6 * float(dependency.get("internal_dependency_ratio", 0.0))
        + 0.4 * float(resilience.get("max_lcc_fragmentation_drop", 0.0))
    )
    reproducibility_readiness = 1.0 if baseline_cmp.get("sensitivity", {}).get("stable_across_baseline_choices") else 0.5

    components = {
        "structural_deviation": round(structural_deviation, 4),
        "layer_breadth": round(layer_breadth, 4),
        "temporal_persistence": round(temporal_persistence, 4),
        "identity_confidence": round(identity_confidence, 4),
        "documented_inconsistencies": round(inconsistency_signal, 4),
        "integrity_event_context": round(integrity_context, 4),
        "nominal_vs_historical_ties": round(hidden_tie_signal, 4),
        "dependency_fragility": round(min(1.0, dependency_fragility), 4),
        "baseline_stability": round(reproducibility_readiness, 4),
    }

    # Internal queue ordering index (strictly non-adjudicative, never called a fraud score)
    queue_rank_index = round(
        0.24 * components["structural_deviation"]
        + 0.18 * components["layer_breadth"]
        + 0.14 * components["dependency_fragility"]
        + 0.12 * components["nominal_vs_historical_ties"]
        + 0.10 * components["integrity_event_context"]
        + 0.08 * components["temporal_persistence"]
        + 0.06 * components["documented_inconsistencies"]
        + 0.08 * components["identity_confidence"],
        4,
    )

    # Determine explicit candidate lifecycle state (Discovery vs. Publication separation)
    if identity_confidence < 0.50:
        state = "ENTITY_RESOLUTION_REQUIRED"
    elif (
        queue_rank_index >= 0.42
        and multilayer.get("active_layer_count", 0) >= 3
        and reproducibility_readiness >= 1.0
    ):
        state = "REPRODUCED_OBSERVATION" if integrity.get("noticed_publications", 0) >= 1 or reciprocal.get("reciprocal_pairs", 0) >= 2 else "INVESTIGATIVE_LEAD"
    elif queue_rank_index >= 0.30 and multilayer.get("active_layer_count", 0) >= 2:
        state = "INVESTIGATIVE_LEAD"
    elif queue_rank_index >= 0.18:
        state = "STRUCTURAL_SIGNAL"
    else:
        state = "OBSERVED"

    assert state in CANDIDATE_STATES

    return {
        "internal_queue_rank_index": queue_rank_index,
        "candidate_state": state,
        "components": components,
        "is_misconduct_determination": False,
        "policy_note": (
            "Internal prioritization queue metric only. High priority indicates a structural pattern "
            "worth further reproducible investigation, never a determination of misconduct."
        ),
    }
