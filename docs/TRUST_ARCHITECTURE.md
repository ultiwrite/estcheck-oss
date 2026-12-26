# Independent Trust & Verification Architecture (EstCheck v0.9.0 — Project ARCHĒ)

**License:** Apache-2.0 · **Copyright:** 2026 DWS Offshore Fund

## 1. Fundamental Trust Boundary: Cryptographic Integrity vs. Scientific Validity

EstCheck draws an **explicit, non-negotiable separation** between cryptographic integrity and scientific truth:

| Property | What EstCheck Proves Mathematically | What EstCheck Does NOT Prove |
|---|---|---|
| **Cryptographic Integrity & Authorship** | Exact payload bytes were committed to an append-only SHA-256 chain, signed by a specific Ed25519 key, included in an RFC 6962 Merkle tree, and (where anchored) existed prior to an external RFC 3161 TSA timestamp. | Does **not** prove the underlying scientific claim is true, unbiased, or free of misconduct. |
| **Structural Evidence Dependency** | Quantifies observed/inferred shared foundations (cohorts, datasets, benchmarks, primary studies, pipelines), guaranteed-PSD Kish $N_{\text{eff}}$, and Manski partial-identification `[L, U]` bounds under explicit model assumptions. | Does **not** equate structural fragility with scientific falsity, nor treat contextual ties (funding/institution/authorship) as primary epistemic dependence. |

A digitally signed error is still cryptographically intact — which is why EstCheck maintains **permanent append-only signed corrections** (`site/data/corrections.json`, currently 6 signed records) alongside immutable historical exports.

## 2. Independent Verification Without Trusting `estcheck.com`

An unaffiliated auditor can verify every published EstCheck artifact offline without trusting `estcheck.com`, its Cloudflare Worker, or its maintainers:

1. **EDX v0.3.0 Bundle Verification (3 Zero-Shared-Code Languages — 286/286 Conformance):**
   - Python: `estcheck edx validate <bundle.edx.json>`
   - Node.js 20+ / Browser ESM: `node packages/edx-js/bin/edx-validate.mjs <bundle.edx.json>`
   - Go 1.22+ stdlib: `go -C packages/edx-go run ./cmd/edx-validate <bundle.edx.json>`
   - External validator conformance runner: `python3 conformance/edx-conformance-runner.py --suite conformance/edx-v0.3 --cmd "<validator> {file}"`
   - All three independently implement normative RFC 8785 JCS (`rfc8785-jcs`), duplicate-key rejection, depth-32 / 10 MiB resource bounds, and cyclic-ancestry detection with 0/286 fixture disagreements and 0/200 differential fuzz disagreements.
2. **Offline Ledger Export Verification (All 5 Programs):**
   ```bash
   estcheck-verify site/data/arche-ledger-export.json --public-key site/data/arche_public_key.pem
   estcheck-verify site/data/theorema-ledger-export.json --public-key site/data/theorema_public_key.pem
   estcheck-verify site/data/axioma-ledger-export.json --public-key site/data/axioma_public_key.pem
   estcheck-verify site/data/episteme-ledger-export.json --public-key site/data/episteme_public_key.pem
   estcheck-verify site/data/aletheia-ledger-export.json --public-key site/data/aletheia_public_key.pem
   ```
3. **Browser-Side Client-Only Verification:**
   Public pages at `/verify`, `/arche`, `/theorema`, `/axioma`, and `/workspace` run real WebCrypto Ed25519 + SHA-256 verification directly inside the visitor's browser with zero server uploads.

## 3. Historical Public Key Registry, Rotation, Compromise Recovery & Revocation

EstCheck uses **program-scoped key rotation**: every major research program maintains its own dedicated Ed25519 keypair whose private key never enters public Git, while its public key PEM is archived immutably so historical exports remain verifiable indefinitely:

| Program / Release | Key ID | Status | Ledger Export | Archived Public Key | External RFC 3161 TSA |
|---|---|---|---|---|---|
| **Project Aletheia (`v0.5.0`)** | Historical | Active (Archived) | `site/data/aletheia-ledger-export.json` | `site/data/aletheia_public_key.pem` | None (pre-TSA era) |
| **Project EPISTEME (`v0.6.0`)** | Historical | Active (Archived) | `site/data/episteme-ledger-export.json` | `site/data/episteme_public_key.pem` | None (pre-TSA era) |
| **Project AXIOMA (`v0.7.0`)** | Historical | Active (Archived) | `site/data/axioma-ledger-export.json` | `site/data/axioma_public_key.pem` | None (pre-TSA era) |
| **Project THEOREMA (`v0.8.0`)** | `3a8c972f6b3b7fa3` | Active (Archived) | `site/data/theorema-ledger-export.json` | `site/data/theorema_public_key.pem` | `site/data/theorema-ledger-export.tsr` (Sectigo R37) |
| **Project ARCHĒ (`v0.9.0`)** | `7e1fb175ebc2e4cb` | **Active (Current)** | `site/data/arche-ledger-export.json` | `site/data/arche_public_key.pem` | `site/data/arche-ledger-export.tsr` (Sectigo R37) |

### Key Compromise Recovery & Revocation Protocol
1. **Zero Silent Overwrite:** Public key PEM files for prior programs are NEVER deleted or overwritten.
2. **Signed Revocation Record:** If a signing key is ever suspected of compromise, maintainers append a signed revocation entry (`correction_type: "key_revocation"`) to `site/data/corrections.json` naming `revoked_key_id`, `revoked_after_utc`, and the last known-good externally timestamped `head_hash` (anchored by RFC 3161 TSA).
3. **Recovery via External TSA Boundary:** Records committed and externally timestamped via RFC 3161 TSA **strictly prior** to `revoked_after_utc` remain cryptographically verifiable as historical truth of existence; any record signed after `revoked_after_utc` under the compromised key MUST be rejected by verifiers.
4. **Fresh Key Issuance:** Subsequent releases issue a fresh keypair and cross-sign the continuity transition record.

### Cryptographic Algorithm Agility
- Every ledger record carries an explicit integer `signature_scheme` (`2` = Ed25519 domain-separated canonical JSON v2) and every anchor carries `format_version: 2`.
- Future post-quantum or dual-signature schemes (e.g., Ed25519 + ML-DSA-65 hybrid) can be introduced under `signature_scheme: 3` without breaking offline verification of historical `signature_scheme: 2` chains.
- Hash agility: `content_sha256` in EDX and `record_hash` in the ledger bind explicitly to SHA-256 today; any future hash upgrade introduces versioned field names rather than silently redefining existing digests.

## 4. External Temporal Witnessing (Live Sectigo RFC 3161 TSA Tokens)

Local Ed25519 signatures prove *who* signed a ledger root, not *when* it existed. EstCheck anchors current releases to an independent RFC 3161 Time-Stamp Authority (**Sectigo Public Time Stamping Signer R37**, policy OID `1.3.6.1.4.1.6449.2.1.1`):

- **`v0.8.0` THEOREMA Witness:** `site/data/theorema-ledger-export.tsr` (`genTime: 2026-12-25T23:38:52Z`, serial `0x0AAB13C908C81D5EF6E17B9BE18B6EE6CD4FA1F7`).
- **`v0.9.0` ARCHĒ Witness:** `site/data/arche-ledger-export.tsr` over `site/data/arche-ledger-export.json` (SHA-256 `266cd31c8dfdb55fcc7cb204d0d4873935b52b608677fcc6efc5548b3e625151`, `genTime: 2026-12-26T04:23:34Z`, serial `0x563A7719C14D4931B4BD1F43DE1FF7E7D77CAB92`).

Verify both offline using OpenSSL and your system root CA bundle:
```bash
openssl ts -verify \
  -data site/data/arche-ledger-export.json \
  -in site/data/arche-ledger-export.tsr \
  -CAfile /etc/ssl/certs/ca-certificates.crt
```

## 5. Supply-Chain & Package Distribution Integrity

While `estcheck` remains unclaimed on public PyPI (`HTTP 404`), users MUST NOT use unpinned `--extra-index-url` installs (which are exposed to dependency-confusion hijacking). EstCheck mitigates this via:
- Immutable bit-for-bit reproducible release wheels & sdists with `SHA256SUMS.txt`.
- Hash-pinned `requirements-estcheck-0.9.0.txt` usable with `pip install --no-deps --require-hashes -r ...`.
- CycloneDX 1.5 SBOM (`sbom.cdx.json`) and signed `release-manifest.json` archived immutably per version (`v0.6.0`–`v0.9.0`).
