"""An issuance is one transaction from reservation to delivery.

The mid-transaction commit defect: building a receipt refreshes the cached
integrity state, and that refresh wrote to `meta` and committed. Committing a
nested write inside `issue_idempotent_receipt`'s `BEGIN IMMEDIATE` released
SQLite's write reservation while the receipt was still being assembled, so a
second connection could enter the same reservation window and build a second
receipt from the same idempotency key. It also meant that a crash after the
nested commit left a committed receipt without its idempotency reservation.

These tests fail against the defect deterministically, without relying on a
race window.
"""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from estcheck import config, engine, receipt
from estcheck.ledger import Ledger

DOMAIN = "merchant.example"
KEY = "synthetic-transaction-key"


class TransactionIntegrityTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(config, "DEFAULT_HOME", Path(tmp)))
        self.ledger = Ledger()
        self.addCleanup(self.ledger.close)
        self.ledger.add_api_key(KEY, KEY)
        self.ledger.append_observation(DOMAIN, "site", {"content": "Example"},
                                       "web", fetch_method="direct")

    def other_connection(self):
        conn = sqlite3.connect(str(self.ledger.db_path), timeout=0.05)
        conn.row_factory = sqlite3.Row
        self.addCleanup(conn.close)
        return conn

    def test_set_meta_does_not_release_an_open_write_transaction(self):
        self.ledger.conn.execute("BEGIN IMMEDIATE")
        self.ledger.set_meta("probe", "value")
        self.assertTrue(self.ledger.conn.in_transaction,
                        "set_meta committed a transaction its caller owns")
        with self.assertRaises(sqlite3.OperationalError):
            self.other_connection().execute("BEGIN IMMEDIATE")
        self.ledger.conn.rollback()
        self.assertIsNone(self.ledger.get_meta("probe"))

    def test_set_meta_still_commits_when_no_transaction_is_open(self):
        self.ledger.set_meta("probe", "value")
        self.assertFalse(self.ledger.conn.in_transaction)
        self.assertEqual(self.other_connection().execute(
            "SELECT value FROM meta WHERE key='probe'").fetchone()["value"], "value")

    def test_issuance_holds_the_write_reservation_across_the_whole_build(self):
        observed = {}

        def build(ledger, domain, *, correction=None):
            result = receipt.build_receipt(ledger, domain)
            observed["in_transaction"] = ledger.conn.in_transaction
            try:
                self.other_connection().execute("BEGIN IMMEDIATE")
                observed["second_writer"] = "admitted"
            except sqlite3.OperationalError:
                observed["second_writer"] = "blocked"
            return result

        status, _ = self.ledger.issue_idempotent_receipt(KEY, "job-1", DOMAIN, build)
        self.assertEqual(status, 201)
        self.assertTrue(observed.get("in_transaction"),
                        "the write reservation was released before the receipt was stored")
        self.assertEqual(observed.get("second_writer"), "blocked")
        self.assertEqual(len(self.ledger.receipts()), 1)

    def test_interrupted_issuance_commits_nothing(self):
        def build(ledger, domain, *, correction=None):
            result = receipt.build_receipt(ledger, domain)
            ledger.conn.execute(
                "INSERT INTO receipt_requests (key_fingerprint, request_key_hash,"
                " request_digest, receipt_id) VALUES ('probe','probe','probe',?)",
                (result["receipt_id"],))
            raise RuntimeError("interrupted after a partial write")

        with self.assertRaises(RuntimeError):
            self.ledger.issue_idempotent_receipt(KEY, "job-2", DOMAIN, build)
        self.assertEqual(len(self.ledger.receipts()), 0)
        self.assertEqual(self.ledger.conn.execute(
            "SELECT COUNT(*) AS c FROM receipt_requests").fetchone()["c"], 0)
        self.assertFalse(self.ledger.conn.in_transaction,
                         "the failed issuance left a transaction open")

    def test_interrupted_issuance_leaves_the_key_reusable(self):
        attempts = {"n": 0}

        def build(ledger, domain, *, correction=None):
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise RuntimeError("interrupted")
            return receipt.build_receipt(ledger, domain)

        with self.assertRaises(RuntimeError):
            self.ledger.issue_idempotent_receipt(KEY, "job-3", DOMAIN, build)
        status, payload = self.ledger.issue_idempotent_receipt(KEY, "job-3", DOMAIN, build)
        self.assertEqual(status, 201)
        self.assertEqual(len(self.ledger.receipts()), 1)
        self.assertTrue(receipt.verify_receipt(
            __import__("json").loads(payload),
            public_key_pem=self.ledger.keys.public_key_pem())["ok"])

    def test_no_external_collection_while_the_write_lock_is_held(self):
        with patch.object(engine, "observe_domain",
                          side_effect=AssertionError("unexpected external collection")):
            for index in range(3):
                status, _ = self.ledger.issue_idempotent_receipt(
                    KEY, f"job-{index}", DOMAIN, receipt.build_receipt)
                self.assertEqual(status, 201)
        self.assertEqual(len(self.ledger.receipts()), 3)


if __name__ == "__main__":
    unittest.main()
