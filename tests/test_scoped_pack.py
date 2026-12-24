import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "ops"))
sys.path.insert(0, str(ROOT / "packaging"))

import build_evidence_pack as pack  # noqa: E402
from estcheck import observation  # noqa: E402

PRICE = ("<h2>Pricing</h2><table><tr><th>Plan</th><th>Price</th></tr>"
         "<tr><td>Growth</td><td>$99</td></tr></table>")
REFUND = "<h2>Refunds</h2><ul><li>Refunds within 14 days.</li></ul>"


def proposition(identifier, domain, predicate, observation_id, withheld=False):
    return {"id": identifier, "domain": domain, "predicate": predicate,
            "object": {"amount": 99}, "observation_id": observation_id,
            "excerpt_withheld": withheld, "temporal": {"observed_at": "2026-12-13T10:00:00Z"},
            "evidence_refs": [{"surface_type": "pricing", "span": "" if withheld else "quoted"}]}


def row(identifier, domain, distribution, observed_at="2026-12-13T10:00:00Z"):
    return {"observation_id": identifier, "domain": domain, "surface": "surface:pricing",
            "observed_at": observed_at, "distribution": distribution,
            "access_class": observation.ACCESS_PUBLIC, "license_class": None,
            "body_chars": 100, "fragment_chars": 0}


class ScopeSelectionTests(unittest.TestCase):
    def setUp(self):
        self.propositions = [
            proposition("p1", "one.example", "price", "o1"),
            proposition("p2", "one.example", "price", "o1"),
            proposition("p3", "one.example", "refund", "o2"),
            proposition("p4", "two.example", "price", "o3"),
        ]
        self.observations = [
            row("o1", "one.example", pack.DISTRIBUTION_EXCERPT),
            row("o2", "one.example", pack.DISTRIBUTION_EXCERPT),
            row("o3", "two.example", pack.DISTRIBUTION_EXCERPT),
        ]

    def apply(self, **scope):
        return pack.apply_scope(self.propositions, self.observations, scope)

    def test_a_domain_scope_excludes_other_counterparties(self):
        included, observations, result = self.apply(domain="one.example")
        self.assertEqual({prop["domain"] for prop in included}, {"one.example"})
        self.assertEqual(result["block"]["query"], {"domain": "one.example"})
        self.assertEqual({r["domain"] for r in observations}, {"one.example"})

    def test_a_predicate_scope_excludes_other_condition_families(self):
        included, _, _ = self.apply(domain="one.example", predicate="price")
        self.assertEqual({prop["predicate"] for prop in included}, {"price"})
        self.assertEqual(len(included), 2)

    def test_a_period_scope_excludes_observations_outside_it(self):
        observations = self.observations + [
            row("o4", "one.example", pack.DISTRIBUTION_EXCERPT, "2026-12-13T23:00:00Z")]
        propositions = self.propositions + [
            proposition("p5", "one.example", "price", "o4")]
        included, _, result = pack.apply_scope(
            propositions, observations, {"domain": "one.example", "until": "2026-12-13T12:00:00Z"})
        self.assertNotIn("o4", {prop["observation_id"] for prop in included})
        self.assertEqual(result["block"]["observations_in_scope"], 2)

    def test_no_scope_returns_the_corpus_unchanged(self):
        included, observations, result = pack.apply_scope(
            self.propositions, self.observations, {"domain": None, "predicate": ""})
        self.assertEqual(included, self.propositions)
        self.assertEqual(observations, self.observations)
        self.assertIsNone(result)

    def test_candidates_are_accounted_for_by_propositions(self):
        _, _, result = self.apply(domain="one.example", predicate="price")
        block = result["block"]
        self.assertEqual(block["included"] + block["propositions_omitted"], block["candidates"])

    def test_a_restricted_observation_in_scope_is_listed_not_silently_dropped(self):
        observations = self.observations + [
            row("o9", "quiet.example", pack.DISTRIBUTION_WITHHELD)]
        included, _, result = pack.apply_scope(self.propositions, observations,
                                               {"domain": "quiet.example"})
        self.assertEqual(included, [])
        self.assertEqual(result["block"]["candidates"], 0)
        self.assertEqual(result["block"]["observations_in_scope"], 1)
        self.assertEqual(result["block"]["observations_restricted"], 1)
        listed = [item for item in result["omitted"] if item["kind"] == "observation"]
        self.assertEqual([item["observation_id"] for item in listed], ["o9"])
        self.assertEqual(listed[0]["reason"], "not_distributable")

    def test_the_selection_digest_covers_omitted_candidates_too(self):
        _, _, result = self.apply(domain="one.example")
        with_omission = [dict(prop) for prop in self.propositions]
        with_omission[0]["excerpt_withheld"] = True
        _, _, omitted_run = pack.apply_scope(with_omission, self.observations,
                                             {"domain": "one.example"})
        self.assertNotEqual(result["block"]["selection_digest"],
                            omitted_run["block"]["selection_digest"])

    def test_a_scope_states_what_it_does_not_establish(self):
        _, _, result = self.apply(domain="one.example")
        limits = " ".join(result["block"]["does_not_establish"]).lower()
        self.assertIn("contradicting evidence outside this corpus", limits)
        self.assertIn("corpus itself is complete", limits)


class ScopeVerifierTests(unittest.TestCase):
    def report_checks(self, scope, shipped, omitted_document):
        import verify_standalone as V
        import tempfile
        root = Path(tempfile.mkdtemp())
        (root / "omitted.json").write_text(json.dumps(omitted_document))
        manifest = {"scope": scope}
        evidence = {"scope": scope,
                    "propositions": [{"observation_id": identifier} for identifier in shipped]}
        report = V.Report()
        V.check_scope(root, manifest, evidence, report)
        return {check["check"]: check for check in report.as_dict()["checks"]}

    def scope(self, **overrides):
        block = {"query": {"domain": "one.example"}, "candidates": 2, "included": 2,
                 "propositions_omitted": 0, "omitted": 0,
                 "observations_in_scope": 2, "observations_included": 2,
                 "observations_restricted": 0,
                 "selection_digest": "abc", "does_not_establish": ["something"]}
        block.update(overrides)
        return block

    def omitted(self, digest="abc", rows=()):
        return {"selection_digest": digest, "omitted": list(rows)}

    def test_a_consistent_scope_passes(self):
        checks = self.report_checks(self.scope(), ["o1", "o2"], self.omitted())
        self.assertTrue(all(check["ok"] for check in checks.values()),
                        [name for name, check in checks.items() if not check["ok"]])

    def test_an_inflated_included_count_is_caught(self):
        checks = self.report_checks(self.scope(included=3, candidates=3), ["o1", "o2"],
                                    self.omitted())
        self.assertFalse(checks["scope matches the rows actually shipped"]["ok"])

    def test_dropping_a_candidate_without_declaring_it_is_caught(self):
        checks = self.report_checks(self.scope(candidates=3), ["o1", "o2"], self.omitted())
        self.assertFalse(checks["scope accounts for every candidate"]["ok"])

    def test_an_understated_restricted_count_is_caught(self):
        checks = self.report_checks(self.scope(observations_in_scope=3,
                                               observations_included=2,
                                               observations_restricted=0),
                                    ["o1", "o2"], self.omitted())
        self.assertFalse(checks["scope accounts for every observation it holds"]["ok"])

    def test_a_swapped_selection_digest_is_caught(self):
        checks = self.report_checks(self.scope(), ["o1", "o2"], self.omitted(digest="different"))
        self.assertFalse(checks["omitted list carries the declared selection digest"]["ok"])

    def test_shipping_a_record_it_calls_omitted_is_caught(self):
        checks = self.report_checks(self.scope(candidates=3, included=2, propositions_omitted=1),
                                    ["o1", "o2"],
                                    self.omitted(rows=[{"observation_id": "o1"}]))
        self.assertFalse(checks["no omitted observation is also shipped"]["ok"])

    def test_a_scope_that_claims_no_limits_is_caught(self):
        checks = self.report_checks(self.scope(does_not_establish=[]), ["o1", "o2"],
                                    self.omitted())
        self.assertFalse(checks["the pack states what a scope does not prove"]["ok"])

    def test_an_unscoped_pack_is_not_checked_at_all(self):
        checks = self.report_checks(None, ["o1"], {"omitted": []})
        self.assertEqual(checks, {})


if __name__ == "__main__":
    unittest.main()
