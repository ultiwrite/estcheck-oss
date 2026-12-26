#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Standalone zero-dependency EDX conformance runner for external implementers.

Any independent EDX v0.1 / v0.2 / v0.3 validator in any programming language can be
tested against the public conformance suite without installing EstCheck or accessing
private infrastructure.

Expected validator CLI contract:
  - Accepts a path to an EDX JSON file via `{file}` placeholder in `--cmd`
  - Prints a JSON object to stdout containing at minimum:
      {
        "ok": <bool>,
        "error_codes": [<string>, ...],
        "computed_sha256": <64-hex string or null>
      }
  - Exit code 0 if ok=true, non-zero if ok=false (exit code is recorded but JSON
    fields are authoritative for conformance comparison).

Example usage:
  python3 conformance/edx-conformance-runner.py \\
    --suite conformance/edx-v0.3 \\
    --cmd "node packages/edx-js/bin/edx-validate.mjs {file}"
"""
from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
import time
from pathlib import Path
from typing import Any


def _invoke_validator(cmd_template: str, fixture_path: Path, timeout_s: float) -> tuple[dict[str, Any] | None, str | None]:
    parts = [p.replace("{file}", str(fixture_path)) for p in shlex.split(cmd_template)]
    if "{file}" not in cmd_template:
        parts.append(str(fixture_path))
    try:
        proc = subprocess.run(parts, capture_output=True, text=True, timeout=timeout_s)
    except subprocess.TimeoutExpired:
        return None, f"Validator timed out after {timeout_s}s"
    except OSError as exc:
        return None, f"Failed to execute validator: {exc}"

    raw_out = (proc.stdout or "").strip()
    if not raw_out:
        return None, f"Empty stdout (rc={proc.returncode}, stderr={proc.stderr.strip()[:200]!r})"
    try:
        data = json.loads(raw_out)
    except json.JSONDecodeError as exc:
        return None, f"Invalid JSON on stdout: {exc} (raw={raw_out[:200]!r})"
    if not isinstance(data, dict):
        return None, f"Validator stdout must be a JSON object, got {type(data).__name__}"
    return data, None


def run_suite(
    suite_dir: Path,
    cmd_template: str,
    *,
    timeout_s: float = 15.0,
    max_failures: int = 25,
) -> dict[str, Any]:
    manifest_path = suite_dir / "manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"Conformance manifest not found: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    fixtures = manifest.get("fixtures") or []

    t0 = time.monotonic()
    passed = 0
    failed = 0
    category_stats: dict[str, dict[str, int]] = {}
    failures: list[dict[str, Any]] = []

    for entry in fixtures:
        cat = str(entry.get("category") or "uncategorized")
        category_stats.setdefault(cat, {"total": 0, "passed": 0, "failed": 0})
        category_stats[cat]["total"] += 1

        fpath = suite_dir / entry["file"]
        res, err = _invoke_validator(cmd_template, fpath, timeout_s=timeout_s)
        exp_ok = bool(entry["expected_ok"])
        exp_codes = sorted(str(c) for c in (entry.get("expected_error_codes") or []))
        exp_sha = entry.get("expected_sha256")

        if err is not None or res is None:
            failed += 1
            category_stats[cat]["failed"] += 1
            if len(failures) < max_failures:
                failures.append({"file": entry["file"], "category": cat, "reason": err})
            continue

        got_ok = bool(res.get("ok"))
        got_codes = sorted(str(c) for c in (res.get("error_codes") or []))
        got_sha = res.get("computed_sha256") or None

        ok_match = got_ok == exp_ok
        codes_match = got_codes == exp_codes
        sha_match = True if exp_sha is None else (got_sha == exp_sha)

        if ok_match and codes_match and sha_match:
            passed += 1
            category_stats[cat]["passed"] += 1
        else:
            failed += 1
            category_stats[cat]["failed"] += 1
            if len(failures) < max_failures:
                failures.append(
                    {
                        "file": entry["file"],
                        "category": cat,
                        "expected_ok": exp_ok,
                        "got_ok": got_ok,
                        "expected_error_codes": exp_codes,
                        "got_error_codes": got_codes,
                        "expected_sha256": exp_sha,
                        "got_sha256": got_sha,
                    }
                )

    elapsed_s = round(time.monotonic() - t0, 3)
    return {
        "schema_version": "estcheck.edx.conformance-runner-result.v1",
        "suite_version": manifest.get("suite_version"),
        "suite_dir": str(suite_dir),
        "validator_cmd": cmd_template,
        "total_fixtures": len(fixtures),
        "passed": passed,
        "failed": failed,
        "all_passed": failed == 0 and passed == len(fixtures) and len(fixtures) > 0,
        "elapsed_seconds": elapsed_s,
        "by_category": category_stats,
        "failures": failures,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Standalone EDX conformance runner for any external validator CLI.")
    ap.add_argument("--suite", default="conformance/edx-v0.3", help="Path to conformance suite directory containing manifest.json")
    ap.add_argument("--cmd", required=True, help="Validator command template containing {file} (e.g. 'node bin/edx-validate.mjs {file}')")
    ap.add_argument("--timeout", type=float, default=15.0, help="Per-fixture timeout in seconds")
    ap.add_argument("--out", help="Optional path to write JSON conformance report")
    args = ap.parse_args(argv)

    report = run_suite(Path(args.suite), args.cmd, timeout_s=args.timeout)
    text = json.dumps(report, indent=2) + "\n"
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print(text)
    return 0 if report["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
