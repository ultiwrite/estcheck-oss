import os
import subprocess
import sys
import tempfile
import textwrap
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from estcheck import config
from estcheck.ledger import Ledger

ROOT = Path(__file__).parent.parent

WORKER = textwrap.dedent(
    """
    import sys
    sys.path.insert(0, {root!r})
    from estcheck.ledger import Ledger
    tag, count = sys.argv[1], int(sys.argv[2])
    ledger = Ledger()
    for index in range(count):
        ledger.append_observation(
            "worker-%s.example" % tag, "surface:terms",
            {{"worker": tag, "index": index}}, "web", fetch_method="https")
    ledger.close()
    print("done", tag)
    """
)


class CrossProcessConcurrencyTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ["ESTCHECK_HOME"] = self.tmp.name
        config.DEFAULT_HOME = Path(self.tmp.name)

    def run_workers(self, workers=3, per_worker=4):
        script = WORKER.format(root=str(ROOT))
        processes = [
            subprocess.Popen([sys.executable, "-c", script, str(index), str(per_worker)],
                             cwd=self.tmp.name,
                             env={**os.environ, "ESTCHECK_HOME": self.tmp.name},
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            for index in range(workers)
        ]
        results = []
        for process in processes:
            out, err = process.communicate(timeout=120)
            results.append((process.returncode, out.decode(), err.decode()))
        return results

    def test_separate_processes_do_not_fork_the_chain_or_lose_records(self):
        results = self.run_workers(workers=3, per_worker=4)
        for code, out, err in results:
            self.assertEqual(code, 0, msg=err[-2000:])
            self.assertIn("done", out)
        ledger = Ledger()
        self.addCleanup(ledger.close)
        chain = ledger.verify_chain()
        self.assertTrue(chain["hash_chain_valid"], msg=chain.get("reason"))
        self.assertTrue(chain["fully_authenticated"], msg=chain.get("reason"))
        total = ledger.assets_summary()["observations_total"]
        self.assertEqual(total, 12)

    def test_all_processes_use_one_key(self):
        self.run_workers(workers=2, per_worker=2)
        ledger = Ledger()
        self.addCleanup(ledger.close)
        keys = {row["key_id"] for row in ledger.observations(limit=100)}
        self.assertEqual(len(keys), 1)
        self.assertEqual(len(ledger.keys.keyring()), 1)

    def test_api_writes_and_collection_style_writes_can_overlap(self):
        ledger = Ledger()
        self.addCleanup(ledger.close)
        errors = []

        def append_chain():
            try:
                for index in range(6):
                    ledger.append_observation("chain.example", "surface:terms",
                                              {"i": index}, "web")
            except Exception as exc:
                errors.append(exc)

        def append_other():
            try:
                for index in range(6):
                    ledger.append_observation("other.example", "surface:terms",
                                              {"i": index}, "web")
                    ledger.record_retrieval_attempt(
                        domain="other.example", source="surface:terms",
                        url="https://other.example/terms", method="https",
                        attempted_at=config.utcnow())
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=append_chain), threading.Thread(target=append_other)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        chain = ledger.verify_chain()
        self.assertTrue(chain["hash_chain_valid"])
        self.assertEqual(ledger.assets_summary()["observations_total"], 12)

    def test_readers_never_see_a_partial_record(self):
        ledger = Ledger()
        self.addCleanup(ledger.close)
        ledger.append_observation("example.com", "surface:terms", {"x": 1}, "web")
        seen = []
        stop = threading.Event()

        def reader():
            while not stop.is_set():
                seen.extend(ledger.observations(domain="example.com", limit=50))

        thread = threading.Thread(target=reader)
        thread.start()
        try:
            for index in range(5):
                ledger.append_observation("example.com", "surface:terms", {"i": index}, "web")
        finally:
            stop.set()
            thread.join()
        for row in seen:
            self.assertTrue(row["record_hash"])
            self.assertTrue(row["signature"])


if __name__ == "__main__":
    unittest.main()
