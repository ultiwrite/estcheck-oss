# Changelog

All notable changes to EstCheck are documented in this file.

## [0.5.0] — 2026-12-24

**Project Aletheia — Scientific Network Integrity & Credibility Dependency Auditing** (Apache-2.0).

### Added
- **`estcheck.aletheia` Package (`estcheck/aletheia/`)**: Independently implemented, open-source metascience and research-integrity network auditing infrastructure (`pip install "estcheck[aletheia]"`).
  - **21-table DuckDB Temporal Multilayer Warehouse (`schema.py`)** with ZSTD Parquet snapshot export and strict `as_of_year` temporal isolation.
  - **Zero-Cost Open Registry Acquisition (`acquire.py`)**: Streams OpenAlex CC0 Apache Parquet directly from AWS Open Data S3 via DuckDB `httpfs` (plus PyArrow columnar ingestion for ROR v2.17 CC0 institutional lineage and Crossref/Retraction Watch notices, polite Crossref/ORCID enrichment, and selective NCBI PMC Open Access JATS XML evidence-origin inspection).
  - **5-State Reversible Entity Resolution (`entity_resolution.py`)**: Explicit `CONFIRMED`, `PROBABLE`, `POSSIBLE`, `UNRESOLVED`, and `REJECTED` identity states with reversible merge logs (`100%` precision, `0%` false-merge rate validated on real ORCID & ROR v2.17 pairs).
  - **Ten Structural Investigative Dimensions (`metrics.py`)**: Reciprocal citations, 6-stage credibility-dependency removal curves, multilayer mutual-reinforcement convergence, nominal institutional independence vs. ORCID/ROR lineage, temporal burst synchronization, editorial/venue concentration, integrity-event propagation (separating honest errors from manipulation indicators), cross-entity inconsistencies, selective OA apparent-corroboration audits, and network resilience ablation.
  - **Peer-Stratified Baselines & Ablation (`baselines.py`, `campaigns.py`, `prioritize.py`)**: Field/size/era-stratified comparison baselines (zero geographic or prestige proxies), decomposed non-adjudicative prioritization (`is_misconduct_determination: false`), hindsight-free controlled validation benchmark, and Baseline A–F empirical ablation.
  - **EstCheck Native Ledger Commitments & Public Corrections (`packets.py`, `corrections.py`, `cli.py`)**: Batch cryptographic commitment of corpus manifests, ablation receipts, investigative lead packets, and auditable public corrections into EstCheck's Ed25519 + RFC 6962 ledger, plus the `estcheck-aletheia` CLI.
- **Public Scientific Observatory (`site/`, `deploy/estcheck-web/`)**: Upgraded `estcheck.com` with interactive Multilayer Network Explorer (layer toggles, historical `as_of_year` snapshots, 6-stage removal sensitivity, provenance inspector, subset JSON export), Network Investigations, Researcher Profiles, Institution Profiles, Methods, Empirical Research & Ablation, Open Data + live browser WebCrypto ledger verification, Public Corrections Register, and Public-Interest Funding pages.
- **Asset-Boundary & IP Independence Enforcement (`ops/check_asset_boundary.py`)**: Automated checks blocking `.duckdb` binaries, raw `retraction_watch.csv` mirrors, and any proprietary Ultiwrite identifiers from entering the public repository.

## [0.4.0] — 2026-12-24

Initial standalone open-source release under the **Apache License, Version 2.0**.

### Included Capabilities
- **Core Evidence Ledger (`estcheck/ledger.py`, `estcheck/trust.py`)**: Append-only SQLite WAL ledger with SHA-256 hash chaining, per-record domain-separated v2 Ed25519 signing, key rotation, and single-writer serialization (`BEGIN IMMEDIATE`).
- **RFC 6962 / RFC 9162 Merkle Proofs (`estcheck/merkle.py`)**: Logarithmic inclusion proofs, batch proofs, and append-only consistency proofs.
- **External Timestamping & Anchoring (`estcheck/anchor.py`, `estcheck/timestamp.py`, `ops/witness_canonical.py`, `ops/upgrade_ots.py`)**: Signed versioned commitments, RFC 3161 TSA verification via OpenSSL, and OpenTimestamps submission/Bitcoin upgrade parsing.
- **Independent Clean-Room Verification (`verify_export.py`, `packaging/verify_standalone.py`, `ops/verify_anchor.py`)**: Standalone verifiers requiring no server, no account, and out-of-band pinned public keys (`verify_standalone.py` runs on Python stdlib only).
- **Evidence Interchange & Case Control (`estcheck/receipt.py`, `estcheck/evidence.py`, `estcheck/deliverable.py`, `estcheck/case_control.py`, `estcheck/case_batch.py`)**: Signed Counterparty Evidence Receipts, idempotent receipt issuance, signed JSONL dossiers, self-contained Evidence Packs, and offline case replay bundles.
- **Policy, Attestation & Agent Primitives (`estcheck/policy.py`, `estcheck/primitives.py`, `estcheck/profiles.py`, `estcheck/attestation.py`, `estcheck/delegation.py`)**: Caller-supplied policy evaluation with explicit abstention, domain-control attestation challenges, and scoped agent delegation.
- **Encrypted Off-Box Custody & Recovery (`estcheck/custody.py`, `estcheck/s3_custody.py`, `estcheck/corpus.py`)**: AES-256-GCM custody sets supporting local volumes, generic HTTPS, Cloudflare R2, and Backblaze B2 via zero-dependency AWS SigV4, with mandatory verify-only restores.
- **REST API & MCP Server (`estcheck/api.py`, `estcheck/mcp_server.py`, `docs/openapi.json`)**: Self-hosted HTTP API with OpenAPI 3.1 spec and stdio MCP transport for AI agents.
- **Read-Only Consumer Interop Boundary (`estcheck/interop.py`)**: Configurable affiliate detection and anti-circular-trust disclosures.
- **Serverless Edge Collector (`deploy/cf-collector/`)**: Zero-dependency Cloudflare Workers reference implementation with native WebCrypto Ed25519, D1 storage, and encrypted R2 custody.
- **Packaging, Containers & Examples**: PEP 621 `pyproject.toml` with console scripts (`estcheck`, `estcheck-verify`, `estcheck-mcp`), `Dockerfile`, `docker-compose.yml`, synthetic RFC 2606 sample ledger & evidence pack, and executable 10-step verification walkthrough.
