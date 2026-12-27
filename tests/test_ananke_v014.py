# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Comprehensive stdlib unittest suite for Project ANANKE (EstCheck v0.14.0)."""
from __future__ import annotations

import importlib.util
import json
import math
import tempfile
import unittest
from pathlib import Path

import numpy as np

from estcheck.aletheia.ananke.adversarial_v2 import run_adversarial_v2
from estcheck.aletheia.ananke.audit_epistasis import audit_epistasis_syntheses, build_correction_10_entry
from estcheck.aletheia.ananke.empirical_dependence import (
    compute_threshold_distance_fragility,
    evaluate_dependence_sensitivity_curve,
    fit_cr2_rve,
    fit_three_level_reml,
    olkin_gleser_shared_control_rho,
)
from estcheck.aletheia.ananke.external_baselines import BCG_TRIALS, run_external_baseline_validation
from estcheck.aletheia.ananke.mers_v2 import compute_multi_granularity_mers
from estcheck.aletheia.ananke.study_identity import (
    build_identity_graph,
    extract_identity_signals,
    resolve_pair,
    run_identity_benchmark,
)
from estcheck.aletheia.ananke.study_table_classifier import classify_table_rows
from estcheck.aletheia.ananke.workflows import (
    ananke_assess_payload,
    ananke_resolve_identities_payload,
    run_demo_payload,
)


class AnankeTableClassifierTests(unittest.TestCase):
    def test_genuine_primary_study_table(self):
        tc = classify_table_rows(["Smith 2020", "Jones et al. 2021", "Wang 2022 (UK Biobank)", "Lee 2023"])
        self.assertEqual(tc.table_class, "genuine_primary_study_table")
        self.assertTrue(tc.is_genuine_primary_study_table)
        self.assertEqual(tc.study_id_fraction, 1.0)

    def test_rejects_outcome_sensitivity_numeric_and_baseline_tables(self):
        tc_out = classify_table_rows(["SDNN", "RMSSD", "pNN50", "Social support"])
        self.assertEqual(tc_out.table_class, "outcome_or_risk_factor_summary")
        self.assertFalse(tc_out.is_genuine_primary_study_table)

        tc_sens = classify_table_rows([
            "Primary analysis (DerSimonian-Laird)",
            "Excluding extreme outlier",
            "Leave-one-out without Smith",
            "Fixed-effects model",
        ])
        self.assertEqual(tc_sens.table_class, "sensitivity_or_model_summary")

        tc_num = classify_table_rows(["12", "78/348 (22.4)", "0.78 (0.46-1.30)", "14"])
        self.assertEqual(tc_num.table_class, "alignment_or_numeric_artifact")

        tc_base = classify_table_rows(["Age", "Sex", "BMI"], caption="Table 1 Baseline characteristics")
        self.assertEqual(tc_base.table_class, "baseline_characteristics")


class AnankeStudyIdentityTests(unittest.TestCase):
    def test_distinct_nct_and_suffix_override_same_author_year(self):
        e_nct = resolve_pair(
            extract_identity_signals({"study_id": "a", "label": "Smith 2020 (NCT00000001)"}),
            extract_identity_signals({"study_id": "b", "label": "Smith 2020 (NCT00000002)"}),
        )
        self.assertEqual(e_nct.identity_class, "DISTINCT_STUDIES")

        e_suf = resolve_pair(
            extract_identity_signals({"study_id": "a", "label": "Smith 2020a"}),
            extract_identity_signals({"study_id": "b", "label": "Smith 2020b"}),
        )
        self.assertEqual(e_suf.identity_class, "DISTINCT_STUDIES")

    def test_shared_cohort_and_same_doi(self):
        e_doi = resolve_pair(
            extract_identity_signals({"study_id": "a", "label": "A 2021 PFS", "doi": "10.1000/x"}),
            extract_identity_signals({"study_id": "b", "label": "B 2021 OS", "doi": "10.1000/x"}),
        )
        self.assertEqual(e_doi.identity_class, "CONFIRMED_SAME_STUDY")

        e_coh = resolve_pair(
            extract_identity_signals({"study_id": "a", "label": "Wang 2022 (UK Biobank)"}),
            extract_identity_signals({"study_id": "b", "label": "Guo 2024 (UK Biobank)"}),
        )
        self.assertEqual(e_coh.identity_class, "CONFIRMED_OVERLAPPING")

    def test_hard_negative_benchmark_meets_h_ak11(self):
        res = run_identity_benchmark()
        self.assertGreaterEqual(res["n_hard_negatives"], 40)
        self.assertLessEqual(res["false_merge_rate"], 0.05)
        self.assertEqual(res["tp_recall"], 1.0)
        self.assertTrue(res["h_ak11_passed"])


class AnankeDependenceAndMersTests(unittest.TestCase):
    def test_olkin_gleser_exact(self):
        rho = olkin_gleser_shared_control_rho(100, 100, 100)
        self.assertAlmostEqual(rho, 0.5, places=6)

    def test_bell_mccaffrey_cr2_analytical_identity(self):
        y = np.array([1.2, -0.4, 0.8, 0.2, -0.6, 0.5], dtype=float)
        v = np.ones(len(y), dtype=float)
        c = [f"c{i}" for i in range(len(y))]
        r = fit_cr2_rve(y, v, c, working_rho=0.0, tau2=0.0)
        expected_se = float(np.std(y, ddof=1) / math.sqrt(len(y)))
        self.assertAlmostEqual(r["se"], expected_se, places=6)
        self.assertAlmostEqual(r["df_satterthwaite"], 5.0, places=3)

    def test_three_level_reml_singleton_non_identifiable(self):
        y = np.array([0.1, 0.4, -0.2, 0.3], dtype=float)
        v = np.array([0.05, 0.04, 0.06, 0.05], dtype=float)
        r = fit_three_level_reml(y, v, ["a", "b", "c", "d"])
        self.assertFalse(r["identifiable"])
        self.assertIsNone(r["implied_icc"])

    def test_three_level_reml_identifiable_with_clusters(self):
        y = np.array([0.5, 0.52, -0.4, -0.38, 0.1, 0.12, 0.8, 0.82], dtype=float)
        v = np.full(8, 0.02, dtype=float)
        c = ["g1", "g1", "g2", "g2", "g3", "g3", "g4", "g4"]
        r = fit_three_level_reml(y, v, c)
        self.assertTrue(r["identifiable"])
        self.assertIsNotNone(r["implied_icc"])
        self.assertGreater(r["implied_icc"], 0.7)

    def test_multi_granularity_mers_and_z_margin(self):
        studies = [
            {"study_id": "s1", "label": "Smith 2020 (UK Biobank)", "yi": 0.9, "vi": 0.02, "sample_size": 500},
            {"study_id": "s2", "label": "Smith 2020 (UK Biobank) OS", "yi": 0.88, "vi": 0.02, "sample_size": 500},
            {"study_id": "s3", "label": "Lee 2021", "yi": 0.05, "vi": 0.10, "sample_size": 100},
            {"study_id": "s4", "label": "Wang 2022", "yi": -0.02, "vi": 0.12, "sample_size": 90},
        ]
        m = compute_multi_granularity_mers(studies)
        self.assertEqual(m["n_publications"], 4)
        self.assertEqual(m["n_study_clusters"], 3)
        self.assertIn("cost_weighted", m["granularities"])
        zf = compute_threshold_distance_fragility(0.20, 0.10)
        self.assertAlmostEqual(zf["z_abs"], 2.0, places=4)
        self.assertAlmostEqual(zf["z_margin_abs"], abs(2.0 - 1.959963984540054), places=4)

    def test_external_baselines_and_mini_adversarial_v2(self):
        ext = run_external_baseline_validation()
        self.assertTrue(ext["all_passed"], ext)
        adv = run_adversarial_v2(reps_per_scenario=25, seed=42)
        self.assertEqual(adv["n_scenarios"], 16)
        self.assertIn("CR2-RVE", adv["null_summary_alpha_05"])


class AnankeWorkflowAndScorerTests(unittest.TestCase):
    def test_audit_and_correction_10_builder(self):
        syns = [
            {
                "synthesis_id": "t1", "pmcid": "PMC1", "caption": "Outcomes",
                "studies": [
                    {"study_id": "a", "label": "SDNN", "cluster_id": "auth:sdnn", "yi": 0.2, "vi": 0.05},
                    {"study_id": "b", "label": "SDNN", "cluster_id": "auth:sdnn", "yi": 0.3, "vi": 0.05},
                    {"study_id": "c", "label": "RMSSD", "cluster_id": "auth:rmssd", "yi": 0.1, "vi": 0.05},
                ],
            }
        ]
        aud = audit_epistasis_syntheses(syns)
        self.assertEqual(aud["genuine_study_table_count"], 0)
        c10 = build_correction_10_entry(submitted_at="2026-12-27T00:00:00Z", audit_summary=aud, ledger_record_hash="abc")
        self.assertEqual(c10["correction_id"], "corr_v014_ananke_epistasis_table_clustering_audit")

    def test_demo_and_workflow_payloads(self):
        demo = run_demo_payload()
        self.assertTrue(demo["ok"])
        self.assertEqual(demo["external_baselines_passed"], "11/11")
        studies = [
            {"study_id": "s1", "label": "Alpha 2021 (NCT01111111)", "yi": 0.4, "vi": 0.05},
            {"study_id": "s2", "label": "Beta 2022 (NCT02222222)", "yi": 0.3, "vi": 0.06},
            {"study_id": "s3", "label": "Gamma 2023 (NCT03333333)", "yi": 0.5, "vi": 0.04},
        ]
        ap = ananke_assess_payload(studies, rho=0.5)
        self.assertTrue(ap["ok"])
        self.assertIn("cr2_rve", ap)
        ip = ananke_resolve_identities_payload(studies)
        self.assertTrue(ip["ok"])
        self.assertEqual(ip["unique_clusters"], 3)

    def test_edbench_v6_zero_import_scorer(self):
        scorer_path = Path(__file__).resolve().parent.parent / "benchmarks" / "edbench-v6" / "score_submission.py"
        spec = importlib.util.spec_from_file_location("edbench_v6_scorer", scorer_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with tempfile.TemporaryDirectory() as tmp:
            gp = Path(tmp) / "gold.json"
            pp = Path(tmp) / "pred.json"
            gp.write_text(json.dumps({"cases": [
                {"case_id": "c1", "task": "table_classification", "gold_label": "genuine_primary_study_table"},
                {"case_id": "c2", "task": "study_identity_resolution", "split_tag": "hard_negative", "gold_label": "DISTINCT_STUDIES"},
            ]}))
            pp.write_text(json.dumps({"predictions": [
                {"case_id": "c1", "label": "genuine_primary_study_table"},
                {"case_id": "c2", "label": "CONFIRMED_SAME_STUDY"},
            ]}))
            out = mod.score_predictions(gp, pp)
            self.assertEqual(out["overall_accuracy"], 0.5)
            self.assertEqual(out["hard_negative_false_merge_rate"], 1.0)


class AnankeFallbackExtractorTests(unittest.TestCase):
    def test_split_2col_and_bare_cite_enrichment(self):
        import xml.etree.ElementTree as ET
        from estcheck.aletheia.ananke.synthesize_ananke import _extract_table_quantitative_fallback

        xml = """<table-wrap id="tab4">
          <label>Table 4</label><caption><p>SMD summary</p></caption>
          <table>
            <thead><tr><th>References</th><th colspan="2">N</th><th>SMD</th><th>95% CI</th></tr></thead>
            <tbody>
              <tr><td><xref ref-type="bibr" rid="B1">[1]</xref></td><td>46</td><td>140</td><td>−1.48</td><td>[−1.85, −1.12]</td></tr>
              <tr><td><xref ref-type="bibr" rid="B2">[2]</xref></td><td>205</td><td>200</td><td>−1.11</td><td>[−1.32, −0.90]</td></tr>
              <tr><td><xref ref-type="bibr" rid="B3">[3]</xref></td><td>100</td><td>100</td><td>−1.14</td><td>[−1.44, −0.84]</td></tr>
            </tbody>
          </table>
        </table-wrap>"""
        refs = {
            "B1": {"doi": "10.1000/b1", "pmid": "101", "author": "sato", "year": "1998"},
            "B2": {"doi": "10.1000/b2", "pmid": "102", "author": "sato", "year": "2004"},
            "B3": {"doi": "10.1000/b3", "pmid": "103", "author": "sato", "year": "2005"},
        }
        rw = {"B1": {"doi": "10.1000/b1", "pmid": "101", "status": "retracted", "retraction_date": "2018-01-01", "nature": "Retraction", "reason": "Faked"}}
        out = _extract_table_quantitative_fallback(ET.fromstring(xml), "PMC999", "tab4", refs, rw, 2012)
        self.assertIsNotNone(out)
        self.assertEqual(out["estimand_scale"], "smd")
        self.assertEqual(len(out["studies"]), 3)
        self.assertTrue(out["studies"][0]["label"].startswith("Sato 1998"))
        self.assertEqual(out["studies"][0]["retraction_status"], "retracted")
        self.assertAlmostEqual(out["studies"][0]["yi"], -1.48, places=4)

    def test_split_3col_uppercase_or_and_slash_ci(self):
        import xml.etree.ElementTree as ET
        from estcheck.aletheia.ananke.synthesize_ananke import _extract_table_quantitative_fallback

        xml_3col = """<table-wrap id="T7">
          <caption><p>Hospitalized Odds Ratio statistics</p></caption>
          <table>
            <thead><tr><th>Study</th><th>Odds ratio</th><th>95 CI low</th><th>95 CI high</th></tr></thead>
            <tbody>
              <tr><td>Total</td><td>0.67</td><td>0.57</td><td>0.80</td></tr>
              <tr><td>TrialA <xref ref-type="bibr" rid="R1">1</xref></td><td>1.05</td><td>0.56</td><td>1.99</td></tr>
              <tr><td>TrialB <xref ref-type="bibr" rid="R2">2</xref></td><td>0.61</td><td>0.29</td><td>1.30</td></tr>
              <tr><td>TrialC <xref ref-type="bibr" rid="R3">3</xref></td><td>0.44</td><td>0.25</td><td>0.79</td></tr>
            </tbody>
          </table>
        </table-wrap>"""
        refs = {
            "R1": {"doi": "10.1000/r1", "pmid": "201", "author": "alpha", "year": "2021"},
            "R2": {"doi": "10.1000/r2", "pmid": "202", "author": "beta", "year": "2021"},
            "R3": {"doi": "10.1000/r3", "pmid": "203", "author": "gamma", "year": "2022"},
        }
        out3 = _extract_table_quantitative_fallback(ET.fromstring(xml_3col), "PMC888", "T7", refs, {}, 2023)
        self.assertIsNotNone(out3)
        self.assertEqual(out3["estimand_scale"], "log_or")
        self.assertEqual(len(out3["studies"]), 3)
        self.assertAlmostEqual(out3["studies"][0]["yi"], math.log(1.05), places=4)

        xml_slash = """<table-wrap id="T6">
          <caption><p>GRADE</p></caption>
          <table>
            <thead><tr><th>Study</th><th>Effect size: OR (95% CI)</th></tr></thead>
            <tbody>
              <tr><td>Alpha 2021</td><td>0.32(0.25/0.41)</td></tr>
              <tr><td>Beta 2021</td><td>0.78(0.45/1.33)</td></tr>
              <tr><td>Gamma 2022</td><td>0.01 (0.00, 0.02)</td></tr>
              <tr><td>Delta 2022</td><td>0.44 (0.25/0.79)</td></tr>
            </tbody>
          </table>
        </table-wrap>"""
        out_s = _extract_table_quantitative_fallback(ET.fromstring(xml_slash), "PMC777", "T6", {}, {}, 2023)
        self.assertIsNotNone(out_s)
        # Rounded-zero log CI (Gamma) MUST be skipped, leaving 3 valid rows
        self.assertEqual(len(out_s["studies"]), 3)
        self.assertAlmostEqual(out_s["studies"][0]["yi"], math.log(0.32), places=4)

    def test_complete_evidence_collapse_emitted(self):
        from estcheck.aletheia.ananke.synthesize_ananke import _analyze_synthesis

        syn = {
            "synthesis_id": "PMC_TEST:tab4",
            "pmcid": "PMC_TEST",
            "channel": "retraction_enriched",
            "article_doi": "10.1000/test",
            "article_title": "Test collapse",
            "article_pub_year": 2012,
            "table_id": "tab4",
            "caption": "Test SMD",
            "estimand_scale": "smd",
            "source_provenance": "unit_test",
            "has_retracted_or_eoc": True,
            "n_retracted": 3,
            "n_eoc": 0,
            "studies": [
                {"study_id": "s1", "label": "Sato 1998", "yi": -1.48, "vi": 0.035, "doi": "10.1000/1", "retraction_status": "retracted"},
                {"study_id": "s2", "label": "Sato 2004", "yi": -1.11, "vi": 0.011, "doi": "10.1000/2", "retraction_status": "retracted"},
                {"study_id": "s3", "label": "Sato 2005", "yi": -1.14, "vi": 0.023, "doi": "10.1000/3", "retraction_status": "retracted"},
                {"study_id": "s4", "label": "Lee 2006", "yi": -0.50, "vi": 0.040, "doi": "10.1000/4", "retraction_status": "active"},
            ],
        }
        an = _analyze_synthesis(syn)
        self.assertIsNotNone(an)
        self.assertIsNotNone(an["retraction_cf"])
        self.assertTrue(an["retraction_cf"]["complete_evidence_collapse"])
        self.assertEqual(an["retraction_cf"]["remaining_studies"], 1)
        self.assertIsNone(an["retraction_cf"]["cf_theta"])
        self.assertTrue(an["retraction_cf"]["statistical_flip"])

    def test_rejects_lowercase_or_and_repeated_doi_ae_tables(self):
        import xml.etree.ElementTree as ET
        from estcheck.aletheia.ananke.synthesize_ananke import _extract_table_quantitative_fallback

        # Lowercase English 'or' in '1 or more medical high risk' must NEVER match Odds Ratio
        xml_demo = """<table-wrap id="T4">
          <caption><p>Trial recruitment summary</p></caption>
          <table>
            <thead><tr><th>Study</th><th>mITT</th><th>1 or more medical high risk</th><th>Metric</th></tr></thead>
            <tbody>
              <tr><td>TrialA 2021</td><td>100</td><td>45</td><td>1.20 (0.90, 1.60)</td></tr>
              <tr><td>TrialB 2021</td><td>200</td><td>80</td><td>1.10 (0.85, 1.40)</td></tr>
              <tr><td>TrialC 2022</td><td>150</td><td>60</td><td>0.95 (0.70, 1.30)</td></tr>
            </tbody>
          </table>
        </table-wrap>"""
        self.assertIsNone(_extract_table_quantitative_fallback(ET.fromstring(xml_demo), "PMC1", "T4", {}, {}, 2023))

        # Multi-adverse-event table with only 1 repeated DOI must be rejected
        xml_ae = """<table-wrap id="Tab7">
          <caption><p>Safety adverse events OR</p></caption>
          <table>
            <thead><tr><th>Adverse event</th><th>OR (95% CI)</th></tr></thead>
            <tbody>
              <tr><td>Any AE <xref ref-type="bibr" rid="R1">[1]</xref></td><td>0.22 (0.15, 0.31)</td></tr>
              <tr><td>Any serious AE <xref ref-type="bibr" rid="R1">[1]</xref></td><td>1.00 (0.39, 2.58)</td></tr>
              <tr><td>Bronchitis <xref ref-type="bibr" rid="R1">[1]</xref></td><td>3.08 (0.12, 77.9)</td></tr>
              <tr><td>Diarrhea <xref ref-type="bibr" rid="R1">[1]</xref></td><td>1.85 (0.92, 3.70)</td></tr>
            </tbody>
          </table>
        </table-wrap>"""
        refs_ae = {"R1": {"doi": "10.1016/s0140-6736(19)32500-0", "pmid": "31862249", "author": "lagae", "year": "2019"}}
        self.assertIsNone(_extract_table_quantitative_fallback(ET.fromstring(xml_ae), "PMC2", "Tab7", refs_ae, {}, 2023))


class AnankeAdversarialAuditRegressionTests(unittest.TestCase):
    def test_cohort_regex_blocks_surname_substring_false_positives(self):
        for lbl in ("White 2021", "Whittaker 2020 [23]", "Zaric 2009 [22]"):
            sig = extract_identity_signals({"study_id": "s", "label": lbl})
            self.assertNotIn("whi", sig.cohort, lbl)
            self.assertNotIn("aric", sig.cohort, lbl)
        res = run_identity_benchmark()
        self.assertEqual(res["false_merge_rate"], 0.0)
        self.assertEqual(res["tp_detected"], res["n_true_positives"])

    def test_classifier_rejects_pooled_subgroups_multi_etal_bare_doi_and_covid_prefix(self):
        tc_sub = classify_table_rows([
            "Cohort studies (5)",
            "Case-control studies (4)",
            "Adjusted risk factors (6)",
        ], dois=["10.1000/a", "10.1000/b", "10.1000/c"])
        self.assertFalse(tc_sub.is_genuine_primary_study_table)

        tc_multi = classify_table_rows([
            "Smith et al. 2018; Jones et al. 2019",
            "Wang et al. 2020; Lee et al. 2021",
            "Kim et al. 2019; Patel et al. 2020",
        ], dois=["10.1000/d", "10.1000/e", "10.1000/f"])
        self.assertFalse(tc_multi.is_genuine_primary_study_table)

        tc_bare = classify_table_rows([
            "Autonomy",
            "Competence",
            "Relatedness",
        ], dois=["10.1000/g", "10.1000/h", "10.1000/i"])
        self.assertFalse(tc_bare.is_genuine_primary_study_table)

        tc_covid = classify_table_rows([
            "COVID-19 (2020-2022)",
            "SARS-CoV-2 (2020)",
            "Overall analysis (2021)",
        ])
        self.assertFalse(tc_covid.is_genuine_primary_study_table)

    def test_adversarial_v2_includes_reml_and_all_13_null_scenarios(self):
        adv = run_adversarial_v2(reps_per_scenario=20, seed=42)
        self.assertEqual(adv["n_null_scenarios"], 13)
        self.assertEqual(adv["n_well_specified_null_scenarios"], 10)
        self.assertIn("REML", adv["null_summary_alpha_05"])
        self.assertIn("exploratory_well_specified_null_10", adv)
        self.assertIn("REML", adv["exploratory_well_specified_null_10"])
        self.assertIn("mc_se_alpha_05", adv["scenarios"][0]["estimators"]["CR2-RVE"])

    def test_edbench_v6_counts_missing_hard_negatives(self):
        scorer_path = Path(__file__).resolve().parent.parent / "benchmarks" / "edbench-v6" / "score_submission.py"
        spec = importlib.util.spec_from_file_location("edbench_v6_scorer_miss", scorer_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with tempfile.TemporaryDirectory() as tmp:
            gp = Path(tmp) / "gold.json"
            pp = Path(tmp) / "pred.json"
            gp.write_text(json.dumps({"cases": [
                {"case_id": "c1", "task": "table_classification", "gold_label": "genuine_primary_study_table"},
                {"case_id": "c2", "task": "study_identity_resolution", "split_tag": "hard_negative", "gold_label": "DISTINCT_STUDIES"},
                {"case_id": "c3", "task": "study_identity_resolution", "split_tag": "hard_negative", "gold_label": "DISTINCT_STUDIES"},
            ]}))
            pp.write_text(json.dumps({"predictions": [
                {"case_id": "c1", "label": "genuine_primary_study_table"},
                {"case_id": "c2", "label": "DISTINCT_STUDIES"},
            ]}))
            out = mod.score_predictions(gp, pp)
            self.assertEqual(out["hard_negative_total"], 2)
            self.assertEqual(out["hard_negative_missing"], 1)
            self.assertEqual(out["hard_negative_false_merge_rate"], 0.0)


if __name__ == "__main__":
    unittest.main()
