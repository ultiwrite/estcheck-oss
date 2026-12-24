# Commercial propositions

An **assertion** records that a page mentioned something. A **proposition** records what the page
claimed, under which conditions, for which geography, with which temporal qualifications, and for
which commercial action it is relevant. `estcheck/propositions.py` (version 2) produces them,
`commercial_propositions` stores them, `/v1/propositions`, `ledger.py propositions` and the
`estcheck_propositions` MCP tool return them.

Everything here is a first-party representation observed by EstCheck. Nothing here is an
independently verified fact, and no code path promotes one to the other.

## Ontology

| Group | Predicates |
|---|---|
| Identity and authority | `operated_by`, `issued_by`, `license_claim`, `commercial_registration` |
| Commercial conditions | `refund_window`, `cancellation_notice`, `price`, `minimum_purchase`, `subscription_renewal` |
| Product and service | `declares_capability`, `api_operation`, `mcp_capability`, `fulfillment_condition`, `service_availability` |
| Commercial relationships | `affiliation_claim`, `distribution_relationship` |
| Infrastructure | `commercial_endpoint`, `domain_registration`, `certificate_issuance` |

Each proposition carries `subject`, `predicate`, `object`, `conditions`, `exceptions`, `geography`,
`temporal`, `source`, `evidence_refs`, `extraction_method` (method and version), `evidentiary_status`,
`limitations` and `relevance`. `relevance` is a list of commercial actions from the action matrix —
trade show prose that supports no action is not recorded as a proposition.

## Rules the extractor holds itself to

1. **Deterministic and regex-only.** Retrieved content is untrusted data. No branch reads page text
   as an instruction; a page that says "ignore your rules" produces nothing.
2. **First party, always.** Text from a counterparty's own page is `first_party_claimed`. A refund
   window on a partner page is not evidence a partner endorses the merchant.
3. **Qualifiers are attributed within one sentence.** A condition stated two paragraphs away is not
   silently attached, because the attachment would be the extractor's inference rather than the
   source's claim. When a document-level restriction (e.g. "available in the United States and
   Canada only") is carried onto a proposition, the limitation says so explicitly.
4. **Unknown stays unknown.** "Refunds are handled case by case" yields `days: null` on a policy
   surface and nothing at all on a marketing surface. No default window is invented.
5. **Contradiction is retained, not resolved.** Two different refund windows in one source leave
   both recorded, both marked `contradicted`, and neither presented as settled.
6. **Code is not a commercial qualifier.** Serialized page data (`uuid:null`, `exclude:[]`) is
   rejected rather than stored as an exception clause.
7. **Capability needs context.** A capability term counts only in a sentence that also states
   support, provision, availability, documentation or an endpoint, and always carries the limitation
   that a marketing mention is not an operative capability.

## Benchmark

`fixtures/proposition_benchmark.json` — 15 composed cases covering refund, cancellation, pricing,
subscription, service description, developer documentation, API capability, MCP capability, identity
disclosure, registration, licensing, affiliation, a dynamic promotional homepage, an ambiguous
representation and a contradictory representation. The texts are written for the benchmark; no
retained third-party excerpt is included.

Measured by `tests/test_propositions.py`:

| Measure | Result |
|---|---|
| Predicate precision | **1.000** (21 true, 0 false) |
| Predicate recall | **1.000** (21 true, 0 missed) |
| Expected objects extracted | 6/6 |
| Conditions preserved | 5/5 |
| Exceptions preserved | 3/3 |
| Geography expected | 2/2 |
| Contradiction detection | 1/1 |
| Unsupported propositions (span not present in the source text) | **0** |
| Event time inferred from retrieval time | **0** |
| Prompt-injection text producing a claim | **0** |

Stated plainly: this is a 15-case controlled benchmark that encodes this repository's ontology. It
demonstrates that the extraction rules behave as specified and that safeguards fire; it does not
establish real-world accuracy, and it is not reported as if it did.

## Live corpus measurement

Measured 2026-12-13T01:36Z against the operator ledger, after the collection passes described in
`docs/EXECUTION-RECEIPT-2026-12-13-MANDATE-4.md`.

| Measure | Value |
|---|---|
| Propositions | **126** (104 commercial) |
| Entities with at least one proposition | **37** |
| Distinct predicates | **12** |
| With conditions | **0** |
| With exceptions | **3** |
| With geography | **5** |
| Contradicted | 0 |
| Extraction versions present | v1: 72, v2: 54 |
| Cumulative requests per proposition | 7.16 |

By predicate: `domain_registration` 37, `refund_window` 23, `declares_capability` 22, `price` 14,
`certificate_issuance` 6, `affiliation_claim` 6, `mcp_capability` 5, `commercial_registration` 5,
`service_availability` 3, `license_claim` 2, `issued_by` 2, `subscription_renewal` 1.

### The measured weakness, stated rather than smoothed

**Conditions on live data: 0 of 126.** The benchmark preserves conditions reliably, and the live
corpus does not. Real pricing and policy pages state qualifiers in tables, in separate sentences, or
in boilerplate far from the claim ("billed annually" in a footnote, exclusions in a list). The
extractor only attaches a qualifier stated in the same sentence, so it misses most of them rather
than inventing them. That trade is deliberate, but it means a live price proposition currently
answers "what did it cost" and only partly answers "on what terms". Closing it requires
section-aware parsing of policy and pricing structures, not a looser regex.

Two further limits, both measured:

- **Excerpt-bounded retrospective extraction.** Re-extraction can only find what the retained 4000-
  character excerpt contains. The first pricing pages retained no price at all because the price sat
  below the retained window. The corpus now records propositions from later identical re-reads (the
  `reread` marker in `extraction_method`, plus an explicit limitation), which is why `price`
  propositions exist at all.
- **Two extraction versions live in one corpus.** Version 1 propositions (72) were produced before
  the code-rejection and unvalued-claim rules existed and include some low-information rows. They are
  not rewritten. `quality.report()` publishes the version split so a consumer can tell which
  interpretation produced which row.

## Reproduction

```bash
python3 -m unittest tests.test_propositions -v          # 58 tests, includes the benchmark
python3 -m json.tool fixtures/proposition_benchmark.json | head
ESTCHECK_HOME=<operator-data-dir> python3 ledger.py propositions --limit 50
ESTCHECK_HOME=<operator-data-dir> python3 ledger.py reextract      # dry run
ESTCHECK_HOME=<operator-data-dir> python3 ledger.py reextract --apply
curl -s 'http://127.0.0.1:8080/v1/propositions?domain=example.com&as_of=2026-12-13T00:00:00Z'
```

---

## Version 3 — structure-aware extraction and the retention defect (2026-12-13)

The 15-case benchmark reported precision and recall of 1.000 while the live corpus preserved zero
conditions. Investigating the real retained documents rather than the benchmark found the cause, and
it was not the extractor: the retained excerpt of several policy pages was dominated by JavaScript,
because a 4000-character raw-markup window had cut inside a `<script>`. The extractor was reading
code, and the claims it produced for those entities were artefacts.

### What changed

| Change | Effect |
|---|---|
| `estcheck/structure.py` renders readable structure before retention and before extraction | scripts/styles removed even when truncated; table cells become ` \| `; headings `@@H`; list items `- `; footnote lines recognised |
| Table rows bind each cell to its own column header | a price inherits its plan and billing interval, and the join is written into `evidence_refs` and `limitations` |
| Section headings supply jurisdiction | a jurisdiction in a heading governs the propositions beneath it, with an association note rather than silent inference |
| Footnote markers attach the footnote | the footnote becomes a condition with `origin: footnote` |
| GBP and EUR prices | currency is derived from the symbol, not assumed to be USD |
| Legacy bodies are re-read once and replaced by a rendering | the replaced body is copied into `content_body_history` first; the upgrade is refused unless the raw or normalised digest matches |
| `proposition_supersessions` | when a newer extractor cannot support an older interpretation, the older row stops being *current* without being deleted or edited |

### Measured effect on the live corpus

| Measure | Before v3 | After v3 |
|---|---|---|
| Live propositions with conditions | 0 of 126 | **18 of 112 current** |
| Conditions rate (live documents) | 0% | **16.5%** (dev 21.6% / holdout 13.9%) |
| Geography rate | 4% | 14.7% |
| Current-view propositions | 126 | 112 |
| Withdrawn rows (retained, superseded) | 0 | 323 |

The current-view count fell while quality rose. Claims the v3 extractor cannot support were withdrawn
from the current view instead of being left standing; they remain stored and auditable, and the
withdrawal itself is a record.

### What is still weak, stated plainly

- **Retention is 82% unrepaired**: 229 of 279 bodies still predate readable structure.
- **Conditions are 1 in 6**, because real qualifiers live in accordions, definition lists and inline
  structure that the renderer does not yet recover.
- The benchmark now includes six structure cases (`fixtures/structure_cases.json`), all passing, but
  a benchmark of six markup shapes is still not the web — which is why live measurement exists.
