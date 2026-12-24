import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from estcheck import config  # noqa: E402
from estcheck.api import App  # noqa: E402
from estcheck.ledger import Ledger  # noqa: E402

CATALOG = ROOT / "offers" / "catalog.json"


class CatalogFileTests(unittest.TestCase):
    def test_the_catalog_does_not_publish_its_own_coverage_numbers(self):
        # These went stale: the file said 46 entities and 4 hours while the corpus
        # held 104, and a catalog that understates its own corpus is as wrong as one
        # that overstates it. Coverage is measured at read time instead.
        document = json.loads(CATALOG.read_text())
        for offer in document["offers"]:
            readiness = offer.get("readiness")
            if not isinstance(readiness, dict):
                continue
            self.assertNotIn("entities", readiness, offer["id"])
            self.assertNotIn("domains_with_propositions", readiness, offer["id"])
            self.assertIsNone(readiness.get("coverage_today", None), offer["id"])

    def test_the_comparative_snapshot_is_a_listed_offer(self):
        document = json.loads(CATALOG.read_text())
        ids = [offer["id"] for offer in document["offers"]]
        self.assertIn("comparative-commercial-snapshot", ids)
        offer = next(o for o in document["offers"]
                     if o["id"] == "comparative-commercial-snapshot")
        self.assertEqual(offer["status"], "published-free")
        self.assertIn("releases/tag/comparison-latest", offer["deliverable"]["published_at"])
        self.assertIn("prices", offer["not_delivered"][0])
        self.assertEqual(offer["pricing_hypothesis"]["per_snapshot_usd"], 0)
        self.assertIn("free", offer["pricing_hypothesis"]["model"])

    def test_no_offer_claims_a_buyer_or_revenue(self):
        document = json.loads(CATALOG.read_text())
        for offer in document["offers"]:
            readiness = offer.get("readiness")
            if isinstance(readiness, dict):
                self.assertIn(readiness.get("subscribers", 0), (0, None), offer["id"])


class CatalogReadTests(unittest.TestCase):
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

    def test_coverage_is_measured_from_the_ledger_at_read_time(self):
        self.ledger.append_observation(
            "one.example", "surface:terms", {"content_digest": "a"}, "web",
            fetch_method="https", http_status=200, observed_at="2026-12-13T06:00:00Z")
        self.ledger.append_observation(
            "one.example", "surface:terms", {"content_digest": "b"}, "web",
            fetch_method="https", http_status=200, observed_at="2026-12-13T09:00:00Z")
        status, body = App(self.ledger).offers()
        self.assertEqual(status, 200)
        corpus = body["corpus_today"]
        self.assertEqual(corpus["observations"], 2)
        self.assertEqual(corpus["entities"], 1)
        self.assertEqual(corpus["historical_depth_hours"], 3.0)
        self.assertEqual(corpus["first_observed"], "2026-12-13T06:00:00Z")
        self.assertIn("measured from the ledger", corpus["note"])

    def test_the_live_block_replaces_what_the_file_used_to_claim(self):
        status, body = App(self.ledger).offers()
        self.assertEqual(status, 200)
        self.assertEqual(body["corpus_today"]["observations"], 0)
        for offer in body["offers"]:
            readiness = offer.get("readiness")
            if isinstance(readiness, dict):
                self.assertNotIn("entities", readiness)


if __name__ == "__main__":
    unittest.main()


class PaidBoundaryTests(unittest.TestCase):
    def test_a_free_published_artifact_is_not_priced(self):
        document = json.loads(CATALOG.read_text())
        offer = next(o for o in document["offers"]
                     if o["id"] == "comparative-commercial-snapshot")
        self.assertEqual(offer["pricing_hypothesis"]["per_snapshot_usd"], 0)
        self.assertTrue(any("not sold" in item for item in offer["not_delivered"]))

    def test_the_priced_product_is_one_the_snapshot_does_not_contain(self):
        document = json.loads(CATALOG.read_text())
        dossier = next(o for o in document["offers"]
                       if o["id"] == "signed-counterparty-dossier")
        self.assertGreater(dossier["pricing_hypothesis"]["per_dossier_usd"], 0)
        self.assertIn("what the corpus holds for this counterparty",
                      " ".join(dossier["answerable_questions"]))
        self.assertIn("sample", dossier["deliverable"])
        self.assertTrue((ROOT / dossier["deliverable"]["sample"]).exists())

    def test_the_published_sample_is_honest_about_not_being_signed(self):
        document = json.loads(CATALOG.read_text())
        dossier = next(o for o in document["offers"]
                       if o["id"] == "signed-counterparty-dossier")
        sample = ROOT / dossier["deliverable"]["sample"]
        lines = [line for line in sample.read_text().splitlines() if line.strip()]
        manifest = json.loads(lines[-1])
        if manifest.get("manifest", {}).get("signed"):
            self.assertTrue(manifest.get("manifest_signature"))
        else:
            self.assertIn("signing_unavailable", manifest["manifest"])
