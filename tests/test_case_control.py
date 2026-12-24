import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import ledger as cli
from estcheck import config, receipt, sources, trust
from estcheck import case_control as cc
from estcheck.ledger import Ledger, canonical_json, strict_loads

DOMAIN = "match.example"
REPO = Path(__file__).resolve().parents[1]


def _source(name, payload, route="direct"):
    return sources.SourceResult(name, payload=payload, fetch_method=route, http_status=200)


def _patches():
    stack = ExitStack()
    stack.enter_context(patch.object(sources, "rdap", lambda d: _source("rdap", {"events": {"registration": "2020-01-01"}})))
    stack.enter_context(patch.object(sources, "crtsh", lambda d: _source("crtsh", {"first_cert": {"not_before": "2021-01-01"}})))
    stack.enter_context(patch.object(sources, "fetch_site", lambda d: _source("site", {
        "url": f"https://{d}", "content": "<p>This website is operated by Example Services LLC.</p>"})))
    stack.enter_context(patch.object(sources, "wayback_latest", lambda d: _source("wayback", {})))
    return stack


class CaseControlTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        os.environ["ESTCHECK_HOME"] = str(self.root)
        home = patch.object(config, "DEFAULT_HOME", self.root)
        home.start()
        self.addCleanup(home.stop)
        self.ledger = Ledger()
        self.addCleanup(self.ledger.close)
        with _patches():
            self.receipt = receipt.issue_receipt(
                self.ledger, DOMAIN, case_ref="UW-1", expected_operator="Example Services LLC")

    def _attach(self):
        return cc.record_event(self.ledger, "UW-1", "attach", actor="underwriter-1",
                               receipt_id=self.receipt["receipt_id"])

    def _decision_time(self):
        """The earliest moment a decision may rely on this receipt: its issuance."""
        return self.receipt["issued_at"]

    def test_attach_escalate_disposition_and_state(self):
        self._attach()
        cc.record_event(self.ledger, "UW-1", "escalate", actor="underwriter-1",
                        owner="reviewer-7", reason="website name discrepancy needs review")
        ev = cc.record_event(self.ledger, "UW-1", "disposition", actor="reviewer-7",
                             receipt_id=self.receipt["receipt_id"], disposition="declined", decided_at=self._decision_time())
        state = cc.case_state(self.ledger, "UW-1")
        self.assertEqual(state["attached_receipt"]["receipt_id"], self.receipt["receipt_id"])
        self.assertEqual(state["review_owner"], "reviewer-7")
        self.assertEqual(state["escalation_reason"], "website name discrepancy needs review")
        self.assertEqual(state["disposition"], "declined")
        self.assertEqual(state["decided_at"], self._decision_time())
        self.assertFalse(state["expired"])
        self.assertEqual(state["event_count"], 3)
        self.assertEqual(ev["policy_version"], cc.POLICY["policy_version"])
        self.assertEqual(cc.verify_case_events(self.ledger), {
            "ok": True, "status": trust.STATUS_OK, "checked": 3,
            "policy_version": cc.POLICY["policy_version"]})

    def test_estcheck_finding_stays_in_receipt_not_in_disposition(self):
        self._attach()
        cc.record_event(self.ledger, "UW-1", "disposition", actor="reviewer-7", receipt_id=self.receipt["receipt_id"], disposition="approved")
        state = cc.case_state(self.ledger, "UW-1")
        self.assertEqual(state["disposition"], "approved")
        self.assertNotIn("verdict", state)
        payload = strict_loads(self.ledger.receipts()[0]["payload"])
        self.assertEqual(payload["verdict"], "NAME CHECK COMPLETE")

    def test_attach_rejects_unknown_unsigned_and_tampered_receipts(self):
        with self.assertRaises(ValueError):
            cc.record_event(self.ledger, "UW-1", "attach", actor="a", receipt_id="nope")
        unsigned = {k: v for k, v in self.receipt.items() if k not in ("receipt_hash", "signature", "key_id")}
        unsigned["signature"] = ""
        unsigned["receipt_hash"] = receipt.sha256_hex(receipt.canonical_json(unsigned))
        self.ledger.conn.execute(
            "UPDATE receipts SET payload=? WHERE id=?",
            (canonical_json(unsigned), self.receipt["receipt_id"]))
        self.ledger.conn.commit()
        with self.assertRaises(ValueError):
            self._attach()
        self.ledger.conn.execute(
            "UPDATE receipts SET payload=? WHERE id=?",
            (canonical_json({**self.receipt, "verdict": "COHERENT"}), self.receipt["receipt_id"]))
        self.ledger.conn.commit()
        with self.assertRaises(ValueError):
            self._attach()

    def test_attach_rejects_receipt_bound_to_other_case(self):
        with _patches():
            other = receipt.issue_receipt(self.ledger, DOMAIN, case_ref="UW-2",
                                          expected_operator="Example Services LLC")
        with self.assertRaises(ValueError):
            cc.record_event(self.ledger, "UW-1", "attach", actor="a", receipt_id=other["receipt_id"])

    def test_escalate_and_disposition_require_attach(self):
        with self.assertRaises(ValueError):
            cc.record_event(self.ledger, "UW-1", "escalate", actor="a", owner="o", reason="r")
        with self.assertRaises(ValueError):
            cc.record_event(self.ledger, "UW-1", "disposition", actor="a", disposition="d")

    def test_expired_receipt_marks_state_expired(self):
        self._attach()
        self.ledger.conn.execute(
            "UPDATE receipts SET issued_at='2026-01-01T00:00:00Z' WHERE id=?",
            (self.receipt["receipt_id"],))
        self.ledger.conn.commit()
        state = cc.case_state(self.ledger, "UW-1", now="2026-12-06T00:00:00Z")
        self.assertTrue(state["expired"])

    def test_verify_case_events_detects_tampering(self):
        self._attach()
        self.ledger.conn.execute(
            "UPDATE case_events SET reason='edited' WHERE action='attach'")
        self.ledger.conn.commit()
        result = cc.verify_case_events(self.ledger)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "record_hash_mismatch")

    def test_export_case_produces_clean_dir_verifiable_receipt(self):
        self._attach()
        cc.record_event(self.ledger, "UW-1", "escalate", actor="u1", owner="r7", reason="check")
        out = self.root / "bundle"
        exported = cc.export_case(self.ledger, "UW-1", out)
        self.assertTrue((out / "receipt.json").exists())
        self.assertTrue((out / "receipt.md").exists())
        self.assertTrue((out / "case-events.json").exists())
        self.assertTrue((out / "collector_public_key.pem").exists())
        payload = strict_loads((out / "receipt.json").read_text(encoding="utf-8"))
        pub = (out / "collector_public_key.pem").read_text(encoding="utf-8")
        self.assertTrue(receipt.verify_receipt(payload, public_key_pem=pub)["ok"])
        events = json.loads((out / "case-events.json").read_text(encoding="utf-8"))
        self.assertEqual(events["policy"]["policy_version"], cc.POLICY["policy_version"])
        self.assertEqual(len(events["events"]), 2)
        self.assertEqual(exported["expired"], False)

    def test_supersession_keeps_history(self):
        first = self._attach()
        with _patches():
            newer = receipt.issue_receipt(self.ledger, DOMAIN, case_ref="UW-1",
                                          expected_operator="Example Services LLC")
        second = cc.record_event(self.ledger, "UW-1", "attach", actor="u1", receipt_id=newer["receipt_id"])
        self.assertNotEqual(first["record_hash"], second["record_hash"])
        state = cc.case_state(self.ledger, "UW-1")
        self.assertEqual(state["attached_receipt"]["receipt_id"], newer["receipt_id"])
        self.assertEqual(state["event_count"], 2)
        self.assertTrue(cc.verify_case_events(self.ledger)["ok"])

    def test_replacement_has_no_inherited_decision_and_does_not_export_other_case(self):
        self._attach()
        first = self.receipt
        ev = cc.record_event(self.ledger, "UW-1", "disposition", actor="buyer-a",
                             receipt_id=first["receipt_id"], disposition="accepted")
        with _patches():
            unrelated = receipt.issue_receipt(self.ledger, DOMAIN, case_ref="UW-OTHER",
                                              expected_operator="Example Services LLC")
            replacement = receipt.issue_receipt(self.ledger, DOMAIN, case_ref="UW-1",
                                                expected_operator="Different LLC")
        cc.record_event(self.ledger, "UW-OTHER", "attach", actor="private-other",
                        receipt_id=unrelated["receipt_id"])
        cc.record_event(self.ledger, "UW-1", "attach", actor="underwriter",
                        receipt_id=replacement["receipt_id"])
        state = cc.case_state(self.ledger, "UW-1")
        self.assertFalse(state["check_accepted"])
        self.assertEqual(ev["receipt_hash"], first["receipt_hash"])
        self.assertEqual(state["decision_status"], "awaiting_review")
        self.assertIsNone(state["disposition"])
        self.assertEqual(state["decision_history"][0]["receipt_id"], first["receipt_id"])
        with self.assertRaisesRegex(ValueError, "current attached receipt"):
            cc.record_event(self.ledger, "UW-1", "disposition", actor="buyer-a", disposition="accepted")
        with self.assertRaisesRegex(ValueError, "current attached receipt"):
            cc.record_event(self.ledger, "UW-1", "disposition", actor="buyer-a",
                            receipt_id=first["receipt_id"], disposition="accepted")
        out = self.root / "new-format"
        cc.export_case(self.ledger, "UW-1", out)
        key = self.ledger.keys.public_key_pem()
        replay = cc.replay_archived_case(out, key, case_ref="UW-1")
        self.assertTrue(replay["ok"], replay)
        self.assertFalse(replay["check_accepted"])
        self.assertEqual(replay["decision_status"], "awaiting_review")
        self.assertEqual(replay["decision_history"], state["decision_history"])
        archive = out / "case-events.json"
        data = strict_loads(archive.read_text())
        self.assertNotIn("UW-OTHER", archive.read_text())
        self.assertEqual(data["prior_receipts"][0], first)
        # Deleting a prior but still correctly signed event or stripping the
        # archive signature must not pass as a current case export.
        for changed in (
            {**data, "events": [e for e in data["events"] if e["action"] != "disposition"]},
            {**data, "prior_receipts": []},
            {**data, "events": list(reversed(data["events"]))},
            {k: v for k, v in data.items() if k != "archive_proof"},
        ):
            archive.write_text(canonical_json(changed))
            self.assertFalse(cc.replay_archived_case(out, key, case_ref="UW-1")["ok"])

    def test_legacy_unbound_decision_is_preserved_but_not_current_acceptance(self):
        self._attach()
        now = self.receipt["issued_at"]
        previous = cc.events(self.ledger)[0]["record_hash"]
        row = dict(id="legacy-decision", case_ref="UW-1", action="disposition",
                   receipt_id=None, receipt_hash=None, actor="historical", owner=None,
                   reason=None, disposition="accepted", decided_at=None, event_at=now,
                   policy_version="buyer-control.v1", prev_hash=previous)
        digest = receipt.sha256_hex(previous + canonical_json(row))
        row.update(record_hash=digest, signature=self.ledger.keys.sign(digest),
                   key_id=self.ledger.keys.key_id())
        keys = ", ".join(row)
        marks = ", ".join("?" for _ in row)
        self.ledger.conn.execute("INSERT INTO case_events (" + keys + ") VALUES (" + marks + ")", tuple(row.values()))
        self.ledger.conn.commit()
        before = cc.events(self.ledger)
        state = cc.case_state(self.ledger, "UW-1")
        self.assertEqual(state["decision_status"], "unverified_legacy")
        self.assertFalse(state["check_accepted"])
        self.assertIsNone(state["disposition"])
        out = self.root / "legacy"
        cc.export_case(self.ledger, "UW-1", out)
        replay = cc.replay_archived_case(out, self.ledger.keys.public_key_pem())
        self.assertTrue(replay["ok"], replay)
        self.assertFalse(replay["check_accepted"])
        self.assertEqual(replay["decision_history"], state["decision_history"])
        self.assertEqual(cc.events(self.ledger), before)

    def test_cli_help_lists_case_control(self):
        with patch.object(sys, "argv", ["ledger.py", "case-control", "--help"]), \
             contextlib.redirect_stdout(io.StringIO()) as stdout:
            with self.assertRaises(SystemExit) as raised:
                cli.main()
        self.assertEqual(raised.exception.code, 0)
        self.assertIn("attach", stdout.getvalue())
        self.assertIn("replay", stdout.getvalue())

    def test_replay_dated_decision_uses_a_separate_key_and_no_ledger(self):
        self._attach()
        cc.record_event(self.ledger, "UW-1", "escalate", actor="underwriter-1",
                        owner="reviewer-7", reason="confirm the website sentence")
        cc.record_event(self.ledger, "UW-1", "disposition", actor="reviewer-7",
                        receipt_id=self.receipt["receipt_id"], disposition="accepted", decided_at=self._decision_time())
        bundle = self.root / "archive"
        cc.export_case(self.ledger, "UW-1", bundle)
        trusted = self.root / "other-operator" / "trusted.pem"
        trusted.parent.mkdir()
        trusted.write_text((bundle / "collector_public_key.pem").read_text(encoding="utf-8"), encoding="utf-8")
        empty = self.root / "empty-home"
        empty.mkdir()
        proc = subprocess.run(
            [sys.executable, str(REPO / "ledger.py"), "case-control", "UW-1", "replay",
             "--bundle", str(bundle), "--public-key", str(trusted)],
            cwd=REPO, env={**os.environ, "ESTCHECK_HOME": str(empty)},
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        body = json.loads(proc.stdout)
        self.assertTrue(body["ok"])
        self.assertEqual(body["finding"], "NAME CHECK COMPLETE")
        self.assertEqual(body["review_owner"], "reviewer-7")
        self.assertEqual(body["disposition"], "accepted")
        self.assertEqual(body["decided_at"], self._decision_time())
        self.assertEqual(body["decision_actor"], "reviewer-7")
        self.assertIn("legal_operator_identity", body["not_established"])
        self.assertTrue(body["check_accepted"])
        self.assertFalse(any(empty.iterdir()))
        tampered = json.loads((bundle / "receipt.json").read_text(encoding="utf-8"))
        tampered["verdict"] = "INSUFFICIENT EVIDENCE"
        (bundle / "receipt.json").write_text(json.dumps(tampered), encoding="utf-8")
        bad = subprocess.run(
            [sys.executable, str(REPO / "ledger.py"), "case-control", "UW-1", "replay",
             "--bundle", str(bundle), "--public-key", str(trusted)],
            cwd=REPO, env={**os.environ, "ESTCHECK_HOME": str(empty)},
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(bad.returncode, 1)
        self.assertFalse(json.loads(bad.stdout)["ok"])
        self.assertFalse(json.loads(bad.stdout)["check_accepted"])

    def test_source_outage_cannot_be_recorded_as_accepted(self):
        with patch.object(sources, "rdap", lambda d: _source("rdap", {"events": {"registration": "2020-01-01"}})), \
             patch.object(sources, "crtsh", lambda d: _source("crtsh", {"first_cert": {"not_before": "2021-01-01"}})), \
             patch.object(sources, "fetch_site", lambda d: sources.SourceResult(
                 "site", ok=False, error="timeout", fetch_method="direct", http_status=503)), \
             patch.object(sources, "wayback_latest", lambda d: _source("wayback", {})):
            issued = receipt.issue_receipt(
                self.ledger, "outage.example", case_ref="UW-OUT", expected_operator="Example Services LLC")
        self.assertEqual(issued["verdict"], "INSUFFICIENT EVIDENCE")
        cc.record_event(self.ledger, "UW-OUT", "attach", actor="underwriter-1", receipt_id=issued["receipt_id"])
        with self.assertRaisesRegex(ValueError, "cannot be recorded as an accepted result"):
            cc.record_event(self.ledger, "UW-OUT", "disposition", actor="reviewer-7", receipt_id=issued["receipt_id"], disposition="accepted")
        state = cc.case_state(self.ledger, "UW-OUT")
        self.assertEqual(state["finding"], "INSUFFICIENT EVIDENCE")
        self.assertIsNone(state["disposition"])
        self.assertFalse(state["check_accepted"])


if __name__ == "__main__":
    unittest.main()
