# Third-Party Dependency Attribution & License Audit

EstCheck is licensed under the **Apache License, Version 2.0** (`Apache-2.0`).
This repository does **not** vendor third-party source code. Dependencies are
declared in [`pyproject.toml`](pyproject.toml) and installed from public package
indexes under their own open-source licenses.

## Direct Python Dependencies

| Package | Role | License (SPDX) | Apache-2.0 Compatibility |
|---|---|---|---|
| `cryptography` | Ed25519 signing/verification, AES-256-GCM custody encryption | `Apache-2.0 OR BSD-3-Clause` | Compatible (permissive / identical) |
| `requests` | HTTP client for public source observation | `Apache-2.0` | Compatible (identical) |
| `mcp` *(optional `[mcp]` extra)* | Model Context Protocol stdio transport server | `MIT` | Compatible (permissive) |

## Transitive Python Dependencies (Audited 2026-12-24)

| Package | License (SPDX) | Compatibility Note |
|---|---|---|
| `annotated-types` | `MIT` | Permissive |
| `anyio` | `MIT` | Permissive (`[mcp]` extra) |
| `attrs` | `MIT` | Permissive (`[mcp]` extra) |
| `certifi` | `MPL-2.0` | Weak file-level copyleft (ASF Category B); unmodified external library dependency — compatible with Apache-2.0 |
| `cffi` | `MIT-0` | Permissive |
| `charset-normalizer` | `MIT` | Permissive |
| `click` | `BSD-3-Clause` | Permissive (`[mcp]` extra) |
| `h11` | `MIT` | Permissive (`[mcp]` extra) |
| `httpcore2` / `httpcore` | `BSD-3-Clause` | Permissive (`[mcp]` extra) |
| `httpx2` / `httpx` | `BSD-3-Clause` | Permissive (`[mcp]` extra) |
| `idna` | `BSD-3-Clause` | Permissive |
| `jsonschema` | `MIT` | Permissive (`[mcp]` extra) |
| `jsonschema-specifications` | `MIT` | Permissive (`[mcp]` extra) |
| `mcp-types` | `MIT` | Permissive (`[mcp]` extra) |
| `opentelemetry-api` | `Apache-2.0` | Identical (`[mcp]` extra) |
| `pycparser` | `BSD-3-Clause` | Permissive |
| `pydantic` / `pydantic-core` | `MIT` | Permissive (`[mcp]` extra) |
| `PyJWT` | `MIT` | Permissive (`[mcp]` extra) |
| `python-multipart` | `Apache-2.0` | Identical (`[mcp]` extra) |
| `referencing` | `MIT` | Permissive (`[mcp]` extra) |
| `rpds-py` | `MIT` | Permissive (`[mcp]` extra) |
| `sse-starlette` | `BSD-3-Clause` | Permissive (`[mcp]` extra) |
| `starlette` | `BSD-3-Clause` | Permissive (`[mcp]` extra) |
| `truststore` | `MIT` | Permissive (`[mcp]` extra) |
| `typing-extensions` | `PSF-2.0` | Permissive |
| `typing-inspection` | `MIT` | Permissive (`[mcp]` extra) |
| `urllib3` | `MIT` | Permissive |
| `uvicorn` | `BSD-3-Clause` | Permissive (`[mcp]` extra) |

## Optional External CLI Tools (Invoked via Subprocess Only)

EstCheck optionally shells out to external system utilities when present; none
are linked or bundled:

- **OpenSSL** (`openssl ts`): Apache-2.0 (OpenSSL 3.x) — optional, used for RFC 3161 timestamp query and CMS/X.509 verification.
- **Git** (`git`): GPL-2.0 — optional external CLI invocation only, used when publishing local chain heads to an operator-managed anchor Git repository.
- **Wrangler** (`wrangler`): Apache-2.0 / MIT — optional external CLI invocation only, used by `WranglerR2Backend` or deploying `deploy/cf-collector/`.

## Cloudflare Workers Reference Collector (`deploy/cf-collector/`)

Implemented in pure JavaScript using standard WebCrypto (`crypto.subtle`) and
Cloudflare Workers runtime APIs. **Zero third-party npm runtime dependencies.**

## License Audit Outcome

- **Copyleft / incompatible packages in core or optional extras:** `0`
- **Uncertain redistribution-rights components:** `0` (all private production corpora and scraped third-party datasets were excluded; all shipped fixtures and sample packs are synthetic)
