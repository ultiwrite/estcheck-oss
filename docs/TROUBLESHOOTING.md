# Troubleshooting Guide

## `refusing to append an unsigned record` / `verify_only` mode

**Cause:** The ledger directory contains public keys (`keys/collector_ed25519.pub.pem`)
but no private signing key (`keys/collector_ed25519.pem`). Every restored backup
or custody set intentionally boots in `verify_only` mode to prevent accidental
history forks.

**Fix:**
- Check state with `estcheck key-status`.
- If this node is only for auditing or reading, keep it in `verify_only` mode.
- If you intend to resume signing on this host, place your escrowed
  `collector_ed25519.pem` (`chmod 0600`) in `$ESTCHECK_HOME/keys/` and run:
  ```bash
  estcheck key-activate "restored signing key from offline custody"
  ```

## `unknown_issuer` or exit code `3` during clean-room verification

**Cause:** `estcheck cleanroom-verify` and `verify_export.py` require an
out-of-band `--public-key <file.pem>` argument. Keys embedded inside an export
are structural only and never establish issuer authenticity.

**Fix:** Pass the issuer's public key obtained via an independent channel:
```bash
estcheck-verify evidence-export.json --public-key /path/to/collector_ed25519.pub.pem
```

## RFC 3161 timestamping fails with `openssl is not available` or CA bundle errors

**Cause:** `estcheck/timestamp.py` delegates CMS/ASN.1 handling to the system
`openssl ts` binary and verifies TSA responses against a verifier-chosen CA
bundle.

**Fix:**
- Install OpenSSL (`apt-get install openssl ca-certificates` on Debian/Ubuntu,
  `brew install openssl` on macOS).
- Set `ESTCHECK_TSA_CAFILE=/path/to/ca-certificates.crt` (or pass `--cafile`).

## `/health` or `/ready` returns HTTP `503`

**Cause:** `/health` and `/ready` refuse to report ready when any of these holds:
1. Cached integrity verification has not run recently or failed.
2. The signing key is missing or corrupt.
3. An anchor lapse alarm is active (>26 hours since last authenticated anchor).

**Fix:**
- Inspect `GET /integrity` or run `estcheck verify --refresh-state`.
- If the anchor alarm fired, run `estcheck anchor` after confirming `estcheck verify` passes.
- Use `GET /live` only for process liveness probes, never for integrity checks.

## `database is locked` or concurrent writer contention

**Cause:** Multiple collector processes ran simultaneously against the same
SQLite file, or the ledger was placed on an unsupported network filesystem (NFS/SMB).

**Fix:**
- Store `ledger.db` on a local filesystem supporting POSIX/WAL locks.
- Run only one collector at a time (use `ops/scheduled_run.py`, which enforces a
  single-instance lockfile).

## `ModuleNotFoundError: No module named 'mcp'`

**Cause:** The MCP stdio server is an optional extra so minimal verification
installs stay lightweight.

**Fix:**
```bash
pip install ".[mcp]"
```

## Wrong client IP logged behind a reverse proxy

**Cause:** By default EstCheck ignores `X-Forwarded-For` to prevent rate-limit
spoofing.

**Fix:** Set `ESTCHECK_TRUSTED_PROXIES` to the exact comma-separated CIDR(s) of
your reverse proxy (for example `127.0.0.1/32,10.0.0.0/8`).
