import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from estcheck import assertions, attestation, config, delegation, policy, temporal
from estcheck.ledger import Ledger

PAGE = """<html><body>
<p>This website is operated by Example Commerce LLC.</p>
<p>Refunds within 30 days of purchase.</p>
<p>Our API is available for integration.</p>
</body></html>"""


def document(*requirements, name="test-policy"):
    return {"policy_version": policy.POLICY_VERSION, "name": name,
            "requirements": list(requirements)}


class PolicyTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ["ESTCHECK_HOME"] = self.tmp.name
        config.DEFAULT_HOME = Path(self.tmp.name)
        self.ledger = Ledger(db_path=Path(self.tmp.name) / "ledger.db")
        self.addCleanup(self.ledger.close)

    def observe(self, domain="example.com", html=PAGE, observed_at=None, rdap=True):
        now = observed_at or config.utcnow()
        if rdap:
            self.ledger.append_observation(
                domain, "rdap",
                {"domain": domain, "events": {"registration": "2019-01-01T00:00:00Z"},
                 "registrar": "Example Registrar"},
                "registry", fetch_method="direct", http_status=200, observed_at=now)
        extracted = assertions.extract_assertions(html)
        block = temporal.from_page(html, now)
        record = self.ledger.append_observation(
            domain, "surface:terms",
            {"surface_type": "terms", "status": 200, "temporal": block},
            "web", fetch_method="https", http_status=200, observed_at=now)
        self.ledger.store_content(record["id"],
                                  __import__("estcheck.observation", fromlist=["x"])
                                  .content_record(html, assertions=extracted))
        self.ledger.store_assertions(record["id"], domain, extracted, block)
        return record


class TestPolicyValidation(PolicyTestCase):
    def test_invalid_policies_are_rejected(self):
        with self.assertRaises(ValueError):
            policy.validate_policy({"requirements": []})
        with self.assertRaises(ValueError):
            policy.validate_policy(document({"type": "vibes"}))
        with self.assertRaises(ValueError):
            policy.validate_policy(document({"type": "evidence_freshness"}))
        with self.assertRaises(ValueError):
            policy.validate_policy(document({"type": "capability_observed"}))

    def test_unknown_requirement_type_is_rejected(self):
        with self.assertRaises(ValueError):
            policy.evaluate(self.ledger, "example.com", document({"type": "guarantee_trust"}))


class TestPolicyEvaluation(PolicyTestCase):
    def test_identity_claim_satisfies_identity_requirement(self):
        self.observe()
        result = policy.evaluate(self.ledger, "example.com",
                                 document({"type": "identity_supported"}))
        self.assertEqual(result["outcome"], policy.OUTCOME_SATISFIED)
        self.assertIn("claim, not corroboration",
                      result["satisfied"][0]["limitation"])

    def test_registration_observation_satisfies_requirement(self):
        self.observe()
        result = policy.evaluate(self.ledger, "example.com",
                                 document({"type": "registration_observed"}))
        self.assertEqual(result["outcome"], policy.OUTCOME_SATISFIED)

    def test_missing_registration_is_unknown_not_violation(self):
        self.observe(rdap=False)
        result = policy.evaluate(self.ledger, "example.com",
                                 document({"type": "registration_observed"}))
        self.assertEqual(result["outcome"], policy.OUTCOME_VERIFY)
        self.assertEqual(result["unknown"][0]["requirement"]["type"],
                         "registration_observed")

    def test_stale_evidence_is_expired(self):
        self.observe(observed_at="2025-01-01T00:00:00Z")
        result = policy.evaluate(
            self.ledger, "example.com",
            document({"type": "evidence_freshness", "max_age_days": 30,
                      "sources": ["rdap"]}),
            at="2026-12-12T00:00:00Z")
        self.assertEqual(result["outcome"], policy.OUTCOME_EXPIRED)
        self.assertTrue(result["expired"])

    def test_declared_capability_satisfies_requirement(self):
        self.observe()
        result = policy.evaluate(self.ledger, "example.com",
                                 document({"type": "capability_observed",
                                           "capability": "api"}))
        self.assertEqual(result["outcome"], policy.OUTCOME_SATISFIED)
        self.assertIn("not a tested capability",
                      result["satisfied"][0]["limitation"])

    def test_absent_capability_is_unknown(self):
        self.observe()
        result = policy.evaluate(self.ledger, "example.com",
                                 document({"type": "capability_observed",
                                           "capability": "sandbox"}))
        self.assertEqual(result["outcome"], policy.OUTCOME_VERIFY)

    def test_attestation_requirement_satisfied_then_expired(self):
        record = self.observe()
        att = attestation.issue(
            self.ledger, issuer="example.com", subject="example.com",
            assertion_type=attestation.TYPE_AFFILIATION,
            scope={"affiliation": "partner"}, evidence_refs=[record["id"]],
            issued_at="2026-01-01T00:00:00Z", expires_at="2026-06-01T00:00:00Z")
        current = policy.evaluate(
            self.ledger, "example.com",
            document({"type": "attestation_valid", "assertion_type": "affiliation"}),
            at="2026-03-01T00:00:00Z")
        self.assertEqual(current["outcome"], policy.OUTCOME_SATISFIED)
        expired = policy.evaluate(
            self.ledger, "example.com",
            document({"type": "attestation_valid", "assertion_type": "affiliation"}),
            at="2026-12-12T00:00:00Z")
        self.assertEqual(expired["outcome"], policy.OUTCOME_EXPIRED)

    def test_delegation_requirement(self):
        record = self.observe()
        delegation.issue_delegation(
            self.ledger, principal="Acme Corp", agent="agent:7",
            actions=["purchase"], max_amount=500,
            expires_at="2027-01-01T00:00:00Z", evidence_refs=[record["id"]])
        result = policy.evaluate(
            self.ledger, "example.com",
            document({"type": "delegation_valid", "agent": "agent:7",
                      "action": "purchase", "max_amount": 100}))
        self.assertEqual(result["outcome"], policy.OUTCOME_SATISFIED)

    def test_material_contradiction_dominates(self):
        contradictory = PAGE.replace("</body>", "<p>Founded in 2031.</p></body>")
        self.observe(html=contradictory)
        result = policy.evaluate(self.ledger, "example.com",
                                 document({"type": "no_material_contradiction"}))
        self.assertEqual(result["outcome"], policy.OUTCOME_CONTRADICTION)
        self.assertTrue(result["contradictions"])

    def test_policy_never_authorizes_the_action(self):
        self.observe()
        result = policy.evaluate(self.ledger, "example.com",
                                 document({"type": "identity_supported"}))
        self.assertFalse(result["action_authorized"])
        self.assertIn("does not", result["decision_authority"].lower())
        self.assertTrue(result["limitations"])

    def test_mixed_satisfied_and_unknown_is_partial(self):
        self.observe()
        result = policy.evaluate(
            self.ledger, "example.com",
            document({"type": "identity_supported"},
                     {"type": "capability_observed", "capability": "graphql"}))
        self.assertEqual(result["outcome"], policy.OUTCOME_PARTIAL)
        self.assertTrue(result["additional_verification"])


if __name__ == "__main__":
    unittest.main()
