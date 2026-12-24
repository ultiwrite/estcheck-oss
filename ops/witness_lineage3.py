#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Independent verification and external RFC 3161 + OTS witnessing for a Cloudflare Worker EstCheck collector.

Fetches live state from a self-hosted EstCheck Cloudflare Worker deployment
(supplied via ``--cf-url`` or ``ESTCHECK_CF_URL``) and independently verifies:
1. Ed25519 signature of the latest signed Merkle checkpoint against ``/v1/keys``
2. Ed25519 signature + Merkle inclusion proof of the latest observation receipt
3. Dual independent RFC 3161 timestamping (DigiCert + Sectigo) + OpenTimestamps
   calendar submission over the canonical checkpoint commitment bytes

Writes reproducible witness artifacts to ``--out-dir`` and a proof receipt to
``--proof-out``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import urllib.request
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from estcheck import merkle
from estcheck.ledger import canonical_json, utcnow
from ops.witness_canonical import (
    DEFAULT_TSAS,
    _sha256_file,
    stamp_rfc3161,
    submit_opentimestamps,
)

DEFAULT_CF_URL = os.environ.get("ESTCHECK_CF_URL", "")


def _fetch_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "EstCheckWitness/1.0"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8"))


def verify_lineage3_checkpoint_and_receipt(cf_url: str) -> dict:
    base = cf_url.rstrip("/")
    hb = _fetch_json(f"{base}/v1/heartbeat")
    sc = _fetch_json(f"{base}/v1/scorecard")
    keys = _fetch_json(f"{base}/v1/keys")
    ckpts = _fetch_json(f"{base}/v1/checkpoints")
    latest = ckpts["checkpoints"][0]
    pub_pem = keys["public_key_pem"]
    pub = serialization.load_pem_public_key(pub_pem.encode("utf-8"))
    if not isinstance(pub, Ed25519PublicKey):
        raise ValueError("expected Ed25519 public key")

    # Verify checkpoint hash + domain-separated v2 signature (matches deploy/cf-collector/src/index.js)
    ckpt_body = {
        "created_at": latest["created_at"],
        "lineage": keys["lineage"],
        "tree_size": latest["tree_size"],
        "head_hash": latest["head_hash"],
        "merkle_root": latest["merkle_root"],
        "prev_checkpoint_hash": latest["prev_checkpoint_hash"],
    }
    expected_ckpt_hash = hashlib.sha256(
        (latest["prev_checkpoint_hash"] + canonical_json(ckpt_body)).encode("utf-8")
    ).hexdigest()
    ckpt_hash_ok = expected_ckpt_hash == latest["checkpoint_hash"]
    try:
        pub.verify(
            bytes.fromhex(latest["signature"]),
            hashlib.sha256(
                f"estcheck:anchor-commitment:v2:{latest['checkpoint_hash']}".encode("utf-8")
            ).digest(),
        )
        ckpt_sig_ok = True
    except Exception:
        ckpt_sig_ok = False

    # Verify latest observation receipt signature + Merkle inclusion proof
    head_seq = latest["tree_size"]
    rcpt = _fetch_json(f"{base}/v1/receipts/{head_seq}")
    obs = rcpt["committed_observation"]
    try:
        pub.verify(
            bytes.fromhex(obs["signature"]),
            hashlib.sha256(
                f"estcheck:observation:v2:{obs['record_hash']}".encode("utf-8")
            ).digest(),
        )
        obs_sig_ok = True
    except Exception:
        obs_sig_ok = False
    mp = rcpt["merkle_inclusion_proof"]
    leaf_val = mp.get("leaf") or mp.get("leaf_value") or obs["record_hash"]
    proof_ok = bool(
        merkle.verify_inclusion(
            leaf=leaf_val,
            leaf_index=mp["leaf_index"],
            tree_size=mp["tree_size"],
            audit_path=mp["audit_path"],
            expected_root=mp["merkle_root"],
        ).get("ok")
    )
    proof_matches_ckpt = (
        mp["merkle_root"] == latest["merkle_root"]
        and mp["tree_size"] == latest["tree_size"]
        and leaf_val == obs["record_hash"]
    )

    return {
        "heartbeat": hb,
        "scorecard": sc,
        "keys": keys,
        "latest_checkpoint": latest,
        "latest_receipt_seq": head_seq,
        "latest_receipt_domain": rcpt["subject"]["domain"],
        "latest_receipt_target_id": obs["target_id"],
        "verification": {
            "checkpoint_hash_ok": ckpt_hash_ok,
            "checkpoint_ed25519_sig_ok": ckpt_sig_ok,
            "latest_obs_ed25519_sig_ok": obs_sig_ok,
            "latest_obs_merkle_inclusion_ok": proof_ok,
            "proof_matches_checkpoint": proof_matches_ckpt,
            "all_ok": all([ckpt_hash_ok, ckpt_sig_ok, obs_sig_ok, proof_ok, proof_matches_ckpt]),
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cf-url", default=DEFAULT_CF_URL, help="Base URL of your self-hosted EstCheck Worker (or set ESTCHECK_CF_URL)")
    parser.add_argument("--out-dir", default="anchors/witness")
    parser.add_argument(
        "--proof-out",
        default="anchors/witness/unattended-cron-proof.json",
    )
    parser.add_argument("--skip-ots", action="store_true")
    args = parser.parse_args()
    if not args.cf_url:
        parser.error("supply --cf-url or set ESTCHECK_CF_URL to your EstCheck Worker URL")

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    res = verify_lineage3_checkpoint_and_receipt(args.cf_url)
    if not res["verification"]["all_ok"]:
        print(json.dumps(res["verification"], indent=2), file=sys.stderr)
        return 1

    latest = res["latest_checkpoint"]
    keys = res["keys"]
    pub_time = utcnow()
    commitment = {
        "format": "estcheck.lineage3-witness-commitment.v1",
        "lineage": keys["lineage"],
        "worker_url": args.cf_url,
        "checkpoint_seq": latest["seq"],
        "checkpoint_created_at": latest["created_at"],
        "tree_size": latest["tree_size"],
        "head_hash": latest["head_hash"],
        "merkle_root": latest["merkle_root"],
        "prev_checkpoint_hash": latest["prev_checkpoint_hash"],
        "checkpoint_hash": latest["checkpoint_hash"],
        "checkpoint_signature": latest["signature"],
        "collector_key_id": keys["active_key_id"],
        "collector_public_key_sha256": hashlib.sha256(keys["public_key_pem"].encode("utf-8")).hexdigest(),
        "unattended_cron_runs": res["heartbeat"]["unattended_cron_runs"],
        "last_unattended_cron_cycle_id": (res["heartbeat"].get("last_unattended_cron_run") or {}).get("cycle_id"),
        "publication_time": pub_time,
        "establishes": [
            "the named Lineage 3 Merkle checkpoint existed no later than each confirmed witness gen_time",
        ],
        "does_not_establish": [
            "factual truth of any underlying counterparty representation",
            "custody or recoverability of Lineage 1",
        ],
    }
    commitment["commitment_digest_sha256"] = hashlib.sha256(
        canonical_json(commitment).encode("utf-8")
    ).hexdigest()

    fname = f"{pub_time[:10]}-lineage3-ckpt{latest['seq']}-r{latest['tree_size']}.json"
    c_path = out_dir / fname
    c_path.write_bytes((json.dumps(commitment, indent=2) + "\n").encode("utf-8"))

    witnesses = []
    for name, url in DEFAULT_TSAS:
        witnesses.append(stamp_rfc3161(c_path, name, url, out_dir))
    if not args.skip_ots:
        witnesses.append(submit_opentimestamps(c_path, out_dir))

    confirmed_rfc3161 = sum(
        1 for w in witnesses if w.get("witness_type") == "rfc3161" and w.get("status") == "confirmed"
    )
    witness_manifest = {
        "format": "estcheck.lineage3-witness-receipt.v1",
        "commitment_file": fname,
        "commitment_sha256": _sha256_file(c_path),
        "lineage": keys["lineage"],
        "checkpoint_seq": latest["seq"],
        "tree_size": latest["tree_size"],
        "merkle_root": latest["merkle_root"],
        "collector_key_id": keys["active_key_id"],
        "publication_time": pub_time,
        "confirmed_rfc3161_witnesses": confirmed_rfc3161,
        "witnesses": witnesses,
        "ok": confirmed_rfc3161 >= 1,
    }
    (out_dir / "latest-lineage3-witness.json").write_bytes(
        (json.dumps(witness_manifest, indent=2) + "\n").encode("utf-8")
    )

    proof_doc = {
        "format": "estcheck.lineage3-unattended-proof.v1",
        "verified_at": utcnow(),
        "worker_url": args.cf_url,
        "lineage": keys["lineage"],
        "collector_key_id": keys["active_key_id"],
        "unattended_cron_verified": bool(res["heartbeat"]["unattended_cron_runs"] >= 1),
        "unattended_cron_runs": res["heartbeat"]["unattended_cron_runs"],
        "total_runs": res["heartbeat"]["total_runs"],
        "observations_stored": res["heartbeat"]["observations_stored"],
        "distinct_domains": res["scorecard"]["historical_asset"]["distinct_domains"],
        "last_unattended_cron_run": res["heartbeat"]["last_unattended_cron_run"],
        "independent_python_verification": res["verification"],
        "latest_verified_receipt": {
            "seq": res["latest_receipt_seq"],
            "domain": res["latest_receipt_domain"],
            "target_id": res["latest_receipt_target_id"],
        },
        "external_witnessing": {
            "commitment_file": f"anchors/witness/{fname}",
            "commitment_sha256": witness_manifest["commitment_sha256"],
            "confirmed_rfc3161_witnesses": confirmed_rfc3161,
            "rfc3161_authorities": [
                {
                    "authority": w["authority"],
                    "status": w["status"],
                    "gen_time_raw": w.get("gen_time_raw"),
                    "serial": w.get("serial"),
                }
                for w in witnesses
                if w.get("witness_type") == "rfc3161"
            ],
            "ots_status": next((w.get("status") for w in witnesses if w.get("witness_type") == "opentimestamps"), None),
        },
        "ok": bool(
            res["verification"]["all_ok"]
            and res["heartbeat"]["unattended_cron_runs"] >= 1
            and confirmed_rfc3161 >= 1
        ),
    }
    proof_path = Path(args.proof_out)
    proof_path.parent.mkdir(parents=True, exist_ok=True)
    proof_path.write_bytes((json.dumps(proof_doc, indent=2) + "\n").encode("utf-8"))
    print(json.dumps(proof_doc, indent=2))
    return 0 if proof_doc["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
