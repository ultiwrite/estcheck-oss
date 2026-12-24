import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent.parent))

from estcheck import anchor, config, engine, entities, sources, verdict
from estcheck.ledger import Ledger, canonical_json, sha256_hex

FIXTURES = Path(__file__).parent.parent / "fixtures"


class LedgerTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ["ESTCHECK_HOME"] = self.tmp.name
        config.DEFAULT_HOME = Path(self.tmp.name)
        self.ledger = Ledger(db_path=Path(self.tmp.name) / "ledger.db")
        self.addCleanup(self.ledger.close)


def fake_rdap(domain, reg_year="2020-01-01T00:00:00Z"):
    return sources.SourceResult("rdap", payload={
        "domain": domain,
        "events": {"registration": reg_year},
        "registrar": "Example Registrar, Inc.",
        "nameservers": ["ns1.example-dns.com"],
    }, fetch_method="direct", http_status=200)


def fake_crtsh(domain, ok=True):
    if not ok:
        return sources.SourceResult("crtsh", ok=False, error="crtsh unavailable: timeout")
    return sources.SourceResult("crtsh", payload={
        "domain": domain, "cert_count": 3,
        "first_cert": {"not_before": "2020-01-01", "issuer": "Let's Encrypt", "common_name": domain},
        "issuers": ["Let's Encrypt"],
    }, fetch_method="direct", http_status=200)


def fake_site(domain, html, status=200, method="direct"):
    return sources.SourceResult("site", payload={"domain": domain, "url": "https://" + domain, "status": status, "content": html}, fetch_method=method, http_status=status)


def fake_cfpb(domain, count=0):
    r = sources.SourceResult("cfpb", payload={"company": domain, "count": count}, fetch_method="direct", http_status=200)
    if count == 0:
        r.negative("CFPB", [domain], "today", "exact-name search")
    return r


def fake_fdic(name, found=True):
    payload = {"query": name, "found": found,
               "matches": [{"name": name, "cert": "12345", "state": "OH", "active": "1"}] if found else []}
    r = sources.SourceResult("fdic", payload=payload, fetch_method="direct", http_status=200)
    if not found:
        r.negative("FDIC BankFind", [name], "today", "exact-name search")
    return r


def patch_sources(site_html=None, crtsh_ok=True, fdic_found=True, site_status=200, site_method="direct"):
    return [
        mock.patch.object(sources, "rdap", lambda d: fake_rdap(d)),
        mock.patch.object(sources, "crtsh", lambda d: fake_crtsh(d, ok=crtsh_ok)),
        mock.patch.object(sources, "fetch_site", lambda d, fetcher=None: fake_site(d, site_html or "", status=site_status, method=site_method)),
        mock.patch.object(sources, "cfpb_complaints", lambda c, d: fake_cfpb(d)),
        mock.patch.object(sources, "fdic_bankfind", lambda n: fake_fdic(n, found=fdic_found)),
    ]


class TestChain(LedgerTestCase):
    def test_chain_verifies_and_signatures_present(self):
        self.ledger.append_observation("a.com", "rdap", {"x": 1}, "registry")
        self.ledger.append_observation("b.com", "crtsh", {"y": 2}, "log")
        res = self.ledger.verify_chain()
        self.assertTrue(res["ok"])
        self.assertEqual(res["checked"], 2)
        self.assertEqual(res["signatures_ok"], 2)
        self.assertEqual(res["signatures_bad"], 0)

    def test_tamper_detected(self):
        self.ledger.append_observation("a.com", "rdap", {"x": 1}, "registry")
        self.ledger.conn.execute("UPDATE observations SET payload=? WHERE domain='a.com'", (canonical_json({"x": 999}),))
        self.ledger.conn.commit()
        res = self.ledger.verify_chain()
        self.assertFalse(res["ok"])

    def test_hash_stability_legacy_record(self):
        rec = self.ledger.append_observation("legacy.com", "rdap", {"x": 1}, "registry")
        h = rec["record_hash"]
        self.ledger.append_observation("new.com", "crtsh", {"y": 2}, "log")
        row = self.ledger.conn.execute("SELECT record_hash FROM observations WHERE domain='legacy.com'").fetchone()
        self.assertEqual(row["record_hash"], h)
        self.assertTrue(self.ledger.verify_chain()["ok"])


class TestFoundingYearRule(LedgerTestCase):
    def test_target_case_not_incoherent(self):
        s = verdict.founding_year_signal("1962", "1997")
        self.assertEqual(s["signal"], "consistent")
        self.assertIsNone(s["severity"])

    def test_future_founding_claim_is_material(self):
        s = verdict.founding_year_signal("2024", "1997", current_year=2020)
        self.assertEqual(s["signal"], "claims_future_year")
        self.assertEqual(s["severity"], config.SEVERITY_MATERIAL)

    def test_older_domain_with_newer_company_is_a_chronology_not_a_contradiction(self):
        s = verdict.founding_year_signal("2024", "1997", current_year=2026)
        self.assertEqual(s["signal"], "founding_after_registration")
        self.assertIsNone(s["severity"],
                          "a domain acquired or inherited by a newer company is ordinary")
        self.assertIn("acquired", s["note"])

    def test_registry_contradiction_flagged(self):
        s = verdict.founding_year_signal("1990", "1997", registry={"founded_year": 2010})
        self.assertEqual(s["signal"], "contradicted_by_registry")


class TestSourceFlapTolerance(LedgerTestCase):
    def test_outage_between_identical_observations_zero_churn(self):
        html = (FIXTURES / "perfectgift.com.html").read_text()
        patches = patch_sources(site_html=html)
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        engine.observe_domain(self.ledger, "perfectgift.com")
        with mock.patch.object(sources, "crtsh", lambda d: fake_crtsh(d, ok=False)):
            engine.observe_domain(self.ledger, "perfectgift.com")
        engine.observe_domain(self.ledger, "perfectgift.com")
        self.assertEqual(self.ledger.churn_events("perfectgift.com"), [])
        unavailable = [o for o in self.ledger.observations(domain="perfectgift.com", source="crtsh") if o["payload"].get("error")]
        self.assertEqual(len(unavailable), 1)

    def test_two_consecutive_differing_observations_churn(self):
        html_a = (FIXTURES / "perfectgift.com.html").read_text()
        patches = patch_sources(site_html=html_a)
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        engine.observe_domain(self.ledger, "perfectgift.com")
        html_b = html_a.replace("Sutton Bank", "Other Bank")
        with mock.patch.object(sources, "fetch_site", lambda d, fetcher=None: fake_site(d, html_b)):
            v = engine.observe_domain(self.ledger, "perfectgift.com")
        self.assertTrue(any(e["event_type"] == "issuer_claim_change" for e in v["new_churn_events"]))


class TestFetchFallback(LedgerTestCase):
    def test_botwalled_fallback_extracts_claims(self):
        html = (FIXTURES / "perfectgift.com.html").read_text()
        fallback_html = (FIXTURES / "wayback-snapshot.html").read_text()

        def fetcher(url):
            class R:
                status_code = 200
                text = fallback_html
                url = url
            return R()

        with mock.patch.object(sources, "rdap", lambda d: fake_rdap(d)), \
             mock.patch.object(sources, "crtsh", lambda d: fake_crtsh(d)), \
             mock.patch.object(sources, "cfpb_complaints", lambda c, d: fake_cfpb(d)), \
             mock.patch.object(sources, "fdic_bankfind", lambda n: fake_fdic(n)):
            from estcheck import netguard

            class Resp:
                def __init__(self, status, text="", payload=None, url=""):
                    self.status_code = status
                    self.text = text
                    self._payload = payload
                    self.url = url
                    self.is_redirect = False
                    self.headers = {}
                def json(self):
                    return self._payload

            def routing_req(url, headers=None, timeout=20):
                if "web.archive.org" in url:
                    return Resp(200, text=fallback_html, url=url)
                return Resp(403, text="bot wall", url=url)
            pr = mock.patch.object(netguard, "_pinned_request", routing_req)
            pr.start()
            self.addCleanup(pr.stop)
            rp = mock.patch.object(netguard, "resolve_public_ips", lambda h: ["93.184.216.34"])
            rp.start()
            self.addCleanup(rp.stop)
            wl = mock.patch.object(sources, "wayback_latest", lambda d: sources.SourceResult(
                "wayback", payload={"domain": d, "snapshot": "https://web.archive.org/web/2026/https://perfectgift.com", "timestamp": "20260101", "status": "200"},
                fetch_method="wayback-api", http_status=200))
            wl.start()
            self.addCleanup(wl.stop)
            v = engine.observe_domain(self.ledger, "perfectgift.com")
        site_obs = [o for o in self.ledger.observations(domain="perfectgift.com", source="site")][0]
        self.assertEqual(site_obs["fetch_method"], "wayback-snapshot")
        self.assertEqual(site_obs["http_status"], 200)
        self.assertEqual(v["claims"]["claimed_issuer"], "Sutton Bank")


class TestFDIC(LedgerTestCase):
    def test_issuer_verified(self):
        html = (FIXTURES / "perfectgift.com.html").read_text()
        patches = patch_sources(site_html=html, fdic_found=True)
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        v = engine.observe_domain(self.ledger, "perfectgift.com")
        sig = [s for s in v["signals"] if "issuer" in s["signal"]][0]
        self.assertEqual(sig["signal"], "verified_issuer")
        self.assertNotEqual(v["verdict"], config.VERDICT_INCOHERENT)

    def test_issuer_not_found_is_material(self):
        html = (FIXTURES / "perfectgift.com.html").read_text()
        patches = patch_sources(site_html=html, fdic_found=False)
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        v = engine.observe_domain(self.ledger, "perfectgift.com")
        self.assertEqual(v["verdict"], config.VERDICT_INCOHERENT)
        self.assertTrue(any("not found in FDIC" in f for f in v["material_flags"]))


class TestVerdictAndSeverity(LedgerTestCase):
    def test_target_domain_coherent_not_incoherent(self):
        html = (FIXTURES / "target.com.html").read_text()
        patches = patch_sources(site_html=html)
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        v = engine.observe_domain(self.ledger, "target.com")
        self.assertNotEqual(v["verdict"], config.VERDICT_INCOHERENT)

    def test_severity_grading(self):
        sev, score = verdict.co_occurrence_severity(["legal_operator_claim_change", "ucp_capability_change", "endpoint_change"])
        self.assertEqual(sev, config.SEVERITY_MATERIAL)
        sev2, _ = verdict.co_occurrence_severity(["nameserver_change"])
        self.assertEqual(sev2, config.SEVERITY_COSMETIC)


class TestAnchor(LedgerTestCase):
    def test_publish_and_alarm(self):
        self.ledger.append_observation("a.com", "rdap", {"x": 1}, "registry")
        res = anchor.publish_anchor(self.ledger, repo_path=Path(self.tmp.name) / "anchors/repo")
        self.assertTrue(res["signature"])
        day_file = Path(self.tmp.name) / "anchors/repo/heads" / (res["date"] + ".json")
        self.assertTrue(day_file.exists())
        self.assertTrue((Path(self.tmp.name) / "anchors/repo/heads" / (res["date"] + ".ots.json")).exists())
        self.assertTrue((Path(self.tmp.name) / "anchors/repo/public_key.pem").exists())
        alarm = anchor.anchor_lapse_alarm(self.ledger)
        self.assertFalse(alarm["alarm"])
        future = time.time() + 48 * 3600
        alarm2 = anchor.anchor_lapse_alarm(self.ledger, now=future)
        self.assertTrue(alarm2["alarm"])


class TestEntities(LedgerTestCase):
    def test_minimal_timeline(self):
        html = (FIXTURES / "perfectgift.com.html").read_text()
        patches = patch_sources(site_html=html)
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        engine.observe_domain(self.ledger, "perfectgift.com")
        t = entities.tenure_report(self.ledger, "perfectgift.com")
        ops = [x["operator"] for x in t["timeline"] if "operator" in x]
        iss = [x["issuer"] for x in t["timeline"] if "issuer" in x]
        self.assertIn("PerfectGift LLC", ops)
        self.assertIn("Sutton Bank", iss)


if __name__ == "__main__":
    unittest.main()
