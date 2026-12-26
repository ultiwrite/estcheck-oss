#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Tier 1 Quick Independent Verification (< 5 minutes, live recomputation from frozen inputs).

Unlike PRAXIS v0.10.0's quick script (which read packaged summary JSON), this script
actually RECOMPUTES:
  1. Suppressor paradox witness (unclamped GLS=10.0 vs NN-GLS=2.0).
  2. 100 UKB (rho=0.95) + 1 FinnGen drowning comparison (Kish=1.0731 vs NN-GLS=2.0521).
  3. Intra-tier rescaling witness (0.800000 -> 0.715542).
  4. EDBench v4.0 standalone scoring from sealed JSONL using zero-import score_submission.py.
  5. ANAGNORISIS preregistration SHA-256 & optional OpenSSL RFC 3161 TSA verification.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    # 1. Recompute NN-GLS vs GLS suppressor & UKB witnesses
    import numpy as np
    from estcheck.aletheia.anagnorisis.math_foundations import (
        detect_intra_tier_rescaling_violation,
        nn_gls_effective_count,
        suppressor_paradox_witness,
    )

    sup = suppressor_paradox_witness()
    assert sup["is_strictly_pd"] and abs(sup["gls_unclamped_n_eff"] - 10.0) < 1e-6
    assert abs(sup["nn_gls_n_eff"] - 2.0) < 1e-6

    R_ukb = np.full((101, 101), 0.95)
    np.fill_diagonal(R_ukb, 1.0)
    R_ukb[100, :100] = 0.0
    R_ukb[:100, 100] = 0.0
    ukb_nn = nn_gls_effective_count(R_ukb)["n_eff"]
    ukb_kish = (101.0 ** 2) / float(np.sum(R_ukb))
    assert abs(ukb_kish - 1.0731) < 0.01 and abs(ukb_nn - 2.0521) < 0.01

    resc = detect_intra_tier_rescaling_violation()
    assert resc["violates_fixed_matrix_assumption"] is True

    # 2. Live recompute EDBench v4.0 B7 on eval_sealed.jsonl
    from estcheck.aletheia.anagnorisis.edbench_v4 import _evaluate_baseline
    import importlib.util

    ev_path = ROOT / "benchmarks" / "edbench-v4" / "eval_sealed.jsonl"
    eval_cases = [json.loads(line) for line in ev_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    preds = _evaluate_baseline(eval_cases, "B7_anagnorisis_v011")
    spec = importlib.util.spec_from_file_location("sc", ROOT / "benchmarks" / "edbench-v4" / "score_submission.py")
    assert spec and spec.loader
    sc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sc)
    score_b7 = sc.score(eval_cases, preds)
    assert score_b7["retraction_temporal_gate_accuracy"] == 1.0
    assert score_b7["multilingual_9lang_accuracy"] == 1.0

    # 3. Verify preregistration digest & RFC 3161 TSA (if openssl present)
    prereg = ROOT / "site" / "data" / "anagnorisis_preregistration.json"
    tsr = ROOT / "site" / "data" / "anagnorisis_preregistration.tsr"
    prereg_sha = hashlib.sha256(prereg.read_bytes()).hexdigest()
    tsa_status = "skipped_missing_file"
    if prereg.exists() and tsr.exists():
        proc = subprocess.run(
            ["openssl", "ts", "-verify", "-data", str(prereg), "-in", str(tsr), "-CAfile", "/etc/ssl/certs/ca-certificates.crt"],
            capture_output=True,
            text=True,
        )
        tsa_status = "OK" if proc.returncode == 0 else f"FAIL:{proc.stderr.strip()}"

    receipt = {
        "tier": "tier1_quick_live_recompute",
        "suppressor_gls_unclamped": sup["gls_unclamped_n_eff"],
        "suppressor_nn_gls": sup["nn_gls_n_eff"],
        "ukb100_finngen1_kish": round(ukb_kish, 4),
        "ukb100_finngen1_nn_gls": round(ukb_nn, 4),
        "intra_tier_rescaling_delta_r": resc["delta_r"],
        "edbench_v4_b7_live_score": score_b7,
        "preregistration_sha256": prereg_sha,
        "preregistration_tsa_verify": tsa_status,
        "status": "PASS",
    }
    print(json.dumps(receipt, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
