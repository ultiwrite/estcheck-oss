# Changelog

All notable changes to EstCheck are documented in this file.

## [0.7.0] — 2026-12-25

**Project AXIOMA — First-Class Evidence Independence, EDX v0.1 Standard, Pre-Registered Campaigns O–T & Verified PEP 503 Distribution** (Apache-2.0).

### Added
- **First-Class Evidence Independence Engine (`estcheck/aletheia/axioma/`)**:
  - **Canonical 17-Class Ontology (`__init__.py`, `model.py`)**: Strictly separates 11 primary epistemic dependence classes (`SHARED_DATASET`, `SHARED_COHORT`, `REUSED_BENCHMARK`, `DERIVATIVE_EVIDENCE`, `RETRACTION_DEPENDENCY`, etc.), 3 non-sufficient contextual classes (`SHARED_FUNDING`, `SHARED_INSTITUTIONAL_LINEAGE`, `SHARED_AUTHORSHIP` defaulting to weight `0.0` in primary kernels), and 3 corroboration classes (`DIRECT_REPLICATION`, `CONCEPTUAL_REPLICATION`, `INDEPENDENT_CORROBORATION`), with `OBSERVED`/`INFERRED`/`UNRESOLVED` states, hindsight-free `slice_as_of(year)`, and 4-scenario `PlausibleGraphEnsemble` uncertainty bounds.
  - **Canonical 7-Question Assessment (`assessment.py`)**: `assess_evidence_independence`, `compare_evidence_collections`, `simulate_foundation_perturbation` (hard removal + partial weakening), Kish structural $N_{\text{eff}}$ + spectral $M_{\text{eff}}$ + connected-component floor (with explicit non-ESS contract), mass-conserving bipartite origin credit, unbiased leave-one-review-out jackknife CCA, and decomposed replication independence with `[lower, upper]` pipeline bounds.
  - **Phase II Mathematical Audit & Phase VI Adversarial Falsification (`audit.py`, `falsification.py`)**: Independent pure-stdlib cross-checks (`5/5` exact checks, `max_abs_error: 0.0`), Maslov–Sneppen bipartite degree-preserving null models (`200` permutations + Benjamini–Hochberg FDR), edge deletion/insertion sweeps, MCAR vs. MNAR missingness bias simulations, temporal zero-leakage controls, and domain-transfer stress tests.
- **Evidence Dependency Exchange (`EDX v0.1`) Open Specification (`estcheck/aletheia/edx.py`, `docs/edx/`, `site/schemas/edx/v0.1.schema.json`, `examples/edx/`)**: JSON-LD 1.1 / W3C PROV-O / RO-Crate 1.1 interoperable evidence-dependency bundles with Draft 2020-12 JSON Schema, lossless round-trip serialization, and canonical UTF-8 SHA-256 tamper-evident integrity envelopes.
- **Researcher-Facing CLI & Reproducible Examples (`estcheck/aletheia/axioma/workflows.py`, `estcheck/cli.py`, `examples/axioma_research_walkthrough.py`, `examples/axioma_research_walkthrough.ipynb`)**: `estcheck analyze doi|papers|bib|review|compare|simulate|audit-instruments` (supporting BibTeX `.bib`, RIS `.ris`, CSL-JSON `.json`) and `estcheck edx validate|to-ro-crate|assess`.
- **Observatory Evolution & Immutable Distribution (`site/axioma.html`, `site/assets/axioma-ui.js`, `ops/build_release_artifacts.py`, `ops/maintain_observatory.py`, `.github/workflows/publish-pypi.yml`, `.github/workflows/observatory-refresh.yml`)**: Live pre-registered hypothesis ledger (6 supported & 2 falsified across Campaigns O–T), client-side WebCrypto `EDX v0.1` validator & perturbation explorer, immutable static PEP 503 Simple Repository Index (`https://estcheck.com/releases/simple/`) with CycloneDX 1.5 SBOM, and bounded autonomous observatory health monitor.

### Fixed
- **Signed `v0.7.0` Phase II Methodology Self-Corrections (recorded in `site/data/corrections.json` & `site/data/axioma-ledger-export.json`)**:
  1. Fixed v0.6.0 multi-origin DAEG credit non-conservation (`1.25` vs. `S=2`) and silent `1.0` credit for unresolved publications via `compute_mass_conserving_origin_credit`.
  2. Fixed v0.6.0 column-bootstrap CCA upward bias (`[0.0204, 0.1429]` on 8 disjoint reviews) via unbiased `compute_jackknife_cca` (`[0.0, 0.0]`).
  3. Fixed v0.6.0 RII single-origin paradox and missing-pipeline optimism via `compute_decomposed_replication_independence`.
- Included arXiv CC0 abstract text (`summary`) in `search_arxiv_ai_papers` (`estcheck/aletheia/episteme/extractors.py`) so downstream extractors evaluate titles and abstracts together.

## [0.6.0] — 2026-12-25

**Project EPISTEME — Scientific Evidence Dependency, Five-Tier Validation & Reproducible Observatory** (Apache-2.0).

### Added
- **`estcheck.aletheia.episteme` Package (`estcheck/aletheia/episteme/`)**: Open-source scientific evidence-dependency engine quantifying the gap between publication count and independent underlying evidence origins.
  - **Typed Evidence-Dependency Graph (`graph.py`, `__init__.py`)**: 17 typed dependency edge classes (`SHARES_COHORT`, `SHARES_BENCHMARK`, `SHARES_PRIMARY_STUDY`, `SHARES_PIPELINE`, `DERIVATIVE_ANALYSIS`, `RETRACTED_RELIANCE`, etc.), 3 explicit epistemic states (`CONFIRMED`, `INFERRED`, `UNRESOLVED`), 13 origin types, 6 retraction citation-context classes, and 4 DuckDB tables (`episteme_evidence_origins`, `episteme_dependency_edges`, `episteme_citation_contexts`, `episteme_campaign_runs`).
  - **Eight Quantitative Instruments (`metrics.py`)**: Effective Evidence Origin Diversity (`D2` / `D1` with deterministic bootstrap 95% CIs), Apparent Evidence Inflation Ratio (`I2`), Epistemic Concentration Index (`HHI`, top-k collapse), Dependency-Adjusted Evidence Graph / Effective Independent Reviews (alongside Pieper et al. 2014 Corrected Covered Area `CCA`), Single-Point-of-Failure (`SPOF`) Removal Analysis, Counterfactual Evidence Resilience, Temporal Dependency Accumulation (elasticity & slope), and Replication Independence Index (`RII`).
  - **Cached Public-Registry Extractors (`extractors.py`)**: Disk-cached (`EpistemeCache`) extractors for NCBI PMC Open Access JATS XML cohorts/accessions/pipelines, systematic-review `<table-wrap>`/`<ref-list>` primary-study overlap, arXiv Atom API (CC0) AI benchmarks/model families, and unbiased PubMed ELink (`pubmed_pmc_refs`) 6-class retraction citing contexts (explicitly excluding publisher retraction/erratum notices themselves).
  - **Separated Five-Tier Validation & Temporal Leakage Audit (`validation.py`)**: Independent `N=48` Tier 1 holdout with 24 hard negatives, orthogonal `EΔ` (temporal/integrity) and `FΔ` (evidence-origin) ablation, real-corpus truncation-corrected global external citation ratios (`publications.cited_by_count`) with Benjamini–Hochberg FDR (`q <= 0.10`), Tier 4 adjudicated extraction benchmarks, 5-vector `as_of_year` temporal-leakage audit (masking retroactive OpenAlex `is_retracted` and snapshot-date `cited_by_count`), and edge-dropout / false-merge sensitivity sweeps.
  - **CLI & Local Reproducible CI (`estcheck/aletheia/cli.py`, `ops/run_ci_local.py`)**: Added `estcheck-aletheia episteme-schema`, `episteme-validate`, and `episteme-leakage-audit`, plus deterministic local CI mirroring `.github/workflows/ci.yml` and full reachable Git-history boundary auditing (`ops/check_asset_boundary.py --check-history`).
- **Observatory Surface & Research Metadata (`site/episteme.html`, `site/assets/episteme-ui.js`, `CITATION.cff`, `docs/episteme/REPRODUCIBILITY.md`)**: Interactive Evidence-Origin Explorer for Campaigns H–N, live in-browser Counterfactual SPOF Origin Removal Simulator over real per-paper origin vectors, live Browser WebCrypto verification of the 9-record signed EPISTEME ledger (`site/data/episteme-ledger-export.json`), `CITATION.cff` (CFF 1.2.0), Python/DuckDB/R reproducibility recipes, and methodology version history.

### Fixed
- Diagnosed and superseded v0.5.0's saturated `Experimental D == E` condition and `77/80` slice-truncation firing artifact (recorded as ledger-committed corrections in `site/data/corrections.json`).
- Sanitized local path strings in `estcheck/aletheia/packets.py` and `site/data/lead_packets.json`, and fixed homepage lead-table hydration in `site/assets/aletheia-ui.js`.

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
