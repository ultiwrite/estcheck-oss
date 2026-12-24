import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from estcheck import assertions, attestation, config, delegation, observation, policy, primitives, temporal
from estcheck.ledger import Ledger

PAGE = """<html><body>
<p>This website is operated by Example Commerce LLC.</p>
<p>Refunds within 30 days of purchase.</p>
<p>Our API is available.</p>
</body></html>"""


class PrimitivesTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ["ESTCHECK_HOME"] = self.tmp.name
        config.DEFAULT_HOME = Path(self.tmp.name)
        self.ledger = Ledger(db_path=Path(self.tmp.name) / "ledger.db")
        self.addCleanup(self.ledger.close)
        self.ledger.append_observation(
            "example.com", "rdap",
            {"domain": "example.com", "events": {"registration": "2019-01-01T00:00:00Z"}},
            "registry", fetch_method="direct", http_status=200)
        extracted = assertions.extract_assertions(PAGE)
        block = temporal.from_page(PAGE, config.utcnow())
        record = self.ledger.append_observation(
            "example.com", "surface:terms", {"surface_type": "terms", "status": 200},
            "web", fetch_method="https", http_status=200)
        self.ledger.store_content(record["id"],
                                  observation.content_record(PAGE, assertions=extracted))
        self.ledger.store_assertions(record["id"], "example.com", extracted, block)
        self.record = record


class TestCatalogue(PrimitivesTestCase):
    def test_every_primitive_declares_a_contract(self):
        for name, contract in primitives.CATALOGUE.items():
            self.assertIn("inputs", contract, name)
            self.assertIn("outputs", contract, name)
            self.assertIn("authorization", contract, name)
            self.assertTrue(contract["limitations"], name)

    def test_unknown_primitive_returns_structured_error(self):
        result = primitives.run("trust_everything", self.ledger)
        self.assertFalse(result["ok"])
        self.assertEqual(result["errors"][0]["code"], "unknown_primitive")
        self.assertEqual(result["primitive_version"], primitives.PRIMITIVE_VERSION)

    def test_missing_input_returns_structured_error(self):
        result = primitives.run("current_evidence", self.ledger)
        self.assertFalse(result["ok"])
        self.assertEqual(result["errors"][0]["code"], "invalid_input")


class TestPrimitiveBehaviour(PrimitivesTestCase):
    def test_resolve_identity(self):
        result = primitives.run("resolve_identity", self.ledger, domain="example.com")
        self.assertTrue(result["ok"])
        types = {e["entity_type"] for e in result["result"]["entities"]}
        self.assertIn("domain", types)
        self.assertIn("legal_operator", types)

    def test_current_evidence_carries_outcome_and_times(self):
        result = primitives.run("current_evidence", self.ledger, domain="example.com")
        self.assertTrue(result["ok"])
        source = result["result"]["sources"]["rdap"]
        self.assertEqual(source["outcome"], "substantive")
        self.assertIn("observed_at", source)
        self.assertIn("clocks", result["temporal_semantics"])

    def test_historical_evidence_respects_bounds(self):
        result = primitives.run("historical_evidence", self.ledger, domain="example.com",
                                since="2000-01-01T00:00:00Z",
                                until="2000-12-31T00:00:00Z")
        self.assertFalse(result["ok"])
        self.assertEqual(result["result"]["observations"], [])

    def test_verify_evidence_integrity_authenticates_signed_records(self):
        result = primitives.run("verify_evidence_integrity", self.ledger,
                                domain="example.com")
        self.assertTrue(result["ok"])
        self.assertTrue(result["result"]["fully_authenticated"])

    def test_verify_source_provenance_marks_self_reported(self):
        result = primitives.run("verify_source_provenance", self.ledger,
                                domain="example.com")
        classes = {s["source"]: s["origin_class"] for s in result["result"]["sources"]}
        self.assertEqual(classes["rdap"], "primary_authoritative")

    def test_evaluate_freshness(self):
        result = primitives.run("evaluate_freshness", self.ledger, domain="example.com",
                                max_age_days=30)
        self.assertTrue(result["ok"])
        self.assertIn(result["result"]["status"], ("current", "stale", "unknown"))

    def test_identify_changes_is_empty_before_any_change(self):
        result = primitives.run("identify_changes", self.ledger, domain="example.com")
        self.assertTrue(result["ok"])
        self.assertEqual(result["result"]["count"], 0)

    def test_evaluate_source_independence_counts_origins(self):
        result = primitives.run("evaluate_source_independence", self.ledger,
                                domain="example.com")
        self.assertTrue(result["ok"])
        self.assertGreaterEqual(result["result"]["independent_groups"], 1)
        self.assertIn("never corroborate", result["result"]["note"])

    def test_identify_contradictions_reports_verdict(self):
        result = primitives.run("identify_contradictions", self.ledger,
                                domain="example.com")
        self.assertTrue(result["ok"])
        self.assertIn("verdict", result["result"])

    def test_verify_attestation_primitive(self):
        att = attestation.issue(
            self.ledger, issuer="example.com", subject="example.com",
            assertion_type=attestation.TYPE_SERVICE_CAPABILITY,
            scope={"capability": "api"}, evidence_refs=[self.record["id"]])
        result = primitives.run("verify_attestation", self.ledger,
                                attestation_id=att["id"])
        self.assertTrue(result["ok"])
        self.assertTrue(result["result"]["verification"]["signature_valid"])

    def test_verify_attestation_reports_missing_as_error(self):
        result = primitives.run("verify_attestation", self.ledger,
                                attestation_id="does-not-exist")
        self.assertFalse(result["ok"])
        self.assertEqual(result["errors"][0]["code"], "not_found")

    def test_evaluate_policy_primitive(self):
        doc = {"policy_version": policy.POLICY_VERSION,
               "requirements": [{"type": "identity_supported"}]}
        result = primitives.run("evaluate_policy", self.ledger, domain="example.com",
                                policy=doc)
        self.assertTrue(result["result"]["action_authorized"] is False)
        self.assertIn(result["result"]["outcome"], ("requirements_satisfied",
                                                   "requirements_partially_satisfied",
                                                   "additional_verification_required"))

    def test_verify_delegation_primitive(self):
        delegation.issue_delegation(
            self.ledger, principal="Acme Corp", agent="agent:9", actions=["purchase"],
            max_amount=100, expires_at="2027-01-01T00:00:00Z",
            evidence_refs=[self.record["id"]])
        result = primitives.run("verify_delegation", self.ledger, agent="agent:9",
                                action="purchase", amount=10)
        self.assertTrue(result["ok"])
        self.assertEqual(result["result"]["authority"]["authority"], "established")


if __name__ == "__main__":
    unittest.main()
