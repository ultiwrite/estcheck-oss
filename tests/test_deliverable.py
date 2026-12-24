import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from estcheck import api, config, deliverable, observation, propositions
from estcheck.ledger import Ledger

PRICING = ("<h2>Pricing</h2><table><tr><th>Plan</th><th>Price</th><th>Billing</th></tr>"
           "<tr><td>Growth</td><td>$99</td><td>per month, billed annually</td></tr></table>"
           "<h2>Refunds</h2><ul><li>Refunds are available within 30 days of purchase.</li></ul>")
SECRET_TEXT = "Internal escalation contact: jane.doe@example.com, direct line 555-0100."


class DeliverableCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ["ESTCHECK_HOME"] = self.tmp.name
        config.DEFAULT_HOME = Path(self.tmp.name)
        self.ledger = Ledger(db_path=Path(self.tmp.name) / "ledger.db")
        self.addCleanup(self.ledger.close)
        self.path = Path(self.tmp.name) / "pack.jsonl"

    def store(self, domain="example.com"):
        record = observation.content_record(PRICING, assertions=[])
        row = self.ledger.append_observation(
            domain, "surface:pricing",
            {"surface_type": "pricing", "status": 200,
             "content_digest": record["raw_digest"]},
            evidence_quality="web", provenance_class=config.PROVENANCE_LIVE,
            fetch_method="https", http_status=200, observed_at="2026-12-13T01:00:00Z")
        self.ledger.store_content(row["id"], record)
        self.ledger.store_propositions(
            row["id"], domain,
            propositions.extract(PRICING, domain=domain, surface_type="pricing",
                                 retrieved_at="2026-12-13T01:00:00Z"))
        return row


class TestDeliverable(DeliverableCase):
    def test_the_pack_contains_propositions_and_a_signed_manifest(self):
        self.store()
        payload = deliverable.build(self.ledger, domains=["example.com"])
        self.assertGreaterEqual(payload["record_count"], 2)
        self.assertEqual(payload["covered_domains"], ["example.com"])
        self.assertIn("manifest", payload)
        self.assertTrue(payload["manifest"]["signature"])
        self.assertEqual(payload["manifest"]["record_count"], payload["record_count"])

    def test_a_delivered_file_verifies_against_the_issuer_key(self):
        self.store()
        deliverable.write_jsonl(deliverable.build(self.ledger, domains=["example.com"]),
                                self.path)
        result = deliverable.verify(self.path, self.ledger.keys.public_key_pem())
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["digest_matches"])
        self.assertIn("does_not_establish", result)

    def test_an_edited_record_is_detected(self):
        self.store()
        deliverable.write_jsonl(deliverable.build(self.ledger, domains=["example.com"]),
                                self.path)
        lines = self.path.read_text().splitlines()
        edited = []
        changed = False
        for line in lines:
            item = json.loads(line)
            if item.get("kind") == "proposition" and not changed:
                item["object"] = {"amount": 1.0, "currency": "USD", "period": "month"}
                changed = True
                edited.append(json.dumps(item, sort_keys=True))
            else:
                edited.append(line)
        self.path.write_text("\n".join(edited) + "\n")
        result = deliverable.verify(self.path, self.ledger.keys.public_key_pem())
        self.assertFalse(result["ok"])
        self.assertFalse(result["digest_matches"])

    def test_a_delivered_file_does_not_verify_under_another_key(self):
        self.store()
        deliverable.write_jsonl(deliverable.build(self.ledger, domains=["example.com"]),
                                self.path)
        other = Ledger(db_path=Path(self.tmp.name) / "other.db",
                       keys_dir=Path(self.tmp.name) / "other-keys")
        self.addCleanup(other.close)
        result = deliverable.verify(self.path, other.keys.public_key_pem())
        self.assertFalse(result["ok"])

    def test_conditions_and_limitations_travel_with_the_record(self):
        self.store()
        payload = deliverable.build(self.ledger, domains=["example.com"])
        price = next(record for record in payload["records"]
                     if record["predicate"] == propositions.PRED_PRICE)
        self.assertEqual(price["object"]["period"], "month")
        self.assertTrue(price["conditions"])
        self.assertTrue(price["limitations"])
        self.assertEqual(price["evidentiary_status"], propositions.STATUS_FIRST_PARTY)

    def test_the_pack_states_what_it_cannot_establish(self):
        self.store()
        payload = deliverable.build(self.ledger, domains=["example.com"])
        joined = " ".join(payload["limitations"])
        for phrase in ("first-party", "not evidence that the condition does not exist",
                       "does not establish the truth"):
            self.assertIn(phrase, joined.replace("it does not establish", "does not establish"))

    def test_an_unobserved_domain_returns_an_explicit_gap(self):
        self.store()
        payload = deliverable.build(self.ledger, domains=["example.com", "never-observed.com"])
        self.assertEqual(payload["domains_without_evidence"], ["never-observed.com"])
        self.assertNotIn("never-observed.com", payload["covered_domains"])

    def test_a_predicate_filter_narrows_the_pack(self):
        self.store()
        payload = deliverable.build(self.ledger, domains=["example.com"],
                                    predicate=propositions.PRED_REFUND)
        self.assertEqual({record["predicate"] for record in payload["records"]},
                         {propositions.PRED_REFUND})

    def test_the_pack_excludes_retained_page_text(self):
        record = observation.content_record(PRICING + SECRET_TEXT, assertions=[])
        row = self.ledger.append_observation(
            "example.com", "surface:terms",
            {"surface_type": "terms", "status": 200, "content_digest": record["raw_digest"]},
            evidence_quality="web", provenance_class=config.PROVENANCE_LIVE,
            fetch_method="https", http_status=200, observed_at="2026-12-13T01:00:00Z")
        self.ledger.store_content(row["id"], record)
        self.ledger.store_propositions(
            row["id"], "example.com",
            propositions.extract(SECRET_TEXT, domain="example.com", surface_type="terms",
                                 retrieved_at="2026-12-13T01:00:00Z"))
        deliverable.write_jsonl(deliverable.build(self.ledger, domains=["example.com"]),
                                self.path)
        text = self.path.read_text()
        self.assertNotIn("jane.doe@example.com", text)
        self.assertNotIn("555-0100", text)


class TestOfferCatalog(unittest.TestCase):
    def test_the_catalog_is_machine_readable_and_labels_prices_as_hypotheses(self):
        status, body = api.App().offers()
        self.assertEqual(status, 200)
        self.assertGreaterEqual(len(body["offers"]), 3)
        for offer in body["offers"]:
            self.assertIn("pricing_hypothesis", offer)
            self.assertIn("validation_status", offer["pricing_hypothesis"])
            self.assertIn("readiness", offer)
        self.assertTrue(body["retrieval"]["prices_are_hypotheses"])
        self.assertIn("no buyer contacted", " ".join(body["distribution"]["known_gaps"]))

    def test_no_offer_claims_a_customer(self):
        status, body = api.App().offers()
        text = json.dumps(body).lower()
        for forbidden in ("customers:", "revenue:", "order confirmed"):
            self.assertNotIn(forbidden, text)


if __name__ == "__main__":
    unittest.main()


class VerificationShapeTests(unittest.TestCase):
    """A buyer can be handed either shape, and both must verify."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        import os
        self._previous_home = os.environ.get("ESTCHECK_HOME")
        self._previous_default = config.DEFAULT_HOME
        os.environ["ESTCHECK_HOME"] = str(base)
        config.DEFAULT_HOME = base
        self.addCleanup(self._restore_home)
        self.ledger = Ledger(base / "ledger.db", base / "keys")
        self.addCleanup(self.ledger.close)
        self.ledger.append_observation(
            "one.example", "surface:terms", {"content_digest": "a"}, "web",
            fetch_method="https", http_status=200, observed_at="2026-12-13T06:00:00Z")
        self.ledger.store_propositions("obs-1", "one.example", [{
            "subject": "one.example", "predicate": "refund_window",
            "object": {"available": True, "days": 30}, "conditions": [], "exceptions": [],
            "geography": [], "temporal": {"observed_at": "2026-12-13T06:00:00Z"},
            "source": "surface:terms",
            "extraction_method": {"method": "test", "version": 1},
            "evidentiary_status": "first_party_claimed", "limitations": []}])
        self.payload = deliverable.build(self.ledger, domains=["one.example"])
        self.public_pem = self.ledger.keys.public_key_pem() if hasattr(
            self.ledger.keys, "public_key_pem") else None

    def _restore_home(self):
        import os
        config.DEFAULT_HOME = self._previous_default
        if self._previous_home is None:
            os.environ.pop("ESTCHECK_HOME", None)
        else:
            os.environ["ESTCHECK_HOME"] = self._previous_home

    def _write(self, name, write):
        path = Path(self.tmp.name) / name
        write(path)
        return path

    def test_jsonl_and_json_both_verify_to_the_same_answer(self):
        if self.public_pem is None:
            self.skipTest("no exported public key on this fixture")
        jsonl = self._write("d.jsonl",
                            lambda p: deliverable.write_jsonl(self.payload, p))
        import json as json_mod
        single = self._write("d.json", lambda p: p.write_text(
            json_mod.dumps(self.payload, indent=1, ensure_ascii=False) + "\n"))
        first = deliverable.verify(jsonl, self.public_pem)
        second = deliverable.verify(single, self.public_pem)
        self.assertEqual(first["ok"], second["ok"])
        self.assertEqual(first["record_count"], second["record_count"])
        self.assertTrue(second["ok"])


class UnsignedIsNotTamperedTests(unittest.TestCase):
    """A restored ledger can verify but not sign, and must say so."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        import os
        self._previous_home = os.environ.get("ESTCHECK_HOME")
        self._previous_default = config.DEFAULT_HOME
        os.environ["ESTCHECK_HOME"] = str(base)
        config.DEFAULT_HOME = base
        self.addCleanup(self._restore_home)

    def _restore_home(self):
        import os
        config.DEFAULT_HOME = self._previous_default
        if self._previous_home is None:
            os.environ.pop("ESTCHECK_HOME", None)
        else:
            os.environ["ESTCHECK_HOME"] = self._previous_home

    def test_an_environment_with_only_a_public_key_does_not_claim_to_have_signed(self):
        base = Path(self.tmp.name)
        signer = Ledger(base / "signer.db", base / "signer-keys")
        self.addCleanup(signer.close)
        signer.append_observation(
            "one.example", "surface:terms", {"content_digest": "a"}, "web",
            fetch_method="https", http_status=200, observed_at="2026-12-13T06:00:00Z")
        signer.store_propositions("obs-1", "one.example", [{
            "subject": "one.example", "predicate": "refund_window",
            "object": {"available": True, "days": 30}, "conditions": [], "exceptions": [],
            "geography": [], "temporal": {"observed_at": "2026-12-13T06:00:00Z"},
            "source": "surface:terms",
            "extraction_method": {"method": "test", "version": 1},
            "evidentiary_status": "first_party_claimed", "limitations": []}])
        keyring = signer.public_keyring_document()

        verifier = Ledger(base / "verifier.db", base / "verifier-keys")
        self.addCleanup(verifier.close)
        verifier.install_public_keyring(keyring)
        self.assertTrue(verifier.keys.existing_key_id())
        self.assertFalse(verifier.keys._signing_capable())

        payload = deliverable.build(verifier, domains=["one.example"])
        self.assertFalse(payload["manifest"]["signed"])
        self.assertIn("unsigned", payload["manifest"]["signing_unavailable"])
        self.assertEqual(payload["manifest_signature"], "")

    def test_the_verifier_says_unsigned_rather_than_accusing_tampering(self):
        base = Path(self.tmp.name)
        ledger = Ledger(base / "ledger.db", base / "keys")
        self.addCleanup(ledger.close)
        ledger.append_observation(
            "one.example", "surface:terms", {"content_digest": "a"}, "web",
            fetch_method="https", http_status=200, observed_at="2026-12-13T06:00:00Z")
        ledger.store_propositions("obs-1", "one.example", [{
            "subject": "one.example", "predicate": "refund_window",
            "object": {"available": True, "days": 30}, "conditions": [], "exceptions": [],
            "geography": [], "temporal": {"observed_at": "2026-12-13T06:00:00Z"},
            "source": "surface:terms",
            "extraction_method": {"method": "test", "version": 1},
            "evidentiary_status": "first_party_claimed", "limitations": []}])
        payload = deliverable.build(ledger, domains=["one.example"])
        payload["manifest_signature"] = ""
        payload["manifest"]["signature"] = ""
        path = base / "unsigned.jsonl"
        deliverable.write_jsonl(payload, path)
        result = deliverable.verify(path, ledger.keys.public_key_pem())
        self.assertFalse(result["ok"])
        self.assertFalse(result["signature"]["present"])
        self.assertIn("no signature at all", result["reason"])
        self.assertNotIn("edited after signing", result["reason"])
