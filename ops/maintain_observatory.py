#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Low-Maintenance Autonomous Observatory Integrity, Freshness & Conformance Monitor (v0.8.0).

Operates with bounded compute, bounded network calls, deterministic replay, and fail-closed staging:
1. Checks public data-source reachability & freshness (OpenAlex, Crossref, Europe PMC, arXiv).
2. Verifies SHA-256 integrity of every public dataset in `site/data/public_data_manifest.json`.
3. Offline-verifies all 4 published Ed25519 + RFC 6962 cryptographic ledger exports (aletheia, episteme, axioma, theorema).
4. Validates all published EDX v0.1 & v0.2 JSON-LD bundles AND runs the 3-language (Python/JS/Go) conformance suite.
5. Detects upstream Crossref retraction/EoC/correction notices on sentinel & bundle DOIs and writes
   staged review alerts WITHOUT auto-publishing unvalidated scientific claims (`auto_publish_scientific_claims: false`).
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
    ("theorema", "site/data/theorema-ledger-export.json", "site/data/theorema_public_key.pem"),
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
    headers = {"User-Agent": "EstCheck-Observatory-Monitor/0.8.0 (https://estcheck.com)"}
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
                    "note": "rate_limited_free_ip_pool" if resp.status_code == 429 else None,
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

    from estcheck.aletheia.edx import validate_edx_bundle

    edx_results = []
    for pattern in ("examples/edx/*.edx.json", "site/data/*.edx.json"):
        for fp in sorted(repo_root.glob(pattern)):
            doc = json.loads(fp.read_text(encoding="utf-8"))
            res = validate_edx_bundle(doc)
            edx_results.append(
                {
                    "path": fp.relative_to(repo_root).as_posix(),
                    "edx_version": res.get("edx_version"),
                    "ok": res["ok"],
                    "content_sha256_verified": res["content_sha256_verified"],
                    "evidence_count": res["evidence_count"],
                }
            )

    conf_ok = True
    conf_summary: dict[str, Any] = {"ran": False}
    conf_runner = repo_root / "conformance" / "run_conformance.py"
    if conf_runner.exists():
        p_conf = subprocess.run(
            [sys.executable, str(conf_runner)],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=45,
        )
        if p_conf.returncode == 0:
            parsed_c = json.loads(p_conf.stdout)
            conf_ok = bool(parsed_c.get("all_passed"))
            conf_summary = {
                "ran": True,
                "all_passed": conf_ok,
                "fixtures_passed": parsed_c.get("fixtures_passed"),
                "fixtures_total": parsed_c.get("fixtures_total"),
            }
        else:
            conf_ok = False
            conf_summary = {"ran": True, "all_passed": False, "stderr": p_conf.stderr[:200]}

    return {
        "ok": all(x["ok"] for x in ledger_results) and all(x["ok"] for x in edx_results) and conf_ok,
        "ledgers": ledger_results,
        "edx_bundles": edx_results,
        "edx_v02_3lang_conformance": conf_summary,
    }


def check_retraction_deltas(repo_root: Path, *, max_dois: int = 6, skip_network: bool = False) -> dict[str, Any]:
    """Bounded live Crossref check for retraction/EoC/correction notices on sentinel & bundle DOIs."""
    dois: list[str] = []
    for fp in sorted(repo_root.glob("site/data/*.edx.json")):
        doc = json.loads(fp.read_text(encoding="utf-8"))
        for item in doc.get("evidence_items", []):
            d = item.get("doi")
            if d and d not in dois:
                dois.append(str(d))
            if len(dois) >= max_dois:
                break
    for sentinel in ("10.1056/NEJMoa1200303", "10.1016/S0140-6736(02)11472-3", "10.1056/NEJMoa2021436"):
        if sentinel not in dois and len(dois) < max_dois:
            dois.append(sentinel)

    if skip_network or not dois:
        return {
            "checked_dois": len(dois) if not skip_network else 0,
            "staged_notice_alerts": [],
            "auto_publish_scientific_claims": False,
            "gate_policy": "Staged for validation review only; never auto-published as scientific claims.",
        }

    headers = {"User-Agent": "EstCheck-Observatory-Monitor/0.8.0 (https://estcheck.com)"}
    alerts = []
    checked = 0
    for doi in dois[:max_dois]:
        clean = doi.replace("https://doi.org/", "").strip()
        try:
            r = requests.get(f"https://api.crossref.org/works/{clean}", headers=headers, timeout=10)
            if r.status_code == 200:
                checked += 1
                msg = (r.json() or {}).get("message") or {}
                for upd in msg.get("updated-by") or []:
                    ut = str(upd.get("type") or "").lower()
                    if "retract" in ut or "concern" in ut or "correct" in ut:
                        alerts.append(
                            {
                                "doi": clean,
                                "notice_type": upd.get("type"),
                                "update_doi": upd.get("DOI"),
                                "source": "crossref_updated_by",
                            }
                        )
        except Exception:
            continue
    return {
        "checked_dois": checked,
        "staged_notice_alerts": alerts,
        "auto_publish_scientific_claims": False,
        "gate_policy": "Staged for validation review only; never auto-published as scientific claims.",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="EstCheck Autonomous Observatory Health & Integrity Monitor")
    parser.add_argument("--repo", default=str(Path(__file__).resolve().parent.parent))
    parser.add_argument("--offline", action="store_true", help="Skip live network checks (cryptographic & manifest checks only)")
    parser.add_argument("--max-dois", type=int, default=6, help="Upper bound on live DOI retraction delta queries")
    parser.add_argument("--out", help="Optional JSON receipt output path")
    args = parser.parse_args()

    t0 = time.monotonic()
    repo_root = Path(args.repo).resolve()
    sources = check_public_source_freshness(skip_network=args.offline)
    manifest = verify_manifest_integrity(repo_root)
    crypto = verify_ledgers_and_edx(repo_root)
    deltas = check_retraction_deltas(repo_root, max_dois=args.max_dois, skip_network=args.offline)

    core_sources_ok = all(s["ok"] for s in sources if not (s["source"] == "openalex" and s.get("http_status") == 429))
    all_ok = bool(manifest["ok"] and crypto["ok"] and (args.offline or core_sources_ok))

    report = {
        "schema_version": "estcheck.observatory.maintenance-receipt.v2",
        "executed_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "duration_seconds": round(time.monotonic() - t0, 2),
        "offline_mode": bool(args.offline),
        "auto_publish_scientific_claims": False,
        "ok": all_ok,
        "public_sources": sources,
        "manifest_integrity": manifest,
        "cryptographic_and_edx_integrity": crypto,
        "retraction_delta_staging": deltas,
    }
    txt = json.dumps(report, indent=2) + "\n"
    if args.out:
        Path(args.out).write_text(txt, encoding="utf-8")
    print(txt)
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
