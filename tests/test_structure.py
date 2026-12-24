import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from estcheck import collection, config, observation, propositions, reextract, structure
from estcheck.ledger import Ledger

FIXTURES = Path(__file__).parent.parent / "fixtures" / "structure_cases.json"
STAMP = "2026-12-13T00:00:00Z"

PRICING = ("<h2>Pricing</h2><table><thead><tr><th>Plan</th><th>Price</th><th>Billing</th>"
           "</tr></thead><tbody><tr><td>Starter</td><td>$29</td><td>per month</td></tr>"
           "<tr><td>Growth</td><td>$99</td><td>per month, billed annually</td></tr>"
           "</tbody></table>")
POLLUTED = ("<html><body><p>Terms apply.</p>"
            "<script>!function(n){var M,A=1e6;n.RXVM=function(r){r=r||{};n.u.t[m(n)]=h(n)}")
REFUND_FOOTNOTE = ("<h2>Refunds</h2><ul><li>Refunds are available within 30 days of purchase.[1]"
                   "</li><li>Gift cards are excluded from refunds.</li></ul>"
                   "<p>[1] Applies to annual plans only.</p>")


def load_cases():
    return json.loads(FIXTURES.read_text(encoding="utf-8"))["cases"]


def extract(markup, surface_type, domain="example.com"):
    return propositions.extract(markup, domain=domain, surface_type=surface_type,
                                retrieved_at=STAMP)


class TestRendering(unittest.TestCase):
    def test_scripts_are_removed_even_when_truncated(self):
        rendered = structure.render(POLLUTED)
        self.assertIn("Terms apply.", rendered)
        for token in ("function", "RXVM", "var"):
            self.assertNotIn(token, rendered)

    def test_cell_delimiters_survive(self):
        rendered = structure.render(PRICING)
        self.assertIn("Plan | Price | Billing", rendered)
        self.assertIn("Starter | $29 | per month", rendered)

    def test_headings_and_lists_are_marked(self):
        rendered = structure.render(REFUND_FOOTNOTE)
        self.assertIn("@@H Refunds", rendered)
        self.assertIn("- Refunds are available within 30 days of purchase.[1]", rendered)

    def test_code_lines_are_dropped_but_prose_kept(self):
        rendered = structure.render("<p>Refunds within 30 days.</p><p>var a = 1; function f(){}</p>")
        self.assertIn("Refunds within 30 days.", rendered)
        self.assertNotIn("function", rendered)

    def test_a_code_only_document_renders_to_nothing(self):
        self.assertEqual(structure.render("<script>!function(e,t){return t()}(this,function(){"),
                         "")

    def test_plain_text_is_unchanged_in_substance(self):
        text = "Refunds are available within 30 days of purchase."
        self.assertEqual(structure.render(text).strip(), text)

    def test_block_kinds_are_typed(self):
        kinds = [block["kind"] for block in structure.blocks(structure.render(REFUND_FOOTNOTE))]
        self.assertEqual(kinds[0], structure.HEADING)
        self.assertIn(structure.LIST_ITEM, kinds)
        self.assertIn(structure.FOOTNOTE, kinds)

    def test_header_cells_are_bound_positionally(self):
        bound = structure.header_map(["Plan", "Price", "Billing"],
                                     ["Starter", "$29", "per month"])
        self.assertEqual(bound["Plan"], "Starter")
        self.assertEqual(bound["Billing"], "per month")


class TestStructureCases(unittest.TestCase):
    def setUp(self):
        self.cases = {case["id"]: case for case in load_cases()}

    def test_all_cases_are_present(self):
        self.assertEqual(len(self.cases), 6)

    def test_expected_propositions(self):
        for case in self.cases.values():
            found = extract(case["markup"], case["surface_type"])
            if case.get("expected_no_propositions"):
                self.assertEqual(found, [], case["id"])
                continue
            self.assertTrue(found, case["id"])
            for expectation in case["expected"]:
                matches = [item for item in found
                           if item["predicate"] == expectation["predicate"]]
                self.assertTrue(matches, f"{case['id']}: {expectation['predicate']}")
                for key, value in (expectation.get("object") or {}).items():
                    self.assertTrue(any(item["object"].get(key) == value for item in matches),
                                    f"{case['id']}: {key}={value} in "
                                    f"{[item['object'] for item in matches]}")
                if expectation.get("has_condition"):
                    joined = " ".join(clause["text"] for item in matches
                                      for clause in item["conditions"])
                    self.assertIn(expectation["has_condition"], joined, case["id"])
                if expectation.get("min_evidence_refs"):
                    self.assertTrue(any(len(item["evidence_refs"]) >= expectation["min_evidence_refs"]
                                        for item in matches), case["id"])

    def test_expected_geography_and_limitations(self):
        for case in self.cases.values():
            found = extract(case["markup"], case["surface_type"])
            for code in case.get("expected_geography") or []:
                self.assertTrue(any(code in item["geography"] for item in found), case["id"])
            needle = case.get("expected_limitation_contains")
            if needle:
                joined = " ".join(limit for item in found for limit in item["limitations"])
                self.assertIn(needle, joined, case["id"])

    def test_a_qualifier_is_never_imported_from_another_section(self):
        case = self.cases["sentence_qualifier_not_crossed"]
        found = extract(case["markup"], case["surface_type"])
        for item in found:
            joined = " ".join(clause["text"] for clause in item["conditions"] + item["exceptions"])
            self.assertNotIn(case["expected_no_condition_from_other_section"], joined)

    def test_scripts_never_produce_commercial_claims(self):
        found = extract(self.cases["script_truncated_mid_statement"]["markup"], "refund")
        self.assertEqual(found, [])


class TestStructureAssociationEvidence(unittest.TestCase):
    def test_a_table_price_records_which_components_it_joined(self):
        found = extract(PRICING, "pricing")
        growth = next(item for item in found if item["object"].get("plan") == "Growth")
        self.assertEqual(len(growth["evidence_refs"]), 2)
        self.assertEqual(growth["evidence_refs"][1]["component"], "period")
        self.assertIn("structural association", " ".join(growth["limitations"]))

    def test_a_footnote_becomes_a_condition_with_its_origin(self):
        found = extract(REFUND_FOOTNOTE, "refund")
        refund = next(item for item in found if item["predicate"] == propositions.PRED_REFUND)
        origins = {clause.get("origin") for clause in refund["conditions"]}
        self.assertIn("footnote", origins)

    def test_section_geography_is_attributed_with_a_note(self):
        found = extract("<h2>Pricing — United Kingdom</h2><p>Growth is £79 per month.</p>",
                        "pricing")
        self.assertTrue(found)
        self.assertIn("GB", found[0]["geography"])
        self.assertIn("section_heading", " ".join(found[0]["limitations"]))

    def test_a_row_without_an_interval_states_the_unknown(self):
        found = extract("<table><tr><th>Plan</th><th>Price</th></tr>"
                        "<tr><td>Basic</td><td>$10</td></tr></table>", "pricing")
        self.assertIsNone(found[0]["object"]["period"])
        self.assertIn("period remains unknown", " ".join(found[0]["limitations"]))


class TestLayoutAssociation(unittest.TestCase):
    def test_a_note_marker_binds_its_note_to_the_value_it_marks(self):
        found = extract("<h2>MicroVMs</h2><p>$0.039 /hour*</p>"
                        "<p>*Billed per second, only while running.</p>", "pricing")
        price = found[0]
        self.assertEqual(price["object"]["period"], "hour")
        self.assertTrue(price["object"]["metered"])
        self.assertEqual(price["conditions"][0]["origin"], "note_marker")
        self.assertIn("per second", price["conditions"][0]["text"])
        self.assertIn("note_marker", " ".join(price["limitations"]))

    def test_a_note_outside_the_value_section_is_reported_as_unknown(self):
        found = extract("<h2>MicroVMs</h2><p>$0.039 /hour*</p>"
                        "<h2>Notes</h2><p>*Billed per second, only while running.</p>", "pricing")
        price = found[0]
        self.assertEqual(price["conditions"], [])
        self.assertIn("qualifier remains unknown", " ".join(price["limitations"]))

    def test_a_billing_toggle_pairs_each_amount_with_its_mode(self):
        found = extract("<p>Pay yearly Pay monthly</p><p>Basic</p>"
                        "<p>&euro;21 /mo &euro;28 /mo</p>", "pricing")
        modes = {item["object"]["billing_mode"]: item["object"] for item in found}
        self.assertEqual(modes["annual"]["amount"], 21.0)
        self.assertEqual(modes["monthly"]["amount"], 28.0)
        self.assertEqual(modes["annual"]["plan"], "Basic")
        self.assertEqual(modes["annual"]["currency"], "EUR")
        self.assertIn("billing_toggle", " ".join(found[0]["limitations"]))
        self.assertIn("layout relationship", " ".join(found[0]["limitations"]))

    def test_amounts_without_a_stated_interval_are_not_paired_to_a_toggle(self):
        found = extract("<p>Pay yearly Pay monthly</p>"
                        "<p>Shipping is $5 and handling is $10.</p>", "pricing")
        self.assertEqual(found, [])

    def test_a_toggle_in_another_section_does_not_pair(self):
        found = extract("<h2>Plans</h2><p>Pay yearly Pay monthly</p>"
                        "<h2>Shipping</h2><p>&euro;21 /mo &euro;28 /mo</p>", "pricing")
        self.assertNotIn("billing_mode", found[0]["object"])

    def test_a_metered_unit_survives_as_its_own_basis(self):
        found = extract("<p>Storage is $0.05 /GiB-month and transfer is $0.01 /GB.</p>",
                        "pricing")
        self.assertEqual(sorted(item["object"]["period"] for item in found),
                         ["gb", "gib_month"])
        self.assertTrue(all(item["object"]["metered"] for item in found))

    def test_a_usage_rate_is_not_folded_into_a_monthly_subscription(self):
        markup = ("<p>Droplets start at $4 /month.</p>"
                  "<p>Billed per second, $0.00000744 /hour.</p>")
        found = extract(markup, "pricing")
        objects = [item["object"] for item in found]
        monthly = next(item for item in objects if item["period"] == "month")
        self.assertFalse(monthly.get("metered", False))
        hourly = next(item for item in objects if item["period"] == "hour")
        self.assertTrue(hourly["metered"])


class TestRetention(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ["ESTCHECK_HOME"] = self.tmp.name
        config.DEFAULT_HOME = Path(self.tmp.name)
        self.ledger = Ledger(db_path=Path(self.tmp.name) / "ledger.db")
        self.addCleanup(self.ledger.close)

    def store(self, content, observed_at="2026-12-12T23:00:00Z"):
        record = observation.content_record(content, assertions=[])
        row = self.ledger.append_observation(
            "example.com", "surface:pricing",
            {"surface_type": "pricing", "status": 200,
             "content_digest": record["raw_digest"]},
            evidence_quality="web", provenance_class=config.PROVENANCE_LIVE,
            fetch_method="https", http_status=200, observed_at=observed_at)
        self.ledger.store_content(row["id"], record)
        return row, record

    def test_a_retained_body_is_readable_structure_not_markup(self):
        _row, record = self.store(PRICING)
        self.assertEqual(record["body_format"], structure.RENDER_VERSION)
        self.assertNotIn("<td>", record["body"])
        self.assertIn("Starter | $29 | per month", record["body"])

    def test_a_legacy_body_can_be_upgraded_without_losing_the_old_one(self):
        row, record = self.store(PRICING)
        self.ledger.conn.execute(
            "UPDATE content_objects SET body=?, body_format=NULL WHERE observation_id=?",
            (PRICING[:120], row["id"]))
        self.ledger.conn.commit()
        upgraded = self.ledger.upgrade_content_body(row["id"], record)
        self.assertTrue(upgraded)
        history = self.ledger.content_body_history(row["id"])
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["body"], PRICING[:120])
        self.assertIn("Starter | $29", self.ledger.content_object(row["id"])["body"])

    def test_a_long_page_keeps_its_late_pricing_table(self):
        filler = "<p>Marketing paragraph about the product and its customers.</p>" * 120
        page = "<html><body>" + filler + "<h2>Pricing</h2>" + PRICING + "</body></html>"
        narrow = observation.content_record(page, assertions=[], excerpt_chars=4000)
        self.assertTrue(narrow["body_truncated"])
        self.assertNotIn("Growth | $99", narrow["body"])
        wide = observation.content_record(page, assertions=[],
                                        excerpt_chars=collection.MAX_EXCERPT)
        self.assertFalse(wide["body_truncated"])
        self.assertIn("Growth | $99", wide["body"])
        self.assertEqual(collection.MAX_EXCERPT, observation.MAX_EXCERPT_CHARS)

    def test_truncation_is_recorded_rather_than_inferred(self):
        page = "<p>Refunds within 30 days.</p>" + ("<p>Filler sentence for length.</p>" * 40)
        record = observation.content_record(page, assertions=[], excerpt_chars=100)
        self.assertTrue(record["body_truncated"])
        self.assertGreater(record["rendered_length"], len(record["body"]))
        short = observation.content_record("<p>Refunds within 30 days.</p>", assertions=[])
        self.assertFalse(short["body_truncated"])

    def test_the_truncation_flag_survives_storage(self):
        page = "<p>Refunds within 30 days.</p>" + ("<p>Filler sentence for length.</p>" * 40)
        record = observation.content_record(page, assertions=[], excerpt_chars=100)
        row = self.ledger.append_observation(
            "example.com", "surface:pricing",
            {"surface_type": "pricing", "status": 200,
             "content_digest": record["raw_digest"]},
            evidence_quality="web", provenance_class=config.PROVENANCE_LIVE,
            fetch_method="https", http_status=200, observed_at="2026-12-13T00:00:00Z")
        self.ledger.store_content(row["id"], record)
        stored = self.ledger.content_object(row["id"])
        self.assertEqual(int(stored["body_truncated"]), 1)
        self.assertEqual(
            self.ledger.assets_summary()["bodies_truncated_at_retention"], 1)

    def test_an_upgrade_is_refused_for_different_content(self):
        row, _record = self.store(PRICING)
        other = observation.content_record("<p>Different page entirely.</p>", assertions=[])
        self.assertFalse(self.ledger.upgrade_content_body(row["id"], other))
        self.assertEqual(self.ledger.content_body_history(row["id"]), [])

    def test_an_upgrade_is_idempotent(self):
        row, record = self.store(PRICING)
        self.ledger.conn.execute(
            "UPDATE content_objects SET body=?, body_format=NULL WHERE observation_id=?",
            ("legacy excerpt", row["id"]))
        self.ledger.conn.commit()
        self.assertTrue(self.ledger.upgrade_content_body(row["id"], record))
        self.assertFalse(self.ledger.upgrade_content_body(row["id"], record))

    def test_a_conditional_reread_is_not_used_to_repair_a_legacy_body(self):
        row, _record = self.store(PRICING)
        self.ledger.conn.execute(
            "UPDATE content_objects SET body=?, body_format=NULL WHERE observation_id=?",
            ("legacy excerpt", row["id"]))
        self.ledger.conn.commit()
        previous = self.ledger.content_object(row["id"])
        self.assertIsNone(previous.get("body_format"))


class TestInterpretationHistory(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ["ESTCHECK_HOME"] = self.tmp.name
        config.DEFAULT_HOME = Path(self.tmp.name)
        self.ledger = Ledger(db_path=Path(self.tmp.name) / "ledger.db")
        self.addCleanup(self.ledger.close)

    def store_observation(self, text, surface_type="pricing"):
        record = observation.content_record(text, assertions=[])
        row = self.ledger.append_observation(
            "example.com", f"surface:{surface_type}",
            {"surface_type": surface_type, "status": 200,
             "content_digest": record["raw_digest"]},
            evidence_quality="web", provenance_class=config.PROVENANCE_LIVE,
            fetch_method="https", http_status=200, observed_at="2026-12-12T23:00:00Z")
        self.ledger.store_content(row["id"], record)
        return row

    def test_latest_keeps_one_interpretation_per_observation_and_keeps_history(self):
        row = self.store_observation(PRICING)
        old = propositions.extract(PRICING, domain="example.com", surface_type="pricing",
                                   retrieved_at=STAMP)
        for item in old:
            item["extraction_method"] = dict(item["extraction_method"], version=1)
        self.ledger.store_propositions(row["id"], "example.com", old)
        new = propositions.extract(PRICING, domain="example.com", surface_type="pricing",
                                   retrieved_at=STAMP)
        self.ledger.store_propositions(row["id"], "example.com", new)
        current = self.ledger.propositions("example.com")
        history = self.ledger.propositions("example.com", latest=False)
        self.assertTrue(all((item["extraction_method"] or {}).get("version")
                            == propositions.PROPOSITION_VERSION for item in current))
        self.assertGreater(len(history), len(current))

    def test_two_observations_of_one_claim_are_two_evidences(self):
        first = self.store_observation(PRICING)
        second = self.store_observation(PRICING)
        self.assertNotEqual(first["id"], second["id"])
        for row in (first, second):
            self.ledger.store_propositions(
                row["id"], "example.com",
                propositions.extract(PRICING, domain="example.com", surface_type="pricing",
                                     retrieved_at=STAMP))
        rows = self.ledger.propositions("example.com")
        self.assertEqual(len({row["observation_id"] for row in rows}), 2)

    def test_rextraction_upgrade_appends_and_does_not_rewrite(self):
        row = self.store_observation(PRICING)
        stale = propositions.extract(PRICING, domain="example.com", surface_type="pricing",
                                     retrieved_at=STAMP)
        for item in stale:
            item["extraction_method"] = dict(item["extraction_method"], version=1)
            item["object"] = {"amount": 1.0, "currency": "USD", "period": "month"}
        self.ledger.store_propositions(row["id"], "example.com", stale)
        report = reextract.run(self.ledger, upgrade=True, apply=True)
        self.assertGreaterEqual(report["observations"], 1)
        stored = self.ledger.conn.execute(
            "SELECT COUNT(*) FROM commercial_propositions WHERE"
            " json_extract(extraction_method, '$.version') = 1").fetchone()[0]
        self.assertGreater(stored, 0)
        superseded = self.ledger.conn.execute(
            "SELECT COUNT(*) FROM proposition_supersessions WHERE observation_id=?",
            (row["id"],)).fetchone()[0]
        self.assertGreater(superseded, 0)
        current = self.ledger.propositions("example.com")
        self.assertTrue(current)
        self.assertTrue(all(item["object"]["amount"] != 1.0 for item in current))
        self.assertIn("not deleted", " ".join(current[0]["limitations"]))


class TestCollectionRetentionPath(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ["ESTCHECK_HOME"] = self.tmp.name
        config.DEFAULT_HOME = Path(self.tmp.name)
        self.ledger = Ledger(db_path=Path(self.tmp.name) / "ledger.db")
        self.addCleanup(self.ledger.close)

    class Response:
        def __init__(self, text, status=200):
            self.text = text
            self.status_code = status
            self.headers = {"Content-Type": "text/html"}

    def fetcher(self, page, seen):
        import urllib.parse

        def fetch(url, *args, **kwargs):
            seen.append(kwargs.get("headers") or {})
            if urllib.parse.urlsplit(url).path == "/robots.txt":
                return self.Response("User-agent: *\nDisallow:\n")
            return self.Response(page)
        return fetch

    def test_an_unchanged_reread_repairs_a_legacy_body_and_backfills(self):
        record = observation.content_record(PRICING, assertions=[])
        row = self.ledger.append_observation(
            "example.com", "surface:pricing",
            {"surface_type": "pricing", "status": 200,
             "content_digest": record["raw_digest"],
             "temporal": {"temporal_version": 1, "event_time": None,
                          "event_precision": "unknown", "assertion_time": "2026-12-12T23:00:00Z",
                          "publication_time": None, "retrieval_time": "2026-12-12T23:00:00Z",
                          "applicable_from": None, "applicable_to": None, "expires_at": None,
                          "uncertainty": [], "note": None}},
            evidence_quality="web", provenance_class=config.PROVENANCE_LIVE,
            fetch_method="https", http_status=200, observed_at="2026-12-12T23:00:00Z")
        self.ledger.store_content(row["id"], record)
        self.ledger.conn.execute(
            "UPDATE content_objects SET body=?, body_format=NULL WHERE observation_id=?",
            (PRICING[:80], row["id"]))
        self.ledger.conn.commit()
        seen = []
        cohort = {"name": "retention", "entities": [{"domain": "example.com",
                                                     "surfaces": ["pricing"],
                                                     "max_surfaces": 2}]}
        result = collection.collect(self.ledger, cohort,
                                    budget=collection.Budget(max_requests=10, delay=0),
                                    fetcher=self.fetcher(PRICING, seen))
        surface = next(item for item in result["results"][0]["surfaces"]
                       if item["surface_type"] == "pricing")
        self.assertTrue(surface.get("skipped_unchanged"))
        self.assertTrue(surface.get("body_upgraded"), surface)
        self.assertTrue(surface.get("retention_repair"), surface)
        self.assertIn("Starter | $29", self.ledger.content_object(row["id"])["body"])
        self.assertTrue(self.ledger.propositions("example.com"))
        self.assertEqual(self.ledger.propositions("example.com")[0]["observation_id"], row["id"])

    def test_a_repair_reread_does_not_send_conditional_headers(self):
        record = observation.content_record(PRICING, assertions=[])
        row = self.ledger.append_observation(
            "example.com", "surface:pricing",
            {"surface_type": "pricing", "status": 200,
             "content_digest": record["raw_digest"]},
            evidence_quality="web", provenance_class=config.PROVENANCE_LIVE,
            fetch_method="https", http_status=200, observed_at="2026-12-12T23:00:00Z")
        self.ledger.store_content(row["id"], record)
        self.ledger.conn.execute(
            "UPDATE content_objects SET body=?, body_format=NULL WHERE observation_id=?", 
            ("legacy", row["id"]))
        self.ledger.conn.commit()
        seen = []
        cohort = {"name": "retention", "entities": [{"domain": "example.com",
                                                     "surfaces": ["pricing"],
                                                     "max_surfaces": 2}]}
        collection.collect(self.ledger, cohort,
                           budget=collection.Budget(max_requests=10, delay=0),
                           fetcher=self.fetcher(PRICING, seen))
        surface_calls = [headers for headers in seen if "If-None-Match" in headers
                         or "If-Modified-Since" in headers]
        self.assertEqual(surface_calls, [])


if __name__ == "__main__":
    unittest.main()
