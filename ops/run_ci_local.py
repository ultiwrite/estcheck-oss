#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Local CI runner: the authoritative gate while hosted GitHub Actions is unavailable.

Covers the checks in `.github/workflows/ci.yml` (except the Docker build, see `--docker`)
plus the signed-ledger, benchmark and reproduction gates. Prints a JSON receipt and exits
non-zero if any step fails.

    pip install -e ".[dev]"
    python3 ops/run_ci_local.py                          # everything, current interpreter
    python3 ops/run_ci_local.py --matrix 3.11,3.12       # plus the suite on other Pythons (needs uv)
    python3 ops/run_ci_local.py --audit --docker         # plus network/daemon-dependent gates
    git config core.hooksPath .githooks                  # run automatically before each push

A receipt is the operator's own statement about their own machine; it is not independent
verification. `git_dirty: true` means the result does not describe `git_commit` alone.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

REQUIRED_MODULES = (
    "cryptography", "numpy", "requests", "scipy", "statsmodels", "networkx", "igraph",
    "duckdb", "pyarrow", "pypdf", "openpyxl", "mcp", "build", "twine",
)
PY = sys.executable
CLI = [PY, "-m", "estcheck.cli"]

# (step name, command) — independent, offline, read-only with respect to the checkout.
SOURCE_STEPS: tuple[tuple[str, list[str]], ...] = (
    ("asset_boundary_and_full_history", [PY, "ops/check_asset_boundary.py", "--check-history", "--json"]),
    ("seeded_fuzz_suite", [PY, "-m", "unittest", "tests.test_fuzz"]),
    ("quickstart_10step_walkthrough", [PY, "examples/quickstart_walkthrough.py", "--json"]),
    ("api_client_walkthrough", [PY, "examples/api_client.py"]),
    ("episteme_validation_benchmark", [PY, "-m", "estcheck.aletheia.cli", "episteme-validate"]),
    ("edx_v02_3lang_conformance", [PY, "conformance/run_conformance.py"]),
    ("edbench_v1_eval_suite", [*CLI, "benchmark", "run", "--split", "eval"]),
    ("edbench_v2_eval_suite", [*CLI, "benchmark", "run", "--bench-dir", "benchmarks/edbench-v2", "--split", "eval"]),
    ("edbench_v3_zero_import_scorer", [
        PY, "-I", "benchmarks/edbench-v3/score_submission.py",
        "--ground-truth", "benchmarks/edbench-v3/eval.jsonl",
        "--predictions", "benchmarks/edbench-v3/reference_praxis_eval_predictions.jsonl",
    ]),
    ("edbench_v6_zero_import_scorer", [
        PY, "-I", "benchmarks/edbench-v6/score_submission.py",
        "benchmarks/edbench-v6/gold.json", "benchmarks/edbench-v6/sample_submission.json",
    ]),
    ("praxis_5min_quick_reproduction", [PY, "reproduce/praxis_challenge/run_quick_reproduction.py"]),
    ("anagnorisis_tier1_quick_verify", [PY, "reproduce/anagnorisis_tiers/tier1_quick_verify.py"]),
    ("anagnorisis_tier3_zero_import", [PY, "-I", "reproduce/anagnorisis_tiers/tier3_independent_reference.py"]),
    ("aletheia_ii_tier1_quick_verify", [PY, "reproduce/aletheia_ii_tiers/tier1_quick_verify.py"]),
    ("aletheia_ii_tier2_reconstruction_verify", [PY, "reproduce/aletheia_ii_tiers/tier2_reconstruction_verify.py"]),
    ("aletheia_ii_tier3_zero_import", [PY, "-I", "reproduce/aletheia_ii_tiers/tier3_zero_import_meta_reference.py"]),
    ("epistasis_independent_reference", [PY, "-I", "reproduce/epistasis_reference/independent_meta_ref.py"]),
    ("ananke_reproduction", [PY, "-I", "reproduce/ananke_tiers/run_ananke_reproduction.py"]),
    ("ananke_external_baselines", [*CLI, "ananke", "verify-baselines"]),
    ("review_command_published_example", [
        *CLI, "review", "examples/review/covid_outpatient_trials.csv", "--measure", "or",
        "--retractions", "examples/review/notices_excerpt.csv",
    ]),
    ("ai_rag_and_quickstart_examples", [PY, "examples/ai_rag_corroboration/rag_dependency_check.py"]),
    ("axioma_research_walkthrough", [PY, "examples/axioma_research_walkthrough.py"]),
    ("observatory_offline_integrity_monitor", [PY, "ops/maintain_observatory.py", "--offline"]),
)


def _run_step(name: str, cmd: list[str], cwd: Path, env: dict[str, str] | None = None, timeout: int = 300,
              expect_failure: bool = False) -> dict:
    t0 = time.monotonic()
    try:
        proc = subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True, timeout=timeout)
        rc, output = proc.returncode, proc.stdout + "\n" + proc.stderr
    except subprocess.TimeoutExpired:
        rc, output = None, f"TIMEOUT after {timeout}s"
    except OSError as exc:
        rc, output = None, f"{type(exc).__name__}: {exc}"
    step = {
        "step": name,
        # A step that never ran must not count as an "expected failure".
        "ok": rc is not None and (rc != 0) == expect_failure,
        "returncode": rc,
        "duration_seconds": round(time.monotonic() - t0, 2),
        "output_tail": output.strip().splitlines()[-12:],
    }
    if expect_failure:
        step["expected_nonzero_returncode"] = True
    return step


def _run_unittest_suite_parallel(repo_root: Path, env: dict[str, str], workers: int, *, python: str = PY,
                                 name: str = "full_unittest_suite") -> dict:
    """Run every tests/test_*.py module in its own subprocess across CPU cores."""
    t0 = time.monotonic()
    # Largest files first, so a long module does not start last and leave the other workers idle.
    files = sorted((repo_root / "tests").glob("test_*.py"), key=lambda p: (-p.stat().st_size, p.stem))

    def _run_one(path: Path) -> dict:
        res = _run_step(path.stem, [python, "-m", "unittest", f"tests.{path.stem}"], repo_root, env)
        text = "\n".join(res["output_tail"])
        ran = re.search(r"Ran (\d+) tests?", text)
        skipped = re.search(r"skipped=(\d+)", text)
        return {**res, "tests": int(ran.group(1)) if ran else 0, "skipped": int(skipped.group(1)) if skipped else 0}

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(_run_one, files))

    total = sum(r["tests"] for r in results)
    failed = [r for r in results if not r["ok"]]
    dt = round(time.monotonic() - t0, 2)
    tail = [
        f"Ran {total} tests across {len(files)} modules in {dt}s (workers={workers})",
        "OK" if not failed else f"FAILED modules: {[f['step'] for f in failed]}",
    ]
    for f in failed:
        tail.extend([f"--- {f['step']} ---", *f["output_tail"]])
    return {
        "step": name,
        "ok": not failed and total > 0,
        "returncode": 1 if failed else 0,
        "modules_executed": len(files),
        "tests_executed": total,
        "tests_skipped": sum(r["skipped"] for r in results),
        "failed_modules": [f["step"] for f in failed],
        "duration_seconds": dt,
        "output_tail": tail,
    }


def discover_ledgers(repo_root: Path) -> list[tuple[str, str, str]]:
    """(name, export, public key) for every published ledger, so a new release cannot be missed."""
    out = []
    for export in sorted((repo_root / "site/data").glob("*-ledger-export.json")):
        name = export.name.removesuffix("-ledger-export.json").replace("-", "_")
        out.append((name, f"site/data/{export.name}", f"site/data/{name}_public_key.pem"))
    return out


def _build_and_clean_install(repo_root: Path, env: dict[str, str], workers: int) -> tuple[list[dict], list[dict]]:
    """Build the distributions, install the wheel in a fresh venv, and verify every ledger with it."""
    steps: list[dict] = []
    artifacts: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="estcheck_ci_build_") as tmp:
        dist = Path(tmp) / "dist"
        steps.append(_run_step("build_wheel_and_sdist", [PY, "-m", "build", "--outdir", str(dist)], repo_root, env))
        if not steps[-1]["ok"]:
            return steps, artifacts
        files = sorted(dist.iterdir())
        artifacts = [
            {"filename": f.name, "bytes": f.stat().st_size, "sha256": hashlib.sha256(f.read_bytes()).hexdigest()}
            for f in files
        ]
        steps.append(_run_step("twine_check", [PY, "-m", "twine", "check", *map(str, files)], repo_root, env))

        venv = Path(tmp) / "clean_venv"
        bin_dir = venv / "bin"
        wheel = next(str(f) for f in files if f.suffix == ".whl")
        steps.append(_run_step("clean_venv_create", [PY, "-m", "venv", str(venv)], repo_root, env))
        steps.append(_run_step("clean_venv_wheel_install", [str(bin_dir / "pip"), "install", "--quiet", wheel], repo_root, env))
        if not steps[-1]["ok"]:
            return steps, artifacts

        verify = str(bin_dir / "estcheck-verify")
        jobs: list[tuple[str, list[str], bool]] = [
            ("clean_venv_verify_sample_export", [
                verify, "examples/sample-ledger/evidence-export.json",
                "--public-key", "examples/sample-ledger/collector_public_key.pem"], False),
            ("clean_venv_estcheck_help", [str(bin_dir / "estcheck"), "--help"], False),
            ("clean_venv_episteme_schema_cli", [str(bin_dir / "estcheck-aletheia"), "episteme-schema"], False),
        ]
        for name, export, key in discover_ledgers(repo_root):
            jobs.append((f"clean_venv_verify_{name}_ledger", [verify, export, "--public-key", key], False))
        for edx in ("campaign_o_ai_eval", "campaign_v_ancestry"):
            jobs.append((f"clean_venv_edx_validate_{edx}", [
                str(bin_dir / "estcheck"), "edx", "validate", f"site/data/{edx}.edx.json"], False))

        # Negative control: a one-word change to a signed ledger must be rejected.
        original = (repo_root / "site/data/episteme-ledger-export.json").read_text(encoding="utf-8")
        tampered = original.replace("episteme_campaign", "episteme_TAMPERED", 1)
        if tampered == original:
            raise RuntimeError("tamper-detection control did not modify the ledger; update its marker string")
        tampered_path = Path(tmp) / "tampered-episteme-ledger.json"
        tampered_path.write_text(tampered, encoding="utf-8")
        jobs.append(("clean_venv_tamper_detection_rejection", [
            verify, str(tampered_path), "--public-key", "site/data/episteme_public_key.pem"], True))

        with ThreadPoolExecutor(max_workers=workers) as pool:
            steps.extend(pool.map(lambda j: _run_step(j[0], j[1], repo_root, env, expect_failure=j[2]), jobs))
    return steps, artifacts


def _matrix_step(repo_root: Path, version: str, env: dict[str, str], workers: int) -> dict:
    """Run the unittest suite on another Python version in a throwaway uv environment."""
    name = f"full_unittest_suite_py{version}"
    uv = shutil.which("uv")
    if not uv:
        return {"step": name, "ok": False, "returncode": None, "duration_seconds": 0.0,
                "output_tail": ["--matrix needs `uv` on PATH (https://docs.astral.sh/uv/)"]}
    with tempfile.TemporaryDirectory(prefix="estcheck_ci_py_") as tmp:
        python = str(Path(tmp) / "venv" / "bin" / "python")
        for label, cmd in (
            ("create venv", [uv, "venv", "--quiet", "--python", version, str(Path(tmp) / "venv")]),
            ("install", [uv, "pip", "install", "--quiet", "--python", python, f"{repo_root}[dev]"]),
        ):
            res = _run_step(name, cmd, repo_root, env, timeout=600)
            if not res["ok"]:
                res["output_tail"].insert(0, f"{label} failed")
                return res
        menv = {**env, "PATH": f"{Path(python).parent}:{env['PATH']}"}
        return _run_unittest_suite_parallel(repo_root, menv, workers, python=python, name=name)


def _git(repo_root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=str(repo_root), capture_output=True, text=True).stdout.strip()


def run_ci_local(repo_root: Path, *, skip_build: bool = False, matrix: tuple[str, ...] = (), audit: bool = False,
                 docker: bool = False, workers: int | None = None) -> dict:
    t0 = time.monotonic()
    workers = workers or max(1, min(4, os.cpu_count() or 2))
    env = {**os.environ, "PATH": f"{Path(PY).parent}:{os.environ.get('PATH', '')}"}
    commit, branch = _git(repo_root, "rev-parse", "HEAD"), _git(repo_root, "rev-parse", "--abbrev-ref", "HEAD")
    dirty = bool(_git(repo_root, "status", "--porcelain"))

    missing = [m for m in REQUIRED_MODULES if importlib.util.find_spec(m) is None]
    preflight = {
        "step": "preflight_dependencies", "ok": not missing, "returncode": 1 if missing else 0, "duration_seconds": 0.0,
        "output_tail": [f"missing: {', '.join(missing)}", 'run: pip install -e ".[dev]"'] if missing else [],
    }
    steps, artifacts = [preflight], []
    if not missing:
        steps.append(_run_unittest_suite_parallel(repo_root, env, workers))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            steps.extend(pool.map(lambda s: _run_step(s[0], s[1], repo_root, env), SOURCE_STEPS))
        if not skip_build:
            built, artifacts = _build_and_clean_install(repo_root, env, workers)
            steps.extend(built)
        steps.extend(_matrix_step(repo_root, v, env, workers) for v in matrix)
        if audit:
            steps.append(_run_step("pip_audit", [PY, "-m", "pip_audit", "--desc", "on", "--skip-editable"], repo_root, env))
        if docker:
            steps.append(_run_step("docker_build", ["docker", "build", "-t", "estcheck:ci", "."], repo_root, env, timeout=900))
            if steps[-1]["ok"]:
                steps.append(_run_step("docker_smoke", ["docker", "run", "--rm", "estcheck:ci", "--help"], repo_root, env))

    return {
        "format": "estcheck.local-ci-receipt.v1",
        "executed_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "python_version": sys.version.split()[0],
        "git_branch": branch,
        "git_commit": commit,
        "git_dirty": dirty,
        "ok": all(s["ok"] for s in steps),
        "steps_passed": sum(1 for s in steps if s["ok"]),
        "steps_total": len(steps),
        "not_run": [n for n, ran in (("build", not skip_build), ("python_matrix", bool(matrix)),
                                     ("pip_audit", audit), ("docker", docker)) if not ran],
        "duration_seconds": round(time.monotonic() - t0, 2),
        "built_artifacts": artifacts,
        "steps": steps,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", default=str(Path(__file__).resolve().parent.parent))
    parser.add_argument("--skip-build", action="store_true", help="skip packaging and clean-venv checks")
    parser.add_argument("--matrix", default="", help="comma-separated extra Python versions, e.g. 3.11,3.12 (needs uv)")
    parser.add_argument("--audit", action="store_true", help="also run pip-audit (network)")
    parser.add_argument("--docker", action="store_true", help="also build and smoke-test the image")
    parser.add_argument("--workers", type=int, help="parallel processes (default: up to 4)")
    parser.add_argument("--out", help="Write JSON CI receipt to path")
    parser.add_argument("--summary", action="store_true", help="print one line per step instead of JSON")
    args = parser.parse_args()

    res = run_ci_local(
        Path(args.repo).resolve(), skip_build=args.skip_build, audit=args.audit, docker=args.docker,
        matrix=tuple(v.strip() for v in args.matrix.split(",") if v.strip()), workers=args.workers,
    )
    txt = json.dumps(res, indent=2)
    if args.out:
        Path(args.out).write_text(txt + "\n", encoding="utf-8")
    if args.summary:
        for s in res["steps"]:
            print(f"[{'PASS' if s['ok'] else 'FAIL'}] {s['step']} ({s['duration_seconds']}s)")
            if not s["ok"]:
                print("\n".join(f"       {line}" for line in s["output_tail"]))
        print(f"{res['steps_passed']}/{res['steps_total']} passed in {res['duration_seconds']}s; "
              f"commit {res['git_commit'][:12]}{' + uncommitted changes' if res['git_dirty'] else ''}; "
              f"not run: {', '.join(res['not_run']) or 'none'}")
    else:
        print(txt)
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
