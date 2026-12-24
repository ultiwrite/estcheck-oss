# Commercial interfaces — products, endpoints and limits

Three products share one evidence store and one trust layer. None of them is a separate
application, and none of them authorizes a commercial action.

## Product A — Historical commercial evidence

> "What did this counterparty's public terms, refund, cancellation, privacy, pricing or
> capability representations say, as of a date, and what changed since?"

- REST: `GET /v1/history?domain=<domain>&at=<iso8601>` and `GET /v1/changes?domain=<domain>&since=<iso>&consequential=1`
- MCP: `estcheck_history(domain, at)`, `estcheck_changes(domain, since)`
- CLI: `ledger.py history <domain> --at <iso>`, `ledger.py changes <domain> --since <iso> --consequential`
- Primitive: `historical_evidence`, `identify_changes`, `compare_representations`
- Bundle: `GET /v1/evidence?domain=&at=&limit=` (API key), MCP `estcheck_evidence_bundle`,
  CLI `ledger.py bundle <domain>` — one signed artifact composing the primitives above

Returns observations with their retrieval time, source, method, HTTP status, provenance class and
content digest; assertions with their own temporal block; an `applicability` verdict for the
requested instant; and the coverage limitation that history begins at the first observation.

It does not return page text in bulk, does not reconstruct history that was never recorded, and
does not present a later discovery as earlier knowledge.

## Product B — Counterparty and commercial endpoint verification

> "Who is this, what is independently observable about them, what is fresh, what contradicts, and
> what remains unknown?"

- REST: `GET /v1/check?domain=`, `GET /v1/primitives`, `GET /v1/primitives?name=...&params=...`,
  `GET /v1/capabilities`
- MCP: `estcheck_counterparty(domain)`
- CLI: `ledger.py check`, `ledger.py primitive <name> --params '{...}'`
- Primitives: `resolve_identity`, `current_evidence`, `verify_evidence_integrity`,
  `verify_source_provenance`, `evaluate_freshness`, `identify_contradictions`,
  `evaluate_source_independence`

Existing behaviour is preserved: the fixed pipeline still produces the verdict vocabulary
(`COHERENT` / `INCOHERENT` / `INSUFFICIENT COSTLY EVIDENCE`) with NOT VERIFIED lines printed.

## Product C — Commercial change monitoring

> "Tell me when a commercial term that matters actually changes, and show me the evidence."

- REST: `POST /v1/monitors` (API key), `GET /v1/changes?domain=`, `GET /v1/attestations/<id>`
- MCP: `estcheck_changes(domain, since)`
- CLI: `ledger.py monitors create|list|run|events`, `ledger.py collect --cohort collection/cohort.json`

A monitor is a subscription plus a bounded collection run over the subscribed surfaces. A monitor
*record* is not a schedule; a scheduler executing `ledger.py monitors run` is. The daily script
(`run_daily.sh`) now runs deliberate collection and monitors before verification and anchoring.

Events are backed by a stored observation and a change record. No event is emitted for a failed
retrieval, a bot wall, or a 404. Cosmetic changes are separated from consequential ones.

## Attestations and policy

- `GET /v1/attestations?subject=`, `GET /v1/attestations/<id>` — public verification of a stored
  attestation: signature, statement hash, temporal status, revocation, and an explicit list of
  what it does **not** establish.
- `POST /v1/policy` (API key) — evaluates a caller-supplied policy against stored evidence.
- CLI: `ledger.py attest issue|verify|revoke|correct|challenge|verify-challenge|show|list`,
  `ledger.py policy <domain> --policy policy.json`.

A policy evaluation always returns `action_authorized: false`, and the same fact under the
other spelling, `action_authorised: false`, so a consumer reading either name cannot mistake
a satisfied policy for permission. EstCheck supplies decision
infrastructure; the authorized actor decides.

## Authorized commercial outcomes

- `POST /v1/outcomes` (API key) — record an outcome with `asserted_provenance`, optional
  `attestation_id`, and an optional idempotency key. Identical submissions are rejected; a
  same-key retry replays the original record.
- `GET /v1/outcomes?subject=` — without a key, only confirmed public outcomes; with a key, all
  outcomes visible to that credential.
- `POST /v1/outcomes/{id}/confirm` — requires an attestation issued by the subject.
- `POST /v1/outcomes/{id}/dispute` — records a contested state.
- CLI: `ledger.py outcome-record`, `outcome-list`, `outcome-event`.

A self-reported outcome is never a public claim. No payment credentials are accepted. The record
states who asserted what, when, and the provenance level the presented artifacts support.

## Policy document

```json
{
  "policy_version": "estcheck-policy-1",
  "name": "supplier-onboarding",
  "requirements": [
    {"type": "identity_supported"},
    {"type": "registration_observed"},
    {"type": "evidence_freshness", "max_age_days": 90, "sources": ["rdap", "surface:terms"]},
    {"type": "no_material_contradiction"}
  ]
}
```

Outcomes: `requirements_satisfied`, `requirements_partially_satisfied`,
`additional_verification_required`, `material_contradiction`, `evidence_expired`,
`insufficient_evidence`. Each requirement reports satisfied / unsatisfied / unknown / expired /
contradiction with evidence references and a limitation.

## Authorization model

| Surface | Authorization |
|---|---|
| history, changes, assets, primitives catalogue, attestation verification | public, rate-limited |
| counterparty check | API key, or anonymous per-IP limit |
| policy evaluation, monitor creation | API key; tenant taken from the key |
| tenant-private content | readable only by the owning tenant |

A participant's evidence is not reused for another tenant. Deleted content keeps only digests and
a tombstone with the deletion reason.

## What is not exposed, deliberately

- No universal trust score.
- No endpoint that executes a payment, contract or denial.
- No bulk page-text download.
- No claim that a digest, signature or timestamp proves truth, authenticity or event time.
- No "safe to transact" language anywhere in a response.
