# SPDX-License-Identifier: Apache-2.0
"""Regression tests for unsigned-record provenance classification, Historical
Scarcity Index, configurable consumer interoperability boundary, and standalone
synthetic sample verification."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from estcheck import config, interop, provenance, scarcity
from estcheck.ledger import Ledger


class ProvenanceAndLegacyAttestationTests(unittest.TestCase):
    def test_classify_unsigned_preserves_bytes_and_separates_legacy_from_anomaly(self):
        old_home = config.DEFAULT_HOME
        try:
            with tempfile.TemporaryDirectory() as tmp:
                config.DEFAULT_HOME = Path(tmp)
                with Ledger() as ledger:
                    for i in range(10):
                        ledger.append_observation(f"d{i}.example", "site", {"n": i}, "web")
                    db_file = Path(tmp) / "ledger.db"
                    from cryptography.hazmat.primitives import serialization
                    pub = serialization.load_pem_public_key(ledger.keys.public_key_pem().encode("utf-8"))
                    lid = ledger.ledger_id()
                    head = ledger.last_record()["record_hash"]

                    ledger.conn.execute("UPDATE observations SET signature='', key_id='' WHERE rowid IN (1, 2, 3, 7)")
                    ledger.conn.commit()
                    before_hashes = [r[0] for r in ledger.conn.execute("SELECT record_hash FROM observations ORDER BY rowid")]

                    rep = provenance.classify_unsigned_records(db_file)
                    self.assertEqual(rep["total_records"], 10)
                    self.assertEqual(rep["total_unsigned"], 4)
                    self.assertEqual(rep["counts"][provenance.PROVENANCE_LEGACY_PRE_SIGNING], 3)
                    self.assertEqual(rep["counts"][provenance.PROVENANCE_POST_SIGNING_ANOMALY], 1)
                    self.assertTrue(rep["has_unexplained_anomalies"])
                    self.assertTrue(rep["chain_linkage_intact"])

                    after_hashes = [r[0] for r in ledger.conn.execute("SELECT record_hash FROM observations ORDER BY rowid")]
                    self.assertEqual(before_hashes, after_hashes)

                    first_u = rep["unsigned_records"][0]
                    att = provenance.create_legacy_review_attestation(
                        original_record_hash=first_u["record_hash"],
                        original_position=first_u["position"],
                        original_observed_at=first_u["observed_at"],
                        classification=first_u["classification"],
                        review_finding="Verified pre-signing genesis prefix covered by signed chain head",
                        ledger_id=lid,
                        covering_signed_head_hash=head,
                        keys=ledger.keys,
                    )
                    self.assertFalse(att["contemporaneous_signature"])
                    ver = provenance.verify_legacy_review_attestation(att, pub)
                    self.assertTrue(ver["ok"])

                    forged = dict(att)
                    forged["contemporaneous_signature"] = True
                    self.assertFalse(provenance.verify_legacy_review_attestation(forged, pub)["ok"])
        finally:
            config.DEFAULT_HOME = old_home

    def test_trust_dimensions_never_collapse_signature_into_truth(self):
        dims = provenance.trust_dimensions(
            cryptographic_integrity={"ok": True},
            collection_provenance={"class": "live_observed"},
            temporal_witnessing={"confirmed": 2},
        )
        self.assertEqual(len(dims["dimensions"]), 8)
        self.assertEqual(dims["dimensions"]["observation_accuracy"]["status"], "unverified_external_claim")


class ScarcityAndInteropTests(unittest.TestCase):
    def test_scarcity_audit_and_interop_on_synthetic_corpus(self):
        old_home = config.DEFAULT_HOME
        try:
            with tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp)
                config.DEFAULT_HOME = base
                db_path = base / "ledger.db"
                with Ledger(db_path=db_path, keys_dir=base / "keys") as ledger:
                    domains = ["alpha.example", "beta.example", "gamma.example"]
                    for idx in range(9):
                        dom = domains[idx % len(domains)]
                        ledger.append_observation(
                            dom,
                            "surface:pricing",
                            {"url": f"https://{dom}/pricing", "status": 200, "seq": idx},
                            "web",
                            fetch_method="synthetic",
                            http_status=200,
                            observed_at=f"2026-12-01T{10 + idx:02d}:00:00Z",
                        )

                rep = scarcity.audit_corpus(db_path)
                self.assertEqual(rep["metrics"]["total_observations"], 9)
                self.assertEqual(rep["metrics"]["distinct_domains"], 3)
                hsi = rep["historical_scarcity_index"]
                self.assertEqual(len(hsi["components"]), 6)
                self.assertEqual(len(hsi["weight_sensitivity"]), 4)
                self.assertGreaterEqual(hsi["score_range"]["max"], hsi["score_range"]["min"])

                # Affiliate interop boundary enforces read-only + anti-circular-trust warning
                client = interop.EstCheckConsumerClient(
                    db_path=db_path,
                    consumer_id="affiliate-underwriter",
                    affiliate_consumers=["affiliate-underwriter"],
                )
                self.assertTrue(client.is_affiliate)
                hist = client.get_entity_history("alpha.example")
                self.assertFalse(hist["boundary"]["shared_signing_authority"])
                self.assertFalse(hist["boundary"]["shared_write_access"])
                self.assertIsNotNone(hist["boundary"]["circular_trust_warning"])

                # Env-configured affiliate list also works
                prev_env = os.environ.get("ESTCHECK_AFFILIATE_CONSUMERS")
                os.environ["ESTCHECK_AFFILIATE_CONSUMERS"] = "internal-risk-engine,group-fund"
                try:
                    env_client = interop.EstCheckConsumerClient(db_path=db_path, consumer_id="internal-risk-engine")
                    self.assertTrue(env_client.is_affiliate)
                finally:
                    if prev_env is None:
                        os.environ.pop("ESTCHECK_AFFILIATE_CONSUMERS", None)
                    else:
                        os.environ["ESTCHECK_AFFILIATE_CONSUMERS"] = prev_env

                # External consumer has no affiliate warning
                ext = interop.EstCheckConsumerClient(db_path=db_path, consumer_id="independent-auditor-1")
                self.assertFalse(ext.is_affiliate)
                self.assertIsNone(ext.get_provenance_summary()["boundary"]["circular_trust_warning"])

                # Inclusion proof via interop verifies cleanly
                obs_hash = hist["data"]["observations"][0]["record_hash"]
                inc = client.get_inclusion_proof(obs_hash)
                self.assertEqual(inc["data"]["proof_type"], "inclusion")
                self.assertEqual(inc["data"]["tree_size"], 9)

                # Corpus audit --db-label sanitizes raw filesystem paths
                repo = Path(__file__).resolve().parent.parent
                proc = subprocess.run(
                    [
                        sys.executable,
                        str(repo / "ops" / "corpus_audit.py"),
                        "--db", str(db_path),
                        "--db-label", "synthetic:ledger.db",
                    ],
                    capture_output=True, text=True, timeout=30,
                )
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                data = json.loads(proc.stdout)
                self.assertEqual(data["db_path"], "synthetic:ledger.db")
                self.assertEqual(data["unsigned_classification"]["db_path"], "synthetic:ledger.db")
                self.assertNotIn(str(db_path), proc.stdout)
        finally:
            config.DEFAULT_HOME = old_home


class SyntheticSampleExportVerificationTests(unittest.TestCase):
    def test_synthetic_sample_ledger_verifies_offline(self):
        repo = Path(__file__).resolve().parent.parent
        export_path = repo / "examples" / "sample-ledger" / "evidence-export.json"
        pub_path = repo / "examples" / "sample-ledger" / "collector_public_key.pem"
        self.assertTrue(export_path.is_file())
        self.assertTrue(pub_path.is_file())
        proc = subprocess.run(
            [sys.executable, str(repo / "verify_export.py"), str(export_path), "--public-key", str(pub_path)],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        parsed = json.loads(proc.stdout)
        self.assertTrue(parsed["ok"])
        self.assertTrue(parsed["fully_authenticated"])
        self.assertEqual(parsed["records_authenticated"], parsed["record_count"])


if __name__ == "__main__":
    unittest.main()
