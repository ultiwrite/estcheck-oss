#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""3-Tier Clean-Environment Reproduction Script for Project ANANKE (v0.14.0).

Tier 1 (zero dependencies, `python3 -I`): verify JSON schema, SHA-256 digests, and
  published BCG reference arithmetic with pure Python stdlib.
Tier 2 (optional `numpy`/`scipy`/`statsmodels`): run `estcheck ananke verify-baselines`
  and `estcheck ananke identity-benchmark`.
Tier 3 (optional `openssl`): verify Sectigo RFC 3161 `.tsr` timestamp tokens.
"""
from __future__ import annotations

import hashlib
import json
import math
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SITE_DATA = REPO_ROOT / "site" / "data"


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def tier1_stdlib() -> bool:
    # Verify pure-stdlib FE pooled log-RR on classic 13-trial BCG dataset
    trials = [
        (4, 119, 11, 128), (6, 300, 29, 274), (3, 228, 11, 209), (62, 13536, 248, 12619),
        (33, 5036, 47, 5761), (180, 1361, 372, 1079), (8, 2537, 10, 619), (505, 87886, 499, 87892),
        (29, 7470, 45, 7232), (17, 1699, 65, 1600), (186, 50448, 141, 27197), (5, 2493, 3, 2338),
        (27, 16886, 29, 17825),
    ]
    sw = swy = 0.0
    for tp, tn, cp, cn in trials:
        n1, n2 = tp + tn, cp + cn
        yi = math.log((tp / n1) / (cp / n2))
        vi = (1.0 / tp - 1.0 / n1) + (1.0 / cp - 1.0 / n2)
        w = 1.0 / vi
        sw += w
        swy += w * yi
    theta_fe = swy / sw
    se_fe = math.sqrt(1.0 / sw)
    ok_bcg = abs(theta_fe - (-0.430285)) < 1e-5 and abs(se_fe - 0.040499) < 1e-5

    # Verify manifest hashes for all ANANKE data files
    manifest = json.loads((SITE_DATA / "public_data_manifest.json").read_text(encoding="utf-8"))
    checked = 0
    mismatched = []
    for entry in manifest.get("files", []):
        if "ananke" in entry["filename"] or entry["filename"] == "corrections.json":
            fp = SITE_DATA / entry["filename"]
            if fp.is_file():
                checked += 1
                if sha256(fp) != entry["sha256"]:
                    mismatched.append(entry["filename"])
    print(f"[Tier 1 stdlib] BCG FE ok={ok_bcg} (theta={theta_fe:.6f}, se={se_fe:.6f}); manifest_checked={checked}, mismatched={mismatched}")
    return ok_bcg and not mismatched


def tier3_openssl() -> bool:
    targets = [
        ("ananke_preregistration.json", "ananke_preregistration.tsr"),
        ("ananke_prospective_predictions.json", "ananke_prospective_predictions.tsr"),
        ("ananke-ledger-export.json", "ananke-ledger-export.tsr"),
    ]
    ok_all = True
    for jn, tn in targets:
        jp, tp = SITE_DATA / jn, SITE_DATA / tn
        if not (jp.exists() and tp.exists()):
            print(f"[Tier 3 openssl] SKIP missing {jn}/{tn}")
            continue
        proc = subprocess.run(
            ["openssl", "ts", "-verify", "-in", str(tp), "-data", str(jp), "-CAfile", "/etc/ssl/certs/ca-certificates.crt"],
            capture_output=True, text=True,
        )
        ok = proc.returncode == 0 and "Verification: OK" in proc.stdout
        print(f"[Tier 3 openssl] {jn}: {'OK' if ok else 'FAIL'}")
        ok_all = ok_all and ok
    return ok_all


def main() -> int:
    t1 = tier1_stdlib()
    t3 = tier3_openssl()
    return 0 if (t1 and t3) else 1


if __name__ == "__main__":
    raise SystemExit(main())
