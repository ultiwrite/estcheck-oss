import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from estcheck import cadence, config, quality
from estcheck.ledger import Ledger


class QualityTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ["ESTCHECK_HOME"] = self.tmp.name
        config.DEFAULT_HOME = Path(self.tmp.name)
        self.ledger = Ledger(db_path=Path(self.tmp.name) / "ledger.db")
        self.addCleanup(self.ledger.close)

    def add(self, domain="example.com", source="surface:terms", at="2026-12-12T00:00:00Z",
            assertions=None):
        record = self.ledger.append_observation(
            domain, source, {"status": 200}, "web", fetch_method="https",
            http_status=200, observed_at=at)
        if assertions:
            from estcheck import temporal
            block = temporal.build_temporal(retrieval_time=at, assertion_time=at)
            self.ledger.store_assertions(record["id"], domain, assertions, block)
        return record

    def attempt(self, source, status=200, ok=True):
        self.ledger.record_retrieval_attempt(
            domain="example.com", source=source, url=f"https://example.com/{source}",
            method="https", attempted_at="2026-12-12T00:00:00Z",
            http_status=status, ok=ok,
            failure_class=None if ok else "blocked")


class TestQuality(QualityTestCase):
    def test_activity_is_reported_separately_from_usefulness(self):
        self.add(assertions=[{"assertion_type": "refund_window", "value": {"days": 30}}])
        self.add(domain="thin.example", source="surface:homepage")
        self.attempt("surface:terms")
        self.attempt("surface:homepage", 403, ok=False)
        report = quality.report(self.ledger)
        self.assertEqual(report["activity"]["observations"], 2)
        self.assertEqual(report["usefulness"]["entities_with_meaningful_evidence"], 1)
        self.assertEqual(report["usefulness"]["entities_with_insufficient_evidence"], 1)
        self.assertIn("activity counts are not commercial usefulness", report["honesty"])

    def test_retrieval_reliability_is_not_truthfulness(self):
        self.attempt("surface:terms")
        self.attempt("surface:terms", 403, ok=False)
        reliability = quality.source_reliability(self.ledger)
        entry = reliability["surface:terms"]
        self.assertEqual(entry["attempts"], 2)
        self.assertEqual(entry["by_class"]["blocked"], 1)
        self.assertEqual(entry["retrieval_reliability"], 0.5)
        self.assertIn("not source truthfulness", entry["limitation"])

    def test_extraction_yield_separates_commercial_from_soft(self):
        self.add(assertions=[{"assertion_type": "capability_declaration",
                              "value": {"capability": "api"}}])
        self.add(domain="commercial.example",
                 assertions=[{"assertion_type": "price",
                              "value": {"amount": 9.0}}])
        extraction = quality.extraction_reliability(self.ledger)
        self.assertEqual(extraction["with_any_assertion"], 2)
        self.assertEqual(extraction["with_commercial_assertion"], 1)
        self.assertEqual(extraction["yield_rate"], 0.5)

    def test_stale_evidence_is_counted(self):
        self.add(at="2026-01-01T00:00:00Z")
        report = quality.report(self.ledger, now="2026-12-12T00:00:00Z")
        self.assertEqual(report["freshness"]["stale_entities"], 1)

    def test_fixtures_are_not_counted(self):
        report = quality.report(self.ledger)
        self.assertEqual(report["activity"]["observations"], 0)
        self.assertIn("controlled test fixtures are not counted", " ".join(report["honesty"]).lower())


class TestCadence(QualityTestCase):
    def cohort(self):
        return {"name": "t", "entities": [{"domain": "example.com",
                                           "surfaces": ["terms", "pricing"]}]}

    def test_never_observed_surfaces_are_due_first(self):
        plan = cadence.plan(self.ledger, self.cohort(),
                            now="2026-12-12T00:00:00Z")
        self.assertEqual(plan["due_count"], 2)
        self.assertTrue(all(item["priority"] == 0 for item in plan["due"]))
        self.assertEqual(plan["due"][0]["reason"], "never observed")

    def test_recent_read_is_deferred(self):
        self.add(source="surface:terms", at="2026-12-11T00:00:00Z")
        plan = cadence.plan(self.ledger, self.cohort(), now="2026-12-12T00:00:00Z")
        self.assertEqual(plan["due_count"], 1)
        self.assertEqual(plan["deferred_count"], 1)
        self.assertEqual(plan["deferred_reasons"]["not_yet_due"], 1)

    def test_backoff_defers_even_an_overdue_surface(self):
        self.add(source="surface:terms", at="2026-01-01T00:00:00Z")
        self.ledger.record_surface_result("example.com", "surface:terms", 403,
                                          backoff_seconds=86400)
        plan = cadence.plan(self.ledger, self.cohort(), now="2026-12-12T00:00:00Z")
        self.assertEqual(plan["deferred_reasons"]["backoff"], 1)

    def test_volatile_entities_get_a_shorter_interval(self):
        self.add(source="surface:terms", at="2026-12-01T00:00:00Z")
        for index in range(2):
            self.ledger.record_change(
                domain="example.com", change_class="refund", consequential=True,
                uncertain=False, detail={"i": index}, detected_at="2026-12-05T00:00:00Z")
        plan = cadence.plan(self.ledger, self.cohort(), now="2026-12-12T00:00:00Z")
        due = [item for item in plan["due"] if item["surface_type"] == "terms"][0]
        self.assertLessEqual(due["interval_days"], 7)
        self.assertEqual(due["consequential_changes"], 2)

    def store_unreadable(self, at):
        from estcheck import observation

        row = self.add(source="surface:terms", at=at)
        record = observation.content_record("<p>only page code was kept</p>", assertions=[])
        record["body_format"] = None
        self.ledger.store_content(row["id"], record)
        return row

    def test_an_unreadable_retained_reading_is_a_coverage_gap(self):
        self.store_unreadable("2026-12-11T00:00:00Z")
        plan = cadence.plan(self.ledger, self.cohort(), now="2026-12-12T00:00:00Z")
        terms = next(item for item in plan["due"] if item["surface_type"] == "terms")
        self.assertTrue(terms["retention_gap"])
        self.assertEqual(terms["reason"],
                         "retained reading is not readable; rereading for coverage")
        self.assertEqual(plan["coverage_gap_reads"], 1)

    def test_a_retention_gap_that_survives_a_reread_stops_being_prioritised(self):
        self.store_unreadable("2026-12-10T00:00:00Z")
        self.store_unreadable("2026-12-11T00:00:00Z")
        plan = cadence.plan(self.ledger, self.cohort(), now="2026-12-12T00:00:00Z")
        self.assertEqual(plan["coverage_gap_reads"], 0)
        self.assertEqual(plan["persistent_retention_gaps"], 1)

    def test_plan_is_not_a_schedule(self):
        plan = cadence.plan(self.ledger, self.cohort(), now="2026-12-12T00:00:00Z")
        self.assertIn("plan, not a schedule", plan["note"])


if __name__ == "__main__":
    unittest.main()


class AcquisitionLaneStatusTests(unittest.TestCase):
    """The status surface must not let a dead scheduler look healthy."""

    def setUp(self):
        import json
        import tempfile
        from pathlib import Path
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.json = json

    def write(self, name, payload):
        (self.tmp / name).write_text(self.json.dumps(payload))

    def lane(self, now="2026-12-13T12:00:00Z"):
        from estcheck import dashboard
        return dashboard.acquisition_lane(self.tmp, now)

    def test_a_directory_that_never_ran_a_cycle_says_unavailable(self):
        lane = self.lane()
        self.assertFalse(lane["available"])
        self.assertIn("no acquisition lane has run", lane["reason"])

    def test_a_recent_cycle_is_current_and_reports_its_head(self):
        self.write("acquisition-state.json",
                   {"last_completed_cycle": "gh-1-1", "last_completed_at": "2026-12-13T11:30:00Z",
                    "last_ok": True, "last_head_hash": "a" * 64, "observations": 97,
                    "next_expected_at": "2026-12-13T17:30:00Z", "interval_seconds": 21600,
                    "consecutive_failures": 0})
        self.write("acquisition-cycle.json",
                   {"started_at": "2026-12-13T11:29:00Z", "signing": {"action": "restored"},
                    "custody": {"set_id": "gh-1-1", "signed": True, "commitment_published": True,
                                "commitment": {"commitment_id": "c1", "chain_head": 97,
                                               "token_present": True}}})
        lane = self.lane()
        self.assertTrue(lane["available"])
        self.assertEqual(lane["freshness"]["state"], "current")
        self.assertEqual(lane["ledger_head_at_last_cycle"], "a" * 64)
        self.assertEqual(lane["latest_external_commitment"]["state"], "current")
        self.assertTrue(lane["latest_secondary_replication"]["commitment_published"])
        self.assertEqual(lane["consecutive_failures"], 0)

    def test_a_cycle_older_than_the_interval_is_stale_not_current(self):
        self.write("acquisition-state.json",
                   {"last_completed_at": "2026-12-13T01:00:00Z", "last_ok": True})
        lane = self.lane()
        self.assertEqual(lane["freshness"]["state"], "stale")
        self.assertGreater(lane["freshness"]["hours_ago"], 8)

    def test_failed_cycles_are_visible_as_failures(self):
        self.write("acquisition-state.json",
                   {"last_completed_at": "2026-12-13T11:00:00Z", "last_ok": False,
                    "consecutive_failures": 3})
        lane = self.lane()
        self.assertFalse(lane["last_lane_ok"])
        self.assertEqual(lane["consecutive_failures"], 3)

    def test_a_cycle_without_a_timestamped_commitment_is_unmeasured_not_ok(self):
        self.write("acquisition-state.json", {"last_completed_at": "2026-12-13T11:00:00Z"})
        self.write("acquisition-cycle.json", {"started_at": "2026-12-13T11:00:00Z",
                                              "custody": {"set_id": "x", "commitment": None}})
        lane = self.lane()
        self.assertEqual(lane["latest_external_commitment"]["state"], "unmeasured")

    def test_independent_recovery_is_never_claimed_from_the_collector_side(self):
        self.write("acquisition-state.json", {"last_completed_at": "2026-12-13T11:00:00Z"})
        self.write("acquisition-cycle.json", {"started_at": "2026-12-13T11:00:00Z",
                                              "custody": {"set_id": "x"}})
        lane = self.lane()
        self.assertEqual(lane["latest_independent_recovery"]["state"], "unmeasured")
        self.assertIn("different machine", lane["latest_independent_recovery"]["why"])


class AcquisitionStatusScriptTests(unittest.TestCase):
    """The status script must separate current, late, stale and unmeasured."""

    def setUp(self):
        import tempfile
        from pathlib import Path
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def script(self):
        import importlib.util
        from pathlib import Path
        root = Path(__file__).resolve().parent.parent
        spec = importlib.util.spec_from_file_location("acq_status", root / "ops" / "acquisition_status.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def at(self, stamp):
        from datetime import datetime, timezone
        return datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)

    def test_a_recent_cycle_is_current(self):
        module = self.script()
        status = module.describe({"last_completed_at": "2026-12-13T12:17:00Z",
                                  "interval_seconds": 21600, "last_ok": True},
                                 now=self.at("2026-12-13T14:00:00Z"))
        self.assertEqual(status["state"], "current")
        self.assertEqual(status["missed_windows"], 0)

    def test_a_missed_window_is_measured_not_inferred(self):
        module = self.script()
        status = module.describe({"last_completed_at": "2026-12-13T09:12:00Z",
                                  "interval_seconds": 21600, "last_ok": True},
                                 now=self.at("2026-12-13T17:52:00Z"))
        self.assertEqual(status["state"], "late")
        self.assertGreaterEqual(status["missed_windows"], 1)
        self.assertEqual(status["next_expected_at"], "2026-12-13T15:12:00Z")

    def test_a_clock_that_stopped_for_hours_is_stale(self):
        module = self.script()
        status = module.describe({"last_completed_at": "2026-12-13T02:00:00Z",
                                  "interval_seconds": 21600, "last_ok": True},
                                 now=self.at("2026-12-13T22:00:00Z"))
        self.assertEqual(status["state"], "stale")
        self.assertGreaterEqual(status["missed_windows"], 2)

    def test_a_failed_last_cycle_is_not_reported_as_healthy_because_it_is_recent(self):
        module = self.script()
        status = module.describe({"last_completed_at": "2026-12-13T11:59:00Z",
                                  "interval_seconds": 21600, "last_ok": False,
                                  "consecutive_failures": 2},
                                 now=self.at("2026-12-13T12:00:00Z"))
        self.assertEqual(status["state"], "current")
        self.assertIn("did not verify", status["reason"])

    def test_no_checkpoint_is_unmeasured_not_current(self):
        module = self.script()
        status = module.describe({}, now=self.at("2026-12-13T12:00:00Z"))
        self.assertEqual(status["state"], "unmeasured")
        self.assertIsNone(status["hours_since"])
