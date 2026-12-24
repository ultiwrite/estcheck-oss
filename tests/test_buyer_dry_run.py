"""Run the customer-facing acceptance rehearsal end to end with synthetic pages."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class BuyerDryRun(unittest.TestCase):
    def test_rehearsal_reopens_the_bound_decision_separately_from_new_evidence(self):
        repo = Path(__file__).resolve().parents[1]
        env = {**os.environ, "PATH": str(Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", "")}
        with tempfile.TemporaryDirectory() as workspace:
            work = Path(workspace) / "run"
            result = subprocess.run(
                ["bash", "pilot/dry-run.sh", str(work)],
                cwd=repo,
                env=env,
                text=True,
                capture_output=True,
                timeout=30,
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Buyer replay passed: earlier hold preserved; replacement awaits review; no unrelated case.",
                      result.stdout)
