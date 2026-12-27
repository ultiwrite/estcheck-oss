#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Deterministic local reproducible CI runner mirroring `.github/workflows/ci.yml`.

Provides a zero-cost, self-contained verification receipt whenever hosted GitHub
Actions runners are unavailable or before cutting any release.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
import re


def _run_step(name: str, cmd: list[str], cwd: Path, env: dict[str, str] | None = None, timeout: int = 300) -> dict:
    t0 = time.monotonic()
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    dt = round(time.monotonic() - t0, 2)
    tail = (proc.stdout + "\n" + proc.stderr).strip().splitlines()[-12:]
    return {
        "step": name,
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "duration_seconds": dt,
        "output_tail": tail,
    }


def _run_unittest_suite_parallel(repo_root: Path, env: dict[str, str], max_workers: int = 4) -> dict:
    """Run every tests/test_*.py module in isolated subprocesses across CPU cores."""
    t0 = time.monotonic()
    modules = sorted(p.stem for p in (repo_root / "tests").glob("test_*.py"))

    def _run_one(mod: str) -> dict:
        proc = subprocess.run(
            [sys.executable, "-m", "unittest", f"tests.{mod}"],
            cwd=str(repo_root),
            env=env,
            capture_output=True,
            text=True,
            timeout=300,
        )
        combined = proc.stdout + "\n" + proc.stderr
        m = re.search(r"Ran (\d+) tests?", combined)
        n_tests = int(m.group(1)) if m else 0
        return {
            "module": mod,
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "tests": n_tests,
            "tail": combined.strip().splitlines()[-8:] if proc.returncode != 0 else [],
        }

    workers = max(1, min(max_workers, os.cpu_count() or 2))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(_run_one, modules))

    total_tests = sum(r["tests"] for r in results)
    failed = [r for r in results if not r["ok"]]
    dt = round(time.monotonic() - t0, 2)
    tail = [
        f"Ran {total_tests} tests across {len(modules)} modules in {dt}s (workers={workers})",
        "OK" if not failed else f"FAILED modules: {[f['module'] for f in failed]}",
    ]
    for f in failed[:3]:
        tail.extend([f"--- {f['module']} ---", *f["tail"]])
    return {
        "step": "full_unittest_suite",
        "ok": len(failed) == 0 and total_tests > 0,
        "returncode": 0 if not failed else 1,
        "modules_executed": len(modules),
        "tests_executed": total_tests,
        "failed_modules": [f["module"] for f in failed],
        "duration_seconds": dt,
        "output_tail": tail,
    }


def run_ci_local(repo_root: Path, *, skip_build: bool = False) -> dict:
    env = dict(os.environ)
    py_dir = str(Path(sys.executable).parent)
    env["PATH"] = f"{py_dir}:{env.get('PATH', '')}"

    rev = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=str(repo_root), capture_output=True, text=True
    ).stdout.strip()
    branch = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=str(repo_root), capture_output=True, text=True
    ).stdout.strip()

    steps = []
    steps.append(
        _run_step(
            "asset_boundary_and_full_history",
            [sys.executable, "ops/check_asset_boundary.py", "--check-history", "--json"],
            repo_root,
            env=env,
        )
    )
    steps.append(_run_unittest_suite_parallel(repo_root, env=env, max_workers=4))
    steps.append(
        _run_step(
            "seeded_fuzz_suite",
            [sys.executable, "-m", "unittest", "tests.test_fuzz"],
            repo_root,
            env=env,
        )
    )
    steps.append(
        _run_step(
            "quickstart_10step_walkthrough",
            [sys.executable, "examples/quickstart_walkthrough.py", "--json"],
            repo_root,
            env=env,
        )
    )
    steps.append(
        _run_step(
            "api_client_walkthrough",
            [sys.executable, "examples/api_client.py"],
            repo_root,
            env=env,
        )
    )
    steps.append(
        _run_step(
            "episteme_validation_benchmark",
            [sys.executable, "-m", "estcheck.aletheia.cli", "episteme-validate"],
            repo_root,
            env=env,
        )
    )

    artifacts: list[dict] = []
    if not skip_build:
        with tempfile.TemporaryDirectory(prefix="estcheck_ci_build_") as tmp:
            tmp_path = Path(tmp)
            dist_dir = tmp_path / "dist"
            build_step = _run_step(
                "build_wheel_and_sdist",
                [sys.executable, "-m", "build", "--outdir", str(dist_dir)],
                repo_root,
                env=env,
            )
            steps.append(build_step)
            if build_step["ok"]:
                wheels = sorted(dist_dir.glob("*.whl"))
                for fp in sorted(dist_dir.iterdir()):
                    if fp.is_file():
                        artifacts.append(
                            {
                                "filename": fp.name,
                                "bytes": fp.stat().st_size,
                                "sha256": hashlib.sha256(fp.read_bytes()).hexdigest(),
                            }
                        )
                if wheels:
                    venv_dir = tmp_path / "clean_venv"
                    subprocess.run([sys.executable, "-m", "venv", str(venv_dir)], check=True)
                    vpip = str(venv_dir / "bin" / "pip")
                    vverify = str(venv_dir / "bin" / "estcheck-verify")
                    valetheia = str(venv_dir / "bin" / "estcheck-aletheia")
                    install_step = _run_step(
                        "clean_venv_wheel_install",
                        [vpip, "install", "--quiet", str(wheels[0])],
                        repo_root,
                        env=env,
                    )
                    steps.append(install_step)
                    if install_step["ok"]:
                        steps.append(
                            _run_step(
                                "clean_venv_verify_sample_export",
                                [
                                    vverify,
                                    "examples/sample-ledger/evidence-export.json",
                                    "--public-key",
                                    "examples/sample-ledger/collector_public_key.pem",
                                ],
                                repo_root,
                                env=env,
                            )
                        )
                        steps.append(
                            _run_step(
                                "clean_venv_verify_episteme_ledger",
                                [
                                    vverify,
                                    "site/data/episteme-ledger-export.json",
                                    "--public-key",
                                    "site/data/episteme_public_key.pem",
                                ],
                                repo_root,
                                env=env,
                            )
                        )
                        # Deliberate tamper-detection check on a temp copy of EPISTEME ledger
                        tampered_path = tmp_path / "tampered-episteme-ledger.json"
                        orig_text = (repo_root / "site/data/episteme-ledger-export.json").read_text(encoding="utf-8")
                        tampered_text = orig_text.replace("episteme_campaign", "episteme_TAMPERED", 1)
                        tampered_path.write_text(tampered_text, encoding="utf-8")
                        t0_t = time.monotonic()
                        tproc = subprocess.run(
                            [
                                vverify,
                                str(tampered_path),
                                "--public-key",
                                "site/data/episteme_public_key.pem",
                            ],
                            cwd=str(repo_root),
                            env=env,
                            capture_output=True,
                            text=True,
                            timeout=60,
                        )
                        steps.append(
                            {
                                "step": "clean_venv_tamper_detection_rejection",
                                "ok": tproc.returncode != 0,
                                "expected_nonzero_returncode": tproc.returncode,
                                "duration_seconds": round(time.monotonic() - t0_t, 2),
                                "output_tail": (tproc.stdout + "\n" + tproc.stderr).strip().splitlines()[-8:],
                            }
                        )
                        steps.append(
                            _run_step(
                                "clean_venv_verify_axioma_ledger",
                                [
                                    vverify,
                                    "site/data/axioma-ledger-export.json",
                                    "--public-key",
                                    "site/data/axioma_public_key.pem",
                                ],
                                repo_root,
                                env=env,
                            )
                        )
                        steps.append(
                            _run_step(
                                "clean_venv_verify_aletheia_ii_ledger",
                                [
                                    vverify,
                                    "site/data/aletheia-ii-ledger-export.json",
                                    "--public-key",
                                    "site/data/aletheia_ii_public_key.pem",
                                ],
                                repo_root,
                                env=env,
                            )
                        )
                        steps.append(
                            _run_step(
                                "clean_venv_edx_validate_campaign_o",
                                [
                                    str(venv_dir / "bin" / "estcheck"),
                                    "edx",
                                    "validate",
                                    "site/data/campaign_o_ai_eval.edx.json",
                                ],
                                repo_root,
                                env=env,
                            )
                        )
                        steps.append(
                            _run_step(
                                "clean_venv_verify_theorema_ledger",
                                [
                                    vverify,
                                    "site/data/theorema-ledger-export.json",
                                    "--public-key",
                                    "site/data/theorema_public_key.pem",
                                ],
                                repo_root,
                                env=env,
                            )
                        )
                        steps.append(
                            _run_step(
                                "clean_venv_edx_validate_campaign_v_v02",
                                [
                                    str(venv_dir / "bin" / "estcheck"),
                                    "edx",
                                    "validate",
                                    "site/data/campaign_v_ancestry.edx.json",
                                ],
                                repo_root,
                                env=env,
                            )
                        )
                        steps.append(
                            _run_step(
                                "clean_venv_verify_arche_ledger",
                                [
                                    vverify,
                                    "site/data/arche-ledger-export.json",
                                    "--public-key",
                                    "site/data/arche_public_key.pem",
                                ],
                                repo_root,
                                env=env,
                            )
                        )
                        steps.append(
                            _run_step(
                                "clean_venv_verify_praxis_ledger",
                                [
                                    vverify,
                                    "site/data/praxis-ledger-export.json",
                                    "--public-key",
                                    "site/data/praxis_public_key.pem",
                                ],
                                repo_root,
                                env=env,
                            )
                        )
                        steps.append(
                            _run_step(
                                "clean_venv_verify_anagnorisis_ledger",
                                [
                                    vverify,
                                    "site/data/anagnorisis-ledger-export.json",
                                    "--public-key",
                                    "site/data/anagnorisis_public_key.pem",
                                ],
                                repo_root,
                                env=env,
                            )
                        )
                        steps.append(
                            _run_step(
                                "clean_venv_episteme_schema_cli",
                                [valetheia, "episteme-schema"],
                                repo_root,
                                env=env,
                            )
                        )
    steps.append(
        _run_step(
            "edx_v02_3lang_conformance",
            [sys.executable, "conformance/run_conformance.py"],
            repo_root,
            env=env,
        )
    )
    steps.append(
        _run_step(
            "edbench_v1_eval_suite",
            [sys.executable, "-m", "estcheck.cli", "benchmark", "run", "--split", "eval"],
            repo_root,
            env=env,
        )
    )
    steps.append(
        _run_step(
            "edbench_v2_eval_suite",
            [sys.executable, "-m", "estcheck.cli", "benchmark", "run", "--bench-dir", "benchmarks/edbench-v2", "--split", "eval"],
            repo_root,
            env=env,
        )
    )
    steps.append(
        _run_step(
            "edbench_v3_zero_import_scorer",
            [
                sys.executable,
                "-I",
                "benchmarks/edbench-v3/score_submission.py",
                "--ground-truth",
                "benchmarks/edbench-v3/eval.jsonl",
                "--predictions",
                "benchmarks/edbench-v3/reference_praxis_eval_predictions.jsonl",
            ],
            repo_root,
            env=env,
        )
    )
    steps.append(
        _run_step(
            "praxis_5min_quick_reproduction",
            [sys.executable, "reproduce/praxis_challenge/run_quick_reproduction.py"],
            repo_root,
            env=env,
        )
    )
    steps.append(
        _run_step(
            "anagnorisis_tier1_quick_verify",
            [sys.executable, "reproduce/anagnorisis_tiers/tier1_quick_verify.py"],
            repo_root,
            env=env,
        )
    )
    steps.append(
        _run_step(
            "anagnorisis_tier3_zero_import",
            [sys.executable, "-I", "reproduce/anagnorisis_tiers/tier3_independent_reference.py"],
            repo_root,
            env=env,
        )
    )
    steps.append(
        _run_step(
            "aletheia_ii_tier1_quick_verify",
            [sys.executable, "reproduce/aletheia_ii_tiers/tier1_quick_verify.py"],
            repo_root,
            env=env,
        )
    )
    steps.append(
        _run_step(
            "aletheia_ii_tier2_reconstruction_verify",
            [sys.executable, "reproduce/aletheia_ii_tiers/tier2_reconstruction_verify.py"],
            repo_root,
            env=env,
        )
    )
    steps.append(
        _run_step(
            "aletheia_ii_tier3_zero_import",
            [sys.executable, "-I", "reproduce/aletheia_ii_tiers/tier3_zero_import_meta_reference.py"],
            repo_root,
            env=env,
        )
    )
    steps.append(
        _run_step(
            "ai_rag_and_quickstart_examples",
            [sys.executable, "examples/ai_rag_corroboration/rag_dependency_check.py"],
            repo_root,
            env=env,
        )
    )
    steps.append(
        _run_step(
            "axioma_research_walkthrough",
            [sys.executable, "examples/axioma_research_walkthrough.py"],
            repo_root,
            env=env,
        )
    )
    steps.append(
        _run_step(
            "observatory_offline_integrity_monitor",
            [sys.executable, "ops/maintain_observatory.py", "--offline"],
            repo_root,
            env=env,
        )
    )

    overall_ok = all(s["ok"] for s in steps)
    return {
        "format": "estcheck.local-ci-receipt.v1",
        "executed_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "python_version": sys.version.split()[0],
        "git_branch": branch,
        "git_commit": rev,
        "ok": overall_ok,
        "steps_passed": sum(1 for s in steps if s["ok"]),
        "steps_total": len(steps),
        "built_artifacts": artifacts,
        "steps": steps,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", default=str(Path(__file__).resolve().parent.parent))
    parser.add_argument("--skip-build", action="store_true")
    parser.add_argument("--out", help="Write JSON CI receipt to path")
    args = parser.parse_args()

    res = run_ci_local(Path(args.repo).resolve(), skip_build=args.skip_build)
    txt = json.dumps(res, indent=2)
    if args.out:
        Path(args.out).write_text(txt + "\n", encoding="utf-8")
    print(txt)
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
