# EstCheck

**Evidence should outlive the system that created it.**

Open-source evidence integrity and independent verification infrastructure for digital systems and autonomous agents — [estcheck.com](https://estcheck.com) · [Interactive Verifier](https://estcheck.com/verify) · [Documentation](https://estcheck.com/docs) · Apache-2.0.

EstCheck provides the cryptographic and operational primitives to record, sign, preserve, export, verify, and independently recover digital evidence without requiring relying parties to trust the evidence producer:

- **AI agents & autonomous systems** — machine-verifiable records, explicit abstention, signed execution receipts, 16 native MCP tools, and non-authorizing policy evaluation (`action_authorised: false`).
- **Security, audit & compliance systems** — tamper-evident append-only logs, clean-room offline verification using out-of-band pinned keys, and AES-256-GCM encrypted off-box custody with verify-only restore.
- **Commercial, investigative & provenance workflows** — dated point-in-time capture of external instruments, longitudinal change tracking, RFC 6962 Merkle inclusion/consistency proofs, and RFC 3161 / OpenTimestamps external witnessing.
- **Software supply-chain & research infrastructure** — self-contained portable Evidence Packs verifiable offline with the Python standard library alone.

EstCheck records **what was observed, when it was observed, what was authenticated, what remained unknown, which versioned rules were applied, and what a relying party decided** — while explicitly printing what the record does **not** establish. No endpoint, receipt, or tool ever certifies safety, guarantees performance, or authorizes a transaction (`action_authorised: false`).

---

## Why independently verifiable evidence matters

When an autonomous agent or analyst checks a counterparty's pricing, terms, refund window, or identity today, a live web lookup leaves no auditable record once the page changes. Screenshots cannot be independently dated, and operator-hosted databases ask every relying party to trust the operator.

EstCheck separates **evidence capture** from **trust**:

```mermaid
flowchart LR
    S["Public Sources / Direct Observations"] --> L["Append-Only SQLite Ledger\nSHA-256 Chain + Ed25519 v2"]
    L --> M["RFC 6962 Merkle Tree\nInclusion + Consistency Proofs"]
    L --> R["Signed Evidence Receipts\n& Evidence Bundles"]
    L --> A["Commitments & External Anchors\nRFC 3161 TSA + OpenTimestamps"]
    L --> C["AES-256-GCM Off-Box Custody\nLocal / HTTPS / R2 / B2"]
    M --> V["Independent Verifiers\nverify_export.py / verify_standalone.py\n(Zero Server, Out-of-Band Key)"]
    R --> V
    A --> V
    L --> API["REST API (OpenAPI 3.1)\n& MCP Server (stdio)"]
```

---

## Core capabilities

| Capability | Implementation | What it guarantees (and what it does not) |
|---|---|---|
| **Append-only signed ledger** | [`estcheck/ledger.py`](estcheck/ledger.py), [`estcheck/trust.py`](estcheck/trust.py) | SHA-256 hash chain + per-record Ed25519 domain-separated v2 signatures (`BEGIN IMMEDIATE` single-writer serialization). Refuses to append without a usable signing key. |
| **RFC 6962 Merkle proofs** | [`estcheck/merkle.py`](estcheck/merkle.py) | Logarithmic inclusion proofs and RFC 9162 append-only consistency proofs with `0x00`/`0x01` domain separation. |
| **External timestamping & anchoring** | [`estcheck/anchor.py`](estcheck/anchor.py), [`estcheck/timestamp.py`](estcheck/timestamp.py), [`ops/witness_canonical.py`](ops/witness_canonical.py), [`ops/upgrade_ots.py`](ops/upgrade_ots.py) | Signed versioned head commitments, RFC 3161 TSA queries/verification via OpenSSL, and OpenTimestamps calendar submission/Bitcoin upgrade parsing. |
| **Clean-room offline verification** | [`verify_export.py`](verify_export.py), [`packaging/verify_standalone.py`](packaging/verify_standalone.py), [`ops/verify_anchor.py`](ops/verify_anchor.py) | Zero-server, zero-trust verification using verifier-supplied public keys. `verify_export.py` imports nothing from `estcheck`; `verify_standalone.py` uses Python stdlib only. |
| **Evidence interchange & receipts** | [`estcheck/receipt.py`](estcheck/receipt.py), [`estcheck/evidence.py`](estcheck/evidence.py), [`estcheck/deliverable.py`](estcheck/deliverable.py), [`ops/build_evidence_pack.py`](ops/build_evidence_pack.py) | Idempotent signed Evidence Receipts, signed JSONL dossiers, self-contained Evidence Packs, and signed case-control/replay archives. |
| **Policy & verification primitives** | [`estcheck/policy.py`](estcheck/policy.py), [`estcheck/primitives.py`](estcheck/primitives.py), [`estcheck/profiles.py`](estcheck/profiles.py), [`estcheck/attestation.py`](estcheck/attestation.py), [`estcheck/delegation.py`](estcheck/delegation.py) | Versioned verification primitives, caller-supplied policy evaluation with explicit abstention, signed attestations with domain-control challenges, and scoped agent delegation. |
| **Encrypted custody & recovery** | [`estcheck/custody.py`](estcheck/custody.py), [`estcheck/s3_custody.py`](estcheck/s3_custody.py), [`estcheck/corpus.py`](estcheck/corpus.py) | Consistent SQLite backups encrypted with AES-256-GCM to local disk, generic HTTPS, Cloudflare R2, or Backblaze B2 (zero-dep AWS SigV4). Restores always boot in verify-only mode. |
| **APIs & AI-agent surfaces** | [`estcheck/api.py`](estcheck/api.py), [`estcheck/mcp_server.py`](estcheck/mcp_server.py), [`docs/openapi.json`](docs/openapi.json) | Self-hosted REST API with OpenAPI 3.1 spec, API-key rate limiting, health/readiness endpoints, and stdio MCP server with 15+ tools. |
| **Read-only interop boundary** | [`estcheck/interop.py`](estcheck/interop.py) | Strict read-only consumer boundary with configurable anti-circular-trust disclosures for affiliated consumers. |
| **Serverless edge collector (optional)** | [`deploy/cf-collector/`](deploy/cf-collector/) | Zero-dependency Cloudflare Workers collector using native WebCrypto Ed25519, RFC 6962 Merkle checkpoints, D1 storage, and encrypted R2 custody snapshots. |

---

## Five-minute quickstart

### 1. Install from a fresh clone

Requires Python 3.11+ (`openssl` optional for RFC 3161 timestamp verification).

```bash
git clone https://github.com/ultiwrite/estcheck-oss.git
cd estcheck-oss
python3 -m venv .venv
source .venv/bin/activate
pip install .            # core CLI, API, verification, cryptography
# Optional: include MCP server support for AI agents
pip install ".[mcp]"
```

### 2. Verify the bundled synthetic sample ledger offline (zero setup)

The repository ships a **100% synthetic** sample ledger (RFC 2606 `.example` domains only) and a standalone RFC 3161-timestamped evidence pack:

```bash
# Verify the synthetic ledger export with zero imports from estcheck
estcheck-verify examples/sample-ledger/evidence-export.json \
  --public-key examples/sample-ledger/collector_public_key.pem

# Verify the self-contained synthetic evidence pack (Python stdlib only)
(cd offers/samples/estcheck-pack && python3 verify.py)
```

### 3. Run the complete 10-step independent verification walkthrough

This executable script runs in a clean isolated temporary directory with no network access and demonstrates key generation, signed record appending, evidence export, clean-room verification, tamper detection, RFC 6962 Merkle proofs, AES-256-GCM custody backup, and verify-only restore:

```bash
python3 examples/quickstart_walkthrough.py
```

### 4. Operate your own independent EstCheck instance

```bash
export ESTCHECK_HOME="$PWD/my-estcheck-data"

# Observe a domain and append signed records (generates an independent Ed25519 keypair in $ESTCHECK_HOME/keys/)
estcheck seed example.com

# Verify hash chain, Ed25519 signatures, and anchor discipline
estcheck verify

# Issue a signed Evidence Receipt and verify it using only the public key
estcheck receipt example.com --out receipt.json
estcheck verify-receipt receipt.json --public-key "$ESTCHECK_HOME/keys/collector_ed25519.pub.pem"

# Export the ledger (public keys only — never exports the private key) and verify independently
estcheck export --out evidence-export.json
estcheck-verify evidence-export.json --public-key "$ESTCHECK_HOME/keys/collector_ed25519.pub.pem"

# Start the self-hosted HTTP API + verification UI on http://127.0.0.1:8080
estcheck key --label local-dev
estcheck serve --host 127.0.0.1 --port 8080
```

### 5. Self-host with Docker

```bash
cp .env.example .env
docker compose up --build -d
curl -s http://127.0.0.1:8080/live
curl -s http://127.0.0.1:8080/v1/verify
```

---

## Trust model summary

EstCheck enforces strict separation between what cryptography establishes and what remains unestablished:

- **Authenticated vs. unauthenticated:** Every observation record is classified as `authenticated`, `legacy_unsigned`, `invalid`, or `absent`. A hash chain alone never establishes authenticity.
- **Domain-separated signing (v2):** Signatures cover `SHA-256("estcheck:<artifact>:v2:<digest>")`, preventing cross-artifact signature replay across observations, receipts, anchors, case events, custody manifests, and bundles.
- **Verifier supplies the trust anchor:** Embedded public keys inside exports are structural only and reported as ignored. Supplying no external key returns `unknown_issuer` with `ok: false`.
- **Honest abstention:** `INSUFFICIENT COSTLY EVIDENCE` is a first-class output. Source outages are recorded as operational markers, never as negative evidence or identity churn.
- **Explicit limitations:** A valid signature proves the key holder signed exact bytes at the recorded position; it does **not** prove a remote website told the truth, that a counterparty is solvent, or that a transaction is safe. External rollback resistance requires publishing signed commitments outside the operator's control (RFC 3161 TSA / OpenTimestamps).

---

## Documentation

| Document | Purpose |
|---|---|
| [`docs/QUICKSTART.md`](docs/QUICKSTART.md) | Step-by-step installation, local development, and 5-minute walkthrough |
| [`docs/PROTOCOL.md`](docs/PROTOCOL.md) | Canonical JSON, hash chain, Ed25519 v2 domains, RFC 6962 Merkle proofs, RFC 3161/OTS witnessing, receipts, and custody formats |
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | Module layout, trust boundaries, concurrency model, and architecture diagrams |
| [`docs/TRUST-ARCHITECTURE.md`](docs/TRUST-ARCHITECTURE.md) | Stage-by-stage trust matrix and signed-object inventory |
| [`docs/INDEPENDENT-VERIFICATION.md`](docs/INDEPENDENT-VERIFICATION.md) | Offline clean-room verification without trusting the operator or server |
| [`docs/API.md`](docs/API.md) & [`docs/openapi.json`](docs/openapi.json) | REST API reference and machine-readable OpenAPI 3.1 specification |
| [`docs/AI-AGENT-INTEGRATION.md`](docs/AI-AGENT-INTEGRATION.md) | MCP server setup, agent tool contracts, and anti-circular-trust usage |
| [`docs/BACKUP-RECOVERY.md`](docs/BACKUP-RECOVERY.md) | Encrypted off-box custody (Local, HTTPS, R2, B2), restore verification, and key lifecycle |
| [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) | Self-hosted VPS, Docker/Compose, and Cloudflare Workers deployment guides |
| [`docs/INTEROP-BOUNDARY.md`](docs/INTEROP-BOUNDARY.md) | Read-only consumer boundary and affiliate anti-circular-trust contract |
| [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md) | Common operational, OpenSSL/TSA, SQLite, and custody issues |
| [`CRYPTOGRAPHIC-VERIFICATION.md`](CRYPTOGRAPHIC-VERIFICATION.md) | Detailed cryptographic format and recovery reference |
| [`THREAT-MODEL.md`](THREAT-MODEL.md) | Threat surfaces, mitigations, and explicit unresolved risks |
| [`examples/`](examples/) | Executable quickstart walkthrough, API client example, and synthetic sample ledger |

---

## Development & testing

```bash
# Run the complete regression test suite
python3 -m unittest discover -s tests -v

# Run deterministic seeded fuzz tests
python3 -m unittest tests.test_fuzz -v

# Run the repository hygiene and asset-boundary guard
python3 ops/check_asset_boundary.py

# Run the synthetic buyer case-control & replay rehearsal
bash pilot/dry-run.sh
```

---

## License & governance

- Licensed under the **Apache License, Version 2.0** — see [`LICENSE`](LICENSE), [`NOTICE`](NOTICE), and [`THIRD-PARTY-LICENSES.md`](THIRD-PARTY-LICENSES.md).
- Contributions: see [`CONTRIBUTING.md`](CONTRIBUTING.md). Maintenance is provided on a best-effort basis with no guaranteed response time or commercial SLA.
- Security issues: see [`SECURITY.md`](SECURITY.md).
