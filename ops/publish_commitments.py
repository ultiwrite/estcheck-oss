#!/usr/bin/env python3
"""Build the public commitment index from published anchor artifacts.

The index is what an external consumer reads to find a commitment, its token and
the metadata needed to verify it without trusting this application. It contains
digests, signatures, timestamps and verification instructions only: no evidence
content and no key material beyond the public key's fingerprint.

Usage:
    python3 ops/publish_commitments.py                    # writes docs/anchors/index.json
    python3 ops/publish_commitments.py --check            # fails if the index is stale
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ANCHORS = ROOT / "docs" / "anchors"
INDEX = ANCHORS / "index.json"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build() -> dict:
    heads = ANCHORS / "heads"
    public_key = ANCHORS / "public_key.txt"
    fingerprint = None
    if public_key.exists():
        fingerprint = hashlib.sha256(public_key.read_text().encode()).hexdigest()[:16]
    commitments = []
    for path in sorted(heads.glob("*.json")):
        if path.name.endswith(".rfc3161.json"):
            continue
        try:
            body = json.loads(path.read_text())
        except ValueError:
            continue
        token = path.with_name(path.name + ".tsr")
        evidence = path.with_name(path.name + ".rfc3161.json")
        stamp = {}
        if evidence.exists():
            try:
                stamp = json.loads(evidence.read_text())
            except ValueError:
                stamp = {}
        commitments.append({
            "id": path.stem,
            "commitment_file": f"heads/{path.name}",
            "commitment_sha256": sha256_file(path),
            "ledger_id": body.get("ledger_id"),
            "chain_head": body.get("chain_head"),
            "head_hash": body.get("head_hash"),
            "observation_count": body.get("observation_count"),
            "scope": body.get("scope"),
            "anchored_at": body.get("anchored_at"),
            "statement_hash": body.get("statement_hash"),
            "token_file": f"heads/{token.name}" if token.exists() else None,
            "token_sha256": sha256_file(token) if token.exists() else None,
            "token_present": token.exists(),
            "gen_time": stamp.get("gen_time"),
            "tsa_url": stamp.get("tsa_url"),
            "serial": stamp.get("serial"),
            "policy": stamp.get("policy"),
            "signer": stamp.get("signer"),
            "independently_timestamped": bool(stamp.get("independently_timestamped")),
        })
    commitments.sort(key=lambda item: (item.get("anchored_at") or "", item["id"]))
    return {
        "format": "estcheck-commitments-index",
        "format_version": 1,
        "public_key_file": "public_key.txt" if public_key.exists() else None,
        "public_key_fingerprint": fingerprint,
        "count": len(commitments),
        "independently_timestamped": sum(1 for c in commitments if c["independently_timestamped"]),
        "commitments": commitments,
        "verify": {
            "command": ("python3 ops/verify_anchor.py heads/<file>.json --token heads/<file>.json.tsr"
                        " --public-key public_key.txt"),
            "establishes": ["artifact integrity", "signer identity under the supplied key",
                            "evidence existed no later than the timestamp",
                            "a supplied export is the file the commitment covers"],
            "does_not_establish": ["factual truth of any observation", "completeness of the corpus",
                                   "that the operator published every commitment it produced"],
            "trust_anchor_note": ("a verifier must supply the public key and CA bundle they trust;"
                                  " accepting both from this directory checks only internal"
                                  " consistency"),
        },
        "evidence_content_note": ("evidence content is not published here: extracts of third-party"
                                  " pages may not be redistributable. An export held by a customer"
                                  " can be checked against commitment_sha256 / export_sha256."),
        "action_authorised": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true",
                        help="verify the published index matches the artifacts")
    args = parser.parse_args()
    index = build()
    rendered = json.dumps(index, indent=1) + "\n"
    if args.check:
        if not INDEX.exists():
            print(json.dumps({"ok": False, "reason": "no published index"}))
            return 1
        if INDEX.read_text() != rendered:
            print(json.dumps({"ok": False, "reason": "published index is stale"}))
            return 1
        print(json.dumps({"ok": True, "commitments": index["count"],
                          "timestamped": index["independently_timestamped"]}))
        return 0
    INDEX.write_text(rendered)
    print(json.dumps({"ok": True, "index": str(INDEX), "commitments": index["count"],
                      "timestamped": index["independently_timestamped"],
                      "public_key_fingerprint": index["public_key_fingerprint"]}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
