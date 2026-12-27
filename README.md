# EstCheck

> **Latest Release: `v0.12.0` — Project ALETHEIA II**  
> Global Scientific Evidence Dependency Observatory · `85` clean verified PMC OA JATS XML meta-analyses reconstructed (`0` retracted rows in structured `<table-wrap>` after strict parser audit eliminating `21` pre-audit artifacts) · `99.55%` attenuation of naive `v0.11.0` indirect omission after matched controls (`1 SUPPORTED / 5 FALSIFIED / 4 INCONCLUSIVE`) · `EDBench v5.0` (`624` cases) · `26` MCP tools (live stdio verified) · Pre-acquisition Sectigo RFC 3161 TSA · Permanent Signed Correction #9  
> Observatory: <https://estcheck.com/aletheia-ii> · Interactive Forest Plot: <https://estcheck.com/reconstruct> · Lineage Explorer: <https://estcheck.com/lineage>


**Evidence should outlive the system that created it.**

Open-source **scientific evidence-independence infrastructure (Project ALETHEIA II, ANAGNORISIS, PRAXIS, ARCHĒ, THEOREMA, AXIOMA, EPISTEME & Aletheia)**, normative **`EDX v0.3.0` cross-language standard** (286/286 conformance + 0/14 adversarial 3-language disagreements), **counterfactual meta-analysis reconstruction (`FE/DL/REML/PM/HKSJ/GLS-RE/NN-GLS-RE/MH`) + `MERS` fragility**, and **RFC 3161 TSA-stamped Ed25519 verification ledgers** — [estcheck.com](https://estcheck.com) · [ALETHEIA II (v0.12.0)](https://estcheck.com/aletheia-ii) · [Interactive Forest Plot](https://estcheck.com/reconstruct) · [Scientific Workspace](https://estcheck.com/workspace) · [5-Minute Reproduction](https://estcheck.com/reproduce) · [Verified Releases](https://estcheck.com/releases/simple/estcheck/) · Apache-2.0.

Install `v0.12.0` directly via EstCheck's hash-pinned requirements (immune to `--extra-index-url` dependency confusion while `estcheck` remains unclaimed on public PyPI; zero account required):

```bash
pip install --no-deps --require-hashes \
  -r https://estcheck.com/releases/v0.12.0/requirements-estcheck-0.12.0.txt
pip install "cryptography>=42.0.0" "numpy>=1.26.0" "requests>=2.31.0"
```

See [`docs/RELEASING.md`](docs/RELEASING.md) and [`https://estcheck.com/releases/v0.12.0/SHA256SUMS.txt`](https://estcheck.com/releases/v0.12.0/SHA256SUMS.txt) for direct hash-anchored wheel URLs, CycloneDX 1.5 SBOM, and optional `[aletheia]` / `[mcp]` extras. Verify the 5-minute offline reproduction challenge from a clean clone:

```bash
python3 reproduce/praxis_challenge/run_quick_reproduction.py
```

EstCheck combines seven tightly integrated open-source layers:

- **Project PRAXIS (`estcheck.aletheia.praxis`, `benchmarks/edbench-v3`, `reproduce/praxis_challenge`, new in v0.10.0)** — began with an adversarial 15-point audit of `v0.9.0` (issuing permanent **Signed Correction #7**); replaces non-monotone equal-weight Kish with strictly monotone generalized-least-squares **$N_{\text{opt}} = \mathbf{1}^\top R^{-1} \mathbf{1}$** alongside orthogonal variance-tier modeling, constructive observational-equivalence proofs, strictly proper **Winkler Interval Scoring**, and **Value-of-Information (VOI)** triage; executes a **pre-acquisition Sectigo RFC 3161 timestamped (`2026-12-26T11:40:49Z`) `16,178`-record empirical program** across 5 public registries & 12 disciplines (`7/8` confirmatory hypotheses supported, `H_P3` honestly `INCONCLUSIVE_UNDERPOWERED`, plus 3 traceable real-world case studies including `49.78%` post-12m retraction citing papers); introduces **`EDBench v3.0`** (`220` cases, zero-import stdlib scorer, honestly reporting zero-parameter `B4` beating `B6` on overall Winkler `0.71` vs `1.38` while `B6` leads on exact accuracy `88.8%` & AURC `0.007`, and `18.2%` multilingual OOD); hardens Python/JS/Go `EDX v0.3.0` validators to `0/14` adversarial disagreements; adds ecosystem bridges (W3C PROV-JSON, RO-Crate 1.1, ClinicalTrials.gov v2, Crossref, DataCite, Zotero CSL-JSON), 2 PRAXIS MCP tools (21 total), a reusable GitHub Action (`.github/actions/estcheck-verify`), and privacy-preserving `#edx=` URL sharing in `/workspace`.
- **Project ARCHĒ, `EDX v0.3.0` & `EDBench v2.0` (`estcheck.aletheia.arche`, `packages/edx-js`, `packages/edx-go`, `conformance/edx-v0.3`)** — normative RFC 2119 **Evidence Dependency Exchange (`EDX v0.3.0`, RFC 8785 JCS)** verified **286/286** across three independent language validators (Python, zero-dep Node 22 ESM, zero-dep Go 1.24 stdlib) plus a standalone conformance runner (`conformance/edx-conformance-runner.py`); Manski partial-identification `[L, U]` bounds; immutable **`EDBench v2.0`** (60 cases); AI/RAG corroboration examples (`examples/ai_rag_corroboration/`); and permanent **Signed Correction #6**. See [`docs/edx/EDX-0.3-SPECIFICATION.md`](docs/edx/EDX-0.3-SPECIFICATION.md), [`docs/edx/IMPLEMENTATION-GUIDE.md`](docs/edx/IMPLEMENTATION-GUIDE.md), [`benchmarks/edbench-v3/SCORING_PROTOCOL.md`](benchmarks/edbench-v3/SCORING_PROTOCOL.md), and [`docs/TRUST_ARCHITECTURE.md`](docs/TRUST_ARCHITECTURE.md).
- **Project THEOREMA (`estcheck.sdk`, `estcheck.aletheia.theorema`, `reproduce/`)** — `EDX v0.2.0` backward-compatible validator suite (26/26), 32-edge transitive dataset/benchmark ancestry DAG, immutable **`EDBench v1.0`** 75-case benchmark, clean-environment reproduction runner, 100% browser-side Scientific Workspace (`estcheck.com/workspace`), and stable Python SDK (`estcheck.sdk`). See [`docs/SDK_COMPATIBILITY.md`](docs/SDK_COMPATIBILITY.md) and [`reproduce/README.md`](reproduce/README.md).
- **Project AXIOMA (`estcheck.aletheia.axioma`)** — canonical 17-class typed evidence-independence graph with strict contextual non-conflation (funding/authorship/institution ties segregated from primary epistemic dependence), `PlausibleGraphEnsemble` uncertainty bounds, 7-question dependency-adjusted assessment, researcher CLI (`estcheck analyze doi|bib|compare|simulate`), and Maslov–Sneppen null & falsification suite. See [`docs/RESEARCHER_QUICKSTART.md`](docs/RESEARCHER_QUICKSTART.md) and [`docs/INSTITUTIONAL_EVALUATION_GUIDE.md`](docs/INSTITUTIONAL_EVALUATION_GUIDE.md).
- **Project EPISTEME (`estcheck.aletheia.episteme`)** — quantitative evidence-dependency instruments (`Hill D2`, `I2`, Jackknife `CCA`, `SPOF` ablation, temporal elasticity) across biomedical cohorts, clinical meta-analyses, AI benchmarks, and retraction citing contexts. See [`docs/episteme/REPRODUCIBILITY.md`](docs/episteme/REPRODUCIBILITY.md) and [`CITATION.cff`](CITATION.cff).
- **Project Aletheia (`estcheck[aletheia]`)** — longitudinal, multilayer structural auditing over open bibliographic registries (OpenAlex CC0 Parquet, ROR v2.17 CC0, Crossref / Retraction Watch, ORCID Public API v3.0, NCBI PMC Open Access, arXiv CC0) backed by signed ledger commitments. See [`docs/aletheia/README.md`](docs/aletheia/README.md).
- **Core Evidence Ledger (`estcheck`)** — cryptographic primitives to record, sign, preserve, export, verify, and independently recover digital evidence without requiring relying parties to trust the evidence producer (SHA-256 hash chain, Ed25519 v2 signatures, RFC 6962 Merkle proofs, RFC 3161 / OpenTimestamps external anchoring, AES-256-GCM encrypted off-box custody, REST API, and 26 native MCP tools).

EstCheck records **what was observed, when it was observed, what was authenticated, what remained unknown, which versioned rules were applied, and what a relying party decided** — while explicitly printing what the record does **not** establish. No endpoint, receipt, lead packet, or tool ever adjudicates misconduct, equates dependency with invalidity, certifies safety, or authorizes a transaction (`is_universal_truth_score: false`, `is_misconduct_determination: false`, `action_authorised: false`). Note on adoption status: all software releases, benchmarks, conformance suites, and empirical corpora are `IMPLEMENTED`, `LOCALLY_VERIFIED`, `LIVE_VERIFIED`, and `INTERNALLY_REPRODUCED`; independent third-party human reproduction, external institutional adoption, journal publication, and external funding remain `0` (explicitly tracked without inflation).

---

## Why independently verifiable evidence matters

When an autonomous agent, researcher, or auditor evaluates scholarly credibility or an external instrument today, isolated checks miss collective structural dependencies and live web pages change silently. Screenshots cannot be independently dated, and operator-hosted databases ask every relying party to trust the operator.

EstCheck separates **evidence capture** from **trust**:

```mermaid
flowchart LR
    S["Open Scientific Registries\n& Direct Observations"] --> ALET["Project Aletheia\nDuckDB + Multilayer Temporal Graph\nDimensions I-X & Ablation"]
    ALET --> L["Append-Only SQLite Ledger\nSHA-256 Chain + Ed25519 v2"]
    S --> L
    L --> M["RFC 6962 Merkle Tree\nInclusion + Consistency Proofs"]
    L --> R["Signed Lead Packets,\nReceipts & Corrections"]
    L --> A["Commitments & External Anchors\nRFC 3161 TSA + OpenTimestamps"]
    L --> C["AES-256-GCM Off-Box Custody\nLocal / HTTPS / R2 / B2"]
    M --> V["Independent Verifiers\nverify_export.py / Browser WebCrypto\n(Zero Server, Out-of-Band Key)"]
    R --> V
    A --> V
    L --> API["REST API (OpenAPI 3.1)\n& MCP Server (stdio)"]
```

---

## Core capabilities

| Capability | Implementation | What it guarantees (and what it does not) |
|---|---|---|
| **Scientific network integrity (`estcheck.aletheia`)** | [`estcheck/aletheia/`](estcheck/aletheia/), [`docs/aletheia/README.md`](docs/aletheia/README.md) | Metadata-first DuckDB temporal multilayer graph, 5-state reversible entity resolution (ORCID/ROR), Dimensions I–X, 6-stage credibility-dependency removal curves, stratified baselines, Baseline A–F ablation, and ledger-committed public corrections. Produces reproducible investigative leads—never misconduct verdicts. |
| **Append-only signed ledger** | [`estcheck/ledger.py`](estcheck/ledger.py), [`estcheck/trust.py`](estcheck/trust.py) | SHA-256 hash chain + per-record Ed25519 domain-separated v2 signatures (`BEGIN IMMEDIATE` single-writer serialization). Refuses to append without a usable signing key. |
| **RFC 6962 Merkle proofs** | [`estcheck/merkle.py`](estcheck/merkle.py) | Logarithmic inclusion proofs and RFC 9162 append-only consistency proofs with `0x00`/`0x01` domain separation. |
| **External timestamping & anchoring** | [`estcheck/anchor.py`](estcheck/anchor.py), [`estcheck/timestamp.py`](estcheck/timestamp.py), [`ops/witness_canonical.py`](ops/witness_canonical.py), [`ops/upgrade_ots.py`](ops/upgrade_ots.py) | Signed versioned head commitments, RFC 3161 TSA queries/verification via OpenSSL, and OpenTimestamps calendar submission/Bitcoin upgrade parsing. |
| **Clean-room offline verification** | [`verify_export.py`](verify_export.py), [`packaging/verify_standalone.py`](packaging/verify_standalone.py), [`ops/verify_anchor.py`](ops/verify_anchor.py) | Zero-server, zero-trust verification using verifier-supplied public keys. `verify_export.py` imports nothing from `estcheck`; `verify_standalone.py` uses Python stdlib only. |
| **Evidence interchange & receipts** | [`estcheck/receipt.py`](estcheck/receipt.py), [`estcheck/evidence.py`](estcheck/evidence.py), [`estcheck/deliverable.py`](estcheck/deliverable.py), [`ops/build_evidence_pack.py`](ops/build_evidence_pack.py) | Idempotent signed Evidence Receipts, signed JSONL dossiers, self-contained Evidence Packs, and signed case-control/replay archives. |
| **Policy & verification primitives** | [`estcheck/policy.py`](estcheck/policy.py), [`estcheck/primitives.py`](estcheck/primitives.py), [`estcheck/profiles.py`](estcheck/profiles.py), [`estcheck/attestation.py`](estcheck/attestation.py), [`estcheck/delegation.py`](estcheck/delegation.py) | Versioned verification primitives, caller-supplied policy evaluation with explicit abstention, signed attestations with domain-control challenges, and scoped agent delegation. |
| **Encrypted custody & recovery** | [`estcheck/custody.py`](estcheck/custody.py), [`estcheck/s3_custody.py`](estcheck/s3_custody.py), [`estcheck/corpus.py`](estcheck/corpus.py) | Consistent SQLite backups encrypted with AES-256-GCM to local disk, generic HTTPS, Cloudflare R2, or Backblaze B2 (zero-dep AWS SigV4). Restores always boot in verify-only mode. |
| **APIs & AI-agent surfaces** | [`estcheck/api.py`](estcheck/api.py), [`estcheck/mcp_server.py`](estcheck/mcp_server.py), [`docs/openapi.json`](docs/openapi.json) | Self-hosted REST API with OpenAPI 3.1 spec, API-key rate limiting, health/readiness endpoints, and stdio MCP server with 26 tools (15 core + 11 scientific tools). |
| **Read-only interop boundary** | [`estcheck/interop.py`](estcheck/interop.py) | Strict read-only consumer boundary with configurable anti-circular-trust disclosures for affiliated consumers. |
| **Serverless edge collector & observatory** | [`deploy/cf-collector/`](deploy/cf-collector/), [`deploy/estcheck-web/`](deploy/estcheck-web/) | Zero-dependency Cloudflare Workers collector (WebCrypto Ed25519 + D1 + R2) and static Scientific Network Observatory powering `estcheck.com`. |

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
