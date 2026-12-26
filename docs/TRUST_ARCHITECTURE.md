# Independent Trust & Verification Architecture (EstCheck v0.8.0)

**License:** Apache-2.0 · **Copyright:** 2026 DWS Offshore Fund

## 1. Fundamental Trust Boundary: Cryptographic Integrity vs. Scientific Validity

EstCheck draws an **explicit, non-negotiable separation** between two distinct claims:

| Property | What EstCheck Proves Mathematically | What EstCheck Does NOT Prove |
|---|---|---|
| **Cryptographic Integrity & Authorship** | Exact payload bytes were committed to an append-only hash chain, signed by a specific Ed25519 key, included in an RFC 6962 Merkle tree, and (where anchored) existed prior to an external RFC 3161 TSA timestamp. | Does **not** prove the underlying scientific claim is true, free of bias, or free of misconduct. |
| **Structural Evidence Dependency** | Quantifies observed/inferred shared foundations (cohorts, benchmarks, primary studies, pipelines) and counterfactual support loss under explicit model assumptions. | Does **not** equate structural fragility with scientific falsity, nor equate contextual ties (funding/institution/authorship) with dependence. |

A digitally signed lie is still cryptographically intact — which is why EstCheck binds **append-only signed corrections** (`site/data/corrections.json`) and **reproducible public input manifests** (`reproduce/manifest.json`) alongside every cryptographic commitment.

## 2. Independent Verification Without Trusting `estcheck.com`

An unaffiliated auditor can verify every published EstCheck artifact completely offline without trusting `estcheck.com`, its Cloudflare Worker, or its maintainers:

1. **EDX v0.2.0 Bundle Verification (3 Independent Languages):**
   - Python: `estcheck edx validate <bundle.edx.json>`
   - Node.js 20+ / Browser ESM: `node packages/edx-js/bin/edx-validate.mjs <bundle.edx.json>`
   - Go 1.22+ stdlib: `go run ./packages/edx-go/cmd/edx-validate <bundle.edx.json>`
    - All three independently implement `edx-jcs-v1` canonicalization and SHA-256 verification and agree 26/26 on `conformance/edx-v0.2/`.
2. **Offline Ledger Export Verification:**
   ```bash
   estcheck-verify site/data/theorema-ledger-export.json \
     --public-key site/data/theorema_public_key.pem
   ```
   Verifies every record's canonical SHA-256 hash, sequential `prev_hash` linkage, Ed25519 signature against the verifier-supplied public key, and RFC 6962 Merkle tree root.
3. **Browser-Side Client-Only Verification:**
   The public pages at `/verify`, `/axioma`, `/theorema`, and `/workspace` perform real WebCrypto Ed25519 + SHA-256 verification directly inside the visitor's browser without sending evidence payloads to any backend server.

## 3. Historical Public Key Registry & Rotation Policy

EstCheck follows **campaign-scoped key rotation**: each major research program maintains its own dedicated Ed25519 signing keypair whose private key never enters public Git, while its public key PEM is archived immutably so historical exports remain verifiable forever:

| Program / Release | Ledger Export | Archived Public Key | Scope |
|---|---|---|---|
| **Project Aletheia (`v0.5.0`)** | `site/data/aletheia-ledger-export.json` | `site/data/aletheia_public_key.pem` | Campaigns A–G & initial network leads |
| **Project EPISTEME (`v0.6.0`)** | `site/data/episteme-ledger-export.json` | `site/data/episteme_public_key.pem` | Campaigns H–N & `v0.6.0` truncation/leakage corrections |
| **Project AXIOMA (`v0.7.0`)** | `site/data/axioma-ledger-export.json` | `site/data/axioma_public_key.pem` | Campaigns O–T, Phase VI falsification & `v0.7.0` math audit correction |
| **Project THEOREMA (`v0.8.0`)** | `site/data/theorema-ledger-export.json` | `site/data/theorema_public_key.pem` | Campaigns U–Z, `EDX v0.2` 3-lang conformance & `v0.8.0` integrity reconciliation |

**Rotation & Revocation Protocol:**
- Existing public keys are NEVER deleted or overwritten when rotating to a new program key.
- If a signing key is ever suspected of compromise, a signed revocation notice is appended to `site/data/corrections.json`, the key is marked `revoked_after` in this registry, and all subsequent commitments are issued under a fresh keypair.

## 4. External Temporal Witnessing (RFC 3161 TSA & Transparency Anchors)

Local Ed25519 signatures prove *who* signed a ledger root, but not *when* it existed (a key holder could backdate local timestamps). EstCheck supports independent external temporal witnessing via **RFC 3161 Time-Stamp Authorities** (`estcheck/timestamp.py` & `estcheck/anchor.py`) and public Git tag / Software Heritage archival commitments:

- External TSA tokens bind the exact ledger export bytes to an independent third-party clock (`genTime`).
- **Live `v0.8.0` External Witness:** `site/data/theorema-ledger-export.json` (SHA-256 `671a3a5892ecbe830cbe648dba0273b2ac000ecce13acbcfd308017f4cf6504f`) was timestamped via **Sectigo RFC 3161 TSA** (`https://timestamp.sectigo.com`, `genTime: 2026-12-25T23:38:52Z`, serial `0x0AAB13C908C81D5EF6E17B9BE18B6EE6CD4FA1F7`, policy `1.3.6.1.4.1.6449.2.1.1`) and archived at `site/data/theorema-ledger-export.tsr` (SHA-256 `98ba86e31330f55b0ca9ee9a819111ae4f2cf2104d05d1163902036e7e472e27`).
- Anyone can verify the timestamp completely offline with OpenSSL and their OS root CA bundle:
  ```bash
  openssl ts -verify \
    -data site/data/theorema-ledger-export.json \
    -in site/data/theorema-ledger-export.tsr \
    -CAfile /etc/ssl/certs/ca-certificates.crt
  ```
- EstCheck never fabricates TSA tokens or archival receipts; whenever an external TSA or archive endpoint is unreachable or not yet archived (e.g., Software Heritage archival status or Zenodo DOI minting), EstCheck reports that state explicitly.

## 5. Supply-Chain & Package Distribution Integrity

While the `estcheck` package name remains unclaimed on public PyPI (`HTTP 404`), users MUST NOT rely on unpinned `--extra-index-url` installs (which are exposed to dependency-confusion hijacking if a third party registers `estcheck` on PyPI). EstCheck mitigates this by publishing:

- Immutable release wheels & sdists with SHA-256 digests (`SHA256SUMS.txt`).
- Hash-pinned requirements files (`requirements-estcheck-<version>.txt`) usable with `pip install --no-deps --require-hashes -r ...`.
- Direct hash-anchored wheel URLs (`pip install "https://estcheck.com/releases/v0.8.0/estcheck-0.8.0-py3-none-any.whl#sha256=..."`).
- SHA-256-indexed `release-manifest.json` + CycloneDX 1.5 SBOM for every release.
