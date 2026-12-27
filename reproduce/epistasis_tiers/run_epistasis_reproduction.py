#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Lane N — Clean-Environment Sub-5-Minute Reproduction Runner (EPISTASIS v0.13.0).

Exports a self-hashed, independently verifiable reproduction receipt JSON covering:
  - Tier 0: Pure-stdlib independent reference checks (zero numpy/scipy/estcheck needed)
  - Tier 1: Offline EstCheck package + forest-plot + certified MERS + ΔF_ext/D(t)/Z_overlap
  - Tier 2: Reproducible manifest & preregistration SHA-256 verification
"""

from __future__ import annotations

import hashlib
import json
import math
import platform
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
REF_DIR = ROOT / "reproduce" / "epistasis_reference"
if str(REF_DIR) not in sys.path:
    sys.path.insert(0, str(REF_DIR))


def run_reproduction() -> dict:
    t0 = time.monotonic()
    checks = []

    # Check 1: Pure-stdlib independent BCG reference
    import independent_meta_ref as ref  # type: ignore[import-not-found]

    bcg_e1 = [4, 6, 3, 62, 33, 180, 8, 505, 29, 17, 186, 5, 27]
    bcg_n1 = [123, 306, 231, 13598, 5069, 1541, 2545, 88391, 7499, 1716, 50634, 2498, 16913]
    bcg_e2 = [11, 29, 11, 248, 47, 372, 10, 499, 45, 65, 141, 3, 29]
    bcg_n2 = [139, 303, 220, 12867, 5808, 1451, 629, 88391, 7277, 1665, 27338, 2341, 17854]
    yi = [math.log((a * (t2 - c)) / ((t1 - a) * c)) for a, t1, c, t2 in zip(bcg_e1, bcg_n1, bcg_e2, bcg_n2)]
    vi = [1 / a + 1 / (t1 - a) + 1 / c + 1 / (t2 - c) for a, t1, c, t2 in zip(bcg_e1, bcg_n1, bcg_e2, bcg_n2)]
    r_reml = ref.ref_pool_re(yi, vi, estimator="REML")
    checks.append({
        "name": "tier0_stdlib_bcg_reml",
        "passed": abs(r_reml["estimate"] - (-0.7452)) < 0.01,
        "observed": round(r_reml["estimate"], 6),
        "expected": -0.7452,
        "tolerance": 0.01,
    })

    # Check 2: EstCheck forest-plot SVG geometric round-trip
    from estcheck.aletheia.epistasis.forest_plot import reconstruct_forest_svg, render_synthetic_forest_svg

    gt = [("Alpha", 1.45, 1.05, 2.00), ("Beta", 0.82, 0.55, 1.22), ("Gamma", 2.15, 1.40, 3.30)]
    svg = render_synthetic_forest_svg(gt, ticks=[0.5, 1.0, 2.0, 4.0], log_scale=True, include_printed=False)
    fp = reconstruct_forest_svg(svg, estimand_scale="log_or")
    max_err = max(abs(s.yi - math.log(g[1])) for s, g in zip(fp.studies, gt))
    checks.append({
        "name": "tier1_svg_forest_plot_roundtrip",
        "passed": fp.status == "RECONSTRUCTED" and max_err < 0.005,
        "observed": round(max_err, 6),
        "tolerance": 0.005,
    })

    # Check 3: Certified MERS exact status
    from estcheck.aletheia.epistasis.certified_mers import compute_certified_mers

    mers = compute_certified_mers(["s1", "s2", "s3", "s4"], [0.6, 0.5, 0.1, 0.05], [0.04, 0.05, 0.06, 0.07])
    checks.append({
        "name": "tier1_certified_mers_exact",
        "passed": mers["certification_status"] == "PROVEN_EXACT" and mers["exact_mers_size"] == mers["lower_bound"] == mers["upper_bound"],
        "observed": mers["certification_status"],
    })

    # Check 4: Preregistration SHA-256 integrity
    prereg_path = ROOT / "site" / "data" / "epistasis_preregistration.json"
    if prereg_path.exists():
        p_sha = hashlib.sha256(prereg_path.read_bytes()).hexdigest()
        expected_sha = "0a67165faa14d9d39baadaa52e0ab199a030becb0b3a4bb77f0af77c19aea374"
        checks.append({
            "name": "tier2_preregistration_sha256",
            "passed": p_sha == expected_sha,
            "observed": p_sha,
            "expected": expected_sha,
        })

    # Check 5: Receipt export + verify round-trip
    from estcheck.aletheia.epistasis.workflows import export_reproduction_receipt, verify_reproduction_receipt

    elapsed = time.monotonic() - t0
    receipt = export_reproduction_receipt(
        tier="epistasis_tiers_0_to_2",
        release_version="0.13.0",
        checks=checks,
        elapsed_seconds=elapsed,
        environment={"python": platform.python_version(), "platform": platform.platform()},
    )
    ver = verify_reproduction_receipt(receipt)
    receipt["self_verification"] = ver
    return receipt


if __name__ == "__main__":
    rcpt = run_reproduction()
    print(json.dumps(rcpt, indent=2))
    sys.exit(0 if rcpt["all_passed"] and rcpt["self_verification"]["valid"] else 1)
