import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "ops"))

from estcheck import comparison, config  # noqa: E402
from estcheck.ledger import Ledger  # noqa: E402
import build_comparison  # noqa: E402


def proposition(predicate, obj, *, source="surface:terms", version=4):
    return {"subject": "counterparty", "predicate": predicate, "object": obj,
            "conditions": [], "exceptions": [], "geography": [],
            "temporal": {"observed_at": "2026-12-13T06:00:00Z"},
            "source": source,
            "extraction_method": {"method": "test", "version": version},
            "evidentiary_status": "first_party_claimed", "limitations": []}


class Base(unittest.TestCase):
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

    def observe(self, domain, source, observed_at, propositions=()):
        record = self.ledger.append_observation(
            domain, source, {"content_digest": observed_at}, "web",
            fetch_method="https", http_status=200, observed_at=observed_at)
        if propositions:
            self.ledger.store_propositions(record["id"], domain, list(propositions))
        return record


class SilenceTests(Base):
    def test_a_counterparty_that_says_nothing_is_unknown_not_a_denial(self):
        self.observe("silent.example", "surface:homepage", "2026-12-13T06:00:00Z")
        document = comparison.compare(self.ledger)
        self.assertEqual(document["counts"]["counterparties_observed"], 1)
        self.assertEqual(document["counts"]["counterparties_in_table"], 0)
        self.assertEqual(document["counts"]["counterparties_silent_on_all_three"], 1)
        rates = document["unknown_rates"]
        self.assertEqual(rates["refund_stated"]["found"], 0)
        self.assertEqual(rates["refund_stated"]["unknown"], 1)
        self.assertEqual(rates["refund_window"]["of"], 0)
        self.assertIsNone(rates["refund_window"]["unknown_fraction"])

    def test_silence_is_never_counted_as_a_stated_denial(self):
        self.observe("silent.example", "surface:homepage", "2026-12-13T06:00:00Z")
        document = comparison.compare(self.ledger)
        self.assertEqual(document["counts"]["with_refund_denied"], 0)
        self.assertEqual(document["counts"]["with_refund_available"], 0)

    def test_the_unknown_rate_is_counted_over_every_observed_counterparty(self):
        for index in range(4):
            self.observe(f"silent{index}.example", "surface:homepage",
                         "2026-12-13T06:00:00Z")
        self.observe("talker.example", "surface:terms", "2026-12-13T06:00:00Z",
                     [proposition("refund_window",
                                  {"available": True, "days": 30, "full": False})])
        rates = comparison.compare(self.ledger)["unknown_rates"]
        self.assertEqual(rates["refund_stated"]["of"], 5)
        self.assertEqual(rates["refund_stated"]["found"], 1)
        self.assertEqual(rates["refund_stated"]["unknown_fraction"], 0.8)
        self.assertEqual(rates["refund_stated"]["basis"], "every observed counterparty")


class DenialTests(Base):
    def test_a_stated_denial_is_an_answer_and_not_an_unknown(self):
        self.observe("denied.example", "surface:terms", "2026-12-13T06:00:00Z",
                     [proposition("refund_window", {"available": False, "days": None})])
        document = comparison.compare(self.ledger)
        self.assertEqual(document["counts"]["with_refund_denied"], 1)
        self.assertEqual(document["counts"]["with_refund_available"], 0)
        self.assertEqual(document["counts"]["with_refund_stated"], 1)
        rates = document["unknown_rates"]
        self.assertEqual(rates["refund_stated"]["found"], 1)
        self.assertEqual(rates["denials_are_answers"]["count"], 1)

    def test_the_window_question_is_not_asked_of_a_counterparty_offering_no_refund(self):
        self.observe("denied.example", "surface:terms", "2026-12-13T06:00:00Z",
                     [proposition("refund_window", {"available": False, "days": None})])
        rates = comparison.compare(self.ledger)["unknown_rates"]
        self.assertEqual(rates["refund_window"]["of"], 0)
        self.assertEqual(rates["refund_window"]["basis"],
                         "counterparties stating a refund is available")

    def test_a_denial_is_not_rendered_as_an_offered_refund(self):
        self.observe("denied.example", "surface:terms", "2026-12-13T06:00:00Z",
                     [proposition("refund_window", {"available": False, "days": None})])
        row = comparison.compare(self.ledger)["counterparties"][0]
        self.assertIs(row["refund"]["available"], False)
        self.assertFalse(row["refund"]["window_known"])


class RefundSelectionTests(Base):
    def test_a_dated_window_wins_over_an_undated_offer(self):
        self.observe("mixed.example", "surface:terms", "2026-12-13T06:00:00Z",
                     [proposition("refund_window", {"available": True, "days": None}),
                      proposition("refund_window", {"available": True, "days": 60,
                                                    "full": True})])
        row = comparison.compare(self.ledger)["counterparties"][0]
        self.assertEqual(row["refund"]["window_days"], 60)
        self.assertEqual(row["refund"]["statements"], 2)

    def test_an_offer_and_a_denial_on_different_products_are_both_kept(self):
        self.observe("mixed.example", "surface:terms", "2026-12-13T06:00:00Z",
                     [proposition("refund_window", {"available": False, "days": None}),
                      proposition("refund_window", {"available": True, "days": 30})])
        document = comparison.compare(self.ledger)
        row = document["counterparties"][0]
        self.assertEqual(row["refund"]["window_days"], 30)
        self.assertTrue(row["refund"]["negations_also_stated"])
        self.assertEqual(document["counts"]["with_refund_denial_beside_an_offer"], 1)

    def test_a_denial_only_is_not_reported_as_a_window(self):
        self.observe("denied.example", "surface:terms", "2026-12-13T06:00:00Z",
                     [proposition("refund_window", {"available": False, "days": None})])
        row = comparison.compare(self.ledger)["counterparties"][0]
        self.assertIsNone(row["refund"]["window_days"])
        self.assertFalse(row["refund"]["window_known"])


class CapabilityAndRenewalTests(Base):
    def test_components_are_collected_across_surfaces_without_duplicates(self):
        self.observe("agent.example", "surface:homepage", "2026-12-13T06:00:00Z",
                     [proposition("mcp_capability",
                                  {"protocol": "mcp", "component": "server"})])
        self.observe("agent.example", "surface:terms", "2026-12-13T07:00:00Z",
                     [proposition("mcp_capability",
                                  {"protocol": "mcp", "component": "servers"})])
        row = comparison.compare(self.ledger)["counterparties"][0]
        self.assertEqual(row["capability"]["components"], ["server", "servers"])

    def test_a_missing_component_does_not_crash_the_sort(self):
        self.observe("agent.example", "surface:homepage", "2026-12-13T06:00:00Z",
                     [proposition("mcp_capability", {"protocol": "mcp"})])
        row = comparison.compare(self.ledger)["counterparties"][0]
        self.assertEqual(row["capability"]["components"], [])

    def test_renewal_is_only_an_answer_when_the_value_is_present(self):
        self.observe("renew.example", "surface:terms", "2026-12-13T06:00:00Z",
                     [proposition("subscription_renewal", {"auto_renew": True})])
        document = comparison.compare(self.ledger)
        self.assertEqual(document["counts"]["with_renewal_stated"], 1)
        self.assertEqual(document["unknown_rates"]["renewal_terms"]["found"], 1)


class PriceExclusionTests(Base):
    def test_price_is_not_one_of_the_compared_predicates(self):
        self.assertNotIn("price", comparison.PREDICATES)

    def test_price_propositions_do_not_enter_the_table(self):
        self.observe("priced.example", "surface:pricing", "2026-12-13T06:00:00Z",
                     [proposition("price", {"amount": 20, "currency": "USD",
                                            "period": "month"})])
        document = comparison.compare(self.ledger)
        self.assertEqual(document["counts"]["counterparties_in_table"], 0)
        self.assertIn("prices are comparable", " ".join(document["does_not_establish"]))


class HeadBindingTests(Base):
    def test_the_head_is_a_binding_not_a_count(self):
        self.observe("one.example", "surface:homepage", "2026-12-13T06:00:00Z")
        document = comparison.compare(self.ledger)
        head = document["corpus_head"]
        self.assertEqual(head["chain_head"], 1)
        self.assertEqual(head["ledger_id"], self.ledger.ledger_id())
        self.assertEqual(head["head_hash"],
                         self.ledger.last_record()["record_hash"])
        self.assertEqual(len(head["head_hash"]), 64)

    def test_the_scope_restriction_selects_domains(self):
        self.observe("one.example", "surface:terms", "2026-12-13T06:00:00Z",
                     [proposition("refund_window", {"available": True, "days": 10})])
        self.observe("two.example", "surface:terms", "2026-12-13T06:00:00Z",
                     [proposition("refund_window", {"available": True, "days": 20})])
        document = comparison.compare(self.ledger, ["one.example"])
        self.assertEqual([r["domain"] for r in document["counterparties"]], ["one.example"])
        self.assertEqual(document["counts"]["counterparties_observed"], 1)


class BuilderTests(Base):
    def build(self, out, domains=None):
        self.ledger.close()
        self.addCleanup(lambda: None)
        import io
        import contextlib
        import os
        previous = os.getcwd()
        os.chdir(ROOT)
        argv = sys.argv
        sys.argv = ["build_comparison.py", "--out", str(out)]
        for domain in domains or []:
            sys.argv += ["--domain", domain]
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                code = build_comparison.main()
        finally:
            sys.argv = argv
            os.chdir(previous)
        return code

    def test_it_writes_a_product_a_markdown_rendering_and_a_manifest(self):
        self.observe("one.example", "surface:terms", "2026-12-13T06:00:00Z",
                     [proposition("refund_window",
                                  {"available": True, "days": 30, "full": False})])
        out = Path(self.tmp.name) / "out"
        self.assertEqual(self.build(out), 0)
        for name in ("comparison.json", "comparison.md", "manifest.json"):
            self.assertTrue((out / name).exists(), name)
        manifest = json.loads((out / "manifest.json").read_text())
        self.assertEqual(manifest["kind"], comparison.SNAPSHOT)
        self.assertEqual(manifest["corpus_head"]["chain_head"], 1)
        self.assertEqual(len(manifest["corpus_head"]["head_hash"]), 64)

    def test_every_manifest_digest_matches_the_bytes_on_disk(self):
        self.observe("one.example", "surface:terms", "2026-12-13T06:00:00Z",
                     [proposition("refund_window", {"available": True, "days": 30})])
        out = Path(self.tmp.name) / "out"
        self.build(out)
        manifest = json.loads((out / "manifest.json").read_text())
        for entry in manifest["files"]:
            path = out / entry["path"]
            self.assertEqual(build_comparison.sha256_file(path), entry["sha256"])
            self.assertEqual(path.stat().st_size, entry["size"])

    def test_the_markdown_states_silence_without_turning_it_into_a_denial(self):
        self.observe("denied.example", "surface:terms", "2026-12-13T06:00:00Z",
                     [proposition("refund_window", {"available": False, "days": None})])
        self.observe("silent.example", "surface:homepage", "2026-12-13T06:00:00Z")
        out = Path(self.tmp.name) / "out"
        self.build(out)
        text = (out / "comparison.md").read_text()
        self.assertIn("stated not available", text)
        self.assertIn("said nothing on any of these three conditions", text)
        self.assertIn("A stated denial is an answer", text)

    def test_the_generation_time_is_recorded_separately_from_the_observation_window(self):
        self.observe("one.example", "surface:terms", "2026-12-13T06:00:00Z",
                     [proposition("refund_window", {"available": True, "days": 30})])
        out = Path(self.tmp.name) / "out"
        self.build(out)
        document = json.loads((out / "comparison.json").read_text())
        self.assertEqual(document["observed_through"], "2026-12-13T06:00:00Z")
        self.assertNotEqual(document["generated_at"], document["observed_through"])


if __name__ == "__main__":
    unittest.main()


class SurfaceTests(Base):
    def test_the_rest_route_returns_the_snapshot_without_retained_text(self):
        self.observe("one.example", "surface:terms", "2026-12-13T06:00:00Z",
                     [proposition("refund_window", {"available": True, "days": 30})])
        from estcheck.api import App
        app = App(self.ledger)
        status, body = app.comparison([])
        self.assertEqual(status, 200)
        self.assertEqual(body["kind"], comparison.SNAPSHOT)
        self.assertEqual(body["counts"]["counterparties_in_table"], 1)
        self.assertIn("generated_at", body)
        self.assertNotIn("excerpt", json.dumps(body).lower())

    def test_an_unrestricted_route_call_covers_the_whole_corpus(self):
        self.observe("one.example", "surface:terms", "2026-12-13T06:00:00Z",
                     [proposition("refund_window", {"available": True, "days": 30})])
        self.observe("two.example", "surface:homepage", "2026-12-13T06:00:00Z")
        from estcheck.api import App
        status, body = App(self.ledger).comparison([])
        self.assertEqual(status, 200)
        self.assertEqual(body["counts"]["counterparties_observed"], 2)
        self.assertEqual(body["counts"]["counterparties_in_table"], 1)

    def test_the_mcp_tool_answers_a_star_question_over_the_same_module(self):
        self.observe("one.example", "surface:terms", "2026-12-13T06:00:00Z",
                     [proposition("refund_window", {"available": False, "days": None})])
        from estcheck import mcp_server
        body = mcp_server.comparison_payload(None)
        self.assertEqual(body["format"], "estcheck-comparison")
        self.assertEqual(body["counts"]["with_refund_denied"], 1)
        self.assertEqual(body["unknown_rates"]["refund_stated"]["of"], 1)


class SourceLinkTests(Base):
    def observe_with_url(self, domain, url, observed_at, propositions):
        record = self.ledger.append_observation(
            domain, "surface:terms",
            {"content_digest": observed_at, "url": url}, "web",
            fetch_method="https", http_status=200, observed_at=observed_at)
        self.ledger.store_propositions(record["id"], domain, propositions)
        return record

    def test_each_cited_observation_carries_the_page_it_read(self):
        self.observe_with_url(
            "one.example", "https://one.example/legal/terms", "2026-12-13T06:00:00Z",
            [proposition("refund_window", {"available": True, "days": 30})])
        row = comparison.compare(self.ledger)["counterparties"][0]
        self.assertEqual(row["evidence"][0]["source_url"],
                         "https://one.example/legal/terms")

    def test_an_observation_without_a_url_reports_null_rather_than_a_guess(self):
        self.observe("one.example", "surface:terms", "2026-12-13T06:00:00Z",
                     [proposition("refund_window", {"available": True, "days": 30})])
        row = comparison.compare(self.ledger)["counterparties"][0]
        self.assertIsNone(row["evidence"][0]["source_url"])

    def test_the_markdown_links_the_page_when_one_is_recorded(self):
        self.observe_with_url(
            "one.example", "https://one.example/legal/terms", "2026-12-13T06:00:00Z",
            [proposition("refund_window", {"available": True, "days": 30})])
        self.ledger.close()
        import contextlib
        import io
        import os
        out = Path(self.tmp.name) / "out"
        previous, cwd = sys.argv, os.getcwd()
        sys.argv = ["build_comparison.py", "--out", str(out)]
        os.chdir(ROOT)
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                build_comparison.main()
        finally:
            sys.argv, _ = previous, os.chdir(cwd)
        text = (out / "comparison.md").read_text()
        self.assertIn("[page](https://one.example/legal/terms)", text)
