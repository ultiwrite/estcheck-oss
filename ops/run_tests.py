#!/usr/bin/env python3
"""Reproducible per-module test runner for Windows, Linux, and macOS (Section XV).

Runs every `tests/test_*.py` module in its own clean Python subprocess with a
bounded per-module timeout so a slow/OS-specific subprocess or socket test
never stalls the rest of the suite or leaks memory across modules.

Never suppresses failures: any failing or timed-out test module causes a
non-zero exit code and is reported explicitly.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--timeout", type=int, default=60, help="per-module timeout in seconds")
    parser.add_argument("--pattern", default="test_*.py", help="glob pattern under tests/")
    parser.add_argument("--exclude", action="append", default=[], help="module stem to skip (must be explicit)")
    parser.add_argument("--json-out", help="optional path to write JSON report")
    args = parser.parse_args()

    repo = Path(__file__).resolve().parent.parent
    test_files = sorted((repo / "tests").glob(args.pattern))
    excluded = set(args.exclude)

    results = []
    passed_modules = 0
    failed_modules = 0
    timed_out_modules = 0

    for tf in test_files:
        stem = tf.stem
        if stem in excluded:
            continue
        mod = f"tests.{stem}"
        t0 = time.monotonic()
        try:
            proc = subprocess.run(
                [sys.executable, "-m", "unittest", mod],
                cwd=str(repo),
                capture_output=True,
                text=True,
                timeout=args.timeout,
            )
            elapsed = round(time.monotonic() - t0, 2)
            out = (proc.stdout + "\n" + proc.stderr).strip()
            ran_line = next((l for l in reversed(out.splitlines()) if l.startswith("Ran ")), "")
            ok = proc.returncode == 0
            if ok:
                passed_modules += 1
            else:
                failed_modules += 1
            results.append({
                "module": mod,
                "ok": ok,
                "returncode": proc.returncode,
                "elapsed_s": elapsed,
                "summary": ran_line,
                "tail": "\n".join(out.splitlines()[-8:]) if not ok else "",
            })
            mark = "PASS" if ok else "FAIL"
            print(f"[{mark}] {mod} ({elapsed}s) {ran_line}", flush=True)
        except subprocess.TimeoutExpired:
            elapsed = round(time.monotonic() - t0, 2)
            timed_out_modules += 1
            results.append({
                "module": mod,
                "ok": False,
                "returncode": None,
                "elapsed_s": elapsed,
                "summary": f"TIMEOUT after {args.timeout}s",
                "tail": "",
            })
            print(f"[TIME] {mod} ({elapsed}s) TIMEOUT after {args.timeout}s", flush=True)

    summary = {
        "total_modules": len(results),
        "passed_modules": passed_modules,
        "failed_modules": failed_modules,
        "timed_out_modules": timed_out_modules,
        "ok": failed_modules == 0 and timed_out_modules == 0,
        "modules": results,
    }
    if args.json_out:
        out_p = Path(args.json_out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"\nTOTAL: {passed_modules}/{len(results)} modules passed, {failed_modules} failed, {timed_out_modules} timed out")
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
