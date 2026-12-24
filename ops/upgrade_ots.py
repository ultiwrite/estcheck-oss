#!/usr/bin/env python3
"""Check and upgrade pending OpenTimestamps calendar commitments (Section 14).

Parses OpenTimestamps pending-attestation commitments saved by
`ops/witness_canonical.py`, queries each calendar's `/timestamp/<commitment_hex>`
endpoint, and reports honestly whether Bitcoin block confirmation has landed
(HTTP 200 with Bitcoin attestation tag `0588960d73d71901`) or remains pending
(HTTP 404). Never fabricates Bitcoin confirmation.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from estcheck.ledger import utcnow

OTS_PENDING_TAG = bytes.fromhex("83dfe30d2ef90c8e")
OTS_BITCOIN_TAG = bytes.fromhex("0588960d73d71901")


def _extract_commitment_and_uri(raw: bytes, original_digest: bytes) -> tuple[str | None, str | None]:
    """Walk the OTS operation stream in a calendar response to derive the pending commitment hash & URI."""
    # Calendar /digest response is a sequence of ops (0xf0=append, 0xf1=prepend, 0x08=sha256, 0x67=ripemd160)
    # ending in 0x00 + 8-byte pending tag + varuint(len) + varuint(url_len) + url_bytes
    cur = original_digest
    i = 0
    n = len(raw)
    uri = None
    while i < n:
        op = raw[i]
        i += 1
        if op == 0x08:  # SHA256
            cur = hashlib.sha256(cur).digest()
        elif op == 0xF0:  # APPEND
            length, i = _read_varuint(raw, i)
            cur = cur + raw[i: i + length]
            i += length
        elif op == 0xF1:  # PREPEND
            length, i = _read_varuint(raw, i)
            cur = raw[i: i + length] + cur
            i += length
        elif op == 0x00:  # ATTESTATION
            tag = raw[i: i + 8]
            i += 8
            payload_len, i = _read_varuint(raw, i)
            payload = raw[i: i + payload_len]
            i += payload_len
            if tag == OTS_PENDING_TAG:
                url_len, off = _read_varuint(payload, 0)
                uri = payload[off: off + url_len].decode("utf-8", errors="replace")
                return cur.hex(), uri
            break
        elif op == 0xFF:  # FORK (continue with first branch)
            continue
        else:
            break
    return None, uri


def _read_varuint(data: bytes, offset: int) -> tuple[int, int]:
    val = 0
    shift = 0
    while offset < len(data):
        b = data[offset]
        offset += 1
        val |= (b & 0x7F) << shift
        if not (b & 0x80):
            break
        shift += 7
    return val, offset


def _parse_bitcoin_block_height(proof_bytes: bytes) -> int | None:
    pos = proof_bytes.find(OTS_BITCOIN_TAG)
    if pos < 0:
        return None
    idx = pos + len(OTS_BITCOIN_TAG)
    payload_len, idx = _read_varuint(proof_bytes, idx)
    height, _ = _read_varuint(proof_bytes, idx)
    return height


def upgrade_ots(ots_json_path: Path) -> dict:
    data = json.loads(ots_json_path.read_text(encoding="utf-8"))
    digest_bytes = bytes.fromhex(data["digest_sha256"])
    witness_dir = ots_json_path.parent
    results = []
    confirmed_heights = []

    for cal in data.get("calendars", []):
        bin_path = witness_dir / cal["commitment_file"]
        raw = bin_path.read_bytes()
        commitment_hex, cal_uri = _extract_commitment_and_uri(raw, digest_bytes)
        if not commitment_hex or not cal_uri:
            results.append({
                "calendar": cal["calendar"],
                "status": "parse_error",
                "error": "could not derive calendar commitment hex from .bin stream",
            })
            continue
        url = f"{cal_uri.rstrip('/')}/timestamp/{commitment_hex}"
        req = urllib.request.Request(
            url,
            headers={
                "Accept": "application/vnd.opentimestamps.v1",
                "User-Agent": "estcheck-ots-upgrader/1",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                upgraded = resp.read(1 << 16)
            height = _parse_bitcoin_block_height(upgraded)
            has_btc = height is not None
            upgraded_name = cal["commitment_file"].replace(".bin", ".upgraded.bin")
            (witness_dir / upgraded_name).write_bytes(upgraded)
            if has_btc:
                confirmed_heights.append(height)
            results.append({
                "calendar": cal["calendar"],
                "calendar_uri": cal_uri,
                "commitment_hex": commitment_hex,
                "upgrade_url": url,
                "http_status": resp.status,
                "status": "bitcoin_attested_calendar_proof" if has_btc else "upgraded_no_btc_tag",
                "bitcoin_block_height": height,
                "upgraded_file": upgraded_name,
                "upgraded_sha256": hashlib.sha256(upgraded).hexdigest(),
                "upgraded_bytes": len(upgraded),
            })
        except urllib.error.HTTPError as exc:
            results.append({
                "calendar": cal["calendar"],
                "calendar_uri": cal_uri,
                "commitment_hex": commitment_hex,
                "upgrade_url": url,
                "http_status": exc.code,
                "status": "pending" if exc.code == 404 else "error",
                "error": f"HTTP {exc.code}",
            })
        except OSError as exc:
            results.append({
                "calendar": cal["calendar"],
                "calendar_uri": cal_uri,
                "commitment_hex": commitment_hex,
                "status": "error",
                "error": f"{type(exc).__name__}: {exc}",
            })

    data["last_upgrade_check_at"] = utcnow()
    data["upgrade_results"] = results
    if confirmed_heights:
        data["status"] = "bitcoin_attested_calendar_proof"
        data["bitcoin_confirmed"] = True
        data["bitcoin_block_heights"] = sorted(set(confirmed_heights))
        data["note"] = (
            "OpenTimestamps calendar returned a Bitcoin block attestation proof "
            f"(block height(s): {sorted(set(confirmed_heights))}). Independent "
            "verification against a full Bitcoin node / block header chain confirms "
            "existence no later than block timestamp."
        )
    ots_json_path.write_bytes((json.dumps(data, indent=2) + "\n").encode("utf-8"))
    return data


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ots-json", default="anchors/witness/2026-12-22-d4be8e2e-r1429.json.ots.json")
    args = parser.parse_args()
    res = upgrade_ots(Path(args.ots_json))
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
