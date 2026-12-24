import ipaddress
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent.parent))

from estcheck import anchor, cleanroom, clientip, config
from estcheck.ledger import Ledger

REPO = Path(__file__).parent.parent


class TestClientIP(unittest.TestCase):
    NETS = [ipaddress.ip_network("10.0.0.0/8"), ipaddress.ip_network("192.168.1.1/32")]

    def test_direct_connection_ignores_xff(self):
        self.assertEqual(clientip.resolve_client_ip("203.0.113.9", "1.2.3.4", self.NETS), "203.0.113.9")

    def test_trusted_proxy_uses_rightmost_untrusted_xff(self):
        self.assertEqual(
            clientip.resolve_client_ip("10.0.0.5", "203.0.113.9, 10.0.0.5", self.NETS), "203.0.113.9")

    def test_multi_hop_xff(self):
        self.assertEqual(
            clientip.resolve_client_ip("10.0.0.5", "203.0.113.9, 10.0.0.7, 10.0.0.5", self.NETS), "203.0.113.9")

    def test_all_trusted_hops_falls_back_to_peer(self):
        self.assertEqual(clientip.resolve_client_ip("10.0.0.5", "10.0.0.7", self.NETS), "10.0.0.5")

    def test_malformed_xff_falls_back_to_peer(self):
        self.assertEqual(clientip.resolve_client_ip("10.0.0.5", "not-an-ip", self.NETS), "10.0.0.5")

    def test_missing_xff_uses_peer(self):
        self.assertEqual(clientip.resolve_client_ip("10.0.0.5", None, self.NETS), "10.0.0.5")

    def test_no_trusted_proxies_configured_ignores_everything(self):
        with mock.patch.dict(os.environ, {"ESTCHECK_TRUSTED_PROXIES": ""}):
            self.assertEqual(clientip.resolve_client_ip("10.0.0.5", "203.0.113.9"), "10.0.0.5")

    def test_env_config_parsing(self):
        with mock.patch.dict(os.environ, {"ESTCHECK_TRUSTED_PROXIES": "10.0.0.0/8, 172.16.0.0/12"}):
            nets = clientip.trusted_proxy_networks()
            self.assertEqual(len(nets), 2)
            self.assertEqual(clientip.resolve_client_ip("172.16.0.9", "203.0.113.9"), "203.0.113.9")


class TestOtsStateMachine(unittest.TestCase):
    def test_valid_transitions(self):
        self.assertTrue(anchor.ots_transition("local_stamp_request", "submitted"))
        self.assertTrue(anchor.ots_transition("submitted", "calendar_accepted"))
        self.assertTrue(anchor.ots_transition("calendar_accepted", "proof_retrieved"))
        self.assertTrue(anchor.ots_transition("proof_retrieved", "independently_verified"))

    def test_invalid_transitions_rejected(self):
        self.assertFalse(anchor.ots_transition("local_stamp_request", "independently_verified"))
        self.assertFalse(anchor.ots_transition("independently_verified", "submitted"))
        self.assertFalse(anchor.ots_transition("bogus", "submitted"))

    def test_pending_never_externally_anchored(self):
        for s in anchor.PENDING_STATES:
            self.assertFalse(anchor.is_externally_anchored(s))
        self.assertTrue(anchor.is_externally_anchored("independently_verified"))

    def test_anchor_file_records_pending_state(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        os.environ["ESTCHECK_HOME"] = tmp.name
        config.DEFAULT_HOME = Path(tmp.name)
        ledger = Ledger(db_path=Path(tmp.name) / "l.db")
        self.addCleanup(ledger.close)
        ledger.append_observation("a.com", "rdap", {"x": 1}, "registry")
        res = anchor.publish_anchor(ledger, repo_path=Path(tmp.name) / "repo")
        data = json.loads((Path(tmp.name) / "repo" / "heads" / (res["date"] + ".ots.json")).read_text())
        self.assertEqual(data["ots_state"], "local_stamp_request")
        self.assertFalse(data["externally_anchored"])
        self.assertFalse(anchor.is_externally_anchored(data["ots_state"]))


class TestAnchorFreshness(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ["ESTCHECK_HOME"] = self.tmp.name
        config.DEFAULT_HOME = Path(self.tmp.name)
        self.ledger = Ledger(db_path=Path(self.tmp.name) / "l.db")
        self.addCleanup(self.ledger.close)

    def test_latest_anchor_selection_by_chain_head(self):
        for i in range(2):
            self.ledger.append_observation(f"d{i}.com", "rdap", {"x": i}, "registry")
        anchor.publish_anchor(self.ledger, repo_path=Path(self.tmp.name) / "repo")
        for i in range(2, 5):
            self.ledger.append_observation(f"d{i}.com", "rdap", {"x": i}, "registry")
        anchor.publish_anchor(self.ledger, repo_path=Path(self.tmp.name) / "repo")
        last = self.ledger.last_anchor()
        self.assertEqual(int(last["chain_head"]), 5)
        res = self.ledger.verify_chain()
        self.assertTrue(res["ok"])

    def test_duplicate_json_keys_last_wins_documented(self):
        raw = '{"a": 1, "a": 2}'
        self.assertEqual(json.loads(raw), {"a": 2})


if __name__ == "__main__":
    unittest.main()


class TestFourClocks(unittest.TestCase):
    def test_tenure_clocks_separated(self):
        import tempfile, os
        from pathlib import Path
        from estcheck import config, engine, sources, entities
        from estcheck.ledger import Ledger
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        os.environ["ESTCHECK_HOME"] = tmp.name
        config.DEFAULT_HOME = Path(tmp.name)
        ledger = Ledger(db_path=Path(tmp.name) / "l.db")
        self.addCleanup(ledger.close)
        from unittest import mock
        with mock.patch.object(sources, "rdap", lambda d: sources.SourceResult("rdap", payload={"domain": d, "events": {"registration": "1997-05-05T00:00:00Z"}}, fetch_method="direct", http_status=200)), \
             mock.patch.object(sources, "crtsh", lambda d: sources.SourceResult("crtsh", payload={"domain": d, "cert_count": 1, "first_cert": {"not_before": "2018-01-01", "issuer": "LE", "common_name": d}, "issuers": ["LE"]}, fetch_method="direct", http_status=200)), \
             mock.patch.object(sources, "fetch_site", lambda d, fetcher=None: sources.SourceResult("site", payload={"domain": d, "status": 200, "content": "<p>Founded 2019.</p>"}, fetch_method="direct", http_status=200)), \
             mock.patch.object(sources, "wayback_latest", lambda d: sources.SourceResult("wayback", payload={"domain": d, "snapshot": None}, fetch_method="wayback-api", http_status=200)):
            engine.observe_domain(ledger, "old-domain-new-biz.com")
        t = entities.tenure_report(ledger, "old-domain-new-biz.com")
        clocks = t["tenure_clocks"]
        for k in ("domain_tenure", "entity_tenure", "relationship_tenure", "operational_tenure"):
            self.assertIn(k, clocks)
        self.assertTrue(clocks["domain_tenure"]["since"].startswith("1997"))
        self.assertIsNone(clocks["entity_tenure"]["since"])
        self.assertTrue(clocks["operational_tenure"]["since"])


class TestRotationLog(unittest.TestCase):
    def test_rotation_appended_to_anchor_repo_log(self):
        import tempfile, os
        from pathlib import Path
        from estcheck import anchor, config
        from estcheck.ledger import Ledger
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        os.environ["ESTCHECK_HOME"] = tmp.name
        config.DEFAULT_HOME = Path(tmp.name)
        ledger = Ledger(db_path=Path(tmp.name) / "l.db")
        self.addCleanup(ledger.close)
        ledger.append_observation("a.com", "rdap", {"x": 1}, "registry")
        repo = Path(tmp.name) / "repo"
        rot = ledger.keys.rotate()
        anchor.log_key_rotation(repo, rot)
        line = (repo / "keys" / "rotations.log").read_text().strip()
        import json
        rec = json.loads(line)
        self.assertEqual(rec["retired_key_id"], rot["retired_key_id"])
