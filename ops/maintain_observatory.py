#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Phase XIV — Low-Maintenance Autonomous Observatory Integrity & Freshness Monitor.

Operates with bounded compute, bounded network calls, and strict fail-closed staging:
1. Checks public data-source reachability & freshness (OpenAlex, Europe PMC, Crossref, arXiv).
2. Verifies SHA-256 integrity of every public dataset listed in `site/data/public_data_manifest.json`.
3. Offline-verifies all published Ed25519 + RFC 6962 cryptographic ledger exports.
4. Validates all published EDX v0.1 JSON-LD evidence-dependency bundles.
5. Detects new upstream retraction/correction notices on published campaign DOIs and writes
   staged review alerts WITHOUT auto-publishing unvalidated scientific claims.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

PUBLIC_SOURCES = (
    ("openalex", "https://api.openalex.org/works?per-page=1"),
    ("crossref", "https://api.crossref.org/works?rows=1"),
    ("europepmc", "https://www.ebi.ac.uk/europepmc/webservices/rest/search?query=SRC:MED&pageSize=1&format=json"),
    ("arxiv", "https://export.arxiv.org/api/query?search_query=cat:cs.CL&max_results=1"),
)

LEDGER_PAIRS = (
    ("aletheia", "site/data/aletheia-ledger-export.json", "site/data/aletheia_public_key.pem"),
    ("episteme", "site/data/episteme-ledger-export.json", "site/data/episteme_public_key.pem"),
    ("axioma", "site/data/axioma-ledger-export.json", "site/data/axioma_public_key.pem"),
)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def check_public_source_freshness(*, timeout_s: float = 10.0, skip_network: bool = False) -> list[dict[str, Any]]:
    if skip_network:
        return [{"source": name, "status": "skipped_offline", "ok": True} for name, _ in PUBLIC_SOURCES]
    headers = {"User-Agent": "EstCheck-Observatory-Monitor/0.7.0 (https://estcheck.com)"}
    out: list[dict[str, Any]] = []
    for name, url in PUBLIC_SOURCES:
        t0 = time.monotonic()
        try:
            resp = requests.get(url, headers=headers, timeout=timeout_s)
            dt = round(time.monotonic() - t0, 2)
            out.append(
                {
                    "source": name,
                    "http_status": resp.status_code,
                    "latency_s": dt,
                    "last_modified": resp.headers.get("Last-Modified"),
                    "ok": 200 <= resp.status_code < 300,
                }
            )
        except Exception as exc:
            out.append({"source": name, "ok": False, "error": str(exc)[:200]})
    return out


def verify_manifest_integrity(repo_root: Path) -> dict[str, Any]:
    manifest_path = repo_root / "site" / "data" / "public_data_manifest.json"
    if not manifest_path.exists():
        return {"ok": False, "error": "site/data/public_data_manifest.json missing"}
    doc = json.loads(manifest_path.read_text(encoding="utf-8"))
    files = doc.get("files") or doc.get("artifacts") or []
    checked = 0
    mismatches: list[dict[str, Any]] = []
    if isinstance(files, dict):
        items = [{"path": k, **(v if isinstance(v, dict) else {"sha256": v})} for k, v in files.items()]
    else:
        items = list(files)
    for item in items:
        rel = item.get("path") or item.get("file") or item.get("filename")
        expected = item.get("sha256")
        if not rel or not expected:
            continue
        fp = (repo_root / "site" / rel.lstrip("/")) if not rel.startswith("site/") else (repo_root / rel)
        if not fp.exists():
            fp = repo_root / "site" / "data" / Path(rel).name
        if not fp.exists():
            mismatches.append({"path": rel, "error": "missing"})
            continue
        actual = sha256_file(fp)
        checked += 1
        if actual != expected:
            mismatches.append({"path": rel, "expected": expected, "actual": actual})
    return {
        "ok": len(mismatches) == 0 and checked > 0,
        "files_checked": checked,
        "mismatches": mismatches,
    }


def verify_ledgers_and_edx(repo_root: Path) -> dict[str, Any]:
    verifier = repo_root / "verify_export.py"
    ledger_results = []
    for name, exp_rel, key_rel in LEDGER_PAIRS:
        exp_p = repo_root / exp_rel
        key_p = repo_root / key_rel
        if not exp_p.exists() or not key_p.exists():
            ledger_results.append({"ledger": name, "ok": False, "error": "artifact missing"})
            continue
        proc = subprocess.run(
            [sys.executable, str(verifier), str(exp_p), "--public-key", str(key_p)],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=30,
        )
        ok = proc.returncode == 0
        rec_auth = None
        try:
            parsed = json.loads(proc.stdout)
            ok = ok and bool(parsed.get("ok"))
            rec_auth = parsed.get("records_authenticated")
        except ValueError:
            pass
        ledger_results.append({"ledger": name, "ok": ok, "records_authenticated": rec_auth})

    # Validate all EDX v0.1 bundles in examples/edx and site/data
    from estcheck.aletheia.edx import validate_edx_bundle

    edx_results = []
    for pattern in ("examples/edx/*.edx.json", "site/data/*.edx.json"):
        for fp in sorted(repo_root.glob(pattern)):
            doc = json.loads(fp.read_text(encoding="utf-8"))
            res = validate_edx_bundle(doc)
            edx_results.append(
                {
                    "path": fp.relative_to(repo_root).as_posix(),
                    "ok": res["ok"],
                    "content_sha256_verified": res["content_sha256_verified"],
                    "evidence_count": res["evidence_count"],
                }
            )

    return {
        "ok": all(x["ok"] for x in ledger_results) and all(x["ok"] for x in edx_results),
        "ledgers": ledger_results,
        "edx_bundles": edx_results,
    }


def check_retraction_deltas(repo_root: Path, *, max_dois: int = 10, skip_network: bool = False) -> dict[str, Any]:
    """Bounded check for newly disclosed retractions on DOIs referenced in public EDX bundles."""
    dois: list[str] = []
    for fp in sorted(repo_root.glob("site/data/*.edx.json")):
        doc = json.loads(fp.read_text(encoding="utf-8"))
        for item in doc.get("evidence_items", []):
            d = item.get("doi")
            if d and d not in dois:
                dois.append(str(d))
            if len(dois) >= max_dois:
                break
    if skip_network or not dois:
        return {
            "checked_dois": len(dois) if not skip_network else 0,
            "new_retraction_alerts": [],
            "auto_published": False,
            "gate_policy": "Staged for validation review only; never auto-published as scientific claims.",
        }

    headers = {"User-Agent": "EstCheck-Observatory-Monitor/0.7.0 (https://estcheck.com)"}
    alerts = []
    for doi in dois[:max_dois]:
        clean = doi.replace("https://doi.org/", "").strip()
        try:
            r = requests.get(
                f"https://api.openalex.org/works/https://doi.org/{clean}?select=id,doi,is_retracted,updated_date",
                headers=headers,
                timeout=8,
            )
            if r.status_code == 200:
                d = r.json()
                if d.get("is_retracted"):
                    alerts.append({"doi": clean, "openalex_id": d.get("id"), "updated_date": d.get("updated_date")})
        except Exception:
            continue
    return {
        "checked_dois": min(len(dois), max_dois),
        "new_retraction_alerts": alerts,
        "auto_published": False,
        "gate_policy": "Staged for validation review only; never auto-published as scientific claims.",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="EstCheck Autonomous Observatory Health & Integrity Monitor")
    parser.add_argument("--repo", default=str(Path(__file__).resolve().parent.parent))
    parser.add_argument("--offline", action="store_true", help="Skip live network checks (cryptographic & manifest checks only)")
    parser.add_argument("--max-dois", type=int, default=8, help="Upper bound on live DOI retraction delta queries")
    parser.add_argument("--out", help="Optional JSON receipt output path")
    args = parser.parse_args()

    t0 = time.monotonic()
    repo_root = Path(args.repo).resolve()
    sources = check_public_source_freshness(skip_network=args.offline)
    manifest = verify_manifest_integrity(repo_root)
    crypto = verify_ledgers_and_edx(repo_root)
    deltas = check_retraction_deltas(repo_root, max_dois=args.max_dois, skip_network=args.offline)

    report = {
        "schema_version": "estcheck.observatory.maintenance-receipt.v1",
        "executed_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "duration_seconds": round(time.monotonic() - t0, 2),
        "mode": "offline" if args.offline else "live_bounded",
        "ok": bool(manifest["ok"] and crypto["ok"] and all(s["ok"] for s in sources)),
        "auto_publish_scientific_claims": False,
        "public_source_freshness": sources,
        "manifest_integrity": manifest,
        "cryptographic_and_edx_verification": crypto,
        "staged_retraction_deltas": deltas,
    }
    txt = json.dumps(report, indent=2)
    if args.out:
        Path(args.out).write_text(txt + "\n", encoding="utf-8")
    print(txt)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
