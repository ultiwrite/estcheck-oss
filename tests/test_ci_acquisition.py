import importlib.util
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from estcheck import config, observation
from estcheck.ledger import Ledger

spec = importlib.util.spec_from_file_location("acquire_cycle", ROOT / "ops" / "acquire_cycle.py")
acquire_cycle = importlib.util.module_from_spec(spec)
spec.loader.exec_module(acquire_cycle)

PAGE = "<html><body><p>Refunds within 30 days. Starting at $19 per month.</p></body></html>"


class CycleIdentifierTestCase(unittest.TestCase):
    def test_the_same_window_produces_the_same_identifier(self):
        first = acquire_cycle.cycle_identifier(None, 6 * 3600, epoch=1797128313.0)
        second = acquire_cycle.cycle_identifier(None, 6 * 3600, epoch=1797128313.0 + 60)
        self.assertEqual(first, second)

    def test_a_later_window_produces_a_different_identifier(self):
        first = acquire_cycle.cycle_identifier(None, 3600, epoch=1797128313.0)
        second = acquire_cycle.cycle_identifier(None, 3600, epoch=1797128313.0 + 3600)
        self.assertNotEqual(first, second)

    def test_an_explicit_identifier_is_used_verbatim(self):
        self.assertEqual(acquire_cycle.cycle_identifier("gh-123-1", 3600), "gh-123-1")


class LeaseTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "acquire.lease.json"

    def test_a_free_lease_is_acquired(self):
        result = acquire_cycle.Lease(self.path, "cycle-a", 60).acquire()
        self.assertTrue(result["acquired"])
        self.assertEqual(result["reason"], "free")

    def test_a_second_unexpired_writer_is_refused(self):
        holder = acquire_cycle.Lease(self.path, "cycle-a", 600)
        self.assertTrue(holder.acquire()["acquired"])
        payload = json.loads(self.path.read_text())
        payload["pid"] = os.getpid() + 100000
        self.path.write_text(json.dumps(payload))
        second = acquire_cycle.Lease(self.path, "cycle-b", 600)
        result = second.acquire()
        self.assertFalse(result["acquired"])
        self.assertIn("unexpired lease", result["reason"])

    def test_an_expired_lease_is_replaced_and_reported(self):
        acquire_cycle.Lease(self.path, "cycle-a", 600).acquire()
        payload = json.loads(self.path.read_text())
        payload["expires_epoch"] = time.time() - 1
        self.path.write_text(json.dumps(payload))
        result = acquire_cycle.Lease(self.path, "cycle-b", 600).acquire()
        self.assertTrue(result["acquired"])
        self.assertTrue(result["expired"])
        self.assertEqual(result["reason"], "stolen-expired")

    def test_the_same_cycle_cannot_run_twice_concurrently(self):
        first = acquire_cycle.Lease(self.path, "cycle-a", 600)
        first.acquire()
        payload = json.loads(self.path.read_text())
        payload["pid"] = os.getpid() + 100000
        self.path.write_text(json.dumps(payload))
        second = acquire_cycle.Lease(self.path, "cycle-a", 600)
        result = second.acquire()
        self.assertFalse(result["acquired"])
        self.assertIn("already running", result["reason"])

    def test_release_removes_only_our_own_lease(self):
        lease = acquire_cycle.Lease(self.path, "cycle-a", 600)
        lease.acquire()
        lease.release()
        self.assertFalse(self.path.exists())

    def test_release_leaves_another_process_lease_alone(self):
        acquire_cycle.Lease(self.path, "cycle-a", 600).acquire()
        payload = json.loads(self.path.read_text())
        payload["pid"] = os.getpid() + 100000
        self.path.write_text(json.dumps(payload))
        other = acquire_cycle.Lease(self.path, "cycle-a", 600)
        other.held = True
        other.release()
        self.assertTrue(self.path.exists())


class BoundedChildTestCase(unittest.TestCase):
    def test_a_hung_child_is_killed_and_the_call_returns(self):
        began = time.monotonic()
        result = acquire_cycle.run_bounded(
            [sys.executable, "-c", "import time; time.sleep(60)"], 2, dict(os.environ))
        elapsed = time.monotonic() - began
        self.assertTrue(result["timed_out"])
        self.assertFalse(result["ok"])
        self.assertLess(elapsed, 30)
        self.assertEqual(result["group_residual"], [])

    def test_a_completed_child_is_reaped(self):
        result = acquire_cycle.run_bounded(
            [sys.executable, "-c", "print('done')"], 30, dict(os.environ))
        self.assertTrue(result["ok"])
        self.assertTrue(result["children_reaped"])
        self.assertEqual(acquire_cycle.descendants(), [])

    def test_a_failing_child_is_not_reported_as_successful(self):
        result = acquire_cycle.run_bounded(
            [sys.executable, "-c", "raise SystemExit(3)"], 30, dict(os.environ))
        self.assertFalse(result["ok"])
        self.assertEqual(result["returncode"], 3)


class BootstrapAndCustodyTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "home"
        self.home.mkdir()
        self.baseline = Path(self.tmp.name) / "baseline"
        self.baseline.mkdir()
        self._previous_home = os.environ.get("ESTCHECK_HOME")
        os.environ["ESTCHECK_HOME"] = str(self.home)
        self._previous_default = config.DEFAULT_HOME
        config.DEFAULT_HOME = self.home
        self.addCleanup(self._restore_environment)

    def _restore_environment(self):
        config.DEFAULT_HOME = self._previous_default
        if self._previous_home is None:
            os.environ.pop("ESTCHECK_HOME", None)
        else:
            os.environ["ESTCHECK_HOME"] = self._previous_home

    def _seed_baseline(self):
        ledger = Ledger(db_path=self.baseline / "ledger.db",
                        keys_dir=self.baseline / "keys")
        try:
            record = ledger.append_observation(
                "example.com", "surface:terms",
                {"surface_type": "terms", "url": "https://example.com/terms", "status": 200,
                 "content_digest": observation.raw_digest(PAGE), "excerpt": PAGE},
                evidence_quality="web", fetch_method="https", http_status=200)
            ledger.store_content(record["id"], observation.content_record(PAGE, assertions=[]))
            ledger.backup(self.baseline / "ledger.db")
        finally:
            ledger.close()
        return record

    def test_bootstrap_restores_the_ledger_and_installs_its_keyring(self):
        record = self._seed_baseline()
        result = acquire_cycle.restore_bootstrap(self.baseline, self.home)
        self.assertEqual(result["action"], "restored-from-baseline")
        self.assertEqual(result["keyring"]["installed"], [record["key_id"]])
        self.assertTrue((self.home / "ledger.db").exists())

    def test_a_new_key_archives_the_retired_public_key(self):
        record = self._seed_baseline()
        acquire_cycle.restore_bootstrap(self.baseline, self.home)
        state = acquire_cycle.install_signing_key(self.home / "keys")
        self.assertEqual(state["predecessor_key_id"], record["key_id"])
        self.assertTrue((self.home / "keys" / "archive" / f"{record['key_id']}.pub.pem").exists())
        self.assertTrue(state["signing_capable"])
        self.assertTrue((self.home / "keys" / "collector_ed25519.pem").exists())

    def test_a_corpus_that_arrives_as_downloaded_files_still_gets_its_keyring(self):
        """The release path puts ledger.db in place before the cycle starts.

        Skipping the keyring install on that path produced a ledger whose first
        records named a key nothing on the runner held, and the cycle reported it.
        """
        record = self._seed_baseline()
        for name in ("ledger.db", "ledger.db.keys.json"):
            os.replace(self.baseline / name, self.home / name)
        result = acquire_cycle.restore_bootstrap(None, self.home)
        self.assertEqual(result["action"], "kept-existing")
        self.assertEqual(result["keyring"]["installed"], [record["key_id"]])
        ledger = Ledger(db_path=self.home / "ledger.db")
        self.addCleanup(ledger.close)
        self.assertTrue(ledger.verify_chain()["fully_authenticated"])

    def test_an_arriving_keyring_does_not_retire_the_key_this_host_signs_with(self):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        self._seed_baseline()
        acquire_cycle.restore_bootstrap(self.baseline, self.home)
        acquire_cycle.install_signing_key(self.home / "keys")
        current = self.home / "keys" / "collector_ed25519.pub.pem"
        current_bytes = current.read_bytes()
        other = (Ed25519PrivateKey.generate().public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
        arriving = {"active_key_id": "declared-elsewhere",
                    "public_keys": {"declared-elsewhere": other.decode()}}
        result = acquire_cycle.install_keyring_document(arriving, self.home / "keys")
        self.assertEqual(result["active_key_id"],
                         hashlib.sha256(current_bytes).hexdigest()[:16])
        self.assertEqual(current.read_bytes(), current_bytes)
        self.assertEqual(len(result["archived"]), 1)
        self.assertNotEqual(result["archived"][0], result["active_key_id"])
        self.assertEqual(acquire_cycle.install_signing_key(self.home / "keys")["action"],
                         "reused-existing")

    def test_history_from_before_the_new_key_still_verifies(self):
        self._seed_baseline()
        acquire_cycle.restore_bootstrap(self.baseline, self.home)
        acquire_cycle.install_signing_key(self.home / "keys")
        ledger = Ledger(db_path=self.home / "ledger.db")
        self.addCleanup(ledger.close)
        result = ledger.verify_chain()
        self.assertTrue(result["ok"])
        self.assertTrue(result["fully_authenticated"])

    def test_custody_export_records_a_digest_for_each_object(self):
        self._seed_baseline()
        acquire_cycle.restore_bootstrap(self.baseline, self.home)
        report = {"ledger": acquire_cycle.ledger_facts(self.home)}
        result = acquire_cycle.custody_export(self.home, "cycle-a", report)
        self.assertTrue(result["written"])
        directory = Path(result["dir"])
        manifest = json.loads((directory / "manifest.json").read_text())
        names = {item["name"] for item in manifest["objects"]}
        self.assertIn("ledger.db", names)
        self.assertIn("ledger.db.keys.json", names)
        for item in manifest["objects"]:
            self.assertEqual(acquire_cycle.sha256_file(directory / item["name"]), item["sha256"])
        keyring = json.loads((directory / "ledger.db.keys.json").read_text())
        self.assertFalse(keyring["contains_private_key"])

    def test_the_export_contains_no_private_key_material(self):
        self._seed_baseline()
        acquire_cycle.restore_bootstrap(self.baseline, self.home)
        acquire_cycle.install_signing_key(self.home / "keys")
        result = acquire_cycle.custody_export(self.home, "cycle-a", {"ledger": {}})
        for path in Path(result["dir"]).iterdir():
            if path.suffix == ".json":
                self.assertNotIn("PRIVATE KEY", path.read_text())

    def _publish_commitment(self, *, head=2, token=True, verified=True):
        heads = self.home / "anchors" / "repo" / "heads"
        heads.mkdir(parents=True, exist_ok=True)
        name = f"2026-12-13-deadbeef{head:04d}-cafe0000"
        body = {"format": "estcheck-anchor-commitment", "ledger_id": "f" * 64,
                "chain_head": head, "head_hash": "a" * 64,
                "statement_hash": "b" * 64, "anchor_key_id": "cafe0000",
                "anchored_at": "2026-12-13T00:00:00Z"}
        (heads / f"{name}.json").write_text(json.dumps(body))
        if token:
            (heads / f"{name}.json.tsr").write_bytes(b"der-bytes")
            (heads / f"{name}.json.rfc3161.json").write_text(json.dumps(
                {"gen_time": "2026-12-13T00:00:09Z", "tsa_url": "https://timestamp.example",
                 "serial": "0x01", "verification": {"ok": verified, "status": "verified"}}))
        return name

    def test_the_commitment_and_its_token_travel_with_the_ledger(self):
        self._seed_baseline()
        acquire_cycle.restore_bootstrap(self.baseline, self.home)
        name = self._publish_commitment(head=2)
        result = acquire_cycle.custody_export(self.home, "cycle-a", {"ledger": {}})
        directory = Path(result["dir"])
        manifest = json.loads((directory / "manifest.json").read_text())
        self.assertEqual(manifest["format"], "estcheck-custody-set")
        self.assertFalse(manifest["contains_private_key"])
        for item in manifest["objects"]:
            self.assertEqual(acquire_cycle.sha256_file(directory / item["name"]), item["sha256"])
        sidecar = json.loads((directory / "commitment.json").read_text())
        commitment = sidecar["commitment"]
        self.assertEqual(commitment["commitment_id"], name)
        self.assertEqual(commitment["chain_head"], 2)
        self.assertTrue(commitment["token_present"])
        self.assertEqual(commitment["gen_time"], "2026-12-13T00:00:09Z")
        self.assertTrue(commitment["token_verified_on_the_collector"])
        self.assertTrue((directory / f"{name}.json").exists())
        self.assertTrue((directory / f"{name}.json.tsr").exists())
        self.assertTrue(result["commitment_published"])

    def test_a_commitment_without_a_token_is_not_reported_as_timestamped(self):
        self._seed_baseline()
        acquire_cycle.restore_bootstrap(self.baseline, self.home)
        self._publish_commitment(head=3, token=False)
        result = acquire_cycle.custody_export(self.home, "cycle-a", {"ledger": {}})
        commitment = json.loads((Path(result["dir"]) / "commitment.json").read_text())["commitment"]
        self.assertFalse(commitment["token_present"])
        self.assertEqual(commitment["establishes"], [])
        self.assertIsNone(commitment["verify"])
        self.assertFalse(result["commitment_published"])

    def test_no_commitment_is_stated_rather_than_silently_omitted(self):
        self._seed_baseline()
        acquire_cycle.restore_bootstrap(self.baseline, self.home)
        result = acquire_cycle.custody_export(self.home, "cycle-a", {"ledger": {}})
        sidecar = json.loads((Path(result["dir"]) / "commitment.json").read_text())
        self.assertIsNone(sidecar["commitment"])
        self.assertEqual(sidecar["manifest"]["file"], "manifest.json")
        self.assertFalse(result["commitment_published"])

    def test_the_cycle_checkpoint_travels_with_the_corpus(self):
        self._seed_baseline()
        acquire_cycle.restore_bootstrap(self.baseline, self.home)
        (self.home / "acquisition-state.json").write_text(json.dumps(
            {"last_completed_cycle": "gh-1-1", "last_completed_at": "2026-12-13T09:00:00Z",
             "interval_seconds": 21600}))
        result = acquire_cycle.custody_export(self.home, "cycle-a", {"ledger": {}})
        directory = Path(result["dir"])
        carried = result["state_carried"]
        self.assertIsNotNone(carried)
        self.assertEqual(carried["file"], "acquisition-state.json")
        self.assertEqual(acquire_cycle.sha256_file(directory / carried["file"]), carried["sha256"])
        sidecar = json.loads((directory / "commitment.json").read_text())
        self.assertEqual(sidecar["state"], carried)

    def test_a_cycle_without_a_checkpoint_says_so_instead_of_inventing_one(self):
        self._seed_baseline()
        acquire_cycle.restore_bootstrap(self.baseline, self.home)
        result = acquire_cycle.custody_export(self.home, "cycle-a", {"ledger": {}})
        self.assertIsNone(result["state_carried"])
        sidecar = json.loads((Path(result["dir"]) / "commitment.json").read_text())
        self.assertIsNone(sidecar["state"])

    def test_the_highest_chain_position_is_the_one_replicated(self):
        self._seed_baseline()
        acquire_cycle.restore_bootstrap(self.baseline, self.home)
        self._publish_commitment(head=4)
        newest = self._publish_commitment(head=9)
        result = acquire_cycle.custody_export(self.home, "cycle-a", {"ledger": {}})
        commitment = json.loads((Path(result["dir"]) / "commitment.json").read_text())["commitment"]
        self.assertEqual(commitment["commitment_id"], newest)
        self.assertEqual(commitment["chain_head"], 9)

    def test_the_sidecar_does_not_rewrite_the_signed_manifest(self):
        self._seed_baseline()
        acquire_cycle.restore_bootstrap(self.baseline, self.home)
        self._publish_commitment(head=2)
        result = acquire_cycle.custody_export(self.home, "cycle-a", {"ledger": {}})
        directory = Path(result["dir"])
        manifest = json.loads((directory / "manifest.json").read_text())
        self.assertNotIn("commitment", manifest)
        sidecar = json.loads((directory / "commitment.json").read_text())
        self.assertEqual(sidecar["manifest"]["manifest_hash"], manifest["manifest_hash"])
        self.assertEqual(sidecar["manifest"]["signed"], bool(manifest.get("signature")))

    def test_missed_cycles_are_derived_from_the_recorded_checkpoint(self):
        now = time.time()
        state = {"last_completed_epoch": now - 3 * 3600, "last_completed_at": "2026-12-13T00:00:00Z"}
        report = acquire_cycle.missed_cycles(state, 3600, now)
        self.assertTrue(report["missed"])
        self.assertEqual(report["missed_windows"], 2)

    def test_an_on_time_cycle_is_not_reported_as_missed(self):
        now = time.time()
        report = acquire_cycle.missed_cycles({"last_completed_epoch": now - 10}, 3600, now)
        self.assertFalse(report["missed"])


class CycleCommandTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "home"
        self.home.mkdir()

    def run_cycle(self, *extra):
        env = dict(os.environ, ESTCHECK_HOME=str(self.home))
        return subprocess.run(
            [sys.executable, str(ROOT / "ops" / "acquire_cycle.py"),
             "--home", str(self.home), "--skip-collect", *extra],
            cwd=str(ROOT), capture_output=True, text=True, timeout=180, env=env)

    def test_a_completed_cycle_is_a_no_op_when_repeated(self):
        first = self.run_cycle("--cycle-id", "cycle-repeat")
        self.assertEqual(first.returncode, 0, first.stderr)
        second = self.run_cycle("--cycle-id", "cycle-repeat")
        self.assertEqual(second.returncode, 0, second.stderr)
        payload = json.loads(second.stdout)
        self.assertTrue(payload["skipped"])
        self.assertIn("already completed", payload["reason"])

    def test_the_checkpoint_records_the_completed_cycle(self):
        self.run_cycle("--cycle-id", "cycle-state")
        state = json.loads((self.home / "acquisition-state.json").read_text())
        self.assertEqual(state["last_completed_cycle"], "cycle-state")
        self.assertIn("next_expected_at", state)

    def test_an_unexpired_lease_blocks_a_different_cycle(self):
        (self.home / "acquire.lease.json").write_text(json.dumps({
            "cycle_id": "cycle-elsewhere", "pid": 999999,
            "expires_epoch": time.time() + 600}))
        result = self.run_cycle("--cycle-id", "cycle-locked")
        self.assertEqual(result.returncode, 5)
        payload = json.loads(result.stdout)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["lease"]["reason"],
                         "another cycle holds an unexpired lease")

    def test_the_report_states_what_the_cycle_actually_did(self):
        result = self.run_cycle("--cycle-id", "cycle-report")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads((self.home / "acquisition-cycle.json").read_text())
        self.assertIn("bootstrap", report)
        self.assertIn("signing", report)
        self.assertIn("custody", report)
        self.assertIn("missed_cycles", report)
        self.assertEqual(report["orphaned_children"], [])
        self.assertTrue(report["concurrency"]["children_bounded"])


if __name__ == "__main__":
    unittest.main()
