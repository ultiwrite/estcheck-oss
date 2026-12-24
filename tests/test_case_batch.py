import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import ledger as cli
from estcheck import config, receipt, sources
from estcheck.case_batch import run_case_batch
from estcheck.case_batch_verify import verify_case_batch
from estcheck.ledger import Ledger

REPO = Path(__file__).resolve().parents[1]

DOMAIN = "match.example"
CSV = """case_ref,domain,expected_operator
UW-MATCH,match.example,Example Services LLC
UW-DISC,disc.example,Example Services LLC
UW-ABSTAIN,abstain.example,Example Services LLC
,,
BAD-1,not a domain,Example Services LLC
"""


def _source(name, payload, route="direct"):
    return sources.SourceResult(name, payload=payload, fetch_method=route, http_status=200)


def _site(domain):
    pages = {
        "match.example": "<p>This website is operated by Example Services LLC.</p>",
        "disc.example": "<p>Operated by Other Merchant LLC.</p>",
        "abstain.example": "<p>This website is not operated by Example Services LLC.</p>",
    }
    return _source("site", {"url": f"https://{domain}", "content": pages[domain]})


def _patches():
    stack = ExitStack()
    stack.enter_context(patch.object(sources, "rdap", lambda d: _source("rdap", {"events": {"registration": "2020-01-01"}})))
    stack.enter_context(patch.object(sources, "crtsh", lambda d: _source("crtsh", {"first_cert": {"not_before": "2021-01-01"}})))
    stack.enter_context(patch.object(sources, "fetch_site", _site))
    stack.enter_context(patch.object(sources, "wayback_latest", lambda d: _source("wayback", {})))
    return stack


class CaseBatchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        os.environ["ESTCHECK_HOME"] = str(self.root)
        home = patch.object(config, "DEFAULT_HOME", self.root)
        home.start()
        self.addCleanup(home.stop)
        self.csv = self.root / "cases.csv"
        self.csv.write_text(CSV, encoding="utf-8")
        self.out = self.root / "export"
        self.key = self.out / "collector_public_key.pem"

    def _run(self, **kwargs):
        with _patches():
            with Ledger() as ledger:
                return run_case_batch(ledger, self.csv, self.out, workers=2, timeout_seconds=30, **kwargs)

    def test_portfolio_exports_one_verifiable_case(self):
        manifest = self._run()
        self.assertEqual(manifest["counts"], {"issued": 3, "skipped_empty": 1, "invalid": 1})
        match_path = self.out / "cases" / "UW-MATCH" / "receipt.json"
        disc_path = self.out / "cases" / "UW-DISC" / "receipt.json"
        self.assertTrue((self.out / "cases" / "UW-MATCH" / "receipt.md").is_file())
        self.assertFalse((self.out / "cases" / "BAD-1").exists())
        body = json.loads(match_path.read_text(encoding="utf-8"))
        self.assertEqual(body["verdict"], "NAME CHECK COMPLETE")
        self.assertNotIn("scope_note", body)
        self.assertNotIn("UW-DISC", match_path.read_text(encoding="utf-8"))
        self.assertEqual(json.loads(disc_path.read_text(encoding="utf-8"))["verdict"], "REVIEW REQUIRED")
        self.assertEqual(
            json.loads((self.out / "cases" / "UW-ABSTAIN" / "receipt.json").read_text(encoding="utf-8"))["verdict"],
            "INSUFFICIENT EVIDENCE",
        )
        clean = self.root / "clean"
        os.environ["ESTCHECK_HOME"] = str(clean)
        config.DEFAULT_HOME = clean
        verified = receipt.verify_receipt(
            body, public_key_pem=(self.out / "collector_public_key.pem").read_text(encoding="utf-8")
        )
        self.assertTrue(verified["ok"], verified)
        self.assertEqual(verified["key_source"], "external_public_key")
        os.environ["ESTCHECK_HOME"] = str(self.root)
        config.DEFAULT_HOME = self.root

    def test_replay_keeps_the_recorded_receipt_and_a_partial_failure(self):
        def flaky(ledger, domain, *, case_ref, expected_operator):
            if case_ref == "UW-DISC":
                raise RuntimeError("source failed")
            return receipt.issue_receipt(ledger, domain, case_ref=case_ref, expected_operator=expected_operator)

        with _patches():
            with Ledger() as ledger:
                first = run_case_batch(ledger, self.csv, self.out, issue_fn=flaky, timeout_seconds=30)
        match_hash = json.loads((self.out / "cases" / "UW-MATCH" / "receipt.json").read_text(encoding="utf-8"))["receipt_hash"]
        self.assertEqual(first["counts"]["error"], 1)
        self.assertFalse((self.out / "cases" / "UW-DISC").exists())

        with _patches():
            with Ledger() as ledger:
                second = run_case_batch(ledger, self.csv, self.out, timeout_seconds=30)
        by_ref = {row["case_ref"]: row for row in second["cases"]}
        self.assertEqual(by_ref["UW-MATCH"]["status"], "replayed")
        self.assertEqual(by_ref["UW-MATCH"]["receipt_hash"], match_hash)
        self.assertEqual(
            json.loads((self.out / "cases" / "UW-MATCH" / "receipt.json").read_text(encoding="utf-8"))["receipt_hash"],
            match_hash,
        )
        self.assertEqual(by_ref["UW-DISC"]["status"], "issued")
        self.assertEqual(by_ref["UW-DISC"]["outcome"], "REVIEW REQUIRED")

    def test_conflicting_operator_does_not_replace_the_export(self):
        self._run()
        original = (self.out / "cases" / "UW-MATCH" / "receipt.json").read_text(encoding="utf-8")
        changed = self.root / "changed.csv"
        changed.write_text(
            "case_ref,domain,expected_operator\nUW-MATCH,match.example,Other Merchant LLC\n",
            encoding="utf-8",
        )
        with _patches():
            with Ledger() as ledger:
                manifest = run_case_batch(ledger, changed, self.out, timeout_seconds=30)
        self.assertEqual(manifest["cases"][0]["status"], "conflict")
        self.assertEqual((self.out / "cases" / "UW-MATCH" / "receipt.json").read_text(encoding="utf-8"), original)
        extras = [path.name for path in (self.out / "cases" / "UW-MATCH").glob("*.json")]
        self.assertEqual(extras, ["receipt.json"])

    def test_new_assessment_writes_beside_the_prior_export(self):
        self._run()
        original = (self.out / "cases" / "UW-MATCH" / "receipt.json").read_text(encoding="utf-8")
        narrowed = self.root / "one.csv"
        narrowed.write_text(CSV.split("UW-DISC")[0], encoding="utf-8")
        with _patches():
            with Ledger() as ledger:
                manifest = run_case_batch(
                    ledger, narrowed, self.out, new_assessment=True, timeout_seconds=30
                )
        self.assertEqual((self.out / "cases" / "UW-MATCH" / "receipt.json").read_text(encoding="utf-8"), original)
        issued = manifest["cases"][0]
        self.assertEqual(issued["status"], "issued")
        self.assertNotEqual(issued["files"]["json"], "cases/UW-MATCH/receipt.json")
        self.assertTrue((self.out / issued["files"]["json"]).is_file())
        replay = self._run()["cases"][0]
        self.assertEqual(replay["status"], "replayed")
        self.assertEqual(replay["files"], issued["files"])

    def test_timeout_does_not_export_the_slow_case_or_drop_the_earlier_one(self):
        def issue_fn(ledger, domain, *, case_ref, expected_operator):
            if case_ref == "UW-DISC":
                time.sleep(2)
            return receipt.issue_receipt(ledger, domain, case_ref=case_ref, expected_operator=expected_operator)

        with _patches():
            with Ledger() as ledger:
                manifest = run_case_batch(
                    ledger, self.csv, self.out, workers=4, timeout_seconds=1, issue_fn=issue_fn
                )
                self.assertFalse(ledger.receipts("abstain.example"))
        by_ref = {row["case_ref"]: row for row in manifest["cases"]}
        self.assertEqual(by_ref["UW-MATCH"]["status"], "issued")
        self.assertTrue((self.out / "cases" / "UW-MATCH" / "receipt.json").is_file())
        self.assertEqual(by_ref["UW-DISC"]["status"], "timeout")
        self.assertFalse((self.out / "cases" / "UW-DISC").exists())
        self.assertEqual(by_ref["UW-ABSTAIN"]["status"], "not_run")

    def test_signed_batch_checks_inventory_receipts_and_markdown(self):
        self._run()
        verified = verify_case_batch(self.out, [self.key], csv_path=self.csv)
        self.assertTrue(verified["ok"], verified)
        self.assertFalse(verified["complete"], verified)
        self.assertEqual(verified["verified_receipts"], 3)
        self.assertTrue(verified["input_csv_checked"])

        different_csv = self.root / "different.csv"
        different_csv.write_text(CSV.replace("UW-MATCH", "UW-DIFFERENT"), encoding="utf-8")
        self.assertIn("input CSV", verify_case_batch(self.out, [self.key], csv_path=different_csv)["reason"])

        path = self.out / "cases" / "UW-MATCH" / "receipt.md"
        original = path.read_bytes()
        path.write_bytes(original + b"\nEdited summary")
        failed = verify_case_batch(self.out, [self.key])
        self.assertFalse(failed["ok"], failed)
        self.assertEqual(failed["errors"], [{"case_ref": "UW-MATCH", "reason": "Markdown digest mismatch"}])
        path.unlink()
        self.assertFalse(verify_case_batch(self.out, [self.key])["ok"])
        self.assertEqual(self._run()["cases"][0]["status"], "replayed")
        self.assertEqual(path.read_bytes(), original)

        path = path.with_suffix(".json")
        edited = json.loads(path.read_text())
        edited["verdict"] = "changed without touching the claimed receipt hash"
        path.write_text(json.dumps(edited))
        self.assertFalse(verify_case_batch(self.out, [self.key])["ok"])
        self.assertEqual(self._run()["cases"][0]["status"], "artifact_conflict")
        self.assertEqual(json.loads(path.read_text()), edited)

        manifest_file = self.out / "manifest.json"
        manifest = json.loads(manifest_file.read_text())
        manifest["cases"].pop()
        manifest_file.write_text(json.dumps(manifest))
        self.assertEqual(verify_case_batch(self.out, [self.key])["reason"], "manifest signature invalid")

    def test_cli_can_require_complete_original_inventory(self):
        self._run()
        args = [str(self.out), "--public-key", str(self.key)]
        def run(*extra):
            proc = subprocess.run(
                [sys.executable, str(REPO / "ledger.py"), "verify-case-batch", *args, *extra],
                capture_output=True, text=True, check=False,
            )
            return proc.returncode, json.loads(proc.stdout)
        code, payload = run("--cases", str(self.csv))
        self.assertEqual(code, 0)
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["complete"])
        code, payload = run("--cases", str(self.csv), "--require-complete")
        self.assertEqual(code, 3)
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["complete"])
        code, payload = run("--require-complete")
        self.assertEqual(code, 2)
        self.assertFalse(payload["ok"])
        complete_csv = self.root / "complete.csv"
        complete_csv.write_text(CSV.split("UW-DISC")[0], encoding="utf-8")
        with _patches():
            with Ledger() as ledger:
                run_case_batch(ledger, complete_csv, self.out, timeout_seconds=30)
        code, payload = run("--cases", str(complete_csv), "--require-complete")
        self.assertEqual(code, 0)
        self.assertTrue(payload["complete"])
        (self.out / "manifest.json").write_text("{}", encoding="utf-8")
        code, payload = run("--cases", str(complete_csv), "--require-complete")
        self.assertEqual(code, 1)
        self.assertFalse(payload["ok"])

    def test_rotation_uses_independently_trusted_historical_receipt_keys(self):
        self._run()
        old_key = self.root / "trusted-old.pem"
        old_key.write_bytes(self.key.read_bytes())
        with Ledger() as ledger:
            ledger.keys.rotate()
        self._run()
        active_key = self.root / "trusted-active.pem"
        active_key.write_bytes(self.key.read_bytes())
        self.assertIn("untrusted manifest key", verify_case_batch(self.out, [old_key])["reason"])
        result = verify_case_batch(self.out, [active_key])
        self.assertFalse(result["ok"])
        self.assertIn("untrusted receipt key", result["errors"][0]["reason"])
        self.assertTrue(verify_case_batch(self.out, [active_key, old_key])["ok"])
        self.key.write_bytes(old_key.read_bytes())
        self.assertIn("bundled public key", verify_case_batch(self.out, [active_key, old_key])["reason"])

    def test_dry_run_script_verifies_individual_and_portfolio_artifacts(self):
        work = self.root / "walkthrough with spaces"
        proc = subprocess.run(
            ["bash", str(REPO / "pilot" / "dry-run.sh"), str(work)],
            cwd=REPO, capture_output=True, text=True, check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("modified case reference failed, as required", proc.stdout)
        self.assertIn("replay left UW-MATCH", proc.stdout)
        self.assertIn("conflict left the original file in place", proc.stdout)
        out = work / "out"
        verified = verify_case_batch(
            out, [out / "collector_public_key.pem"], csv_path=REPO / "pilot/examples/dry-run-cases.csv",
        )
        self.assertTrue(verified["ok"], verified)
        self.assertFalse(verified["complete"], verified)
        self.assertTrue(verified["example"], verified)
        self.assertEqual(verified["counts"], {"replayed": 3, "skipped_empty": 1, "invalid": 1, "error": 1})
        self.assertEqual(
            verified["outcomes"],
            {"NAME CHECK COMPLETE": 1, "REVIEW REQUIRED": 1, "INSUFFICIENT EVIDENCE": 1},
        )
        match_path = out / "cases" / "UW-MATCH" / "receipt.json"
        body = json.loads(match_path.read_text(encoding="utf-8"))
        self.assertEqual(body["evidence"]["sources"]["site"]["status"], "EXAMPLE")
        self.assertIn("not a live fetch", body["scope_note"].lower())
        self.assertIsNone(body["case_review"]["domain_history"]["rdap_registration"])
        self.assertNotIn("UW-DISC", match_path.read_text(encoding="utf-8"))
        self.assertFalse((out / "cases" / "UW-GAP").exists())
        self.assertFalse((work / "clean" / "ledger.db").exists())

    def test_live_case_does_not_replay_a_fictional_receipt(self):
        self.csv.write_text(CSV.split("UW-DISC")[0], encoding="utf-8")
        with Ledger() as ledger:
            run_case_batch(ledger, self.csv, self.out, example=True)
        live = self._run()
        self.assertEqual(live["counts"], {"conflict": 1})

    def test_cli_help_names_the_batch_command(self):
        with patch.object(sys, "argv", ["ledger.py", "case-batch", "--help"]), \
             contextlib.redirect_stdout(io.StringIO()) as stdout:
            with self.assertRaises(SystemExit) as raised:
                cli.main()
        self.assertEqual(raised.exception.code, 0)
        self.assertIn("case_ref,domain,expected_operator", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
