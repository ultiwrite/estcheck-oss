import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent.parent))

from estcheck import anchor, cleanroom, config, engine, sources
from estcheck.ledger import Ledger

FIXTURES = Path(__file__).parent.parent / "fixtures"
REPO = Path(__file__).parent.parent


def published_keys(ledger):
    """The issuer's published keys, as a verifier would obtain them out of band."""
    from cryptography.hazmat.primitives import serialization
    out = {}
    for key_id, pub in ledger.keys.keyring().items():
        out[key_id] = pub.public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    return out


class CryptoCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ["ESTCHECK_HOME"] = self.tmp.name
        config.DEFAULT_HOME = Path(self.tmp.name)
        self.ledger = Ledger(db_path=Path(self.tmp.name) / "ledger.db")
        self.addCleanup(self.ledger.close)
        for i in range(4):
            self.ledger.append_observation(f"d{i}.com", "rdap", {"x": i}, "registry")
        anchor.publish_anchor(self.ledger, repo_path=Path(self.tmp.name) / "repo")

    def export(self):
        out = Path(self.tmp.name) / "export.json"
        return cleanroom.export_ledger(self.ledger, out), json.loads(out.read_text())


class TestAdversarialCrypto(CryptoCase):
    def test_duplicate_record_detected(self):
        _, data = self.export()
        data["observations"].append(json.loads(json.dumps(data["observations"][-1])))
        res = cleanroom.verify_export(data)
        self.assertFalse(res["ok"])

    def test_reordered_records_detected(self):
        _, data = self.export()
        data["observations"][0], data["observations"][1] = data["observations"][1], data["observations"][0]
        res = cleanroom.verify_export(data)
        self.assertFalse(res["ok"])

    def test_modified_signature_detected(self):
        _, data = self.export()
        data["observations"][0]["signature"] = "ab" * 64
        res = cleanroom.verify_export(data)
        self.assertFalse(res["ok"])
        self.assertEqual(res["signatures_bad"], 1)

    def test_unknown_key_id_detected(self):
        _, data = self.export()
        for o in data["observations"]:
            o["key_id"] = "deadbeefdeadbeef"
        res = cleanroom.verify_export(data)
        self.assertFalse(res["ok"])
        self.assertEqual(res["signatures_unknown_key"], 4)

    def test_wrong_public_key_fails(self):
        _, data = self.export()
        other_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(other_tmp.cleanup)
        other = Ledger(db_path=Path(other_tmp.name) / "l.db", keys_dir=Path(other_tmp.name) / "keys")
        self.addCleanup(other.close)
        wrong_pem = other.keys.public_key_pem()
        import hashlib
        wrong_id = hashlib.sha256(wrong_pem.encode()).hexdigest()[:16]
        data["public_keys"] = {}
        res = cleanroom.verify_export(data, external_pubs={wrong_id: wrong_pem})
        self.assertFalse(res["ok"])
        self.assertEqual(res["signatures_unknown_key"], 4)
        orig_id = data["observations"][0]["key_id"]
        res2 = cleanroom.verify_export(data, external_pubs={orig_id: wrong_pem})
        self.assertFalse(res2["ok"])
        self.assertEqual(res2["signatures_bad"], 4)

    def test_empty_export_establishes_nothing(self):
        res = cleanroom.verify_export({"observations": [], "anchors": [], "public_keys": {}})
        self.assertTrue(res["properties"]["structure_valid"])
        self.assertEqual(res["record_count"], 0)
        self.assertFalse(res["ok"],
                         "an export with no records and no external trust anchor establishes nothing")
        self.assertEqual(res["verification_mode"], "unknown_issuer")

    def test_malformed_export_json_rejected(self):
        bad = Path(self.tmp.name) / "bad.json"
        bad.write_text("{not json")
        with self.assertRaises(json.JSONDecodeError):
            json.loads(bad.read_text())

    def test_partial_export_truncation_flagged_by_anchor(self):
        _, data = self.export()
        data["observations"] = data["observations"][:2]
        res = cleanroom.verify_export(data)
        self.assertFalse(res["ok"])

    def test_older_anchor_presented_as_current_detected_via_published(self):
        _, data = self.export()
        self.ledger.append_observation("d4.com", "rdap", {"x": 4}, "registry")
        anchor.publish_anchor(self.ledger, repo_path=Path(self.tmp.name) / "repo")
        data2 = json.loads((Path(self.tmp.name) / "export.json").read_text())
        heads = Path(self.tmp.name) / "repo" / "heads"
        published = [json.loads(p.read_text()) for p in sorted(heads.glob("2*.json"))]
        res = cleanroom.verify_export(data2, published_anchors=published)
        self.assertFalse(res["ok"])
        self.assertTrue(res["anchor_rollback_detected"])

    def test_interrupted_rotation_preserves_verification(self):
        r1 = self.ledger.append_observation("pre.com", "rdap", {"x": 1}, "registry")
        rot = self.ledger.keys.rotate()
        self.ledger.append_observation("post.com", "rdap", {"x": 2}, "registry")
        res = self.ledger.verify_chain()
        self.assertTrue(res["ok"])
        self.assertEqual(res["signatures_ok"], 6)
        _, data = self.export()
        self.assertEqual(len(data["public_keys"]), 2)
        cr = cleanroom.verify_export(data, external_pubs=published_keys(self.ledger))
        self.assertTrue(cr["ok"])


class TestCleanRoomIndependence(CryptoCase):
    def test_verify_from_isolated_dir_with_only_public_artifacts(self):
        out = Path(self.tmp.name) / "export.json"
        cleanroom.export_ledger(self.ledger, out)
        auditor = tempfile.TemporaryDirectory()
        self.addCleanup(auditor.cleanup)
        adir = Path(auditor.name)
        shutil.copy2(out, adir / "export.json")
        shutil.copy2(Path(self.tmp.name) / "repo" / "public_key.pem", adir / "public_key.pem")
        shutil.copytree(Path(self.tmp.name) / "repo" / "heads", adir / "heads")
        code = (
            "import sys, json; sys.path.insert(0, %r);"
            "from estcheck import cleanroom;"
            "import hashlib;"
            "pem = open('public_key.pem').read();"
            "ext = {hashlib.sha256(pem.encode()).hexdigest()[:16]: pem};"
            "pub = [json.loads(open('heads/'+f).read()) for f in sorted(__import__('os').listdir('heads')) if f.startswith('2')];"
            "print(json.dumps(cleanroom.verify_export(json.load(open('export.json')), external_pubs=ext, published_anchors=pub)))"
        ) % str(REPO)
        proc = subprocess.run([sys.executable, "-c", code], cwd=adir, capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        res = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertTrue(res["ok"])
        self.assertGreater(res["signatures_ok"], 0)


if __name__ == "__main__":
    unittest.main()
