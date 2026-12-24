import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from estcheck import assertions, config, corpus, observation, temporal
from estcheck.ledger import Ledger

PAGE = "<p>Refunds within 30 days. This website is operated by Example LLC.</p>"


class CorpusTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ["ESTCHECK_HOME"] = self.tmp.name
        config.DEFAULT_HOME = Path(self.tmp.name)
        self.ledger = Ledger(db_path=Path(self.tmp.name) / "ledger.db")
        self.addCleanup(self.ledger.close)
        self.add_record("example.com", PAGE)

    def add_record(self, domain, html, observed_at=None):
        now = observed_at or config.utcnow()
        extracted = assertions.extract_assertions(html)
        block = temporal.from_page(html, now)
        record = self.ledger.append_observation(
            domain, "surface:terms",
            {"surface_type": "terms", "status": 200,
             "content_digest": observation.raw_digest(html)},
            "web", fetch_method="https", http_status=200, observed_at=now)
        self.ledger.store_content(record["id"],
                                  observation.content_record(html, assertions=extracted))
        self.ledger.store_assertions(record["id"], domain, extracted, block)
        return record

    def export(self):
        out = Path(self.tmp.name) / "corpus"
        result = corpus.export_corpus(self.ledger, out)
        return out, result


class TestExport(CorpusTestCase):
    def test_export_writes_a_signed_manifest(self):
        out, result = self.export()
        manifest = json.loads((out / "manifest.json").read_text())
        self.assertEqual(manifest["counts"]["observations"], 1)
        self.assertTrue(manifest["chain_verifies_at_export"])
        self.assertTrue(manifest["chain_properties"]["fully_authenticated"])
        signature = json.loads((out / "manifest.sig.json").read_text())
        self.assertEqual(signature["artifact"], "corpus-manifest")
        self.assertTrue(signature["signature"])
        self.assertEqual(result["key_id"], signature["key_id"])

    def test_export_excludes_credentials_and_receipts(self):
        self.ledger.add_api_key("secret-key", "test")
        out, _ = self.export()
        blob = (out / "corpus.json").read_text()
        self.assertNotIn("secret-key", blob)
        payload = json.loads(blob)
        self.assertIn("api_keys", payload["excluded"])

    def test_digests_only_export_drops_bodies(self):
        out = Path(self.tmp.name) / "digest-only"
        corpus.export_corpus(self.ledger, out, include_content=False)
        bundled = json.loads((out / "corpus.json").read_text())
        bodies = [row["body"] for row in bundled["tables"]["content_objects"]]
        self.assertTrue(all(body is None for body in bodies))


class TestVerification(CorpusTestCase):
    def test_verify_with_external_key_proves_integrity(self):
        out, _ = self.export()
        result = corpus.verify_corpus(out, public_key_pem=self.ledger.keys.public_key_pem())
        self.assertTrue(result["ok"])
        self.assertEqual(result["mode"], "externally_anchored")
        self.assertEqual(result["chain"]["signatures_verified"], 1)
        self.assertTrue(result["establishes"])

    def test_verify_without_external_key_refuses_to_self_anchor(self):
        out, _ = self.export()
        result = corpus.verify_corpus(out)
        self.assertFalse(result["ok"])
        self.assertEqual(result["mode"], "unknown_issuer")
        self.assertIn("no external public key", " ".join(result["problems"]))

    def test_tampered_corpus_is_detected(self):
        out, _ = self.export()
        path = out / "corpus.json"
        payload = json.loads(path.read_text())
        payload["tables"]["observations"][0]["domain"] = "attacker.example"
        path.write_text(json.dumps(payload, sort_keys=True))
        result = corpus.verify_corpus(out, public_key_pem=self.ledger.keys.public_key_pem())
        self.assertFalse(result["ok"])
        self.assertTrue(any("digest mismatch" in p for p in result["problems"]))

    def test_truncated_corpus_is_detected(self):
        out, _ = self.export()
        path = out / "corpus.json"
        payload = json.loads(path.read_text())
        payload["tables"]["observations"] = []
        payload["tables"]["commercial_assertions"] = []
        path.write_text(json.dumps(payload, sort_keys=True))
        result = corpus.verify_corpus(out, public_key_pem=self.ledger.keys.public_key_pem())
        self.assertFalse(result["ok"])
        self.assertTrue(any("counts" in p for p in result["problems"]))

    def test_manifest_signature_from_another_key_fails(self):
        out, _ = self.export()
        other_dir = Path(self.tmp.name) / "otherkeys"
        other_dir.mkdir()
        other = Ledger(db_path=Path(self.tmp.name) / "other.db", keys_dir=other_dir)
        self.addCleanup(other.close)
        result = corpus.verify_corpus(out, public_key_pem=other.keys.public_key_pem())
        self.assertFalse(result["ok"])
        self.assertFalse(result["signature_valid"])

    def test_expected_head_mismatch_is_detected(self):
        out, _ = self.export()
        result = corpus.verify_corpus(out, public_key_pem=self.ledger.keys.public_key_pem(),
                                      expected_head="0" * 64)
        self.assertFalse(result["ok"])
        self.assertTrue(any("externally known head" in p for p in result["problems"]))


class TestRestore(CorpusTestCase):
    def test_restore_rebuilds_and_verifies_the_chain(self):
        out, _ = self.export()
        dest = Path(self.tmp.name) / "restored"
        result = corpus.restore_corpus(out, dest,
                                       public_key_pem=self.ledger.keys.public_key_pem())
        self.assertTrue(result["ok"])
        self.assertEqual(result["observations"], 1)
        self.assertGreaterEqual(result["assertions"], 2)
        restored = Ledger(db_path=dest / config.DB_NAME, keys_dir=dest / config.KEYS_DIR)
        self.addCleanup(restored.close)
        history = restored.history_at("example.com", config.utcnow())
        self.assertEqual(history["observation_count"], 1)
        self.assertTrue(history["assertions"])

    def test_restore_requires_an_empty_destination(self):
        out, _ = self.export()
        dest = Path(self.tmp.name) / "not-empty"
        dest.mkdir()
        (dest / "existing.txt").write_text("do not overwrite")
        with self.assertRaises(ValueError):
            corpus.restore_corpus(out, dest)


if __name__ == "__main__":
    unittest.main()
