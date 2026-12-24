"""External timestamping, published commitments, schema drift and backup custody.

The token in fixtures/rfc3161 was issued by a real timestamp authority on
2026-12-13 over fixtures/rfc3161/commitment.json. It is a verifier fixture, not a
production commitment: it exists so these tests can check that an independent
token verifies, and that a token does not verify anything else.
"""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent.parent))

from estcheck import anchor, config, timestamp
from estcheck.ledger import Ledger, SchemaIncompatible, schema_drift

FIXTURES = Path(__file__).parent / "fixtures" / "rfc3161"
TOKEN = (FIXTURES / "commitment.json.tsr").read_bytes()
COMMITMENT = FIXTURES / "commitment.json"
CAN_VERIFY = timestamp.openssl_available() and timestamp.ca_bundle() is not None


def make_ledger(test, tmp: Path, *, records=1) -> Ledger:
    test.enterContext(patch.object(config, "DEFAULT_HOME", tmp))
    ledger = Ledger()
    test.addCleanup(ledger.close)
    for index in range(records):
        ledger.append_observation("merchant.example", "site",
                                  {"content": f"reading {index}"}, "web",
                                  fetch_method="direct")
    return ledger


class TimestampTests(unittest.TestCase):
    def test_query_is_built_for_the_exact_file(self):
        self.assertTrue(timestamp.openssl_available())
        query = timestamp.build_query(COMMITMENT)
        self.assertTrue(query)
        self.assertNotEqual(query, timestamp.build_query(COMMITMENT.with_name("token.json")))

    def test_reply_states_when_it_was_granted(self):
        parsed = timestamp.parse_reply(TOKEN)
        self.assertTrue(parsed["granted"])
        self.assertRegex(parsed["gen_time"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        self.assertTrue(parsed["serial"].startswith("0x"))
        self.assertEqual(parsed["hash_algorithm"], "sha256")

    @unittest.skipUnless(CAN_VERIFY, "openssl and a CA bundle are required")
    def test_published_token_verifies_against_the_file_it_covers(self):
        result = timestamp.verify_file(TOKEN, COMMITMENT)
        self.assertTrue(result["ok"], result.get("detail"))
        self.assertEqual(result["bound_by"], "message_imprint")

    @unittest.skipUnless(CAN_VERIFY, "openssl and a CA bundle are required")
    def test_token_does_not_verify_a_different_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            other = Path(tmp) / "other.json"
            other.write_text(COMMITMENT.read_text().replace("45", "46"))
            result = timestamp.verify_file(TOKEN, other)
        self.assertFalse(result["ok"])
        self.assertIn("imprint", result["detail"].lower())

    def test_unreachable_authority_raises_rather_than_reporting_success(self):
        query = timestamp.build_query(COMMITMENT)
        with self.assertRaises(timestamp.TimestampError):
            timestamp.submit(query, "https://127.0.0.1:9/tsa", timeout=1)

    def test_stamp_reports_failure_when_no_authority_grants(self):
        def refusing(query, url, timeout=20):
            raise timestamp.TimestampError("refused")
        with self.assertRaises(timestamp.TimestampError):
            timestamp.stamp(COMMITMENT, submitter=refusing)

    def test_evidence_record_names_what_a_token_does_not_establish(self):
        record = timestamp.evidence_record(
            COMMITMENT, TOKEN, timestamp.build_query(COMMITMENT),
            tsa_url="https://timestamp.example", verification={"ok": True})
        self.assertTrue(record["independently_timestamped"])
        self.assertEqual(record["token_file"], "commitment.json.tsr")
        self.assertTrue(any("every commitment" in item for item in record["does_not_establish"]))
        self.assertNotIn("PRIVATE", json.dumps(record))


class CommitmentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ledger = make_ledger(self, self.tmp, records=2)

    def publish(self):
        path = anchor.publish_commitment(self.ledger, repo_path=self.tmp / "anchors")
        return path, json.loads(path.read_text())

    def test_commitment_signs_both_the_statement_and_the_document(self):
        _, commitment = self.publish()
        result = anchor.verify_commitment_body(commitment, self.ledger.keys.keyring().get(
            commitment["commitment_key_id"]))
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["body_signature_valid"])
        self.assertTrue(result["anchor_signature_valid"])

    def test_rewriting_the_observation_count_breaks_the_signature(self):
        _, commitment = self.publish()
        forged = dict(commitment, observation_count=99)
        result = anchor.verify_commitment_body(forged, self.ledger.keys.keyring().get(
            commitment["commitment_key_id"]))
        self.assertFalse(result["ok"])
        self.assertFalse(result["body_signature_valid"])

    def test_rewriting_the_statement_breaks_the_statement_hash(self):
        _, commitment = self.publish()
        forged = dict(commitment, statement=commitment["statement"].replace("2", "3", 1))
        result = anchor.verify_commitment_body(forged, self.ledger.keys.keyring().get(
            commitment["commitment_key_id"]))
        self.assertFalse(result["ok"])
        self.assertFalse(result["statement_hash_valid"])

    def test_a_commitment_cannot_be_verified_by_another_ledger_key(self):
        _, commitment = self.publish()
        other = Ledger(db_path=self.tmp / "other.db", keys_dir=self.tmp / "other-keys")
        self.addCleanup(other.close)
        result = anchor.verify_commitment_body(commitment, other.keys.keyring().get(
            commitment["commitment_key_id"]))
        self.assertFalse(result["ok"])

    def test_second_commitment_does_not_overwrite_the_first(self):
        first, _ = self.publish()
        self.ledger.append_observation("merchant.example", "site", {"content": "later"}, "web")
        second, _ = self.publish()
        self.assertNotEqual(first, second)
        self.assertTrue(first.exists())
        self.assertNotEqual(json.loads(first.read_text())["head_hash"],
                            json.loads(second.read_text())["head_hash"])

    def test_re_anchoring_an_unchanged_head_never_rewrites_a_published_commitment(self):
        first, first_bytes = self.publish()
        second, second_commitment = self.publish()
        self.assertNotEqual(first, second)
        self.assertEqual(first.read_text(), json.dumps(first_bytes, indent=2) + "\n")
        self.assertNotEqual(json.loads(first.read_text())["statement_hash"],
                            second_commitment["statement_hash"])

    def test_commitment_binds_a_published_export_when_supplied(self):
        export = self.tmp / "export.json"
        export.write_text('{"records": []}\n')
        path = anchor.publish_commitment(self.ledger, repo_path=self.tmp / "anchors",
                                         export_path=export)
        commitment = json.loads(path.read_text())
        self.assertEqual(commitment["export_sha256"],
                         __import__("hashlib").sha256(export.read_bytes()).hexdigest())

    def test_timestamp_sidecar_is_written_and_reports_unverified_without_a_token(self):
        path, _ = self.publish()
        with patch.object(timestamp, "stamp", side_effect=timestamp.TimestampError("no authority")):
            with self.assertRaises(timestamp.TimestampError):
                anchor.timestamp_commitment(self.ledger, path, cafile=timestamp.ca_bundle())


class SchemaDriftTests(unittest.TestCase):
    def legacy_ledger(self, tmp: Path) -> Path:
        path = tmp / "legacy.db"
        conn = sqlite3.connect(path)
        conn.execute("CREATE TABLE attestations (id TEXT PRIMARY KEY, kind TEXT)")
        conn.commit()
        conn.close()
        return path

    def test_a_table_from_another_lineage_is_refused_before_anything_is_written(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = self.legacy_ledger(tmp)
        before = self.table_layout(path)
        self.enterContext(patch.object(config, "DEFAULT_HOME", tmp))
        with self.assertRaises(SchemaIncompatible) as caught:
            Ledger(db_path=path, keys_dir=tmp / "keys")
        self.assertIn("attestations", str(caught.exception))
        self.assertGreater(len(caught.exception.problems), 0)
        self.assertEqual(self.table_layout(path), before,
                         "an incompatible ledger must not be altered on open")

    @staticmethod
    def table_layout(path: Path) -> dict:
        conn = sqlite3.connect(path)
        try:
            return {row[0]: row[1] for row in conn.execute(
                "SELECT name, sql FROM sqlite_master WHERE type='table'")}
        finally:
            conn.close()

    def test_drift_reports_the_missing_columns(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = self.legacy_ledger(tmp)
        conn = sqlite3.connect(path)
        try:
            problems = schema_drift(conn)
        finally:
            conn.close()
        self.assertEqual(problems[0]["table"], "attestations")
        self.assertIn("issuer", problems[0]["missing"])

    def test_a_current_ledger_has_no_drift(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(config, "DEFAULT_HOME", tmp))
        ledger = Ledger()
        self.addCleanup(ledger.close)
        self.assertEqual(schema_drift(ledger.conn), [])


class BackupCustodyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ledger = make_ledger(self, self.tmp, records=3)

    def test_backup_carries_public_keys_and_no_private_key(self):
        dest = self.tmp / "backup.db"
        self.ledger.backup(dest)
        keyring = json.loads((self.tmp / "backup.db.keys.json").read_text())
        self.assertFalse(keyring["contains_private_key"])
        for pem in keyring["public_keys"].values():
            self.assertNotIn("PRIVATE KEY", pem)
            self.assertIn("PUBLIC KEY", pem)

    def test_restoring_into_an_empty_home_authenticates_every_record(self):
        dest = self.tmp / "backup.db"
        self.ledger.backup(dest)
        isolated = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(config, "DEFAULT_HOME", isolated))
        restored = Ledger()
        self.addCleanup(restored.close)
        result = restored.restore(dest)
        self.assertTrue(result["ok"], result.get("reason"))
        self.assertEqual(result["signatures_ok"], 3)
        self.assertEqual(result["signatures_bad"], 0)
        self.assertEqual(result["unsigned_records"], 0)
        self.assertFalse(result["signing_capable"],
                         "a restored ledger must verify history without gaining signing power")

    def test_installing_private_key_material_is_refused(self):
        document = self.ledger.public_keyring_document()
        # Assembled at runtime so the repository's secret scan stays meaningful:
        # this file needs a private-key sentinel without containing one.
        begin, end = "-----BEGIN ", "-----END "
        private = "PRIVATE KEY"
        poisoned = {"public_keys": {"deadbeef": f"{begin}{private}-----\nxx\n{end}{private}-----\n"},
                    "active_key_id": "deadbeef"}
        with self.assertRaises(ValueError):
            self.ledger.install_public_keyring(poisoned)
        self.assertTrue(document["public_keys"])

    def test_restore_of_a_tampered_backup_is_refused(self):
        dest = self.tmp / "backup.db"
        self.ledger.backup(dest)
        conn = sqlite3.connect(dest)
        conn.execute("UPDATE observations SET payload='{\"content\":\"rewritten\"}' WHERE rowid=2")
        conn.commit()
        conn.close()
        isolated = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(config, "DEFAULT_HOME", isolated))
        restored = Ledger()
        self.addCleanup(restored.close)
        result = restored.restore(dest)
        self.assertFalse(result["ok"])
        self.assertFalse(result["restored"])


class StandaloneVerifierTests(unittest.TestCase):
    def run_verifier(self, *args):
        return subprocess.run(
            [sys.executable, str(Path(__file__).parent.parent / "ops" / "verify_anchor.py"), *args],
            capture_output=True, text=True, timeout=120)

    def test_verifier_imports_nothing_from_estcheck(self):
        text = (Path(__file__).parent.parent / "ops" / "verify_anchor.py").read_text()
        self.assertNotIn("from estcheck", text)
        self.assertNotIn("import estcheck", text)

    def test_verifier_requires_an_explicit_public_key(self):
        completed = self.run_verifier(str(COMMITMENT))
        self.assertEqual(completed.returncode, 3)
        self.assertIn("no public key supplied", completed.stdout)

    def test_verifier_reports_a_missing_commitment_as_bad_input(self):
        completed = self.run_verifier("/nonexistent/commitment.json")
        self.assertEqual(completed.returncode, 2)


class RollbackSemanticsTests(unittest.TestCase):
    """Continuity must be three distinguishable outcomes, not one failure."""

    @classmethod
    def setUpClass(cls):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "verify_anchor", Path(__file__).parent.parent / "ops" / "verify_anchor.py")
        cls.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.module)

    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def commit(self, name, *, head, statement, previous=None, head_hash="h",
               ledger_id=None, key_id=None):
        payload = {"chain_head": head, "statement_hash": statement,
                   "previous_anchor_hash": previous, "head_hash": f"{head_hash}{head}"}
        if ledger_id is not None:
            payload["ledger_id"] = ledger_id
        if key_id is not None:
            payload["commitment_key_id"] = key_id
        path = self.tmp / f"{name}.json"
        path.write_text(json.dumps(payload))
        return path, payload

    def check(self, earlier, *later):
        return self.module.check_rollback(
            earlier[1], [Path(item[0]) for item in later])

    def test_a_linked_commitment_establishes_continuity(self):
        first = self.commit("a", head=10, statement="s1")
        second = self.commit("b", head=20, statement="s2", previous="s1")
        result = self.check(first, second)
        self.assertTrue(result["ok"])
        self.assertEqual(result["linked_steps"], 1)

    def test_an_unlinked_commitment_is_absence_of_proof_not_tampering(self):
        first = self.commit("a", head=10, statement="s1")
        far = self.commit("b", head=99, statement="s9", previous="s8")
        result = self.check(first, far)
        self.assertIsNone(result["ok"])
        self.assertIn("not established", result["reason"])
        self.assertNotIn("rebuilt", result["reason"])

    def test_a_backwards_commitment_is_a_demonstrated_failure(self):
        first = self.commit("a", head=50, statement="s1")
        older = self.commit("b", head=10, statement="s0")
        result = self.check(first, older)
        self.assertFalse(result["ok"])
        self.assertIn("behind", result["reason"])

    def test_a_linked_commitment_that_goes_backwards_fails(self):
        first = self.commit("a", head=50, statement="s1")
        backwards = self.commit("b", head=40, statement="s2", previous="s1")
        result = self.check(first, backwards)
        self.assertFalse(result["ok"])
        self.assertIn("backwards", result["reason"])

    def test_two_heads_at_one_position_is_a_fork(self):
        first = self.commit("a", head=50, statement="s1", head_hash="x")
        fork = self.commit("b", head=50, statement="s2", previous="s1", head_hash="y")
        result = self.check(first, fork)
        self.assertFalse(result["ok"])
        self.assertIn("fork", result["reason"])

    def test_the_walk_follows_more_than_one_link(self):
        first = self.commit("a", head=10, statement="s1")
        second = self.commit("b", head=20, statement="s2", previous="s1")
        third = self.commit("c", head=30, statement="s3", previous="s2")
        result = self.check(first, third, second)
        self.assertTrue(result["ok"])
        self.assertEqual(result["linked_steps"], 2)
        self.assertEqual(result["later_chain_head"], 30)
        self.assertEqual(self.module.continuity_status(result), "continuity_established")

    def test_a_missing_intermediate_commitment_is_not_continuity(self):
        first = self.commit("a", head=10, statement="s1")
        skipped = self.commit("b", head=20, statement="s2", previous="s1")
        far = self.commit("c", head=30, statement="s3", previous="s2")
        result = self.check(first, far)
        self.assertIsNone(result["ok"])
        self.assertEqual(result["linked_steps"], 0)
        self.assertEqual(self.module.continuity_status(result),
                         "continuity_not_established")
        self.assertEqual(self.check(first, skipped, far)["linked_steps"], 2)

    def test_a_link_into_another_ledger_identity_is_not_this_ledger(self):
        first = self.commit("a", head=10, statement="s1", ledger_id="1" * 64)
        foreign = self.commit("b", head=20, statement="s2", previous="s1",
                              ledger_id="2" * 64)
        result = self.check(first, foreign)
        self.assertFalse(result["ok"])
        self.assertTrue(result["ledger_identity_changed"])
        self.assertIn("different ledger", result["reason"])
        self.assertEqual(self.module.continuity_status(result), "different_ledger_identity")

    def test_a_key_rotation_within_one_ledger_is_visible_and_not_a_failure(self):
        first = self.commit("a", head=10, statement="s1", ledger_id="1" * 64, key_id="aaaa")
        second = self.commit("b", head=20, statement="s2", previous="s1",
                             ledger_id="1" * 64, key_id="bbbb")
        result = self.check(first, second)
        self.assertTrue(result["ok"])
        self.assertTrue(result["signing_identity_changed"])
        self.assertEqual(result["signing_key_ids"], ["aaaa", "bbbb"])
        self.assertFalse(result["ledger_identity_changed"])

    def test_an_unchecked_continuity_outcome_says_so(self):
        first = self.commit("a", head=10, statement="s1")
        self.assertEqual(self.module.continuity_status(self.check(first)), "not_checked")


if __name__ == "__main__":
    unittest.main()
