import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import ledger as cli
from estcheck import config, operator_review, receipt, sources
from estcheck.ledger import Ledger, SigningKeys, utcnow

REPO = Path(__file__).resolve().parents[1]
DOMAIN = "merchant.example"
CASE = "UW-0123"
OPERATOR = "Example Services LLC"


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        home = patch.object(config, "DEFAULT_HOME", self.root)
        home.start()
        self.addCleanup(home.stop)

    def _cli_issue(self, text, *, method="direct", host=DOMAIN):
        def source(name, payload, route="direct"):
            return sources.SourceResult(name, payload=payload, fetch_method=route, http_status=200)

        argv = ["ledger.py", "receipt", DOMAIN, "--case-ref", CASE, "--expected-operator", OPERATOR]
        with (
            patch.object(sys, "argv", argv),
            patch.object(sources, "rdap", lambda d: source("rdap", {"events": {"registration": "2020-01-01"}})),
            patch.object(sources, "crtsh", lambda d: source("crtsh", {"first_cert": {"not_before": "2021-01-01"}})),
            patch.object(sources, "fetch_site", lambda d: source("site", {"url": f"https://{host}", "content": text}, method)),
            patch.object(sources, "wayback_latest", lambda d: source("wayback", {})),
            contextlib.redirect_stdout(io.StringIO()) as stdout,
        ):
            cli.main()
        return json.loads(stdout.getvalue())

    def _verify_cli(self, filename, key_path):
        empty_home = self.root / "cleanroom"
        return subprocess.run(
            [sys.executable, str(REPO / "ledger.py"), "verify-receipt", str(filename), "--public-key", str(key_path)],
            env={**os.environ, "ESTCHECK_HOME": str(empty_home)},
            cwd=self.root, capture_output=True, text=True, check=False,
        )

    def test_case_receipt_and_cleanroom_verification(self):
        envelope = self._cli_issue("<p>This website is operated by Example Services LLC.</p>")
        body = envelope["case_review"]
        self.assertEqual(body["case_reference"], CASE)
        self.assertEqual(body["outcome"], "NAME CHECK COMPLETE")
        self.assertEqual(body["domain_history"]["rdap_registration"], "2020-01-01")
        self.assertEqual(body["verification_limits"]["legal_operator_identity"], "NOT VERIFIED")
        self.assertEqual(body["verification_limits"]["sanctions"], "NOT VERIFIED")
        self.assertEqual(body["verification_limits"]["settlement_beneficiary"], "NOT VERIFIED")
        self.assertEqual(body["verification_limits"]["fulfillment_capability"], "NOT VERIFIED")
        self.assertEqual(body["verification_limits"]["corporate_registry"], "NOT VERIFIED")
        with Ledger() as ledger:
            assessment = ledger.assessment(body["assessment_id"])
            self.assertEqual(body["assessment_hash"], assessment["record_hash"])
            self.assertEqual({e["record_hash"] for e in envelope["evidence"]["sources"].values()},
                             set(json.loads(assessment["evidence_record_hashes"])))
        key_path = self.root / config.KEYS_DIR / "collector_ed25519.pub.pem"
        target = self.root / "receipt.json"
        target.write_text(json.dumps(envelope))
        self.assertEqual(self._verify_cli(target, key_path).returncode, 0)
        self.assertFalse((self.root / "cleanroom").exists())

        wrong = SigningKeys(self.root / "wrong-keys")
        self.assertTrue(wrong.ensure_keypair())
        self.assertFalse(receipt.verify_receipt(envelope, public_key_pem=wrong.public_key_pem())["ok"])
        self.assertIn(CASE, receipt.render_markdown(envelope))
        with Ledger() as ledger:
            self.assertTrue(ledger.verify_receipts()["ok"])
            self.assertEqual(ledger.receipts(DOMAIN)[0]["id"], envelope["receipt_id"])
        tampered = deepcopy(envelope)
        tampered["case_review"]["case_reference"] = "UW-9999"
        target.write_text(json.dumps(tampered))
        self.assertEqual(self._verify_cli(target, key_path).returncode, 1)
        raw = json.dumps(envelope).replace('"case_reference":', '"case_reference":"UW-9999","case_reference":')
        target.write_text(raw)
        self.assertEqual(self._verify_cli(target, key_path).returncode, 1)

    def test_external_redirect_archived_and_negative_claim_abstain(self):
        text = "<p>Operated by Example Services LLC.</p>"
        for args, reason in [
            ({"text": text, "host": "different.example"}, "OUTSIDE REQUESTED DOMAIN"),
            ({"text": text, "method": "wayback-snapshot"}, "ARCHIVED"),
            ({"text": "<p>This website is not operated by Example Services LLC.</p>"}, "LIVE OBSERVED"),
        ]:
            with self.subTest(reason=reason):
                envelope = self._cli_issue(**args)
                body = envelope["case_review"]
                self.assertEqual(body["outcome"], "INSUFFICIENT EVIDENCE")
                self.assertEqual(body["website_operator"]["observed_names"], [])
                site = envelope["evidence"]["sources"]["site"]
                self.assertEqual(site["status"], reason)

    def test_discrepancy_and_ambiguous_claims_route_to_reviewer(self):
        other = "<p>Operated by Other Merchant LLC.</p>"
        discrepancy = self._cli_issue(other)["case_review"]
        ambiguous = self._cli_issue(other + "<p>Operated by Example Services LLC.</p>")["case_review"]
        self.assertEqual(discrepancy["outcome"], "REVIEW REQUIRED")
        self.assertEqual(discrepancy["website_operator"]["status"], "WEBSITE NAME DISCREPANCY")
        self.assertEqual(ambiguous["outcome"], "REVIEW REQUIRED")
        self.assertEqual(ambiguous["website_operator"]["status"], "AMBIGUOUS OPERATOR CLAIMS")

    def test_stale_observations_are_not_treated_as_current(self):
        with Ledger() as ledger:
            site = ledger.append_observation(
                DOMAIN, "site",
                {"url": "https://" + DOMAIN, "fetched_at": "2000-01-01T00:00:00Z",
                 "failure_class": "ok", "content": "<p>Operated by Example Services LLC.</p>"},
                "web", fetch_method="direct", http_status=200, observed_at=utcnow(),
            )
            assessment = ledger.store_assessment(DOMAIN, "COHERENT", {}, [site["record_hash"]])
            body = operator_review.assess(ledger, DOMAIN, CASE, OPERATOR, assessment["assessment_id"], utcnow())
        self.assertEqual(body["outcome"], "INSUFFICIENT EVIDENCE")
        self.assertEqual(body["evidence"][0]["status"], "STALE")

    def test_issuer_rejects_tampered_observation(self):
        envelope = self._cli_issue("<p>Operated by Example Services LLC.</p>")
        with Ledger() as ledger:
            ledger.conn.execute("UPDATE observations SET payload='{}' WHERE source='site'")
            ledger.conn.commit()
            with self.assertRaisesRegex(ValueError, "observation failed"):
                operator_review.assess(ledger, DOMAIN, CASE, OPERATOR, envelope["case_review"]["assessment_id"], utcnow())
