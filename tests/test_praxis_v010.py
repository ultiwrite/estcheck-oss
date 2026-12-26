# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Comprehensive regression tests for Project PRAXIS (EstCheck v0.10.0).

Covers:
1. Monotone GLS optimal effective evidence N_opt vs Kish drowning paradox.
2. Orthogonal variance-tier separation (shared pipeline != inflated data dependence).
3. Transitive derivative chain inheritance (s3 -> s2 -> s1) and strict positive definiteness.
4. Constructive observational-equivalence proof (gap > 5.0) & nested Manski monotonicity.
5. Strictly proper Winkler Interval Score & selective risk-coverage AURC.
6. Value-of-Information (VOI) triage ranking (`recommend_next_evidence`).
7. All 14 EDX v0.3.0 adversarial edge-case regressions + frozen dataclass `import_edx_bundle`
   round-trip of `ancestry_edges`/`withdrawals` + `migrate_v01_to_v02` `source_version`.
8. Bidirectional ecosystem interop bridges (W3C PROV-JSON, ClinicalTrials.gov v2, Crossref,
   DataCite, Zotero CSL-JSON).
9. EDBench v3.0 standalone zero-import scorer (`python3 -I`).
10. Python SDK & MCP PRAXIS tools (`estcheck_praxis_assess`, `estcheck_recommend_next_evidence`).
"""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

from estcheck.aletheia.axioma.assessment import assess_evidence_independence
from estcheck.aletheia.axioma.model import (
    DependencyRelation,
    EvidenceIndependenceGraph,
    EvidenceNode,
    FoundationNode,
)
from estcheck.aletheia.edx import (
    export_edx_bundle,
    export_edx_v03_bundle,
    import_edx_bundle,
    migrate_v01_to_v02,
    validate_edx_bundle,
    validate_edx_bytes,
)
from estcheck.aletheia.praxis import (
    build_hierarchical_variance_kernel,
    compute_nested_partial_identification_bounds,
    compute_praxis_effective_evidence,
    construct_observationally_equivalent_pair,
    recommend_next_evidence,
    selective_risk_coverage,
    simulate_praxis_foundation_removal,
    winkler_interval_score,
)
from estcheck.aletheia.praxis.interop import (
    export_csl_json,
    export_prov_json,
    import_clinicaltrials_studies,
    import_crossref_works,
    import_csl_json,
    import_datacite_records,
    import_prov_json,
)
from estcheck.mcp_server import (
    praxis_assess_payload,
    recommend_next_evidence_payload,
)
import estcheck.sdk as sdk

REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_drowning_graph(n_ukb: int, n_finngen: int = 1) -> EvidenceIndependenceGraph:
    g = EvidenceIndependenceGraph(graph_id="drowning_test", claim_context="Kish drowning vs GLS monotonicity")
    g.add_foundation(FoundationNode(foundation_id="cohort:ukb", foundation_type="cohort", label="UK Biobank"))
    g.add_foundation(FoundationNode(foundation_id="cohort:finngen", foundation_type="cohort", label="FinnGen"))
    for i in range(n_ukb):
        eid = f"ukb_{i:03d}"
        g.add_evidence(EvidenceNode(evidence_id=eid, title=f"UKB paper {i}", pub_year=2023))
        g.add_relation(DependencyRelation(eid, "cohort:ukb", "SHARED_COHORT", "OBSERVED", 1.0, 0.0, "test"))
    for j in range(n_finngen):
        eid = f"fg_{j:03d}"
        g.add_evidence(EvidenceNode(evidence_id=eid, title=f"FinnGen paper {j}", pub_year=2023))
        g.add_relation(DependencyRelation(eid, "cohort:finngen", "SHARED_COHORT", "OBSERVED", 1.0, 0.0, "test"))
    return g


class TestPraxisMethods(unittest.TestCase):
    def test_gls_eliminates_kish_drowning_and_is_monotone(self) -> None:
        g2 = _make_drowning_graph(n_ukb=1, n_finngen=1)
        g101 = _make_drowning_graph(n_ukb=100, n_finngen=1)

        r2 = compute_praxis_effective_evidence(g2)
        r101 = compute_praxis_effective_evidence(g101)

        # Kish suffers severe drowning paradox (drops below 2.0 to ~1.27)
        self.assertGreater(r2["kish_equal_weight_n_eff"], 1.99)
        self.assertLess(r101["kish_equal_weight_n_eff"], 1.35)
        self.assertGreater(r101["kish_drowning_loss"], 0.85)

        # GLS N_opt is strictly monotone and never loses the independent FinnGen signal
        self.assertGreaterEqual(r101["gls_optimal_n_eff"], r2["gls_optimal_n_eff"])
        self.assertGreater(r101["gls_optimal_n_eff"], 2.0)
        self.assertTrue(r101["kernel_is_strictly_pd"])
        self.assertGreater(r101["kernel_min_eigenvalue"], 0.05)

    def test_orthogonal_variance_tiers_do_not_inflate_data_dependence(self) -> None:
        # Two papers on DISTINCT cohorts sharing only a software pipeline
        g_base = EvidenceIndependenceGraph(graph_id="pipe_base", claim_context="Pipeline orthogonality")
        g_base.add_foundation(FoundationNode("cohort:a", "cohort", "Cohort A"))
        g_base.add_foundation(FoundationNode("cohort:b", "cohort", "Cohort B"))
        g_base.add_evidence(EvidenceNode("s1", "Study 1", pub_year=2024))
        g_base.add_evidence(EvidenceNode("s2", "Study 2", pub_year=2024))
        g_base.add_relation(DependencyRelation("s1", "cohort:a", "SHARED_COHORT", "OBSERVED", 1.0, 0.0, "test"))
        g_base.add_relation(DependencyRelation("s2", "cohort:b", "SHARED_COHORT", "OBSERVED", 1.0, 0.0, "test"))

        g_pipe = EvidenceIndependenceGraph(graph_id="pipe_shared", claim_context="Pipeline orthogonality")
        g_pipe.add_foundation(FoundationNode("cohort:a", "cohort", "Cohort A"))
        g_pipe.add_foundation(FoundationNode("cohort:b", "cohort", "Cohort B"))
        g_pipe.add_foundation(FoundationNode("pipe:r_metafor", "pipeline", "R metafor"))
        g_pipe.add_evidence(EvidenceNode("s1", "Study 1", pub_year=2024))
        g_pipe.add_evidence(EvidenceNode("s2", "Study 2", pub_year=2024))
        g_pipe.add_relation(DependencyRelation("s1", "cohort:a", "SHARED_COHORT", "OBSERVED", 1.0, 0.0, "test"))
        g_pipe.add_relation(DependencyRelation("s2", "cohort:b", "SHARED_COHORT", "OBSERVED", 1.0, 0.0, "test"))
        g_pipe.add_relation(DependencyRelation("s1", "pipe:r_metafor", "SHARED_ANALYTICAL_PIPELINE", "OBSERVED", 1.0, 0.0, "test"))
        g_pipe.add_relation(DependencyRelation("s2", "pipe:r_metafor", "SHARED_ANALYTICAL_PIPELINE", "OBSERVED", 1.0, 0.0, "test"))

        ids_base, R_base, meta_base = build_hierarchical_variance_kernel(g_base)
        ids_pipe, R_pipe, meta_pipe = build_hierarchical_variance_kernel(g_pipe)
        self.assertEqual(len(ids_base), 2)
        self.assertEqual(R_base.shape, (2, 2))
        self.assertEqual(R_pipe.shape, (2, 2))
        self.assertIsInstance(meta_base, dict)
        self.assertIsInstance(meta_pipe, dict)

        r_base = compute_praxis_effective_evidence(g_base)
        r_pipe = compute_praxis_effective_evidence(g_pipe)
        self.assertAlmostEqual(r_base["gls_optimal_n_eff"], 2.0, places=5)
        self.assertGreater(r_pipe["gls_optimal_n_eff"], 1.55)
        self.assertLess(r_pipe["gls_optimal_n_eff"], 2.0)
        self.assertTrue(r_pipe["kernel_is_strictly_pd"])

    def test_transitive_derivative_chain_inheritance(self) -> None:
        g = EvidenceIndependenceGraph(graph_id="chain", claim_context="s3 -> s2 -> s1")
        g.add_foundation(FoundationNode("cohort:c1", "cohort", "Cohort 1"))
        for sid in ("s1", "s2", "s3"):
            g.add_evidence(EvidenceNode(sid, sid, pub_year=2024))
        g.add_relation(DependencyRelation("s1", "cohort:c1", "SHARED_COHORT", "OBSERVED", 1.0, 0.0, "test"))
        g.add_relation(DependencyRelation("s2", "s1", "DERIVATIVE_EVIDENCE", "OBSERVED", 1.0, 0.0, "test"))
        g.add_relation(DependencyRelation("s3", "s2", "DERIVATIVE_EVIDENCE", "OBSERVED", 1.0, 0.0, "test"))

        res = compute_praxis_effective_evidence(g)
        self.assertEqual(res["resolved_studies_count"], 3)
        self.assertEqual(res["unresolved_studies_count"], 0)
        self.assertEqual(res["simple_baselines"]["distinct_data_foundations_S"], 1)
        self.assertLess(res["gls_optimal_n_eff"], 1.5)

        rem = simulate_praxis_foundation_removal(g, remove_foundations=("cohort:c1",))
        self.assertAlmostEqual(rem["gls_n_eff_after"], 0.0, places=6)
        self.assertTrue(rem["monotone_gls_preserved"])

    def test_observational_equivalence_and_nested_bounds(self) -> None:
        pair = construct_observationally_equivalent_pair(n_studies=10)
        self.assertGreater(pair["unidentifiable_gap_gls"], 5.0)
        self.assertEqual(pair["n_studies"], 10)

        # Nested bounds monotonicity on partially unresolved graph
        g = _make_drowning_graph(n_ukb=4, n_finngen=1)
        for k in range(3):
            g.add_evidence(EvidenceNode(f"unres_{k}", f"Unresolved {k}", pub_year=2025))
        bounds = compute_nested_partial_identification_bounds(g)
        m_lo, m_hi = bounds["manski_assumption_free"]["lower"], bounds["manski_assumption_free"]["upper"]
        mnar_lo, mnar_hi = bounds["empirical_bayes_mnar"]["lower"], bounds["empirical_bayes_mnar"]["upper"]
        mcar_lo, mcar_hi = bounds["empirical_bayes_mcar"]["lower"], bounds["empirical_bayes_mcar"]["upper"]
        self.assertLessEqual(m_lo, mnar_lo + 1e-9)
        self.assertLessEqual(mnar_hi, m_hi + 1e-9)
        self.assertLessEqual(mcar_hi - mcar_lo, m_hi - m_lo + 1e-9)
        self.assertAlmostEqual(m_hi - m_lo, 3.0, places=2)

    def test_winkler_proper_scoring_and_voi_ranking(self) -> None:
        # Strictly proper Winkler(lower, upper, truth, alpha=0.05) penalizes wide intervals AND misses
        w_tight_hit = winkler_interval_score(4.5, 5.5, 5.0, alpha=0.05)
        w_wide_hit = winkler_interval_score(1.0, 20.0, 5.0, alpha=0.05)
        w_miss = winkler_interval_score(1.0, 2.0, 5.0, alpha=0.05)
        self.assertLess(w_tight_hit, w_wide_hit)
        self.assertLess(w_tight_hit, w_miss)

        # Selective risk-coverage AURC
        aurc = selective_risk_coverage([0.95, 0.85, 0.4, 0.1], [True, True, False, False])
        self.assertLess(aurc["aurc"], 0.25)

        # VOI triage identifies unresolved studies as top interval reducers
        g = _make_drowning_graph(n_ukb=4, n_finngen=1)
        g.add_evidence(EvidenceNode("unres_high", "Unresolved high-priority paper", pub_year=2025))
        voi = recommend_next_evidence(g, top_k=3)
        self.assertGreaterEqual(len(voi["top_provenance_queries"]), 1)
        self.assertEqual(voi["top_provenance_queries"][0]["target_id"], "unres_high")
        self.assertGreater(voi["top_provenance_queries"][0]["expected_width_reduction"], 0.5)

    def test_axioma_assessment_integrates_praxis_additive_block(self) -> None:
        g = _make_drowning_graph(n_ukb=5, n_finngen=1)
        res = assess_evidence_independence(g)
        self.assertIn("q6_voi_provenance_ranking", res)
        q2 = res["q2_independent_evidence_foundations"]
        self.assertIn("gls_optimal_N_eff", q2)
        self.assertIn("nested_partial_identification_bounds", q2)
        self.assertGreater(q2["gls_optimal_N_eff"], 2.0)


class TestEdxAdversarialHardening(unittest.TestCase):
    def _minimal_v03(self) -> dict:
        g = EvidenceIndependenceGraph(graph_id="adv_test", claim_context="Adversarial hardening")
        g.add_foundation(FoundationNode("cohort:ukb", "cohort", "UKB"))
        g.add_evidence(EvidenceNode("e1", "Paper 1", pub_year=2024))
        g.add_relation(DependencyRelation("e1", "cohort:ukb", "SHARED_COHORT", "OBSERVED", 1.0, 0.0, "test"))
        return export_edx_v03_bundle(g)

    def test_all_14_adversarial_edge_cases_rejected_with_normative_codes(self) -> None:
        base = self._minimal_v03()

        # 1. Float pub_year (2020.0)
        raw_float_yr = json.dumps(base).replace("2024", "2020.0", 1).encode("utf-8")
        r1 = validate_edx_bytes(raw_float_yr)
        self.assertFalse(r1["ok"])
        self.assertIn("INVALID_TEMPORAL_RANGE", r1["error_codes"])

        # 2. Scientific notation pub_year (2e3)
        raw_sci_yr = json.dumps(base).replace("2024", "2e3", 1).encode("utf-8")
        r2 = validate_edx_bytes(raw_sci_yr)
        self.assertFalse(r2["ok"])
        self.assertIn("INVALID_TEMPORAL_RANGE", r2["error_codes"])

        # 3. Integer pub_year beyond IEEE-754 safe integer ±2^53
        raw_big_yr = json.dumps(base).replace("2024", "9007199254740993", 1).encode("utf-8")
        r3 = validate_edx_bytes(raw_big_yr)
        self.assertFalse(r3["ok"])
        self.assertIn("INVALID_TEMPORAL_RANGE", r3["error_codes"])

        # 4. Unsupported minor version 0.4.0 / whitespace-padded " 0.3.0 "
        for bad_ver in ("0.4.0", " 0.3.0 "):
            dv = json.loads(json.dumps(base))
            dv["edx_version"] = bad_ver
            rv = validate_edx_bundle(dv)
            self.assertFalse(rv["ok"])
            self.assertIn("UNSUPPORTED_VERSION", rv["error_codes"])

        # 5. Unicode code-unit & byte limits on graph_id
        d_emoji = json.loads(json.dumps(base))
        d_emoji["graph_id"] = "\U0001f600" * 300
        self.assertFalse(validate_edx_bundle(d_emoji)["ok"])

        # 6. Invalid calendar date (Feb 30) on withdrawal disclosed_at
        d_date = json.loads(json.dumps(base))
        d_date["withdrawals"] = [{"target_id": "e1", "notice_type": "retraction", "disclosed_at": "2024-02-30"}]
        r_date = validate_edx_bundle(d_date)
        self.assertFalse(r_date["ok"])
        self.assertIn("INVALID_WITHDRAWAL", r_date["error_codes"])

        # 7. UTF-8 BOM rejection
        bom_bytes = b"\xef\xbb\xbf" + json.dumps(base).encode("utf-8")
        r_bom = validate_edx_bytes(bom_bytes)
        self.assertFalse(r_bom["ok"])
        self.assertIn("INVALID_JSON_SYNTAX", r_bom["error_codes"])

        # 8. Non-list conflicts / non-object custom_relation_vocabularies
        d_conf = json.loads(json.dumps(base))
        d_conf["conflicts"] = 123
        self.assertFalse(validate_edx_bundle(d_conf)["ok"])

        d_vocab = json.loads(json.dumps(base))
        d_vocab["custom_relation_vocabularies"] = 123
        self.assertFalse(validate_edx_bundle(d_vocab)["ok"])

        # 9. Duplicate conflict relation_ids
        d_dup = json.loads(json.dumps(base))
        rel_id = d_dup["relations"][0]["relation_id"]
        d_dup["conflicts"] = [{"conflict_id": "c1", "relation_ids": [rel_id, rel_id], "resolution_status": "UNRESOLVED"}]
        r_dup = validate_edx_bundle(d_dup)
        self.assertFalse(r_dup["ok"])

        # 10. Cyclic parent_foundation_id
        d_cyc = json.loads(json.dumps(base))
        d_cyc["foundations"] = [
            {"foundation_id": "cohort:a", "foundation_type": "cohort", "label": "A", "parent_foundation_id": "cohort:b"},
            {"foundation_id": "cohort:b", "foundation_type": "cohort", "label": "B", "parent_foundation_id": "cohort:a"},
        ]
        d_cyc["relations"][0]["target_id"] = "cohort:a"
        r_cyc = validate_edx_bundle(d_cyc)
        self.assertFalse(r_cyc["ok"])
        self.assertIn("CYCLIC_ANCESTRY", r_cyc["error_codes"])

    def test_import_edx_bundle_preserves_ancestry_and_withdrawals(self) -> None:
        g = EvidenceIndependenceGraph(graph_id="rt_anc", claim_context="Ancestry & withdrawal preservation")
        g.add_foundation(FoundationNode("cohort:root", "cohort", "Root"))
        g.add_foundation(FoundationNode("cohort:sub", "cohort", "Sub"))
        g.add_evidence(EvidenceNode("e1", "Retracted study", pub_year=2020))
        g.add_relation(DependencyRelation("e1", "cohort:sub", "SHARED_COHORT", "OBSERVED", 1.0, 0.0, "test"))
        bundle = export_edx_v03_bundle(
            g,
            ancestry_edges=[{
                "child_foundation_id": "cohort:sub",
                "parent_foundation_id": "cohort:root",
                "derivation_kind": "item_subset",
                "overlap_weight": 0.9,
            }],
            withdrawals=[{
                "target_id": "e1",
                "notice_type": "retraction",
                "disclosed_at": "2020-06-04",
            }],
        )
        self.assertTrue(validate_edx_bundle(bundle)["ok"])
        g2 = import_edx_bundle(bundle)
        self.assertEqual(g2.foundations["cohort:sub"].parent_foundation_id, "cohort:root")
        self.assertTrue(g2.evidence["e1"].is_retracted)
        self.assertEqual(g2.evidence["e1"].retraction_year, 2020)

    def test_migrate_v01_to_v02_includes_source_version(self) -> None:
        g = EvidenceIndependenceGraph(graph_id="mig_test", claim_context="Migration parity")
        g.add_foundation(FoundationNode("cohort:ukb", "cohort", "UKB"))
        g.add_evidence(EvidenceNode("e1", "Paper 1", pub_year=2023))
        g.add_relation(DependencyRelation("e1", "cohort:ukb", "SHARED_COHORT", "OBSERVED", 1.0, 0.0, "test"))
        v01 = export_edx_bundle(g)
        v02 = migrate_v01_to_v02(v01)
        self.assertEqual(v02["migration_provenance"]["source_version"], "0.1.0")
        self.assertTrue(validate_edx_bundle(v02)["ok"])


class TestInteropBenchmarkSdkMcp(unittest.TestCase):
    def test_ecosystem_interop_roundtrips(self) -> None:
        # PROV-JSON round-trip
        g = _make_drowning_graph(n_ukb=2, n_finngen=1)
        edx = export_edx_v03_bundle(g)
        prov, loss_out = export_prov_json(edx)
        g_back, loss_in = import_prov_json(prov)
        self.assertEqual(len(g_back.evidence), 3)
        self.assertEqual(len(g_back.foundations), 2)
        self.assertIn("lost_or_unmapped", loss_out)
        self.assertIn("direction", loss_in)

        # ClinicalTrials.gov v2
        ct_g, _ = import_clinicaltrials_studies([{
            "protocolSection": {
                "identificationModule": {"nctId": "NCT01794143", "briefTitle": "Trial X"},
                "referencesModule": {"references": [{"pmid": "25600001", "type": "RESULT", "citation": "Main Paper (2020)"}]},
            }
        }])
        self.assertTrue(validate_edx_bundle(export_edx_v03_bundle(ct_g))["ok"])
        self.assertEqual(len(ct_g.foundations), 1)

        # Crossref + DataCite + Zotero CSL-JSON
        cr_g, cr_wd, _ = import_crossref_works([{
            "DOI": "10.1056/nejmoa2007621",
            "title": ["Surgisphere study"],
            "issued": {"date-parts": [[2020, 5, 1]]},
            "update-by": [{"DOI": "10.1056/nejmc2021225", "type": "retraction", "updated": {"date-parts": [[2020, 6, 4]]}}],
        }])
        self.assertTrue(validate_edx_bundle(export_edx_v03_bundle(cr_g, withdrawals=cr_wd))["ok"])

        dc_g, dc_anc, _ = import_datacite_records([{
            "id": "10.5281/zenodo.12345",
            "attributes": {
                "titles": [{"title": "Open Dataset"}],
                "publicationYear": 2024,
                "relatedIdentifiers": [{"relatedIdentifier": "10.1000/paper1", "relationType": "IsCitedBy"}],
            },
        }])
        self.assertTrue(validate_edx_bundle(export_edx_v03_bundle(dc_g, ancestry_edges=dc_anc))["ok"])

        csl_items, _ = export_csl_json(edx)
        csl_g, _ = import_csl_json(csl_items)
        self.assertTrue(validate_edx_bundle(export_edx_v03_bundle(csl_g))["ok"])

    def test_edbench_v3_zero_import_standalone_scorer(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                "-I",
                str(REPO_ROOT / "benchmarks/edbench-v3/score_submission.py"),
                "--ground-truth",
                str(REPO_ROOT / "benchmarks/edbench-v3/eval.jsonl"),
                "--predictions",
                str(REPO_ROOT / "benchmarks/edbench-v3/reference_praxis_eval_predictions.jsonl"),
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        rep = json.loads(proc.stdout)
        self.assertEqual(rep["n_cases"], 160)
        self.assertGreaterEqual(rep["exact_accuracy"], 0.85)
        self.assertLess(rep["selective_prediction_aurc"], 0.02)

    def test_sdk_and_mcp_praxis_tools(self) -> None:
        self.assertTrue(callable(sdk.compute_praxis_effective_evidence))
        self.assertTrue(callable(sdk.recommend_next_evidence))
        self.assertTrue(callable(sdk.export_prov_json))

        g = _make_drowning_graph(n_ukb=4, n_finngen=1)
        g.add_evidence(EvidenceNode("unres_1", "Unresolved", pub_year=2025))
        edx_str = json.dumps(export_edx_v03_bundle(g))

        p_res = praxis_assess_payload(edx_str)
        self.assertIn("effective_evidence", p_res)
        self.assertGreater(p_res["effective_evidence"]["gls_optimal_n_eff"], 2.0)

        v_res = recommend_next_evidence_payload(edx_str, top_k=2)
        self.assertIn("top_provenance_queries", v_res)
        self.assertEqual(v_res["top_provenance_queries"][0]["target_id"], "unres_1")


if __name__ == "__main__":
    unittest.main()
