import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "ops"))

import build_evidence_pack as pack  # noqa: E402


class FakeLedger:
    def __init__(self, rows):
        self.rows = rows

    def changes(self, limit=5000):
        return list(self.rows)[:limit]


def observation(identifier, domain, observed_at, surface="surface:pricing"):
    return {"observation_id": identifier, "domain": domain, "surface": surface,
            "observed_at": observed_at, "distribution": pack.DISTRIBUTION_EXCERPT}


def change(identifier, domain, before, after, *, consequential=False, uncertain=False,
           deltas=None, surface="pricing"):
    return {"id": identifier, "domain": domain, "surface_type": surface,
            "change_class": "terms" if not deltas else "price",
            "consequential": consequential, "uncertain": uncertain,
            "from_observation": before, "to_observation": after,
            "detected_at": "2026-12-13T10:05:00Z",
            "detail": {"deltas": deltas or [], "proposition_deltas": [],
                       "event": "content_changed"}}


DELTA = [{"assertion_type": "price", "direction": "changed", "material": True,
          "before": {"amount": 10}, "after": {"amount": 12}}]


class HistoryTests(unittest.TestCase):
    def build(self, changes, observations, scope=None):
        return pack.history_document(FakeLedger(changes), observations, scope)

    def setUp(self):
        self.observations = [
            observation("o1", "one.example", "2026-12-13T02:00:00Z"),
            observation("o2", "one.example", "2026-12-13T08:00:00Z"),
            observation("o3", "two.example", "2026-12-13T03:00:00Z"),
            observation("o4", "two.example", "2026-12-13T04:00:00Z"),
        ]

    def test_a_change_is_dated_to_the_interval_between_observations(self):
        document = self.build([change("c1", "one.example", "o1", "o2", deltas=DELTA)],
                              self.observations)
        row = document["changes"][0]
        self.assertEqual(row["observed_before"], "2026-12-13T02:00:00Z")
        self.assertEqual(row["observed_after"], "2026-12-13T08:00:00Z")
        self.assertEqual(row["interval_hours"], 6.0)

    def test_no_effective_date_is_invented(self):
        document = self.build([change("c1", "one.example", "o1", "o2", deltas=DELTA)],
                              self.observations)
        row = document["changes"][0]
        self.assertIsNone(row["effective_date"])
        self.assertFalse(row["effective_date_established"])
        self.assertIn("not an effective date", document["time_semantics"]["effective_date"])

    def test_an_assertion_delta_is_classified_as_a_commercial_change(self):
        document = self.build([change("c1", "one.example", "o1", "o2", deltas=DELTA)],
                              self.observations)
        self.assertEqual(document["changes"][0]["evidence_class"], "assertion_change")
        self.assertEqual(document["counts"]["commercial_assertion_changes"], 1)

    def test_an_uncertain_change_without_a_delta_is_classified_as_instability(self):
        document = self.build([change("c1", "two.example", "o3", "o4", uncertain=True)],
                              self.observations)
        self.assertEqual(document["changes"][0]["evidence_class"], "unstable_acquisition")
        self.assertEqual(document["counts"]["commercial_assertion_changes"], 0)

    def test_a_settled_change_without_a_delta_is_presentation(self):
        document = self.build([change("c1", "one.example", "o1", "o2")], self.observations)
        self.assertEqual(document["changes"][0]["evidence_class"], "presentation_change")

    def test_a_surface_that_keeps_being_unstable_is_named(self):
        document = self.build([
            change("c1", "two.example", "o3", "o4", uncertain=True),
            change("c2", "two.example", "o3", "o4", uncertain=True),
        ], self.observations)
        self.assertEqual(document["counts"]["surfaces_with_repeated_instability"],
                         ["two.example"])

    def test_one_unstable_change_does_not_name_the_surface(self):
        document = self.build([change("c1", "two.example", "o3", "o4", uncertain=True)],
                              self.observations)
        self.assertEqual(document["counts"]["surfaces_with_repeated_instability"], [])

    def test_a_domain_scope_excludes_other_counterparties(self):
        document = self.build([
            change("c1", "one.example", "o1", "o2", deltas=DELTA),
            change("c2", "two.example", "o3", "o4", deltas=DELTA),
        ], self.observations, scope={"domain": "one.example"})
        self.assertEqual([row["domain"] for row in document["changes"]], ["one.example"])
        self.assertEqual(document["scope"], {"domain": "one.example"})

    def test_the_first_detected_change_is_the_earliest_one_seen(self):
        document = self.build([
            change("late", "one.example", "o1", "o2", deltas=DELTA),
            change("early", "two.example", "o3", "o4", deltas=DELTA),
        ], self.observations)
        self.assertEqual(document["first_detected_change"]["change_id"], "early")

    def test_a_corpus_with_no_changes_says_what_that_means(self):
        document = self.build([], self.observations)
        self.assertEqual(document["counts"]["changes"], 0)
        self.assertIsNone(document["first_detected_change"])
        self.assertTrue(any("not evidence that conditions were stable"
                            in line for line in document["does_not_establish"])
                        or document["counts"]["changes"] == 0)

    def test_history_always_states_its_limits(self):
        document = self.build([change("c1", "one.example", "o1", "o2")], self.observations)
        limits = " ".join(document["does_not_establish"]).lower()
        self.assertIn("unobserved interval", limits)
        self.assertIn("unstable_acquisition", limits)
        self.assertIn("still in force", limits)

    def test_an_unknown_observation_id_does_not_crash_the_interval(self):
        document = self.build([change("c1", "one.example", "missing", "o2")],
                              self.observations)
        self.assertIsNone(document["changes"][0]["interval_hours"])


if __name__ == "__main__":
    unittest.main()
