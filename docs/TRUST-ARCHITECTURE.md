# EstCheck — Trust Architecture

Stage-by-stage description of what each part of the pipeline establishes, what it assumes,
how it fails, and what its output must never be interpreted as proving. Authoritative
companion to `docs/PROTOCOL.md`.

The single rule this document exists to enforce:

> The output of one stage must never be interpreted as establishing a stronger property than
> that stage actually verifies.

---

## Stage table

| # | Stage | Module | Inputs | Outputs | Assumes | Establishes | Does **not** establish | Failure state |
|---|---|---|---|---|---|---|---|---|
| 1 | Source retrieval | `estcheck/sources.py`, `netguard.py` | domain, source config | `SourceResult` (payload, http_status, fetch_method) or an explicit unavailable marker | DNS + TLS behave; the host is public | that a request was made and what bytes came back | that the source is correct, complete or uncensored | `unavailable`, `malformed`, `circuit_open`, `rate_limited` — recorded as such, never as negative evidence |
| 2 | Observation construction | `estcheck/engine.py` | `SourceResult` | observation payload + `observed_at` | the collector clock is approximately right | what was retrieved and when, in one record | that the retrieval time equals the source's own change time | payload rejected if `observed_at` is not a canonical UTC instant |
| 3 | Normalization | `config.normalize_domain` | raw domain string | NFC-normalized, case-folded domain | one rendered name = one counterparty | one stored form per rendered name | that two similar names are the same entity | invalid domain rejected before any write |
| 4 | Classification | `engine.observation_outcome` | observation record | `substantive`, `not_found_scoped`, `source_unavailable`, `circuit_open`, `rate_limited`, `retired`, `not_attempted` | payload shape | whether this record answers a question about the domain | that an outage is evidence about the counterparty | unknown shape defaults to operational, never to `substantive` |
| 5 | Ledger commitment | `ledger.append_observation` | payload + provenance | chained record (`prev_hash`, `record_hash`) | SQLite write durability | ordering and non-alteration of the record list | that the writer was authorized | refuses to append without a signing key |
| 6 | Ledger authentication | `trust.record_authentication` | record + keyring | `authenticated` / `legacy_unsigned` / `invalid` / `absent`, with reason and signature version | the keyring is the issuer's | that this record was signed by a key the verifier holds, in the observation domain | that the signer acted honestly | unknown key is reported as key-not-held, not as tampering and not as authenticated |
| 7 | Anchor generation | `ledger.add_anchor` | current verified head | signed versioned statement | the chain currently verifies | ledger identity, position, head hash, time, key, previous anchor | independence from the operator | refuses to anchor a chain that does not verify, or a stale position |
| 8 | External anchor publication | `estcheck/anchor.py` | anchor statement | `heads/<date>.json`, OTS state | an external notary exists | (when published) a record outside the operator's control | rollback resistance while the stamp is `pending_ots_stamp` | published head is marked `externally_anchored: false` until a real stamp exists |
| 9 | Evidence eligibility | `receipt.build_receipt` | domain view + citation set | eligible evidence or refusal | cited records are the dependency set | that every cited record is authenticated | that the evidence is sufficient | raises `EvidenceNotAuthenticated`; the override is explicit and stamped |
| 10 | Assessment composition | `engine.verify_domain` | eligible evidence | signals, verdict, material flags, unverified list | rule version | which conclusions the versioned rules justify | that the rules are correct or complete | abstains to `INSUFFICIENT COSTLY EVIDENCE` |
| 11 | Receipt generation | `receipt.build_receipt` | assessment | receipt body with dependencies, authentication, time semantics | nothing beyond the above | a reproducible statement of what was known at issuance | that anything outside the receipt was examined | refuses when integrity is not fresh and ok |
| 12 | Receipt authentication | `receipt._sign` | receipt body | `receipt_hash`, v2 domain-separated signature, `key_id` | the key is available | that these exact bytes were signed by that key | who relied on it, or when | raises `ReceiptSigningUnavailable`; no unsigned receipt is ever stored |
| 13 | Export | `cleanroom.export_ledger` | ledger | export with records, anchors, public keys, `note` | none | a self-describing artifact | the issuer's authenticity — the artifact chose its own keys | embedded keys labelled structural only |
| 14 | Independent verification | `cleanroom.verify_export` | export + verifier-supplied trust anchor | properties, trust mode, limitations | the verifier obtained the anchor out of band | structure, chain, signatures under the supplied anchor, anchor consistency | that a source claim is true, or that nothing was omitted outside the exported range | `unknown_issuer` / `structural_only` never report `ok` |
| 15 | Case acceptance | `case_control` | verified receipt + case events | signed case-event chain | the buyer's policy is the buyer's | who attached what, what they decided, and when | that the decision was wise or authorized commercially | unknown verdict, abstention, expiry, backdating and pre-receipt decisions are refused |
| 16 | Policy evaluation | `verdicts` | verdict + disposition | acceptance allowed / blocked, with reason | policy version | that the disposition is internally consistent with the evidence state | that the customer's policy is adequate | explicit refusal reasons, no fallthrough |
| 17 | Commercial decision documentation | receipt + case archive | signed artifacts | portable evidence bundle | the buyer retains it | what was known, when, by whom, with what limitations | liability transfer of any kind | replay reports which key verified the bundle |

---

## Property reference

A consumer should ask for the property it needs. `ok` is a compatibility aggregate and is
defined per function:

**`ledger.verify_chain()`**

- `ok` — structure valid, hash chain valid, no invalid signatures, no signature naming a key
  this ledger never held, no unsigned record after signing began, current head signed, and
  anchors consistent with the records present. It does **not** mean every record is
  authenticated; read `fully_authenticated`.
- `fully_authenticated` — every record authenticated under this verifier's keyring.
- `legacy_unsigned_records` / `unsigned_after_signing` — the disclosure, split by position.
- `signature_tail`, `anchors_valid`, `anchor_checks`, `ledger_id`, `signing_capable`.

**`receipt.verify_receipt()`**

- `ok` — structure, hash, signature, issuer key match, and contract (receipt type vs verdict).
- `properties` — `structure_valid`, `hash_valid`, `signature_valid`, `issuer_key_match`,
  `contract_valid`, `evidence_dependencies_declared`, `evidence_dependencies_valid`,
  `evidence_claimed_authenticated`.
- `verification_mode`, `signature_version`, `contract_problems`, `dependencies`, `limitations`.

**`cleanroom.verify_export()`**

- `ok` — external trust anchor supplied, no structural/chain/signature problems, anchors
  consistent, and at least one record. Never true in `structural_only` or `unknown_issuer`.
- `properties` — `structure_valid`, `hash_chain_valid`, `record_signatures_valid`,
  `unsigned_tail`, `anchors_valid`, `issuer_authenticated`, `trust_anchor_external`,
  `embedded_keys_ignored`, `rollback_detected`.

**`case_control.case_state()`**

- `verdict_state`, `receipt_verified`, `evidence_sufficient`, `policy_acceptance_allowed`,
  `human_accepted`, `check_accepted`, `acceptance_blocked_reason` — kept separate on purpose.
  `check_accepted` is the only field that means "accepted under the recorded policy".

---

## Where each stage can lie, and what stops it

| Lie | Stopped by |
|---|---|
| A record that was never signed looks like one that was | per-record authentication with an explicit `legacy_unsigned` class |
| An unsigned record appended by a database writer passes | append refuses without a key; unsigned-after-signing fails verify |
| An anchor's position or time is edited to hide truncation | anchor verification reads the signed statement, not the columns |
| A receipt asserts a conclusion from fabricated evidence | eligibility gate before composition |
| An artifact supplies its own trust anchor | external material wins; embedded keys are reported as ignored |
| A forged key id causes fallback to an attacker key | unknown key id is a failure, never a fallback |
| A short history is presented as a long one | anchors, head discovery by hash, duplicate detection, rollback status |
| An outage is reported as continuity | observation outcomes gate continuity |
| Delivery or assessment time is presented as observation time | `time_semantics` block on every receipt |
| A failed check exits zero | exit-code mapping in `trust.exit_code_for`, used by every command |
| A stale verification is presented as current | `integrity_state` carries `checked_at`, `age_seconds`, `fresh` |

---

## Signed object inventory

| Artifact | Domain string | Version | Authenticated fields | Unauthenticated fields | Replay constraints |
|---|---|---|---|---|---|
| Observation record | `observation` | 1, 2 | `record_hash` (covers id, observed_at, domain, source, fetch_method, http_status, payload, evidence_quality, provenance_class, negative_evidence, schema_version, prev_hash) | `signature`, `key_id`, `signature_scheme` and any non-projected column | bound to position by `prev_hash`; a signature from another record or ledger fails |
| Evidence receipt | `receipt` | 1, 2 | `receipt_hash` over the whole body except hash/signature/key_id | `signature`, `key_id`, `signature_version` | bound to ledger by `ledger_id` + `head_hash` + `dependencies` |
| Anchor | `anchor` | 1, 2 | v2: versioned statement (format, ledger id, chain head, head hash, anchored_at, previous anchor hash) | `destinations`, `id` | discovered position from head hash; column/statement disagreement fails |
| Case event | `case-event` | 1, 2 | `record_hash` over the event fields + `prev_hash` | `signature`, `key_id`, `signature_version` | chained; bound to a receipt id and hash |
| Case archive | `case-archive` | 2 | digest over the exported snapshot + current receipt | `archive_proof` | requires the bundle's own case ref and receipt binding |
| Backup manifest | `backup-manifest` | 2 | file hashes + represented ledger state | paths, `previous` history ordering | chained by `previous_manifest_hash` |
| Case-batch manifest | `case-batch-manifest` | 2 | manifest digest over run metadata + rows | `signature`, `signature_version` | verifier must supply `--public-key`; bundled key must match |

Version 1 signatures are accepted only for artifacts that declare no version, and are always
reported as version 1. Nothing is ever re-signed into version 2.

---

## Adding a new artifact type

1. Add the domain constant to `estcheck/trust.py`.
2. Sign with `sign_artifact(...)`, verify with `verify_artifact(...)`; never call `keys.sign`
   on a digest directly from a new module.
3. Persist the signature version alongside the signature.
4. Report the artifact's own version and authenticated field list.
5. Add a control test proving a signature from another domain does not verify here.
6. Add the artifact to the inventory above and, if it changes what can be claimed, to the
   governing specification.
