# SPDX-License-Identifier: Apache-2.0
"""Tests for ops/check_asset_boundary.py repository hygiene and asset boundaries."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ops import check_asset_boundary


class AssetBoundaryUnitTests(unittest.TestCase):
    def test_detects_private_key_header_and_ignores_public_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pub.pem").write_text("-----BEGIN PUBLIC KEY-----\nABC\n-----END PUBLIC KEY-----\n", encoding="utf-8")
            (root / "leak.pem").write_text("-----BEGIN PRIVATE KEY-----\nSECRET\n-----END PRIVATE KEY-----\n", encoding="utf-8")
            findings = check_asset_boundary.scan_private_key_headers(root, ["pub.pem", "leak.pem"])
            self.assertEqual(len(findings), 1)
            self.assertEqual(findings[0]["path"], "leak.pem")

    def test_detects_disallowed_tracked_databases(self):
        bad = check_asset_boundary.check_tracked_databases([
            "docs/README.md",
            "ledger.db",
            "backups/prod.sqlite",
            "custody/baseline/ledger.db",
        ])
        self.assertEqual(bad, ["backups/prod.sqlite", "custody/baseline/ledger.db", "ledger.db"])

    def test_detects_local_user_path_leaks_in_docs_and_skips_test_reports(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "test-reports").mkdir(parents=True)
            (root / "docs" / "clean.md").write_text("Clean documentation.\n", encoding="utf-8")
            (root / "docs" / "leaked.md").write_text("db: C:\\Users\\alice\\secret\\ledger.db\n", encoding="utf-8")
            (root / "docs" / "mac.json").write_text('{"path": "/Users/bob/ledger.db"}\n', encoding="utf-8")
            (root / "docs" / "test-reports" / "trace.json").write_text(
                '{"tail": "C:\\\\Users\\\\alice\\\\Temp\\\\ledger.db"}\n', encoding="utf-8"
            )
            findings = check_asset_boundary.scan_local_path_leaks(
                root,
                ["docs/clean.md", "docs/leaked.md", "docs/mac.json", "docs/test-reports/trace.json"],
            )
            found_paths = sorted(f["path"] for f in findings)
            self.assertEqual(found_paths, ["docs/leaked.md", "docs/mac.json"])

    def test_detects_live_database_uuid_or_secret_leaks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "clean.txt").write_text('database_id = "REPLACE_WITH_YOUR_D1_DATABASE_ID"\n', encoding="utf-8")
            (root / "leak.toml").write_text('database_id = "11111111-2222-3333-4444-555555555555"\n', encoding="utf-8")
            findings = check_asset_boundary.scan_secrets_and_live_ids(root, ["clean.txt", "leak.toml"])
            self.assertEqual(len(findings), 1)
            self.assertEqual(findings[0]["path"], "leak.toml")


class AssetBoundaryLiveRepoTests(unittest.TestCase):
    def test_cli_passes_on_live_repository(self):
        repo = Path(__file__).resolve().parent.parent
        proc = subprocess.run(
            [sys.executable, str(repo / "ops" / "check_asset_boundary.py"), "--json"],
            cwd=str(repo),
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        report = json.loads(proc.stdout)
        self.assertTrue(report["ok"], report)
        for name, check in report["checks"].items():
            self.assertTrue(check["ok"], f"{name} failed: {check}")


if __name__ == "__main__":
    unittest.main()
