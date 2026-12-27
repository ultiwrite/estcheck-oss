# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Unit tests for Project ALETHEIA II (EstCheck v0.12.0)."""

from __future__ import annotations

import json
import math
import subprocess
import sys
import unittest
from pathlib import Path

import numpy as np

from estcheck.aletheia.aletheia_ii.claim_lineage import (
    DEPENDENCE_LEVELS,
    ENTITY_TYPES,
    RELATION_TYPES,
    attach_edx_v03_claim_lineage_extension,
    classify_claim_dependence,
)
from estcheck.aletheia.aletheia_ii.math_frontier import (
    compute_mers,
    covariance_uncertainty_bounds,
    dependence_aware_influence_function,
)
from estcheck.aletheia.aletheia_ii.meta_engine import (
    StudyRecord,
    compare_counterfactual,
    compute_influence_diagnostics,
    compute_loco_diagnostics,
    mantel_haenszel_pool,
    pool_meta_analysis,
)
from estcheck.aletheia.aletheia_ii.workflows import (
    claim_lineage_payload,
    reconstruct_payload,
    temporal_diff_payload,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


class AlethiaIIEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.binary = [
            StudyRecord.from_binary_2x2("b1", "B1", 10, 100, 20, 100, measure="log_or"),
            StudyRecord.from_binary_2x2("b2", "B2", 15, 120, 25, 120, measure="log_or"),
            StudyRecord.from_binary_2x2("b3", "B3", 8, 80, 18, 80, measure="log_or"),
            StudyRecord.from_binary_2x2("b4", "B4", 12, 110, 22, 110, measure="log_or"),
        ]
        self.het = [
            StudyRecord("h1", "H1", 0.10, 0.04, cluster_id="c1"),
            StudyRecord("h2", "H2", 0.45, 0.03, cluster_id="c2"),
            StudyRecord("h3", "H3", 0.80, 0.05, cluster_id="c3"),
            StudyRecord("h4", "H4", -0.05, 0.06, cluster_id="c4"),
            StudyRecord("h5", "H5", 0.60, 0.02, cluster_id="c5"),
        ]

    def test_fe_matches_closed_form(self) -> None:
        res = pool_meta_analysis(self.binary, estimator="FE", scale="log_or")
        yi = np.array([s.yi for s in self.binary])
        vi = np.array([s.vi for s in self.binary])
        w = 1.0 / vi
        self.assertAlmostEqual(res["theta"], float(np.sum(w * yi) / np.sum(w)), places=11)
        self.assertAlmostEqual(res["se"], float(1.0 / math.sqrt(float(np.sum(w)))), places=11)

    def test_reml_and_pm_optimality(self) -> None:
        reml = pool_meta_analysis(self.het, estimator="REML")
        pm = pool_meta_analysis(self.het, estimator="PM")
        yi = np.array([s.yi for s in self.het])
        vi = np.array([s.vi for s in self.het])
        wr = 1.0 / (vi + reml["tau2"])
        mu = float(np.sum(wr * yi) / np.sum(wr))
        grad = 0.5 * (float(np.sum(wr)) - float(np.sum(wr * wr)) / float(np.sum(wr)) - float(np.sum(wr * wr * (yi - mu) ** 2)))
        self.assertLess(abs(grad), 1e-8)
        wp = 1.0 / (vi + pm["tau2"])
        mup = float(np.sum(wp * yi) / np.sum(wp))
        self.assertLess(abs(float(np.sum(wp * (yi - mup) ** 2)) - (len(self.het) - 1)), 1e-8)

    def test_hksj_wider_than_reml_under_heterogeneity(self) -> None:
        reml = pool_meta_analysis(self.het, estimator="REML")
        hksj = pool_meta_analysis(self.het, estimator="HKSJ")
        self.assertGreater(hksj["ci_hi"] - hksj["ci_lo"], reml["ci_hi"] - reml["ci_lo"])

    def test_mantel_haenszel_and_continuous_smd(self) -> None:
        mh = mantel_haenszel_pool(self.binary, measure="log_or")
        self.assertLess(mh["exp_theta"], 1.0)
        s1 = StudyRecord.from_continuous("c1", "C1", 5.2, 2.0, 50, 4.1, 2.1, 50, measure="smd")
        self.assertGreater(s1.yi, 0.4)
        self.assertGreater(s1.vi, 0.0)

    def test_counterfactual_loo_loco_and_mers_cluster_inequality(self) -> None:
        witness = [
            StudyRecord("d1", "D1", 0.50, 0.04, cluster_id="DUP", retraction_status="retracted"),
            StudyRecord("d2", "D2", 0.50, 0.04, cluster_id="DUP"),
            StudyRecord("d3", "D3", 0.50, 0.04, cluster_id="DUP"),
            StudyRecord("i1", "I1", 0.02, 0.04, cluster_id="I1"),
            StudyRecord("i2", "I2", 0.00, 0.04, cluster_id="I2"),
            StudyRecord("i3", "I3", -0.02, 0.04, cluster_id="I3"),
        ]
        m_s = compute_mers(witness, estimator="FE", mode="study")
        m_c = compute_mers(witness, estimator="FE", mode="cluster")
        self.assertLess(m_c["fragility_number"], m_s["fragility_number"])
        self.assertEqual(m_c["fragility_number"], 1)
        cf = compare_counterfactual(witness, {"d1", "d2", "d3"})
        self.assertTrue(cf["summary_reml"]["ci_crosses_null_flip"])
        self.assertEqual(len(compute_influence_diagnostics(witness)), len(witness))
        self.assertGreaterEqual(len(compute_loco_diagnostics(witness)), 2)
        cb = covariance_uncertainty_bounds(witness)
        self.assertGreater(cb["ci_width_ratio_max_to_rho0"], 1.0)
        self.assertEqual(len(dependence_aware_influence_function(witness)), len(witness))

    def test_claim_lineage_taxonomy_and_table_wrap_fix(self) -> None:
        self.assertEqual(len(ENTITY_TYPES), 14)
        self.assertEqual(len(RELATION_TYPES), 13)
        self.assertEqual(len(DEPENDENCE_LEVELS), 12)
        # Table row numeric inclusion must NOT be passing_background
        c_tbl = classify_claim_dependence("89105 patients aOR = 1.93 (1.60-2.41)", in_table=True, in_pooled_model=True)
        self.assertEqual(c_tbl.level, "quantitative_evidence_incorporation")
        c_flip = classify_claim_dependence("89105 patients aOR = 1.93 (1.60-2.41)", in_table=True, in_pooled_model=True, counterfactual_conclusion_changed=True)
        self.assertEqual(c_flip.level, "conclusion_changing_dependence")
        c_ret = classify_claim_dependence("This article was subsequently retracted due to fabrication.")
        self.assertEqual(c_ret.level, "retraction_aware_citation")
        c_neg = classify_claim_dependence("No retraction notice was found; citing background overview in introduction.")
        self.assertEqual(c_neg.level, "background_citation")
        self.assertFalse(c_neg.is_retraction_aware)
        c_bg = classify_claim_dependence("Prior reviews discussed cardiovascular risk factors broadly in adults.")
        self.assertEqual(c_bg.level, "background_citation")
        edx = attach_edx_v03_claim_lineage_extension({"edx_version": "0.3.0"}, classifications=[{"level": c_tbl.level}])
        self.assertIn("x_claim_lineage", edx["extensions"])

    def test_edbench_v5_zero_leakage_and_stdlib_scorer(self) -> None:
        res_path = REPO_ROOT / "site/data/edbench_v5_results.json"
        self.assertTrue(res_path.exists())
        doc = json.loads(res_path.read_text())
        self.assertGreaterEqual(doc["total_cases"], 600)
        self.assertTrue(doc["leakage_audit"]["zero_leakage_verified"])
        scorer = REPO_ROOT / "benchmarks/edbench-v5/score_submission.py"
        self.assertTrue(scorer.exists())
        proc = subprocess.run([sys.executable, "-I", str(scorer)], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)  # usage exit confirms zero-import clean load

    def test_workflows_payloads(self) -> None:
        rec_out = reconstruct_payload(json.dumps({
            "scale": "generic",
            "studies": [
                {"id": "s1", "yi": 0.6, "vi": 0.02, "retracted": True},
                {"id": "s2", "yi": 0.0, "vi": 0.05},
                {"id": "s3", "yi": -0.05, "vi": 0.05},
                {"id": "s4", "yi": 0.02, "vi": 0.05},
            ],
        }))
        self.assertTrue(rec_out["ok"])
        self.assertIs(rec_out["action_authorised"], False)
        cl_out = claim_lineage_payload("Study retracted due to data fabrication.")
        self.assertEqual(cl_out["level"], "retraction_aware_citation")
        if (REPO_ROOT / "site/data/aletheia_ii_temporal_snapshots.json").exists():
            td = temporal_diff_payload("2018-12-31", "2026-12-25")
            self.assertTrue(td["ok"])

    def test_adversarial_review_regressions(self) -> None:
        from estcheck.aletheia.aletheia_ii.reconstruct_meta_analyses import (
            _RE_TWO_BY_TWO,
            _detect_scale_from_text,
        )

        # 1. MH rejects non-binary scales
        with self.assertRaises(ValueError):
            pool_meta_analysis(self.binary, estimator="MH", scale="log_hr")
        with self.assertRaises(ValueError):
            pool_meta_analysis(self.het, estimator="MH", scale="generic")

        # 2. compute_mers emits lower_bound=None when search is non-exhaustive (max_exact_k < m_units)
        big = [StudyRecord(f"k{i}", f"K{i}", 1.0, 0.01, cluster_id=f"c{i}") for i in range(12)]
        res_mers = compute_mers(big, estimator="FE", max_exact_k=5, max_depth=3)
        self.assertIsNone(res_mers["fragility_number"])
        self.assertFalse(res_mers["is_exact"])
        self.assertIsNone(res_mers["lower_bound"])

        # 3. Sentence-level negation handling: negated phrases false, mixed positive sentence true
        for neg_txt in (
            "This article has not been retracted.",
            "We included un-retracted primary trials only.",
            "No evidence of retraction was observed.",
            "Neither retracted nor withdrawn at press time.",
            "No expression of concern has been issued.",
            "Published without any erratum or withdrawal.",
        ):
            self.assertFalse(classify_claim_dependence(neg_txt).is_retraction_aware, neg_txt)
        mixed = "Study A has not been retracted. However, Study B was retracted in 2022 for fabrication."
        self.assertTrue(classify_claim_dependence(mixed).is_retraction_aware)

        # 4. Strict 2x2 cell regex & uppercase-only OR scale detection
        self.assertIsNotNone(_RE_TWO_BY_TWO.match("12/45"))
        self.assertIsNotNone(_RE_TWO_BY_TWO.match("12/45 (26.7%)"))
        self.assertIsNone(_RE_TWO_BY_TWO.match("5.9/29.9"))
        self.assertIsNone(_RE_TWO_BY_TWO.match("see text 12/45"))
        self.assertIsNone(_detect_scale_from_text("mortality or hospitalization outcomes"))
        self.assertEqual(_detect_scale_from_text("Pooled OR (95% CI)"), "log_or")
        self.assertEqual(_detect_scale_from_text("Adjusted HRs for survival"), "log_hr")
        self.assertEqual(_detect_scale_from_text("Summary RRs"), "log_rr")
        self.assertEqual(_detect_scale_from_text("Table 2: SMD by arm"), "smd")


if __name__ == "__main__":
    unittest.main()
