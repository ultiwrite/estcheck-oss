import ast
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "ops"))

import acquire_cycle  # noqa: E402


class CheckpointOrderTests(unittest.TestCase):
    """The checkpoint must be written before the set that carries it is exported.

    It was written afterwards, so on a fresh runner the export found no state file
    and carried nothing. Every cycle then reported "no completed cycle recorded on
    this host", which reads as "nothing to report" rather than "this has never
    worked". Unobserved hours therefore accumulated invisibly.
    """

    def test_the_state_is_written_before_the_custody_set_is_exported(self):
        tree = ast.parse((ROOT / "ops" / "acquire_cycle.py").read_text())
        state_writes, exports = [], []
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if name == "write_json" and node.args:
                target = node.args[0]
                if getattr(target, "id", None) == "state_path":
                    state_writes.append(node.lineno)
            if name == "custody_export":
                exports.append(node.lineno)
        self.assertTrue(state_writes, "the cycle no longer writes its checkpoint")
        self.assertTrue(exports, "the cycle no longer exports custody")
        self.assertLess(min(state_writes), min(exports),
                        "the checkpoint must be written before the export that carries it")


class CarryStateTests(unittest.TestCase):
    def test_a_checkpoint_is_copied_into_the_set_with_its_digest(self):
        with tempfile.TemporaryDirectory() as name:
            home = Path(name) / "home"
            dest = Path(name) / "set"
            home.mkdir()
            dest.mkdir()
            (home / acquire_cycle.STATE_FILE).write_text(json.dumps({"last_ok": True}))
            carried = acquire_cycle.carry_state(home, dest)
            self.assertIsNotNone(carried)
            self.assertEqual(carried["file"], acquire_cycle.STATE_FILE)
            self.assertTrue((dest / acquire_cycle.STATE_FILE).is_file())
            self.assertEqual(len(carried["sha256"]), 64)

    def test_no_checkpoint_means_nothing_is_claimed_to_be_carried(self):
        with tempfile.TemporaryDirectory() as name:
            home = Path(name) / "home"
            dest = Path(name) / "set"
            home.mkdir()
            dest.mkdir()
            self.assertIsNone(acquire_cycle.carry_state(home, dest))
            self.assertEqual(sorted(p.name for p in dest.iterdir()), [])


class MissedWindowTests(unittest.TestCase):
    def test_without_a_checkpoint_the_answer_is_unknown_not_zero(self):
        result = acquire_cycle.missed_cycles({}, 21600, 1_000_000.0)
        self.assertFalse(result["known"])
        self.assertNotIn("missed_windows", result)

    def test_a_gap_is_reported_as_missed_windows(self):
        state = {"last_completed_epoch": 1_000_000.0, "last_completed_at": "2026-12-13T00:00:00Z"}
        result = acquire_cycle.missed_cycles(state, 21600, 1_000_000.0 + 21600 * 3 + 10)
        self.assertTrue(result["known"])
        self.assertTrue(result["missed"])
        # two whole intervals elapsed beyond the one that was expected
        self.assertEqual(result["missed_windows"], 2)
        self.assertGreater(result["overdue_seconds"], 0)

    def test_a_cycle_inside_its_window_is_not_missed(self):
        state = {"last_completed_epoch": 1_000_000.0}
        result = acquire_cycle.missed_cycles(state, 21600, 1_000_000.0 + 60)
        self.assertTrue(result["known"])
        self.assertFalse(result["missed"])
        self.assertEqual(result["missed_windows"], 0)


if __name__ == "__main__":
    unittest.main()
