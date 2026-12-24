import json
import os
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent.parent))

from estcheck import config, mcp_server, receipt
from estcheck.api import App
from estcheck.ledger import Ledger, SigningKeys, canonical_json, sha256_hex


class ReceiptTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ["ESTCHECK_HOME"] = self.tmp.name
        config.DEFAULT_HOME = Path(self.tmp.name)
        self.ledger = Ledger(db_path=Path(self.tmp.name) / "ledger.db")
        self.addCleanup(self.ledger.close)

    def _obs(self, domain, source, payload, quality="registry"):
        return self.ledger.append_observation(domain, source, payload, quality,
                                              fetch_method="direct", http_status=200)

    def _seed_coherent(self, domain="target.com"):
        self._obs(domain, "rdap", {"domain": domain, "events": {"registration": "1995-08-14T00:00:00Z"},
                                   "registrar": "MarkMonitor", "nameservers": ["ns1.example.com"]})
        self._obs(domain, "site", {"domain": domain, "url": "https://" + domain, "status": 200, "content": "<html></html>",
                                   "claims": {"claimed_founding_year": "1961"}}, quality="web")

    def _seed_incoherent(self, domain="perfectgift.com"):
        self._obs(domain, "rdap", {"domain": domain, "events": {"registration": "2020-06-01T00:00:00Z"},
                                   "registrar": "GoDaddy", "nameservers": ["ns1.example.com"]})
        self._obs(domain, "site", {"domain": domain, "url": "https://" + domain, "status": 200, "content": "<html></html>",
                                   "claims": {"claimed_founding_year": "2030"}}, quality="web")

    def test_receipt_omits_local_anchor_destinations(self):
        self._seed_coherent()
        self.ledger.add_anchor(self.ledger.chain_head(), self.ledger.last_record()["record_hash"],
                               ["local-git:/private/workspace/anchor", "ots:pending"])
        r = receipt.issue_receipt(self.ledger, "target.com")
        self.assertNotIn("/private/workspace", canonical_json(r))
        self.assertEqual(r["evidence"]["last_anchor"]["chain_head"], 2)

    def test_signature_not_independent_timestamp(self):
        self._seed_coherent()
        r = receipt.issue_receipt(self.ledger, "target.com")
        witness = receipt.verify_receipt(r, public_key_pem=self.ledger.keys.public_key_pem())
        self.assertTrue(witness["ok"])
        self.assertEqual(witness["independent_timestamp"], "NOT ESTABLISHED")
        self.assertIn("not independently timestamped", receipt.render_markdown(r))

    def test_signing_failure_does_not_store_unsigned_receipt(self):
        with patch.object(self.ledger.keys, "sign", return_value=""):
            with self.assertRaises(receipt.ReceiptSigningUnavailable):
                receipt.issue_receipt(self.ledger, "target.com")
        self.assertEqual(self.ledger.receipts(), [])

    def test_attributed_key_matches_supplied_public_key(self):
        r = receipt.issue_receipt(self.ledger, "target.com")
        pub = self.ledger.keys.public_key_pem()
        self.assertFalse(receipt.verify_receipt({**r, "key_id": "arbitrary"}, public_key_pem=pub)["ok"])
        self.assertFalse(receipt.verify_receipt(r, public_key_pem="invalid public key")["ok"])

    def test_source_outage_does_not_assess_continuity_or_contradictions(self):
        self._obs("example.com", "rdap", {"error": "source unavailable"})
        r = receipt.issue_receipt(self.ledger, "example.com")
        elements = {e["element"]: e["status"] for e in r["elements"]}
        self.assertEqual(elements["domain_continuity"], receipt.NOT_VERIFIED)
        self.assertEqual(elements["material_contradictions"], receipt.NOT_VERIFIED)

    def test_receipt_structure_and_signature(self):
        self._seed_coherent()
        r = receipt.issue_receipt(self.ledger, "target.com")
        self.assertEqual(r["verdict"], config.VERDICT_COHERENT)
        self.assertEqual([e["element"] for e in r["elements"]], list(receipt.ELEMENT_NAMES))
        self.assertEqual(r["evidence"]["methodology_version"], config.METHODOLOGY_VERSION)
        self.assertEqual(r["schema_version"], config.RECEIPT_SCHEMA_VERSION)
        self.assertIn("does not guarantee", r["disclaimer"])
        self.assertTrue(r["signature"])
        self.assertTrue(r["key_id"])
        res = receipt.verify_receipt(r, ledger=self.ledger)
        self.assertTrue(res["ok"], res)
        pub = self.ledger.keys.public_key_pem()
        res_ext = receipt.verify_receipt(r, public_key_pem=pub)
        self.assertTrue(res_ext["ok"], res_ext)
        self.assertEqual(res_ext["key_source"], "external_public_key")

    def test_receipt_tamper_detected(self):
        self._seed_coherent()
        r = receipt.issue_receipt(self.ledger, "target.com")
        bad = dict(r)
        bad["verdict"] = config.VERDICT_INCOHERENT
        res = receipt.verify_receipt(bad, ledger=self.ledger)
        self.assertFalse(res["ok"])
        self.assertEqual(res["reason"], "receipt_hash_mismatch")
        bad_sig = dict(r)
        bad_sig["signature"] = ("00" if not r["signature"].startswith("00") else "11") + r["signature"][2:]
        res2 = receipt.verify_receipt(bad_sig, ledger=self.ledger)
        self.assertFalse(res2["ok"])
        self.assertEqual(res2["reason"], "signature_invalid")

    def test_insufficient_receipt_prints_not_verified(self):
        r = receipt.issue_receipt(self.ledger, "unseen-example.com")
        self.assertEqual(r["verdict"], config.VERDICT_INSUFFICIENT)
        statuses = {e["element"]: e["status"] for e in r["elements"]}
        self.assertEqual(statuses["settlement_beneficiary_status"], receipt.NOT_VERIFIED)
        self.assertEqual(statuses["fulfillment_capability_status"], receipt.NOT_VERIFIED)
        self.assertEqual(statuses["domain_continuity"], receipt.NOT_VERIFIED)
        self.assertEqual(statuses["legal_identity_corroboration"], receipt.NOT_VERIFIED)
        self.assertEqual(statuses["material_contradictions"], receipt.NOT_VERIFIED)
        md = receipt.render_markdown(r)
        self.assertIn("NOT VERIFIED", md)
        self.assertIn(r["disclaimer"], md)
        self.assertIn(r["receipt_id"], md)

    def test_incoherent_receipt_marks_contradiction(self):
        self._seed_incoherent()
        r = receipt.issue_receipt(self.ledger, "perfectgift.com")
        self.assertEqual(r["verdict"], config.VERDICT_INCOHERENT)
        statuses = {e["element"]: e["status"] for e in r["elements"]}
        self.assertEqual(statuses["legal_identity_corroboration"], "CONTRADICTED")
        self.assertEqual(statuses["material_contradictions"], "OBSERVED")
        self.assertTrue(receipt.verify_receipt(r, ledger=self.ledger)["ok"])

    def test_receipts_stored_append_only_and_verifiable(self):
        self._seed_coherent()
        r1 = receipt.issue_receipt(self.ledger, "target.com")
        r2 = receipt.issue_receipt(self.ledger, "target.com")
        stored = self.ledger.receipts("target.com")
        self.assertEqual(len(stored), 2)
        self.assertEqual({s["id"] for s in stored}, {r1["receipt_id"], r2["receipt_id"]})
        res = self.ledger.verify_receipts()
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["checked"], 2)

    def test_stored_fdic_miss_stays_a_contradiction_on_read(self):
        from estcheck import engine
        domain = "perfectgift.com"
        self._obs(domain, "rdap", {"domain": domain, "events": {"registration": "2018-01-01T00:00:00Z"}})
        self._obs(domain, "site", {"claims": {"claimed_issuer": "Sutton Bank"}}, quality="web")
        self._obs(domain, "fdic", {"query": "Sutton Bank", "found": False, "matches": []}, quality="registry")
        verdict = engine.verify_domain(self.ledger, domain)
        self.assertEqual(verdict["verdict"], config.VERDICT_INCOHERENT)
        self.assertTrue(any(s["signal"] == "issuer_not_in_fdic" for s in verdict["signals"]))
        issued = receipt.issue_receipt(self.ledger, domain)
        statuses = {e["element"]: e["status"] for e in issued["elements"]}
        self.assertEqual(statuses["material_contradictions"], "OBSERVED")
        self.assertEqual(statuses["legal_identity_corroboration"], receipt.NOT_VERIFIED)
        self.assertEqual(statuses["sanctions_screening"], receipt.NOT_VERIFIED)
        self.assertEqual(statuses["corporate_registry"], receipt.NOT_VERIFIED)

    def test_fdic_name_match_is_not_legal_identity(self):
        from estcheck import engine
        domain = "perfectgift.com"
        self._obs(domain, "rdap", {"domain": domain, "events": {"registration": "2018-01-01T00:00:00Z"}})
        self._obs(domain, "site", {"claims": {"claimed_issuer": "Sutton Bank"}}, quality="web")
        self._obs(domain, "fdic", {"query": "Sutton Bank", "found": True,
                                   "matches": [{"name": "Sutton Bank", "cert": "5962", "state": "OH", "active": "1"}]})
        verdict = engine.verify_domain(self.ledger, domain)
        self.assertTrue(any(s["signal"] == "verified_issuer" for s in verdict["signals"]))
        self.assertNotEqual(verdict["verdict"], config.VERDICT_INCOHERENT)
        issued = receipt.issue_receipt(self.ledger, domain)
        legal = next(e for e in issued["elements"] if e["element"] == "legal_identity_corroboration")
        self.assertEqual(legal["status"], receipt.NOT_VERIFIED)
        self.assertIn("not legal-identity corroboration", legal["detail"])

    def test_recovered_source_is_not_still_unavailable(self):
        from estcheck import engine
        domain = "example.com"
        self._obs(domain, "crtsh", {"error": "crtsh unavailable: timeout"}, quality="log")
        self.assertIn("source unavailable: crtsh", engine.verify_domain(self.ledger, domain)["unverified"])
        self._obs(domain, "crtsh", {"domain": domain, "cert_count": 1, "issuers": ["LE"]}, quality="log")
        self.assertNotIn("source unavailable: crtsh", engine.verify_domain(self.ledger, domain)["unverified"])

    def test_receipt_hash_is_deterministic_over_content(self):
        self._seed_coherent()
        r = receipt.issue_receipt(self.ledger, "target.com")
        unsigned = {k: v for k, v in r.items() if k not in ("receipt_hash", "signature", "key_id")}
        self.assertEqual(sha256_hex(canonical_json(unsigned)), r["receipt_hash"])

    def test_committed_sample_receipts_match_their_hash_and_reject_edits(self):
        sample_dir = Path(__file__).resolve().parents[1] / "examples" / "sample-ledger"
        paths = sorted(sample_dir.glob("*.receipt.json"))
        self.assertEqual([path.name for path in paths], [
            "acme-payments.example.receipt.json",
        ])
        pub_pem = (sample_dir / "collector_public_key.pem").read_text(encoding="utf-8")
        wrong = SigningKeys(Path(self.tmp.name) / "wrong-keys")
        self.assertTrue(wrong.ensure_keypair())
        for path in paths:
            raw = json.loads(path.read_text(encoding="utf-8"))
            verified = receipt.verify_receipt(raw, public_key_pem=pub_pem)
            self.assertTrue(verified["ok"], verified)
            untouched = receipt.verify_receipt(raw)
            self.assertEqual(untouched.get("reason"), "no_verification_key", path.name)
            mismatched = receipt.verify_receipt(raw, public_key_pem=wrong.public_key_pem())
            self.assertEqual(mismatched["reason"], "key_id_mismatch", path.name)
            tampered = deepcopy(raw)
            tampered["verdict"] = "CHANGED"
            edited = receipt.verify_receipt(tampered)
            self.assertFalse(edited["ok"])
            self.assertEqual(edited["reason"], "receipt_hash_mismatch")

    def test_stored_fdic_miss_matches_on_api_and_mcp(self):
        domain = "stored-fdic.example"
        self._obs(domain, "rdap", {"domain": domain, "events": {"registration": "2018-01-01T00:00:00Z"}})
        self._obs(domain, "site", {"claims": {"claimed_issuer": "Sutton Bank"}}, quality="web")
        self._obs(domain, "fdic", {"query": "Sutton Bank", "found": False, "matches": []}, quality="registry")
        self.assertEqual(len(self.ledger.observations(domain=domain)), 3)
        self.ledger.add_api_key("read-path-key", "read path", rate_limit_per_minute=10)
        app = App()
        self.addCleanup(app.ledger.close)
        status, body = app.check(domain, api_key="read-path-key", endpoint="/v1/check")
        self.assertEqual(status, 200)
        self.assertEqual(body["verdict"], config.VERDICT_INCOHERENT)
        self.assertTrue(any(s["signal"] == "issuer_not_in_fdic" for s in body["signals"]))
        self.assertNotIn("source unavailable: fdic", body["unverified"])
        mcp_body = mcp_server.counterparty_payload(domain)
        self.assertEqual(mcp_body["verdict"], body["verdict"])
        self.assertEqual(
            [s["signal"] for s in mcp_body["signals"]],
            [s["signal"] for s in body["signals"]],
        )


if __name__ == "__main__":
    unittest.main()
