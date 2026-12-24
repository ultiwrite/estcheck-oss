import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from estcheck import attestation, config, delegation
from estcheck.ledger import Ledger


class AttestationTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ["ESTCHECK_HOME"] = self.tmp.name
        config.DEFAULT_HOME = Path(self.tmp.name)
        self.ledger = Ledger(db_path=Path(self.tmp.name) / "ledger.db")
        self.addCleanup(self.ledger.close)
        self.obs = self.ledger.append_observation(
            "example.com", "rdap", {"domain": "example.com"}, "registry")

    def issue(self, **overrides):
        params = dict(issuer="example.com", subject="example.com",
                      assertion_type=attestation.TYPE_AFFILIATION,
                      scope={"affiliation": "example-partner"},
                      evidence_refs=[self.obs["id"]])
        params.update(overrides)
        return attestation.issue(self.ledger, **params)


class TestAttestationLifecycle(AttestationTestCase):
    def test_issue_and_verify(self):
        record = self.issue()
        check = attestation.verify(record, ledger=self.ledger)
        self.assertTrue(check["ok"])
        self.assertTrue(check["signature_valid"])
        self.assertTrue(check["issuer_authenticated"])
        self.assertFalse(check["issuer_is_signer"])
        self.assertIn("not independent verification", check["trust_note"])
        self.assertIn("the truth of the asserted fact", check["does_not_establish"])

    def test_unknown_type_and_missing_evidence_are_refused(self):
        with self.assertRaises(ValueError):
            self.issue(assertion_type="trust_me")
        with self.assertRaises(ValueError):
            self.issue(evidence_refs=[])
        with self.assertRaises(ValueError):
            self.issue(scope={})

    def test_tampered_scope_fails_record_hash(self):
        record = self.issue()
        tampered = dict(record, scope={"affiliation": "someone-else"})
        check = attestation.verify(tampered, ledger=self.ledger)
        self.assertFalse(check["ok"])
        self.assertFalse(check["record_hash_valid"])
        self.assertTrue(any("statement hash" in p for p in check["problems"]))

    def test_wrong_signing_key_fails(self):
        record = self.issue()
        other_dir = Path(self.tmp.name) / "otherkeys"
        other_dir.mkdir()
        other = Ledger(db_path=Path(self.tmp.name) / "other.db", keys_dir=other_dir)
        self.addCleanup(other.close)
        check = attestation.verify(record, ledger=other)
        self.assertFalse(check["ok"])
        self.assertFalse(check["signature_valid"])

    def test_expired_attestation_is_not_ok(self):
        record = self.issue(issued_at="2026-01-01T00:00:00Z",
                            effective_from="2026-01-01T00:00:00Z",
                            expires_at="2026-06-01T00:00:00Z")
        check = attestation.verify(record, ledger=self.ledger, at="2026-12-12T00:00:00Z")
        self.assertFalse(check["ok"])
        self.assertEqual(check["temporal_status"], "expired")

    def test_not_yet_effective_attestation_is_not_ok(self):
        record = self.issue(effective_from="2027-01-01T00:00:00Z")
        check = attestation.verify(record, ledger=self.ledger, at="2026-12-12T00:00:00Z")
        self.assertFalse(check["ok"])
        self.assertEqual(check["temporal_status"], "not_yet_effective")

    def test_revocation_is_signed_and_terminal(self):
        record = self.issue()
        revocation = attestation.revoke(self.ledger, record["id"], "counterparty withdrew it")
        self.assertEqual(revocation["assertion_type"], attestation.TYPE_REVOCATION)
        check = attestation.verify(self.ledger.attestation(record["id"]), ledger=self.ledger)
        self.assertFalse(check["ok"])
        self.assertTrue(check["revoked"])
        with self.assertRaises(ValueError):
            attestation.revoke(self.ledger, record["id"], "again")

    def test_correction_links_and_supersedes(self):
        original = self.issue()
        corrected = attestation.correct(
            self.ledger, original["id"],
            scope={"affiliation": "corrected-partner"},
            evidence_refs=[self.obs["id"]], reason="counterparty corrected the name")
        self.assertEqual(corrected["correction_of"], original["id"])
        stored = self.ledger.attestation(original["id"])
        self.assertEqual(stored["status"], attestation.STATUS_CORRECTED)
        self.assertFalse(attestation.verify(stored, ledger=self.ledger)["ok"])
        self.assertTrue(attestation.verify(corrected, ledger=self.ledger)["ok"])

    def test_replay_into_a_foreign_ledger_is_detected(self):
        record = self.issue()
        foreign = Ledger(db_path=Path(self.tmp.name) / "foreign.db",
                         keys_dir=Path(self.tmp.name) / "foreign_keys")
        self.addCleanup(foreign.close)
        check = attestation.verify(record, ledger=foreign)
        self.assertFalse(check["ok"])
        self.assertFalse(check["signature_valid"])
        self.assertFalse(check["stored"])

    def test_attestation_from_another_tenant_is_not_marked_active_for_public(self):
        record = self.issue(tenant_id="tenant-a")
        self.assertEqual(self.ledger.attestations(subject="example.com"), [record])
        self.assertEqual(record["tenant_id"], "tenant-a")


class FakeResponse:
    def __init__(self, text, status=200):
        self.text = text
        self.status_code = status
        self.headers = {"Content-Type": "text/plain"}


class TestDomainChallenge(AttestationTestCase):
    def test_successful_challenge_issues_domain_control_only(self):
        challenge = attestation.create_challenge(self.ledger, "example.com")
        self.assertNotIn(challenge["token"], [c["token_hash"] for c in self.ledger.challenges()])
        result = attestation.verify_challenge(
            self.ledger, challenge["id"], challenge["token"],
            fetcher=lambda url: FakeResponse(challenge["token"] + "\n"))
        self.assertTrue(result["verified"])
        self.assertEqual(result["attestation"]["assertion_type"],
                         attestation.TYPE_DOMAIN_CONTROL)
        self.assertIn("legal ownership", " ".join(result["does_not_establish"]).lower())
        check = attestation.verify(result["attestation"], ledger=self.ledger)
        self.assertTrue(check["ok"])

    def test_wrong_token_issues_nothing(self):
        challenge = attestation.create_challenge(self.ledger, "example.com")
        result = attestation.verify_challenge(
            self.ledger, challenge["id"], challenge["token"],
            fetcher=lambda url: FakeResponse("some-other-token"))
        self.assertFalse(result["verified"])
        self.assertEqual(self.ledger.attestations(status="active"), [])

    def test_guessed_challenge_id_with_wrong_token_is_refused(self):
        challenge = attestation.create_challenge(self.ledger, "example.com")
        result = attestation.verify_challenge(
            self.ledger, challenge["id"], "not-the-token",
            fetcher=lambda url: FakeResponse("not-the-token"))
        self.assertFalse(result["verified"])
        self.assertIn("token", result["reason"])

    def test_unavailable_challenge_file_fails_without_attestation(self):
        challenge = attestation.create_challenge(self.ledger, "example.com")

        def broken(url):
            raise OSError("connection refused")
        result = attestation.verify_challenge(self.ledger, challenge["id"],
                                              challenge["token"], fetcher=broken)
        self.assertFalse(result["verified"])
        self.assertEqual(self.ledger.attestations(), [])

    def test_expired_challenge_is_refused(self):
        challenge = attestation.create_challenge(self.ledger, "example.com", ttl_hours=-1)
        result = attestation.verify_challenge(
            self.ledger, challenge["id"], challenge["token"],
            fetcher=lambda url: FakeResponse(challenge["token"]))
        self.assertFalse(result["verified"])
        self.assertIn("expired", result["reason"])
        self.assertEqual(self.ledger.challenge(challenge["id"])["status"], "expired")

    def test_challenge_cannot_be_reused(self):
        challenge = attestation.create_challenge(self.ledger, "example.com")
        fetcher = lambda url: FakeResponse(challenge["token"])
        attestation.verify_challenge(self.ledger, challenge["id"], challenge["token"],
                                     fetcher=fetcher)
        again = attestation.verify_challenge(self.ledger, challenge["id"],
                                             challenge["token"], fetcher=fetcher)
        self.assertFalse(again["verified"])
        self.assertIn("verified", again["reason"])


class TestDelegation(AttestationTestCase):
    def grant(self, **overrides):
        params = dict(principal="Acme Corp", agent="agent:shopper-7",
                      actions=["purchase"], max_amount=750, domains=["shop.example.com"],
                      expires_at="2027-06-01T00:00:00Z",
                      evidence_refs=[self.obs["id"]])
        params.update(overrides)
        return delegation.issue_delegation(self.ledger, **params)

    def test_established_within_scope(self):
        self.grant()
        result = delegation.verify_delegation(
            self.ledger, agent="agent:shopper-7", action="purchase",
            amount=120, domain="shop.example.com", at="2026-12-12T00:00:00Z")
        self.assertEqual(result["authority"], delegation.AUTHORITY_ESTABLISHED)
        self.assertEqual(result["principal"], "Acme Corp")
        self.assertTrue(result["does_not_establish"])
        self.assertIn("endpoint control", " ".join(result["does_not_establish"]).lower())

    def test_action_outside_scope_is_not_established(self):
        self.grant()
        result = delegation.verify_delegation(
            self.ledger, agent="agent:shopper-7", action="wire_transfer",
            at="2026-12-12T00:00:00Z")
        self.assertEqual(result["authority"], delegation.AUTHORITY_OUTSIDE_SCOPE)

    def test_amount_over_limit_is_outside_scope(self):
        self.grant()
        result = delegation.verify_delegation(
            self.ledger, agent="agent:shopper-7", action="purchase", amount=5000,
            at="2026-12-12T00:00:00Z")
        self.assertEqual(result["authority"], delegation.AUTHORITY_OUTSIDE_SCOPE)

    def test_domain_outside_scope_is_outside_scope(self):
        self.grant()
        result = delegation.verify_delegation(
            self.ledger, agent="agent:shopper-7", action="purchase",
            domain="elsewhere.example", at="2026-12-12T00:00:00Z")
        self.assertEqual(result["authority"], delegation.AUTHORITY_OUTSIDE_SCOPE)

    def test_expired_delegation_is_expired(self):
        self.grant(expires_at="2026-06-01T00:00:00Z")
        result = delegation.verify_delegation(
            self.ledger, agent="agent:shopper-7", action="purchase",
            at="2026-12-12T00:00:00Z")
        self.assertEqual(result["authority"], delegation.AUTHORITY_EXPIRED)

    def test_revoked_delegation_is_not_established(self):
        record = self.grant()
        attestation.revoke(self.ledger, record["id"], "principal withdrew authority")
        result = delegation.verify_delegation(
            self.ledger, agent="agent:shopper-7", action="purchase",
            at="2026-12-12T00:00:00Z")
        self.assertEqual(result["authority"], delegation.AUTHORITY_NOT_ESTABLISHED)

    def test_unknown_agent_is_unknown_not_denied(self):
        result = delegation.verify_delegation(
            self.ledger, agent="agent:nobody", action="purchase",
            at="2026-12-12T00:00:00Z")
        self.assertEqual(result["authority"], delegation.AUTHORITY_UNKNOWN)
        self.assertIn("no record is not a denial", " ".join(result["does_not_establish"]))

    def test_endpoint_control_does_not_confer_authority(self):
        attestation.issue(
            self.ledger, issuer="shop.example.com", subject="shop.example.com",
            assertion_type=attestation.TYPE_ENDPOINT_CONTROL,
            scope={"url": "https://shop.example.com/api"},
            evidence_refs=[self.obs["id"]])
        result = delegation.verify_delegation(
            self.ledger, agent="shop.example.com", action="purchase",
            at="2026-12-12T00:00:00Z")
        self.assertEqual(result["authority"], delegation.AUTHORITY_UNKNOWN)

    def test_delegation_requires_actions(self):
        with self.assertRaises(ValueError):
            self.grant(actions=[])


if __name__ == "__main__":
    unittest.main()
