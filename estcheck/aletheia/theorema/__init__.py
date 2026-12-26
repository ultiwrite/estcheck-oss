# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Project THEOREMA — Transitive Ancestry, EDBench v1.0 Reference Benchmark & Reproducibility."""

from estcheck.aletheia.theorema.ancestry import (
    BENCHMARK_ANCESTRY_DAG,
    DATASET_ANCESTRY_DAG,
    AncestryEdge,
    collapse_origins_to_root_ancestors,
    evaluate_ancestry_compression,
    resolve_root_ancestors,
)
from estcheck.aletheia.theorema.benchmark import (
    BENCHMARK_CLASSES,
    EDBENCH_VERSION,
    ERROR_TAXONOMY,
    PARADIGMS,
    BenchmarkPrediction,
    evaluate_all_baselines,
    generate_edbench_corpus,
    load_edbench_split,
    score_evaluator,
)

__all__ = [
    "AncestryEdge",
    "BENCHMARK_ANCESTRY_DAG",
    "BENCHMARK_CLASSES",
    "DATASET_ANCESTRY_DAG",
    "EDBENCH_VERSION",
    "ERROR_TAXONOMY",
    "PARADIGMS",
    "BenchmarkPrediction",
    "collapse_origins_to_root_ancestors",
    "evaluate_all_baselines",
    "evaluate_ancestry_compression",
    "generate_edbench_corpus",
    "load_edbench_split",
    "resolve_root_ancestors",
    "score_evaluator",
]
