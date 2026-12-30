# SPDX-License-Identifier: Apache-2.0
"""EstCheck estimators against values computed by R `metafor` and `clubSandwich`.

The reference file is written by reproduce/r_parity/generate_reference.R, so R is not needed here.
Agreement means the arithmetic matches; it is not a third-party reproduction of any finding.
"""
from __future__ import annotations

import importlib.util
import json
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
HAS_SCIPY = importlib.util.find_spec("scipy") is not None


@unittest.skipUnless(HAS_SCIPY, "optional [aletheia] dependencies not installed")
class RParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ref = json.loads((ROOT / "tests/fixtures/r_reference.json").read_text(encoding="utf-8"))
        cases = json.loads((ROOT / "site/data/ananke_case_studies.json").read_text(encoding="utf-8"))["cases"]
        cls.pairs = [(r, next(c for c in cases if c["case_id"] == r["case_id"])["studies"]) for r in cls.ref["cases"]]

    @staticmethod
    def _arrays(studies):
        return (np.array([s["yi"] for s in studies], float), np.array([s["vi"] for s in studies], float),
                [s["cluster_id"] for s in studies])

    def _close(self, got, want, tol, msg):
        self.assertLessEqual(abs(got - want), tol * max(1.0, abs(want)), f"{msg}: {got} vs R {want}")

    def test_random_effects_estimators(self):
        from estcheck.aletheia.aletheia_ii.meta_engine import StudyRecord, pool_meta_analysis

        self.assertEqual(len(self.pairs), 27)
        for ref, studies in self.pairs:
            recs = [StudyRecord(str(i), str(i), s["yi"], s["vi"]) for i, s in enumerate(studies)]
            for ours, theirs, keys in (("REML", "reml", ("theta", "se", "tau2")), ("DL", "dl", ("theta", "se", "tau2")),
                                       ("HKSJ", "hartung_knapp", ("se", "ci_lo", "ci_hi", "p_value"))):
                fit = pool_meta_analysis(recs, estimator=ours)
                for key in keys:
                    self._close(fit[key], ref[theirs][key], 1e-6, f"{ref['case_id']} {ours} {key}")

    def test_cr2_standard_error_df_and_p(self):
        from estcheck.aletheia.ananke.empirical_dependence import fit_cr2_rve

        multi_row = 0
        for ref, studies in self.pairs:
            yi, vi, ids = self._arrays(studies)
            multi_row += len(set(ids)) < len(ids)
            fit = fit_cr2_rve(yi, vi, ids, working_rho=ref["cr2"]["rho"], tau2=ref["reml"]["tau2"])
            for ours, theirs, tol in (("theta", "theta", 1e-7), ("se", "se", 1e-7), ("df_satterthwaite", "df", 2e-4), ("p_value", "p_value", 1e-6)):
                self._close(fit[ours], ref["cr2"][theirs], tol, f"{ref['case_id']} CR2 {ours}")
        self.assertGreaterEqual(multi_row, 15)  # singleton clusters alone would not exercise the matrix

    def test_three_level_reml(self):
        from estcheck.aletheia.ananke.empirical_dependence import fit_three_level_reml

        seen = 0
        for ref, studies in self.pairs:
            want = ref.get("three_level_reml")
            if want:
                seen += 1
                fit = fit_three_level_reml(*self._arrays(studies))
                for key in ("theta", "se"):
                    self._close(fit[key], want[key], 1e-4, f"{ref['case_id']} 3-level {key}")
        self.assertGreaterEqual(seen, 15)

    def test_effect_sizes(self):
        from estcheck.aletheia.aletheia_ii.meta_engine import StudyRecord

        for name, r in self.ref["effect_sizes"].items():
            if "e1" in r:
                scale = {"or": "log_or", "rr": "log_rr", "rd": "rd"}[name.split("_")[0]]
                rec = StudyRecord.from_binary_2x2("s", "s", r["e1"], r["n1"], r["e2"], r["n2"], measure=scale)
            else:
                rec = StudyRecord.from_continuous("s", "s", *(r[k] for k in ("m1", "sd1", "n1", "m2", "sd2", "n2")), measure=name)
            self._close(rec.yi, r["yi"], 1e-9, f"{name} yi")
            self._close(rec.vi, r["vi"], 1e-9, f"{name} vi")


@unittest.skipUnless(HAS_SCIPY, "optional [aletheia] dependencies not installed")
class SingleClusterTests(unittest.TestCase):
    def test_one_cluster_is_not_estimable_and_row_order_does_not_matter(self):
        from estcheck.aletheia.ananke.empirical_dependence import fit_cr2_rve

        yi, vi = np.array([-0.5, -0.2]), np.array([0.04, 0.01])
        a = fit_cr2_rve(yi, vi, ["c", "c"])
        b = fit_cr2_rve(yi[::-1], vi[::-1], ["c", "c"])
        for fit in (a, b):
            self.assertFalse(fit["estimable"])
            for key in ("se", "ci_lo", "ci_hi", "p_value", "significant_at_alpha"):
                self.assertIsNone(fit[key])
        self.assertAlmostEqual(a["theta"], b["theta"], places=8)

    def test_demo_reports_the_published_bcg_result(self):
        # Previously the figure labelled `bcg_reml` also pooled the two synthetic rows.
        from estcheck.aletheia.ananke.workflows import run_demo_payload

        bcg = run_demo_payload()["bcg_reml"]
        self.assertAlmostEqual(bcg["theta"], -0.7145, places=4)
        self.assertAlmostEqual(bcg["se"], 0.1798, places=4)


if __name__ == "__main__":
    unittest.main()
