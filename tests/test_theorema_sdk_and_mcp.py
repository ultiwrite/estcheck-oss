# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Unit tests for EstCheck v0.8.0 stable Python SDK, GROOVE importer, CLI, and scientific MCP tools."""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from estcheck import mcp_server, sdk
from estcheck.aletheia.axioma.workflows import cli_dispatch

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES_DIR = REPO_ROOT / "conformance" / "edx-v0.2"


class TestTheoremaSdkAndMcp(unittest.TestCase):
    def test_sdk_surface_and_groove_matrix_csv_import(self) -> None:
        self.assertEqual(sdk.EDBENCH_VERSION, "1.0.0")
        self.assertEqual(sdk.EDX_V02_SPEC_VERSION, "0.2.0")

        groove_csv = (
            "Primary_Study,Review_A,Review_B,Review_C\n"
            "Trial_1,1,1,1\n"
            "Trial_2,1,1,0\n"
            "Trial_3,0,1,1\n"
            "Trial_4,0,0,1\n"
        )
        res = sdk.import_groove_matrix_csv(groove_csv)
        self.assertEqual(res["reviews_count"], 3)
        self.assertEqual(res["unique_primary_studies"], 4)
        vr = sdk.validate_edx_bundle(res["edx_bundle"])
        self.assertTrue(vr["ok"], vr["errors"])
        self.assertEqual(res["edx_bundle"]["edx_version"], "0.2.0")
        if res["cca"] is not None:
            self.assertGreater(res["cca"]["cca"], 0.0)
            self.assertLess(res["cca"]["cca"], 1.0)

    def test_theorema_cli_subcommands(self) -> None:
        v01_path = FIXTURES_DIR / "07_valid_v01_backward_compat.edx.json"
        with tempfile.TemporaryDirectory(prefix="estcheck_cli_test_") as td:
            out_v02 = Path(td) / "migrated.edx.json"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli_dispatch(["edx", "migrate", str(v01_path), "--out", str(out_v02)])
            self.assertEqual(rc, 0)
            self.assertTrue(out_v02.exists())
            migrated = json.loads(out_v02.read_text(encoding="utf-8"))
            self.assertEqual(migrated["edx_version"], "0.2.0")
            self.assertTrue(sdk.validate_edx_bundle(migrated)["ok"])

            buf2 = io.StringIO()
            with contextlib.redirect_stdout(buf2):
                rc2 = cli_dispatch(["ancestry", "resolve", "benchmark:swe_bench_verified", "cohort:ukb_imaging"])
            self.assertEqual(rc2, 0)
            self.assertIn("benchmark:swe_bench", buf2.getvalue())
            self.assertIn("cohort:uk_biobank", buf2.getvalue())

            buf3 = io.StringIO()
            with contextlib.redirect_stdout(buf3):
                rc3 = cli_dispatch(["benchmark", "run", "--split", "dev", "--bench-dir", str(REPO_ROOT / "benchmarks" / "edbench-v1")])
            self.assertEqual(rc3, 0)

    def test_scientific_mcp_payload_helpers(self) -> None:
        v01_text = (FIXTURES_DIR / "07_valid_v01_backward_compat.edx.json").read_text(encoding="utf-8")
        v02_text = (FIXTURES_DIR / "01_valid_v02_minimal.edx.json").read_text(encoding="utf-8")

        val_res = mcp_server.edx_validate_payload(v02_text)
        self.assertTrue(val_res["ok"])

        mig_res = mcp_server.edx_migrate_payload(v01_text)
        self.assertEqual(mig_res["edx_version"], "0.2.0")
        self.assertTrue(sdk.validate_edx_bundle(mig_res)["ok"])

        anc_res = mcp_server.ancestry_resolve_payload(["benchmark:mmlu_pro", "iv:neale_lab_ukb"])
        self.assertEqual(anc_res["resolved_root_ancestors"]["benchmark:mmlu_pro"], ["benchmark:mmlu"])
        self.assertEqual(anc_res["resolved_root_ancestors"]["iv:neale_lab_ukb"], ["cohort:uk_biobank"])

        assess_res = mcp_server.edx_assess_payload(v02_text)
        self.assertIn("q1_apparent_supporting_studies", assess_res)


if __name__ == "__main__":
    unittest.main()
