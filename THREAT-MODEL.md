# EstCheck — Threat Model

## Attack surfaces and mitigations

| Threat | Surface | Mitigation | Status |
|---|---|---|---|
| SSRF / DNS rebinding via user-supplied domains | `fetch_site` on arbitrary domains | netguard: https-only, port 443 only, userinfo/unicode/%-encoded hosts refused, all resolved IPs must be public (incl. IPv4-mapped IPv6, link-local, metadata), mixed public/private answers refused | implemented + tested |
| TOCTOU / DNS rebinding between validation and connection | transport | **fixed in Wave 3**: connection is pinned to the validated IP (`PinnedHTTPSConnection`) while SNI + certificate checks use the original hostname — the socket never re-resolves | implemented + tested |
| Redirect to internal metadata (169.254.169.254) | redirect following | each redirect hop re-resolved + re-validated; loops capped at 3 hops | implemented + tested |
| API key theft / replay | `X-API-Key` | keys stored server-side, revocable (`key-revoke`), per-key rate limits, usage logged | implemented |
| Rate-limit evasion (concurrency) | `/v1/check` | whole check under RLock; concurrent test enforces limit | implemented + tested |
| Anonymous abuse / enumeration | free check, dispute | per-IP anon limit 5/min on both; domain validation; dispute size caps (64KB body, 5000-char detail) | implemented + tested |
| Oversized payloads / DoS | dispute POST, check params | Content-Length cap 64KB; domain regex; bounded source timeouts + retries | implemented |
| Unsigned record appended by a database writer | SQLite file | append refuses without a usable signing key; an unsigned record after signing began fails verification; a legacy prefix is classified and disclosed | implemented + tested |
| Ledger tampering | SQLite file | hash chain + per-record Ed25519 authentication + anchors that sign a versioned statement (identity, position, head, time, previous anchor); rewriting any covered column is detected | implemented + tested |
| Truncation / rollback | SQLite file + anchors | anchored head discovered by hash, so a rewritten `chain_head` cannot hide truncation; rollback refusal on restore; published-anchor comparison in the clean-room verifier | implemented + tested; **independent rollback resistance pending external publication** |
| Receipt asserts a conclusion from fabricated evidence | receipt composition | eligibility gate refuses unauthenticated cited evidence; integrity suspension blocks issuance when verification is not fresh and ok | implemented + tested |
| Artifact supplies its own trust anchor | clean-room verification | verifier-supplied key wins; embedded keys are structural only and reported as ignored; unknown issuer never returns `ok` | implemented + tested |
| Cross-artifact / cross-ledger signature reuse | signatures | per-artifact signing domains at version 2; unauthorised-key and wrong-domain signatures fail | implemented + tested |
| Receipt claims more authentication than its evidence | receipt body | `evidence.authentication` is derived from the cited records; ledger-level legacy disclosure is stamped on every receipt | implemented + tested |
| Operational marker counted as counterparty evidence | observation classification | observation outcomes gate continuity; only successful observations answer a question | implemented + tested |
| Failure reported as success | CLI, daily job, HTTP | exit-code mapping; `/health` and `/ready` return 503 when not ready; `/live` is process-only; issuance suspends on stale or failed integrity | implemented + tested |
| Signing-key compromise / silent rotation | keys dir | no silent regeneration; corrupt key raises; rotation archives old pub; clean-room verification with public keys only | implemented + tested |
| Anchor rollback / OTS misrepresentation | anchor repo | anchor prefix check in clean-room verifier; OTS files marked `pending_ots_stamp` until calendar-confirmed | implemented; OTS submission pending (founder act) |
| Source outage → false negative/churn | sources | source-unavailable observations; churn needs two consecutive successful diffs | implemented + tested |
| Malicious provider responses / parser exploitation | HTML/JSON parsing | regex extraction only (no HTML eval), JSON parsed defensively, payload size bounded by timeout | partial — parser fuzzing not yet done |
| Secrets in repo | keys/, ledger.db | gitignored; CI secret scan added | implemented |
| Supply-chain / dependency compromise | pip deps | CI: pip-audit step added; deps pinned by CI install line | implemented |
| SQLite locking under multi-process cron+API | shared ledger.db | WAL + busy_timeout 10s + check_same_thread=False + app-level RLock | implemented |

## Unresolved risks

- ~~IP-spoofing behind proxies~~ **RESOLVED Wave 4**: `X-Forwarded-For` honored only when the direct peer is in `ESTCHECK_TRUSTED_PROXIES`; otherwise peer IP used; malformed headers fall back safely (7 tests). Deployment requirement: set `ESTCHECK_TRUSTED_PROXIES` to the hosting platform's proxy CIDRs — documented in README/DEPLOY.
- OTS calendar submission not yet performed — no external timestamp exists yet, and no head is published outside the operator's control. Until then, rollback resistance is local and must be described that way.
- No off-box backup exists. The ledger lives in one failure domain.
- One signing key signs observations, receipts, anchors, case events, archives and manifests. Domain separation prevents cross-artifact reuse of a signature; it does not confine the blast radius of a key compromise.
- Delivery and decision times are not covered by any signature. Delivery is recorded as an unsigned execution event; the decision belongs to the relying party.
- CFPB permanently unavailable (endpoint retired 2026-12-02); contributes "unavailable" only.
- Fixed-host provider APIs (rdap.org, crt.sh, banks.data.fdic.gov, archive.org) use the system resolver without pinning — accepted risk (provider-controlled hosts, not user-influenced).
- Parser fuzzing now covers HTML claims, verdict inputs, and export/ledger mutation (seeded, 550+ iterations); no unhandled crashes remain, but fuzzing is not proof of correctness.
