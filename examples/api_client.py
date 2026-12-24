#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Working self-hosted EstCheck REST API client example.

Starts a local EstCheck HTTP server in an isolated temporary directory, seeds
synthetic records, issues an API key, calls the public and authenticated REST
endpoints (including idempotent receipt issuance), and verifies the returned
signed receipt offline using only the server's exported public key.

Usage:
    python3 examples/api_client.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from estcheck import api, config, receipt
from estcheck.ledger import Ledger


def _http_json(method: str, url: str, *, headers: dict | None = None, body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req_headers = {"Accept": "application/json", **(headers or {})}
    if data is not None:
        req_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=req_headers)
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def main() -> int:
    old_home = config.DEFAULT_HOME
    old_env = os.environ.get("ESTCHECK_HOME")
    try:
        with tempfile.TemporaryDirectory(prefix="estcheck-api-demo-") as tmp:
            home = Path(tmp)
            os.environ["ESTCHECK_HOME"] = str(home)
            config.DEFAULT_HOME = home

            ledger = Ledger(db_path=home / "ledger.db", keys_dir=home / "keys")
            # Seed synthetic observations
            ledger.append_observation(
                "demo-vendor.example",
                "rdap",
                {"domain": "demo-vendor.example", "events": {"registration": "2019-01-15T00:00:00Z"}},
                evidence_quality="registry",
                fetch_method="synthetic",
                http_status=200,
                observed_at="2026-12-01T10:00:00Z",
            )
            ledger.append_observation(
                "demo-vendor.example",
                "site",
                {
                    "domain": "demo-vendor.example",
                    "url": "https://demo-vendor.example/",
                    "status": 200,
                    "content": "<p>Demo Vendor LLC. Founded 2019. Refunds within 30 days.</p>",
                },
                evidence_quality="web",
                fetch_method="synthetic",
                http_status=200,
                observed_at="2026-12-01T10:01:00Z",
            )
            ledger.add_anchor(ledger.chain_head(), ledger.last_record()["record_hash"], ["local-demo"])
            ledger.integrity_state(refresh=True)
            import secrets
            api_key = "ec_" + secrets.token_hex(16)
            ledger.add_api_key(api_key, "api-demo", rate_limit_per_minute=60)
            pub_pem = ledger.keys.public_key_pem()

            app = api.App(ledger=ledger)
            handler_cls = api.make_handler(app)
            server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base_url = f"http://127.0.0.1:{port}"

            try:
                s_live, live = _http_json("GET", f"{base_url}/live")
                s_health, health = _http_json("GET", f"{base_url}/health")
                s_verify, verified = _http_json("GET", f"{base_url}/v1/verify")
                s_caps, caps = _http_json("GET", f"{base_url}/v1/capabilities")

                # Idempotent signed receipt issuance (POST /v1/receipts)
                hdrs = {"X-API-Key": api_key, "Idempotency-Key": "demo-req-001"}
                s_rcpt1, rcpt1 = _http_json("POST", f"{base_url}/v1/receipts", headers=hdrs, body={"domain": "demo-vendor.example"})
                s_rcpt2, rcpt2 = _http_json("POST", f"{base_url}/v1/receipts", headers=hdrs, body={"domain": "demo-vendor.example"})

                # Retrieve frozen signed receipt by ID
                rid = rcpt1["receipt_id"]
                s_get, fetched = _http_json("GET", f"{base_url}/v1/receipts/{rid}", headers={"X-API-Key": api_key})

                # Independently verify signature offline using only public key
                offline_check = receipt.verify_receipt(fetched, public_key_pem=pub_pem)

                summary = {
                    "ok": bool(
                        s_live == 200
                        and s_health == 200
                        and s_verify == 200 and verified["ok"]
                        and s_caps == 200 and len(caps["operations"]) >= 10
                        and s_rcpt1 == 201 and s_rcpt2 == 200
                        and rcpt1["receipt_hash"] == rcpt2["receipt_hash"]
                        and s_get == 200 and fetched["receipt_hash"] == rcpt1["receipt_hash"]
                        and offline_check["ok"]
                    ),
                    "live_status": s_live,
                    "health_status": s_health,
                    "verify_ok": verified["ok"],
                    "capabilities_count": len(caps["operations"]),
                    "idempotent_receipt_statuses": [s_rcpt1, s_rcpt2],
                    "receipt_id": rid,
                    "offline_signature_verified": offline_check["ok"],
                }
                print(json.dumps(summary, indent=2))
                return 0 if summary["ok"] else 1
            finally:
                server.shutdown()
                server.server_close()
                ledger.close()
    finally:
        config.DEFAULT_HOME = old_home
        if old_env is None:
            os.environ.pop("ESTCHECK_HOME", None)
        else:
            os.environ["ESTCHECK_HOME"] = old_env


if __name__ == "__main__":
    raise SystemExit(main())
