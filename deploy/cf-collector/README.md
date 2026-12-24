# EstCheck Cloudflare Workers Collector (`deploy/cf-collector/`)

Zero-dependency JavaScript reference deployment for running an unattended
EstCheck collector on **Cloudflare Workers + D1 + R2**.

## What it provides

- Unattended Cloudflare Cron scheduling (`*/15 * * * *`) with adaptive per-surface cadence and D1 execution lease
- Native WebCrypto Ed25519 domain-separated v2 signing (`src/crypto.js`)
- RFC 6962 Merkle checkpoints and inclusion proofs (`/v1/checkpoints`, `/v1/receipts/:seq`)
- AES-256-GCM encrypted custody snapshots written to your own Cloudflare R2 bucket
- Public read-only endpoints: `/v1/heartbeat`, `/v1/keys`, `/v1/scorecard`, `/v1/changes`, `/v1/entities/:domain/dossier`, `/v1/receipts/:seq`, `/v1/checkpoints`

## Deploy your own independent instance

Prerequisites: Node.js 20+, `wrangler` CLI authenticated to your own Cloudflare account.

```bash
cd deploy/cf-collector

# 1. Create your own D1 database and R2 bucket
wrangler d1 create estcheck-ledger
wrangler r2 bucket create estcheck-custody

# 2. Edit wrangler.toml and set database_id to the UUID returned above
#    (customize LINEAGE_NAME, COLLECTOR_USER_AGENT, and bucket_name as needed)

# 3. Initialize the D1 schema
wrangler d1 execute estcheck-ledger --remote --file=./schema.sql

# 4. Generate and store your own independent secrets (never commit these!)
python3 -c "import base64, os; print(base64.b64encode(os.urandom(32)).decode())" | wrangler secret put ESTCHECK_SIGNING_SEED_B64
python3 -c "import secrets; print(secrets.token_hex(32))" | wrangler secret put ESTCHECK_BACKUP_KEY_HEX
python3 -c "import secrets; print(secrets.token_hex(24))" | wrangler secret put ESTCHECK_ADMIN_TOKEN

# 5. Deploy
wrangler deploy
```

## Independent external witnessing

Once deployed, witness your Worker's latest signed Merkle checkpoint with dual
RFC 3161 TSAs and OpenTimestamps from any machine:

```bash
python3 ops/witness_lineage3.py --cf-url https://<your-worker>.workers.dev
```
