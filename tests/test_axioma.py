# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Unit tests for Project AXIOMA core evidence-independence engine, assessment, and workflows."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from estcheck.aletheia.axioma import (
    AXIOMA_RELATION_TYPES,
    CONTEXTUAL_NON_SUFFICIENT_TYPES,
    CORROBORATION_RELATION_TYPES,
    PRIMARY_EPISTEMIC_DEPENDENCE_TYPES,
    DependencyRelation,
    EvidenceIndependenceGraph,
    EvidenceNode,
    FoundationNode,
    PlausibleGraphEnsemble,
    assess_evidence_independence,
    compare_evidence_collections,
    compute_decomposed_replication_independence,
    compute_jackknife_cca,
    compute_kish_effective_count,
    compute_mass_conserving_origin_credit,
    simulate_foundation_perturbation,
)
from estcheck.aletheia.axioma.audit import audit_all_instruments
from estcheck.aletheia.axioma.model import normalize_epistemic_status, normalize_relation_type
from estcheck.aletheia.axioma.workflows import parse_bibliography_file


class TestAxiomaOntologyAndModel(unittest.TestCase):
    def test_17_canonical_relation_classes_partition(self) -> None:
        self.assertEqual(len(AXIOMA_RELATION_TYPES), 17)
        union = PRIMARY_EPISTEMIC_DEPENDENCE_TYPES | CONTEXTUAL_NON_SUFFICIENT_TYPES | CORROBORATION_RELATION_TYPES
        self.assertEqual(union, set(AXIOMA_RELATION_TYPES))
        self.assertEqual(len(PRIMARY_EPISTEMIC_DEPENDENCE_TYPES & CONTEXTUAL_NON_SUFFICIENT_TYPES), 0)
        self.assertEqual(normalize_relation_type("SHARED_PUBLIC_DATASET"), "SHARED_DATASET")
        self.assertEqual(normalize_epistemic_status("CONFIRMED"), "OBSERVED")
        with self.assertRaises(ValueError):
            normalize_relation_type("UNKNOWN_EDGE_TYPE")

    def test_non_conflation_rule_contextual_ties(self) -> None:
        g = EvidenceIndependenceGraph(graph_id="non_conflation_test")
        g.add_foundation(FoundationNode("grant:1", "funding_award"))
        g.add_foundation(FoundationNode("inst:1", "institution"))
        for i in range(6):
            g.add_evidence(EvidenceNode(f"s{i}", pub_year=2024))
            g.add_foundation(FoundationNode(f"c{i}", "cohort"))
            g.add_relation(DependencyRelation(f"s{i}", f"c{i}", "SHARED_COHORT", "OBSERVED"))
            g.add_relation(DependencyRelation(f"s{i}", "grant:1", "SHARED_FUNDING", "OBSERVED"))
            g.add_relation(DependencyRelation(f"s{i}", "inst:1", "SHARED_INSTITUTIONAL_LINEAGE", "OBSERVED"))
        for i in range(5):
            g.add_relation(DependencyRelation(f"s{i}", f"s{i+1}", "SHARED_AUTHORSHIP", "OBSERVED"))

        primary = compute_kish_effective_count(g, include_contextual=False)
        contextual = compute_kish_effective_count(g, include_contextual=True)
        self.assertAlmostEqual(primary["kish_effective_count"], 6.0, places=6)
        self.assertEqual(primary["mean_off_diagonal_coupling"], 0.0)
        self.assertLess(contextual["kish_effective_count"], 6.0)

    def test_hindsight_free_slice_as_of(self) -> None:
        g = EvidenceIndependenceGraph(graph_id="temporal_test")
        g.add_evidence(EvidenceNode("e1", pub_year=2018, is_retracted=True, retraction_year=2023))
        g.add_evidence(EvidenceNode("e2", pub_year=2019, is_corrected=True, correction_year=2021))
        g.add_evidence(EvidenceNode("e3", pub_year=2024))
        g.add_foundation(FoundationNode("ukb", "cohort"))
        g.add_relation(DependencyRelation("e1", "ukb", "SHARED_COHORT", valid_from=2018, disclosed_year=2018))
        g.add_relation(DependencyRelation("e2", "e1", "RETRACTION_DEPENDENCY", valid_from=2019, disclosed_year=2023))
        g.add_relation(DependencyRelation("e3", "ukb", "SHARED_COHORT", valid_from=2024, disclosed_year=2024))

        s2020 = g.slice_as_of(2020)
        self.assertEqual(sorted(s2020.evidence.keys()), ["e1", "e2"])
        self.assertFalse(s2020.evidence["e1"].is_retracted)
        self.assertIsNone(s2020.evidence["e1"].retraction_year)
        self.assertFalse(s2020.evidence["e2"].is_corrected)
        self.assertEqual(len(s2020.relations), 1)

        s2023 = g.slice_as_of(2023)
        self.assertTrue(s2023.evidence["e1"].is_retracted)
        self.assertTrue(s2023.evidence["e2"].is_corrected)
        self.assertEqual(len(s2023.relations), 2)

    def test_plausible_graph_ensemble_bounds(self) -> None:
        g = EvidenceIndependenceGraph(graph_id="ensemble_test")
        g.add_foundation(FoundationNode("ukb", "cohort"))
        for i in range(4):
            g.add_evidence(EvidenceNode(f"obs_{i}", pub_year=2024))
            g.add_relation(DependencyRelation(f"obs_{i}", "ukb", "SHARED_COHORT", "OBSERVED"))
        for i in range(4):
            g.add_evidence(EvidenceNode(f"unres_{i}", pub_year=2024))

        ens = PlausibleGraphEnsemble.build_default(g)
        self.assertEqual(
            set(ens.graphs.keys()),
            {"observed_only", "observed_plus_inferred", "unresolved_clustered", "contextual_sensitivity"},
        )
        k_obs = compute_kish_effective_count(ens.graphs["observed_only"])["kish_effective_count"]
        k_cons = compute_kish_effective_count(ens.graphs["unresolved_clustered"])["kish_effective_count"]
        self.assertLess(k_cons, k_obs)


class TestAxiomaCalibratedInstruments(unittest.TestCase):
    def test_mass_conserving_origin_credit_exact(self) -> None:
        po = {"p1": {"A"}, "p2": {"A", "B"}, "p3": {"B", "C"}, "p4": set()}
        res = compute_mass_conserving_origin_credit(po)
        self.assertEqual(res["resolved_distinct_origins_S"], 3)
        self.assertAlmostEqual(res["resolved_mass_conserving_credit_sum"], 3.0, places=6)
        self.assertEqual(res["conservation_error_abs"], 0.0)
        self.assertEqual(res["unresolved_publications"], 1)
        self.assertEqual(res["total_origin_credit_interval"], [3.0, 4.0])

    def test_jackknife_cca_eliminates_disjoint_bias(self) -> None:
        disj = {f"r{i}": {f"t{i}_a", f"t{i}_b"} for i in range(8)}
        res = compute_jackknife_cca(disj)
        self.assertEqual(res["cca"], 0.0)
        self.assertEqual(res["jackknife_95ci"], [0.0, 0.0])

    def test_decomposed_replication_independence_resolves_paradox(self) -> None:
        indep = {f"p{i}": {f"C{i}"} for i in range(10)}
        shared = {f"p{i}": {"UKB", "FinnGen"} for i in range(10)}
        r_ind = compute_decomposed_replication_independence(indep, pub_pipelines=None)
        r_sh = compute_decomposed_replication_independence(shared, pub_pipelines=None)
        self.assertEqual(r_ind["cross_study_data_independent_pair_fraction"], 1.0)
        self.assertEqual(r_ind["strict_data_and_pipeline_independent_bounds"], [0.0, 1.0])
        self.assertEqual(r_sh["cross_study_data_independent_pair_fraction"], 0.0)
        self.assertEqual(r_sh["strict_data_and_pipeline_independent_bounds"], [0.0, 0.0])

    def test_7_question_assessment_and_comparison_and_perturbation(self) -> None:
        ga = EvidenceIndependenceGraph.from_pub_origins(
            {"a1": {"UKB"}, "a2": {"UKB"}, "a3": {"UKB", "FinnGen"}, "a4": {"NHANES"}},
            graph_id="coll_a",
        )
        gb = EvidenceIndependenceGraph.from_pub_origins(
            {"b1": {"UKB"}, "b2": {"UKB"}, "b3": {"MESA"}},
            graph_id="coll_b",
        )
        assess = assess_evidence_independence(ga, n_bootstrap=50, n_perturb=10)
        for qkey in (
            "q1_apparent_supporting_studies",
            "q2_independent_evidence_foundations",
            "q3_most_reused_foundations",
            "q4_disproportionate_single_source_dependence",
            "q5_removal_weakening_and_integrity_impact",
            "q6_marginal_information_value",
            "q7_sensitivity_envelope",
        ):
            self.assertIn(qkey, assess)
        self.assertFalse(assess["epistemic_contract"]["is_universal_truth_score"])

        cmp_res = compare_evidence_collections(ga, gb)
        self.assertTrue(cmp_res["hidden_shared_foundation_detected"])
        self.assertIn("UKB", cmp_res["shared_foundations"])

        sim = simulate_foundation_perturbation(ga, remove_foundations=("UKB",))
        self.assertEqual(sim["collapsed_zero_foundation_studies"], 2)
        self.assertEqual(sim["surviving_full_strength"], 2)

        sim_w = simulate_foundation_perturbation(ga, weaken_foundations={"UKB": 0.5})
        self.assertEqual(sim_w["collapsed_zero_foundation_studies"], 0)
        self.assertEqual(sim_w["weakened_only_studies"], 2)

    def test_phase2_audit_all_episteme_instruments(self) -> None:
        rep = audit_all_instruments()
        self.assertEqual(len(rep["instruments"]), 7)
        self.assertTrue(rep["crosscheck"]["all_crosschecks_passed"])
        self.assertEqual(len(rep["v060_defects_proven_and_fixed"]), 3)


class TestAxiomaBibliographyAndCLI(unittest.TestCase):
    def test_parse_bibliography_formats(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tp = Path(tmp)
            bib = tp / "refs.bib"
            bib.write_text(
                "@article{a, doi={10.1056/NEJMoa1911303}}\n@article{b, doi = \"https://doi.org/10.1056/NEJMoa2022190\"}\n",
                encoding="utf-8",
            )
            self.assertEqual(
                [e["doi"] for e in parse_bibliography_file(bib)],
                ["10.1056/NEJMoa1911303", "10.1056/NEJMoa2022190"],
            )
            ris = tp / "refs.ris"
            ris.write_text("TY  - JOUR\nDO  - 10.1038/s41586-020-2649-2\nER  -\n", encoding="utf-8")
            self.assertEqual([e["doi"] for e in parse_bibliography_file(ris)], ["10.1038/s41586-020-2649-2"])

            csl = tp / "refs.json"
            csl.write_text(json.dumps([{"DOI": "10.1016/S0140-6736(20)31142-9"}]), encoding="utf-8")
            self.assertEqual([e["doi"] for e in parse_bibliography_file(csl)], ["10.1016/S0140-6736(20)31142-9"])

    def test_cli_analyze_audit_and_simulate(self) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        sample_edx = repo_root / "examples" / "edx" / "sample_clinical_overlap.edx.json"
        p1 = subprocess.run(
            [sys.executable, "-m", "estcheck.cli", "analyze", "audit-instruments"],
            capture_output=True,
            text=True,
            check=True,
        )
        d1 = json.loads(p1.stdout)
        self.assertTrue(d1["crosscheck"]["all_crosschecks_passed"])

        p2 = subprocess.run(
            [
                sys.executable,
                "-m",
                "estcheck.cli",
                "analyze",
                "simulate",
                str(sample_edx),
                "--remove",
                "trial:NCT03036124",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        d2 = json.loads(p2.stdout)
        self.assertEqual(d2["removed_foundations"], ["trial:NCT03036124"])


if __name__ == "__main__":
    unittest.main()
