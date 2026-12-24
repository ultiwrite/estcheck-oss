# EstCheck REST API Reference

The complete machine-readable OpenAPI 3.1.0 specification lives at
[`docs/openapi.json`](openapi.json) and is verified automatically against
`estcheck/api.py` by `tests/test_openapi.py` so documented routes and live
routes cannot drift.

## Running the API Server

```bash
export ESTCHECK_HOME="$PWD/my-estcheck-data"
estcheck key --label my-client --rate-limit 60
estcheck serve --host 127.0.0.1 --port 8080
```

Send authenticated requests with the `X-API-Key: <key>` header.

## Core Endpoints

### Health, Readiness & Verification

| Method & Path | Auth | Purpose |
|---|---|---|
| `GET /live` | Public | Process liveness only (says nothing about integrity) |
| `GET /health`, `GET /ready` | Public (`?refresh=1` needs key) | Readiness: fresh integrity check, usable signing key, no anchor alarm (`503` otherwise) |
| `GET /integrity` | Public | Readiness plus anchor continuity and timestamp trust status |
| `GET /v1/verify` | Public | Recomputes full hash chain, signatures, and anchors (`503` on failure) |
| `GET /v1/capabilities` | Public | Machine-readable list of operations, auth needs, and limitations |

### Evidence, History & Propositions

| Method & Path | Auth | Purpose |
|---|---|---|
| `GET /v1/check?domain=` | Optional (IP-limited anon) | Assessment, tenure summary, churn events, evidence hashes, and uncertainty |
| `GET /v1/report?domain=` | `X-API-Key` | Full counterparty assessment report |
| `GET /v1/history?domain=&at=&mode=` | Public | Point-in-time historical view (`as_observed` or `retrospective`); excerpts withheld by default |
| `GET /v1/changes?domain=&since=&consequential=1` | Public | Material commercial change timeline separated from outages and cosmetic edits |
| `GET /v1/propositions?domain=&predicate=` | Public | Structured commercial propositions with conditions, exceptions, and geography |
| `GET /v1/evidence?domain=&at=&limit=` | `X-API-Key` | Signed commercial evidence bundle composed from verification primitives |
| `GET /v1/comparison` | Public | Cross-counterparty comparison of standardized commercial conditions |
| `GET /v1/assets` | Public | Honest corpus asset accounting |

### Signed Receipts & Corrections

| Method & Path | Auth | Purpose |
|---|---|---|
| `POST /v1/receipts` | `X-API-Key` + `Idempotency-Key` | Issue an idempotent signed Evidence Receipt from stored observations (`201` first call, `200` identical retry, `409` key reuse conflict). Supports linked corrections via `supersedes_receipt_id` and `correction_reason`. |
| `GET /v1/receipts/{receipt_id}` | Issuing `X-API-Key` | Retrieve the exact frozen signed receipt JSON without re-observing |
| `POST /v1/dispute` | Public (IP-limited) | Append a signed correction/dispute record |

### Policy, Primitives, Attestations, Outcomes & Monitors

| Method & Path | Auth | Purpose |
|---|---|---|
| `GET /v1/primitives` | Public | List or execute versioned verification primitives |
| `GET /v1/profiles` & `GET /v1/assess` | Public / `X-API-Key` | Evaluate a decision profile (`action_authorised` is always `false`) |
| `POST /v1/policy` | `X-API-Key` | Evaluate a caller-supplied policy document (`action_authorised` is always `false`) |
| `GET /v1/attestations` & `/v1/attestations/{id}` | Public | Inspect and verify signed attestations |
| `POST /v1/outcomes` & `GET /v1/outcomes` | `X-API-Key` / Public | Record and query provenance-labeled commercial outcomes |
| `POST /v1/monitors` | `X-API-Key` | Create a per-tenant surface change monitor |
| `GET /v1/commitments` & `/v1/commitments/{id}` | Public | Inspect published commitments and verify RFC 3161 timestamps |
| `GET /v1/pack` & `GET /v1/pack/sample.zip` | Public | Machine-readable Evidence Pack descriptor and downloadable sample zip |

See [`examples/api_client.py`](../examples/api_client.py) for an executable Python client walkthrough.
