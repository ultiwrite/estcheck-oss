# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Comprehensive regression tests for EstCheck v0.11.0 (Project ANAGNORISIS)."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

import numpy as np

from estcheck.aletheia.anagnorisis.math_foundations import (
    compare_effective_evidence_estimators,
    detect_intra_tier_rescaling_violation,
    nn_gls_effective_count,
    schur_increment_diagnostic,
    suppressor_paradox_witness,
)
from estcheck.aletheia.anagnorisis.multilingual import (
    extract_multilingual_signals,
    normalize_unicode_text,
)
from estcheck.aletheia.anagnorisis.scaling import (
    sherman_morrison_rank1_update,
    solve_block_woodbury_gls,
)
from estcheck.aletheia.anagnorisis.typology import (
    evaluate_estimand_independence,
    validate_typology_completeness,
)
from estcheck.aletheia.axioma.model import (
    DependencyRelation,
    EvidenceIndependenceGraph,
    EvidenceNode,
    FoundationNode,
)
from estcheck.aletheia.edx import export_edx_v03_bundle, export_ro_crate_metadata
from estcheck.aletheia.praxis.interop import (
    export_prov_json,
    import_prov_json,
    import_ro_crate_metadata,
)
from estcheck.aletheia.praxis.models import compute_praxis_effective_evidence
from estcheck.mcp_server import nn_gls_assess_payload, trace_indirect_retraction_payload

ROOT = Path(__file__).resolve().parent.parent


class AnagnorisisV011Tests(unittest.TestCase):
    def test_suppressor_paradox_eliminated_by_nn_gls(self) -> None:
        sup = suppressor_paradox_witness()
        self.assertTrue(sup["is_strictly_pd"])
        self.assertTrue(sup["gls_exceeds_n"])
        self.assertTrue(sup["gls_has_negative_weights"])
        self.assertAlmostEqual(sup["gls_unclamped_n_eff"], 10.0, places=4)
        self.assertAlmostEqual(sup["nn_gls_n_eff"], 2.0, places=5)
        self.assertTrue(all(w >= 0.0 for w in sup["nn_gls_weights"]))

    def test_ukb_100_plus_finngen_immune_to_drowning(self) -> None:
        R = np.full((101, 101), 0.95)
        np.fill_diagonal(R, 1.0)
        R[100, :100] = 0.0
        R[:100, 100] = 0.0
        nn = nn_gls_effective_count(R)
        kish = (101.0 ** 2) / float(np.sum(R))
        self.assertLess(kish, 1.15)
        self.assertGreater(nn["n_eff"], 2.0)
        self.assertLess(nn["n_eff"], 2.15)
        self.assertTrue(nn["converged"])

    def test_schur_increment_regimes(self) -> None:
        R = np.array([[1.0, 0.5], [0.5, 1.0]])
        self.assertEqual(schur_increment_diagnostic(R, np.array([0.0, 0.0]))["regime"], "STRICT_INCREASE")
        self.assertEqual(schur_increment_diagnostic(R, np.array([0.75, 0.75]))["regime"], "ZERO_GAIN_BOUNDARY")
        self.assertEqual(schur_increment_diagnostic(R, np.array([0.99, 0.0]))["regime"], "NON_PD_VIOLATION")
        self.assertEqual(
            schur_increment_diagnostic(np.array([[1.0, 0.0], [0.0, 1.0]]), np.array([0.7, 0.7]))["regime"],
            "SUPPRESSOR_NEGATIVE_WEIGHT",
        )

    def test_intra_tier_rescaling_violation_witness(self) -> None:
        res = detect_intra_tier_rescaling_violation()
        self.assertTrue(res["violates_fixed_matrix_assumption"])
        self.assertLess(res["delta_r"], -0.05)

    def test_praxis_models_exposes_additive_nn_gls_fields(self) -> None:
        g = EvidenceIndependenceGraph(graph_id="additive_check")
        g.add_foundation(FoundationNode("c1", "cohort", "Cohort 1"))
        g.add_evidence(EvidenceNode("s1", "S1"))
        g.add_evidence(EvidenceNode("s2", "S2"))
        g.add_relation(DependencyRelation("s1", "c1", "SHARED_COHORT", "OBSERVED", 1.0))
        g.add_relation(DependencyRelation("s2", "c1", "SHARED_COHORT", "OBSERVED", 1.0))
        res = compute_praxis_effective_evidence(g)
        self.assertIn("gls_unclamped_n_eff", res)
        self.assertIn("gls_exceeds_n_suppressor_regime", res)
        self.assertIn("nn_gls_effective_count", res)
        self.assertTrue(res["nn_gls_weights_nonnegative"])

    def test_8_paradigm_comparison_ordering_invariant(self) -> None:
        g = EvidenceIndependenceGraph(graph_id="ord8")
        g.add_foundation(FoundationNode("c1", "cohort", "C1"))
        g.add_foundation(FoundationNode("c2", "cohort", "C2"))
        for i in range(5):
            g.add_evidence(EvidenceNode(f"a{i}", f"A{i}"))
            g.add_relation(DependencyRelation(f"a{i}", "c1", "SHARED_COHORT", "OBSERVED", 1.0))
        g.add_evidence(EvidenceNode("b1", "B1"))
        g.add_relation(DependencyRelation("b1", "c2", "SHARED_COHORT", "OBSERVED", 1.0))
        out = compare_effective_evidence_estimators(g)
        self.assertTrue(out["ordering_invariant_holds"])
        self.assertEqual(len(out["estimators"]), 8)

    def test_typology_complete_and_estimand_modifiers(self) -> None:
        tv = validate_typology_completeness()
        self.assertTrue(tv["all_invariants_valid"])
        self.assertEqual(tv["total_classes"], 17)
        ctx = evaluate_estimand_independence("SHARED_FUNDING")
        self.assertEqual(ctx["coupling_multiplier"], 0.0)
        crit = evaluate_estimand_independence("RETRACTION_DEPENDENCY", citation_stance="critical_rebuttal")
        self.assertEqual(crit["coupling_multiplier"], 0.0)
        pre = evaluate_estimand_independence("RETRACTION_DEPENDENCY", retraction_notice_precedes_citing=False)
        self.assertEqual(pre["coupling_multiplier"], 0.0)

    def test_woodbury_and_sherman_morrison_exact(self) -> None:
        factors = [{"c1": 1.0}] * 20 + [{"c2": 1.0}] * 5 + [{}] * 3
        res = solve_block_woodbury_gls(28, factors, sigma_sq=0.80)
        self.assertEqual(res["num_blocks"], 5)
        self.assertGreater(res["gls_n_eff_unclamped"], 5.0)
        rng = np.random.default_rng(1)
        R = np.eye(6) + 0.1
        u = rng.normal(0, 0.2, size=6)
        v1 = np.linalg.solve(R, np.ones(6))
        vu = np.linalg.solve(R, u)
        sm, _ = sherman_morrison_rank1_update(v1, vu, u, alpha=0.5)
        exact = float(np.sum(np.linalg.solve(R + 0.5 * np.outer(u, u), np.ones(6))))
        self.assertAlmostEqual(sm, exact, places=11)

    def test_multilingual_9lang_and_fullwidth_unicode(self) -> None:
        s_zh = normalize_unicode_text("基于英国生物银行的系统评价与荟萃分析（ＣｈｉＣＴＲ２００００３０００１）")
        out_zh = extract_multilingual_signals(s_zh)
        self.assertTrue(out_zh["is_synthesis"])
        self.assertIn("cohort:uk_biobank", out_zh["cohorts"])
        self.assertIn("ChiCTR:2000030001", out_zh["registries"])

        out_es = extract_multilingual_signals("Revisión sistemática EudraCT 2020-001234-56 artículo retractado")
        self.assertTrue(out_es["is_synthesis"])
        self.assertTrue(out_es["is_retraction_or_notice"])
        self.assertIn("EudraCT:202000123456", out_es["registries"])

    def test_prov_json_ancestry_and_ro_crate_import_fixed(self) -> None:
        g = EvidenceIndependenceGraph(graph_id="rt_fixed")
        g.add_foundation(FoundationNode("dataset:p", "dataset", "Parent"))
        g.add_foundation(FoundationNode("dataset:c", "dataset", "Child", parent_foundation_id="dataset:p"))
        g.add_evidence(EvidenceNode("e1", "Study 1", doi="10.1000/a", pub_year=2024))
        g.add_relation(DependencyRelation("e1", "dataset:c", "SHARED_DATASET", "OBSERVED", 1.0))
        bundle = export_edx_v03_bundle(g)
        bundle["ancestry_edges"] = [{"edge_id": "a1", "child_foundation_id": "dataset:c", "parent_foundation_id": "dataset:p", "derivation_kind": "subset", "overlap_weight": 0.9}]
        prov_doc, _ = export_prov_json(bundle)
        g_prov, _ = import_prov_json(prov_doc)
        self.assertEqual(g_prov.foundations["dataset:c"].parent_foundation_id, "dataset:p")

        crate = export_ro_crate_metadata(bundle)
        g_rc, _ = import_ro_crate_metadata(crate)
        self.assertGreaterEqual(len(g_rc.evidence), 1)
        self.assertGreaterEqual(len(g_rc.foundations), 1)

    def test_mcp_new_tools_payloads(self) -> None:
        chain = {
            "schema_version": "0.3.0",
            "nodes": [{"id": "pmid:G0", "is_retracted": True}, {"id": "pmid:G1"}, {"id": "pmid:G2"}],
            "relations": [
                {"source_id": "pmid:G1", "target_id": "pmid:G0", "relation_type": "RETRACTION_DEPENDENCY"},
                {"source_id": "pmid:G2", "target_id": "pmid:G1", "relation_type": "DERIVATIVE_EVIDENCE"},
            ],
        }
        tr = trace_indirect_retraction_payload(json.dumps(chain))
        self.assertEqual(tr["direct_dependents_g1"], ["pmid:G1"])
        self.assertEqual(tr["indirect_dependents_g2_plus"], ["pmid:G2"])

        g = EvidenceIndependenceGraph(graph_id="mcp_nn")
        g.add_foundation(FoundationNode("c1", "cohort", "C1"))
        g.add_evidence(EvidenceNode("e1", "E1"))
        g.add_relation(DependencyRelation("e1", "c1", "SHARED_COHORT", "OBSERVED", 1.0))
        res = nn_gls_assess_payload(json.dumps(export_edx_v03_bundle(g)))
        self.assertTrue(res["assessment"]["ordering_invariant_holds"])

    def test_tier3_zero_import_reference_runs(self) -> None:
        p = subprocess.run(
            [sys.executable, "-I", str(ROOT / "reproduce" / "anagnorisis_tiers" / "tier3_independent_reference.py")],
            capture_output=True,
            text=True,
            check=True,
        )
        doc = json.loads(p.stdout)
        self.assertEqual(doc["status"], "PASS")
        self.assertTrue(doc["stdlib_only"])


if __name__ == "__main__":
    unittest.main()
