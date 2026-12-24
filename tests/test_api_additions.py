import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from estcheck import attestation, config, evidence
from estcheck.api import App, make_handler

KEY = "eck_api_addition_key_1234567890"
OTHER = "eck_api_addition_other_123456"


class ApiAdditionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.previous_home = config.DEFAULT_HOME
        config.DEFAULT_HOME = Path(cls.tmp.name)
        cls.app = App()
        cls.ledger = cls.app.ledger
        cls.ledger.add_api_key(KEY, "surface", rate_limit_per_minute=1000)
        cls.ledger.add_api_key(OTHER, "other", rate_limit_per_minute=1000)
        cls.observation = cls.ledger.append_observation(
            "merchant.example", "site",
            {"claims": {"claimed_operator": "Merchant LLC"}, "fetched_at": config.utcnow()},
            "web", fetch_method="direct", http_status=200)
        cls.ledger.append_observation(
            "merchant.example", "rdap",
            {"events": {"registration": "2019-01-01T00:00:00Z"},
             "fetched_at": config.utcnow()},
            "registry", fetch_method="direct", http_status=200)
        cls.attestation = attestation.issue(
            cls.ledger, issuer="merchant.example", subject="merchant.example",
            assertion_type=attestation.TYPE_ENTITY_REPRESENTATION,
            scope={"legal_name": "Merchant LLC"},
            evidence_refs=[cls.observation["id"]])
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(cls.app))
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.app.close()
        config.DEFAULT_HOME = cls.previous_home
        cls.tmp.cleanup()

    def request(self, method, path, body=None, key=None, raw=None):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data,
                                     method=method)
        if key:
            req.add_header("X-API-Key", key)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=10) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def test_capabilities_lists_real_operations(self):
        status, body = self.request("GET", "/v1/capabilities")
        self.assertEqual(status, 200)
        names = {item["name"] for item in body["operations"]}
        for expected in ("get_evidence_bundle", "get_history", "evaluate_policy",
                         "verify_attestation", "submit_authorized_outcome"):
            self.assertIn(expected, names)

    def test_evidence_requires_key_and_returns_signed_bundle(self):
        status, _ = self.request("GET", "/v1/evidence?domain=merchant.example")
        self.assertEqual(status, 401)
        status, body = self.request("GET", "/v1/evidence?domain=merchant.example", key=KEY)
        self.assertEqual(status, 200)
        self.assertEqual(body["kind"], "commercial_evidence_bundle")
        self.assertEqual(body["signature_status"], "signed")
        self.assertTrue(evidence.verify_bundle(body, ledger=self.ledger)["ok"])
        self.assertGreaterEqual(body["observation_count"], 2)
        self.assertEqual(len(body["attestations"]), 1)

    def test_evidence_rejects_invalid_domain_and_limit(self):
        self.assertEqual(self.request("GET", "/v1/evidence?domain=bad%20domain", key=KEY)[0], 400)
        self.assertEqual(self.request("GET", "/v1/evidence?domain=merchant.example&limit=x",
                                      key=KEY)[0], 400)

    def test_outcome_submission_replay_and_public_filter(self):
        payload = {"subject": "merchant.example", "outcome_type": "order_confirmed",
                   "detail": "Order ORD-HTTP confirmed", "idempotency_key": "http-1"}
        status, outcome = self.request("POST", "/v1/outcomes", payload, key=KEY)
        self.assertEqual(status, 201)
        self.assertEqual(outcome["provenance_level"], "self_reported")
        status, replay = self.request("POST", "/v1/outcomes", payload, key=KEY)
        self.assertEqual(status, 201)
        self.assertTrue(replay.get("idempotent_replay"))
        status, conflict = self.request(
            "POST", "/v1/outcomes",
            {"subject": "merchant.example", "outcome_type": "order_confirmed",
             "detail": "Order ORD-HTTP confirmed"}, key=OTHER)
        self.assertEqual(status, 409)
        status, public = self.request("GET", "/v1/outcomes?subject=merchant.example")
        self.assertEqual(status, 200)
        self.assertTrue(public["public_only"])
        self.assertEqual(public["outcomes"], [])
        status, all_outcomes = self.request("GET", "/v1/outcomes?subject=merchant.example",
                                            key=KEY)
        self.assertEqual(status, 200)
        self.assertGreaterEqual(len(all_outcomes["outcomes"]), 1)

    def test_outcome_confirmation_and_dispute_over_http(self):
        status, outcome = self.request(
            "POST", "/v1/outcomes",
            {"subject": "merchant.example", "outcome_type": "order_confirmed",
             "detail": "Provider confirmed HTTP order"}, key=KEY)
        self.assertEqual(status, 201)
        status, confirmed = self.request(
            "POST", f"/v1/outcomes/{outcome['outcome_id']}/confirm",
            {"actor": "merchant-ops", "attestation_id": self.attestation["id"]}, key=KEY)
        self.assertEqual(status, 200, confirmed)
        self.assertEqual(confirmed["provenance_level"], "provider_confirmed")
        status, public = self.request("GET", "/v1/outcomes?subject=merchant.example")
        self.assertEqual(len(public["outcomes"]), 1)
        status, disputed = self.request(
            "POST", f"/v1/outcomes/{outcome['outcome_id']}/dispute",
            {"actor": "buyer-ops"}, key=OTHER)
        self.assertEqual(status, 200)
        self.assertEqual(disputed["status"], "disputed")
        status, public = self.request("GET", "/v1/outcomes?subject=merchant.example")
        self.assertEqual(public["outcomes"], [])

    def test_malformed_json_and_unknown_outcomes_are_rejected(self):
        status, _ = self.request("POST", "/v1/outcomes", raw=b"{not json", key=KEY)
        self.assertEqual(status, 400)
        status, _ = self.request("POST", "/v1/outcomes",
                                 {"subject": "merchant.example"}, key=KEY)
        self.assertEqual(status, 400)
        status, _ = self.request(
            "POST", f"/v1/outcomes/{'0' * 32}/confirm", {"actor": "x"}, key=KEY)
        self.assertEqual(status, 400)

    def test_existing_surfaces_still_respond(self):
        for path in ("/v1/history?domain=merchant.example",
                     "/v1/changes?domain=merchant.example",
                     "/v1/primitives"):
            status, body = self.request("GET", path)
            self.assertEqual(status, 200, path)


if __name__ == "__main__":
    unittest.main()
