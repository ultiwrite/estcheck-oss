import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent.parent))

from estcheck import anchor, config, engine, sources, verdict
from estcheck.api import App
from estcheck.ledger import Ledger

FIXTURES = Path(__file__).parent.parent / "fixtures"
REPO = Path(__file__).parent.parent


class HardeningTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ["ESTCHECK_HOME"] = self.tmp.name
        config.DEFAULT_HOME = Path(self.tmp.name)
        self.ledger = Ledger(db_path=Path(self.tmp.name) / "ledger.db")
        self.addCleanup(self.ledger.close)


def fake_sources():
    html = (FIXTURES / "perfectgift.com.html").read_text()
    return [
        mock.patch.object(sources, "rdap", lambda d: sources.SourceResult("rdap", payload={"domain": d, "events": {"registration": "2020-01-01T00:00:00Z"}, "registrar": "R", "nameservers": []}, fetch_method="direct", http_status=200)),
        mock.patch.object(sources, "crtsh", lambda d: sources.SourceResult("crtsh", payload={"domain": d, "cert_count": 1, "first_cert": {"not_before": "2020-01-01", "issuer": "LE", "common_name": d}, "issuers": ["LE"]}, fetch_method="direct", http_status=200)),
        mock.patch.object(sources, "fetch_site", lambda d, fetcher=None: sources.SourceResult("site", payload={"domain": d, "url": "https://" + d, "status": 200, "content": html}, fetch_method="direct", http_status=200)),
        mock.patch.object(sources, "cfpb_complaints", lambda c, d: sources.SourceResult("cfpb", payload={"company": c, "count": 0}, fetch_method="direct", http_status=200)),
        mock.patch.object(sources, "fdic_bankfind", lambda n: sources.SourceResult("fdic", payload={"query": n, "found": True, "matches": [{"name": n, "cert": "1", "state": "OH", "active": "1"}]}, fetch_method="direct", http_status=200)),
    ]


class TestCryptoIntegrity(HardeningTestCase):
    def test_truncation_detected_against_anchor(self):
        for i in range(3):
            self.ledger.append_observation(f"d{i}.com", "rdap", {"x": i}, "registry")
        anchor.publish_anchor(self.ledger, repo_path=Path(self.tmp.name) / "repo")
        self.ledger.conn.execute("DELETE FROM observations WHERE domain='d2.com'")
        self.ledger.conn.commit()
        res = self.ledger.verify_chain()
        self.assertFalse(res["ok"])
        self.assertIn("truncation", res.get("reason", ""))

    def test_record_substitution_detected(self):
        self.ledger.append_observation("a.com", "rdap", {"x": 1}, "registry")
        r2 = self.ledger.append_observation("b.com", "crtsh", {"y": 2}, "log")
        self.ledger.conn.execute("UPDATE observations SET record_hash=? WHERE id=?", ("f" * 64, r2["id"]))
        self.ledger.conn.commit()
        res = self.ledger.verify_chain()
        self.assertFalse(res["ok"])

    def test_external_public_key_verification(self):
        self.ledger.append_observation("a.com", "rdap", {"x": 1}, "registry")
        pub_pem = self.ledger.keys.public_key_pem()
        other_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(other_tmp.cleanup)
        other = Ledger(db_path=Path(other_tmp.name) / "l.db", keys_dir=Path(other_tmp.name) / "keys")
        self.addCleanup(other.close)
        row = self.ledger.conn.execute(
            "SELECT record_hash, signature, signature_scheme FROM observations").fetchone()
        self.assertTrue(other.keys.verify_external(
            pub_pem, row["record_hash"], row["signature"], version=row["signature_scheme"]))
        self.assertFalse(
            other.keys.verify_external(pub_pem, row["record_hash"], row["signature"],
                                       version=1),
            "a signature minted in the v2 domain must not verify as a v1 signature")
        self.assertFalse(
            other.keys.verify_external(pub_pem, row["record_hash"], row["signature"],
                                       version=row["signature_scheme"],
                                       artifact="receipt"),
            "a signature minted for observations must not verify as a receipt signature")
        res = self.ledger.verify_chain(public_key_pem=pub_pem)
        self.assertTrue(res["ok"])
        self.assertEqual(res["verified_with"], "external_public_key")
        self.assertEqual(res["signatures_ok"], 1)

    def test_custody_anomaly_no_silent_key_rotation(self):
        self.ledger.append_observation("a.com", "rdap", {"x": 1}, "registry")
        pub_path = self.ledger.keys_dir / "collector_ed25519.pub.pem"
        priv_path = self.ledger.keys_dir / "collector_ed25519.pem"
        pub_pem = pub_path.read_text()
        priv_path.unlink()
        fresh = Ledger(db_path=self.ledger.db_path, keys_dir=self.ledger.keys_dir)
        self.addCleanup(fresh.close)
        with self.assertRaises(RuntimeError):
            fresh.append_observation("b.com", "rdap", {"y": 2}, "registry")
        self.assertFalse(priv_path.exists())
        self.assertEqual(pub_path.read_text(), pub_pem,
                         "a missing private key must not silently produce a new keypair")
        self.assertEqual(fresh.chain_head(), 1, "no unsigned record may be committed")
        res = fresh.verify_chain()
        self.assertTrue(res["ok"])
        self.assertTrue(res["fully_authenticated"])
        self.assertEqual(res["signatures_missing"], 0)

    def test_corrupted_private_key_fails_visibly(self):
        self.ledger.append_observation("a.com", "rdap", {"x": 1}, "registry")
        priv_path = self.ledger.keys_dir / "collector_ed25519.pem"
        priv_path.write_bytes(b"garbage")
        fresh = Ledger(db_path=self.ledger.db_path, keys_dir=self.ledger.keys_dir)
        self.addCleanup(fresh.close)
        with self.assertRaises(RuntimeError):
            fresh.append_observation("b.com", "rdap", {"y": 2}, "registry")


class TestSourceReliability(HardeningTestCase):
    def test_fetched_at_recorded_distinct_from_observed_at(self):
        for p in fake_sources():
            p.start()
            self.addCleanup(p.stop)
        engine.observe_domain(self.ledger, "perfectgift.com")
        obs = self.ledger.observations(domain="perfectgift.com", source="rdap")[0]
        self.assertIn("fetched_at", obs["payload"])
        self.assertIn("observed_at", obs)

    def test_retry_then_success(self):
        calls = {"n": 0}
        import requests as rq
        def flaky(url, headers=None, timeout=None):
            calls["n"] += 1
            if calls["n"] < 3:
                raise rq.ConnectionError("transient")
            class R:
                status_code = 200
                def json(self):
                    return {"events": [], "entities": []}
            return R()
        with mock.patch.object(sources.requests, "get", flaky):
            res = sources.rdap("example.com")
        self.assertTrue(res.available)
        self.assertEqual(calls["n"], 3)

    def test_retry_exhaustion_records_unavailable_not_negative(self):
        import requests as rq
        def always_fail(url, headers=None, timeout=None):
            raise rq.Timeout("timeout")
        with mock.patch.object(sources.requests, "get", always_fail):
            res = sources.rdap("example.com")
        self.assertFalse(res.available)
        self.assertIsNone(res.negative_evidence)


class TestApiHardening(HardeningTestCase):
    def setUp(self):
        super().setUp()
        self.app = App(anon_limit=3)
        for p in fake_sources():
            p.start()
            self.addCleanup(p.stop)
        engine.observe_domain(self.app.ledger, "perfectgift.com")
        self.app.ledger.add_api_key("eck_hard", "t", rate_limit_per_minute=3)

    def test_domain_validation(self):
        for bad in ("", "not a domain", "a" * 300, "-bad.com", "x..com"):
            status, body = self.app.check(bad, api_key="eck_hard")
            self.assertEqual(status, 400, bad)

    def test_revoked_key_rejected(self):
        self.app.ledger.add_api_key("eck_temp", "t2", 60)
        self.assertIsNotNone(self.app.ledger.api_key("eck_temp"))
        self.assertTrue(self.app.ledger.revoke_api_key("eck_temp"))
        status, body = self.app.check("perfectgift.com", api_key="eck_temp")
        self.assertEqual(status, 401)

    def test_anon_rate_limit(self):
        codes = [self.app.check("perfectgift.com", allow_anon=True, client_ip="1.2.3.4")[0] for _ in range(5)]
        self.assertEqual(codes[:3], [200, 200, 200])
        self.assertIn(429, codes[3:])

    def test_concurrent_rate_limit(self):
        results = []
        def hit():
            results.append(self.app.check("perfectgift.com", api_key="eck_hard", endpoint="/v1/check")[0])
        threads = [threading.Thread(target=hit) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertIn(429, results)
        self.assertLessEqual(results.count(200), 3)

    def test_free_check_flywheel_observes_unknown_domain(self):
        status, body = self.app.check("newdomain-example.com", allow_anon=True, client_ip="9.9.9.9")
        self.assertEqual(status, 200)
        self.assertTrue(self.app.ledger.observations(domain="newdomain-example.com", limit=1))

    def test_dispute_validation_and_limit(self):
        status, _ = self.app.dispute({"domain": "bad domain!", "detail": "x"}, client_ip="5.5.5.5")
        self.assertEqual(status, 400)
        status, _ = self.app.dispute({"domain": "perfectgift.com"}, client_ip="5.5.5.5")
        self.assertEqual(status, 400)
        codes = [self.app.dispute({"domain": "perfectgift.com", "detail": "d", "claimant": "c"}, client_ip="5.5.5.5")[0] for _ in range(5)]
        self.assertIn(429, codes)


class TestOps(HardeningTestCase):
    def test_idempotent_anchor_same_day(self):
        self.ledger.append_observation("a.com", "rdap", {"x": 1}, "registry")
        r1 = anchor.publish_anchor(self.ledger, repo_path=Path(self.tmp.name) / "repo")
        r2 = anchor.publish_anchor(self.ledger, repo_path=Path(self.tmp.name) / "repo")
        self.assertEqual(r1["date"], r2["date"])
        self.assertEqual(r1["head_hash"], r2["head_hash"])

    def test_run_daily_failure_exit_code(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        dest = Path(tmp.name)
        for item in ("estcheck", "ledger.py", "run_daily.sh"):
            src = REPO / item
            if src.is_dir():
                shutil.copytree(src, dest / item)
            else:
                shutil.copy2(src, dest / item)
        os.chmod(dest / "run_daily.sh", 0o755)
        (dest / "ledger.db").write_bytes(b"not a sqlite database")
        env = dict(os.environ, ESTCHECK_HOME=str(dest))
        proc = subprocess.run(["bash", str(dest / "run_daily.sh")], capture_output=True, text=True, env=env, timeout=120)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("CHAIN FAILURE", (dest / "daily.log").read_text())

    def test_run_daily_success_exit_zero(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        dest = Path(tmp.name)
        for item in ("estcheck", "ledger.py", "run_daily.sh"):
            src = REPO / item
            if src.is_dir():
                shutil.copytree(src, dest / item)
            else:
                shutil.copy2(src, dest / item)
        os.chmod(dest / "run_daily.sh", 0o755)
        env = dict(os.environ, ESTCHECK_HOME=str(dest))
        proc = subprocess.run(["bash", str(dest / "run_daily.sh")], capture_output=True, text=True, env=env, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr + (dest / "daily.log").read_text())


class TestMcp(HardeningTestCase):
    def test_build_server_registers_tool(self):
        try:
            import mcp  # noqa: F401
        except ImportError:
            self.skipTest("mcp package not installed in this environment")
        from estcheck import mcp_server
        server = mcp_server.build_server()
        self.assertIsNotNone(server)
        tools = getattr(server, "_tools", None) or getattr(server, "tools", None)
        names = []
        if tools is not None:
            try:
                names = [t.name for t in tools.values()] if isinstance(tools, dict) else [t.name for t in tools]
            except Exception:
                names = []
        import asyncio
        try:
            listed = asyncio.run(server.list_tools())
            names = [t.name for t in listed]
        except Exception:
            pass
        self.assertIn("estcheck_counterparty", names)

    def test_mcp_payload_parity_with_engine(self):
        from estcheck import mcp_server
        for p in fake_sources():
            p.start()
            self.addCleanup(p.stop)
        engine.observe_domain(self.ledger, "perfectgift.com")
        payload = mcp_server.counterparty_payload("perfectgift.com")
        direct = engine.verify_domain(self.ledger, "perfectgift.com")
        self.assertEqual(payload["verdict"], direct["verdict"])
        self.assertEqual(payload["churn_event_count"], direct["churn_event_count"])


if __name__ == "__main__":
    unittest.main()
