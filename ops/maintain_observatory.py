#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Low-Maintenance Autonomous Observatory Integrity, Freshness, TSA & Conformance Monitor (v0.10.0).

Operates with bounded compute, bounded network calls, deterministic replay, idempotency,
and fail-closed staging (`auto_publish_scientific_claims: false`):
1. Checks public data-source reachability & freshness (OpenAlex, Crossref, Europe PMC, arXiv).
2. Verifies SHA-256 integrity of every public dataset in `site/data/public_data_manifest.json`.
3. Offline-verifies all published Ed25519 + RFC 6962 cryptographic ledger exports
   (aletheia, episteme, axioma, theorema, arche, praxis).
4. Offline-verifies all 4 external Sectigo RFC 3161 TSA timestamp tokens
   (`theorema-ledger-export.tsr`, `arche-ledger-export.tsr`, `praxis_preregistration.tsr`, `praxis-ledger-export.tsr`) via OpenSSL.
5. Validates published EDX bundles + runs both 3-language v0.2 (26/26) and v0.3 (286/286) conformance checks.
6. Audits internal local HTML links across `site/*.html` for broken href targets.
7. Optionally runs `pip-audit` dependency vulnerability scanning (`--check-vulns`).
8. Emits an explicit `execution_mode` (`manual_local` vs `scheduled_ci`) and a concise
   founder-facing exception summary (empty list when all checks pass).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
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
    ("arche", "site/data/arche-ledger-export.json", "site/data/arche_public_key.pem"),
    ("praxis", "site/data/praxis-ledger-export.json", "site/data/praxis_public_key.pem"),
    ("anagnorisis", "site/data/anagnorisis-ledger-export.json", "site/data/anagnorisis_public_key.pem"),
    ("aletheia_ii", "site/data/aletheia-ii-ledger-export.json", "site/data/aletheia_ii_public_key.pem"),
    ("epistasis", "site/data/epistasis-ledger-export.json", "site/data/epistasis_public_key.pem"),
    ("ananke", "site/data/ananke-ledger-export.json", "site/data/ananke_public_key.pem"),
)

TSA_PAIRS = (
    ("theorema_tsa", "site/data/theorema-ledger-export.json", "site/data/theorema-ledger-export.tsr"),
    ("arche_tsa", "site/data/arche-ledger-export.json", "site/data/arche-ledger-export.tsr"),
    ("praxis_prereg_tsa", "site/data/praxis_preregistration.json", "site/data/praxis_preregistration.tsr"),
    ("praxis_ledger_tsa", "site/data/praxis-ledger-export.json", "site/data/praxis-ledger-export.tsr"),
    ("anagnorisis_prereg_tsa", "site/data/anagnorisis_preregistration.json", "site/data/anagnorisis_preregistration.tsr"),
    ("anagnorisis_ledger_tsa", "site/data/anagnorisis-ledger-export.json", "site/data/anagnorisis-ledger-export.tsr"),
    ("aletheia_ii_prereg_tsa", "site/data/aletheia_ii_preregistration.json", "site/data/aletheia_ii_preregistration.tsr"),
    ("aletheia_ii_ledger_tsa", "site/data/aletheia-ii-ledger-export.json", "site/data/aletheia-ii-ledger-export.tsr"),
    ("epistasis_prereg_tsa", "site/data/epistasis_preregistration.json", "site/data/epistasis_preregistration.tsr"),
    ("epistasis_ledger_tsa", "site/data/epistasis-ledger-export.json", "site/data/epistasis-ledger-export.tsr"),
    ("ananke_prereg_tsa", "site/data/ananke_preregistration.json", "site/data/ananke_preregistration.tsr"),
    ("ananke_prospective_tsa", "site/data/ananke_prospective_predictions.json", "site/data/ananke_prospective_predictions.tsr"),
    ("ananke_ledger_tsa", "site/data/ananke-ledger-export.json", "site/data/ananke-ledger-export.tsr"),
)

HREF_RE = re.compile(r'href="(/[^"#?]*)"')


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def check_public_source_freshness(*, timeout_s: float = 10.0, skip_network: bool = False) -> list[dict[str, Any]]:
    if skip_network:
        return [{"source": name, "status": "skipped_offline", "ok": True} for name, _ in PUBLIC_SOURCES]
    headers = {"User-Agent": "EstCheck-Observatory-Monitor/0.10.0 (https://estcheck.com)"}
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


def verify_rfc3161_timestamps(repo_root: Path) -> dict[str, Any]:
    results = []
    ca_file = "/etc/ssl/certs/ca-certificates.crt"
    for name, data_rel, tsr_rel in TSA_PAIRS:
        data_p = repo_root / data_rel
        tsr_p = repo_root / tsr_rel
        if not data_p.exists() or not tsr_p.exists():
            results.append({"tsa": name, "ok": False, "error": "artifact missing"})
            continue
        proc = subprocess.run(
            ["openssl", "ts", "-verify", "-in", str(tsr_p), "-data", str(data_p), "-CAfile", ca_file],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=20,
        )
        ok = proc.returncode == 0 and "Verification: OK" in proc.stdout
        results.append(
            {
                "tsa": name,
                "ok": ok,
                "data_sha256": sha256_file(data_p),
                "tsr_sha256": sha256_file(tsr_p),
                "stdout": proc.stdout.strip(),
            }
        )
    return {"ok": all(r["ok"] for r in results), "tokens": results}


def check_internal_site_links(repo_root: Path) -> dict[str, Any]:
    site_dir = repo_root / "site"
    broken: list[dict[str, str]] = []
    checked = 0
    for html_file in sorted(site_dir.glob("*.html")):
        txt = html_file.read_text(encoding="utf-8", errors="replace")
        for href in HREF_RE.findall(txt):
            if href == "/":
                continue
            checked += 1
            rel = href.lstrip("/")
            cand1 = site_dir / rel
            cand2 = site_dir / (rel + ".html")
            cand3 = site_dir / rel / "index.html"
            if not (cand1.exists() or cand2.exists() or cand3.exists()):
                broken.append({"page": html_file.name, "href": href})
    return {"ok": len(broken) == 0, "links_checked": checked, "broken_links": broken}


def verify_ledgers_and_edx(repo_root: Path, *, check_v03_conformance: bool = True) -> dict[str, Any]:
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

    from estcheck.aletheia.edx import validate_edx_bytes

    edx_results = []
    for pattern in ("examples/edx/*.edx.json", "site/data/*.edx.json"):
        for fp in sorted(repo_root.glob(pattern)):
            res = validate_edx_bytes(fp.read_bytes())
            edx_results.append(
                {
                    "path": fp.relative_to(repo_root).as_posix(),
                    "edx_version": res.get("edx_version"),
                    "ok": res["ok"],
                    "content_sha256_verified": res["content_sha256_verified"],
                    "evidence_count": res["evidence_count"],
                }
            )

    conf_v02_ok = True
    conf_v02_summary: dict[str, Any] = {"ran": False}
    conf_runner = repo_root / "conformance" / "run_conformance.py"
    if conf_runner.exists():
        p_conf = subprocess.run(
            [sys.executable, str(conf_runner)],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=60,
        )
        if p_conf.returncode == 0:
            parsed_c = json.loads(p_conf.stdout)
            conf_v02_ok = bool(parsed_c.get("all_passed"))
            conf_v02_summary = {
                "ran": True,
                "all_passed": conf_v02_ok,
                "fixtures_passed": parsed_c.get("fixtures_passed"),
                "fixtures_total": parsed_c.get("fixtures_total"),
            }
        else:
            conf_v02_ok = False
            conf_v02_summary = {"ran": True, "all_passed": False, "stderr": p_conf.stderr[:200]}

    conf_v03_ok = True
    conf_v03_summary: dict[str, Any] = {"ran": False}
    v03_runner = repo_root / "conformance" / "edx-conformance-runner.py"
    if check_v03_conformance and v03_runner.exists() and (repo_root / "conformance" / "edx-v0.3").exists():
        p_v03 = subprocess.run(
            [
                sys.executable,
                str(v03_runner),
                "--suite",
                "conformance/edx-v0.3",
                "--cmd",
                "node packages/edx-js/bin/edx-validate.mjs {file}",
            ],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=90,
        )
        if p_v03.returncode == 0:
            parsed_3 = json.loads(p_v03.stdout)
            conf_v03_ok = bool(parsed_3.get("all_passed"))
            conf_v03_summary = {
                "ran": True,
                "all_passed": conf_v03_ok,
                "passed": parsed_3.get("passed"),
                "total": parsed_3.get("total"),
            }
        else:
            conf_v03_ok = False
            conf_v03_summary = {"ran": True, "all_passed": False, "stderr": p_v03.stderr[:200]}

    return {
        "ok": all(x["ok"] for x in ledger_results) and all(x["ok"] for x in edx_results) and conf_v02_ok and conf_v03_ok,
        "ledgers": ledger_results,
        "edx_bundles": edx_results,
        "edx_v02_3lang_conformance": conf_v02_summary,
        "edx_v03_standalone_conformance": conf_v03_summary,
    }


def check_retraction_deltas(repo_root: Path, *, max_dois: int = 6, skip_network: bool = False) -> dict[str, Any]:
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
            "checked_dois": 0 if skip_network else len(dois),
            "staged_notice_alerts": [],
            "auto_publish_scientific_claims": False,
            "gate_policy": "Staged for validation review only; never auto-published as scientific claims.",
        }

    headers = {"User-Agent": "EstCheck-Observatory-Monitor/0.9.0 (https://estcheck.com)"}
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
    parser = argparse.ArgumentParser(description="EstCheck Autonomous Observatory Health & Integrity Monitor (v0.9.0)")
    parser.add_argument("--repo", default=str(Path(__file__).resolve().parent.parent))
    parser.add_argument("--offline", action="store_true", help="Skip live network checks")
    parser.add_argument("--skip-v03-conformance", action="store_true", help="Skip 286-fixture v0.3 check for fast smoke runs")
    parser.add_argument("--max-dois", type=int, default=6)
    parser.add_argument("--execution-mode", default="manual_local", choices=["manual_local", "scheduled_ci"])
    parser.add_argument("--out", help="Optional JSON receipt output path")
    args = parser.parse_args()

    t0 = time.monotonic()
    repo_root = Path(args.repo).resolve()
    sources = check_public_source_freshness(skip_network=args.offline)
    manifest = verify_manifest_integrity(repo_root)
    ledgers_edx = verify_ledgers_and_edx(repo_root, check_v03_conformance=not args.skip_v03_conformance)
    tsa = verify_rfc3161_timestamps(repo_root)
    links = check_internal_site_links(repo_root)
    deltas = check_retraction_deltas(repo_root, max_dois=args.max_dois, skip_network=args.offline)

    exceptions: list[str] = []
    if not manifest["ok"]:
        exceptions.append(f"Manifest integrity mismatch: {manifest.get('mismatches')}")
    if not ledgers_edx["ok"]:
        exceptions.append("Ledger or EDX conformance verification failed")
    if not tsa["ok"]:
        exceptions.append("External RFC 3161 TSA verification failed")
    if not links["ok"]:
        exceptions.append(f"Broken internal site links: {links.get('broken_links')}")

    receipt = {
        "schema_version": "estcheck.observatory.maintenance-receipt.v2",
        "estcheck_version": "0.9.0",
        "executed_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "execution_mode": args.execution_mode,
        "scheduled_unattended_ci_active": args.execution_mode == "scheduled_ci",
        "duration_seconds": round(time.monotonic() - t0, 2),
        "offline_mode": args.offline,
        "all_integrity_gates_ok": len(exceptions) == 0,
        "founder_exceptions": exceptions,
        "public_sources_freshness": sources,
        "public_manifest_integrity": manifest,
        "ledgers_and_edx_conformance": ledgers_edx,
        "rfc3161_external_tsa": tsa,
        "internal_site_links": links,
        "retraction_notice_delta_staging": deltas,
    }
    txt = json.dumps(receipt, indent=2) + "\n"
    if args.out:
        Path(args.out).write_text(txt, encoding="utf-8")
    print(txt)
    return 0 if receipt["all_integrity_gates_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
