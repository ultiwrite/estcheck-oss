# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Unit tests for Phase VI independent validation, degree-preserving nulls, FDR, and falsification suite."""

from __future__ import annotations

import unittest

from estcheck.aletheia.axioma.falsification import (
    benjamini_hochberg_fdr,
    bipartite_degree_preserving_null_test,
    run_edge_perturbation_and_missingness_suite,
    run_full_falsification_suite,
    verify_analytic_synthetic_benchmarks,
    verify_temporal_leakage_and_negative_controls,
)
from estcheck.aletheia.axioma.model import EvidenceIndependenceGraph


class TestAxiomaFalsificationSuite(unittest.TestCase):
    def test_benjamini_hochberg_fdr_exact_and_monotone(self) -> None:
        q = benjamini_hochberg_fdr([0.001, 0.04, 0.03, 0.50])
        self.assertEqual(len(q), 4)
        self.assertAlmostEqual(q[0], 0.004, places=6)
        self.assertAlmostEqual(q[2], 0.053333, places=5)
        self.assertAlmostEqual(q[1], 0.053333, places=5)
        self.assertAlmostEqual(q[3], 0.5, places=6)

    def test_analytic_synthetic_benchmarks_all_pass(self) -> None:
        res = verify_analytic_synthetic_benchmarks()
        self.assertTrue(res["all_passed"], res)
        self.assertEqual(res["cases_passed"], res["cases_total"])

    def test_temporal_leakage_and_negative_controls_all_pass(self) -> None:
        res = verify_temporal_leakage_and_negative_controls()
        self.assertTrue(res["all_passed"], res)
        self.assertTrue(res["temporal_zero_leakage_as_of_2020"]["passed"])
        self.assertTrue(res["negative_control_non_conflation"]["passed"])
        self.assertTrue(res["domain_transfer_multi_benchmark_qualification"]["passed"])

    def test_degree_preserving_null_deterministic(self) -> None:
        po = {
            "p1": {"A", "B"},
            "p2": {"A", "B"},
            "p3": {"A", "C"},
            "p4": {"C", "D"},
            "p5": {"D", "E"},
            "p6": {"E", "F"},
        }
        r1 = bipartite_degree_preserving_null_test(po, n_permutations=40, seed=42)
        r2 = bipartite_degree_preserving_null_test(po, n_permutations=40, seed=42)
        self.assertTrue(r1["ok"])
        self.assertEqual(r1["empirical_p_values"], r2["empirical_p_values"])

    def test_perturbation_and_full_falsification_suite(self) -> None:
        po = {
            **{f"s{i}": {"DOMINANT"} for i in range(8)},
            "m1": {"DOMINANT", "ALT_1"},
            "m2": {"ALT_1", "ALT_2"},
            "m3": {"ALT_3"},
            "m4": {"ALT_4"},
        }
        g = EvidenceIndependenceGraph.from_pub_origins(po, graph_id="unit_falsif_graph")
        pert = run_edge_perturbation_and_missingness_suite(g, n_trials=10, seed=7)
        self.assertEqual(len(pert["edge_deletion_sweep"]), 4)
        self.assertEqual(len(pert["spurious_edge_insertion_sweep"]), 3)

        full = run_full_falsification_suite({"unit_graph": g}, n_permutations=30, seed=7)
        self.assertTrue(full["all_core_invariants_passed"])
        self.assertIn("unit_graph", full["degree_preserving_null_models"])
        self.assertEqual(len(full["benjamini_hochberg_fdr_correction"]), 3)


if __name__ == "__main__":
    unittest.main()
