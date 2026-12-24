import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from estcheck import config  # noqa: E402
from estcheck.api import App  # noqa: E402
from estcheck.ledger import Ledger  # noqa: E402

CUTOFF = "2026-12-13T12:00:00Z"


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

    def add(self, domain, source, observed_at, payload=None):
        return self.ledger.append_observation(
            domain, source, payload or {"content_digest": observed_at}, "web",
            fetch_method="https", http_status=200, observed_at=observed_at)


class AsObservedTests(Base):
    def test_a_record_acquired_after_the_cutoff_is_not_presented_as_known(self):
        self.add("one.example", "surface:homepage", "2026-12-13T06:00:00Z")
        self.add("one.example", "surface:homepage", "2026-12-13T18:00:00Z")
        payload = self.ledger.history_at("one.example", CUTOFF)
        self.assertEqual(payload["observation_count"], 1)
        self.assertEqual(payload["mode"], "as_observed")
        self.assertFalse(payload["retrospective"]["applied"])
        self.assertEqual([row["knowledge"] for row in payload["observations"]],
                         ["known_by_cutoff"])

    def test_it_states_the_limit_it_is_operating_under(self):
        self.add("one.example", "surface:homepage", "2026-12-13T06:00:00Z")
        payload = self.ledger.history_at("one.example", CUTOFF)
        self.assertIn("as_observed mode excludes", " ".join(payload["limitations"]))


class RetrospectiveTests(Base):
    def test_a_registry_record_acquired_later_but_dated_before_the_cutoff_is_admitted(self):
        self.add("one.example", "surface:homepage", "2026-12-13T06:00:00Z")
        self.add("one.example", "rdap", "2026-12-13T18:00:00Z",
                 {"events": {"registration": "2019-01-01T00:00:00Z"}})
        payload = self.ledger.history_at("one.example", CUTOFF, mode="retrospective")
        self.assertEqual(payload["observation_count"], 2)
        late = [row for row in payload["observations"]
                if row["knowledge"] == "acquired_after_cutoff"]
        self.assertEqual(len(late), 1)
        self.assertEqual(late[0]["event_time"], "2019-01-01T00:00:00Z")
        self.assertEqual(late[0]["event_time_basis"], "registry_registration")
        self.assertEqual(late[0]["acquired_at"], "2026-12-13T18:00:00Z")

    def test_an_undated_record_acquired_later_is_excluded_and_counted(self):
        self.add("one.example", "surface:homepage", "2026-12-13T18:00:00Z")
        payload = self.ledger.history_at("one.example", CUTOFF, mode="retrospective")
        self.assertEqual(payload["observation_count"], 0)
        self.assertEqual(payload["retrospective"]["undated_records_excluded"], 1)
        self.assertEqual(payload["retrospective"]["records_acquired_after_cutoff"], 0)

    def test_a_record_dated_after_the_cutoff_is_not_admitted(self):
        self.add("one.example", "rdap", "2026-12-13T18:00:00Z",
                 {"events": {"registration": "2026-12-13T17:00:00Z"}})
        payload = self.ledger.history_at("one.example", CUTOFF, mode="retrospective")
        self.assertEqual(payload["observation_count"], 0)
        self.assertEqual(payload["retrospective"]["undated_records_excluded"], 1)

    def test_the_answer_says_it_mixes_later_evidence(self):
        self.add("one.example", "rdap", "2026-12-13T18:00:00Z",
                 {"events": {"registration": "2019-01-01T00:00:00Z"}})
        payload = self.ledger.history_at("one.example", CUTOFF, mode="retrospective")
        self.assertIn("acquired_after_cutoff", payload["note"])
        self.assertIn("retrospective mode still cannot date", " ".join(payload["limitations"]))
        self.assertEqual(len(payload["retrospective"]["admitted"]), 1)

    def test_a_registration_date_held_by_its_proposition_still_dates_the_record(self):
        # The registry payload in this corpus keeps digests and a summary, not the
        # registration date itself: that lives on the domain_registration
        # proposition. Reading only the payload found no date on any live record, so
        # retrospective mode admitted nothing while holding the dates.
        record = self.add("one.example", "surface:homepage", "2026-12-13T06:00:00Z")
        late = self.add("one.example", "rdap", "2026-12-13T18:00:00Z",
                        {"content_digest": "deadbeef"})
        self.ledger.store_propositions(late["id"], "one.example", [{
            "subject": "one.example", "predicate": "domain_registration",
            "object": {"created": "2006-11-05T22:26:51Z"},
            "conditions": [], "exceptions": [], "geography": [],
            "temporal": {"observed_at": "2026-12-13T18:00:00Z"},
            "source": "rdap",
            "extraction_method": {"method": "rdap", "version": 1},
            "evidentiary_status": "first_party_claimed", "limitations": []}])
        payload = self.ledger.history_at("one.example", CUTOFF, mode="retrospective")
        self.assertTrue(record)
        self.assertEqual(payload["retrospective"]["records_acquired_after_cutoff"], 1)
        admitted = payload["retrospective"]["admitted"][0]
        self.assertEqual(admitted["event_time"], "2006-11-05T22:26:51Z")
        self.assertEqual(admitted["established_by"], "proposition:domain_registration")

    def test_an_admitted_record_establishes_the_dated_field_and_nothing_else(self):
        self.add("one.example", "surface:homepage", "2026-12-13T06:00:00Z")
        self.add("one.example", "rdap", "2026-12-13T18:00:00Z",
                 {"events": {"registration": "2019-01-01T00:00:00Z"},
                  "nameservers": ["ns1.example"], "registrar": "R"})
        payload = self.ledger.history_at("one.example", CUTOFF, mode="retrospective")
        scope = payload["retrospective"]["admitted"][0]
        self.assertEqual(scope["supported_fields"], ["events"])
        self.assertEqual(scope["predicates_supported"], ["domain_registration"])
        self.assertIn("nameservers", scope["not_established_at_cutoff"])
        self.assertIn("registrar", scope["not_established_at_cutoff"])
        self.assertIn("not the rest of the record", scope["establishes"])

    def test_the_count_of_partly_dated_records_is_reported(self):
        self.add("one.example", "rdap", "2026-12-13T18:00:00Z",
                 {"events": {"registration": "2019-01-01T00:00:00Z"},
                  "nameservers": ["ns1.example"]})
        payload = self.ledger.history_at("one.example", CUTOFF, mode="retrospective")
        self.assertEqual(
            payload["retrospective"]["records_dating_only_part_of_their_content"], 1)
        self.assertIn("admitted for the field its source dates",
                      payload["retrospective"]["scope_note"])

    def test_an_archive_capture_dates_the_whole_document(self):
        self.add("one.example", "wayback", "2026-12-13T18:00:00Z",
                 {"timestamp": "2020-05-01T00:00:00Z", "text": "refunds within 30 days"})
        payload = self.ledger.history_at("one.example", CUTOFF, mode="retrospective")
        scope = payload["retrospective"]["admitted"][0]
        self.assertTrue(scope["supported_fields"])
        self.assertEqual(scope["not_established_at_cutoff"], [])

    def test_the_scope_travels_to_the_interface(self):
        self.add("one.example", "rdap", "2026-12-13T18:00:00Z",
                 {"events": {"registration": "2019-01-01T00:00:00Z"},
                  "registrar": "R"})
        status, body = App(self.ledger).history("one.example", CUTOFF,
                                                mode="retrospective")
        self.assertEqual(status, 200)
        scope = body["observations"][0]["retrospective_scope"]
        self.assertEqual(scope["predicates_supported"], ["domain_registration"])
        self.assertIn("registrar", scope["not_established_at_cutoff"])

    def test_an_unknown_mode_is_refused(self):
        with self.assertRaises(ValueError):
            self.ledger.history_at("one.example", CUTOFF, mode="clairvoyant")


class ApiModeTests(Base):
    def test_the_interface_passes_the_mode_through(self):
        self.add("one.example", "rdap", "2026-12-13T18:00:00Z",
                 {"events": {"registration": "2019-01-01T00:00:00Z"}})
        app = App(self.ledger)
        status, body = app.history("one.example", CUTOFF, mode="retrospective")
        self.assertEqual(status, 200)
        self.assertEqual(body["mode"], "retrospective")
        self.assertEqual(body["observation_count"], 1)
        self.assertEqual(body["observations"][0]["knowledge"], "acquired_after_cutoff")

    def test_the_default_stays_as_observed(self):
        self.add("one.example", "rdap", "2026-12-13T18:00:00Z",
                 {"events": {"registration": "2019-01-01T00:00:00Z"}})
        status, body = App(self.ledger).history("one.example", CUTOFF)
        self.assertEqual(status, 200)
        self.assertEqual(body["mode"], "as_observed")
        self.assertEqual(body["observation_count"], 0)

    def test_an_unknown_mode_is_a_client_error_not_a_crash(self):
        status, body = App(self.ledger).history("one.example", CUTOFF, mode="clairvoyant")
        self.assertEqual(status, 400)
        self.assertIn("mode", body["error"])


if __name__ == "__main__":
    unittest.main()
