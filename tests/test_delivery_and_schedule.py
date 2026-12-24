"""Delivery accounting and the signed local notification inbox.

Recurring monitoring is only worth paying for if a meaningful change reaches a
recipient once. These tests pin the three ways that can fail: an event with no
delivery, a delivery repeated on every evaluation, and a failed delivery recorded
as if it had succeeded.
"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from estcheck import collection, config, notify
from estcheck.ledger import Ledger

HOME_PAGE = """<html><body>
<p>This website is operated by Example Commerce LLC.</p>
<a href="/terms">Terms of Service</a>
<p>Our API is available.</p>
</body></html>"""

TERMS = """<html><body>
<p>Refunds within 30 days of purchase.</p>
<p>These terms are effective January 15, 2027.</p>
</body></html>"""

TERMS_NARROWED = """<html><body>
<p>Refunds within 10 days of purchase.</p>
<p>These terms are effective January 15, 2027.</p>
</body></html>"""


class FakeResponse:
    def __init__(self, text, status=200):
        self.text = text
        self.status_code = status
        self.headers = {"Content-Type": "text/html"}


def make_fetcher(pages, robots="User-agent: *\nDisallow: /private\n"):
    import urllib.parse

    def fetch(url):
        parts = urllib.parse.urlsplit(url)
        if parts.path == "/robots.txt":
            return FakeResponse(robots)
        path = parts.path or "/"
        page = pages.get(path)
        if page is None and path != "/":
            page = pages.get(path.rstrip("/"))
        if page is None:
            return FakeResponse("not found", 404)
        if isinstance(page, Exception):
            raise page
        return FakeResponse(page)
    return fetch


class NotificationTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(config, "DEFAULT_HOME", Path(tmp)))
        self.tmp = Path(tmp)
        self.ledger = Ledger()
        self.addCleanup(self.ledger.close)

    def run_monitor(self, pages, tenant="pilot"):
        return collection.run_monitors(
            self.ledger, budget=collection.Budget(max_requests=10, delay=0),
            fetcher=make_fetcher(pages), tenant_id=None)

    def test_meaningful_change_is_delivered_once_with_a_verifiable_notification(self):
        self.ledger.create_monitor("pilot", "example.com", ["terms"])
        self.run_monitor({"/": HOME_PAGE, "/terms": TERMS})
        second = self.run_monitor({"/": HOME_PAGE, "/terms": TERMS_NARROWED})
        events = second["results"][0]["events"]
        self.assertTrue(events)
        delivery = events[0]["delivery"]
        self.assertEqual(delivery["status"], "delivered")
        self.assertEqual(delivery["channel"], notify.CHANNEL_LOCAL_INBOX)
        inbox = notify.read_inbox("pilot", public_key_pem=self.ledger.keys.public_key_pem())
        self.assertEqual(len(inbox["notifications"]), 1)
        self.assertEqual(inbox["verification_failures"], [])
        self.assertTrue(inbox["notifications"][0]["verified"])
        notification = inbox["notifications"][0]
        self.assertEqual(notification["notification_id"], events[0]["id"])
        self.assertIn("that any human received or read this notification",
                      notification["does_not_establish"])

    def test_repeated_evaluation_does_not_deliver_the_same_event_twice(self):
        self.ledger.create_monitor("pilot", "example.com", ["terms"])
        self.run_monitor({"/": HOME_PAGE, "/terms": TERMS})
        self.run_monitor({"/": HOME_PAGE, "/terms": TERMS_NARROWED})
        third = self.run_monitor({"/": HOME_PAGE, "/terms": TERMS_NARROWED})
        self.assertEqual(third["results"][0]["events"], [])
        inbox = notify.read_inbox("pilot", public_key_pem=self.ledger.keys.public_key_pem())
        self.assertEqual(len(inbox["notifications"]), 1)
        self.assertEqual(len(self.ledger.monitor_events(self.ledger.monitors()[0]["id"])), 1)

    def test_delivery_record_is_unique_per_event_and_channel(self):
        self.ledger.create_monitor("pilot", "example.com", ["terms"])
        event = self.ledger.add_monitor_event(self.ledger.monitors()[0]["id"], None, "test")
        first = self.ledger.record_monitor_delivery(
            event["id"], self.ledger.monitors()[0]["id"], "pilot", "local_inbox", "delivered")
        second = self.ledger.record_monitor_delivery(
            event["id"], self.ledger.monitors()[0]["id"], "pilot", "local_inbox", "delivered")
        self.assertFalse(first.get("duplicate"))
        self.assertTrue(second.get("duplicate"))
        self.assertEqual(len(self.ledger.monitor_deliveries(tenant_id="pilot")), 1)

    def test_unsupported_channel_records_no_send(self):
        self.ledger.create_monitor("pilot", "example.com", ["terms"], {"channel": "email"})
        self.run_monitor({"/": HOME_PAGE, "/terms": TERMS})
        self.run_monitor({"/": HOME_PAGE, "/terms": TERMS_NARROWED})
        deliveries = self.ledger.monitor_deliveries()
        self.assertEqual(len(deliveries), 1)
        self.assertEqual(deliveries[0]["status"], "unsupported")
        self.assertIn("not implemented", deliveries[0]["detail"])
        self.assertEqual(notify.read_inbox("pilot")["notifications"], [])

    def test_failed_write_is_recorded_as_failed_not_delivered(self):
        self.ledger.create_monitor("pilot", "example.com", ["terms"])
        event = self.ledger.add_monitor_event(self.ledger.monitors()[0]["id"], None, "test")
        monitor = self.ledger.monitors()[0]
        with patch.object(notify, "deliver_local", side_effect=OSError("disk full")):
            record = notify.deliver(self.ledger, monitor, event, None)
        self.assertEqual(record["status"], "failed")
        self.assertIn("disk full", record["detail"])

    def test_notification_signature_does_not_verify_under_another_key(self):
        self.ledger.create_monitor("pilot", "example.com", ["terms"])
        event = self.ledger.add_monitor_event(self.ledger.monitors()[0]["id"], None, "note")
        notification = notify.build_notification(self.ledger, self.ledger.monitors()[0], event, None)
        self.assertTrue(notify.verify_notification(
            notification, self.ledger.keys.public_key_pem())["ok"])
        tampered = dict(notification, domain="attacker.example")
        self.assertFalse(notify.verify_notification(
            tampered, self.ledger.keys.public_key_pem())["ok"])
        other = Ledger(db_path=self.tmp / "other.db", keys_dir=self.tmp / "other-keys")
        self.addCleanup(other.close)
        self.assertFalse(notify.verify_notification(
            notification, other.keys.public_key_pem())["ok"])


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.tmp = Path(tmp)
        self.enterContext(patch.dict(os.environ, {"ESTCHECK_HOME": str(self.tmp)}))
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "scheduled_run", Path(__file__).resolve().parent.parent / "ops" / "scheduled_run.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.scheduler = module

    def test_lock_prevents_a_second_concurrent_run(self):
        first = self.scheduler.RunLock(self.tmp / "run.lock")
        self.assertTrue(first.acquire()["acquired"])
        second = self.scheduler.RunLock(self.tmp / "run.lock")
        self.assertFalse(second.acquire()["acquired"])
        first.release()
        third = self.scheduler.RunLock(self.tmp / "run.lock")
        self.assertTrue(third.acquire()["acquired"])
        third.release()

    def test_stale_lock_is_recovered_and_reported(self):
        path = self.tmp / "run.lock"
        path.write_text(json.dumps({"pid": 999999, "started_at": "2026-01-01T00:00:00Z",
                                    "started_epoch": 0}) + "\n")
        lock = self.scheduler.RunLock(path, stale_after=60)
        result = lock.acquire()
        self.assertTrue(result["acquired"])
        self.assertTrue(result["recovered_stale"])
        lock.release()

    def test_execution_receipt_is_appended_and_bounded(self):
        receipt = {"receipt_version": 1, "run_id": "abc", "kind": "scheduled_run", "ok": True}
        path = self.scheduler.append_receipt(receipt)
        self.scheduler.append_receipt({**receipt, "run_id": "def"})
        lines = path.read_text().strip().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(json.loads(lines[0])["run_id"], "abc")

    def test_duplicate_run_writes_a_receipt_saying_so(self):
        lock = self.scheduler.RunLock(self.tmp / "scheduler.lock")
        self.assertTrue(lock.acquire()["acquired"])
        with patch("sys.argv", ["scheduled_run", "--dry-run"]):
            code = self.scheduler.main()
        self.assertEqual(code, 0)
        lines = (self.tmp / self.scheduler.RECEIPTS_FILE).read_text().strip().splitlines()
        self.assertEqual(json.loads(lines[-1])["skipped"], "duplicate_run_prevented")
        lock.release()

    def test_step_timeout_is_classified_as_a_timeout(self):
        import sys
        record = self.scheduler.run_step(
            "slow", [sys.executable, "-c", "import time; time.sleep(5)"],
            timeout=1, attempts=1)
        self.assertFalse(record["ok"])
        self.assertTrue(record["timed_out"])
        self.assertEqual(record["exit"], 124)

    def test_non_retryable_failure_is_not_retried(self):
        import sys
        record = self.scheduler.run_step(
            "bad", [sys.executable, "-c", "import sys; sys.exit(2)"], timeout=30, attempts=3)
        self.assertFalse(record["ok"])
        self.assertEqual(len(record["attempts"]), 1)


if __name__ == "__main__":
    unittest.main()
