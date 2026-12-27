#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Tier 1 — Quick Verification of EstCheck v0.12.0 ALETHEIA II artifacts & hashes."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    prereg = REPO_ROOT / "site/data/aletheia_ii_preregistration.json"
    prereg_tsr = REPO_ROOT / "site/data/aletheia_ii_preregistration.tsr"
    research = REPO_ROOT / "site/data/aletheia_ii_research.json"
    recons = REPO_ROOT / "site/data/aletheia_ii_reconstructions.json"
    snaps = REPO_ROOT / "site/data/aletheia_ii_temporal_snapshots.json"
    edb5 = REPO_ROOT / "site/data/edbench_v5_results.json"

    checks = {}
    for p in (prereg, prereg_tsr, research, recons, snaps, edb5):
        checks[p.name] = {"exists": p.exists(), "bytes": p.stat().st_size if p.exists() else 0}

    prereg_sha = hashlib.sha256(prereg.read_bytes()).hexdigest() if prereg.exists() else ""
    res_doc = json.loads(research.read_text()) if research.exists() else {}
    sha_match = prereg_sha == res_doc.get("preregistration_sha256", "")

    out = {
        "tier": 1,
        "preregistration_sha256": prereg_sha,
        "preregistration_sha_matches_research": sha_match,
        "checks": checks,
        "ok": all(v["exists"] and v["bytes"] > 0 for v in checks.values()) and sha_match,
    }
    print(json.dumps(out, indent=2))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
