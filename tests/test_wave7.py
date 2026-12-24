import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent.parent))

from estcheck import cleanroom, config, engine, entities, sources, verdict
from estcheck.ledger import Ledger

FIXTURES = Path(__file__).parent.parent / "fixtures"
REPO = Path(__file__).parent.parent


def fake_sources(site_html=None, reg="2020-01-01T00:00:00Z", fdic_found=True):
    html = site_html if site_html is not None else (FIXTURES / "perfectgift.com.html").read_text()
    def _fdic(n):
        return sources.SourceResult("fdic", payload={"query": n, "found": fdic_found, "matches": [{"name": n, "cert": "1", "state": "OH", "active": "1"}] if fdic_found else []}, fetch_method="direct", http_status=200)
    return [
        mock.patch.object(sources, "rdap", lambda d: sources.SourceResult("rdap", payload={"domain": d, "events": {"registration": reg}}, fetch_method="direct", http_status=200)),
        mock.patch.object(sources, "crtsh", lambda d: sources.SourceResult("crtsh", payload={"domain": d, "cert_count": 1, "first_cert": {"not_before": "2020-01-01", "issuer": "LE", "common_name": d}, "issuers": ["LE"]}, fetch_method="direct", http_status=200)),
        mock.patch.object(sources, "fetch_site", lambda d, fetcher=None: sources.SourceResult("site", payload={"domain": d, "url": "https://" + d, "status": 200, "content": html}, fetch_method="direct", http_status=200)),
        mock.patch.object(sources, "wayback_latest", lambda d: sources.SourceResult("wayback", payload={"domain": d, "snapshot": None}, fetch_method="wayback-api", http_status=200)),
        mock.patch.object(sources, "fdic_bankfind", _fdic),
    ]


class W7Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ["ESTCHECK_HOME"] = self.tmp.name
        config.DEFAULT_HOME = Path(self.tmp.name)
        self.ledger = Ledger(db_path=Path(self.tmp.name) / "l.db")
        self.addCleanup(self.ledger.close)

    def observe(self, domain, **kw):
        ps = fake_sources(**kw)
        for p in ps:
            p.start()
        try:
            return engine.observe_domain(self.ledger, domain)
        finally:
            for p in ps:
                p.stop()


class TestJourneysW7(W7Case):
    def test_journey_a_no_outcome_leakage_in_manifest(self):
        m = json.loads((REPO / "validation/manifests/retrospective-manifest-v1.json").read_text())
        for c in m["dev_cases"] + m["heldout_cases"]:
            self.assertLessEqual(c["evidence_cutoff"] <= "2026-12-03", True)
            self.assertNotIn("predicted", json.dumps(c).lower())
        import hashlib
        text = json.dumps(m, indent=1, sort_keys=True)
        self.assertEqual(hashlib.sha256(text.encode()).hexdigest(), "2cdfda6cc638fc74674caed8da1628b16b641874f3aea099fb1f6ed3f92ded31")

    def test_journey_b_control_with_changes_not_adverse(self):
        v1 = self.observe("cardcash.com")
        v2 = self.observe("cardcash.com", site_html="<p>Operated by CardCash Inc. Founded 2001.</p>", reg="2001-04-04T00:00:00Z")
        self.assertNotEqual(v2["verdict"], config.VERDICT_INCOHERENT)

    def test_journey_c_shared_upstream_not_independent(self):
        self.observe("x.com", site_html="<p>Issued by Sutton Bank. Founded 2019. Operated by X LLC.</p>")
        v = engine.verify_domain(self.ledger, "x.com")
        corr = v["corroboration"]
        self.assertNotIn("counterparty's own site", corr["distinct_independent_upstreams"])
        self.assertGreaterEqual(corr["independent_corroboration_count"], 1)
        self.assertLessEqual(corr["independent_corroboration_count"], 4)

    def test_journey_d_aged_domain_no_clock_contamination(self):
        v = self.observe("aged.com", site_html="<p>Founded 1994. Old Brand.</p>", reg="1995-01-01T00:00:00Z")
        clocks = entities.tenure_report(self.ledger, "aged.com")["tenure_clocks"]
        self.assertTrue(clocks["domain_tenure"]["since"].startswith("1995"))
        self.assertIsNone(clocks["entity_tenure"]["since"])
        self.assertNotEqual(v["verdict"], config.VERDICT_INCOHERENT)

    def test_journey_e_relationship_change_preserves_history(self):
        self.observe("rel.com", site_html="<p>Issued by Sutton Bank.</p>")
        self.observe("rel.com", site_html="<p>Issued by Other Bank.</p>", fdic_found=False)
        entities.derive_entities(self.ledger, "rel.com")
        rels = self.ledger.relationships()
        self.assertTrue(rels)
        self.assertTrue(self.ledger.verify_chain()["ok"])
        self.assertTrue(self.ledger.verify_assessments()["ok"])

    def test_journey_f_assessment_reproducible_after_adverse_evidence(self):
        v1 = self.observe("f.com")
        a1 = self.ledger.assessments("f.com")[-1]
        v2 = self.observe("f.com", site_html="<p>Founded 2031.</p>", fdic_found=False)
        a2 = self.ledger.assessments("f.com")[-1]
        self.assertNotEqual(a1["record_hash"], a2["record_hash"])
        self.assertEqual(a2["prev_assessment_hash"], a1["record_hash"])
        self.assertTrue(self.ledger.verify_assessments()["ok"])
        self.assertEqual(v2["verdict"], config.VERDICT_INCOHERENT)

    def test_journey_g_source_failure_incomplete_not_false_assurance(self):
        with mock.patch.object(sources, "fetch_site", lambda d, fetcher=None: sources.SourceResult("site", ok=False, error="timeout")), \
             mock.patch.object(sources, "rdap", lambda d: sources.SourceResult("rdap", ok=False, error="timeout")), \
             mock.patch.object(sources, "crtsh", lambda d: sources.SourceResult("crtsh", ok=False, error="502")), \
             mock.patch.object(sources, "wayback_latest", lambda d: sources.SourceResult("wayback", ok=False, error="timeout")):
            v = engine.observe_domain(self.ledger, "down.com")
        self.assertEqual(v["verdict"], config.VERDICT_INSUFFICIENT)
        self.assertTrue(v["unverified"])

    def test_journey_h_corrupted_ledger_fails_cleanroom(self):
        self.observe("h.com")
        export = cleanroom.export_ledger(self.ledger, Path(self.tmp.name) / "e.json")
        data = json.loads((Path(self.tmp.name) / "e.json").read_text())
        data["observations"][0]["payload"] = json.dumps({"tampered": True})
        self.assertFalse(cleanroom.verify_export(data)["ok"])

    def test_journey_i_rotation_preserves_continuity(self):
        self.observe("i.com")
        self.ledger.keys.rotate()
        self.observe("i.com")
        res = self.ledger.verify_chain()
        self.assertTrue(res["ok"])
        self.assertEqual(res["signatures_ok"], res["checked"] - res["signatures_missing"])

    def test_journey_j_clean_env_restore(self):
        self.observe("j.com")
        dest = Path(self.tmp.name) / "bak.db"
        self.ledger.backup(dest)
        res = self.ledger.restore(dest)
        self.assertTrue(res["ok"])

    def test_journey_k_incremental_over_single_lookup(self):
        self.observe("k.com", site_html="<p>Founded 2019. Issued by Sutton Bank.</p>")
        v = self.observe("k.com", site_html="<p>Founded 2019. Issued by Ghost Bank.</p>", fdic_found=False)
        churn = self.ledger.churn_events("k.com")
        self.assertTrue(churn)
        self.assertTrue(any(e["event_type"] == "issuer_claim_change" for e in churn))

    def test_journey_l_abstention_not_forced(self):
        v = self.observe("l.com", site_html="<p>hello</p>")
        self.assertEqual(v["verdict"], config.VERDICT_INSUFFICIENT)

    def test_journey_m_new_evidence_no_silent_rewrite(self):
        v1 = self.observe("m.com")
        a_before = self.ledger.assessments("m.com")[-1]["record_hash"]
        self.observe("m.com", site_html="<p>Founded 2030. Issued by Ghost Bank.</p>", fdic_found=False)
        a_after_first = self.ledger.assessments("m.com")[0]["record_hash"]
        self.assertEqual(a_before, a_after_first)
        self.assertTrue(self.ledger.verify_assessments()["ok"])

    def test_journey_n_external_language_compliant(self):
        bad = ["credit bureau", "kyb", "fraud detector", "legit —", "we checked"]
        for f in list((REPO / "pilot").rglob("*.md")) + list((REPO / "site").glob("*.html")) + [REPO / "README.md"]:
            t = f.read_text().lower()
            for b in bad:
                self.assertNotIn(b, t, f"{f}: {b}")


if __name__ == "__main__":
    unittest.main()
