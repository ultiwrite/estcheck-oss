import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent.parent))

from estcheck import config, engine, sources
from estcheck.api import App, make_handler
from estcheck.ledger import Ledger
from estcheck import mcp_server
from http.server import ThreadingHTTPServer

FIXTURES = Path(__file__).parent.parent / "fixtures"


class ApiTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        os.environ["ESTCHECK_HOME"] = cls.tmp.name
        config.DEFAULT_HOME = Path(cls.tmp.name)
        cls.app = App()
        cls.ledger = cls.app.ledger
        cls.ledger.add_api_key("eck_test_key", "test", rate_limit_per_minute=3)
        html = (FIXTURES / "perfectgift.com.html").read_text()
        with mock.patch.object(sources, "rdap", lambda d: sources.SourceResult("rdap", payload={"domain": d, "events": {"registration": "2019-01-01T00:00:00Z"}, "registrar": "R", "nameservers": []}, fetch_method="direct", http_status=200)), \
             mock.patch.object(sources, "crtsh", lambda d: sources.SourceResult("crtsh", payload={"domain": d, "cert_count": 1, "first_cert": {"not_before": "2020-01-01", "issuer": "LE", "common_name": d}, "issuers": ["LE"]}, fetch_method="direct", http_status=200)), \
             mock.patch.object(sources, "fetch_site", lambda d, fetcher=None: sources.SourceResult("site", payload={"domain": d, "url": "https://" + d, "status": 200, "content": html}, fetch_method="direct", http_status=200)), \
             mock.patch.object(sources, "cfpb_complaints", lambda c, d: sources.SourceResult("cfpb", payload={"company": c, "count": 0}, fetch_method="direct", http_status=200)), \
             mock.patch.object(sources, "fdic_bankfind", lambda n: sources.SourceResult("fdic", payload={"query": n, "found": True, "matches": [{"name": n, "cert": "12345", "state": "OH", "active": "1"}]}, fetch_method="direct", http_status=200)):
            engine.observe_domain(cls.ledger, "perfectgift.com")
            engine.observe_domain(cls.ledger, "cardcash.com")
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(cls.app))
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.app.close()
        cls.tmp.cleanup()

    def get(self, path, key=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}")
        if key:
            req.add_header("X-API-Key", key)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_receipt_requires_key_and_reports_signer_unavailable(self):
        self.assertEqual(self.get("/v1/receipt?domain=perfectgift.com")[0], 401)
        self.ledger.add_api_key("receipt_test_key", "receipt test", rate_limit_per_minute=5)
        with mock.patch.object(self.ledger.keys, "sign", return_value=""):
            status, body = self.get("/v1/receipt?domain=perfectgift.com", key="receipt_test_key")
        self.assertEqual(status, 503)
        self.assertEqual(body["error"], "receipt signing unavailable")
        self.assertEqual(body["status"], "missing_trust_material",
                         "a missing signer must be reported as missing trust, not as success")
        self.assertEqual(self.ledger.receipts(), [])

    def test_report_requires_key(self):
        status, body = self.get("/v1/report?domain=perfectgift.com")
        self.assertEqual(status, 401)

    def test_check_allows_anonymous_with_limits(self):
        status, body = self.get("/v1/check?domain=perfectgift.com")
        self.assertEqual(status, 200)
        self.assertIn("verdict", body)

    def test_check_rejects_invalid_domain(self):
        import urllib.parse
        status, body = self.get("/v1/check?domain=" + urllib.parse.quote("not a domain!!"))
        self.assertEqual(status, 400)
        status, body = self.get("/v1/check?domain=")
        self.assertEqual(status, 400)

    def test_check_full_report(self):
        status, body = self.get("/v1/check?domain=perfectgift.com", key="eck_test_key")
        self.assertEqual(status, 200)
        for field in ("verdict", "tenure_summary", "churn_event_count", "evidence_references", "unverified", "provenance"):
            self.assertIn(field, body)

    def test_rate_limit_triggers(self):
        codes = [self.get("/v1/check?domain=cardcash.com", key="eck_test_key")[0] for _ in range(4)]
        self.assertIn(429, codes)

    def test_usage_logged(self):
        n = self.ledger.conn.execute("SELECT COUNT(*) c FROM usage_log").fetchone()["c"]
        self.assertGreater(n, 0)

    def test_mcp_payload_matches_api(self):
        status, api_body = self.get("/v1/check?domain=perfectgift.com", key="eck_test_key")
        mcp_body = mcp_server.counterparty_payload("perfectgift.com")
        for field in ("verdict", "churn_event_count", "unverified", "provenance"):
            self.assertEqual(api_body[field], mcp_body[field])

    def test_dispute_appends(self):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/v1/dispute", data=json.dumps({
            "domain": "perfectgift.com", "claimant": "tester", "subject": "issuer", "detail": "dispute test"}).encode(), headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            body = json.loads(r.read())
        self.assertEqual(body["status"], "pending")
        self.assertTrue(self.ledger.verify_chain()["ok"])
        self.assertEqual(len(self.ledger.corrections("perfectgift.com")), 1)

    def test_site_pages_render(self):
        for page in ("/", "/methodology.html", "/chain.html", "/dispute.html"):
            req = urllib.request.Request(f"http://127.0.0.1:{self.port}{page}")
            with urllib.request.urlopen(req, timeout=10) as r:
                self.assertEqual(r.status, 200)
                self.assertIn(b"EstCheck", r.read())


if __name__ == "__main__":
    unittest.main()
