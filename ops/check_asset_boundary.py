#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Automated open-source asset-boundary and repository hygiene checker.

Runs locally or in CI before commits and releases to enforce EstCheck's
public repository boundaries:
1. No private keys committed to Git
2. No SQLite databases tracked in the open-source repository
3. No leaked local workstation user paths in docs
4. No private internal operational identifiers or credentials leaked
5. Synthetic sample evidence pack and sample ledger export verify offline

Exit codes: 0 all checks passed, 1 one or more checks failed.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

PRIVATE_KEY_HEADER_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
LOCAL_PATH_PATTERNS = (
    re.compile(r"C:\\\\?Users\\\\?", re.IGNORECASE),
    re.compile(r"(?<![A-Za-z0-9_.-])/Users/[A-Za-z0-9_.-]+"),
    re.compile(r"(?<![A-Za-z0-9_.-])/home/antigravity"),
    re.compile(r"\.gemini[/\\]antigravity", re.IGNORECASE),
)
SECRET_AND_CONFIG_PATTERNS = (
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\b(?:sk|rk)_live_[A-Za-z0-9]{16,}\b"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}"),
    re.compile(r'database_id\s*=\s*"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"', re.IGNORECASE),
)
PROPRIETARY_IP_PATTERNS = (
    re.compile(r"\bNOESIS\b", re.IGNORECASE),
    re.compile(r"\bSAASPOCALYPSE\b", re.IGNORECASE),
    re.compile(r"saaspocalypse-os\.ultiwrite", re.IGNORECASE),
    re.compile(r"\bmerchant_lake\b", re.IGNORECASE),
)
ALLOWED_TRACKED_DATABASES: frozenset[str] = frozenset()
DB_SUFFIXES = (".db", ".sqlite", ".sqlite3", ".duckdb")
DISALLOWED_RAW_MIRRORS = ("retraction_watch.csv",)


def _git_tracked_files(repo_root: Path) -> list[str]:
    if (repo_root / ".git").exists():
        proc = subprocess.run(
            ["git", "ls-files"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            check=True,
        )
        return [line.strip().replace("\\", "/") for line in proc.stdout.splitlines() if line.strip()]
    out = []
    for p in sorted(repo_root.rglob("*")):
        if not p.is_file():
            continue
        if any(part in (".git", "__pycache__", ".venv", "venv") for part in p.parts):
            continue
        out.append(p.relative_to(repo_root).as_posix())
    return out


def scan_private_key_headers(
    root: Path,
    rel_paths: list[str],
    *,
    exclude_prefixes: tuple[str, ...] = ("tests/",),
    exclude_exact: frozenset[str] = frozenset({"ops/check_asset_boundary.py"}),
) -> list[dict]:
    """Return any files matching PEM private key headers."""
    findings = []
    for rel in rel_paths:
        norm = rel.replace("\\", "/")
        if norm in exclude_exact or any(norm.startswith(p) for p in exclude_prefixes):
            continue
        fp = root / norm
        if not fp.is_file():
            continue
        try:
            raw = fp.read_bytes()
        except OSError:
            continue
        if b"\x00" in raw[:4096]:
            continue
        text = raw.decode("utf-8", errors="ignore")
        for match in PRIVATE_KEY_HEADER_RE.finditer(text):
            line_no = text.count("\n", 0, match.start()) + 1
            findings.append({"path": norm, "line": line_no, "header": match.group(0)})
    return findings


def check_tracked_databases(
    rel_paths: list[str],
    *,
    allowed: frozenset[str] = ALLOWED_TRACKED_DATABASES,
) -> list[str]:
    """Return any tracked database paths not in the explicit allowlist."""
    disallowed = []
    for rel in rel_paths:
        norm = rel.replace("\\", "/")
        if any(norm.lower().endswith(ext) for ext in DB_SUFFIXES) and norm not in allowed:
            disallowed.append(norm)
    return sorted(disallowed)


# Immutable RFC 3161 TSA-stamped files pinned by exact SHA-256 so modifying a single byte
# breaks the allowlist and triggers failure. Only non-secret local cache directory references
# frozen prior to acquisition are eligible.
IMMUTABLE_TSA_LOCAL_PATH_SHA256: dict[str, str] = {
    "site/data/epistasis_preregistration.json": "0a67165faa14d9d39baadaa52e0ab199a030becb0b3a4bb77f0af77c19aea374",
}


def scan_local_path_leaks(
    root: Path,
    rel_paths: list[str],
    *,
    prefixes: tuple[str, ...] = ("docs/", "site/data/"),
    exclude_prefixes: tuple[str, ...] = ("docs/test-reports/",),
    suffixes: tuple[str, ...] = (".md", ".json"),
) -> list[dict]:
    """Return local workstation path leaks in tracked docs and public site data (.md/.json)."""
    import hashlib

    findings = []
    for rel in rel_paths:
        norm = rel.replace("\\", "/")
        if not any(norm.startswith(p) for p in prefixes):
            continue
        if any(norm.startswith(p) for p in exclude_prefixes):
            continue
        if not any(norm.lower().endswith(s) for s in suffixes):
            continue
        fp = root / norm
        if not fp.is_file():
            continue
        pinned_sha = IMMUTABLE_TSA_LOCAL_PATH_SHA256.get(norm)
        if pinned_sha and hashlib.sha256(fp.read_bytes()).hexdigest() == pinned_sha:
            continue
        text = fp.read_text(encoding="utf-8", errors="ignore")
        for idx, line in enumerate(text.splitlines(), start=1):
            for pat in LOCAL_PATH_PATTERNS:
                if pat.search(line):
                    findings.append({"path": norm, "line": idx, "pattern": pat.pattern})
                    break
    return findings


def scan_secrets_and_live_ids(
    root: Path,
    rel_paths: list[str],
    *,
    exclude_prefixes: tuple[str, ...] = ("tests/",),
    exclude_exact: frozenset[str] = frozenset({"ops/check_asset_boundary.py"}),
) -> list[dict]:
    """Return any occurrences of live secret tokens or non-placeholder database UUIDs."""
    findings = []
    for rel in rel_paths:
        norm = rel.replace("\\", "/")
        if norm in exclude_exact or any(norm.startswith(p) for p in exclude_prefixes):
            continue
        fp = root / norm
        if not fp.is_file():
            continue
        try:
            raw = fp.read_bytes()
        except OSError:
            continue
        if b"\x00" in raw[:4096]:
            continue
        text = raw.decode("utf-8", errors="ignore")
        for idx, line in enumerate(text.splitlines(), start=1):
            for pat in SECRET_AND_CONFIG_PATTERNS:
                if pat.search(line):
                    findings.append({"path": norm, "line": idx, "pattern": pat.pattern})
                    break
    return findings


def verify_synthetic_samples(repo_root: Path) -> dict:
    """Verify the bundled synthetic sample pack and sample ledger export offline."""
    checks: dict[str, dict] = {}
    pack_dir = repo_root / "offers" / "samples" / "estcheck-pack"
    pack_verifier = pack_dir / "verify.py"
    if pack_verifier.is_file():
        proc = subprocess.run(
            [sys.executable, str(pack_verifier), "--json"],
            cwd=str(pack_dir),
            capture_output=True,
            text=True,
            timeout=30,
        )
        ok_pack = proc.returncode == 0
        try:
            parsed = json.loads(proc.stdout)
            ok_pack = ok_pack and bool(parsed.get("ok"))
        except ValueError:
            parsed = {"raw": (proc.stdout + proc.stderr)[-400:]}
        checks["synthetic_evidence_pack"] = {"ok": ok_pack, "detail": parsed.get("status") if isinstance(parsed, dict) else None}
    else:
        checks["synthetic_evidence_pack"] = {"ok": False, "reason": "offers/samples/estcheck-pack/verify.py missing"}

    sample_export = repo_root / "examples" / "sample-ledger" / "evidence-export.json"
    sample_pub = repo_root / "examples" / "sample-ledger" / "collector_public_key.pem"
    verifier = repo_root / "verify_export.py"
    if sample_export.is_file() and sample_pub.is_file() and verifier.is_file():
        proc = subprocess.run(
            [sys.executable, str(verifier), str(sample_export), "--public-key", str(sample_pub)],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=30,
        )
        ok_exp = proc.returncode == 0
        try:
            parsed = json.loads(proc.stdout)
            ok_exp = ok_exp and bool(parsed.get("ok"))
        except ValueError:
            parsed = {"raw": (proc.stdout + proc.stderr)[-400:]}
        checks["synthetic_sample_ledger_export"] = {
            "ok": ok_exp,
            "records_authenticated": parsed.get("records_authenticated") if isinstance(parsed, dict) else None,
        }
    else:
        checks["synthetic_sample_ledger_export"] = {"ok": False, "reason": "examples/sample-ledger artifacts missing"}

    return {"ok": all(c["ok"] for c in checks.values()), "samples": checks}


def scan_proprietary_ip_boundaries(
    root: Path,
    rel_paths: list[str],
    *,
    exclude_exact: frozenset[str] = frozenset({"ops/check_asset_boundary.py"}),
) -> list[dict]:
    """Ensure zero Ultiwrite proprietary IP symbols or disallowed raw dataset mirrors exist."""
    findings = []
    for rel in rel_paths:
        norm = rel.replace("\\", "/")
        if norm in exclude_exact:
            continue
        if any(norm.lower().endswith(m) for m in DISALLOWED_RAW_MIRRORS):
            findings.append({"path": norm, "line": 0, "pattern": "disallowed_raw_mirror"})
            continue
        fp = root / norm
        if not fp.is_file():
            continue
        try:
            raw = fp.read_bytes()
        except OSError:
            continue
        if b"\x00" in raw[:4096]:
            continue
        text = raw.decode("utf-8", errors="ignore")
        for idx, line in enumerate(text.splitlines(), start=1):
            for pat in PROPRIETARY_IP_PATTERNS:
                if pat.search(line):
                    findings.append({"path": norm, "line": idx, "pattern": pat.pattern})
                    break
    return findings


def scan_full_git_history(repo_root: Path) -> dict:
    """Scan EVERY reachable Git blob across all commits for secrets, private keys, DBs, and proprietary IP."""
    if not (repo_root / ".git").exists():
        return {"ok": True, "skipped": "no .git directory"}
    rev = subprocess.run(
        ["git", "rev-list", "--all", "--objects"],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=True,
    )
    blobs_scanned = 0
    ip_hits = []
    key_hits = []
    secret_hits = []
    db_hits = []
    for line in rev.stdout.splitlines():
        parts = line.split(" ", 1)
        if len(parts) < 2:
            continue
        oid, path = parts[0], parts[1].strip()
        if any(path.lower().endswith(ext) for ext in DB_SUFFIXES) or any(path.lower().endswith(m) for m in DISALLOWED_RAW_MIRRORS):
            db_hits.append({"oid": oid[:12], "path": path})
            continue
        if path == "ops/check_asset_boundary.py":
            continue
        typ = subprocess.run(["git", "cat-file", "-t", oid], cwd=str(repo_root), capture_output=True, text=True).stdout.strip()
        if typ != "blob":
            continue
        blobs_scanned += 1
        raw = subprocess.run(["git", "cat-file", "-p", oid], cwd=str(repo_root), capture_output=True).stdout
        if b"\x00" in raw[:4096]:
            continue
        text = raw.decode("utf-8", errors="ignore")
        for pat in PROPRIETARY_IP_PATTERNS:
            if pat.search(text):
                ip_hits.append({"oid": oid[:12], "path": path, "pattern": pat.pattern})
                break
        if not path.startswith("tests/"):
            if PRIVATE_KEY_HEADER_RE.search(text):
                key_hits.append({"oid": oid[:12], "path": path})
            for pat in SECRET_AND_CONFIG_PATTERNS:
                if pat.search(text):
                    secret_hits.append({"oid": oid[:12], "path": path, "pattern": pat.pattern})
                    break
    ok = not (ip_hits or key_hits or secret_hits or db_hits)
    return {
        "ok": ok,
        "blobs_scanned": blobs_scanned,
        "proprietary_ip_hits": ip_hits,
        "private_key_hits": key_hits,
        "secret_hits": secret_hits,
        "disallowed_db_or_mirror_hits": db_hits,
    }


def run_all_checks(repo_root: Path, *, check_history: bool = False) -> dict:
    tracked = _git_tracked_files(repo_root)
    priv_findings = scan_private_key_headers(repo_root, tracked)
    db_findings = check_tracked_databases(tracked)
    path_findings = scan_local_path_leaks(repo_root, tracked)
    secret_findings = scan_secrets_and_live_ids(repo_root, tracked)
    ip_findings = scan_proprietary_ip_boundaries(repo_root, tracked)
    sample_res = verify_synthetic_samples(repo_root)

    checks = {
        "no_tracked_private_keys": {"ok": not priv_findings, "findings": priv_findings},
        "no_tracked_databases": {
            "ok": not db_findings,
            "allowed": sorted(ALLOWED_TRACKED_DATABASES),
            "disallowed": db_findings,
        },
        "no_local_user_paths_in_docs_or_site": {"ok": not path_findings, "findings": path_findings},
        "no_secrets_or_live_ids": {"ok": not secret_findings, "findings": secret_findings},
        "no_proprietary_ip_or_raw_mirrors": {"ok": not ip_findings, "findings": ip_findings},
        "synthetic_samples_verify": sample_res,
    }
    if check_history:
        checks["full_reachable_git_history_clean"] = scan_full_git_history(repo_root)
    ok = all(item["ok"] for item in checks.values())
    return {
        "format": "estcheck.asset-boundary-check.v2",
        "ok": ok,
        "tracked_files_scanned": len(tracked),
        "checks": checks,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", default=str(Path(__file__).resolve().parent.parent), help="repository root path")
    parser.add_argument("--check-history", action="store_true", help="also audit every reachable Git blob across all commits")
    parser.add_argument("--json", action="store_true", help="emit JSON report")
    args = parser.parse_args()

    result = run_all_checks(Path(args.repo).resolve(), check_history=args.check_history)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        for name, item in result["checks"].items():
            mark = "PASS" if item["ok"] else "FAIL"
            print(f"[{mark}] {name}")
        print("\nOK" if result["ok"] else "\nFAILED")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
