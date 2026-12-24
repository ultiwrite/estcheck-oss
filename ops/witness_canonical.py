#!/usr/bin/env python3
"""Multi-witness external timestamping for the canonical EstCheck anchor stream (Front C1).

Witnesses a canonical commitment artifact across:
1. Multiple independent RFC 3161 Timestamp Authorities (DigiCert + Sectigo)
2. OpenTimestamps public calendar submission (honestly tracked as `submitted`/`pending`
   until Bitcoin block confirmation upgrades the `.ots` proof)

Works cross-platform: uses native `openssl` when present, or bridges cleanly to
WSL `openssl` on Windows when available, verifying every `.tsr` token against
the system CA trust store.

Honesty invariant:
- Never backdates witnessing. `witnessed_at` is the actual UTC instant of witnessing.
- Proves existence NO LATER THAN `gen_time` under each witness's trust model;
  never claims retroactive proof of earlier observation dates.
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
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from estcheck.ledger import canonical_json, utcnow

DEFAULT_TSAS = (
    ("digicert", "http://timestamp.digicert.com"),
    ("sectigo", "https://timestamp.sectigo.com"),
)
DEFAULT_OTS_CALENDARS = (
    "https://a.pool.opentimestamps.org/digest",
    "https://b.pool.opentimestamps.org/digest",
)
CA_CANDIDATES = (
    "/etc/ssl/certs/ca-certificates.crt",
    "/etc/pki/tls/certs/ca-bundle.crt",
    "/etc/ssl/cert.pem",
)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _detect_openssl_runner() -> tuple[str, list[str]]:
    """Return ('native', ['openssl']) or ('wsl', ['wsl', '-d', 'Ubuntu', '--', 'openssl'])."""
    if shutil.which("openssl"):
        return "native", ["openssl"]
    if os.name == "nt" and shutil.which("wsl"):
        probe = subprocess.run(
            ["wsl", "-d", "Ubuntu", "--", "which", "openssl"],
            capture_output=True, text=True, timeout=15,
        )
        if probe.returncode == 0 and probe.stdout.strip():
            return "wsl", ["wsl", "-d", "Ubuntu", "--", "openssl"]
    raise RuntimeError("openssl is not available natively or via WSL Ubuntu")


def _to_runner_path(mode: str, path: Path) -> str:
    resolved = path.resolve()
    if mode == "native":
        return str(resolved)
    # Convert C:\foo\bar -> /mnt/c/foo/bar for WSL
    s = str(resolved)
    if len(s) >= 2 and s[1] == ":":
        drive = s[0].lower()
        rest = s[2:].replace("\\", "/")
        return f"/mnt/{drive}{rest}"
    return s.replace("\\", "/")


def _find_cafile(mode: str) -> str:
    if mode == "native":
        for c in CA_CANDIDATES:
            if Path(c).exists():
                return c
        raise RuntimeError("no CA bundle found; supply --cafile")
    for c in CA_CANDIDATES:
        chk = subprocess.run(["wsl", "-d", "Ubuntu", "--", "test", "-f", c], timeout=10)
        if chk.returncode == 0:
            return c
    raise RuntimeError("no CA bundle found inside WSL Ubuntu")


def build_canonical_commitment(anchors_dir: Path, *, witness_date: str | None = None) -> dict:
    """Build a canonical commitment JSON binding the latest verified anchors/ checkpoint."""
    anchors_log = anchors_dir / "anchors.log"
    checkpoints_log = anchors_dir / "checkpoints.log"
    pub_key = anchors_dir / "collector_key.pub"
    if not (anchors_log.exists() and checkpoints_log.exists() and pub_key.exists()):
        raise FileNotFoundError(f"missing canonical anchor artifacts in {anchors_dir}")

    ckpt_lines = [l.strip() for l in checkpoints_log.read_text(encoding="utf-8").splitlines() if l.strip()]
    latest = json.loads(ckpt_lines[-1])
    pub_pem = pub_key.read_text(encoding="utf-8")
    key_id = hashlib.sha256(pub_pem.encode("utf-8")).hexdigest()[:16]

    commitment = {
        "format": "estcheck.canonical-witness-commitment.v1",
        "lineage": "canonical-anchors-stream",
        "ledger_identifier": f"anchors-stream:{key_id}",
        "checkpoint_identifier": f"{latest['date']}-{latest['head_hash'][:12]}",
        "checkpoint_date": latest["date"],
        "checkpoint_created_at": latest["created_at"],
        "record_count": int(latest["record_count"]),
        "chain_head": latest["head_hash"],
        "prev_checkpoint": latest.get("prev_checkpoint"),
        "latest_checkpoint_signature": latest["signature"],
        "collector_key_id": key_id,
        "anchors_log_entries": len([l for l in anchors_log.read_text(encoding="utf-8").splitlines() if l.strip()]),
        "checkpoints_log_entries": len(ckpt_lines),
        "anchors_log_sha256": _sha256_file(anchors_log),
        "checkpoints_log_sha256": _sha256_file(checkpoints_log),
        "collector_public_key_sha256": hashlib.sha256(pub_pem.encode("utf-8")).hexdigest(),
        "observation_cutoff": latest["created_at"],
        "publication_time": witness_date or utcnow(),
        "establishes": [
            "the named canonical checkpoint and anchor logs existed no later than each confirmed witness gen_time",
        ],
        "does_not_establish": [
            "retroactive temporal proof of individual historical observations prior to witness gen_time",
            "factual truth of any underlying counterparty observation",
        ],
    }
    commitment["commitment_digest_sha256"] = hashlib.sha256(
        canonical_json(commitment).encode("utf-8")
    ).hexdigest()
    return commitment


def stamp_rfc3161(commitment_path: Path, tsa_name: str, tsa_url: str, out_dir: Path) -> dict:
    """Create RFC 3161 query, submit to TSA, save .tsr, and independently verify via openssl."""
    mode, base_cmd = _detect_openssl_runner()
    cafile = _find_cafile(mode)
    stem = commitment_path.name
    tsr_path = out_dir / f"{stem}.{tsa_name}.tsr"
    sidecar_path = out_dir / f"{stem}.{tsa_name}.rfc3161.json"

    with tempfile.TemporaryDirectory() as tmp:
        tsq_path = Path(tmp) / "req.tsq"
        q_cmd = [
            *base_cmd, "ts", "-query",
            "-data", _to_runner_path(mode, commitment_path),
            "-sha256", "-cert",
            "-out", _to_runner_path(mode, tsq_path),
        ]
        q_res = subprocess.run(q_cmd, capture_output=True, text=True, timeout=30)
        if q_res.returncode != 0 or not tsq_path.exists():
            return {
                "witness_type": "rfc3161",
                "authority": tsa_name,
                "tsa_url": tsa_url,
                "status": "failed",
                "error": f"query build failed: {q_res.stderr.strip()[:200]}",
            }
        query_bytes = tsq_path.read_bytes()

        req = urllib.request.Request(
            tsa_url,
            data=query_bytes,
            headers={
                "Content-Type": "application/timestamp-query",
                "User-Agent": "estcheck-canonical-witness/1",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                token_bytes = resp.read(1 << 20)
        except (urllib.error.URLError, OSError) as exc:
            return {
                "witness_type": "rfc3161",
                "authority": tsa_name,
                "tsa_url": tsa_url,
                "status": "failed",
                "error": f"submission failed: {type(exc).__name__}: {exc}",
            }

        tsr_path.write_bytes(token_bytes)

        # Parse reply
        reply_res = subprocess.run(
            [*base_cmd, "ts", "-reply", "-in", _to_runner_path(mode, tsr_path), "-text"],
            capture_output=True, text=True, timeout=30,
        )
        reply_text = reply_res.stdout
        gen_time = None
        serial = None
        policy = None
        for line in reply_text.splitlines():
            s = line.strip()
            if s.startswith("Time stamp:") and gen_time is None:
                gen_time = s.split(":", 1)[1].strip()
            elif s.startswith("Serial number:") and serial is None:
                serial = s.split(":", 1)[1].strip()
            elif s.startswith("Policy OID:") and policy is None:
                policy = s.split(":", 1)[1].strip()

        # Verify against system CA bundle using -data (third-party verification mode)
        ver_res = subprocess.run(
            [
                *base_cmd, "ts", "-verify",
                "-in", _to_runner_path(mode, tsr_path),
                "-data", _to_runner_path(mode, commitment_path),
                "-CAfile", cafile,
            ],
            capture_output=True, text=True, timeout=30,
        )
        ver_out = (ver_res.stdout + ver_res.stderr).strip()
        ok = ver_res.returncode == 0 and "Verification: OK" in ver_out

        record = {
            "format": "estcheck.rfc3161-witness.v1",
            "witness_type": "rfc3161",
            "authority": tsa_name,
            "tsa_url": tsa_url,
            "commitment_file": commitment_path.name,
            "commitment_sha256": _sha256_file(commitment_path),
            "token_file": tsr_path.name,
            "token_sha256": hashlib.sha256(token_bytes).hexdigest(),
            "status": "confirmed" if ok else "failed",
            "verified": ok,
            "gen_time_raw": gen_time,
            "serial": serial,
            "policy_oid": policy,
            "ca_bundle": cafile,
            "openssl_mode": mode,
            "verify_output": ver_out[:300],
            "recorded_at": utcnow(),
        }
        sidecar_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        return record


def submit_opentimestamps(commitment_path: Path, out_dir: Path) -> dict:
    """Submit raw SHA-256 digest to OpenTimestamps public calendars.

    An accepted calendar submission produces a pending attestation commitment;
    status is honestly recorded as `pending` until upgraded after Bitcoin
    block confirmation (never falsely claimed as `confirmed`).
    """
    digest_bytes = hashlib.sha256(commitment_path.read_bytes()).digest()
    digest_hex = digest_bytes.hex()
    results = []
    for idx, url in enumerate(DEFAULT_OTS_CALENDARS, start=1):
        req = urllib.request.Request(
            url,
            data=digest_bytes,
            method="POST",
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/vnd.opentimestamps.v1",
                "User-Agent": "estcheck-canonical-witness/1",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                body = resp.read(1 << 16)
            receipt_file = out_dir / f"{commitment_path.name}.ots-cal{idx}.bin"
            receipt_file.write_bytes(body)
            results.append({
                "calendar": url,
                "status": "pending",
                "http_status": resp.status,
                "commitment_bytes": len(body),
                "commitment_file": receipt_file.name,
                "commitment_sha256": hashlib.sha256(body).hexdigest(),
            })
        except (urllib.error.URLError, OSError) as exc:
            results.append({
                "calendar": url,
                "status": "failed",
                "error": f"{type(exc).__name__}: {exc}",
            })
    any_pending = any(r["status"] == "pending" for r in results)
    summary = {
        "format": "estcheck.ots-submission.v1",
        "witness_type": "opentimestamps",
        "commitment_file": commitment_path.name,
        "digest_sha256": digest_hex,
        "status": "pending" if any_pending else "failed",
        "bitcoin_confirmed": False,
        "calendars": results,
        "note": (
            "Calendar submission accepted; remains `pending` until Bitcoin block "
            "confirmation and full .ots proof upgrade/verification."
            if any_pending else "All OTS calendar submissions failed."
        ),
        "submitted_at": utcnow(),
    }
    sidecar = out_dir / f"{commitment_path.name}.ots.json"
    sidecar.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--anchors-dir", default="anchors", help="directory with anchors.log/checkpoints.log/collector_key.pub")
    parser.add_argument("--out-dir", default="anchors/witness", help="output directory for witness artifacts")
    parser.add_argument("--skip-ots", action="store_true", help="skip OpenTimestamps calendar submission")
    args = parser.parse_args()

    anchors_dir = Path(args.anchors_dir)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    commitment = build_canonical_commitment(anchors_dir)
    fname = f"{commitment['publication_time'][:10]}-{commitment['chain_head'][:8]}-r{commitment['record_count']}.json"
    c_path = out_dir / fname
    c_path.write_bytes((json.dumps(commitment, indent=2) + "\n").encode("utf-8"))

    witnesses = []
    for name, url in DEFAULT_TSAS:
        witnesses.append(stamp_rfc3161(c_path, name, url, out_dir))
    if not args.skip_ots:
        witnesses.append(submit_opentimestamps(c_path, out_dir))

    confirmed_rfc3161 = sum(1 for w in witnesses if w.get("witness_type") == "rfc3161" and w.get("status") == "confirmed")
    manifest = {
        "format": "estcheck.canonical-witness-receipt.v1",
        "commitment_file": fname,
        "commitment_sha256": _sha256_file(c_path),
        "lineage": commitment["lineage"],
        "checkpoint_identifier": commitment["checkpoint_identifier"],
        "record_count": commitment["record_count"],
        "chain_head": commitment["chain_head"],
        "collector_key_id": commitment["collector_key_id"],
        "publication_time": commitment["publication_time"],
        "confirmed_rfc3161_witnesses": confirmed_rfc3161,
        "witnesses": witnesses,
        "ok": confirmed_rfc3161 >= 1,
    }
    index_path = out_dir / "latest-witness.json"
    index_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, indent=2))
    return 0 if manifest["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
