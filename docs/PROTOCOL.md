# EstCheck Protocol & Cryptographic Specification

This specification defines EstCheck's canonical serialization, hash chaining,
domain-separated signing, Merkle proof construction, external witnessing, and
interchange formats. For the stage-by-stage trust boundary analysis, see
[`docs/TRUST-ARCHITECTURE.md`](TRUST-ARCHITECTURE.md).

## 1. Canonical Serialization

- **Canonical JSON**: UTF-8 JSON with sorted object keys, compact separators
  `(",", ":")`, and `ensure_ascii=False`.
- **Strict Parsing**: Duplicate JSON keys are rejected on parse (`strict_loads`);
  a verifier never silently picks first-wins or last-wins.
- **Canonical Timestamps**: Strict UTC ISO-8601 seconds format
  `YYYY-MM-DDTHH:MM:SSZ`. Non-canonical timestamps are rejected before write.
- **Domain Normalization**: Unicode NFC normalization followed by `.strip().lower()`.

## 2. Hash-Chained Append-Only Ledger

Each observation record links cryptographically to its predecessor:

- Genesis `prev_hash`: 64 ASCII zeros (`"0" * 64`).
- `record_hash`: `SHA-256(prev_hash + canonical_json(record_body))`, where
  `record_body` excludes `record_hash`, `signature`, `key_id`, and
  `signature_scheme`.
- `ledger_id`: `SHA-256("estcheck:ledger:v1:" + genesis_record_hash)`.
- Single-writer serialization: writes run inside SQLite `BEGIN IMMEDIATE` under
  WAL mode so concurrent processes cannot read the same head and fork the chain.

## 3. Domain-Separated Ed25519 Signing (v2)

- **Key Algorithm**: Ed25519 (RFC 8032), PKCS#8 PEM private key (`0600`) and
  SubjectPublicKeyInfo PEM public key (`0644`).
- **Key Identifier (`key_id`)**: First 16 lowercase hex characters of
  `SHA-256(public_key_pem_utf8)`.
- **Version 2 Signing Digest**:
  ```
  signing_digest = SHA-256("estcheck:<artifact>:v2:<digest_hex>")
  signature      = Ed25519.Sign(private_key, bytes.fromhex(signing_digest))
  ```
- **Registered Artifact Domains (`estcheck/trust.py`)**:
  `observation`, `receipt`, `anchor`, `case-event`, `case-archive`,
  `backup-manifest`, `case-batch-manifest`, `attestation`, `evidence-bundle`,
  `commercial-outcome`, `corpus-manifest`, `anchor-commitment`,
  `custody-manifest`, `monitor-notification`.
- **Cross-Artifact Replay Prevention**: A signature created for one artifact
  domain cannot verify under another domain even under the same key.
- **Record Authentication States**: Every record is classified individually as
  `authenticated`, `legacy_unsigned`, `invalid`, or `absent`. Unsigned appends
  are refused when a signing key is unavailable.

## 4. RFC 6962 / RFC 9162 Merkle Proofs (`estcheck/merkle.py`)

EstCheck layers logarithmic-size Merkle proofs over `observations.record_hash`
in `rowid` order without mutating the sequential hash chain:

- **Empty Tree Root**: `SHA-256(b"")`
- **Leaf Hash**: `SHA-256(0x00 || leaf_bytes)`
- **Internal Node Hash**: `SHA-256(0x01 || left_hash || right_hash)` where the
  split point `k` is the largest power of two strictly less than `n`.
- **Inclusion Proofs (`estcheck.merkle.proof.v1`)**: Prove a specific
  `record_hash` sits at `leaf_index` in a committed tree of `tree_size` leaves.
- **Consistency Proofs (RFC 9162 §2.1.4.2)**: Prove that a tree of `new_size`
  leaves is a strict append-only extension of an earlier tree of `old_size`
  leaves without rewriting prior history.

## 5. Commitments & External Witnessing

- **Signed Anchor Statement (v2)**: Covers `format`, `format_version`,
  `ledger_id`, `chain_head`, `head_hash`, `anchored_at`, and
  `previous_anchor_hash`. Verification reads the signed statement rather than
  mutable database columns and discovers position by hash to defeat truncation.
- **RFC 3161 Timestamping (`estcheck/timestamp.py`)**: Wraps `openssl ts` to
  request `.tsr` tokens from independent Timestamp Authorities (e.g., DigiCert,
  Sectigo) and verify them against the verifier's own CA trust store.
- **OpenTimestamps (`ops/witness_canonical.py`, `ops/upgrade_ots.py`)**:
  Submits commitment SHA-256 digests to public OTS calendars and parses Bitcoin
  block-height attestations (`0588960d73d71901`) only once upgraded. Pending
  submissions are never represented as confirmed.

## 6. Portable Evidence Interchange Formats

| Format | Schema / Identifier | Offline Verifier |
|---|---|---|
| **Ledger Export** | `evidence-export.json` | `verify_export.py` (zero `estcheck` imports) |
| **Evidence Receipt** | `estcheck.receipt` (v1) | `estcheck verify-receipt` |
| **Evidence Bundle** | `estcheck.evidence-bundle` | `estcheck.evidence.verify_bundle` |
| **Evidence Pack** | `estcheck-evidence-pack` (v1) | `packaging/verify_standalone.py` (Python stdlib only) |
| **Proposition Deliverable** | Signed JSONL + manifest | `estcheck verify-deliverable` |
| **Case Control Archive** | Signed receipt + case-event chain | `estcheck case-control <ref> replay` |
| **Custody Backup Set** | `estcheck-custody-set` (AES-256-GCM + signed manifest) | `estcheck custody verify` / `restore` |

## 7. Explicit Non-Guarantees

Every EstCheck verification surface reports both what is established and what is
**not** established:

1. A signature proves who signed exact bytes; it does **not** prove the remote
   source told the truth.
2. A local anchor alone does **not** prevent an operator who controls the whole
   store from rolling back history; rollback resistance requires externally
   published or witnessed heads (RFC 3161 / OTS / independent monitor).
3. Selective Merkle inclusion proves membership, not completeness of all
   observations about a subject.
4. No EstCheck verdict, policy evaluation, or receipt authorizes a commercial
   transaction (`action_authorised: false`).
