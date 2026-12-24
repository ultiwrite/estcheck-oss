# Deliberate historical collection

`cohort.json` is the initial commercial cohort: 60 entities across fifteen categories, each with at
most three decision-relevant web surfaces plus registry surfaces. It is a collection target, not a
customer list and not traction.

## Registry surfaces

`rdap` and `certificate` in an entity's `surfaces` are **not web pages**. They answer a structured
question about the domain itself:

- `rdap` — registration status, registrar, creation and expiry, nameserver count, handle. Registrant
  personal information is deliberately not retained.
- `certificate` — certificate-transparency records: count, issuers, earliest validity start.

Both are collected **even when the entity's website refuses automated access**, so a bot wall cannot
remove a business from the corpus. Certificate records obtained today describe certificates issued
earlier; they are not observations EstCheck made in the past, and the retention semantics say so.

## Reading the collector's output

Each stored surface now carries `proposition_count` and `proposition_summary`. An unchanged re-read
is not stored again, but if it is byte-identical to an earlier reading, propositions extracted from
it are attached to the **original** observation with its original retrieval time, a `reread` marker
and an explicit limitation. That is how a corpus collected before proposition extraction developed
its commercial meaning without a single historical record being rewritten.

## Why these surfaces

Terms, refund, cancellation, privacy, pricing, service and API documentation are the pages whose
change alters a commercial decision: whether a refund is still available, whether a subscription
renews, who the represented operator is, what a price includes, whether an advertised capability
still exists. They are also the pages most likely to disappear or be silently edited without any
archived copy being consulted.

## Rules the collector follows

- **robots.txt first.** Fetched once per domain; a disallow skips that surface and stores nothing.
- **One hop, bounded.** Homepage, then at most three discovered or conventional surfaces per run.
- **One attempt per surface per run.** No retry storms, no crawling, no authentication bypass.
- **Budgeted.** Request cap, delay and timeout are explicit arguments (`--max-requests`,
  `--delay`, `--timeout`).
- **Deduplicated.** If normalized content is unchanged, nothing is stored and the surface is
  counted as unchanged; the read is a retrieval attempt, not a new observation.
- **Excerpts only.** A bounded excerpt plus full raw, normalized and semantic digests. Full page
  text is deliberately not retained.
- **Failures are facts, not findings.** 403, 429, 5xx and timeouts are recorded as unreadable. A
  404 is recorded as a surface that no longer answers at that location, with the explicit note
  that it may have moved or be served differently, never as "the business disappeared".

## Selection bias, stated

13 of the 36 initial entities are bot-walled, rate-limited or unreachable from a plain HTTPS
client. Coverage is therefore skewed toward permissive sites. This is a property of the
collection method, not evidence about those counterparties.

## Running it

```bash
ESTCHECK_HOME=<data-dir> python3 ledger.py collect --cohort collection/cohort.json --summary
ESTCHECK_HOME=<data-dir> python3 ledger.py assets
```

`run_daily.sh` invokes both collection and monitor passes before verification and anchoring. That
script is cron-compatible; whether a cron entry actually exists on a host is an operational fact
to state, not to assume.
