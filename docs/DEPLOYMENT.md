# Deployment Guide

EstCheck supports three independent self-hosted deployment patterns with zero
dependency on any centralized service or proprietary infrastructure.

## 1. Docker & Docker Compose (Fastest Self-Hosted Setup)

```bash
cp .env.example .env
# Edit .env if configuring reverse-proxy CIDRs or off-box backups
docker compose up --build -d

# Check liveness and chain verification
curl -s http://127.0.0.1:8080/live
curl -s http://127.0.0.1:8080/v1/verify

# Run CLI commands against the containerized volume
docker compose exec estcheck estcheck key-status
docker compose exec estcheck estcheck key --label production-client
```

Persist the `estcheck-data` Docker volume and back it up off-box using encrypted
custody sets (see [`docs/BACKUP-RECOVERY.md`](BACKUP-RECOVERY.md)).

## 2. Single-Host VPS / Linux Service (Recommended for Strict SQLite Durability)

EstCheck's primary ledger uses SQLite in WAL mode with `BEGIN IMMEDIATE`
single-writer serialization. A small Linux host with local SSD storage and a
TLS reverse proxy is the simplest, most durable topology:

```
Internet (HTTPS) -> Caddy / nginx -> 127.0.0.1:8080 (estcheck serve)
                                           |
                                     /srv/estcheck/
                                       ├── ledger.db (SQLite WAL)
                                       ├── keys/collector_ed25519.pem (0600)
                                       └── anchors/
```

1. **Install in a dedicated virtualenv**:
   ```bash
   python3 -m venv /opt/estcheck/.venv
   /opt/estcheck/.venv/bin/pip install .
   ```
2. **Configure reverse-proxy trust**:
   If running behind Caddy, nginx, or Cloudflare, set `ESTCHECK_TRUSTED_PROXIES`
   to the exact comma-separated proxy CIDRs (e.g. `127.0.0.1/32`). Leave unset
   when exposing directly.
3. **Schedule periodic collection, verification, and anchoring**:
   Run `ops/scheduled_run.py` from systemd timer or cron (single-instance lock,
   step timeouts, bounded retries, JSONL execution receipts):
   ```bash
   ESTCHECK_HOME=/srv/estcheck /opt/estcheck/.venv/bin/python \
     /opt/estcheck/ops/scheduled_run.py --limit-entities 12 --max-requests 60
   ```
   Do **not** run overlapping collectors against the same SQLite database (see
   [`docs/PERSISTENCE-CONCURRENCY.md`](PERSISTENCE-CONCURRENCY.md)).
4. **Publish commitments & witness externally**:
   ```bash
   ESTCHECK_HOME=/srv/estcheck estcheck anchor-commit
   ESTCHECK_HOME=/srv/estcheck estcheck anchor-stamp --tsa https://timestamp.sectigo.com
   ```

## 3. Cloudflare Workers Edge Collector (Optional Serverless Topology)

For lightweight continuous cron collection without managing a VM, see
[`deploy/cf-collector/README.md`](../deploy/cf-collector/README.md). It runs
pure JavaScript with WebCrypto Ed25519 signing, RFC 6962 Merkle checkpoints in
Cloudflare D1, and AES-256-GCM custody snapshots in Cloudflare R2.

## Security Checklist Before Exposure

- Bind `estcheck serve` to `127.0.0.1` behind a TLS-terminating reverse proxy.
- Verify `$ESTCHECK_HOME/keys/collector_ed25519.pem` has mode `0600`.
- Keep `ESTCHECK_BACKUP_KEY` out of both the repository and the backup bucket.
- Do not bypass `estcheck/netguard.py` (pinned-IP HTTPS:443 SSRF protection) with
  an unrestricted outbound HTTP proxy.
- Periodically rehearse isolated restore via `ops/offbox_restore_proof.py` or
  `ops/restore_exercise.py`.
