import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from estcheck import temporal


class TestTemporalBlocks(unittest.TestCase):
    def test_unknown_event_occurrence_stays_unknown(self):
        block = temporal.build_temporal(retrieval_time="2026-12-12T00:00:00Z")
        self.assertIsNone(block["event_time"])
        self.assertEqual(block["event_precision"], "unknown")
        self.assertIn("unknown", temporal.describe(block))

    def test_event_time_requires_precision_and_rejects_contradictions(self):
        with self.assertRaises(ValueError):
            temporal.build_temporal(event_precision="day")
        with self.assertRaises(ValueError):
            temporal.build_temporal(event_time="2020-01-01T00:00:00Z",
                                    event_precision="unknown")
        block = temporal.build_temporal(event_time="2020-01-01T00:00:00Z",
                                        event_precision="day")
        self.assertEqual(block["event_precision"], "day")

    def test_retrieval_time_is_never_substituted_for_event_time(self):
        block = temporal.build_temporal(retrieval_time="2026-12-12T00:00:00Z",
                                        assertion_time="2026-12-12T00:00:00Z")
        self.assertIsNone(block["event_time"])
        self.assertEqual(block["retrieval_time"], "2026-12-12T00:00:00Z")

    def test_future_effective_policy_is_not_yet_effective(self):
        block = temporal.build_temporal(
            retrieval_time="2026-12-12T00:00:00Z",
            applicable_from="2027-01-01T00:00:00Z")
        status = temporal.applicability_at(block, "2026-12-12T00:00:00Z")
        self.assertEqual(status["status"], temporal.NOT_YET_EFFECTIVE)

    def test_expired_representation_is_expired(self):
        block = temporal.build_temporal(
            retrieval_time="2026-01-01T00:00:00Z",
            applicable_to="2026-06-01T00:00:00Z")
        self.assertEqual(temporal.applicability_at(block, "2026-12-12T00:00:00Z")["status"],
                         temporal.EXPIRED)
        self.assertEqual(temporal.applicability_at(block, "2026-03-01T00:00:00Z")["status"],
                         temporal.APPLICABLE)

    def test_no_stated_period_is_not_applicable(self):
        block = temporal.build_temporal(retrieval_time="2026-12-12T00:00:00Z")
        self.assertEqual(temporal.applicability_at(block, "2026-12-12T00:00:00Z")["status"],
                         temporal.NO_STATED_PERIOD)

    def test_conflicting_source_timestamps_are_preserved_as_uncertainty(self):
        block = temporal.build_temporal(
            event_time="2020-01-01T00:00:00Z",
            event_precision="day",
            retrieval_time="2026-12-12T00:00:00Z",
            uncertainty=["registry says 2020-01-01, certificate says 2019-11-30"])
        self.assertIn("registry says 2020-01-01, certificate says 2019-11-30",
                      block["uncertainty"])
        temporal.validate_temporal(block)

    def test_currency_is_about_retrieval_not_event(self):
        block = temporal.build_temporal(event_time="2015-01-01T00:00:00Z",
                                        event_precision="day",
                                        retrieval_time="2026-12-10T00:00:00Z")
        cur = temporal.currency(block, "2026-12-12T00:00:00Z", max_age_days=30)
        self.assertEqual(cur["status"], temporal.CURRENT)
        self.assertLess(cur["age_days"], 30)

    def test_invalid_period_is_rejected(self):
        with self.assertRaises(ValueError):
            temporal.build_temporal(applicable_from="2026-06-01T00:00:00Z",
                                    applicable_to="2026-01-01T00:00:00Z")

    def test_unbounded_uncertainty_is_rejected(self):
        with self.assertRaises(ValueError):
            temporal.build_temporal(uncertainty=["x"] * 11)
        with self.assertRaises(ValueError):
            temporal.build_temporal(uncertainty=[""])

    def test_validation_rejects_tampered_block(self):
        block = temporal.build_temporal(retrieval_time="2026-12-12T00:00:00Z")
        tampered = dict(block, event_precision="day")
        with self.assertRaises(ValueError):
            temporal.validate_temporal(tampered)

    def test_page_effective_date_lands_in_applicable_period(self):
        block = temporal.from_page(
            "<p>These terms are effective January 15, 2027. Refunds within 30 days.</p>",
            "2026-12-12T00:00:00Z")
        self.assertEqual(block["applicable_from"], "2027-01-15T00:00:00Z")
        self.assertIsNone(block["event_time"])
        self.assertEqual(temporal.applicability_at(block, "2026-12-12T00:00:00Z")["status"],
                         temporal.NOT_YET_EFFECTIVE)


if __name__ == "__main__":
    unittest.main()
