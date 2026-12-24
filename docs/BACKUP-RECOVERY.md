# Backup, Custody & Recovery Guide

Historical observations cannot be recreated once external pages change.
EstCheck provides consistent SQLite snapshots, AES-256-GCM authenticated
encryption, immutable signed custody manifests, and verify-only isolated
restores.

## 1. Local Backup & Restore (Fast Local Snapshots)

```bash
export ESTCHECK_HOME="/srv/estcheck"

# Consistent backup using SQLite's online backup API
estcheck backup --dest /mnt/backups/ledger-$(date +%F).db

# Restore and verify chain + signatures
estcheck restore --src /mnt/backups/ledger-2026-12-24.db
```

`restore` inspects the backup read-only first, snapshots any existing live
database to `*.pre-restore-<stamp>.db`, and refuses backups containing fewer
records than the current ledger unless `--allow-rollback` is explicitly passed
(in which case it reports `rollback: true` and `ok: false`).

## 2. Encrypted Custody Sets (`estcheck custody`)

A custody set writes three immutable objects (manifest written last):
- `ledger.db` (or `ledger.db.enc` when encrypted)
- `ledger.db.keys.json` — **public keyring only** (private keys are never backed up here)
- `manifest.json` — signed Ed25519 manifest binding every object SHA-256 to `ledger_id`, `chain_head`, and `head_hash`

### Generate an independent AES-256-GCM encryption key

```bash
export ESTCHECK_BACKUP_KEY="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
```

Store `ESTCHECK_BACKUP_KEY` separately from both the host and the off-box
storage bucket.

### Export, verify, and restore a local custody volume

```bash
estcheck custody export --root /mnt/custody --encrypt-key "$ESTCHECK_BACKUP_KEY"
estcheck custody list --root /mnt/custody
estcheck custody verify <set-id> --root /mnt/custody \
  --public-key "$ESTCHECK_HOME/keys/collector_ed25519.pub.pem" \
  --encrypt-key "$ESTCHECK_BACKUP_KEY"
estcheck custody restore <set-id> --root /mnt/custody \
  --dest /tmp/isolated-restore \
  --public-key "$ESTCHECK_HOME/keys/collector_ed25519.pub.pem" \
  --encrypt-key "$ESTCHECK_BACKUP_KEY"
```

## 3. Off-Box Cloud Custody (Cloudflare R2, Backblaze B2, Generic HTTPS)

EstCheck ships a zero-dependency AWS Signature Version 4 client
(`estcheck/s3_custody.py`) supporting Cloudflare R2, Backblaze B2, and MinIO,
plus a generic pre-signed URL `HTTPSObjectBackend`.

Configure credentials via environment variables (see `.env.example`):

```bash
# Cloudflare R2
export R2_ACCOUNT_ID=... R2_ACCESS_KEY_ID=... R2_SECRET_ACCESS_KEY=... R2_BUCKET=my-estcheck-custody
export ESTCHECK_BACKUP_KEY=...

# Run end-to-end encrypted upload, independent download, isolated restore, and
# adversarial tamper/wrong-key verification proof:
python3 ops/offbox_restore_proof.py \
  --db "$ESTCHECK_HOME/ledger.db" \
  --provider r2 \
  --lineage-label "prod-node-1" \
  --out /tmp/r2-restore-proof.json
```

For Backblaze B2, set `B2_REGION`, `B2_KEY_ID`, `B2_APPLICATION_KEY`, and
`B2_BUCKET`, then pass `--provider b2`.

## 4. Verify-Only Restore & Key Lifecycle

Every restored environment starts in **`verify_only`** custody state:

- `estcheck key-status` reports `verify_only` (`signing_capable: false`).
- Verification and read operations succeed across all historical records.
- Attempting to append a new record fails loudly (`refusing to append an unsigned record`).

To resume signing on a recovered host:
1. Restore the offline-escrowed `collector_ed25519.pem` (`chmod 0600`) into `$ESTCHECK_HOME/keys/`.
2. Record an explicit operator activation event:
   ```bash
   estcheck key-activate "restored signing key from offline custody on recovery host"
   ```
3. To rotate keys without breaking historical verification:
   ```bash
   estcheck key-rotate
   ```
   The retired public key is archived under `$ESTCHECK_HOME/keys/archive/<key_id>.pub.pem`.

## 5. Portable Corpus Export & Restore

For lightweight database-independent interchange:

```bash
estcheck corpus export /tmp/portable-corpus
estcheck corpus verify /tmp/portable-corpus --public-key "$ESTCHECK_HOME/keys/collector_ed25519.pub.pem"
estcheck corpus restore /tmp/portable-corpus --dest /tmp/rebuilt-home --public-key "$ESTCHECK_HOME/keys/collector_ed25519.pub.pem"
```
