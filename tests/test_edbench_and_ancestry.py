# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Unit tests for Project THEOREMA transitive ancestry DAGs and EDBench v1.0 benchmark."""

from __future__ import annotations

import unittest
from pathlib import Path

from estcheck.aletheia.edx import validate_edx_bundle
from estcheck.aletheia.theorema.ancestry import (
    AncestryEdge,
    collapse_origins_to_root_ancestors,
    evaluate_ancestry_compression,
    resolve_root_ancestors,
)
from estcheck.aletheia.theorema.benchmark import (
    BENCHMARK_CLASSES,
    evaluate_all_baselines,
    load_edbench_split,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
EDBENCH_DIR = REPO_ROOT / "benchmarks" / "edbench-v1"


class TestEdBenchAndAncestry(unittest.TestCase):
    def test_transitive_ancestry_resolution_and_cycle_safety(self) -> None:
        self.assertEqual(resolve_root_ancestors("benchmark:swe_bench_verified"), ["benchmark:swe_bench"])
        self.assertEqual(resolve_root_ancestors("benchmark:mmlu_pro"), ["benchmark:mmlu"])
        self.assertEqual(resolve_root_ancestors("iv:ieu_opengwas_ukb"), ["cohort:uk_biobank"])
        self.assertEqual(resolve_root_ancestors("cohort:mimic_cxr"), ["cohort:mimic_iv"])

        cyc = (
            AncestryEdge("x:a", "x:b", "subset_filter", "test"),
            AncestryEdge("x:b", "x:a", "subset_filter", "test"),
        )
        roots = resolve_root_ancestors("x:a", extra_edges=cyc)
        self.assertIsInstance(roots, list)

    def test_ancestry_compression_reduces_nominal_diversity(self) -> None:
        pub_origins = {
            "p1": {"benchmark:swe_bench_lite"},
            "p2": {"benchmark:swe_bench_verified"},
            "p3": {"benchmark:swe_bench_multimodal"},
            "p4": {"benchmark:mmlu_pro"},
            "p5": {"benchmark:mmlu_redux"},
            "p6": {"benchmark:gpqa"},
        }
        collapsed = collapse_origins_to_root_ancestors(pub_origins)
        self.assertEqual(collapsed["p1"], {"benchmark:swe_bench"})
        self.assertEqual(collapsed["p2"], {"benchmark:swe_bench"})
        res = evaluate_ancestry_compression(pub_origins)
        self.assertEqual(res["nominal_richness_S"], 6)
        self.assertEqual(res["ancestor_richness_S"], 3)
        self.assertGreater(res["ancestry_d2_compression_pct"], 50.0)

    def test_edbench_v1_splits_and_embedded_edx_validity(self) -> None:
        dev = load_edbench_split(EDBENCH_DIR, "dev")
        ev = load_edbench_split(EDBENCH_DIR, "eval")
        self.assertEqual(len(dev), 25)
        self.assertEqual(len(ev), 50)

        dev_ids = {c["case_id"] for c in dev}
        eval_ids = {c["case_id"] for c in ev}
        self.assertTrue(dev_ids.isdisjoint(eval_ids))

        eval_classes = {c["ground_truth"]["primary_class"] for c in ev}
        self.assertEqual(eval_classes, set(BENCHMARK_CLASSES))

        for case in (*dev, *ev):
            vr = validate_edx_bundle(case["edx_bundle"])
            self.assertTrue(vr["ok"], f"Embedded EDX invalid in {case['case_id']}: {vr['errors']}")

    def test_edbench_v1_four_paradigm_monotonic_ordering(self) -> None:
        rep = evaluate_all_baselines(EDBENCH_DIR, split="eval")
        res = rep["results"]
        self.assertFalse(rep["leaderboard_published"])
        self.assertEqual(res["conventional_pub_count"]["false_independence_rate"], 1.0)
        self.assertEqual(res["citation_aware_heuristic"]["hindsight_leakage_rate"], 1.0)
        self.assertEqual(res["edx_direct_relations"]["contextual_conflation_rate"], 0.0)
        self.assertEqual(res["edx_direct_relations"]["hindsight_leakage_rate"], 0.0)
        full = res["theorema_dependency_graph_reasoning"]
        self.assertGreater(full["exact_accuracy"], res["edx_direct_relations"]["exact_accuracy"])
        self.assertGreaterEqual(full["exact_accuracy"], 0.95)
        self.assertEqual(full["contextual_conflation_rate"], 0.0)
        self.assertEqual(full["hindsight_leakage_rate"], 0.0)
        self.assertEqual(full["unresolved_overconfidence_rate"], 0.0)
        self.assertEqual(full["error_taxonomy_counts"]["E9_OUT_OF_REGISTRY_UNLINKED"], 1)


if __name__ == "__main__":
    unittest.main()
