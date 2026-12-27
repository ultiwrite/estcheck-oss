"""The agent-facing surface must answer the questions an agent actually asks.

Each tool has to make it possible to tell what was established, what was not, how
fresh the evidence is, whether a conclusion is disputed, and whether anything here
authorises a transaction. The tests below call the payload builders directly, so
they describe the answers rather than the transport. They also require the tool
surface to be identical whatever MCP package is installed: an agent that can
verify a commitment on one install and not on another is reading two products.
"""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from estcheck import config, mcp_server
from estcheck.ledger import Ledger

PAGE = ("<p>Refunds within 30 days of purchase.</p>"
        "<p>This website is operated by Example Commerce LLC.</p>"
        "<p>Starting at $19 per month.</p>")


class MCPSurfaceTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(config, "DEFAULT_HOME", self.home))
        self.ledger = Ledger()
        self.addCleanup(self.ledger.close)

    def record(self, content=PAGE, at="2026-12-13T00:00:00Z"):
        from estcheck import assertions, observation, temporal
        extracted = assertions.extract_assertions(content)
        block = temporal.from_page(content, at)
        row = self.ledger.append_observation(
            "shop.example", "surface:terms",
            {"surface_type": "terms", "url": "https://shop.example/terms", "status": 200,
             "content_digest": observation.raw_digest(content), "temporal": block,
             "assertion_count": len(extracted)},
            evidence_quality="web", fetch_method="https", http_status=200, observed_at=at)
        self.ledger.store_content(row["id"], observation.content_record(content, assertions=extracted))
        self.ledger.store_assertions(row["id"], "shop.example", extracted, block)
        return row

    def test_every_tool_is_registered_whatever_the_mcp_package(self):
        server = mcp_server.build_server()
        names = {tool.name for tool in asyncio.run(server.list_tools())}
        self.assertEqual(names, {
            "estcheck_counterparty", "estcheck_history", "estcheck_changes",
            "estcheck_evidence_bundle", "estcheck_outcomes", "estcheck_commitments",
            "estcheck_attestation", "estcheck_attestations", "estcheck_profiles",
            "estcheck_assess", "estcheck_policy", "estcheck_monitors",
            "estcheck_propositions", "estcheck_product", "estcheck_comparison",
            "estcheck_edx_validate", "estcheck_edx_migrate",
            "estcheck_edx_assess", "estcheck_ancestry_resolve",
            "estcheck_praxis_assess", "estcheck_recommend_next_evidence",
            "estcheck_nn_gls_assess", "estcheck_trace_indirect_retraction",
            "estcheck_reconstruct_meta_analysis", "estcheck_claim_lineage_classify",
            "estcheck_temporal_observatory_diff",
            "estcheck_epistasis_evaluate", "estcheck_epistasis_forest_svg",
            "estcheck_ananke_assess", "estcheck_ananke_resolve_identities"})

    def test_a_tool_call_returns_structured_evidence_not_prose(self):
        self.record()
        server = mcp_server.build_server()
        result = asyncio.run(server.call_tool("estcheck_history", {"domain": "shop.example"}))
        body = json.loads(result.content[0].text)
        self.assertIn("coverage", body)
        self.assertIn("surfaces_never_observed", body["coverage"])
        self.assertIn("limitations", body)
        self.assertIsInstance(body["observations"], list)

    def test_assessment_never_authorises_and_says_what_it_did_not_establish(self):
        self.record()
        body = mcp_server.assess_payload("shop.example", "vendor_onboarding")
        self.assertIs(body["action_authorised"], False)
        self.assertIn("not_established_by_this_profile", body)
        self.assertIn("limitations", body)

    def test_policy_evaluation_reports_both_spellings_of_the_same_refusal(self):
        self.record()
        document = json.dumps({"policy_version": "estcheck-policy-1", "name": "t",
                               "requirements": [{"type": "no_material_contradiction"}]})
        body = mcp_server.policy_payload("shop.example", document)
        self.assertIs(body["action_authorized"], False)
        self.assertIs(body["action_authorised"], False)
        self.assertIn("decision_authority", body)

    def test_a_commitment_that_was_never_published_is_not_reported_as_verified(self):
        result = mcp_server.commitments_payload("no-such-commitment")
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "unknown_commitment")

    def test_an_unknown_attestation_is_reported_absent_rather_than_valid(self):
        result = mcp_server.attestation_payload("no-such-attestation")
        self.assertFalse(result["found"])
        self.assertIn("reason", result)

    def test_an_unknown_attestation_list_is_empty_and_carries_no_claim(self):
        body = mcp_server.attestations_payload("shop.example")
        self.assertEqual(body["count"], 0)
        self.assertEqual(body["attestations"], [])

    def test_changes_report_unresolved_rather_than_harmless(self):
        from estcheck import changes
        previous = {"status": 200, "raw_digest": "a", "normalized_digest": "b", "assertions": []}
        current = {"status": 200, "raw_digest": "c", "normalized_digest": "d", "assertions": []}
        change = changes.classify(previous=previous, current=current, surface_type="pricing")
        self.assertEqual(change["change_class"], "uncertain")
        self.assertIs(change["consequential"], False)
        self.assertTrue(change["uncertain"])

    def test_monitors_report_delivery_separately_from_detection(self):
        body = mcp_server.monitor_events_payload()
        self.assertIn("monitors", body)
        self.assertIn("events", body)
        self.assertIs(body["action_authorised"], False)
        self.assertIn("not implied", body["note"])


if __name__ == "__main__":
    unittest.main()
