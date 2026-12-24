import json
import tempfile
import unittest
from pathlib import Path

from estcheck import attestation, config, outcomes
from estcheck.ledger import Ledger

KEY_A = "eck_outcome_key_a_1234567890"
KEY_B = "eck_outcome_key_b_1234567890"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.ledger = Ledger(self.base / "ledger.db", self.base / "keys")
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.ledger.close)
        self.ledger.add_api_key(KEY_A, "tenant-a")
        self.ledger.add_api_key(KEY_B, "tenant-b")
        self.observation = self.ledger.append_observation(
            "merchant.example", "site", {"claims": {"claimed_operator": "Merchant LLC"},
                                         "fetched_at": config.utcnow()},
            "web", fetch_method="direct", http_status=200)

    def attest(self, issuer="merchant.example", subject="merchant.example",
               assertion_type=None):
        return attestation.issue(
            self.ledger, issuer=issuer, subject=subject,
            assertion_type=assertion_type or attestation.TYPE_ENTITY_REPRESENTATION,
            scope={"legal_name": "Merchant LLC"}, evidence_refs=[self.observation["id"]])

    def submit(self, key=KEY_A, **kwargs):
        params = dict(subject="merchant.example", outcome_type="order_confirmed",
                      detail="Order ORD-1 was confirmed by the merchant")
        params.update(kwargs)
        return outcomes.submit_outcome(self.ledger, key, **params)


class OutcomeTests(Base):
    def test_self_reported_outcome_is_not_public_and_duplicates_are_rejected(self):
        first = self.submit(idempotency_key="order-1")
        self.assertEqual(first["provenance_level"], outcomes.SELF_REPORTED)
        self.assertFalse(first["public_claim_allowed"])
        replay = self.submit(idempotency_key="order-1")
        self.assertTrue(replay.get("idempotent_replay"))
        self.assertEqual(replay["outcome_id"], first["outcome_id"])
        with self.assertRaises(outcomes.OutcomeConflict) as caught:
            self.submit()
        self.assertEqual(caught.exception.existing_id, first["outcome_id"])
        with self.assertRaises(outcomes.OutcomeConflict):
            self.submit(key=KEY_B)
        self.assertEqual(outcomes.list_outcomes(self.ledger, public_only=True), [])

    def test_conflicting_idempotency_reuse_is_rejected(self):
        first = self.submit(idempotency_key="fixed")
        with self.assertRaises(outcomes.OutcomeConflict) as caught:
            self.submit(idempotency_key="fixed", detail="A different claim")
        self.assertEqual(caught.exception.existing_id, first["outcome_id"])

    def test_payment_credentials_are_never_accepted(self):
        with self.assertRaises(outcomes.OutcomeError):
            self.submit(detail="paid with card number 4242 4242 4242 4242")
        with self.assertRaises(outcomes.OutcomeError):
            self.submit(detail="api_key=abcdef123456")

    def test_unsupported_provenance_is_downgraded_not_trusted(self):
        result = self.submit(asserted_provenance=outcomes.PROVIDER_CONFIRMED)
        self.assertEqual(result["provenance_level"], outcomes.UNVERIFIED)
        self.assertFalse(result["public_claim_allowed"])
        self.assertIn("no attestation", result["downgrade_reason"])

    def test_provider_attestation_supports_confirmation(self):
        issued = self.attest()
        result = self.submit(asserted_provenance=outcomes.PROVIDER_CONFIRMED,
                             attestation_id=issued["id"],
                             detail="Merchant confirmed order ORD-2")
        self.assertEqual(result["provenance_level"], outcomes.PROVIDER_CONFIRMED)
        self.assertTrue(result["public_claim_allowed"])
        public = outcomes.list_outcomes(self.ledger, public_only=True)
        self.assertEqual(len(public), 1)
        self.assertEqual(public[0]["outcome_id"], result["outcome_id"])

    def test_independent_attestation_cannot_claim_provider_confirmation(self):
        issued = self.attest(issuer="auditor.example", subject="merchant.example")
        result = self.submit(asserted_provenance=outcomes.PROVIDER_CONFIRMED,
                             attestation_id=issued["id"],
                             detail="An auditor reported the order")
        self.assertEqual(result["provenance_level"], outcomes.UNVERIFIED)
        self.assertIn("not issued by the subject", result["downgrade_reason"])

    def test_attestation_for_a_different_subject_is_not_confirmation(self):
        issued = self.attest(issuer="other.example", subject="other.example")
        result = self.submit(asserted_provenance=outcomes.PROVIDER_CONFIRMED,
                             attestation_id=issued["id"],
                             detail="Other entity confirmed order")
        self.assertEqual(result["provenance_level"], outcomes.UNVERIFIED)
        self.assertIn("different subject", result["downgrade_reason"])

    def test_revoked_attestation_does_not_confirm(self):
        issued = self.attest()
        attestation.revoke(self.ledger, issued["id"], "withdrawn")
        result = self.submit(asserted_provenance=outcomes.PROVIDER_CONFIRMED,
                             attestation_id=issued["id"],
                             detail="Merchant confirmed a withdrawn order")
        self.assertEqual(result["provenance_level"], outcomes.UNVERIFIED)

    def test_confirmation_and_dispute_events_change_effective_level(self):
        issued = self.attest()
        recorded = self.submit(detail="Provider confirmed order ORD-3")
        confirmed = outcomes.record_outcome_event(
            self.ledger, recorded["outcome_id"], "confirmed", api_key=KEY_A,
            actor="merchant-ops", attestation_id=issued["id"])
        self.assertEqual(confirmed["provenance_level"], outcomes.PROVIDER_CONFIRMED)
        self.assertTrue(confirmed["public_claim_allowed"])
        disputed = outcomes.record_outcome_event(
            self.ledger, recorded["outcome_id"], "disputed", api_key=KEY_B,
            actor="buyer-ops")
        self.assertEqual(disputed["provenance_level"], outcomes.DISPUTED)
        self.assertEqual(disputed["status"], outcomes.STATUS_DISPUTED)
        self.assertFalse(disputed["public_claim_allowed"])
        self.assertEqual(outcomes.list_outcomes(self.ledger, public_only=True), [])

    def test_confirmation_requires_a_matching_attestation(self):
        recorded = self.submit(detail="Order ORD-4")
        with self.assertRaises(outcomes.OutcomeError):
            outcomes.record_outcome_event(
                self.ledger, recorded["outcome_id"], "confirmed", api_key=KEY_A,
                actor="buyer")
        other = self.attest(issuer="other.example", subject="other.example")
        with self.assertRaises(outcomes.OutcomeError):
            outcomes.record_outcome_event(
                self.ledger, recorded["outcome_id"], "confirmed", api_key=KEY_A,
                actor="buyer", attestation_id=other["id"])

    def test_unknown_outcome_type_is_rejected(self):
        with self.assertRaises(outcomes.OutcomeError):
            self.submit(outcome_type="made_up_outcome")

    def test_outcome_is_signed_and_chain_stays_valid(self):
        result = self.submit()
        row = self.ledger.conn.execute(
            "SELECT payload FROM commercial_outcomes WHERE id=?",
            (result["outcome_id"],)).fetchone()
        payload = json.loads(row["payload"])
        self.assertTrue(payload["signature"])
        self.assertEqual(payload["key_id"], self.ledger.keys.key_id())
        self.assertTrue(self.ledger.verify_chain()["ok"])

    def test_list_outcomes_filters_by_subject(self):
        self.submit(detail="Subject order")
        self.ledger.append_observation("other.example", "site", {"claims": {}}, "web",
                                       fetch_method="direct", http_status=200)
        outcomes.submit_outcome(self.ledger, KEY_A, "other.example", "order_confirmed",
                                "Other subject order")
        self.assertEqual(len(outcomes.list_outcomes(self.ledger, "merchant.example")), 1)
        self.assertEqual(len(outcomes.list_outcomes(self.ledger)), 2)


if __name__ == "__main__":
    unittest.main()
