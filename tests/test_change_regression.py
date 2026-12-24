import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from estcheck import changes, observation

FIXTURE = Path(__file__).parent.parent / "fixtures" / "change_regression.json"


def reading(pattern, side):
    data = pattern[side]
    assertions = data.get("assertions") or []
    if pattern.get("identical"):
        raw = normalized = "same"
    elif pattern.get("raw_only"):
        raw, normalized = ("a", "b") if side == "previous" else ("c", "b")
    elif pattern.get("normalized_change"):
        raw, normalized = ("a", "b") if side == "previous" else ("c", "d")
    else:
        raw = normalized = f"{side}:{json.dumps(assertions, sort_keys=True)}"
    return {
        "status": data.get("status"),
        "raw_digest": observation.digest_text(raw),
        "normalized_digest": observation.digest_text(normalized),
        "assertions": assertions,
    }


class ChangeRegressionTestCase(unittest.TestCase):
    def setUp(self):
        self.patterns = json.loads(FIXTURE.read_text())["patterns"]

    def test_every_labelled_pattern_classifies_as_expected(self):
        failures = []
        for pattern in self.patterns:
            previous = reading(pattern, "previous")
            current = reading(pattern, "current")
            change = changes.classify(previous=previous, current=current,
                                      surface_type=pattern["surface_type"])
            if pattern.get("expected_none"):
                if change is not None:
                    failures.append((pattern["name"], "expected no event", change))
                continue
            if change is None:
                failures.append((pattern["name"], "expected an event", None))
                continue
            if change["change_class"] != pattern["expected_class"]:
                failures.append((pattern["name"], "class", change["change_class"]))
            if bool(change["consequential"]) != pattern["expected_consequential"]:
                failures.append((pattern["name"], "consequential", change["consequential"]))
            if "expected_uncertain" in pattern and \
                    bool(change["uncertain"]) != pattern["expected_uncertain"]:
                failures.append((pattern["name"], "uncertain", change["uncertain"]))
            if pattern.get("expected_direction"):
                directions = [d.get("direction") for d in
                              (change["detail"].get("deltas") or [])]
                if pattern["expected_direction"] not in directions:
                    failures.append((pattern["name"], "direction", directions))
        self.assertEqual(failures, [])

    def test_false_positive_rate_on_observed_noise_is_zero(self):
        noise = [p for p in self.patterns
                 if p["provenance"] == "observed_live" and not p["expected_consequential"]]
        false_positives = 0
        for pattern in noise:
            change = changes.classify(previous=reading(pattern, "previous"),
                                      current=reading(pattern, "current"),
                                      surface_type=pattern["surface_type"])
            if change and change["consequential"]:
                false_positives += 1
        self.assertEqual(false_positives, 0)
        self.assertGreater(len(noise), 0)

    def test_no_consequential_pattern_is_suppressed(self):
        consequential = [p for p in self.patterns if p.get("expected_consequential")]
        missed = []
        for pattern in consequential:
            change = changes.classify(previous=reading(pattern, "previous"),
                                      current=reading(pattern, "current"),
                                      surface_type=pattern["surface_type"])
            if not change or not change["consequential"]:
                missed.append(pattern["name"])
        self.assertEqual(missed, [])

    def test_fixture_labels_its_provenance(self):
        provenance = {p["provenance"] for p in self.patterns}
        self.assertIn("observed_live", provenance)
        self.assertIn("controlled", provenance)
        for pattern in self.patterns:
            if pattern["provenance"] == "controlled":
                self.assertNotIn("live:", pattern["name"])


if __name__ == "__main__":
    unittest.main()


class PropositionValueTransitionTests(unittest.TestCase):
    """A changed value must appear as one transition, not as two unlinked halves."""

    def proposition(self, predicate, obj):
        return {"predicate": predicate, "object": obj}

    def test_a_refund_window_that_moves_is_one_transition_with_both_values(self):
        deltas = changes.compare_propositions(
            [self.proposition("refund_window", {"available": True, "days": 30})],
            [self.proposition("refund_window", {"available": True, "days": 14})])
        self.assertEqual(len(deltas), 1)
        delta = deltas[0]
        self.assertEqual(delta["state"], "changed")
        self.assertEqual(delta["before"]["days"], 30)
        self.assertEqual(delta["after"]["days"], 14)
        self.assertTrue(delta["material"])
        self.assertEqual(delta["change_class"], "refund")

    def test_the_transition_does_not_claim_when_the_change_took_effect(self):
        deltas = changes.compare_propositions(
            [self.proposition("refund_window", {"available": True, "days": 30})],
            [self.proposition("refund_window", {"available": True, "days": 14})])
        note = deltas[0]["note"].lower()
        self.assertIn("not established", note)
        self.assertNotIn("changed on", note)
        self.assertNotIn("effective", note)

    def test_a_withdrawal_with_no_replacement_is_still_one_removal(self):
        deltas = changes.compare_propositions(
            [self.proposition("refund_window", {"available": True, "days": 30})], [])
        self.assertEqual(len(deltas), 1)
        self.assertEqual(deltas[0]["state"], "removed")
        self.assertEqual(deltas[0]["before"]["days"], 30)
        self.assertIsNone(deltas[0]["after"])
        self.assertTrue(deltas[0]["material"])

    def test_an_unchanged_value_produces_nothing(self):
        item = self.proposition("refund_window", {"available": True, "days": 30})
        self.assertEqual(changes.compare_propositions([item], [item]), [])

    def test_two_values_on_one_side_are_not_paired_into_an_invented_transition(self):
        # A page that states two refund windows has established neither of them.
        deltas = changes.compare_propositions(
            [self.proposition("refund_window", {"available": True, "days": 30}),
             self.proposition("refund_window", {"available": True, "days": 45})],
            [self.proposition("refund_window", {"available": True, "days": 14})])
        self.assertEqual(sorted(d["state"] for d in deltas), ["added", "removed", "removed"])
        self.assertFalse(any(d["state"] == "changed" for d in deltas))

    def test_a_multi_valued_predicate_is_not_paired_because_tiers_coexist(self):
        # Two pricing tiers are not one condition changing; they are both true.
        deltas = changes.compare_propositions(
            [self.proposition("price", {"plan": "pro", "amount": 20, "period": "month"})],
            [self.proposition("price", {"plan": "pro", "amount": 25, "period": "month"})])
        self.assertTrue(all(d["state"] != "changed" for d in deltas))
        self.assertEqual(sorted(d["state"] for d in deltas), ["added", "removed"])

    def test_the_added_half_of_an_unpaired_change_still_carries_its_value(self):
        deltas = changes.compare_propositions(
            [], [self.proposition("mcp_capability",
                                  {"protocol": "mcp", "component": "server"})])
        self.assertEqual(deltas[0]["state"], "added")
        self.assertIsNone(deltas[0]["before"])
        self.assertEqual(deltas[0]["after"]["component"], "server")
        self.assertFalse(deltas[0]["material"])

    def test_a_paired_transition_survives_the_consequence_annotator(self):
        from estcheck import consequence
        row = {"id": "c1", "domain": "one.example", "surface_type": "terms",
               "change_class": "refund", "consequential": True, "uncertain": False,
               "detail": {"deltas": [], "proposition_deltas": changes.compare_propositions(
                   [self.proposition("refund_window", {"available": True, "days": 30})],
                   [self.proposition("refund_window", {"available": True, "days": 14})])}}
        annotated = consequence.annotate([row])[0]
        self.assertEqual(annotated["verdict"], "settled_change")
        self.assertIn("refund_conditions", annotated["consequences"])


class SpecificityIsNotATransitionTests(unittest.TestCase):
    def proposition(self, obj):
        return {"predicate": "refund_window", "object": obj}

    def test_stating_a_period_where_none_was_stated_is_not_a_value_change(self):
        deltas = changes.compare_propositions(
            [self.proposition({"available": True, "days": None})],
            [self.proposition({"available": True, "days": 30})])
        self.assertFalse(any(d["state"] == "changed" for d in deltas))
        self.assertFalse(any(d["material"] for d in deltas))
        self.assertEqual(sorted(d["state"] for d in deltas), ["added", "removed"])

    def test_dropping_a_period_entirely_is_reported_as_a_withdrawal(self):
        deltas = changes.compare_propositions(
            [self.proposition({"available": True, "days": 30})],
            [self.proposition({"available": True, "days": None})])
        self.assertFalse(any(d["state"] == "changed" for d in deltas))
        removed = [d for d in deltas if d["state"] == "removed"]
        self.assertEqual(removed[0]["before"]["days"], 30)
