import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent))

from estcheck import config, engine, sources, verdict
from estcheck.ledger import Ledger
from test_ledger import patch_sources

FIXTURES = Path(__file__).parent.parent / "fixtures"
DOMAIN = "perfectgift.com"


def _no_wayback(domain):
    return sources.SourceResult("wayback", ok=False, error="wayback unavailable in test",
                                fetch_method="direct", http_status=503)


class ChurnAuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ["ESTCHECK_HOME"] = self.tmp.name
        config.DEFAULT_HOME = Path(self.tmp.name)
        self.ledger = Ledger(db_path=Path(self.tmp.name) / "ledger.db")
        self.addCleanup(self.ledger.close)
        self.html_a = (FIXTURES / "perfectgift.com.html").read_text()
        self.html_b = self.html_a.replace("Sutton Bank", "Other Bank")
        self.html_c = self.html_b.replace("Other Bank", "Third Bank")

    def _observe(self, site_html=None, site_status=200, site_method="direct", site_outage=False):
        patches = patch_sources(site_html=site_html or "", site_status=site_status, site_method=site_method)
        if site_outage:
            patches[2] = mock.patch.object(
                sources, "fetch_site",
                lambda d, fetcher=None: sources.SourceResult("site", ok=False, error="site timeout", http_status=503))
        patches.append(mock.patch.object(sources, "wayback_latest", _no_wayback))
        for p in patches:
            p.start()
        try:
            return engine.observe_domain(self.ledger, DOMAIN)
        finally:
            for p in patches:
                p.stop()

    def test_outage_between_differing_successes_does_not_churn_until_confirmed(self):
        self._observe(site_html=self.html_a)
        self._observe(site_outage=True)
        v = self._observe(site_html=self.html_b)
        self.assertEqual(v["new_churn_events"], [])
        self.assertEqual(self.ledger.churn_events(DOMAIN), [])
        v = self._observe(site_html=self.html_c)
        self.assertTrue(any(e["event_type"] == "issuer_claim_change" for e in v["new_churn_events"]))

    def test_collection_path_change_is_cosmetic_and_separate(self):
        self._observe(site_html=self.html_a, site_method="direct")
        v = self._observe(site_html=self.html_a, site_method="wayback-snapshot")
        types = {e["event_type"]: e for e in v["new_churn_events"]}
        self.assertIn("collection_path_change", types)
        self.assertNotIn("legal_operator_claim_change", types)
        stored = self.ledger.churn_events(DOMAIN)
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0]["severity"], config.SEVERITY_COSMETIC)
        detail = json.loads(stored[0]["detail"])
        self.assertEqual(detail["from"]["fetch_method"], "direct")
        self.assertEqual(detail["to"]["fetch_method"], "wayback-snapshot")

    def test_path_change_does_not_hide_merchant_change(self):
        self._observe(site_html=self.html_a, site_method="direct")
        v = self._observe(site_html=self.html_b, site_method="wayback-snapshot")
        types = [e["event_type"] for e in v["new_churn_events"]]
        self.assertIn("issuer_claim_change", types)
        self.assertIn("collection_path_change", types)

    def test_deterministic_rerun_adds_no_duplicate_events(self):
        self._observe(site_html=self.html_a)
        self._observe(site_html=self.html_b)
        count = len(self.ledger.churn_events(DOMAIN))
        self.assertGreater(count, 0)
        self._observe(site_html=self.html_b)
        self._observe(site_html=self.html_b)
        self.assertEqual(len(self.ledger.churn_events(DOMAIN)), count)

    def test_alert_guidance_covers_every_event_type(self):
        for event_type in verdict.CO_OCCURRING_WEIGHTS:
            self.assertIn(event_type, verdict.WHAT_TO_VERIFY)
        self.assertIn("collection_path_change", verdict.WHAT_TO_VERIFY)

    def test_alerts_include_what_to_verify_and_path_flag(self):
        import ledger as cli
        self._observe(site_html=self.html_a)
        self._observe(site_html=self.html_b)
        self._observe(site_html=self.html_b, site_method="wayback-snapshot")
        with mock.patch.object(sys, "argv", ["ledger.py", "alerts"]):
            import io, contextlib
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                cli.main()
        out = json.loads(buf.getvalue())
        for alert in out["material_alerts"]:
            self.assertIn("what_to_verify", alert)
            self.assertFalse(alert["collection_path_change"])
        cosmetic = self.ledger.churn_events(DOMAIN)
        self.assertTrue(any(e["event_type"] == "collection_path_change" for e in cosmetic))


if __name__ == "__main__":
    unittest.main()
