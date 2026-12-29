# SPDX-License-Identifier: Apache-2.0
"""Regression tests for study-identity normalization and row-aligned clustering."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import unittest
from pathlib import Path
from unittest import mock

from estcheck.aletheia.ananke.study_identity import (
    build_identity_graph,
    extract_identity_signals,
    normalize_doi,
    normalize_pmid,
    resolve_pair,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
HAS_SCIPY = importlib.util.find_spec("scipy") is not None


def _resolve(a: dict, b: dict) -> str:
    return resolve_pair(
        extract_identity_signals({"study_id": "a", **a}),
        extract_identity_signals({"study_id": "b", **b}),
    ).identity_class


class NormalizationTests(unittest.TestCase):
    def test_doi_and_pmid_spellings(self):
        for raw in ("10.1/X", "https://doi.org/10.1/x", "http://dx.doi.org/10.1/x", "doi:10.1/x", "DOI 10.1/x."):
            self.assertEqual(normalize_doi(raw), "10.1/x", raw)
        for raw in ("123", 123, "PMID: 123", "https://pubmed.ncbi.nlm.nih.gov/123/"):
            self.assertEqual(normalize_pmid(raw), "123", raw)
        for raw in (None, "", "n/a", "https://example.org/10.1/x"):
            self.assertIsNone(normalize_doi(raw))
            self.assertIsNone(normalize_pmid(raw))

    def test_same_doi_in_different_spellings_is_same_study(self):
        self.assertEqual(
            _resolve({"label": "Smith 2020", "doi": "https://doi.org/10.1/X"}, {"label": "Jones 2021", "doi": "10.1/x"}),
            "CONFIRMED_SAME_STUDY",
        )

    def test_ids_from_different_registries_do_not_prove_distinctness(self):
        self.assertEqual(
            _resolve({"label": "Smith 2020 (NCT01234567)"}, {"label": "Smith 2020 (ISRCTN12345678)"}),
            "POSSIBLE_OVERLAP",
        )
        self.assertEqual(
            _resolve({"label": "Smith 2020 (ISRCTN12345678)"}, {"label": "Smith 2020 (ISRCTN87654321)"}),
            "DISTINCT_STUDIES",
        )

    def test_surname_particles_do_not_merge_different_authors(self):
        for x, y in (("Van Dijk", "Van Gogh"), ("De Vries", "De Boer"), ("van der Berg", "van der Meer")):
            self.assertEqual(
                _resolve({"label": f"{x} 2020", "sample_size": 300, "outcome": "os"},
                         {"label": f"{y} 2020", "sample_size": 300, "outcome": "os"}),
                "DISTINCT_STUDIES", (x, y),
            )
        self.assertEqual(_resolve({"label": "van der Berg 2020 PFS"}, {"label": "van der Berg 2020 OS"}), "PROBABLE_OVERLAP")

    def test_particle_like_surnames_and_diacritics(self):
        author = lambda label: extract_identity_signals({"label": label}).first_author  # noqa: E731
        self.assertEqual(author("Du XY 2020"), "du")
        self.assertEqual(author("Le et al. 2020"), "le")
        self.assertEqual(author("Müller 2020"), author("Muller 2020"))
        self.assertEqual(author("D'Agostino 2020"), "d'agostino")

    def test_nhs_ii_spelling(self):
        self.assertEqual(_resolve({"label": "Ann 2020", "cohort": "NHSII"}, {"label": "Bo 2021 (NHS II)"}), "CONFIRMED_OVERLAPPING")


class RowAlignedClusterTests(unittest.TestCase):
    def test_duplicate_study_ids_keep_their_own_clusters(self):
        g = build_identity_graph([
            {"label": "Smith 2020", "doi": "10.1/a"},
            {"label": "Smith 2020", "doi": "10.1/b"},
            {"label": "Lee 2021", "doi": "10.1/b"},
        ])
        c = g["cluster_ids"]
        self.assertNotEqual(c[0], c[1])
        self.assertEqual(c[1], c[2])

    def test_confirmed_clusters_are_not_attributed_to_first_row_with_same_id(self):
        # Previously both confirmed edges were attributed to row 0, merging all five rows.
        g = build_identity_graph([
            {"study_id": "x", "label": "Ann 2020", "doi": "10.1/a"},
            {"study_id": "y", "label": "Bea 2020", "doi": "10.1/a"},
            {"study_id": "x", "label": "Cat 2020", "doi": "10.1/b"},
            {"study_id": "z", "label": "Dee 2020", "doi": "10.1/b"},
        ])
        self.assertEqual(g["unique_confirmed_clusters"], 2)

    def test_transitive_conflicts_are_surfaced(self):
        g = build_identity_graph([
            {"study_id": "1", "label": "Smith 2020 PFS", "doi": "10.1/a"},
            {"study_id": "2", "label": "Smith 2020 OS"},
            {"study_id": "3", "label": "Smith 2020 PFS", "doi": "10.1/b"},
        ])
        self.assertEqual(g["unique_clusters"], 1)
        self.assertEqual([(e["study_a"], e["study_b"]) for e in g["transitive_conflicts"]], [("1", "3")])

    def test_published_case_study_clusters_are_unchanged(self):
        def partition(ids):
            seen: dict = {}
            return [seen.setdefault(i, len(seen)) for i in ids]

        cases = json.loads((REPO_ROOT / "site/data/ananke_case_studies.json").read_text(encoding="utf-8"))["cases"]
        self.assertEqual(len(cases), 27)
        for case in cases:
            with self.subTest(case["synthesis_id"]):
                g = build_identity_graph(case["studies"])
                self.assertEqual(partition(g["cluster_ids"]), partition(s["cluster_id"] for s in case["studies"]))


@unittest.skipUnless(HAS_SCIPY, "optional [aletheia] dependencies not installed")
class WorkflowRegressionTests(unittest.TestCase):
    def test_assess_accepts_rows_without_or_with_duplicate_study_id(self):
        from estcheck.aletheia.ananke.workflows import ananke_assess_payload

        rows = [{"label": f"Author{c} 2020", "yi": y, "vi": 0.05} for c, y in (("a", 0.4), ("b", 0.3), ("c", 0.5))]
        self.assertTrue(ananke_assess_payload(rows)["ok"])
        self.assertTrue(ananke_assess_payload([{**r, "study_id": "same"} for r in rows])["ok"])

    def test_verify_baselines_prints_json_and_fails_closed(self):
        from estcheck.aletheia.ananke import workflows

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = workflows.cli_dispatch(["ananke", "verify-baselines"])
        self.assertEqual(rc == 0, json.loads(buf.getvalue())["all_passed"])

        failing = {"all_passed": False, "checks_passed": 6, "checks_total": 7, "checks": [{"ok": False, "metric": "import"}]}
        with mock.patch.object(workflows, "run_external_baseline_validation", return_value=failing):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(workflows.cli_dispatch(["ananke", "verify-baselines"]), 1)
            demo = workflows.run_demo_payload()
        self.assertFalse(demo["ok"])
        self.assertEqual(len(demo["external_baselines_failed"]), 1)


if __name__ == "__main__":
    unittest.main()
