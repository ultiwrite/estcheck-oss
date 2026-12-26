# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Unit and cross-language conformance tests for EDX v0.2.0 (Python + Node 22 ESM + Go 1.24)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from estcheck.aletheia.edx import (
    compute_edx_content_sha256,
    migrate_v01_to_v02,
    validate_edx_bundle,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES_DIR = REPO_ROOT / "conformance" / "edx-v0.2"
CONFORMANCE_RUNNER = REPO_ROOT / "conformance" / "run_conformance.py"


class TestEdxV02Conformance(unittest.TestCase):
    def test_edx_v02_all_26_fixtures_python(self) -> None:
        manifest = json.loads((FIXTURES_DIR / "manifest.json").read_text(encoding="utf-8"))
        entries = manifest["fixtures"]
        self.assertEqual(len(entries), 26)
        for entry in entries:
            doc = json.loads((FIXTURES_DIR / entry["file"]).read_text(encoding="utf-8"))
            res = validate_edx_bundle(doc)
            self.assertIs(res["ok"], entry["expected_ok"], f"Fixture {entry['file']} mismatch: {res}")
            if not entry["expected_ok"]:
                self.assertEqual(
                    sorted(res["error_codes"]),
                    sorted(entry["expected_error_codes"]),
                    f"Fixture {entry['file']} error code mismatch: {res['error_codes']} != {entry['expected_error_codes']}",
                )

    def test_edx_v02_three_language_cross_conformance(self) -> None:
        if not (shutil.which("node") and shutil.which("go")):
            self.skipTest("node or go not available in environment")
        proc = subprocess.run(
            [sys.executable, str(CONFORMANCE_RUNNER)],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=True,
        )
        rep = json.loads(proc.stdout)
        self.assertTrue(rep["all_passed"])
        self.assertEqual(rep["fixtures_passed"], 26)
        self.assertEqual(rep["fixtures_total"], 26)
        self.assertTrue(rep["live_campaign_o_3way"]["all_ok"])
        self.assertTrue(rep["live_campaign_o_3way"]["sha256_3way_equal"])
        self.assertTrue(rep["v01_to_v02_migration_py_js_bit_exact"])

    def test_edx_v01_to_v02_migration_preserves_semantics_and_validates(self) -> None:
        v01 = json.loads((FIXTURES_DIR / "07_valid_v01_backward_compat.edx.json").read_text(encoding="utf-8"))
        self.assertTrue(validate_edx_bundle(v01)["ok"])
        v02 = migrate_v01_to_v02(v01, graph_completeness="partial_snapshot")
        self.assertEqual(v02["edx_version"], "0.2.0")
        self.assertEqual(v02["min_compatible_reader"], "0.2.0")
        self.assertEqual(v02["integrity"]["canonicalization"], "edx-jcs-v1")
        self.assertEqual(v02["integrity"]["content_sha256"], compute_edx_content_sha256(v02))
        vr = validate_edx_bundle(v02)
        self.assertTrue(vr["ok"], vr["errors"])
        self.assertEqual(len(vr["error_codes"]), 0)

    def test_edx_v02_tamper_detection(self) -> None:
        doc = json.loads((FIXTURES_DIR / "01_valid_v02_minimal.edx.json").read_text(encoding="utf-8"))
        self.assertTrue(validate_edx_bundle(doc)["ok"])
        doc["claim_context"] = "TAMPERED_CONTEXT"
        res = validate_edx_bundle(doc)
        self.assertFalse(res["ok"])
        self.assertIn("INTEGRITY_MISMATCH", res["error_codes"])


if __name__ == "__main__":
    unittest.main()
