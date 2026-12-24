import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "packaging"))

import verify_standalone as V  # noqa: E402
from estcheck import anchor, config, observation  # noqa: E402
from estcheck.ledger import Ledger  # noqa: E402

sys.path.insert(0, str(ROOT / "ops"))
import build_evidence_pack as builder  # noqa: E402

PAGE = ("<html><body><p>Refunds within 30 days of purchase for unused cards.</p>"
        "<p>Starter plan is $19 per month, billed monthly.</p>"
        "<p>This website is operated by Example Commerce LLC.</p></body></html>")
SAMPLE_PACK = ROOT / "offers" / "samples" / "estcheck-pack"


class VerifierTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "home"
        self.home.mkdir()
        self._previous_home = os.environ.get("ESTCHECK_HOME")
        self._previous_default = config.DEFAULT_HOME
        os.environ["ESTCHECK_HOME"] = str(self.home)
        config.DEFAULT_HOME = self.home
        self.addCleanup(self._restore)

    def _restore(self):
        config.DEFAULT_HOME = self._previous_default
        if self._previous_home is None:
            os.environ.pop("ESTCHECK_HOME", None)
        else:
            os.environ["ESTCHECK_HOME"] = self._previous_home

    def seed(self, domain="example.com"):
        ledger = Ledger(db_path=self.home / "ledger.db")
        now = config.utcnow()
        record = ledger.append_observation(
            domain, "surface:terms",
            {"surface_type": "terms", "url": f"https://{domain}/terms", "status": 200,
             "content_digest": observation.raw_digest(PAGE), "excerpt": PAGE,
             "assertion_count": 0,
             "proposition_count": 3,
             "proposition_summary": {"price": 1, "refund_window": 1}},
            evidence_quality="web", fetch_method="https", http_status=200,
            observed_at=now)
        ledger.store_content(record["id"], observation.content_record(PAGE, assertions=[]))
        from estcheck import propositions as propositions_mod
        extracted = propositions_mod.extract(PAGE, domain=domain, surface_type="terms",
                                            retrieved_at=now)
        ledger.store_propositions(record["id"], domain, extracted) \
            if hasattr(ledger, "store_propositions") else None
        ledger.add_anchor(ledger.chain_head(), ledger.last_record()["record_hash"], [])
        row = ledger.conn.execute(
            "SELECT * FROM anchors ORDER BY chain_head DESC LIMIT 1").fetchone()
        commitment = anchor.build_commitment(ledger, dict(row))
        ledger.close()
        return commitment

    def build_pack(self, directory, *, commit=True, stamp=False):
        commitment = self.seed()
        commitments = Path(self.tmp.name) / "commitments"
        commitments.mkdir(exist_ok=True)
        name = (f"{config.utcnow()[:10]}-{commitment['head_hash'][:12]}-"
                f"{commitment['statement_hash'][:8]}.json")
        (commitments / name).write_text(json.dumps(commitment, indent=1))
        ledger = Ledger(db_path=self.home / "ledger.db")
        try:
            builder.build(ledger, Path(directory), fragment_limit=240,
                          profile_names=["digital_service_procurement"],
                          tsa_url="https://timestamp.sectigo.com" if stamp else None,
                          title="Test pack", commitment_dir=commitments)
        finally:
            ledger.close()
        return Path(directory)

    def copy_of_sample(self) -> Path:
        target = Path(self.tmp.name) / "copy"
        shutil.copytree(SAMPLE_PACK, target)
        return target

    def required_failures(self, report):
        return {c["check"] for c in report.checks
                if not c["ok"] and c["weight"] == "required"}


class Ed25519TestCase(unittest.TestCase):
    def test_agrees_with_the_reference_implementation(self):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        for length in (0, 1, 32, 97):
            key = Ed25519PrivateKey.generate()
            message = os.urandom(length)
            signature = key.sign(message)
            pem = key.public_key().public_bytes(
                serialization.Encoding.PEM,
                serialization.PublicFormat.SubjectPublicKeyInfo)
            raw = V.raw_public_key(pem.decode())
            self.assertTrue(V.ed25519_verify(raw, signature, message))
            self.assertFalse(V.ed25519_verify(raw, signature, message + b"!"))
            other = V.raw_public_key(Ed25519PrivateKey.generate().public_key().public_bytes(
                serialization.Encoding.PEM,
                serialization.PublicFormat.SubjectPublicKeyInfo).decode())
            self.assertFalse(V.ed25519_verify(other, signature, message))

    def test_rejects_a_malformed_signature(self):
        key = V.raw_public_key(
            "-----BEGIN PUBLIC KEY-----\nMCowBQYDK2VwAyEAQSupWk+Qat0RnU8U9aOsyu8Nqm6M8Z7BKUNQrw7TtJo=\n"
            "-----END PUBLIC KEY-----\n")
        self.assertFalse(V.ed25519_verify(key, b"\x00" * 63, b"message"))
        self.assertFalse(V.ed25519_verify(b"\x00" * 31, b"\x00" * 64, b"message"))

    def test_private_key_material_is_refused(self):
        marker = "-----BEGIN " + "PRIVATE KEY-----"
        with self.assertRaises(ValueError):
            V.raw_public_key(f"{marker}\nAAAA\n-----END " + "PRIVATE KEY-----\n")


class PublishedSampleTestCase(unittest.TestCase):
    """The pack shipped in this repository must verify with no network and no repo."""

    def test_the_published_sample_verifies(self):
        self.assertTrue(SAMPLE_PACK.is_dir(), f"missing sample pack at {SAMPLE_PACK}")
        report = V.verify(SAMPLE_PACK)
        self.assertTrue(report.ok, f"failed: {report.as_dict()['failed']}")

    def test_the_published_sample_verifies_outside_the_repository(self):
        target = Path(tempfile.mkdtemp()) / "elsewhere"
        shutil.copytree(SAMPLE_PACK, target)
        self.addCleanup(shutil.rmtree, target.parent, True)
        completed = subprocess.run([sys.executable, str(target / "verify.py"), "--json", str(target)],
                                   cwd=tempfile.gettempdir(), capture_output=True, text=True,
                                   timeout=180)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertTrue(json.loads(completed.stdout)["ok"])

    def test_the_sample_discloses_no_retained_body(self):
        evidence = json.loads((SAMPLE_PACK / "evidence.json").read_text())
        self.assertFalse(evidence["disclosure"]["retained_bodies_included"])
        for prop in evidence["propositions"]:
            for ref in prop.get("evidence_refs") or []:
                self.assertLessEqual(len(ref.get("span") or ""), 240)


class AdversarialTestCase(VerifierTestCase):
    def test_a_fresh_pack_verifies_except_for_time_when_unstamped(self):
        pack = self.build_pack(Path(self.tmp.name) / "pack")
        report = V.verify(pack)
        self.assertEqual(self.required_failures(report),
                         {"manifest carries an external timestamp"},
                         report.as_dict())

    def test_modified_dataset_is_detected(self):
        pack = self.copy_of_sample()
        evidence = json.loads((pack / "evidence.json").read_text())
        evidence["propositions"][0]["object"] = {"amount": 1.0, "currency": "USD"}
        (pack / "evidence.json").write_text(json.dumps(evidence))
        report = V.verify(pack)
        self.assertIn("file intact: evidence.json", self.required_failures(report))

    def test_removed_file_is_detected(self):
        pack = self.copy_of_sample()
        (pack / "brief.md").unlink()
        report = V.verify(pack)
        self.assertIn("file present: brief.md", self.required_failures(report))

    def test_added_file_is_detected(self):
        pack = self.copy_of_sample()
        (pack / "extra-claims.json").write_text('{"bonus": true}')
        report = V.verify(pack)
        self.assertIn("no unlisted files", self.required_failures(report))

    def test_a_dropped_record_is_detected(self):
        pack = self.copy_of_sample()
        evidence = json.loads((pack / "evidence.json").read_text())
        evidence["propositions"] = evidence["propositions"][:-1]
        (pack / "evidence.json").write_text(json.dumps(evidence))
        manifest = json.loads((pack / "manifest.json").read_text())
        for entry in manifest["files"]:
            if entry["path"] == "evidence.json":
                entry["sha256"] = V.sha256_file(pack / "evidence.json")
                entry["size"] = (pack / "evidence.json").stat().st_size
        (pack / "manifest.json").write_text(json.dumps(manifest))
        report = V.verify(pack)
        self.assertIn("proposition count matches the dataset",
                      self.required_failures(report))

    def test_an_inflated_claim_is_detected(self):
        pack = self.copy_of_sample()
        manifest = json.loads((pack / "manifest.json").read_text())
        manifest["claims"]["propositions"] = manifest["claims"]["propositions"] + 40
        (pack / "manifest.json").write_text(json.dumps(manifest))
        report = V.verify(pack)
        self.assertIn("proposition count matches the dataset",
                      self.required_failures(report))

    def test_a_retargeted_head_is_detected(self):
        pack = self.copy_of_sample()
        manifest = json.loads((pack / "manifest.json").read_text())
        manifest["ledger"]["head_hash"] = "ab" * 32
        (pack / "manifest.json").write_text(json.dumps(manifest))
        report = V.verify(pack)
        self.assertIn("manifest head is the committed head",
                      self.required_failures(report))

    def test_a_tampered_commitment_signature_is_detected(self):
        pack = self.copy_of_sample()
        manifest = json.loads((pack / "manifest.json").read_text())
        path = pack / manifest["trust"]["commitments"][0]["path"]
        commitment = json.loads(path.read_text())
        commitment["commitment_signature"] = commitment["commitment_signature"][:-2] + "00"
        path.write_text(json.dumps(commitment))
        report = V.verify(pack)
        self.assertIn("commitment body signature verifies", self.required_failures(report))
        self.assertIn(f"file intact: {manifest['trust']['commitments'][0]['path']}",
                      self.required_failures(report))

    def test_a_tampered_head_inside_the_commitment_is_detected(self):
        pack = self.copy_of_sample()
        manifest = json.loads((pack / "manifest.json").read_text())
        path = pack / manifest["trust"]["commitments"][0]["path"]
        commitment = json.loads(path.read_text())
        commitment["chain_head"] = commitment["chain_head"] + 1
        path.write_text(json.dumps(commitment))
        report = V.verify(pack)
        self.assertIn("commitment body signature verifies", self.required_failures(report))

    def test_a_head_edited_with_the_digests_recomputed_still_fails_on_the_signature(self):
        """An attacker who also rewrites manifest.json must not pass on the checksums.

        Every other pack test tampers and leaves the manifest stale, so file
        integrity fails and the signature check is never load-bearing. Recomputing
        the digests removes that layer and leaves only cryptography.
        """
        pack = self.copy_of_sample()
        manifest = json.loads((pack / "manifest.json").read_text())
        entry = manifest["trust"]["commitments"][0]
        path = pack / entry["path"]
        commitment = json.loads(path.read_text())
        commitment["chain_head"] = commitment["chain_head"] + 1
        path.write_text(json.dumps(commitment))
        for item in manifest["files"]:
            target = pack / item["path"]
            data = target.read_bytes()
            item["sha256"] = hashlib.sha256(data).hexdigest()
            item["size"] = len(data)
        (pack / "manifest.json").write_text(json.dumps(manifest))
        report = V.verify(pack)
        failures = self.required_failures(report)
        self.assertNotIn(f"file intact: {entry['path']}", failures,
                         "the checksum layer must be satisfied for this test to mean anything")
        self.assertIn("commitment body signature verifies", failures)
        self.assertFalse(report.ok)

    def test_a_substituted_public_key_is_reported_rather_than_hidden(self):
        pack = self.copy_of_sample()
        manifest = json.loads((pack / "manifest.json").read_text())
        expected_key_id = manifest["trust"]["commitments"][0]["key_id"]
        keys = json.loads((pack / "trust" / "public_keys.json").read_text())
        keys["public_keys"] = {"deadbeefdeadbeef": (
            "-----BEGIN PUBLIC KEY-----\nMCowBQYDK2VwAyEAQSupWk+Qat0RnU8U9aOsyu8Nqm6M8Z7BKUNQrw7TtJo=\n"
            "-----END PUBLIC KEY-----\n")}
        (pack / "trust" / "public_keys.json").write_text(json.dumps(keys))
        report = V.verify(pack)
        failures = self.required_failures(report)
        self.assertIn("commitment names a published key", failures)
        detail = [c["detail"] for c in report.checks
                  if c["check"] == "commitment names a published key"][0]
        self.assertIn(expected_key_id, detail,
                      "the verifier must name the key it expected, so a buyer can compare")

    def test_an_oversized_fragment_is_detected(self):
        pack = self.copy_of_sample()
        evidence = json.loads((pack / "evidence.json").read_text())
        evidence["propositions"][0]["evidence_refs"] = [
            {"surface_type": "terms", "span": "x" * 900}]
        (pack / "evidence.json").write_text(json.dumps(evidence))
        report = V.verify(pack)
        self.assertIn("fragments within the declared limit", self.required_failures(report))

    def test_a_retained_body_in_the_pack_is_detected(self):
        pack = self.copy_of_sample()
        (pack / "trust" / "leak.json").write_text(json.dumps({"body": PAGE}))
        report = V.verify(pack)
        failures = self.required_failures(report)
        self.assertIn("no retained document body included", failures)
        self.assertIn("no unlisted files", failures)

    def test_a_broken_timestamp_token_is_detected(self):
        pack = self.copy_of_sample()
        token = pack / "manifest.json.tsr"
        if not token.exists():
            self.skipTest("sample pack carries no manifest token")
        data = bytearray(token.read_bytes())
        data[len(data) // 2] ^= 0xFF
        token.write_bytes(bytes(data))
        report = V.verify(pack)
        self.assertIn("manifest carries an external timestamp",
                      self.required_failures(report))

    def test_a_pack_without_a_commitment_is_not_built(self):
        self.seed()
        ledger = Ledger(db_path=self.home / "ledger.db")
        try:
            with self.assertRaises(SystemExit):
                builder.build(ledger, Path(self.tmp.name) / "nocommit", fragment_limit=240,
                              profile_names=["digital_service_procurement"], tsa_url=None,
                              title="x", commitment_dir=Path(self.tmp.name) / "empty")
        finally:
            ledger.close()

    def test_the_retained_body_never_reaches_a_pack_file(self):
        """A bounded fragment is allowed; raw markup and whole documents are not."""
        pack = self.build_pack(Path(self.tmp.name) / "pack-bodies")
        for path in pack.rglob("*"):
            if not path.is_file() or path.suffix not in (".json", ".md", ".csv"):
                continue
            text = path.read_text(errors="ignore")
            self.assertNotIn("<html>", text, f"markup leaked into {path.name}")
            self.assertNotIn("</p>", text, f"markup leaked into {path.name}")

    def test_the_pack_publishes_how_much_source_text_it_reconstructs(self):
        """Quoting the sentence behind each claim can approach a very short document."""
        pack = self.build_pack(Path(self.tmp.name) / "pack-ratio")
        evidence = json.loads((pack / "evidence.json").read_text())
        manifest = json.loads((pack / "manifest.json").read_text())
        measurement = evidence["disclosure"]["measurement"]
        self.assertGreater(measurement["max_reconstruction_ratio"], 0.0)
        self.assertEqual(manifest["disclosure"]["max_reconstruction_ratio"],
                         measurement["max_reconstruction_ratio"])
        self.assertTrue(V.verify(pack).ok or "manifest carries an external timestamp"
                        in {c["check"] for c in V.verify(pack).checks if not c["ok"]})

    def test_understating_the_disclosure_is_detected(self):
        pack = self.copy_of_sample()
        manifest = json.loads((pack / "manifest.json").read_text())
        actual = manifest["disclosure"]["max_reconstruction_ratio"]
        manifest["disclosure"]["max_reconstruction_ratio"] = round(actual / 10, 3)
        (pack / "manifest.json").write_text(json.dumps(manifest))
        report = V.verify(pack)
        self.assertIn("declared disclosure is not understated",
                      self.required_failures(report))

    def test_fragments_are_bounded_even_when_the_page_is_long(self):
        pack = self.build_pack(Path(self.tmp.name) / "pack-bounded")
        evidence = json.loads((pack / "evidence.json").read_text())
        for prop in evidence["propositions"]:
            for ref in prop.get("evidence_refs") or []:
                self.assertLessEqual(len(ref["span"]), 240)


if __name__ == "__main__":
    unittest.main()
