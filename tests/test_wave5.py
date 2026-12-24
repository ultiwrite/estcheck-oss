import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent.parent))

from estcheck import cleanroom, config, engine, investigate, sources
from estcheck.ledger import Ledger, strict_loads
from estcheck.orchestrator import FailureClass, Orchestrator

FIXTURES = Path(__file__).parent.parent / "fixtures"


def _crtsh(d, ok):
    if not ok:
        return sources.SourceResult("crtsh", ok=False, error="502")
    return sources.SourceResult("crtsh", payload={"domain": d, "cert_count": 1, "first_cert": {"not_before": "2020-01-01", "issuer": "LE", "common_name": d}, "issuers": ["LE"]}, fetch_method="direct", http_status=200)


def fake_sources(site_html=None, crtsh_ok=True, fdic_found=True):
    html = site_html if site_html is not None else (FIXTURES / "perfectgift.com.html").read_text()
    return [
        mock.patch.object(sources, "rdap", lambda d: sources.SourceResult("rdap", payload={"domain": d, "events": {"registration": "2020-01-01T00:00:00Z"}, "registrar": "R", "nameservers": []}, fetch_method="direct", http_status=200)),
        mock.patch.object(sources, "crtsh", lambda d: _crtsh(d, crtsh_ok)),
        mock.patch.object(sources, "fetch_site", lambda d, fetcher=None: sources.SourceResult("site", payload={"domain": d, "url": "https://" + d, "status": 200, "content": html}, fetch_method="direct", http_status=200)),
        mock.patch.object(sources, "wayback_latest", lambda d: sources.SourceResult("wayback", payload={"domain": d, "snapshot": None, "queried": [d]}, fetch_method="wayback-api", http_status=200)),
        mock.patch.object(sources, "cfpb_complaints", lambda c, d: (_ for _ in ()).throw(RuntimeError("retired source must not be called"))),
        mock.patch.object(sources, "fdic_bankfind", lambda n: sources.SourceResult("fdic", payload={"query": n, "found": fdic_found, "matches": [{"name": n, "cert": "1", "state": "OH", "active": "1"}] if fdic_found else []}, fetch_method="direct", http_status=200)),
    ]


def published_keys(ledger):
    """The issuer's published keys, as a verifier would obtain them out of band."""
    from cryptography.hazmat.primitives import serialization
    out = {}
    for key_id, pub in ledger.keys.keyring().items():
        out[key_id] = pub.public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    return out


class Wave5Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ["ESTCHECK_HOME"] = self.tmp.name
        config.DEFAULT_HOME = Path(self.tmp.name)
        self.ledger = Ledger(db_path=Path(self.tmp.name) / "l.db")
        self.addCleanup(self.ledger.close)

    def observe(self, domain, **kw):
        patches = fake_sources(**kw)
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        return engine.observe_domain(self.ledger, domain)


class TestOrchestrator(Wave5Case):
    def test_cfpb_retired_never_called_and_marked(self):
        v = self.observe("perfectgift.com")
        self.assertEqual(v["failure_classes"]["cfpb"], FailureClass.RETIRED)
        obs = self.ledger.observations(domain="perfectgift.com", source="cfpb")[0]
        self.assertTrue(obs["payload"].get("retired"))
        self.assertIn("retired", obs["negative_evidence"]["coverage_note"])

    def test_circuit_breaker_opens_after_failures(self):
        orch = Orchestrator.default()
        with mock.patch.object(sources, "crtsh", lambda d: sources.SourceResult("crtsh", ok=False, error="502")):
            for _ in range(3):
                orch.acquire("crtsh", "x.com")
            res, fc = orch.acquire("crtsh", "x.com")
        self.assertEqual(fc, FailureClass.CIRCUIT_OPEN)
        self.assertIsNone(res)

    def test_failure_classification(self):
        orch = Orchestrator.default()
        r = sources.SourceResult("crtsh", ok=False, http_status=429, error="rl")
        self.assertEqual(orch.classify(r), FailureClass.RATE_LIMITED)
        r2 = sources.SourceResult("crtsh", ok=False, error="boom")
        self.assertEqual(orch.classify(r2), FailureClass.UNAVAILABLE)

    def test_outage_never_churn_with_orchestrator(self):
        self.observe("perfectgift.com")
        patches = fake_sources(crtsh_ok=False)
        for p in patches:
            p.start()
        try:
            engine.observe_domain(self.ledger, "perfectgift.com")
        finally:
            for p in patches:
                p.stop()
        self.assertEqual(self.ledger.churn_events("perfectgift.com"), [])


class TestInvestigation(Wave5Case):
    def test_questions_raised_with_states(self):
        v = self.observe("perfectgift.com")
        inv = v["investigation"]
        self.assertGreaterEqual(len(inv["questions"]), 3)
        states = {q["state"] for q in inv["questions"]}
        self.assertIn(investigate.Q_CORROBORATED, states)
        persisted = self.ledger.questions(domain="perfectgift.com")
        self.assertEqual(len(persisted), len(inv["questions"]))

    def test_contradicted_claim_marks_question(self):
        v = self.observe("fake-issuer.com", fdic_found=False)
        states = {q["state"] for q in v["investigation"]["questions"]}
        self.assertIn(investigate.Q_CONTRADICTED, states)

    def test_budget_bounds_questions(self):
        v = self.observe("perfectgift.com")
        self.assertLessEqual(len(v["investigation"]["questions"]), investigate.DEFAULT_BUDGET["max_questions"])


class TestDimensionsAndStrictJson(Wave5Case):
    def test_dimensions_present(self):
        v = self.observe("perfectgift.com")
        d = v["dimensions"]
        for k in ("identity_verification", "claim_coherence", "evidence_sufficiency",
                  "material_contradictions", "evidence_freshness", "unresolved_questions",
                  "recommended_additional_verification"):
            self.assertIn(k, d)
        self.assertEqual(d["identity_verification"], "corroborated")

    def test_strict_loads_rejects_duplicate_keys(self):
        with self.assertRaises(ValueError):
            strict_loads('{"a": 1, "a": 2}')
        self.assertEqual(strict_loads('{"a": 1}'), {"a": 1})

    def test_cleanroom_rejects_duplicate_key_export(self):
        self.ledger.append_observation("a.com", "rdap", {"x": 1}, "registry")
        export = cleanroom.export_ledger(self.ledger, Path(self.tmp.name) / "e.json")
        data = json.loads((Path(self.tmp.name) / "e.json").read_text())
        data["observations"][0]["payload"] = '{"x": 1, "x": 2}'
        res = cleanroom.verify_export(data)
        self.assertFalse(res["ok"])


class TestJourneys(Wave5Case):
    def test_journey_a_established_legitimate(self):
        html = (FIXTURES / "target.com.html").read_text()
        v = self.observe("target.com", site_html=html)
        self.assertEqual(v["verdict"], config.VERDICT_COHERENT)
        self.assertEqual(v["dimensions"]["claim_coherence"], "coherent")

    def test_journey_b_new_legitimate_not_adverse(self):
        v = self.observe("newco.com", site_html="<p>Founded 2019. Issued by Sutton Bank.</p>")
        self.assertNotEqual(v["verdict"], config.VERDICT_INCOHERENT)

    def test_journey_c_contradiction_identified(self):
        v = self.observe("bad.com", site_html="<p>Founded 2030. Issued by Ghost Bank.</p>", fdic_found=False)
        self.assertEqual(v["verdict"], config.VERDICT_INCOHERENT)
        self.assertTrue(v["material_flags"])
        self.assertIn("issuer", v["dimensions"]["material_contradictions"][0] + " ".join(v["material_flags"]))

    def test_journey_d_provider_outage_operational(self):
        patches = fake_sources(crtsh_ok=False)
        for p in patches:
            p.start()
        v = engine.observe_domain(self.ledger, "outage.com", orchestrator=None) if False else None
        for p in patches:
            p.stop()
        orch = Orchestrator.default()
        with mock.patch.object(sources, "crtsh", lambda d: sources.SourceResult("crtsh", ok=False, error="502")), \
             mock.patch.object(sources, "fetch_site", lambda d, fetcher=None: sources.SourceResult("site", ok=False, error="timeout")), \
             mock.patch.object(sources, "rdap", lambda d: sources.SourceResult("rdap", ok=False, error="timeout")), \
             mock.patch.object(sources, "wayback_latest", lambda d: sources.SourceResult("wayback", ok=False, error="timeout")):
            v = engine.observe_domain(self.ledger, "outage.com")
        self.assertEqual(v["verdict"], config.VERDICT_INSUFFICIENT)
        self.assertTrue(any("unavailable" in u for u in v["unverified"]))
        self.assertEqual(self.ledger.churn_events("outage.com"), [])

    def test_journey_e_identity_ambiguity_no_consolidation(self):
        v1 = self.observe("alpha.com", site_html="<p>Operated by Alpha LLC.</p>")
        v2 = self.observe("beta.com", site_html="<p>Operated by Beta LLC.</p>")
        self.assertNotEqual(v1["claims"]["claimed_operator"], v2["claims"]["claimed_operator"])

    def test_journey_h_evidence_revision_append_only(self):
        v1 = self.observe("rev.com", site_html="<p>Founded 2019. Issued by Sutton Bank.</p>")
        h1 = self.ledger.last_record()["record_hash"]
        v2 = self.observe("rev.com", site_html="<p>Founded 2031. Issued by Sutton Bank.</p>")
        self.assertEqual(v2["verdict"], config.VERDICT_INCOHERENT)
        rows = self.ledger.conn.execute("SELECT record_hash FROM observations ORDER BY rowid").fetchall()
        self.assertIn(h1, [r["record_hash"] for r in rows])
        self.assertTrue(self.ledger.verify_chain()["ok"])

    def test_journey_i_cleanroom_independent(self):
        self.observe("perfectgift.com")
        from estcheck import anchor
        anchor.publish_anchor(self.ledger, repo_path=Path(self.tmp.name) / "repo")
        export = cleanroom.export_ledger(self.ledger, Path(self.tmp.name) / "e.json")
        res = cleanroom.verify_export(export, external_pubs=published_keys(self.ledger))
        self.assertTrue(res["ok"])
        self.assertGreater(res["signatures_ok"], 0)

    def test_journey_j_restore_recovery(self):
        self.observe("perfectgift.com")
        dest = Path(self.tmp.name) / "bak.db"
        self.ledger.backup(dest)
        res = self.ledger.restore(dest)
        self.assertTrue(res["ok"])


if __name__ == "__main__":
    unittest.main()
