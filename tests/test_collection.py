import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from estcheck import collection, config
from estcheck.ledger import Ledger

HOME = """<html><body>
<p>This website is operated by Example Commerce LLC.</p>
<a href="/terms">Terms of Service</a>
<a href="/refund-policy">Refund policy</a>
<p>Our API is available.</p>
</body></html>"""

TERMS = """<html><body>
<p>Refunds within 30 days of purchase.</p>
<p>These terms are effective January 15, 2027.</p>
</body></html>"""

TERMS_NARROWED = """<html><body>
<p>Refunds within 10 days of purchase.</p>
<p>These terms are effective January 15, 2027.</p>
</body></html>"""


class FakeResponse:
    def __init__(self, text, status=200):
        self.text = text
        self.status_code = status
        self.headers = {"Content-Type": "text/html"}


def make_fetcher(pages, robots="User-agent: *\nDisallow: /private\n"):
    import urllib.parse

    def fetch(url):
        parts = urllib.parse.urlsplit(url)
        if parts.path == "/robots.txt":
            return FakeResponse(robots)
        path = parts.path or "/"
        page = pages.get(path)
        if page is None and path != "/":
            page = pages.get(path.rstrip("/"))
        if page is None:
            return FakeResponse("not found", 404)
        if isinstance(page, Exception):
            raise page
        if isinstance(page, tuple):
            return FakeResponse(*page)
        return FakeResponse(page)
    return fetch


class CollectionTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ["ESTCHECK_HOME"] = self.tmp.name
        config.DEFAULT_HOME = Path(self.tmp.name)
        self.ledger = Ledger(db_path=Path(self.tmp.name) / "ledger.db")
        self.addCleanup(self.ledger.close)

    def cohort(self, domains=("example.com",)):
        return {"name": "test-cohort",
                "entities": [{"domain": d, "category": "test",
                              "surfaces": ["terms", "refund"], "max_surfaces": 2}
                             for d in domains]}


class TestRobots(unittest.TestCase):
    def test_disallowed_paths_are_refused(self):
        text = "User-agent: *\nDisallow: /terms\n"
        self.assertFalse(collection.robots_allows(text, "/terms"))
        self.assertTrue(collection.robots_allows(text, "/pricing"))

    def test_allow_overrides_disallow(self):
        text = "User-agent: *\nDisallow: /legal\nAllow: /legal/terms\n"
        self.assertTrue(collection.robots_allows(text, "/legal/terms"))

    def test_no_robots_means_allowed(self):
        self.assertTrue(collection.robots_allows("", "/terms"))


class TestCollection(CollectionTestCase):
    def run_collect(self, pages, robots=None, **kwargs):
        fetcher = make_fetcher(pages, robots if robots is not None else
                               "User-agent: *\nDisallow:\n")
        budget = collection.Budget(max_requests=kwargs.pop("max_requests", 20), delay=0)
        return collection.collect(self.ledger, self.cohort(**kwargs), budget=budget,
                                  fetcher=fetcher)

    def test_first_run_stores_pages_and_assertions(self):
        result = self.run_collect({"/": HOME, "/terms": TERMS, "/refund-policy": TERMS})
        counts = result["counts"]
        self.assertEqual(counts["entities_attempted"], 1)
        self.assertEqual(counts["entities_observed"], 1)
        self.assertGreaterEqual(counts["stored"], 2)
        self.assertEqual(counts["changes"], 0)
        self.assertGreater(self.ledger.assets_summary()["commercial_assertions"], 0)
        self.assertEqual(self.ledger.collection_runs()[0]["status"], "completed")

    def test_second_identical_run_deduplicates(self):
        pages = {"/": HOME, "/terms": TERMS, "/refund-policy": TERMS}
        self.run_collect(pages)
        before = self.ledger.assets_summary()["observations_total"]
        second = self.run_collect(pages)
        self.assertGreaterEqual(second["counts"]["skipped_unchanged"], 1)
        self.assertEqual(self.ledger.assets_summary()["observations_total"], before)

    def test_narrowed_refund_window_is_a_consequential_change(self):
        self.run_collect({"/": HOME, "/terms": TERMS, "/refund-policy": TERMS})
        self.run_collect({"/": HOME, "/terms": TERMS_NARROWED,
                          "/refund-policy": TERMS})
        changes = self.ledger.changes(domain="example.com")
        material = [c for c in changes if c["consequential"]]
        self.assertTrue(material)
        detail = material[0]["detail"]
        self.assertEqual(detail["deltas"][0]["direction"], "narrower")
        self.assertTrue(detail["deltas"][0]["material"])

    def test_failed_retrieval_is_recorded_but_not_a_change(self):
        self.run_collect({"/": HOME, "/terms": TERMS})
        second = self.run_collect({"/": OSError("connection reset")})
        self.assertTrue(second["counts"]["failures"] >= 1)
        for change in self.ledger.changes(domain="example.com"):
            self.assertFalse(change["consequential"])
        attempts = self.ledger.retrieval_attempts(domain="example.com")
        self.assertTrue(any(a["ok"] == 0 for a in attempts))

    def test_robots_disallow_skips_surface_without_observation(self):
        result = self.run_collect(
            {"/": HOME, "/terms": TERMS},
            robots="User-agent: *\nDisallow: /terms\n")
        skipped = [s for s in result["results"][0]["surfaces"] if s.get("skipped")]
        self.assertTrue(any("robots" in str(s.get("skipped")) for s in skipped))
        stored_sources = {o["source"] for o in self.ledger.observations(domain="example.com")}
        self.assertNotIn("surface:terms", stored_sources)

    def test_budget_stops_collection_and_is_recorded(self):
        result = self.run_collect({"/": HOME, "/terms": TERMS, "/refund-policy": TERMS},
                                  max_requests=1)
        self.assertLessEqual(result["counts"]["requests"], 1)
        run = self.ledger.collection_runs()[0]
        self.assertEqual(run["status"], "completed")

    def test_blocked_homepage_is_not_a_disappearance(self):
        result = self.run_collect({"/": ("blocked", 403)})
        self.assertFalse(result["results"][0]["observed"])
        self.assertFalse(self.ledger.changes(domain="example.com"))

    def test_cohort_validation_rejects_duplicates_and_unknown_surfaces(self):
        with self.assertRaises(ValueError):
            collection.load_cohort(self._write({"entities": [
                {"domain": "a.com", "surfaces": ["terms"]},
                {"domain": "a.com", "surfaces": ["terms"]}]}))
        with self.assertRaises(ValueError):
            collection.load_cohort(self._write({"entities": [
                {"domain": "a.com", "surfaces": ["everything"]}]}))

    def test_discovered_links_are_same_host_only(self):
        discovered = collection._discover(
            '<a href="https://evil.example/terms">Terms</a>'
            '<a href="/terms">Terms</a>', "https://example.com")
        self.assertEqual(discovered.get("terms"), "https://example.com/terms")

    def _write(self, payload):
        import json
        path = Path(self.tmp.name) / "cohort.json"
        path.write_text(json.dumps(payload))
        return path


if __name__ == "__main__":
    unittest.main()


class TestMonitors(CollectionTestCase):
    def test_monitor_run_records_events_only_for_real_changes(self):
        self.ledger.create_monitor("public", "example.com", ["terms"])
        pages = {"/": HOME, "/terms": TERMS}
        first = collection.run_monitors(self.ledger, budget=collection.Budget(max_requests=10, delay=0),
                                        fetcher=make_fetcher(pages))
        self.assertEqual(first["monitors_run"], 1)
        self.assertEqual(first["results"][0]["events"], [])
        second = collection.run_monitors(
            self.ledger, budget=collection.Budget(max_requests=10, delay=0),
            fetcher=make_fetcher({"/": HOME, "/terms": TERMS_NARROWED}))
        events = second["results"][0]["events"]
        self.assertTrue(events)
        self.assertTrue(events[0]["change_id"])
        self.assertEqual(len(self.ledger.monitor_events(events[0]["monitor_id"])), len(events))

    def test_monitor_run_emits_nothing_when_retrieval_fails(self):
        self.ledger.create_monitor("public", "example.com", ["terms"])
        collection.run_monitors(self.ledger, budget=collection.Budget(max_requests=10, delay=0),
                                fetcher=make_fetcher({"/": HOME, "/terms": TERMS}))
        failed = collection.run_monitors(
            self.ledger, budget=collection.Budget(max_requests=10, delay=0),
            fetcher=make_fetcher({"/": OSError("reset")}))
        self.assertEqual(failed["results"][0]["events"], [])
        self.assertIn("no event is emitted", failed["note"])


class TestCollectionEconomics(CollectionTestCase):
    def test_robots_decision_is_cached_across_runs(self):
        pages = {"/": HOME, "/terms": TERMS}
        calls = []

        base = make_fetcher(pages, "User-agent: *\nDisallow:\n")

        def counting(url, headers=None):
            calls.append(url)
            return base(url)

        collection.collect(self.ledger, self.cohort(),
                           budget=collection.Budget(max_requests=10, delay=0), fetcher=counting)
        first = len(calls)
        collection.collect(self.ledger, self.cohort(),
                           budget=collection.Budget(max_requests=10, delay=0), fetcher=counting)
        second = len(calls) - first
        self.assertLess(second, first)
        robots_calls = [url for url in calls if url.endswith("robots.txt")]
        self.assertEqual(len(robots_calls), 1)

    def test_inaccessible_surface_backs_off_instead_of_retrying_every_run(self):
        blocked = {"/": ("blocked", 403)}
        result = collection.collect(
            self.ledger, self.cohort(),
            budget=collection.Budget(max_requests=10, delay=0),
            fetcher=make_fetcher(blocked))
        second = collection.collect(
            self.ledger, self.cohort(),
            budget=collection.Budget(max_requests=10, delay=0),
            fetcher=make_fetcher(blocked))
        self.assertEqual(second["counts"]["requests"], 0)
        self.assertEqual(second["results"][0].get("skipped"), "backoff")
        policy = self.ledger.surface_due("example.com", "surface:homepage")
        self.assertFalse(policy["due"])
        self.assertIn("backing off", policy["reason"])

    def test_conditional_request_304_avoids_storing_again(self):
        pages = {"/": HOME, "/terms": TERMS}

        def conditional(url, headers=None):
            if url.endswith("robots.txt"):
                return FakeResponse("User-agent: *\nDisallow:\n")
            if headers and headers.get("If-None-Match"):
                return FakeResponse("", 304)
            response = make_fetcher(pages)(url)
            response.headers["ETag"] = '"v1"'
            return response

        collection.collect(self.ledger, self.cohort(),
                           budget=collection.Budget(max_requests=10, delay=0),
                           fetcher=conditional)
        before = self.ledger.assets_summary()["observations_total"]
        second = collection.collect(self.ledger, self.cohort(),
                                    budget=collection.Budget(max_requests=10, delay=0),
                                    fetcher=conditional)
        self.assertGreaterEqual(second["counts"]["skipped_unchanged"], 1)
        self.assertEqual(self.ledger.assets_summary()["observations_total"], before)

    def test_recovery_resets_backoff(self):
        blocked = {"/": ("blocked", 403)}
        collection.collect(self.ledger, self.cohort(),
                           budget=collection.Budget(max_requests=10, delay=0),
                           fetcher=make_fetcher(blocked))
        self.assertFalse(self.ledger.surface_due("example.com", "surface:homepage")["due"])
        self.ledger.record_surface_result("example.com", "surface:homepage", 200)
        self.assertTrue(self.ledger.surface_due("example.com", "surface:homepage")["due"])
