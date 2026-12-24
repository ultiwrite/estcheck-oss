import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent.parent))

from estcheck import config, engine, sources
from estcheck.ledger import Ledger

FIXTURES = Path(__file__).parent.parent / "fixtures"
REPO = Path(__file__).parent.parent


def fake_sources():
    html = (FIXTURES / "perfectgift.com.html").read_text()
    return [
        mock.patch.object(sources, "rdap", lambda d: sources.SourceResult("rdap", payload={"domain": d, "events": {"registration": "2020-01-01T00:00:00Z"}}, fetch_method="direct", http_status=200)),
        mock.patch.object(sources, "crtsh", lambda d: sources.SourceResult("crtsh", payload={"domain": d, "cert_count": 1, "first_cert": {"not_before": "2020-01-01", "issuer": "LE", "common_name": d}, "issuers": ["LE"]}, fetch_method="direct", http_status=200)),
        mock.patch.object(sources, "fetch_site", lambda d, fetcher=None: sources.SourceResult("site", payload={"domain": d, "url": "https://" + d, "status": 200, "content": html}, fetch_method="direct", http_status=200)),
        mock.patch.object(sources, "wayback_latest", lambda d: sources.SourceResult("wayback", payload={"domain": d, "snapshot": None}, fetch_method="wayback-api", http_status=200)),
        mock.patch.object(sources, "fdic_bankfind", lambda n: sources.SourceResult("fdic", payload={"query": n, "found": True, "matches": [{"name": n, "cert": "1", "state": "OH", "active": "1"}]}, fetch_method="direct", http_status=200)),
    ]


class TestPilotCommands(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ["ESTCHECK_HOME"] = self.tmp.name
        config.DEFAULT_HOME = Path(self.tmp.name)
        self.ledger = Ledger(db_path=Path(self.tmp.name) / "l.db")
        self.addCleanup(self.ledger.close)

    def test_onboard_flow_tenure_honesty(self):
        csv = Path(self.tmp.name) / "wl.csv"
        csv.write_text("domain,note\nperfectgift.com,gift cards\nnot a domain!!,bad\nnewco-example.com,new\n")
        import ledger as cli
        for p in fake_sources():
            p.start()
        try:
            args = type("A", (), {"csv": str(csv), "fixture": None})()
            cli.cmd_onboard(args)
        finally:
            for p in fake_sources():
                p.stop()
        onboard_ledger = Ledger(db_path=Path(self.tmp.name) / "ledger.db")
        self.addCleanup(onboard_ledger.close)
        self.assertTrue(onboard_ledger.observations(domain="newco-example.com", limit=1))
        self.assertFalse(onboard_ledger.observations(domain="not a domain!!", limit=1))

    def test_alerts_emit_material_with_diff(self):
        for p in fake_sources():
            p.start()
        try:
            engine.observe_domain(self.ledger, "perfectgift.com")
        finally:
            for p in fake_sources():
                p.stop()
        html2 = (FIXTURES / "perfectgift.com.html").read_text().replace("Sutton Bank", "Ghost Bank")
        with mock.patch.object(sources, "fetch_site", lambda d, fetcher=None: sources.SourceResult("site", payload={"domain": d, "url": "https://" + d, "status": 200, "content": html2}, fetch_method="direct", http_status=200)), \
             mock.patch.object(sources, "fdic_bankfind", lambda n: sources.SourceResult("fdic", payload={"query": n, "found": False, "matches": []}, fetch_method="direct", http_status=200)):
            for p in fake_sources()[:1] + fake_sources()[2:4]:
                pass
            with mock.patch.object(sources, "rdap", lambda d: sources.SourceResult("rdap", payload={"domain": d, "events": {"registration": "2020-01-01T00:00:00Z"}}, fetch_method="direct", http_status=200)), \
                 mock.patch.object(sources, "crtsh", lambda d: sources.SourceResult("crtsh", payload={"domain": d, "cert_count": 1, "first_cert": {"not_before": "2020-01-01", "issuer": "LE", "common_name": d}, "issuers": ["LE"]}, fetch_method="direct", http_status=200)), \
                 mock.patch.object(sources, "wayback_latest", lambda d: sources.SourceResult("wayback", payload={"domain": d, "snapshot": None}, fetch_method="wayback-api", http_status=200)):
                engine.observe_domain(self.ledger, "perfectgift.com")
        import ledger as cli
        args = type("A", (), {"out": None})()
        import io, contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cli.cmd_alerts(args)
        out = json.loads(buf.getvalue())
        self.assertIn("material_alerts", out)
        self.assertIn("co_occurring_combinations", out)
        events = self.ledger.churn_events("perfectgift.com")
        self.assertTrue(any(e["event_type"] == "issuer_claim_change" for e in events))

    def test_outcome_logged(self):
        import ledger as cli
        args = type("A", (), {"domain": "x.com", "type": "shutdown", "detail": "public reporting", "source": "ftc.gov"})()
        cli.cmd_outcome(args)
        outcome_ledger = Ledger(db_path=Path(self.tmp.name) / "ledger.db")
        self.addCleanup(outcome_ledger.close)
        rows = outcome_ledger.conn.execute("SELECT * FROM outcomes").fetchall()
        self.assertEqual(len(rows), 1)

    def test_external_docs_language_scrub(self):
        bad_terms = ["credit bureau", "credit-bureau", "kyb", "kya", "fraud detector", "fraud detection"]
        for f in list((REPO / "pilot").rglob("*.md")) + list((REPO / "site").glob("*.html")) + [REPO / "README.md"]:
            text = f.read_text().lower()
            for t in bad_terms:
                self.assertNotIn(t, text, f"{f} contains forbidden term {t!r}")


if __name__ == "__main__":
    unittest.main()
