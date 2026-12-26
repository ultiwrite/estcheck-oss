# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Project PRAXIS (EstCheck v0.10.0) — Latent Common-Source Identifiability, GLS Optimal Evidence Count,
Proper Interval Scoring, Value of Information (VOI), and Loss-Tracked Interoperability."""

from __future__ import annotations

from estcheck.aletheia.praxis.identifiability import (
    compute_nested_partial_identification_bounds,
    construct_observationally_equivalent_pair,
    identifiability_classification_summary,
)
from estcheck.aletheia.praxis.models import (
    DEFAULT_VARIANCE_TIERS,
    SENSITIVITY_REGIMES,
    build_hierarchical_variance_kernel,
    compute_praxis_effective_evidence,
    simulate_praxis_foundation_removal,
)
from estcheck.aletheia.praxis.scoring import (
    binary_log_loss,
    brier_score,
    cluster_bootstrap_ci,
    evaluate_interval_predictions,
    selective_risk_coverage,
    winkler_interval_score,
)
from estcheck.aletheia.praxis.voi import recommend_next_evidence

__all__ = [
    "DEFAULT_VARIANCE_TIERS",
    "SENSITIVITY_REGIMES",
    "binary_log_loss",
    "brier_score",
    "build_hierarchical_variance_kernel",
    "cluster_bootstrap_ci",
    "compute_nested_partial_identification_bounds",
    "compute_praxis_effective_evidence",
    "construct_observationally_equivalent_pair",
    "evaluate_interval_predictions",
    "identifiability_classification_summary",
    "recommend_next_evidence",
    "selective_risk_coverage",
    "simulate_praxis_foundation_removal",
    "winkler_interval_score",
]
