import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from estcheck import config, dashboard, deliverable, observation, propositions, reextract, structure
from estcheck.ledger import Ledger

LEGACY_HTML = ("<html><body><h2>Refunds</h2><p>Refunds are available within 30 days of "
               "purchase.</p><script>var a=1;</script></body></html>")
PRICING = ("<h2>Pricing — United Kingdom</h2><table><tr><th>Plan</th><th>Price</th>"
           "<th>Billing</th></tr><tr><td>Pro</td><td>£49</td><td>per month, billed "
           "annually</td></tr></table>")


class LedgerCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ["ESTCHECK_HOME"] = self.tmp.name
        config.DEFAULT_HOME = Path(self.tmp.name)
        self.ledger = Ledger(db_path=Path(self.tmp.name) / "ledger.db")
        self.addCleanup(self.ledger.close)

    def store(self, content=PRICING, domain="example.com", surface="pricing",
              observed_at="2026-12-13T01:00:00Z"):
        record = observation.content_record(content, assertions=[])
        row = self.ledger.append_observation(
            domain, f"surface:{surface}",
            {"surface_type": surface, "status": 200, "content_digest": record["raw_digest"]},
            evidence_quality="web", provenance_class=config.PROVENANCE_LIVE,
            fetch_method="https", http_status=200, observed_at=observed_at)
        self.ledger.store_content(row["id"], record)
        return row, record


class TestLegacyRepair(LedgerCase):
    def make_legacy(self, row, content):
        self.ledger.conn.execute(
            "UPDATE content_objects SET body=?, body_format=NULL WHERE observation_id=?",
            (content, row["id"]))
        self.ledger.conn.commit()

    def test_a_legacy_body_gains_a_readable_representation_and_keeps_its_own(self):
        row, _record = self.store(LEGACY_HTML, surface="refund")
        self.make_legacy(row, LEGACY_HTML[:400])
        report = reextract.rederive(self.ledger, apply=True)
        self.assertEqual(report["derived"], 1)
        representations = self.ledger.body_representations(row["id"])
        self.assertEqual(len(representations), 1)
        self.assertNotIn("<script>", representations[0]["body"])
        self.assertIn("Refunds are available", representations[0]["body"])
        self.assertEqual(representations[0]["derived_from_format"], "legacy_raw_markup")

    def test_the_original_body_and_acquisition_time_are_untouched(self):
        row, _record = self.store(LEGACY_HTML, surface="refund",
                                  observed_at="2026-12-12T23:00:00Z")
        self.make_legacy(row, LEGACY_HTML[:400])
        before = self.ledger.content_object(row["id"])
        reextract.rederive(self.ledger, apply=True)
        after = self.ledger.content_object(row["id"])
        self.assertEqual(before["body"], after["body"])
        self.assertIsNone(after["body_format"])
        stored = self.ledger.observations(domain="example.com")[0]
        self.assertEqual(stored["observed_at"], "2026-12-12T23:00:00Z")

    def test_rederive_is_idempotent(self):
        row, _record = self.store(LEGACY_HTML, surface="refund")
        self.make_legacy(row, LEGACY_HTML[:400])
        reextract.rederive(self.ledger, apply=True)
        second = reextract.rederive(self.ledger, apply=True)
        self.assertEqual(second["derived"], 0)
        self.assertEqual(second["already_had_representation"], 1)

    def test_an_unreadable_body_is_reported_not_invented(self):
        row, _record = self.store("<link rel=\"alternate\"", surface="pricing")
        self.make_legacy(row, "<link rel=\"alternate\"")
        report = reextract.rederive(self.ledger, apply=True)
        self.assertEqual(report["derived"], 0)
        self.assertEqual(self.ledger.body_representations(row["id"]), [])

    def test_extraction_records_which_body_it_read(self):
        row, _record = self.store(LEGACY_HTML, surface="refund")
        self.make_legacy(row, LEGACY_HTML[:400])
        reextract.rederive(self.ledger, apply=True)
        report = reextract.run(self.ledger, apply=True)
        self.assertEqual(report["body_sources"].get("derived_representation"), 1)
        rows = self.ledger.propositions("example.com")
        self.assertTrue(rows)
        self.assertIn("derived", " ".join(rows[0]["limitations"]).lower())


class TestDashboard(LedgerCase):
    def test_status_separates_accumulation_quality_operations_and_commercial(self):
        self.store()
        self.ledger.store_propositions(
            "obs-1", "example.com",
            propositions.extract(PRICING, domain="example.com", surface_type="pricing",
                                 retrieved_at="2026-12-13T01:00:00Z"))
        report = dashboard.build(self.ledger, home=Path(self.tmp.name))
        for section in ("accumulation", "quality", "operations", "commercial"):
            self.assertIn(section, report)
        self.assertEqual(report["commercial"]["buyers"], 0)
        self.assertEqual(report["commercial"]["gross_revenue_usd"], 0)
        self.assertIn("field presence is not recall", report["quality"]["note"])

    def test_the_dashboard_reports_the_loop_from_the_state_file(self):
        state = {"pid": 4242, "started_at": "2026-12-13T05:00:00Z", "cycles_completed": 3,
                 "last_cycle_started_at": "2026-12-13T05:10:00Z", "next_cycle_at": None}
        (Path(self.tmp.name) / "accumulation-state.json").write_text(json.dumps(state))
        report = dashboard.build(self.ledger, home=Path(self.tmp.name))
        self.assertTrue(report["operations"]["independent_loop"])
        self.assertEqual(report["operations"]["cycles_completed"], 3)

    def test_no_composite_score_is_reported(self):
        report = dashboard.build(self.ledger, home=Path(self.tmp.name))
        self.assertNotIn("score", json.dumps(report).lower())

    def test_withdrawn_propositions_are_reported_as_retained(self):
        row, _record = self.store()
        stale = propositions.extract(PRICING, domain="example.com", surface_type="pricing",
                                     retrieved_at="2026-12-13T01:00:00Z")
        for item in stale:
            item["extraction_method"] = dict(item["extraction_method"], version=1)
        self.ledger.store_propositions(row["id"], "example.com", stale)
        self.ledger.supersede_propositions(row["id"], below_version=3, reason="test")
        report = dashboard.build(self.ledger, home=Path(self.tmp.name))
        self.assertEqual(report["accumulation"]["propositions_withdrawn"], len(stale))
        self.assertTrue(report["quality"]["withdrawn_rows_are_retained"])


class TestDeliverableFormats(LedgerCase):
    def build(self):
        self.store()
        self.ledger.store_propositions(
            "obs-1", "example.com",
            propositions.extract(PRICING, domain="example.com", surface_type="pricing",
                                 retrieved_at="2026-12-13T01:00:00Z"))
        return deliverable.build(self.ledger, domains=["example.com"])

    def test_csv_has_a_stable_header_and_one_row_per_proposition(self):
        payload = self.build()
        path = Path(self.tmp.name) / "pack.csv"
        deliverable.write_csv(payload, path)
        lines = path.read_text().splitlines()
        self.assertEqual(lines[0], ",".join(deliverable.CSV_COLUMNS))
        self.assertEqual(len(lines) - 1, payload["record_count"])

    def test_the_digest_states_conditions_and_what_it_cannot_establish(self):
        payload = self.build()
        path = Path(self.tmp.name) / "digest.md"
        deliverable.write_digest(payload, path)
        text = path.read_text()
        self.assertIn("## example.com", text)
        self.assertIn("subject to", text)
        self.assertIn("**price**", text)
        self.assertIn("does not establish", text.lower())

    def test_the_digest_carries_the_coverage_window(self):
        payload = self.build()
        path = Path(self.tmp.name) / "digest.md"
        deliverable.write_digest(payload, path)
        self.assertIn("Historical window", path.read_text())


if __name__ == "__main__":
    unittest.main()
