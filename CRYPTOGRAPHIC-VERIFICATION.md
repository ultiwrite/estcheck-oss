# EstCheck — Cryptographic Verification

Authoritative meanings live in `docs/PROTOCOL.md` and
`docs/TRUST-ARCHITECTURE.md`. This file is the operational and format reference.

## Ledger format

Each observation record contains `prev_hash` and
`record_hash = SHA-256(prev_hash + canonical_json(record))`, where canonical JSON is
sorted-keys, compact separators, UTF-8. `canonical_json` here means sorted keys with
`,`/`:` separators and no ASCII escaping. Genesis `prev_hash = 0*64`. Records carry
`schema_version`, `signature`, `key_id` (SHA-256 of the public key PEM, first 16 hex chars) and
`signature_scheme`.

Parsing is strict: a payload containing duplicate JSON keys, or a non-canonical timestamp, is
rejected rather than resolved to one of the two values.

### Signature domains and versions

Version 1 signed the artifact digest directly. Version 2 signs
`SHA-256("estcheck:<artifact>:v2:<digest>")`, where `<artifact>` is one of `observation`,
`receipt`, `anchor`, `case-event`, `case-archive`, `backup-manifest`,
`case-batch-manifest`. A signature minted for one artifact type therefore cannot verify as a
signature for another, even with the same key. Version 1 signatures remain verifiable and are
always reported as version 1; nothing is re-signed into version 2.

## What a record's authentication means

| Classification | Meaning |
|---|---|
| `authenticated` | signature present, key known to this verifier, signature verifies in the observation domain |
| `legacy_unsigned` | no signature: a record written before record signing existed, or one stripped of its signature |
| `invalid` | signature present but does not verify, or names a key this ledger never held |
| `absent` | no record |

`verify_chain()` reports `legacy_unsigned_records` (positions before the first authenticated
record) and `unsigned_after_signing` (positions after it) separately. Only the first is
treated as preserved history; the second fails verification. `fully_authenticated` is true
only when every record authenticated.

## Key lifecycle

- Collector keypair: `$ESTCHECK_HOME/keys/collector_ed25519.pem` (PKCS8, 0600, gitignored) +
  `.pub.pem` (0644).
- Rotation: `python3 ledger.py key-rotate` archives the old public key to
  `keys/archive/<key_id>.pub.pem` and generates a new active pair. Historical records keep
  their original `key_id` + signature and remain verifiable.
- Custody anomaly: if the private key is missing but a public key exists, signing stops and
  **appends are refused**. No new private key is generated and no unsigned record is
  committed. A corrupt private key raises visibly.
- Verification with only the current published key reports records signed by a retired key as
  `signatures_unknown_key` — a key-coverage limitation, not tampering, and never as
  authenticated.
- Revocation: an API key is revoked via `key-revoke` (401 thereafter). Signing-key compromise →
  rotate, archive the old public key, publish the new one. Old records remain verifiable; new
  records use the new key. Historical trust is never retroactively extended to records that
  were unsigned.

## Anchors

`python3 ledger.py anchor` refuses to run unless the ledger currently verifies, and writes
`anchors/repo/heads/<date>.json` containing the canonical statement that was signed
(`format`, `format_version`, `ledger_id`, `chain_head`, `head_hash`, `anchored_at`,
`previous_anchor_hash`), its hash, the signature, the key id, and
`externally_anchored: false` while OpenTimestamps is pending.

Verification reads the signed statement, not the columns. If `chain_head`, `head_hash` or
`anchored_at` disagree with the statement the anchor is reported as tampered. The anchored
position is discovered from the head hash, so rewriting `chain_head` cannot hide truncation.

A v1 anchor signed only the head hash; its timestamp is reported as unauthenticated and it
raises the lapse alarm rather than resetting it.

**Independence:** local anchors live in the same mutable database as the records. Until a head
is published somewhere the operator does not control and the verifier cross-checks it, anchor
verification detects edits and truncation that leave the local anchor store intact — it does
not provide rollback resistance against an operator who controls the whole store.

## Clean-room verification (no server, no private key)

```bash
python3 ledger.py export --out evidence-export.json
python3 ledger.py cleanroom-verify evidence-export.json \
  --public-key anchors/repo/public_key.pem \
  --anchors anchors/repo
```

`--public-key` is required. The verifier recomputes the whole chain, verifies every signature
against the key **you** supplied, and checks that each anchor statement verifies and that its
head is present at the claimed position. The result names its trust mode:

| Mode | Meaning |
|---|---|
| `externally_anchored` | you supplied the issuer's key out of band; issuer authenticity is established for records under that key |
| `trust_store` | keys resolved from a configured trust store |
| `structural_only` | explicitly requested; internal consistency only |
| `unknown_issuer` | no external anchor supplied; `ok` is always false |

Keys embedded in the export are structural only and are reported as `embedded_keys_ignored`
when an external anchor is supplied. An export can never establish its own issuer.

## What verification establishes — and what it does not

Establishes: internal consistency, non-alteration of exported records, authenticity of
signatures under the supplied anchor, anchor continuity, and (with published anchors) that the
export is not an older prefix of a known chain.

Does not establish: that a source told the truth; that every observation ever taken is in the
export; that the signer was honest; when a receipt was delivered or when a decision was made;
or that a counterparty is safe.

## Recovery procedures

- Corrupt/missing DB: `python3 ledger.py restore --src backups/<file>`. The backup is inspected
  read-only first, compared against the live ledger, and the current database is snapshotted to
  `*.pre-restore-<stamp>.db` before replacement. A backup holding fewer records is refused;
  an authorised rollback (`--allow-rollback`) is reported as `rollback: true` with `ok: false`,
  never as ordinary success.
- Backup integrity: `ops/sync_backup.py` writes a signed manifest binding each file hash to the
  ledger state it contains. `verify_manifest` checks the manifest hash, key match, signature,
  file presence, file hashes and per-file ledger binding.
- Lost private key: signing stops, appends are refused; verification continues with published
  public keys; rotate when a new key is provisioned.
- Missed anchor day: `anchor_lapse_alarm` fires (>26h) from authenticated anchor information;
  the next successful run re-anchors and the alarm clears. A v1 (timestamp-unauthenticated)
  anchor does not clear it.
