"""Read the original signed bytes, never a fresh check or another key's receipt."""
import asyncio
import json
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from estcheck import config, engine, mcp_server, receipt
from estcheck.api import App, make_handler

DOMAIN = "merchant.example"
OWNER = "synthetic-owner-key"
OTHER = "synthetic-second-key"


class RetrievalTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(config, "DEFAULT_HOME", Path(tmp)))
        self.app = App()
        self.addCleanup(self.app.ledger.close)
        for key in (OWNER, OTHER):
            self.app.ledger.add_api_key(key, key)
        self.app.ledger.append_observation(DOMAIN, "site", {"content": "Example"}, "web", fetch_method="direct")
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.app))
        self.addCleanup(self.server.server_close)
        worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(self.server.shutdown)

    def request(self, path, key=None):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.server.server_port}{path}",
            headers={"X-API-Key": key} if key else {},
        )
        try:
            response = urllib.request.urlopen(req, timeout=5)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            return response.code, response.read(), response.headers

    def issue(self):
        code, body, _ = self.request(f"/v1/receipt?domain={DOMAIN}", OWNER)
        self.assertEqual(code, 200)
        return json.loads(body), body

    def test_rest_and_mcp_replay_exact_stored_bytes(self):
        issued, issue_bytes = self.issue()
        rid = issued["receipt_id"]
        stored = self.app.ledger.receipts()[0]["payload"]
        self.assertEqual(issue_bytes, stored.encode("utf-8"))
        self.app.ledger.append_observation(DOMAIN, "site", {"content": "Changed"}, "web", fetch_method="direct")
        with patch.object(engine, "observe_domain", side_effect=AssertionError("read triggered lookup")), \
             patch.object(receipt, "issue_receipt", side_effect=AssertionError("read triggered issuance")):
            status, retrieved, headers = self.request("/v1/receipts/" + rid, OWNER)
            self.assertEqual(status, 200)
            self.assertIn("no-store", headers["Cache-Control"])
            self.assertEqual(retrieved, stored.encode("utf-8"))
            with patch.dict("os.environ", {"ESTCHECK_MCP_RECEIPT_API_KEY": OWNER}):
                server = mcp_server.build_server()
                result = asyncio.run(server.call_tool("estcheck_receipt", {"receipt_id": rid}))
                text_blocks = getattr(result, "content", result[0] if isinstance(result, tuple) else result)
                self.assertEqual(text_blocks[0].text, stored)
        self.assertEqual(len(self.app.ledger.receipts()), 1)
        key = self.app.ledger.keys.public_key_pem()
        self.assertTrue(receipt.verify_receipt(json.loads(retrieved), public_key_pem=key)["ok"])

    def test_denies_other_keys_legacy_receipts_and_revoked_keys(self):
        issued, _ = self.issue()
        rid = issued["receipt_id"]
        local = receipt.issue_receipt(self.app.ledger, DOMAIN)["receipt_id"]
        missing = self.request("/v1/receipts/" + "0" * 32, OTHER)[:2]
        self.assertEqual(missing[0], 404)
        self.assertEqual(self.request("/v1/receipts/" + rid, OTHER)[:2], missing)
        self.assertEqual(self.request("/v1/receipts/" + local, OWNER)[:2], missing)
        self.assertEqual(self.request("/v1/receipts/" + rid)[0], 401)
        with patch.dict("os.environ", {"ESTCHECK_MCP_RECEIPT_API_KEY": OTHER}):
            self.assertEqual(json.loads(mcp_server.receipt_payload(rid)), json.loads(missing[1]))
        self.app.ledger.revoke_api_key(OWNER)
        self.assertEqual(self.request("/v1/receipts/" + rid, OWNER)[0], 401)
        with patch.dict("os.environ", {"ESTCHECK_MCP_RECEIPT_API_KEY": OWNER}):
            self.assertNotIn("receipt_id", json.loads(mcp_server.receipt_payload(rid)))

    def post(self, value=DOMAIN, *, key=OWNER, token="client-job-42", server=None, raw=None):
        headers = {"Content-Type": "application/json"}
        if key:
            headers["X-API-Key"] = key
        if token:
            headers["Idempotency-Key"] = token
        port = (server or self.server).server_port
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/v1/receipts",
            data=raw if raw is not None else json.dumps({"domain": value}).encode(),
            headers=headers,
        )
        try:
            resp = urllib.request.urlopen(req, timeout=12)
        except urllib.error.HTTPError as error:
            resp = error
        with resp:
            return resp.status, resp.read(), resp.headers

    def new_server(self):
        # Separate app lock and SQLite connection, as in separate processes.
        app = App()
        self.addCleanup(app.ledger.close)
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        return server

    def test_concurrent_post_replays_exact_bytes_across_a_new_connection(self):
        other_server = self.new_server()
        gate = threading.Barrier(2)

        def submit(server):
            gate.wait(3)
            return self.post(server=server)

        self.app.ledger.add_api_key(OWNER, OWNER, rate_limit_per_minute=1)
        with patch.object(engine, "observe_domain", side_effect=AssertionError("unexpected external collection")), \
             patch.object(receipt, "build_receipt", wraps=receipt.build_receipt) as build, \
             ThreadPoolExecutor(max_workers=2) as workers:
            one, two = list(workers.map(submit, (self.server, other_server)))
            self.assertEqual(sorted((one[0], two[0])), [200, 201])
            self.assertEqual(one[1], two[1])
            self.app.ledger.append_observation(DOMAIN, "site", {"content": "Changed"}, "web", fetch_method="direct")
            replay = self.post("  MERCHANT.example ", server=self.new_server())
            self.assertEqual(replay[:2], (200, one[1]))
            self.assertEqual(build.call_count, 1)
        self.assertIn("no-store", one[2]["Cache-Control"])
        self.assertEqual(len(self.app.ledger.receipts()), 1)
        self.assertEqual(self.app.ledger.usage_count(OWNER), 1)
        rid = json.loads(one[1])["receipt_id"]
        self.assertEqual(self.request("/v1/receipts/" + rid, OWNER)[:2], (200, one[1]))
        self.assertEqual(self.post(token="another-job")[0], 429)
        self.assertTrue(receipt.verify_receipt(json.loads(one[1]),
                        public_key_pem=self.app.ledger.keys.public_key_pem())["ok"])

    def test_post_conflict_and_credential_isolation(self):
        status, first, _ = self.post()
        self.assertEqual(status, 201)
        self.assertEqual(self.post("different.example")[0], 409)
        self.assertEqual(self.post(key=None)[0], 401)
        other, second, _ = self.post(key=OTHER)
        self.assertEqual(other, 201)
        self.assertNotEqual(json.loads(first)["receipt_id"], json.loads(second)["receipt_id"])
        self.app.ledger.revoke_api_key(OWNER)
        self.assertEqual(self.post()[0], 401)
        self.assertEqual(len(self.app.ledger.receipts()), 2)

    def test_post_rejects_ambiguous_requests_and_does_not_reserve_failed_attempts(self):
        self.assertEqual(self.post(token=None)[0], 400)
        self.assertEqual(self.post(token="x" * 129)[0], 400)
        self.assertEqual(self.post(raw=b'{"domain":"merchant.example","domain":"x.example"}')[0], 400)
        self.assertEqual(self.post(raw=b'{"domain":"merchant.example","mode":"other"}')[0], 400)
        self.assertEqual(self.post("nothing-observed.example")[0], 404)
        with patch.object(self.app.ledger.keys, "sign", return_value=""):
            self.assertEqual(self.post()[0], 503)
        self.assertEqual(self.app.ledger.receipts(), [])
        self.assertEqual(self.app.ledger.usage_count(OWNER), 0)
        self.assertEqual(self.post()[0], 201)

    def test_post_rolls_back_receipt_request_scope_and_usage_together(self):
        failure = sqlite3.OperationalError("synthetic write contention")
        failure.sqlite_errorcode = sqlite3.SQLITE_BUSY
        with patch.object(self.app.ledger, "_insert_usage", side_effect=failure):
            self.assertEqual(self.post()[0], 503)
        for table in ("receipts", "receipt_requests", "receipt_delivery", "usage_log"):
            self.assertEqual(self.app.ledger.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0)
        self.assertEqual(self.post()[0], 201)
        self.assertEqual(self.post()[0], 200)

    def correct(self, predecessor, reason="New records supplied", *,
                token="correction-1", value=DOMAIN, key=OWNER, server=None):
        return self.post(raw=json.dumps({"domain": value,
                                         "supersedes_receipt_id": predecessor,
                                         "correction_reason": reason}).encode(),
                         token=token, key=key, server=server)

    def test_linked_correction_signs_original_and_replays_without_rewriting(self):
        first_code, first, _ = self.post()
        self.assertEqual(first_code, 201)
        original = json.loads(first)
        rid = original["receipt_id"]
        self.app.ledger.append_observation(DOMAIN, "site", {"content": "Corrected"}, "web",
                                           fetch_method="direct")
        with patch.object(engine, "observe_domain", side_effect=AssertionError("must not collect")):
            code, current, _ = self.correct(rid)
            self.assertEqual(code, 201)
            self.app.ledger.append_observation(DOMAIN, "site", {"content": "Later"}, "web",
                                               fetch_method="direct")
            self.assertEqual(self.correct(rid, server=self.new_server())[:2], (200, current))
        corrected = json.loads(current)
        self.assertNotEqual(corrected["receipt_id"], rid)
        self.assertEqual(corrected["correction"], {
            "supersedes_receipt_id": rid,
            "supersedes_receipt_hash": original["receipt_hash"],
            "reason": "New records supplied",
        })
        self.assertEqual(self.request("/v1/receipts/" + rid, OWNER)[:2], (200, first))
        self.assertEqual(self.request("/v1/receipts/" + corrected["receipt_id"], OWNER)[:2], (200, current))
        with patch.dict("os.environ", {"ESTCHECK_MCP_RECEIPT_API_KEY": OWNER}):
            self.assertEqual(mcp_server.receipt_payload(corrected["receipt_id"]).encode(), current)
        key = self.app.ledger.keys.public_key_pem()
        for value in (original, corrected):
            self.assertTrue(receipt.verify_receipt(value, public_key_pem=key)["ok"])
        corrected["correction"]["reason"] = "Changed"
        self.assertFalse(receipt.verify_receipt(corrected, public_key_pem=key)["ok"])
        self.assertEqual(len(self.app.ledger.receipts()), 2)
        self.assertEqual(self.app.ledger.usage_count(OWNER), 2)
        self.assertEqual(self.correct(rid, reason="Changed")[0], 409)
        self.assertEqual(self.correct(rid, token="client-job-42")[0], 409)
        self.assertEqual(self.post(token="correction-1")[0], 409)

    def test_correction_scope_validation_and_linear_successors(self):
        original, _ = self.issue()
        rid = original["receipt_id"]
        local = receipt.issue_receipt(self.app.ledger, DOMAIN)["receipt_id"]
        missing = self.correct("0" * 32)[:2]
        self.assertEqual(missing[0], 404)
        for result in (self.correct(rid, key=OTHER), self.correct(rid, value="wrong.example"),
                       self.correct(local)):
            self.assertEqual(result[:2], missing)
        for reason in (" ", "x" * 241, "control\ncharacter", "\ud800"):
            self.assertEqual(self.correct(rid, reason=reason)[0], 400)
        self.assertEqual(self.post(raw=json.dumps({"domain": DOMAIN,
                                                  "supersedes_receipt_id": rid}).encode())[0], 400)
        code, successor, _ = self.correct(rid)
        self.assertEqual(code, 201)
        self.assertEqual(self.correct(rid, token="branch-attempt")[0], 409)
        self.assertEqual(self.correct(json.loads(successor)["receipt_id"], token="chained")[0], 201)
        self.app.ledger.revoke_api_key(OWNER)
        self.assertEqual(self.correct(rid)[0], 401)

    def test_concurrent_corrections_with_different_tokens_cannot_fork(self):
        _, first, _ = self.post()
        rid = json.loads(first)["receipt_id"]
        gate = threading.Barrier(2)
        other = self.new_server()

        def submit(args):
            gate.wait(3)
            return self.correct(rid, token=args[0], server=args[1])

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(submit, [("job-1", self.server), ("job-2", other)]))
        self.assertEqual(sorted(r[0] for r in results), [201, 409])
        self.assertEqual(len(self.app.ledger.receipts()), 2)
        self.assertEqual(self.app.ledger.usage_count(OWNER), 2)

    def test_late_failed_correction_does_not_consume_predecessor_or_reserve_token(self):
        _, first, _ = self.post()
        rid = json.loads(first)["receipt_id"]
        failure = sqlite3.OperationalError("synthetic late write contention")
        failure.sqlite_errorcode = sqlite3.SQLITE_BUSY
        with patch.object(self.app.ledger, "_insert_usage", side_effect=failure):
            self.assertEqual(self.correct(rid)[0], 503)
        self.assertEqual(len(self.app.ledger.receipts()), 1)
        self.assertEqual(self.correct(rid)[0], 201)
        self.assertEqual(self.correct(rid)[0], 200)
