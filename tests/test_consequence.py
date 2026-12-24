import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from estcheck import consequence  # noqa: E402


def change(identifier, *, deltas=None, proposition_deltas=None, domain="one.example",
           surface="pricing"):
    return {"id": identifier, "domain": domain, "surface_type": surface,
            "change_class": "terms",
            "detail": {"deltas": deltas or [], "proposition_deltas": proposition_deltas or []}}


def delta(before, after, *, assertion_type="capability_declaration", discriminator="sdk",
          material=True, change_class="capability"):
    return {"assertion_type": assertion_type, "discriminator": discriminator,
            "before": before, "after": after, "material": material,
            "change_class": change_class, "direction": "changed"}


class ConsequenceMappingTests(unittest.TestCase):
    def test_price_labels_map_to_pricing(self):
        self.assertEqual(consequence.consequence_of("price"), consequence.CONSEQUENCE_PRICING)
        self.assertEqual(consequence.consequence_of("pricing"), consequence.CONSEQUENCE_PRICING)

    def test_refund_labels_map_to_refund_conditions(self):
        self.assertEqual(consequence.consequence_of("refund"),
                         consequence.CONSEQUENCE_REFUND)

    def test_licence_and_registration_labels_map_to_identity(self):
        self.assertEqual(consequence.consequence_of("license_claim"),
                         consequence.CONSEQUENCE_IDENTITY)
        self.assertEqual(consequence.consequence_of("commercial_registration"),
                         consequence.CONSEQUENCE_IDENTITY)

    def test_the_first_recognised_label_wins(self):
        self.assertEqual(consequence.consequence_of("capability", "price"),
                         consequence.CONSEQUENCE_CAPABILITY)

    def test_an_unrecognised_label_is_admitted_rather_than_guessed(self):
        self.assertEqual(consequence.consequence_of("mood_colour"), consequence.CONSEQUENCE_UNCERTAIN)
        self.assertEqual(consequence.consequence_of(), consequence.CONSEQUENCE_UNCERTAIN)

    def test_an_empty_label_falls_through_to_the_next(self):
        self.assertEqual(consequence.consequence_of("", "refund"), consequence.CONSEQUENCE_REFUND)


class VerdictTests(unittest.TestCase):
    def test_a_settled_change_is_material_and_never_returns(self):
        rows = [change("c1", deltas=[delta(None, {"capability": "sdk"})])]
        self.assertEqual(consequence.annotate(rows)[0]["verdict"], "settled_change")

    def test_an_assertion_that_returns_to_a_previous_state_is_oscillating(self):
        rows = [
            change("c1", deltas=[delta({"authority": "FinCen"}, {"authority": "Belgium"})]),
            change("c2", deltas=[delta({"authority": "Belgium"}, {"authority": "FinCen"})]),
        ]
        verdicts = [row["verdict"] for row in consequence.annotate(rows)]
        self.assertEqual(verdicts, ["oscillating_assertion", "oscillating_assertion"])

    def test_an_appearance_then_removal_without_return_is_not_called_oscillating(self):
        rows = [
            change("c1", deltas=[delta(None, {"capability": "sdk"})]),
            change("c2", deltas=[delta({"capability": "sdk"}, None)]),
        ]
        verdicts = [row["verdict"] for row in consequence.annotate(rows)]
        self.assertNotIn("oscillating_assertion", verdicts)

    def test_a_change_with_nothing_material_is_unconfirmed(self):
        rows = [change("c1", deltas=[delta(None, {"capability": "sdk"}, material=False)])]
        self.assertEqual(consequence.annotate(rows)[0]["verdict"], "unconfirmed_change")

    def test_oscillation_is_decided_per_assertion_not_per_surface(self):
        rows = [
            change("c1", deltas=[delta({"authority": "A"}, {"authority": "B"},
                                       assertion_type="license_claim", discriminator=None)]),
            change("c2", deltas=[delta({"authority": "B"}, {"authority": "A"},
                                       assertion_type="license_claim", discriminator=None)]),
            change("c3", deltas=[delta(None, {"capability": "sdk"},
                                       assertion_type="capability_declaration",
                                       discriminator="sdk")]),
        ]
        verdicts = {row["change_id"]: row["verdict"] for row in consequence.annotate(rows)}
        self.assertEqual(verdicts["c3"], "settled_change")

    def test_each_verdict_explains_itself(self):
        for verdict_rows in ([change("c1", deltas=[delta(None, {"capability": "x"})])],
                             [change("c1", deltas=[delta(None, {"capability": "x"}, material=False)])]):
            note = consequence.annotate(verdict_rows)[0]["note"]
            self.assertIsInstance(note, str)
            self.assertGreater(len(note), 30)

    def test_proposition_deltas_contribute_consequences_too(self):
        rows = [change("c1", proposition_deltas=[
            {"change_class": "refund", "predicate": "refund_window", "material": True,
             "direction": "changed", "object": {"days": 30}}])]
        annotated = consequence.annotate(rows)[0]
        self.assertEqual(annotated["consequences"], [consequence.CONSEQUENCE_REFUND])
        self.assertEqual(annotated["verdict"], "settled_change")

    def test_annotation_does_not_mutate_the_stored_change(self):
        rows = [change("c1", deltas=[delta(None, {"capability": "sdk"})])]
        original = repr(rows[0])
        consequence.annotate(rows)
        self.assertEqual(repr(rows[0]), original)
        self.assertNotIn("verdict", rows[0])

    def test_a_change_with_several_consequences_lists_them_in_a_stable_order(self):
        rows = [change("c1", deltas=[
            delta(None, {"capability": "sdk"}, assertion_type="capability_declaration"),
            delta(None, {"amount": 9}, assertion_type="price", change_class="price")])]
        consequences = consequence.annotate(rows)[0]["consequences"]
        self.assertEqual(consequences,
                         [consequence.CONSEQUENCE_PRICING, consequence.CONSEQUENCE_CAPABILITY])


if __name__ == "__main__":
    unittest.main()
