"""Historical answers must state what they covered and what they never saw.

An unobserved surface reported as clean is the most damaging thing a counterparty
record can do, because it converts an absence of evidence into an implied finding.
These tests pin the two halves of that: the window narrowing, and the coverage
block that says which surfaces were never observed at all.
"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from estcheck import config
from estcheck.ledger import CANONICAL_SURFACES, Ledger


class HistoryCoverageTests(unittest.TestCase):
    def setUp(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(config, "DEFAULT_HOME", tmp))
        self.ledger = Ledger()
        self.addCleanup(self.ledger.close)
        for observed_at, source in (
            ("2026-12-01T00:00:00Z", "surface:terms"),
            ("2026-12-05T00:00:00Z", "surface:pricing"),
            ("2026-12-10T00:00:00Z", "surface:terms"),
        ):
            self.ledger.append_observation("merchant.example", source,
                                           {"content": observed_at, "status": 200}, "web",
                                           observed_at=observed_at)

    def test_as_of_excludes_later_discoveries(self):
        payload = self.ledger.history_at("merchant.example", "2026-12-06T00:00:00Z")
        self.assertEqual(payload["observation_count"], 2)

    def test_window_narrows_without_changing_what_was_known(self):
        payload = self.ledger.history_at("merchant.example", "2026-12-31T00:00:00Z",
                                         since="2026-12-04T00:00:00Z",
                                         surface="surface:terms")
        self.assertEqual(payload["observation_count"], 1)
        self.assertEqual(payload["observations"][0]["observed_at"], "2026-12-10T00:00:00Z")
        self.assertEqual(payload["window"]["since"], "2026-12-04T00:00:00Z")
        self.assertEqual(payload["window"]["surface"], "surface:terms")

    def test_the_window_end_never_exceeds_the_as_of_instant(self):
        payload = self.ledger.history_at("merchant.example", "2026-12-06T00:00:00Z",
                                         until="2027-01-01T00:00:00Z")
        self.assertEqual(payload["window"]["until"], "2026-12-06T00:00:00Z")

    def test_coverage_names_the_surfaces_that_were_seen(self):
        payload = self.ledger.history_at("merchant.example", "2026-12-31T00:00:00Z")
        coverage = payload["coverage"]
        self.assertEqual(coverage["first_in_window"], "2026-12-01T00:00:00Z")
        self.assertEqual(coverage["last_in_window"], "2026-12-10T00:00:00Z")
        self.assertIn("terms", coverage["surfaces_in_window"])
        self.assertIn("pricing", coverage["surfaces_in_window"])

    def test_an_observed_surface_is_never_reported_as_never_observed(self):
        payload = self.ledger.history_at("merchant.example", "2026-12-31T00:00:00Z")
        coverage = payload["coverage"]
        self.assertNotIn("terms", coverage["surfaces_never_observed"])
        self.assertNotIn("pricing", coverage["surfaces_never_observed"])
        self.assertFalse(set(coverage["surfaces_in_window"])
                         & set(coverage["surfaces_never_observed"]))

    def test_absence_is_not_absence_of_evidence(self):
        payload = self.ledger.history_at("merchant.example", "2026-12-31T00:00:00Z")
        self.assertTrue(any("absence of an observation" in item
                            for item in payload["limitations"]))
        self.assertIn("privacy", payload["coverage"]["surfaces_never_observed"])

    def test_an_unknown_domain_returns_an_empty_window_not_an_error(self):
        payload = self.ledger.history_at("never-observed.example", "2026-12-31T00:00:00Z")
        self.assertEqual(payload["observation_count"], 0)
        self.assertEqual(payload["coverage"]["surfaces_in_window"], [])
        self.assertEqual(set(payload["coverage"]["surfaces_never_observed"]),
                         set(CANONICAL_SURFACES))

    def test_the_surface_vocabulary_matches_the_collector(self):
        from estcheck import collection
        self.assertEqual(CANONICAL_SURFACES, set(collection.WEB_SURFACE_TYPES))
        self.assertIn("homepage", collection.WEB_SURFACE_TYPES)


if __name__ == "__main__":
    unittest.main()
