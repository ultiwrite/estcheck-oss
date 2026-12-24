# Security one-pager

- **Public-data-only collection.** No private transaction data, no PII beyond public business contact data, no credentialed sources.
- **Read-only query surface.** Query-based access only; no bulk ledger export is offered at any price.
- **Transport security.** All outbound fetches to user-influenced hosts use a pinned-IP, https-only, port-443 transport with per-hop redirect revalidation; private/loopback/link-local/metadata IPs refused (SSRF-hardened).
- **API security.** API keys revocable server-side; per-key and per-IP rate limits enforced under concurrency; `X-Forwarded-For` honored only from explicitly configured trusted proxies; input validation and payload size caps; no secrets in the repo (CI secret scan).
- **Evidence integrity.** Append-only SHA-256 hash chain, Ed25519-signed records, daily signed anchors, OpenTimestamps stamp (pending calendar submission — honestly labeled), clean-room verification with published public keys only.
- **Key custody.** Collector private key file-local, mode 0600, gitignored; rotation archives old public keys; lost key = signing halts (never silent rotation).
- **Operational.** WAL SQLite with busy timeout; tested backup/restore with post-restore chain verification; daily job exits non-zero on integrity failure; missed-anchor alarm.
