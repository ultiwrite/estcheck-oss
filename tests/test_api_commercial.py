import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(Path(__file__).parent.parent))

from estcheck import assertions, attestation, config, observation, policy, sources, temporal
from estcheck.api import App, make_handler

PAGE = """<html><body>
<p>This website is operated by Example Commerce LLC.</p>
<p>Refunds within 30 days of purchase.</p>
<p>Our API is available.</p>
</body></html>"""


class CommercialApiTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        os.environ["ESTCHECK_HOME"] = cls.tmp.name
        config.DEFAULT_HOME = Path(cls.tmp.name)
        cls.app = App()
        cls.ledger = cls.app.ledger
        cls.ledger.add_api_key("eck_test_key", "test", rate_limit_per_minute=600)
        cls.ledger.append_observation(
            "example.com", "rdap",
            {"domain": "example.com", "events": {"registration": "2019-01-01T00:00:00Z"}},
            "registry", fetch_method="direct", http_status=200)
        extracted = assertions.extract_assertions(PAGE)
        block = temporal.from_page(PAGE, config.utcnow())
        record = cls.ledger.append_observation(
            "example.com", "surface:terms",
            {"surface_type": "terms", "status": 200,
             "content_digest": observation.raw_digest(PAGE)},
            "web", fetch_method="https", http_status=200)
        cls.ledger.store_content(record["id"],
                                 observation.content_record(PAGE, assertions=extracted))
        cls.ledger.store_assertions(record["id"], "example.com", extracted, block)
        cls.record = record
        cls.attestation = attestation.issue(
            cls.ledger, issuer="example.com", subject="example.com",
            assertion_type=attestation.TYPE_AFFILIATION,
            scope={"affiliation": "partner"}, evidence_refs=[record["id"]])
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(cls.app))
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.app.close()
        cls.tmp.cleanup()

    def get(self, path, key=None):
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}")
        if key:
            request.add_header("X-API-Key", key)
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def post(self, path, body, key=None):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        if key:
            request.add_header("X-API-Key", key)
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())


class TestHistoryEndpoint(CommercialApiTestCase):
    def test_history_returns_assertions_and_applicability(self):
        status, body = self.get("/v1/history?domain=example.com")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(body["observation_count"], 1)
        self.assertTrue(body["assertions"])
        self.assertIn("applicability", body["assertions"][0])
        self.assertTrue(body["limitations"])

    def test_history_at_a_past_instant_is_empty(self):
        status, body = self.get("/v1/history?domain=example.com&at=2000-01-01T00:00:00Z")
        self.assertEqual(status, 200)
        self.assertEqual(body["observation_count"], 0)

    def test_history_rejects_invalid_domain_and_timestamp(self):
        self.assertEqual(self.get("/v1/history?domain=not_a_domain")[0], 400)
        self.assertEqual(self.get("/v1/history?domain=example.com&at=nope")[0], 400)


class TestChangesAndAssets(CommercialApiTestCase):
    def test_changes_endpoint(self):
        status, body = self.get("/v1/changes?domain=example.com")
        self.assertEqual(status, 200)
        self.assertEqual(body["count"], 0)
        self.assertIn("never reported as a commercial change", body["note"])

    def test_assets_endpoint_reports_honest_counts(self):
        status, body = self.get("/v1/assets")
        self.assertEqual(status, 200)
        self.assertEqual(body["attestations_active"], 1)
        self.assertGreaterEqual(body["observations_total"], 2)
        self.assertIn("not counted", body["accounting_note"])


class TestPrimitivesAndAttestations(CommercialApiTestCase):
    def test_primitive_catalogue_is_public(self):
        status, body = self.get("/v1/primitives")
        self.assertEqual(status, 200)
        self.assertIn("resolve_identity", body["primitives"])

    def test_primitive_run(self):
        status, body = self.get("/v1/primitives?name=current_evidence&params=%7B%22domain%22%3A%22example.com%22%7D")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])

    def test_unknown_primitive_is_404(self):
        status, _ = self.get("/v1/primitives?name=nope")
        self.assertEqual(status, 404)

    def test_attestation_verification_endpoint(self):
        status, body = self.get(f"/v1/attestations/{self.attestation['id']}")
        self.assertEqual(status, 200)
        self.assertTrue(body["verification"]["signature_valid"])
        self.assertNotIn("signature", body["attestation"])

    def test_unknown_attestation_is_404(self):
        self.assertEqual(self.get("/v1/attestations/deadbeef")[0], 404)


class TestPolicyAndMonitors(CommercialApiTestCase):
    def policy(self, requirements):
        return {"policy_version": policy.POLICY_VERSION, "requirements": requirements}

    def test_policy_evaluation_requires_a_key(self):
        status, body = self.post("/v1/policy", {"domain": "example.com",
                                                "policy": self.policy(
                                                    [{"type": "identity_supported"}])})
        self.assertEqual(status, 401)

    def test_policy_evaluation_returns_structured_outcome(self):
        status, body = self.post("/v1/policy",
                                 {"domain": "example.com",
                                  "policy": self.policy([{"type": "identity_supported"}])},
                                 key="eck_test_key")
        self.assertEqual(status, 200)
        self.assertFalse(body["action_authorized"])
        self.assertIn(body["outcome"], ("requirements_satisfied",
                                        "requirements_partially_satisfied",
                                        "additional_verification_required"))

    def test_invalid_policy_is_400(self):
        status, _ = self.post("/v1/policy",
                              {"domain": "example.com", "policy": {"requirements": []}},
                              key="eck_test_key")
        self.assertEqual(status, 400)

    def test_monitor_creation_and_listing(self):
        status, body = self.post("/v1/monitors",
                                 {"domain": "example.com", "surfaces": ["terms"]},
                                 key="eck_test_key")
        self.assertEqual(status, 201)
        self.assertEqual(body["monitor"]["domain"], "example.com")
        monitors = self.ledger.monitors()
        self.assertGreaterEqual(len(monitors), 1)

    def test_monitor_creation_requires_a_key(self):
        status, _ = self.post("/v1/monitors", {"domain": "example.com"})
        self.assertEqual(status, 401)


class TestMcpTools(unittest.TestCase):
    def test_mcp_payload_helpers_exist(self):
        from estcheck import mcp_server
        self.assertTrue(callable(mcp_server.counterparty_payload))
        self.assertTrue(callable(mcp_server.history_payload))
        self.assertTrue(callable(mcp_server.changes_payload))


if __name__ == "__main__":
    unittest.main()
