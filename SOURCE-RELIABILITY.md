# EstCheck — Source Reliability

All sources are free public providers. No paid APIs. Acquisition states are strictly distinguished: **positive observation**, **scoped negative result** ("none found" with source/terms/date-range/coverage), **source unavailable** (outage/error — never evidence of absence), and **unverified assertion**.

## Providers

| Source | Purpose | Evidence quality | Endpoint class |
|---|---|---|---|
| RDAP (rdap.org) | domain registration, registrar, nameservers, events | registry | fixed host, domain in path |
| crt.sh | certificate transparency history | log | fixed host, domain in query |
| CFPB complaint DB | consumer complaints by company | registry | fixed host — **see note** |
| FDIC BankFind | bank identity + charter status | registry | fixed host, name in query |
| Wayback Machine | archived site snapshots (bot-wall fallback) | web | fixed host, snapshot URL re-validated |
| Merchant site (direct) | claims extraction | web / web_botwalled | user-influenced host — netguard |

## Live probe results (fresh 2026-12-03T04:53–04:56Z, 6 domains: example.com, perfectgift.com, etsy.com, wayfair.com, cardcash.com, target.com; prior 2026-12-02 5-domain run in git history)

| Source | Availability | Health class | Avg latency | Notes |
|---|---|---|---|---|
| rdap | 6/6 (100%) | healthy | ~122 ms | reliable |
| fdic | 6/6 (100%) | healthy | ~1.2 s | reliable |
| wayback | 6/6 (100%) | healthy | ~1.2 s | snapshot URLs sometimes http:// → upgraded to https; bare-domain misses retried as www.<domain> |
| site (direct) | 6/6 (100%) | healthy | ~2.2 s | perfectgift/wayfair direct 200 this run; bot-walled 403s still possible → Wayback fallback |
| crtsh | 1/6 (17%) | **temporarily_unavailable** | ~17.9 s | degraded further vs 2026-12-02 (80%); 502s dominate; flap recorded as source-unavailable, never churn |
| cfpb | 0/6 (0%) | **permanently_unavailable** | ~492 ms | all probed endpoints (v1, v2, /ccdb, files.consumerfinance.gov bulk CSV) return 404 HTML as of 2026-12-02/03 — API retired; **decision: keep source dormant with explicit classification, never negative evidence**; no reliable free per-query replacement found |

Probe command: `python3 ledger.py probe --domains <file>` (records into `source_health`; `source_health_report` adds health classes: healthy ≥99%, degraded ≥50%, temporarily_unavailable >0%, permanently_unavailable 0%, not_yet_verified no probes). Etsy/Wayfair claims extraction: live fetch reachable (wayfair direct 200; etsy via www Wayback snapshot) but full claims extraction on live bot-walled pages remains only partially verified — do not claim complete live coverage.

## Acquisition state model (four distinct states, never conflated)

1. Successful HTTP response ≠ 2. valid provider response ≠ 3. successfully parsed evidence ≠ 4. evidence relevant to the subject. Each observation records fetch route, HTTP status, `fetched_at` vs `observed_at`, and (for negatives) full search scope.

## Reliability rules enforced

- Bounded retries (2 retries, backoff) on transient connection errors; HTTP 5xx/403/429 trigger the next fetch route, not a verdict.
- Outage → source-unavailable observation; churn requires two consecutive successful differing observations.
- Every negative result carries scope (source, search terms, date range, coverage note).
- `fetched_at` (retrieval) recorded separately from `observed_at` (ledger write).
- Fetch route + HTTP status recorded per observation; fetch attempts are preserved in the payload.
- SSRF netguard on all user-influenced URLs: https-only, DNS-resolved IPs must all be public (private/loopback/link-local/reserved refused), redirects re-validated hop by hop.

## Known limitations

- CFPB permanently unavailable (endpoint retired 2026-12-02); kept as unavailable, never negative.
- crt.sh degraded (80%, ~12 s); its contribution is CT-log history only.
- Bot-walled fallback is Wayback-snapshot based (no browser); live-verified for perfectgift.com (direct 403 → snapshot 200) and wayfair.com (direct 200); etsy.com resolves via www snapshot but full live claims extraction on bot-walled pages is only partially verified.
- No source is allowed disproportionate verdict influence: verdicts enumerate per-signal evidence; a single flapping source cannot flip a bucket.
