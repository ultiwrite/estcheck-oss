import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent.parent))

from estcheck import anchor, cleanroom, config, engine, netguard, sources
from estcheck.ledger import Ledger

FIXTURES = Path(__file__).parent.parent / "fixtures"


def published_keys(ledger):
    """The issuer's published keys, as a verifier would obtain them out of band."""
    from cryptography.hazmat.primitives import serialization
    out = {}
    for key_id, pub in ledger.keys.keyring().items():
        out[key_id] = pub.public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    return out


class Wave2TestCase(unittest.TestCase):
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


class TestCleanRoom(Wave2TestCase):
    def _populate(self):
        for p in fake_sources():
            p.start()
            self.addCleanup(p.stop)
        engine.observe_domain(self.ledger, "perfectgift.com")
        engine.observe_domain(self.ledger, "cardcash.com")
        anchor.publish_anchor(self.ledger, repo_path=Path(self.tmp.name) / "repo")

    def test_export_contains_no_private_key(self):
        self._populate()
        out = Path(self.tmp.name) / "export.json"
        export = cleanroom.export_ledger(self.ledger, out)
        text = out.read_text()
        self.assertNotIn("PRIVATE KEY", text)
        self.assertEqual(export["record_count"], self.ledger.chain_head())
        self.assertTrue(export["public_keys"])

    def test_cleanroom_verify_success_with_published_keys_only(self):
        self._populate()
        out = Path(self.tmp.name) / "export.json"
        export = cleanroom.export_ledger(self.ledger, out)
        result = cleanroom.verify_export(json.loads(out.read_text()),
                                         external_pubs=published_keys(self.ledger))
        self.assertEqual(result["verification_mode"], "externally_anchored")
        self.assertTrue(result["ok"])
        self.assertGreater(result["signatures_ok"], 0)
        self.assertEqual(result["signatures_bad"], 0)
        self.assertTrue(result["anchors_ok"])

    def test_cleanroom_detects_altered_export(self):
        self._populate()
        out = Path(self.tmp.name) / "export.json"
        export = cleanroom.export_ledger(self.ledger, out)
        data = json.loads(out.read_text())
        data["observations"][0]["payload"] = json.dumps({"tampered": True})
        result = cleanroom.verify_export(data)
        self.assertFalse(result["ok"])

    def test_cleanroom_detects_anchor_rollback(self):
        self._populate()
        engine.observe_domain(self.ledger, "third.com")
        anchor.publish_anchor(self.ledger, repo_path=Path(self.tmp.name) / "repo")
        out = Path(self.tmp.name) / "export.json"
        export = cleanroom.export_ledger(self.ledger, out)
        data = json.loads(out.read_text())
        heads_dir = Path(self.tmp.name) / "repo" / "heads"
        published = [json.loads(p.read_text()) for p in sorted(heads_dir.glob("2*.json"))]
        data["anchors"] = data["anchors"][:1]
        result = cleanroom.verify_export(data, published_anchors=published)
        self.assertFalse(result["ok"])
        self.assertTrue(result["anchor_rollback_detected"])


class TestKeyRotation(Wave2TestCase):
    def test_historical_signatures_survive_rotation(self):
        r1 = self.ledger.append_observation("a.com", "rdap", {"x": 1}, "registry")
        rot = self.ledger.keys.rotate()
        self.assertNotEqual(rot["retired_key_id"], rot["active_key_id"])
        r2 = self.ledger.append_observation("b.com", "rdap", {"y": 2}, "registry")
        self.assertEqual(r1["key_id"], rot["retired_key_id"])
        self.assertEqual(r2["key_id"], rot["active_key_id"])
        res = self.ledger.verify_chain()
        self.assertTrue(res["ok"])
        self.assertEqual(res["signatures_ok"], 2)
        self.assertEqual(res["signatures_bad"], 0)
        export = cleanroom.export_ledger(self.ledger, Path(self.tmp.name) / "e.json")
        cr = cleanroom.verify_export(export, external_pubs=published_keys(self.ledger))
        self.assertTrue(cr["ok"])
        self.assertEqual(cr["signatures_ok"], 2)

    def test_signature_with_wrong_key_fails(self):
        self.ledger.append_observation("a.com", "rdap", {"x": 1}, "registry")
        other_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(other_tmp.cleanup)
        other = Ledger(db_path=Path(other_tmp.name) / "l.db", keys_dir=Path(other_tmp.name) / "k")
        self.addCleanup(other.close)
        row = self.ledger.conn.execute("SELECT record_hash, signature FROM observations").fetchone()
        self.assertFalse(other.keys.verify(row["record_hash"], row["signature"]))


class TestNetGuard(Wave2TestCase):
    def _resolve_to(self, ip):
        return mock.patch("socket.getaddrinfo", lambda h, p, proto=None: [(None, None, None, "", (ip, 443))])

    def test_private_and_reserved_ips_rejected(self):
        for ip in ("127.0.0.1", "10.0.0.5", "192.168.1.1", "169.254.169.254", "0.0.0.0", "::1", "::ffff:10.0.0.1", "fd00::1", "fe80::1"):
            with self._resolve_to(ip):
                with self.assertRaises(netguard.UnsafeTargetError, msg=ip):
                    netguard.resolve_public_ips("x.com")

    def test_mixed_public_private_dns_rejected(self):
        with mock.patch("socket.getaddrinfo", lambda h, p, proto=None: [
            (None, None, None, "", ("93.184.216.34", 443)),
            (None, None, None, "", ("192.168.0.1", 443)),
        ]):
            with self.assertRaises(netguard.UnsafeTargetError):
                netguard.resolve_public_ips("rebind.example")

    def test_public_ip_allowed(self):
        with self._resolve_to("93.184.216.34"):
            self.assertEqual(netguard.resolve_public_ips("example.com"), ["93.184.216.34"])

    def test_non_https_refused(self):
        with self.assertRaises(netguard.UnsafeTargetError):
            netguard.safe_get("http://example.com/")

    def test_nonstandard_port_refused(self):
        with self._resolve_to("93.184.216.34"):
            with self.assertRaises(netguard.UnsafeTargetError):
                netguard.safe_get("https://example.com:8080/")

    def test_unicode_and_encoded_hosts_refused(self):
        for bad in ("https://exämple.com/", "https://ex%41mple.com/", "https://user@example.com/"):
            with self.assertRaises(netguard.UnsafeTargetError, msg=bad):
                netguard.safe_get(bad)

    def test_redirect_to_private_ip_refused(self):
        class R:
            status_code = 302
            is_redirect = True
            headers = {"Location": "https://169.254.169.254/latest/meta-data"}
            text = ""
            url = "https://example.com/"
        real = netguard._pinned_request
        calls = {"n": 0}
        def fake(url, headers=None, timeout=20):
            calls["n"] += 1
            if calls["n"] == 1:
                return R()
            return real(url, headers, timeout)
        def dispatch_getaddrinfo(h, p, proto=None):
            ip = "169.254.169.254" if "169.254" in h else "93.184.216.34"
            return [(None, None, None, "", (ip, 443))]
        with mock.patch("socket.getaddrinfo", dispatch_getaddrinfo), mock.patch.object(netguard, "_pinned_request", fake):
            with self.assertRaises(netguard.UnsafeTargetError):
                netguard.safe_get("https://example.com/")

    def test_redirect_loop_refused(self):
        class R:
            status_code = 302
            is_redirect = True
            headers = {"Location": "https://example.com/loop"}
            text = ""
            url = "https://example.com/"
        with mock.patch.object(netguard, "_pinned_request", lambda *a, **k: R()):
            with self.assertRaises(netguard.UnsafeTargetError):
                netguard.safe_get("https://example.com/")

    def test_connection_pinned_to_validated_ip_with_host_sni(self):
        import ssl
        ctx = ssl.create_default_context()
        conn = netguard.PinnedHTTPSConnection("93.184.216.34", "example.com", 443, 5, ctx)
        with mock.patch("socket.create_connection") as cc, mock.patch.object(ssl.SSLContext, "wrap_socket") as ws:
            conn._context = ctx
            conn.connect()
            cc.assert_called_once()
            self.assertEqual(cc.call_args[0][0], ("93.184.216.34", 443))
            self.assertEqual(ws.call_args[1]["server_hostname"], "example.com")


class TestBackupRestore(Wave2TestCase):
    def test_backup_restore_roundtrip(self):
        self.ledger.append_observation("a.com", "rdap", {"x": 1}, "registry")
        dest = Path(self.tmp.name) / "bak" / "ledger.db"
        self.ledger.backup(dest)
        self.assertTrue(dest.exists())
        res = self.ledger.restore(dest)
        self.assertTrue(res["ok"])
        self.assertEqual(res["checked"], 1)

    def test_restore_of_tampered_backup_fails_verification(self):
        self.ledger.append_observation("a.com", "rdap", {"x": 1}, "registry")
        dest = Path(self.tmp.name) / "ledger.db.bak"
        self.ledger.backup(dest)
        bad = Ledger(db_path=dest)
        bad.conn.execute("UPDATE observations SET payload=?", (json.dumps({"x": 999}),))
        bad.conn.commit()
        bad.close()
        res = self.ledger.restore(dest)
        self.assertFalse(res["ok"])


class TestOtsStates(Wave2TestCase):
    def test_ots_file_marked_pending_not_confirmed(self):
        self.ledger.append_observation("a.com", "rdap", {"x": 1}, "registry")
        res = anchor.publish_anchor(self.ledger, repo_path=Path(self.tmp.name) / "repo")
        ots_file = Path(self.tmp.name) / "repo" / "heads" / (res["date"] + ".ots.json")
        data = json.loads(ots_file.read_text())
        self.assertEqual(data["status"], "pending_ots_stamp")
        self.assertNotIn("confirmed", data["status"])


class TestSourceHealth(Wave2TestCase):
    def test_probe_records_health(self):
        self.ledger.add_source_health("rdap", "a.com", True, 200, 120.0)
        self.ledger.add_source_health("rdap", "b.com", False, None, 5000.0, "timeout")
        self.ledger.add_source_health("crtsh", "a.com", True, 200, 300.0)
        stats = self.ledger.source_health_stats(since_hours=1)
        by = {s["source"]: s for s in stats}
        self.assertEqual(by["rdap"]["availability"], 0.5)
        self.assertEqual(by["crtsh"]["availability"], 1.0)


if __name__ == "__main__":
    unittest.main()
