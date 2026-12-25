# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Project EPISTEME — Scientific Evidence Dependency Auditing within EstCheck Aletheia.

Measures the structural distinction between publication count, citation count,
independent evidence count, independent data-origin count, independent
methodological count, independent institutional count, and independent
replication count — without equating dependency with misconduct or invalidity.
"""

from __future__ import annotations

EPISTEME_SCHEMA_VERSION = "estcheck.episteme.dependency.v1"

DEPENDENCY_EDGE_TYPES = (
    "SHARED_COHORT",
    "SHARED_PUBLIC_DATASET",
    "SHARED_EXPERIMENTAL_SAMPLE",
    "REUSED_CONTROL_GROUP",
    "OVERLAPPING_POPULATION",
    "SHARED_SOFTWARE_PIPELINE",
    "SHARED_IV_SOURCE",
    "SHARED_METHOD_ASSUMPTION",
    "SHARED_BENCHMARK",
    "SHARED_LAB_FACILITY",
    "SHARED_FUNDING",
    "SHARED_FOUNDATIONAL_REF",
    "DERIVATIVE_ANALYSIS",
    "META_ANALYSIS_OVERLAP",
    "INDEPENDENT_REPLICATION",
    "CONTRADICTORY_EVIDENCE",
    "INTEGRITY_NOTICE_LINK",
)

DEPENDENCY_STATES = (
    "CONFIRMED",
    "INFERRED",
    "UNRESOLVED",
)

ORIGIN_TYPES = (
    "cohort",
    "public_dataset",
    "repository_accession",
    "clinical_trial",
    "benchmark_suite",
    "model_family",
    "eval_harness",
    "software_pipeline",
    "iv_source",
    "foundational_paper",
    "institution_lineage",
    "funder_program",
    "primary_study",
)

CITATION_CONTEXT_CLASSES = (
    "pre_disclosure",
    "acknowledges_retraction",
    "uncritical_reliance",
    "historical_or_methodological",
    "critical_citation",
    "ambiguous",
)

__all__ = [
    "CITATION_CONTEXT_CLASSES",
    "DEPENDENCY_EDGE_TYPES",
    "DEPENDENCY_STATES",
    "EPISTEME_SCHEMA_VERSION",
    "ORIGIN_TYPES",
]
