import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from estcheck import collection, config  # noqa: E402
from estcheck.ledger import Ledger  # noqa: E402


def surface(kind, **extra):
    return {"surface_type": kind, **extra}


class FailureClassTests(unittest.TestCase):
    def test_a_stored_surface_has_no_failure_class(self):
        self.assertIsNone(collection.failure_class(surface("terms", stored=True)))

    def test_an_unchanged_surface_is_not_a_failure(self):
        self.assertIsNone(collection.failure_class(surface("terms", skipped_unchanged=True)))

    def test_a_refusal_is_reported_as_the_status_it_answered_with(self):
        self.assertEqual(collection.failure_class(surface("terms", failure="http_404")),
                         "failed:http_404")

    def test_a_timeout_is_named_as_a_timeout(self):
        self.assertEqual(collection.failure_class(surface("terms", failure="TimeoutError")),
                         "failed:timeout")
        self.assertEqual(collection.failure_class(
            surface("terms", failure="ReadTimeout: read timed out")), "failed:timeout")

    def test_an_unreachable_host_is_not_called_a_refusal(self):
        self.assertEqual(collection.failure_class(
            surface("terms", failure="ConnectionError: refused")), "failed:unreachable")
        self.assertEqual(collection.failure_class(
            surface("terms", failure="SSLError: certificate verify failed")),
            "failed:unreachable")

    def test_a_backoff_is_deferred_reading_and_not_a_failure(self):
        self.assertEqual(collection.failure_class(
            surface("terms", skipped="backoff")), "deferred:backoff")

    def test_robots_disallow_is_deferred_and_not_a_refusal(self):
        self.assertEqual(collection.failure_class(
            surface("terms", skipped="robots_disallow")), "deferred:robots_disallow")

    def test_an_unrecognised_error_is_admitted_rather_than_guessed(self):
        self.assertEqual(collection.failure_class(surface("terms", failure="WeirdError")),
                         "failed:other")


class EntityOutcomeTests(unittest.TestCase):
    def record(self, **entity):
        return collection.entity_outcomes({"results": [entity]})[0]

    def test_a_stored_observation_is_observed_with_its_identity(self):
        row = self.record(domain="a.example", observed=True,
                          surfaces=[surface("terms", stored=True, observation_id="obs-1",
                                            propositions=3)])
        self.assertEqual(row["outcome"], collection.OUTCOME_OBSERVED)
        self.assertEqual(row["observation_ids"], ["obs-1"])
        self.assertEqual(row["proposition_yield"], 3)
        self.assertFalse(row["retry_eligible"])

    def test_one_failed_surface_beside_a_stored_one_is_partial_not_success(self):
        row = self.record(domain="a.example", observed=True,
                          surfaces=[surface("terms", stored=True, observation_id="obs-1"),
                                    surface("pricing", failure="http_503")])
        self.assertEqual(row["outcome"], collection.OUTCOME_PARTIAL)
        self.assertEqual(row["failure_classes"], ["failed:http_503"])
        self.assertTrue(row["retry_eligible"])

    def test_an_entity_that_yielded_nothing_is_failed_and_never_called_silent(self):
        row = self.record(domain="a.example", observed=False,
                          surfaces=[surface("terms", failure="TimeoutError")])
        self.assertEqual(row["outcome"], collection.OUTCOME_FAILED)
        self.assertTrue(row["retry_eligible"])

    def test_an_entity_skipped_for_budget_is_deferred_rather_than_failed(self):
        row = collection.entity_outcomes(
            {"results": [{"domain": "a.example", "skipped": "budget_exhausted"}]})[0]
        self.assertEqual(row["outcome"], collection.OUTCOME_DEFERRED)
        self.assertFalse(row["retry_eligible"])

    def test_a_backoff_source_is_not_offered_for_retry_this_cycle(self):
        row = self.record(domain="a.example", observed=False,
                          surfaces=[surface("terms", skipped="backoff")])
        self.assertEqual(row["outcome"], collection.OUTCOME_DEFERRED)
        self.assertFalse(row["retry_eligible"])
        self.assertIn("backed off", row["not_retry_eligible_because"])

    def test_the_selection_reason_travels_with_the_record(self):
        rows = collection.entity_outcomes(
            {"results": [{"domain": "new.example", "observed": False, "surfaces": []},
                         {"domain": "old.example", "observed": False, "surfaces": []}]},
            selection={"new.example": {"reason": "never_observed", "last_observed": None},
                       "old.example": {"reason": "stale",
                                       "last_observed": "2026-12-13T00:00:00Z"}})
        self.assertEqual(rows[0]["selection"]["reason"], "never_observed")
        self.assertIsNone(rows[0]["selection"]["last_observed"])
        self.assertEqual(rows[1]["selection"]["reason"], "stale")

    def test_no_transport_detail_or_body_is_retained(self):
        row = self.record(domain="a.example", observed=False,
                          surfaces=[surface("terms", failure="ConnectionError: refused",
                                            url="https://a.example/terms",
                                            headers={"server": "x"}, body="secret page")])
        serialised = json.dumps(row)
        self.assertNotIn("secret page", serialised)
        self.assertNotIn("headers", serialised)
        self.assertNotIn("url", serialised)

    def test_the_surface_list_is_bounded(self):
        surfaces = [surface(f"s{index}", failure="http_500") for index in range(20)]
        row = self.record(domain="a.example", observed=False, surfaces=surfaces)
        self.assertEqual(len(row["surfaces"]), 8)


class SummaryTests(unittest.TestCase):
    def test_the_summary_counts_outcomes_and_failure_classes(self):
        records = collection.entity_outcomes({"results": [
            {"domain": "a.example", "observed": True,
             "surfaces": [surface("terms", stored=True, propositions=2)]},
            {"domain": "b.example", "observed": False,
             "surfaces": [surface("terms", failure="TimeoutError")]},
            {"domain": "c.example", "observed": False,
             "surfaces": [surface("terms", failure="TimeoutError")]},
        ]})
        summary = collection.outcome_summary(records)
        self.assertEqual(summary["entities"], 3)
        self.assertEqual(summary["by_outcome"], {"observed": 1, "failed": 2})
        self.assertEqual(summary["by_failure_class"], {"failed:timeout": 2})
        self.assertEqual(summary["proposition_yield"], 2)
        self.assertEqual(summary["retry_eligible"], 2)
        self.assertIn("not evidence that it has no commercial terms", summary["note"])


class LedgerCase(unittest.TestCase):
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

    def _restore_home(self):
        import os
        config.DEFAULT_HOME = self._previous_default
        if self._previous_home is None:
            os.environ.pop("ESTCHECK_HOME", None)
        else:
            os.environ["ESTCHECK_HOME"] = self._previous_home

    def observe(self, domain, observed_at="2026-12-13T06:00:00Z"):
        return self.ledger.append_observation(
            domain, "surface:homepage", {"content_digest": observed_at}, "web",
            fetch_method="https", http_status=200, observed_at=observed_at)


class SelectionTests(LedgerCase):
    def test_an_unobserved_entity_is_selected_because_it_was_never_observed(self):
        self.observe("seen.example")
        state = collection.selection_state(
            self.ledger, [{"domain": "seen.example"}, {"domain": "new.example"}])
        self.assertEqual(state["new.example"]["reason"], "never_observed")
        self.assertEqual(state["seen.example"]["reason"], "stale")

    def test_the_selection_reason_carries_the_previous_observation_time(self):
        self.observe("seen.example", "2026-12-13T04:00:00Z")
        self.observe("seen.example", "2026-12-13T09:00:00Z")
        state = collection.selection_state(self.ledger, [{"domain": "seen.example"}])
        self.assertEqual(state["seen.example"]["last_observed"], "2026-12-13T09:00:00Z")


class CollectRecordTests(LedgerCase):
    def test_a_collection_run_returns_one_record_per_selected_entity(self):
        cohort = {"name": "test", "entities": [{"domain": f"c{index}.example",
                                                "surfaces": ["terms"]}
                                               for index in range(3)]}

        def fetcher(url, timeout, headers=None):
            raise ConnectionError("refused")

        result = collection.collect(self.ledger, cohort,
                                    budget=collection.Budget(max_requests=40),
                                    limit_entities=3, fetcher=fetcher)
        self.assertEqual(len(result["outcomes"]), 3)
        self.assertEqual(result["outcome_summary"]["entities"], 3)
        for record in result["outcomes"]:
            self.assertEqual(record["selection"]["reason"], "never_observed")
            self.assertFalse(record["observation_ids"])


class CommandLineTests(LedgerCase):
    def test_the_collect_command_writes_the_outcomes_file_it_is_asked_for(self):
        import ledger as ledger_cli
        cohort = Path(self.tmp.name) / "cohort.json"
        cohort.write_text(json.dumps({"name": "test", "entities": [
            {"domain": "cli.example", "surfaces": ["terms"]}]}))
        outcomes = Path(self.tmp.name) / "outcomes.json"
        import contextlib
        import io
        previous = sys.argv
        sys.argv = ["ledger.py", "collect", "--cohort", str(cohort), "--limit", "1",
                    "--outcomes", str(outcomes)]
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                ledger_cli.main()
        finally:
            sys.argv = previous
        document = json.loads(outcomes.read_text())
        self.assertEqual(document["format"], "estcheck-acquisition-outcomes")
        self.assertEqual(len(document["outcomes"]), 1)
        self.assertIn("summary", document)


class CustodyCarryTests(unittest.TestCase):
    def test_the_outcome_file_is_carried_beside_the_set_and_says_it_is_not_in_the_manifest(self):
        sys.path.insert(0, str(ROOT / "ops"))
        import acquire_cycle
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            home.mkdir()
            dest = Path(tmp) / "set"
            dest.mkdir()
            (home / acquire_cycle.OUTCOMES_FILE).write_text('{"format": "x"}')
            carried = acquire_cycle.carry_outcomes(home, dest)
            self.assertEqual(carried["file"], acquire_cycle.OUTCOMES_FILE)
            self.assertFalse(carried["covered_by_manifest"])
            self.assertEqual(len(carried["sha256"]), 64)
            self.assertTrue((dest / acquire_cycle.OUTCOMES_FILE).exists())

    def test_a_cycle_with_no_outcomes_file_carries_nothing_rather_than_an_empty_file(self):
        sys.path.insert(0, str(ROOT / "ops"))
        import acquire_cycle
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            home.mkdir()
            dest = Path(tmp) / "set"
            dest.mkdir()
            self.assertIsNone(acquire_cycle.carry_outcomes(home, dest))
            self.assertFalse((dest / acquire_cycle.OUTCOMES_FILE).exists())


class EntityFailureTests(unittest.TestCase):
    def test_a_homepage_that_answered_with_an_error_is_failed_not_unknown(self):
        row = collection.entity_outcomes({"results": [
            {"domain": "a.example", "observed": False, "surfaces": [],
             "failure": "homepage_http_403"}]})[0]
        self.assertEqual(row["outcome"], collection.OUTCOME_FAILED)
        self.assertEqual(row["failure_classes"], ["failed:homepage_http_403"])
        self.assertTrue(row["retry_eligible"])

    def test_a_surface_failure_takes_precedence_over_the_entity_summary(self):
        row = collection.entity_outcomes({"results": [
            {"domain": "a.example", "observed": False, "failure": "homepage_http_403",
             "surfaces": [surface("terms", failure="http_429")]}]})[0]
        self.assertEqual(row["failure_classes"], ["failed:http_429"])

    def test_an_entity_with_nothing_recorded_at_all_is_admitted_as_unknown(self):
        row = collection.entity_outcomes({"results": [
            {"domain": "a.example", "observed": False, "surfaces": []}]})[0]
        self.assertEqual(row["outcome"], collection.OUTCOME_UNKNOWN)
        self.assertTrue(row["retry_eligible"])


class CandidateSelectionTests(LedgerCase):
    def fetcher(self, pages, robots, calls):
        import urllib.parse

        class Response:
            def __init__(self, text, status=200):
                self.status_code = status
                self.text = text
                self.headers = {"Content-Type": "text/html"}

        def fetch(url):
            calls.append(url)
            parts = urllib.parse.urlsplit(url)
            if parts.path == "/robots.txt":
                return Response(robots)
            path = parts.path or "/"
            page = pages.get(path)
            if page is None:
                return Response("not found", 404)
            return Response(page)

        return fetch

    def collect_one(self, pages, robots, surface="terms"):
        calls = []
        cohort = {"name": "cohort", "entities": [
            {"domain": "gate.example", "surfaces": [surface], "max_surfaces": 3}]}
        result = collection.collect(self.ledger, cohort,
                                    budget=collection.Budget(max_requests=40, delay=0),
                                    fetcher=self.fetcher(pages, robots, calls))
        return result, calls

    def test_a_robots_blocked_path_does_not_abandon_the_whole_surface(self):
        # A plain Disallow is a prefix rule, so it covers /terms-of-service as well.
        # The collector used to stop at the first candidate; it now walks the
        # permitted ones and finds /legal/terms.
        robots = "User-agent: *\nDisallow: /terms\n"
        result, calls = self.collect_one(
            {"/": "<html><body>gate</body></html>",
             "/legal/terms": "<html><body>refunds within 30 days</body></html>"},
            robots)
        self.assertNotIn("https://gate.example/terms", calls)
        self.assertNotIn("https://gate.example/terms-of-service", calls)
        self.assertIn("https://gate.example/legal/terms", calls)
        self.assertEqual(result["outcomes"][0]["outcome"], collection.OUTCOME_OBSERVED)

    def test_a_path_robots_allows_is_fetched(self):
        _result, calls = self.collect_one(
            {"/": "<html><body>gate</body></html>",
             "/terms": "<html><body>refunds within 30 days</body></html>"}, robots="")
        self.assertIn("https://gate.example/terms", calls)

    def test_every_candidate_blocked_is_recorded_as_a_robots_refusal(self):
        result, calls = self.collect_one({}, robots="User-agent: *\nDisallow: /\n")
        self.assertEqual(calls, ["https://gate.example/robots.txt"])
        skips = [s.get("skipped") for s in result["results"][0]["surfaces"]]
        self.assertIn("robots_disallow", skips)
        # Honouring robots.txt is a choice, not a failure, and it is not retried:
        # the site has said it does not want this read.
        self.assertEqual(result["outcomes"][0]["outcome"]
                         in (collection.OUTCOME_DEFERRED, collection.OUTCOME_PARTIAL),
                         True)
        self.assertIn("deferred:robots_disallow",
                      result["outcomes"][0]["failure_classes"])

    def test_a_surface_with_no_permitted_candidate_is_recorded_rather_than_dropped(self):
        result, _calls = self.collect_one(
            {"/": "<html><body>gate</body></html>"}, robots="",
            surface="cancellation")
        types = [s.get("surface_type") for s in result["results"][0]["surfaces"]]
        self.assertIn("cancellation", types)

if __name__ == "__main__":
    unittest.main()


class FailureCauseTests(LedgerCase):
    class Response:
        def __init__(self, text, status=200):
            self.status_code = status
            self.text = text
            self.headers = {"Content-Type": "text/html"}

    def fetcher(self, robots_text, homepage):
        def fetch(url):
            if url.endswith("/robots.txt"):
                return self.Response(robots_text)
            if isinstance(homepage, Exception):
                raise homepage
            return homepage
        return fetch

    def test_a_homepage_exception_keeps_its_cause_instead_of_being_summarised_away(self):
        cohort = {"name": "cohort", "entities": [
            {"domain": "slow.example", "surfaces": ["terms"], "max_surfaces": 3}]}
        result = collection.collect(self.ledger, cohort,
                                    budget=collection.Budget(max_requests=40, delay=0),
                                    fetcher=self.fetcher("", TimeoutError("timed out")))
        self.assertEqual(result["results"][0]["failure"],
                         "TimeoutError: timed out")
        self.assertEqual(result["outcomes"][0]["failure_classes"],
                         ["failed:timeout"])

    def test_an_http_error_is_reported_with_its_status(self):
        cohort = {"name": "cohort", "entities": [
            {"domain": "gate.example", "surfaces": ["terms"], "max_surfaces": 3}]}
        result = collection.collect(self.ledger, cohort,
                                    budget=collection.Budget(max_requests=40, delay=0),
                                    fetcher=self.fetcher("", self.Response("no", 403)))
        self.assertEqual(result["results"][0]["failure"], "homepage_http_403")
        self.assertEqual(result["outcomes"][0]["failure_classes"],
                         ["failed:homepage_http_403"])
