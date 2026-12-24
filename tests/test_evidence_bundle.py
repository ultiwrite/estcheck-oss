import json
import tempfile
import unittest
from pathlib import Path

from estcheck import config, evidence, observation
from estcheck.ledger import Ledger


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.ledger = Ledger(base / "ledger.db", base / "keys")
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.ledger.close)

    def add(self, source, payload, quality="registry", **kwargs):
        return self.ledger.append_observation(
            "merchant.example", source, payload, quality,
            fetch_method=kwargs.pop("method", "direct"),
            http_status=kwargs.pop("status", 200), **kwargs)

    def seed(self):
        rdap = self.add("rdap", {"events": {"registration": "2019-01-01T00:00:00Z"},
                                 "fetched_at": config.utcnow()})
        site = self.add("site", {"claims": {"claimed_operator": "Merchant LLC"},
                                 "fetched_at": config.utcnow()}, quality="web")
        return rdap, site


class BundleTests(Base):
    def test_bundle_is_signed_versioned_and_verifiable(self):
        self.seed()
        bundle = evidence.build_bundle(self.ledger, "merchant.example")
        self.assertEqual(bundle["bundle_version"], 1)
        self.assertEqual(bundle["kind"], "commercial_evidence_bundle")
        self.assertEqual(bundle["signature_status"], "signed")
        check = evidence.verify_bundle(bundle, ledger=self.ledger)
        self.assertTrue(check["ok"], check)
        self.assertTrue(check["properties"]["hash_valid"])
        self.assertTrue(check["properties"]["signature_valid"])
        self.assertTrue(check["properties"]["evidence_dependencies_valid"])
        self.assertIn("does_not_establish", bundle)

    def test_bundle_tamper_is_detected(self):
        self.seed()
        bundle = evidence.build_bundle(self.ledger, "merchant.example")
        bundle["subject"]["value"] = "other.example"
        check = evidence.verify_bundle(bundle, ledger=self.ledger)
        self.assertFalse(check["ok"])
        self.assertFalse(check["properties"]["hash_valid"])

    def test_bundle_verifies_offline_with_published_key(self):
        self.seed()
        bundle = evidence.build_bundle(self.ledger, "merchant.example")
        check = evidence.verify_bundle(
            bundle, public_key_pem=self.ledger.keys.public_key_pem())
        self.assertTrue(check["ok"])
        self.assertTrue(check["properties"]["signature_valid"])
        self.assertIsNone(check["properties"]["evidence_dependencies_valid"])

    def test_unsigned_bundle_establishes_nothing(self):
        self.seed()
        bundle = evidence.build_bundle(self.ledger, "merchant.example", sign=False)
        check = evidence.verify_bundle(bundle, ledger=self.ledger)
        self.assertFalse(check["ok"])
        self.assertEqual(check["status"], "missing_trust_material")

    def test_observations_carry_temporal_digest_and_source_policy(self):
        self.add("rdap", {"events": {"registration": "2019-01-01T00:00:00Z"},
                          "fetched_at": config.utcnow()})
        self.add("crtsh", {"first_cert": {"not_before": "2025-01-01T00:00:00Z",
                                          "not_after": "2026-01-01T00:00:00Z"},
                           "fetched_at": config.utcnow()}, quality="log")
        self.add("site", {"claims": {}, "fetched_at": config.utcnow()}, quality="web")
        bundle = evidence.build_bundle(self.ledger, "merchant.example")
        by_source = {item["source"]: item for item in bundle["observations"]}
        rdap = by_source["rdap"]
        self.assertEqual(rdap["temporal"]["event_time"], "2019-01-01T00:00:00Z")
        self.assertEqual(rdap["temporal"]["event_precision"], "exact")
        self.assertEqual(len(rdap["content_digest"]), 64)
        self.assertEqual(rdap["content_digest_algorithm"], observation.DIGEST_ALGORITHM)
        self.assertEqual(rdap["source_policy"]["license_class"],
                         observation.LICENSE_PUBLIC_OBSERVATION)
        self.assertEqual(by_source["site"]["source_policy"]["license_class"],
                         observation.LICENSE_PERMITTED_EXCERPT)
        cert = by_source["crtsh"]
        self.assertEqual(cert["temporal"]["applicable_to"], "2026-01-01T00:00:00Z")
        self.assertEqual(cert["applicable_period_basis"], "observed_certificate_validity")
        self.assertIsNone(by_source["site"]["temporal"]["event_time"])
        self.assertEqual(by_source["site"]["temporal"]["event_precision"], "unknown")

    def test_bundle_time_semantics_keep_clocks_distinct(self):
        self.seed()
        bundle = evidence.build_bundle(self.ledger, "merchant.example")
        semantics = bundle["time_semantics"]
        for key in ("event_time", "observed_at", "fetched_at", "applicable_period", "note"):
            self.assertIn(key, semantics)
        self.assertIn("not prove", semantics["note"])

    def test_source_failure_is_not_commercial_cessation(self):
        self.seed()
        self.add("site", {"error": "timeout", "failure_class": "unavailable",
                          "fetched_at": config.utcnow()}, quality="web")
        bundle = evidence.build_bundle(self.ledger, "merchant.example")
        latest_site = [item for item in bundle["observations"] if item["source"] == "site"][0]
        self.assertEqual(latest_site["observation_outcome"], "source_unavailable")
        self.assertFalse(latest_site["establishes_result"])
        self.assertIn("source_unavailable", bundle["freshness"]["per_source"].values())

    def test_freshness_is_reported_against_a_stated_window(self):
        self.seed()
        fresh = evidence.build_bundle(self.ledger, "merchant.example", stale_days=7)
        self.assertFalse(fresh["freshness"]["stale"])
        stale = evidence.build_bundle(self.ledger, "merchant.example",
                                      at="2999-01-01T00:00:00Z")
        self.assertTrue(stale["freshness"]["stale"])
        self.assertGreater(stale["freshness"]["age_days"], 0)

    def test_correction_is_included_without_editing_the_observation(self):
        first, _ = self.seed()
        correction_id = self.ledger.add_correction(
            "merchant.example", "operator", "operator association",
            "the operator association was wrong", linked_observation=first["id"])
        bundle = evidence.build_bundle(self.ledger, "merchant.example")
        self.assertEqual(bundle["corrections"][0]["correction_id"], correction_id)
        linked = [item for item in bundle["observations"]
                  if item["observation_id"] == first["id"]][0]
        self.assertEqual(linked["correction_ids"], [correction_id])
        self.assertIn(first["record_hash"],
                      bundle["evidence_references"]["observation_record_hashes"])

    def test_attestation_is_included_with_its_verification(self):
        from estcheck import attestation
        _, site = self.seed()
        issued = attestation.issue(
            self.ledger, issuer="merchant.example", subject="merchant.example",
            assertion_type=attestation.TYPE_ENTITY_REPRESENTATION,
            scope={"legal_name": "Merchant LLC"}, evidence_refs=[site["id"]])
        bundle = evidence.build_bundle(self.ledger, "merchant.example")
        self.assertEqual(len(bundle["attestations"]), 1)
        entry = bundle["attestations"][0]
        self.assertEqual(entry["attestation_id"], issued["id"])
        self.assertTrue(entry["verification"]["ok"])
        self.assertIn(issued["id"], bundle["evidence_references"]["attestation_ids"])

    def test_history_limit_is_bounded(self):
        for _ in range(5):
            self.add("site", {"claims": {}, "fetched_at": config.utcnow()}, quality="web")
        bundle = evidence.build_bundle(self.ledger, "merchant.example", history_limit=2)
        self.assertLessEqual(bundle["observation_count"], 2)

    def test_unknown_domain_returns_an_honest_empty_bundle(self):
        bundle = evidence.build_bundle(self.ledger, "empty.example")
        self.assertEqual(bundle["observation_count"], 0)
        self.assertTrue(bundle["freshness"]["stale"])
        self.assertIn("does_not_establish", bundle)


if __name__ == "__main__":
    unittest.main()
