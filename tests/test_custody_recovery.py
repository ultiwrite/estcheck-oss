"""Custody, key authority and the recovery acceptance matrix.

A backup file existing is not recoverability. These tests exist to make the
difference mechanical: they damage, omit, encrypt, stale, duplicate and race the
things a backup is made of, and assert that each failure is reported rather than
restored.

The HTTPS backend is exercised against a loopback server in this process. That is
a controlled remote-storage test, not off-box persistence: nothing here proves
that an authorised object store exists.
"""
import hashlib
import json
import shutil
import sqlite3
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from estcheck import config, custody
from estcheck.ledger import Ledger

BACKUP_KEY = "0" * 63 + "1"


def make_ledger(test, home: Path, *, records=3, key_id="merchant.example") -> Ledger:
    test.enterContext(patch.object(config, "DEFAULT_HOME", home))
    ledger = Ledger()
    test.addCleanup(ledger.close)
    for index in range(records):
        ledger.append_observation(key_id, "site", {"content": f"reading {index}"},
                                  "web", fetch_method="direct")
    return ledger


def tamper(path: Path, writer):
    data = json.loads(path.read_text())
    writer(data)
    path.write_text(json.dumps(data, indent=1))


class CustodyCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ledger = make_ledger(self, self.tmp / "home")
        self.backend = custody.LocalDirectoryBackend(self.tmp / "volume")
        self.pem = self.ledger.keys.public_key_pem()

    def write(self, **kwargs):
        return custody.write_set(self.ledger, self.backend, **kwargs)

    def set_path(self, result, name):
        return self.tmp / "volume" / "sets" / result["set_id"] / name


class CompleteSetTests(CustodyCase):
    def test_complete_set_writes_verifies_and_restores_every_record(self):
        result = self.write()
        verification = custody.verify_set(self.backend, result["set_id"], public_key_pem=self.pem)
        self.assertTrue(verification["ok"], verification)
        self.assertEqual(verification["chain_head"], 3)
        restored = custody.restore_set(self.backend, result["set_id"], self.tmp / "restored",
                                       public_key_pem=self.pem)
        self.assertTrue(restored["ok"], restored.get("reason"))
        self.assertEqual(restored["signatures_ok"], 3)
        self.assertEqual(restored["signatures_bad"], 0)
        self.assertEqual(restored["unsigned_records"], 0)
        self.assertTrue(restored["matches_manifest_head"])
        self.assertEqual(restored["counts"]["observations"], 3)

    def test_set_carries_no_private_key(self):
        result = self.write()
        keyring = json.loads(self.set_path(result, custody.KEYRING_NAME).read_text())
        self.assertFalse(keyring["contains_private_key"])
        for pem in keyring["public_keys"].values():
            self.assertNotIn("PRIVATE", pem)

    def test_manifest_is_signed_and_hash_chained(self):
        result = self.write()
        manifest = json.loads(self.set_path(result, custody.MANIFEST_NAME).read_text())
        self.assertTrue(manifest["signature"])
        self.assertEqual(manifest["set_id"], result["set_id"])
        self.assertEqual(manifest["manifest_hash"], result["manifest_hash"])

    def test_redaction_of_required_object_names_is_detected(self):
        result = self.write()
        tamper(self.set_path(result, custody.MANIFEST_NAME), lambda m: m.update(required=[]))
        verification = custody.verify_set(self.backend, result["set_id"], public_key_pem=self.pem)
        self.assertFalse(verification["ok"])
        self.assertFalse(verification["properties"]["manifest_hash_valid"])


class IncompleteSetTests(CustodyCase):
    def test_missing_database_object_is_incomplete_and_not_restored(self):
        result = self.write()
        self.set_path(result, custody.DATABASE_NAME).unlink()
        verification = custody.verify_set(self.backend, result["set_id"], public_key_pem=self.pem)
        self.assertFalse(verification["ok"])
        self.assertIn(custody.DATABASE_NAME, verification["missing"])
        restored = custody.restore_set(self.backend, result["set_id"], self.tmp / "restored",
                                       public_key_pem=self.pem)
        self.assertFalse(restored["restored"])
        self.assertFalse((self.tmp / "restored" / "ledger.db").exists())

    def test_missing_public_keyring_is_incomplete(self):
        result = self.write()
        self.set_path(result, custody.KEYRING_NAME).unlink()
        verification = custody.verify_set(self.backend, result["set_id"], public_key_pem=self.pem)
        self.assertFalse(verification["ok"])
        self.assertIn(custody.KEYRING_NAME, verification["missing"])

    def test_missing_manifest_means_the_set_cannot_even_be_described(self):
        result = self.write()
        self.set_path(result, custody.MANIFEST_NAME).unlink()
        with self.assertRaises(custody.CustodyError):
            custody.verify_set(self.backend, result["set_id"], public_key_pem=self.pem)
        with self.assertRaises(custody.CustodyError):
            custody.restore_set(self.backend, result["set_id"], self.tmp / "restored")

    def test_interrupted_backup_leaves_no_complete_set(self):
        result = self.write()
        listing = custody.list_sets(self.backend)
        self.assertEqual(len(listing), 1)
        (self.tmp / "volume" / "sets" / result["set_id"] / custody.MANIFEST_NAME).unlink()
        listing = custody.list_sets(self.backend)
        self.assertEqual(listing[0]["manifest"], "missing_or_unreadable")

    def test_unknown_set_is_reported_not_invented(self):
        with self.assertRaises(custody.CustodyError):
            custody.read_manifest(self.backend, "does-not-exist")


class TamperedSetTests(CustodyCase):
    def test_altered_database_is_detected_and_refused(self):
        result = self.write()
        db = self.set_path(result, custody.DATABASE_NAME)
        data = bytearray(db.read_bytes())
        data[-64] ^= 0xFF
        db.write_bytes(bytes(data))
        verification = custody.verify_set(self.backend, result["set_id"], public_key_pem=self.pem)
        self.assertFalse(verification["ok"])
        self.assertIn(custody.DATABASE_NAME, verification["altered"])
        restored = custody.restore_set(self.backend, result["set_id"], self.tmp / "restored",
                                       public_key_pem=self.pem)
        self.assertFalse(restored["restored"])

    def test_altered_manifest_head_is_detected(self):
        result = self.write()
        tamper(self.set_path(result, custody.MANIFEST_NAME), lambda m: m.update(chain_head=99))
        verification = custody.verify_set(self.backend, result["set_id"], public_key_pem=self.pem)
        self.assertFalse(verification["properties"]["manifest_hash_valid"])
        self.assertFalse(verification["ok"])

    def test_altered_public_keyring_is_detected(self):
        result = self.write()
        other = Ledger(db_path=self.tmp / "other.db", keys_dir=self.tmp / "other-keys")
        self.addCleanup(other.close)
        swapped = json.dumps({"format": "estcheck-public-keyring", "format_version": 1,
                              "public_keys": {"deadbeef": other.keys.public_key_pem()},
                              "active_key_id": "deadbeef",
                              "contains_private_key": False}).encode()
        self.set_path(result, custody.KEYRING_NAME).write_bytes(swapped)
        verification = custody.verify_set(self.backend, result["set_id"], public_key_pem=self.pem)
        self.assertFalse(verification["ok"])
        self.assertIn(custody.KEYRING_NAME, verification["altered"])

    def test_a_set_is_not_trusted_when_signed_by_another_key(self):
        result = self.write()
        other = Ledger(db_path=self.tmp / "other.db", keys_dir=self.tmp / "other-keys")
        self.addCleanup(other.close)
        verification = custody.verify_set(self.backend, result["set_id"],
                                          public_key_pem=other.keys.public_key_pem())
        self.assertFalse(verification["properties"]["signature_valid"])
        self.assertFalse(verification["ok"])

    def test_immuable_write_refuses_different_bytes(self):
        self.backend.put("sets/x/object", b"first")
        self.backend.put("sets/x/object", b"first")
        with self.assertRaises(custody.CustodyError):
            self.backend.put("sets/x/object", b"second")


class EncryptionTests(CustodyCase):
    def test_encrypted_set_requires_the_key_to_verify_or_restore(self):
        result = self.write(encrypt_with=BACKUP_KEY)
        self.assertTrue(result["encrypted"])
        stored = self.set_path(result, custody.DATABASE_NAME + ".enc").read_bytes()
        self.assertNotIn(b"SQLite format 3", stored)
        without = custody.verify_set(self.backend, result["set_id"], public_key_pem=self.pem)
        self.assertEqual(without["status"], "encryption_key_missing")
        with_key = custody.verify_set(self.backend, result["set_id"], public_key_pem=self.pem,
                                      encryption=BACKUP_KEY)
        self.assertTrue(with_key["ok"], with_key)

    def test_wrong_key_cannot_decrypt(self):
        result = self.write(encrypt_with=BACKUP_KEY)
        wrong = "1" * 64
        verification = custody.verify_set(self.backend, result["set_id"], public_key_pem=self.pem,
                                          encryption=wrong)
        self.assertFalse(verification["ok"])
        self.assertTrue(verification["undecryptable"])

    def test_invalid_key_length_is_refused(self):
        with self.assertRaises(custody.CustodyError):
            custody.encryption_key("abcd")


class RetentionTests(CustodyCase):
    def test_prune_is_a_dry_run_by_default_and_keeps_the_newest(self):
        first = self.write()
        self.ledger.append_observation("merchant.example", "site", {"content": "later"}, "web")
        second = self.write()
        report = custody.prune(self.backend, keep=1, dry_run=True)
        self.assertTrue(report["dry_run"])
        self.assertEqual(len(report["would_remove"]), 1)
        self.assertTrue(self.set_path(second, custody.MANIFEST_NAME).exists())
        applied = custody.prune(self.backend, keep=1, dry_run=False)
        self.assertEqual(applied["removed"], [first["set_id"]])
        self.assertTrue(self.set_path(second, custody.MANIFEST_NAME).exists())

    def test_duplicate_set_submission_is_refused_and_the_original_survives(self):
        first = self.write(set_id="fixed-set")
        manifest_before = (self.tmp / "volume" / "sets" / "fixed-set" /
                           custody.MANIFEST_NAME).read_bytes()
        with self.assertRaises(custody.CustodyError):
            self.write(set_id="fixed-set")
        manifest_after = (self.tmp / "volume" / "sets" / "fixed-set" /
                          custody.MANIFEST_NAME).read_bytes()
        self.assertEqual(manifest_before, manifest_after)
        verification = custody.verify_set(self.backend, "fixed-set", public_key_pem=self.pem)
        self.assertTrue(verification["ok"])
        self.assertEqual(first["set_id"], "fixed-set")


class KeyAuthorityTests(CustodyCase):
    def restored_home(self) -> Path:
        result = self.write()
        home = self.tmp / "restored"
        outcome = custody.restore_set(self.backend, result["set_id"], home, public_key_pem=self.pem)
        self.assertTrue(outcome["ok"], outcome.get("reason"))
        return home

    def test_restored_environment_is_verify_only(self):
        home = self.restored_home()
        self.enterContext(patch.object(config, "DEFAULT_HOME", home))
        restored = Ledger(db_path=home / "ledger.db", keys_dir=home / "keys")
        self.addCleanup(restored.close)
        self.assertEqual(restored.keys.custody_state(), "verify_only")
        self.assertTrue(restored.verify_chain()["ok"])
        self.assertEqual(restored.verify_chain()["signatures_ok"], 3)

    def test_verify_only_environment_refuses_to_activate_signing(self):
        home = self.restored_home()
        self.enterContext(patch.object(config, "DEFAULT_HOME", home))
        restored = Ledger(db_path=home / "ledger.db", keys_dir=home / "keys")
        self.addCleanup(restored.close)
        attempt = restored.activate_signing("authorised by the founder for recovery")
        self.assertFalse(attempt["ok"])
        self.assertEqual(attempt["status"], "verify_only")
        self.assertIn("No key was created", attempt["reason"])
        self.assertEqual([e["event"] for e in restored.key_events()], ["activation_refused"])
        self.assertFalse((home / "keys" / "collector_ed25519.pem").exists())

    def test_activation_requires_a_stated_authorisation(self):
        attempt = self.ledger.activate_signing("short")
        self.assertFalse(attempt["ok"])
        self.assertEqual(attempt["status"], "refused")

    def test_activation_records_the_transition_when_the_key_is_present(self):
        attempt = self.ledger.activate_signing("founder restored the key from custody")
        self.assertTrue(attempt["ok"], attempt)
        events = self.ledger.key_events()
        self.assertEqual(events[-1]["event"], "activation")
        self.assertEqual(events[-1]["key_id"], self.ledger.keys.key_id())

    def test_restored_ledger_refuses_to_append_without_activation(self):
        home = self.restored_home()
        self.enterContext(patch.object(config, "DEFAULT_HOME", home))
        restored = Ledger(db_path=home / "ledger.db", keys_dir=home / "keys")
        self.addCleanup(restored.close)
        with self.assertRaises(RuntimeError) as caught:
            restored.append_observation("merchant.example", "site", {"content": "new"}, "web")
        self.assertIn("refusing to append an unsigned record", str(caught.exception))
        self.assertEqual(restored.chain_head(), 3)
        self.assertTrue(restored.verify_chain()["fully_authenticated"])


class IndependentCorporaTests(unittest.TestCase):
    def test_two_ledgers_are_reported_as_distinct_and_not_summed(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        first = make_ledger(self, tmp / "first-home")
        first.append_observation("alpha.example", "site", {"content": "a"}, "web")
        first.close()
        second = Ledger(db_path=tmp / "second.db", keys_dir=tmp / "second-keys")
        self.addCleanup(second.close)
        second.append_observation("beta.example", "site", {"content": "b"}, "web")
        second.append_observation("beta.example", "site", {"content": "c"}, "web")
        report = custody.inventory([tmp / "first-home" / "ledger.db", tmp / "second.db"])
        self.assertEqual(report["readable_corpora"], 2)
        self.assertEqual(len(report["distinct_ledger_ids"]), 2)
        self.assertEqual(report["shared_records"], 0)
        self.assertIn("not additive", report["relationship"])
        sizes = sorted(c["observations"] for c in report["corpora"])
        self.assertEqual(sizes, [2, 4])

    def test_a_corpus_written_by_another_schema_is_described_not_read(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        legacy = tmp / "legacy.db"
        conn = sqlite3.connect(legacy)
        conn.execute("CREATE TABLE attestations (id TEXT PRIMARY KEY, kind TEXT)")
        conn.commit()
        conn.close()
        report = custody.inventory([legacy])
        self.assertEqual(report["corpora"][0]["status"], "unreadable_by_this_build")
        self.assertFalse(report["corpora"][0]["schema"]["compatible"])

    def test_an_absent_path_is_reported_as_absent(self):
        report = custody.inventory(["/nonexistent/corpus.db"])
        self.assertEqual(report["corpora"][0]["status"], "absent")
        self.assertEqual(report["readable_corpora"], 0)


class CorpusInventoryTests(unittest.TestCase):
    """The inventory is the record an operator reads before claiming an asset.

    Each test here pins one distinction the inventory exists to keep: elapsed time
    is not coverage, a commitment for another ledger is not evidence about this
    one, a fact this build cannot read is not zero, and a corpus whose readings
    cannot be compared says so.
    """

    def corpus(self, name, *, records=0, stamps=()):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        ledger = Ledger(db_path=tmp / f"{name}.db", keys_dir=tmp / f"{name}-keys")
        self.addCleanup(ledger.close)
        for stamp in stamps:
            ledger.append_observation("alpha.example", "site", {"content": stamp}, "web",
                                      observed_at=stamp)
        for index in range(records):
            ledger.append_observation("alpha.example", "site", {"content": f"r{index}"}, "web")
        return ledger

    def entry(self, report, name):
        return next(item for item in report["corpora"] if name in item["path"])

    def test_elapsed_span_is_not_reported_as_continuous_coverage(self):
        ledger = self.corpus("gapped", stamps=("2026-12-12T00:00:00Z", "2026-12-12T00:10:00Z",
                                               "2026-12-13T12:00:00Z"))
        report = custody.inventory([ledger.db_path], heads_dir=Path("/nonexistent-heads"))
        coverage = self.entry(report, "gapped")["coverage"]
        self.assertEqual(coverage["gap_count"], 1)
        self.assertEqual(len(coverage["intervals"]), 2)
        self.assertAlmostEqual(coverage["covered_hours"], 0.17, places=2)
        self.assertAlmostEqual(coverage["span_hours"], 36.0, places=2)
        self.assertLess(coverage["covered_share"], 0.01)
        self.assertEqual(coverage["longest_gap_hours"], 35.83)
        self.assertTrue(report["aggregate_depth_is_not_coverage"])
        self.assertNotIn("covered_hours", report["federated_counts"])

    def test_an_ungapped_corpus_reports_no_gap(self):
        ledger = self.corpus("dense", stamps=("2026-12-12T00:00:00Z", "2026-12-12T01:00:00Z"))
        report = custody.inventory([ledger.db_path], heads_dir=Path("/nonexistent-heads"))
        coverage = self.entry(report, "dense")["coverage"]
        self.assertEqual(coverage["gap_count"], 0)
        self.assertEqual(coverage["covered_share"], 1.0)

    def test_commitments_are_matched_by_ledger_identity_and_foreign_ones_are_ignored(self):
        ledger = self.corpus("anchored", records=2)
        heads = Path(self.enterContext(tempfile.TemporaryDirectory()))
        alone = custody.inventory([ledger.db_path], heads_dir=heads)
        ledger_id = self.entry(alone, "anchored")["ledger_id"]
        head_hash = self.entry(alone, "anchored")["head_hash"]
        (heads / "matching.json").write_text(json.dumps(
            {"format": "estcheck-anchor-commitment", "ledger_id": ledger_id,
             "chain_head": 2, "head_hash": head_hash, "statement_hash": "c" * 64,
             "anchored_at": "2026-12-13T00:00:00Z"}))
        (heads / "matching.json.tsr").write_bytes(b"token")
        (heads / "matching.json.rfc3161.json").write_text(json.dumps(
            {"gen_time": "2026-12-13T00:00:09Z"}))
        (heads / "stranger.json").write_text(json.dumps(
            {"format": "estcheck-anchor-commitment", "ledger_id": "0" * 64,
             "chain_head": 900, "head_hash": "f" * 64, "statement_hash": "d" * 64,
             "anchored_at": "2026-12-13T05:00:00Z"}))
        (heads / "manifest.json").write_text(json.dumps(
            {"format": "estcheck-custody-set", "ledger_id": ledger_id, "chain_head": 2,
             "head_hash": head_hash}))
        report = custody.inventory([ledger.db_path], heads_dir=heads)
        entry = self.entry(report, "anchored")
        self.assertEqual(entry["commitments"]["published"], 1)
        self.assertEqual(entry["commitments"]["independently_timestamped"], 1)
        self.assertEqual(entry["commitments"]["other_ledger_commitments_ignored"], 1)
        self.assertNotIn("manifest.json", [item["id"] for item in
                                           entry["commitments"].get("matched", [])])
        self.assertEqual(entry["commitments"]["latest"]["chain_head"], 2)
        self.assertTrue(entry["recovery"]["head_matches_published_commitment"])
        self.assertIsNone(entry["recovery"]["verified_restore"])
        self.assertEqual(report["federated_counts"]["published_commitments"], 1)

    def test_a_commitment_for_an_older_head_is_not_a_recovery_of_this_one(self):
        ledger = self.corpus("moved", records=2)
        heads = Path(self.enterContext(tempfile.TemporaryDirectory()))
        ledger_id = self.entry(custody.inventory([ledger.db_path], heads_dir=heads),
                               "moved")["ledger_id"]
        (heads / "older.json").write_text(json.dumps(
            {"format": "estcheck-anchor-commitment", "ledger_id": ledger_id,
             "chain_head": 1, "head_hash": "a" * 64, "statement_hash": "e" * 64}))
        entry = self.entry(custody.inventory([ledger.db_path], heads_dir=heads), "moved")
        self.assertEqual(entry["commitments"]["published"], 1)
        self.assertFalse(entry["recovery"]["head_matches_published_commitment"])
        self.assertEqual(entry["recovery"]["newest_published_chain_head"], 1)

    def test_a_fact_this_build_cannot_read_is_null_with_a_reason(self):
        ledger = self.corpus("bare", records=2)
        ledger.conn.executescript("DROP TABLE content_objects;"
                                  "DROP TABLE commercial_propositions;")
        ledger.conn.commit()
        entry = self.entry(custody.inventory([ledger.db_path], heads_dir=Path("/nonexistent")),
                           "bare")
        self.assertEqual(entry["status"], "readable")
        self.assertIsNone(entry["bodies"]["content_objects"])
        self.assertIn("no content table", entry["bodies"]["reason"])
        self.assertIsNone(entry["propositions"]["stored"])
        self.assertIn("no proposition table", entry["propositions"]["reason"])
        self.assertEqual(entry["observations"], 2)

    def test_digest_only_retention_is_counted_and_named_as_a_limitation(self):
        from estcheck import observation
        ledger = self.corpus("digests", records=2)
        for row in ledger.conn.execute("SELECT id FROM observations").fetchall():
            ledger.store_content(row[0], observation.content_record(
                "<html><body><p>Refunds within 30 days.</p></body></html>"))
        ledger.conn.execute("UPDATE content_objects SET body=NULL, body_format=NULL")
        ledger.conn.commit()
        entry = self.entry(custody.inventory([ledger.db_path], heads_dir=Path("/nonexistent")),
                           "digests")
        self.assertEqual(entry["bodies"]["digest_only"], 2)
        self.assertEqual(entry["bodies"]["readable_bodies"], 0)
        self.assertTrue(any("digest-only" in limitation
                            for limitation in entry["integrity_limitations"]))
        self.assertTrue(any("no published commitment" in limitation
                            for limitation in entry["integrity_limitations"]))

    def test_current_interpretation_decides_which_propositions_are_counted(self):
        from estcheck import propositions
        ledger = self.corpus("interpreted", records=1)
        observation_id = ledger.conn.execute("SELECT id FROM observations LIMIT 1").fetchone()[0]
        older = propositions.extract("Refunds are accepted within 14 days.",
                                     domain="alpha.example", surface_type="refund")
        newer = propositions.extract("Refunds are accepted within 30 days.",
                                     domain="alpha.example", surface_type="refund")
        for item in older:
            item["extraction_method"] = {"method": "regex", "version": 1, "pattern": "refund"}
        for item in newer:
            item["extraction_method"] = {"method": "regex", "version": 2, "pattern": "refund"}
        ledger.store_propositions(observation_id, "alpha.example", older)
        ledger.store_propositions(observation_id, "alpha.example", newer)
        entry = self.entry(custody.inventory([ledger.db_path], heads_dir=Path("/nonexistent")),
                           "interpreted")
        state = entry["propositions"]
        self.assertGreater(state["stored"], state["current"])
        self.assertEqual(state["versions"], [1, 2])
        self.assertGreaterEqual(state["comparable"], 1)
        self.assertLessEqual(state["comparable"], state["current"])

    def test_two_corpora_report_their_own_commitments_separately(self):
        first = self.corpus("first", records=2)
        second = self.corpus("second", records=5)
        report = custody.inventory([first.db_path, second.db_path],
                                   heads_dir=Path("/nonexistent-heads"))
        self.assertEqual(report["format_version"], 2)
        self.assertEqual(report["readable_corpora"], 2)
        self.assertEqual(len(report["distinct_ledger_ids"]), 2)
        counts = report["federated_counts"]
        self.assertEqual(counts["raw_observations"], 7)
        self.assertEqual(counts["unique_observations"], 7)
        self.assertEqual(counts["records_appearing_in_more_than_one_corpus"], 0)
        self.assertIsNone(report["corpora"][0]["recovery"]["verified_restore"])


class CommandLineTests(CustodyCase):
    def test_a_positional_set_id_is_resolved_for_restore(self):
        import argparse
        import sys
        sys.path.insert(0, str(Path(__file__).parent.parent))
        import ledger as cli
        args = argparse.Namespace(action="restore", set_id=None, paths=["no-such-set"],
                                  root=str(self.tmp / "volume"),
                                  dest=str(self.tmp / "nowhere"), public_key=None,
                                  encrypt_key=None)
        with self.assertRaises(custody.CustodyError) as caught:
            cli.cmd_custody(args)
        self.assertIn("no-such-set", str(caught.exception))
        self.assertNotIn("None", str(caught.exception))


class ConcurrentCustodyTests(CustodyCase):
    def test_writing_a_set_while_records_arrive_still_verifies(self):
        stop = threading.Event()

        def writer():
            while not stop.is_set():
                try:
                    self.ledger.append_observation("merchant.example", "site",
                                                   {"content": f"concurrent"}, "web")
                except Exception:
                    return

        thread = threading.Thread(target=writer, daemon=True)
        thread.start()
        try:
            result = self.write()
        finally:
            stop.set()
            thread.join(timeout=5)
        verification = custody.verify_set(self.backend, result["set_id"], public_key_pem=self.pem)
        self.assertTrue(verification["ok"], verification)


class LoopbackObjectStore:
    """A real HTTP object store on loopback, with immutable-write semantics."""

    def __init__(self):
        self.objects: dict[str, bytes] = {}
        store = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def do_PUT(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length)
                key = self.path.lstrip("/")
                if key in store.objects and store.objects[key] != body:
                    self.send_response(409)
                    self.end_headers()
                    return
                store.objects[key] = body
                self.send_response(201)
                self.end_headers()

            def do_GET(self):
                key = self.path.lstrip("/")
                body = store.objects.get(key)
                if body is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def backend(self) -> custody.HTTPSObjectBackend:
        base = f"127.0.0.1:{self.server.server_port}"
        return custody.HTTPSObjectBackend(
            write_url=lambda key: f"http://{base}/{key}",
            read_url=lambda key: f"http://{base}/{key}")

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class RemoteBackendTests(CustodyCase):
    def test_backup_set_round_trips_through_an_http_object_store(self):
        store = LoopbackObjectStore()
        self.addCleanup(store.close)
        backend = store.backend()
        result = custody.write_set(self.ledger, backend)
        verification = custody.verify_set(backend, result["set_id"], public_key_pem=self.pem)
        self.assertTrue(verification["ok"], verification)
        restored = custody.restore_set(backend, result["set_id"], self.tmp / "restored",
                                       public_key_pem=self.pem)
        self.assertTrue(restored["ok"], restored.get("reason"))
        self.assertEqual(restored["signatures_ok"], 3)
        self.assertFalse(backend.describe()["credentials_held"])

    def test_remote_store_refuses_to_overwrite_with_different_bytes(self):
        store = LoopbackObjectStore()
        self.addCleanup(store.close)
        backend = store.backend()
        backend.put("a/b", b"one")
        backend.put("a/b", b"one")
        with self.assertRaises(custody.CustodyError):
            backend.put("a/b", b"two")

    def test_missing_remote_object_is_a_missing_object_not_a_crash(self):
        store = LoopbackObjectStore()
        self.addCleanup(store.close)
        backend = store.backend()
        self.assertFalse(backend.exists("absent"))
        with self.assertRaises(FileNotFoundError):
            backend.get("absent")

    def test_remote_enumeration_is_explicitly_unsupported(self):
        store = LoopbackObjectStore()
        self.addCleanup(store.close)
        with self.assertRaises(custody.CustodyError):
            store.backend().list("sets")

    def test_unreachable_store_raises_custody_error(self):
        backend = custody.HTTPSObjectBackend(
            write_url=lambda key: "http://127.0.0.1:9/" + key,
            read_url=lambda key: "http://127.0.0.1:9/" + key, timeout=2)
        with self.assertRaises(custody.CustodyError):
            backend.put("x", b"y")


if __name__ == "__main__":
    unittest.main()


class CommitmentCountingTests(unittest.TestCase):
    def test_a_custody_manifest_beside_a_commitment_is_not_counted_as_one(self):
        import tempfile
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        heads = tmp / "set"
        heads.mkdir()
        ledger_id = "1" * 64
        (heads / "commitment.json").write_text(json.dumps(
            {"format": "estcheck-anchor-commitment", "ledger_id": ledger_id,
             "chain_head": 5, "statement_hash": "s" * 64, "head_hash": "h" * 64}))
        (heads / "manifest.json").write_text(json.dumps(
            {"format": "estcheck-custody-set", "ledger_id": ledger_id, "chain_head": 5}))
        (heads / "cycle-report.json").write_text(json.dumps(
            {"ledger": {"head_record_hash": "h" * 64}, "ledger_id": ledger_id}))
        published = custody._published_commitments(ledger_id, heads)
        self.assertEqual(published["published"], 1)
        self.assertEqual(published["other_ledger_commitments_ignored"], 0)
