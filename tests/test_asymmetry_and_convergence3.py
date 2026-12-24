# SPDX-License-Identifier: Apache-2.0
"""Regression tests for asymmetry analysis, OpenTimestamps Bitcoin parsing,
and Cloudflare Workers collector catalog integrity."""
from __future__ import annotations

import re
import tempfile
import unittest
from pathlib import Path

from estcheck import asymmetry
from estcheck.ledger import Ledger
from ops import upgrade_ots

ROOT = Path(__file__).resolve().parent.parent


class AsymmetryEngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.ledger = Ledger(base / "ledger.db", base / "keys")
        self.addCleanup(self.ledger.close)

    def test_analyze_change_asymmetry_separates_observed_and_inferred(self):
        res = asymmetry.analyze_change_asymmetry(
            domain="example-pay.test",
            entity_name="Example Pay Inc.",
            surface="policy:restricted_businesses",
            change_class="prohibited_business_policy",
            consequential=True,
            prev_representation="obs-1",
            current_representation="obs-2",
            prev_last_observed_at="2026-12-20T00:00:00Z",
            new_first_observed_at="2026-12-21T12:00:00Z",
            supporting_evidence=[{"role": "previous", "observation_id": "obs-1"}],
        )
        self.assertEqual(res["schema"], "estcheck.change-asymmetry.v1")
        obs = res["observed_facts"]
        inf = res["inferred_analysis"]
        self.assertEqual(obs["uncertainty_interval"]["width_hours"], 36.0)
        self.assertIn("NOT claimed", obs["uncertainty_interval"]["semantics"])
        self.assertFalse(obs["responsible_entity"]["legal_identity_verified"])
        self.assertIn("merchant_acquirers", inf["relevant_institutions"])
        self.assertFalse(inf["retention_and_redistribution_rights"]["raw_body_redistribution_permitted"])

    def test_build_longitudinal_object_with_disappearance_and_merkle_proof(self):
        self.ledger.append_observation(
            "merchant.example", "surface:terms", {"status": 200, "url": "https://merchant.example/terms"},
            "web", fetch_method="https", http_status=200, observed_at="2026-12-20T00:00:00Z",
        )
        self.ledger.append_observation(
            "merchant.example", "surface:terms", {"status": 410, "url": "https://merchant.example/terms"},
            "web", fetch_method="https", http_status=410, observed_at="2026-12-21T00:00:00Z",
        )
        obj = asymmetry.build_longitudinal_object(self.ledger.db_path, "merchant.example")
        self.assertEqual(obj["format"], asymmetry.LONGITUDINAL_OBJECT_FORMAT)
        self.assertEqual(obj["evidence_continuity"]["observation_count"], 2)
        self.assertEqual(obj["evidence_continuity"]["span_hours"], 24.0)
        self.assertEqual(len(obj["source_disappearance"]), 1)
        self.assertEqual(obj["source_disappearance"][0]["final_status"], 410)
        self.assertIsNotNone(obj["independent_witness_coverage"]["latest_observation_merkle_proof"])
        self.assertFalse(obj["entity_identity_history"]["legal_identity_verified"])


class OtsUpgradeParserTests(unittest.TestCase):
    def test_extracts_bitcoin_block_height_from_tag(self):
        n = 981150
        encoded = bytearray()
        while True:
            b = n & 0x7F
            n >>= 7
            if n:
                encoded.append(b | 0x80)
            else:
                encoded.append(b)
                break
        blob = b"\x00\x01" + upgrade_ots.OTS_BITCOIN_TAG + bytes([len(encoded)]) + bytes(encoded)
        self.assertEqual(upgrade_ots._parse_bitcoin_block_height(blob), 981150)

    def test_returns_none_when_no_bitcoin_tag(self):
        self.assertIsNone(upgrade_ots._parse_bitcoin_block_height(b"\x00\xff\x12\x34"))


class CloudflareCatalogIntegrityTests(unittest.TestCase):
    def test_catalog_contains_high_consequence_https_targets(self):
        catalog_text = (ROOT / "deploy/cf-collector/src/catalog.js").read_text(encoding="utf-8")
        target_ids = re.findall(r'target_id:\s*"([^"]+)"', catalog_text)
        urls = re.findall(r'url:\s*"([^"]+)"', catalog_text)
        self.assertGreaterEqual(len(target_ids), 20)
        self.assertEqual(len(target_ids), len(set(target_ids)), "duplicate target_id in catalog.js")
        self.assertEqual(len(urls), len(target_ids))
        for u in urls:
            self.assertTrue(u.startswith("https://"), f"non-HTTPS target URL: {u}")


if __name__ == "__main__":
    unittest.main()
