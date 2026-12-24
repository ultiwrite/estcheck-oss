import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from estcheck import assertions, changes, cleanroom, config, observation, temporal
from estcheck.ledger import Ledger

PAGE = """<html><body>
<p>Refunds within 30 days of purchase.</p>
<p>This website is operated by Example Commerce LLC.</p>
<p>Starting at $19 per month.</p>
<p>These terms are effective January 15, 2027.</p>
</body></html>"""


class ObservationStoreTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ["ESTCHECK_HOME"] = self.tmp.name
        config.DEFAULT_HOME = Path(self.tmp.name)
        self.ledger = Ledger(db_path=Path(self.tmp.name) / "ledger.db")
        self.addCleanup(self.ledger.close)

    def store_page(self, content=PAGE, domain="example.com", observed_at=None,
                   tenant="public", source="surface:terms"):
        now = observed_at or config.utcnow()
        extracted = assertions.extract_assertions(content)
        block = temporal.from_page(content, now)
        record = self.ledger.append_observation(
            domain, source,
            {"surface_type": "terms", "url": f"https://{domain}/terms", "status": 200,
             "content_digest": observation.raw_digest(content),
             "temporal": block, "assertion_count": len(extracted)},
            evidence_quality="web", fetch_method="https", http_status=200,
            observed_at=now)
        content_obj = observation.content_record(content, assertions=extracted)
        self.ledger.store_content(record["id"], content_obj, tenant_id=tenant)
        self.ledger.store_assertions(record["id"], domain, extracted, block, tenant_id=tenant)
        return record, block


class TestContentIntegrity(ObservationStoreTestCase):
    def test_digests_are_distinct_and_verifiable(self):
        record, block = self.store_page()
        obj = self.ledger.content_object(record["id"])
        self.assertEqual(obj["digest_algorithm"], "sha256")
        self.assertNotEqual(obj["raw_digest"], obj["normalized_digest"])
        result = observation.verify_content(obj, PAGE)
        self.assertTrue(result["content_digest_valid"])
        self.assertIn("does not prove", result["trust_note"])

    def test_tampered_content_fails_verification(self):
        record, _ = self.store_page()
        obj = self.ledger.content_object(record["id"])
        self.assertFalse(observation.verify_content(obj, PAGE.replace("30 days", "90 days"))
                         ["content_digest_valid"])

    def test_layout_only_change_keeps_normalized_digest(self):
        a = observation.normalized_digest("<p>Refunds within 30 days.</p>")
        b = observation.normalized_digest(
            "<div class='x'><p>Refunds   within\n30 days.</p></div>")
        self.assertEqual(a, b)

    def test_tracking_parameters_do_not_change_normalized_content(self):
        a = observation.normalized_digest("Refunds within 30 days")
        b = observation.normalized_digest("Refunds within 30 days?utm_source=x&gclid=y")
        self.assertEqual(a, b)

    def test_one_observation_has_one_content_record(self):
        record, _ = self.store_page()
        obj = self.ledger.content_object(record["id"])
        self.ledger.store_content(record["id"], obj)
        with self.assertRaises(ValueError):
            self.ledger.store_content(record["id"],
                                      dict(obj, raw_digest="0" * 64))


class TestTemporalStorage(ObservationStoreTestCase):
    def test_assertion_keeps_unknown_event_time(self):
        record, block = self.store_page()
        rows = self.ledger.assertions(domain="example.com")
        self.assertTrue(rows)
        for row in rows:
            self.assertIsNone(row["temporal"]["event_time"])
            self.assertEqual(row["temporal"]["event_precision"], "unknown")
            self.assertEqual(row["temporal"]["retrieval_time"], block["retrieval_time"])

    def test_future_effective_policy_is_reported_not_yet_effective(self):
        _, block = self.store_page()
        status = temporal.applicability_at(block, "2026-12-12T00:00:00Z")
        self.assertEqual(status["status"], temporal.NOT_YET_EFFECTIVE)

    def test_late_discovery_is_not_presented_as_earlier_knowledge(self):
        early, _ = self.store_page(observed_at="2026-12-01T00:00:00Z")
        late, _ = self.store_page(
            content=PAGE.replace("30 days", "10 days"),
            observed_at="2026-12-10T00:00:00Z")
        history = self.ledger.history_at("example.com", "2026-12-05T00:00:00Z")
        ids = {row["id"] for row in history["observations"]}
        self.assertIn(early["id"], ids)
        self.assertNotIn(late["id"], ids)
        self.assertIn("not presented as known earlier", history["note"])

    def test_history_before_any_observation_is_empty(self):
        self.store_page(observed_at="2026-12-10T00:00:00Z")
        history = self.ledger.history_at("example.com", "2026-01-01T00:00:00Z")
        self.assertEqual(history["observation_count"], 0)


class TestChangeDetection(ObservationStoreTestCase):
    def read(self, content, status=200):
        return {"status": status,
                "raw_digest": observation.raw_digest(content),
                "normalized_digest": observation.normalized_digest(content),
                "assertions": assertions.extract_assertions(content)}

    def test_narrowed_refund_window_is_consequential(self):
        previous = self.read(PAGE)
        current = self.read(PAGE.replace("30 days", "10 days"))
        change = changes.classify(previous=previous, current=current, surface_type="terms")
        self.assertTrue(change["consequential"])
        self.assertEqual(change["change_class"], "refund")
        delta = change["detail"]["deltas"][0]
        self.assertEqual(delta["direction"], "narrower")

    def test_removed_capability_is_consequential(self):
        previous = self.read("Our API and MCP server are available.")
        current = self.read("Our API is available.")
        change = changes.classify(previous=previous, current=current, surface_type="service")
        self.assertTrue(change["consequential"])
        self.assertIn("capability", change["change_classes"])

    def test_capability_addition_is_informational_removal_is_consequential(self):
        added = changes.classify(previous=self.read("Our API is available."),
                                 current=self.read("Our API and SDK are available."),
                                 surface_type="service")
        self.assertFalse(added["consequential"])
        removed = changes.classify(previous=self.read("Our API and SDK are available."),
                                   current=self.read("Our API is available."),
                                   surface_type="service")
        self.assertTrue(removed["consequential"])

    def test_capability_change_on_rotating_surface_requires_confirmation(self):
        removed = changes.classify(previous=self.read("Our API and SDK are available."),
                                   current=self.read("Our API is available."),
                                   surface_type="homepage")
        self.assertFalse(removed["consequential"])
        self.assertTrue(removed["uncertain"])
        self.assertTrue(removed["detail"]["requires_confirmation"])
        stable = changes.classify(previous=self.read("Our API and SDK are available."),
                                  current=self.read("Our API is available."),
                                  surface_type="api_docs")
        self.assertTrue(stable["consequential"])

    def test_cosmetic_change_is_not_consequential(self):
        previous = self.read("<p>Refunds within 30 days.</p>")
        current = self.read("<div><p>Refunds  within\n30 days.</p></div><span>new</span>")
        change = changes.classify(previous=previous, current=current, surface_type="terms")
        self.assertFalse(change["consequential"])

    def test_failed_retrieval_is_not_a_change_finding(self):
        previous = self.read(PAGE)
        change = changes.classify(previous=previous, current=None, surface_type="terms")
        self.assertFalse(change["consequential"])
        self.assertTrue(change["uncertain"])
        self.assertIn("does not establish", change["detail"]["note"])

    def test_blocked_retrieval_is_not_removal(self):
        previous = self.read(PAGE)
        blocked = {"status": 403, "raw_digest": None, "normalized_digest": None, "assertions": []}
        change = changes.classify(previous=previous, current=blocked, surface_type="terms")
        self.assertFalse(change["consequential"])
        self.assertEqual(change["change_class"], "uncertain")

    def test_surface_missing_is_uncertain_not_disappearance(self):
        previous = self.read(PAGE)
        missing = {"status": 404, "raw_digest": None, "normalized_digest": None, "assertions": []}
        change = changes.classify(previous=previous, current=missing, surface_type="terms")
        self.assertEqual(change["change_class"], "availability")
        self.assertTrue(change["uncertain"])

    def test_change_with_nothing_extractable_is_unresolved_not_harmless(self):
        previous = self.read("<p>Promotional banner copy.</p>")
        current = self.read("<p>Different promotional banner copy.</p>")
        self.assertEqual(previous["assertions"], [])
        self.assertEqual(current["assertions"], [])
        change = changes.classify(previous=previous, current=current, surface_type="pricing")
        self.assertFalse(change["consequential"])
        self.assertTrue(change["uncertain"])
        self.assertEqual(change["change_class"], "uncertain")
        self.assertEqual(change["detail"]["event"],
                         "content_changed_without_comparable_assertions")
        self.assertIn("not established", change["detail"]["note"])

    def test_change_where_something_was_compared_stays_informational(self):
        previous = self.read("<p>Refunds within 30 days. Pricing starts at $19.</p>")
        current = self.read("<p>Refunds within 30 days. Pricing starts at $19. New: 24h support.</p>")
        self.assertTrue(previous["assertions"] and current["assertions"])
        change = changes.classify(previous=previous, current=current, surface_type="terms")
        self.assertFalse(change["consequential"])
        self.assertFalse(change["uncertain"])
        self.assertEqual(change["detail"]["event"], "content_changed")

    def test_identical_content_produces_no_event(self):
        previous = self.read(PAGE)
        self.assertIsNone(changes.classify(previous=previous, current=previous,
                                           surface_type="terms"))


class TestInformationRights(ObservationStoreTestCase):
    def test_tenant_private_content_is_invisible_to_another_tenant(self):
        record, _ = self.store_page(tenant="tenant-a")
        with self.assertRaises(PermissionError):
            self.ledger.content_object(record["id"], tenant_id="tenant-b")
        self.assertIsNotNone(self.ledger.content_object(record["id"], tenant_id="tenant-a"))

    def test_deletion_keeps_integrity_metadata_and_removes_body(self):
        record, _ = self.store_page()
        before = self.ledger.content_object(record["id"])
        tombstone = self.ledger.delete_content(record["id"], "customer deletion request")
        self.assertEqual(tombstone["availability"], "deleted")
        self.assertIsNone(tombstone["body"])
        self.assertTrue(tombstone["tombstone"])
        self.assertEqual(tombstone["raw_digest"], before["raw_digest"])
        self.assertEqual(tombstone["access_class"], "restricted")

    def test_deletion_requires_a_reason(self):
        record, _ = self.store_page()
        with self.assertRaises(ValueError):
            self.ledger.delete_content(record["id"], "  ")

    def test_restricted_assertions_are_filtered_by_tenant(self):
        self.store_page(tenant="tenant-a")
        self.assertEqual(self.ledger.assertions(domain="example.com", tenant_id="tenant-a") != [], True)
        self.assertEqual(self.ledger.assertions(domain="example.com", tenant_id="tenant-b"), [])


class TestAssetsAndExport(ObservationStoreTestCase):
    def test_assets_summary_counts_only_stored_records(self):
        self.store_page()
        summary = self.ledger.assets_summary()
        self.assertEqual(summary["observations_total"], 1)
        self.assertGreaterEqual(summary["commercial_assertions"], 3)
        self.assertEqual(summary["commercial_changes"], 0)
        self.assertEqual(summary["attestations_active"], 0)
        self.assertIn("not", summary["accounting_note"])

    def test_export_still_verifies_after_schema_extension(self):
        self.store_page()
        export_path = Path(self.tmp.name) / "export.json"
        cleanroom.export_ledger(self.ledger, export_path)
        published = self.ledger.keys.public_key_pem()
        result = cleanroom.verify_export(json.loads(export_path.read_text()),
                                         external_pubs={"published": published})
        self.assertTrue(result["properties"]["structure_valid"])
        self.assertTrue(result["properties"]["hash_chain_valid"])
        self.assertGreater(result["record_count"], 0)


class TestRetainedExcerptPolicy(ObservationStoreTestCase):
    """A history response references evidence; it does not republish the document."""

    def store_with_excerpt(self, excerpt="Wise fees apply to transfers over 1000 GBP.",
                           domain="example.com", source="surface:terms"):
        now = config.utcnow()
        record = self.ledger.append_observation(
            domain, source,
            {"surface_type": source.split(":")[-1], "url": f"https://{domain}/terms",
             "status": 200, "content_digest": observation.raw_digest(PAGE),
             "excerpt": excerpt, "assertion_count": 0},
            evidence_quality="web", fetch_method="https", http_status=200,
            observed_at=now)
        content_obj = observation.content_record(PAGE, assertions=[])
        self.ledger.store_content(record["id"], content_obj)
        return record

    def test_history_withholds_the_excerpt_by_default(self):
        self.store_with_excerpt()
        payload = self.ledger.history_at("example.com", config.utcnow())
        observation_payload = payload["observations"][0]["payload"]
        self.assertNotIn("excerpt", observation_payload)
        self.assertTrue(observation_payload["excerpt_withheld"])
        self.assertEqual(observation_payload["excerpt_chars"],
                         len("Wise fees apply to transfers over 1000 GBP."))
        self.assertFalse(payload["excerpt_policy"]["excerpts_included"])
        self.assertEqual(payload["excerpt_policy"]["default"], "withheld")

    def test_withholding_keeps_the_evidence_reference(self):
        self.store_with_excerpt()
        payload = self.ledger.history_at("example.com", config.utcnow())
        observation_payload = payload["observations"][0]["payload"]
        self.assertEqual(observation_payload["content_digest"],
                         observation.raw_digest(PAGE))
        self.assertEqual(payload["observation_count"], 1)

    def test_the_excerpt_is_retrievable_when_asked_for(self):
        self.store_with_excerpt()
        payload = self.ledger.history_at("example.com", config.utcnow(),
                                         include_excerpt=True)
        observation_payload = payload["observations"][0]["payload"]
        self.assertEqual(observation_payload["excerpt"],
                         "Wise fees apply to transfers over 1000 GBP.")
        self.assertNotIn("excerpt_withheld", observation_payload)
        self.assertTrue(payload["excerpt_policy"]["excerpts_included"])

    def test_an_observation_without_retained_text_says_nothing_about_it(self):
        self.store_page()
        payload = self.ledger.history_at("example.com", config.utcnow())
        observation_payload = payload["observations"][0]["payload"]
        self.assertNotIn("excerpt", observation_payload)
        self.assertNotIn("excerpt_withheld", observation_payload)

    def test_mcp_history_withholds_by_default(self):
        from estcheck import mcp_server
        self.store_with_excerpt()
        withheld = mcp_server.history_payload("example.com")
        included = mcp_server.history_payload("example.com", include_excerpt=True)
        self.assertNotIn("excerpt", withheld["observations"][0]["payload"])
        self.assertIn("excerpt", included["observations"][0]["payload"])

    def test_api_refuses_retained_text_without_a_key(self):
        from estcheck.api import App
        self.store_with_excerpt()
        app = App()
        self.addCleanup(app.ledger.close)
        status, body = app.history("example.com", include_excerpt=True)
        self.assertEqual(status, 403)
        self.assertIn("API key", body["error"])

if __name__ == "__main__":
    unittest.main()
