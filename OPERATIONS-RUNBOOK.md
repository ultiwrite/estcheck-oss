# EstCheck — Operations Runbook

Authoritative meanings: `docs/PROTOCOL.md`,
`docs/TRUST-ARCHITECTURE.md`. This file is procedural.

## Exit codes

All verification commands share one mapping (`estcheck/trust.py`):

| Code | Meaning |
|---|---|
| 0 | the requested check succeeded |
| 1 | integrity or authentication failure: broken chain, unsigned record after signing, bad signature, failed anchor, unverifiable receipt |
| 2 | usage error: bad arguments, unreadable file |
| 3 | required trust material missing: no verification key supplied, signing key unavailable |
| 4 | operational error: dependency unavailable |

A non-zero exit always means the documented outcome did not hold. Never treat code 0 from a
different command as evidence that this check passed.

## Daily operation

`run_daily.sh` performs, in order:

1. harvest observations
2. `ledger.py verify --refresh-state` — if this fails, the run fails here
3. `ledger.py anchor` — **skipped** with `ANCHOR SKIPPED` when verification did not pass
4. `ledger.py verify-receipts` — every stored receipt against its key
5. anchor-lapse alarm
6. exit non-zero if any step failed; the log records `exit=$FAIL`

Anchoring refuses a ledger that does not currently verify, a stale position, or a head hash
that is not the current head.

## Monitoring / alerting

- `GET /live` — process only. Uptime checks belong here. It says nothing about integrity.
- `GET /health` (alias `/ready`) — readiness. `200` only when the cached integrity state is
  fresh and ok, the signing key is usable, and no anchor alarm is set; `503` otherwise.
  `?refresh=1` forces reverification and requires an API key.
- `GET /integrity` — readiness plus anchor detail: head match, unanchored records, timestamp
  trust, alarm reason.
- Cached state carries `checked_at`, `age_seconds`, `fresh` and the failure reason. A stale
  result is never rendered as current (`INTEGRITY_MAX_AGE_SECONDS`, default 300).
- Public health output never contains key material or secrets.
- `ANCHOR-LAPSE-ALARM` / `CHAIN FAILURE` lines in `daily.log` still exist and are still the
  durable record.
- Source health: `python3 ledger.py probe --domains harvest_list.txt`.

### What to stop when integrity is compromised

Suspended automatically or by procedure: receipt issuance (API returns 503), new anchors
(refused), trusted exports (verification fails without a supplied anchor), verified-evidence
claims in the API response (`evidence_state.ledger` reports false), and automated policy
acceptance (case control refuses). Read-only diagnostics remain available: `/live`,
`/integrity`, `ledger.py verify`, `ledger.py migrate --check`, `ledger.py deliveries`.

## Backup and restore

```bash
python3 ledger.py backup --dest backups/ledger-$(date +%F).db
python3 ledger.py restore --src backups/ledger-2026-12-12.db                    # refuses a regression
python3 ledger.py restore --src backups/ledger-2026-12-12.db --allow-rollback   # authorised recovery
```

`restore` inspects the backup read-only, verifies its chain, compares its ledger identity and
record count with the live ledger, snapshots the current database to
`*.pre-restore-<stamp>.db`, and only then replaces. A backup holding fewer records is refused
(`rollback: true`, `restored: false`) and the live ledger is untouched. An authorised rollback
reports `rollback: true` with `ok: false` — recovery is never disguised as an ordinary restore.

Backups produced by `ops/sync_backup.py` carry a signed manifest binding each file hash to the
ledger state it contains (`record_count`, `head_hash`, `ledger_id`, `receipt_count`), chained by
`previous_manifest_hash`. Verify with `verify_manifest(...)` before trusting a file.

WAL mode is on; `busy_timeout=10s`.

## Migration

```bash
python3 ledger.py migrate --check   # dry run: pending schema work + history classification
python3 ledger.py migrate           # apply additive, idempotent migrations
```

Migrations only add columns or tables. They never rewrite, delete or retroactively sign a
record. `--check` also reports the history classification: how many records are authenticated,
how many are a legacy unsigned prefix, how many are unauthenticated after signing, and how many
name a key this host does not hold. Take a backup before migrating.

## Recovery procedures

- **Missed day(s):** alarm fires from authenticated anchor information; the next successful
  `run_daily.sh` re-anchors and the alarm clears. A v1 anchor whose timestamp is
  unauthenticated does not clear the alarm.
- **Corrupt DB:** restore from backup; verification runs automatically; if it fails, treat as an
  incident and do not serve verdicts.
- **Anchor publication failure:** `ANCHOR FAILURE` in `daily.log` + non-zero exit; fix repo
  access, re-run `ledger.py anchor` (idempotent per day).
- **OTS failure:** the stamp remains `pending_ots_stamp`; never reported as externally anchored.
- **Key loss/corruption:** appends are refused immediately (no unsigned record is created);
  verification continues with published public keys; provision a new key and `key-rotate`.
- **Interrupted run:** rerun `run_daily.sh`; anchoring is idempotent per day.
- **Unexpected key material:** a record naming a key this ledger never held is reported as
  `signatures_unknown_key` and fails verification when verified against the ledger's own
  keyring. Do not "fix" this by importing the key.

## Incident handling

1. Stop serving verdicts and receipts if verification fails (`/v1/verify` returns 503;
   `/health` returns 503).
2. Restore from the latest validated backup; verify; compare the anchored head against
   published anchors with `cleanroom-verify --anchors`.
3. Append a correction via the dispute mechanism (append-only, never an edit).
4. Record what is known, what is unknown, and which artifacts downstream consumers received.
5. Post-incident: record findings and recovery verification receipts in your operator incident log.
