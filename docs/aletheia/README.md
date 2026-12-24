# EstCheck — Project Aletheia: Scientific Network Integrity & Credibility Dependency Auditing

**License:** Apache-2.0 · **Copyright:** 2026 DWS Offshore Fund

Project Aletheia extends EstCheck's tamper-evident open-source ledger into **metascience and research-integrity network infrastructure**. Instead of attempting to fact-check individual manuscripts or assign misconduct verdicts, Aletheia investigates the **structural relationships** through which scientific credibility, recognition, corroboration, and institutional standing accumulate across interconnected networks.

---

## Core Investigative Principle

> Individual publications, collaborations, citations, and editorial roles can each appear unremarkable in isolation while their collective, longitudinal structure warrants deeper independent examination.

Aletheia produces **reproducible, non-adjudicative Investigative Lead Packets** paired with field-and-size-stratified comparison baselines, explicit benign alternative explanations, documented data limitations, and cryptographic EstCheck ledger commitments (`Ed25519` + SHA-256 hash chain + RFC 6962 Merkle checkpoint).

**What Aletheia does NOT do:**
- It does **not** determine whether misconduct occurred or assign public dishonesty scores to individuals.
- It does **not** use nationality, geography, or institutional wealth/prestige as proxies for scientific weakness.
- It does **not** collapse uncertain author identities into confirmed identities without reversible provenance.

---

## Installation

Install EstCheck with the optional Aletheia network-analytics stack (`duckdb`, `pyarrow`, `igraph`, `networkx`, `scipy`, `numpy`):

```bash
pip install "estcheck[aletheia]"
```

Or from a local clone:

```bash
git clone https://github.com/ultiwrite/estcheck-oss.git
cd estcheck-oss
pip install -e ".[aletheia]"
```

---

## Metadata-First Workflow (`$0` Open Public Sources)

Aletheia avoids bulk full-text ingestion and frontier-LLM processing over millions of papers. It streams structured public metadata first and inspects Open Access full texts selectively only after structural discovery identifies high-priority communities:

1. **OpenAlex CC0 Apache Parquet S3 Snapshot** (`https://openalex.s3.amazonaws.com/data/parquet/`) — streamed directly via DuckDB `httpfs` column pruning (`$0` cost, no API key required).
2. **ROR v2.17 Institutional Registry** (CC0 Zenodo dump) — canonical institutions plus `parent`, `child`, `successor`, `predecessor`, and `related` lineage edges.
3. **Crossref / Retraction Watch Notices** (Crossref Labs GitLab bulk CSV) — downloaded locally at runtime for DOI joins and reason-taxonomy classification (strictly separating honest/publisher errors from peer-review/citation/authorship/data notices; **never mirrored raw inside this git repository**).
4. **Targeted Enrichment** — polite-pool **Crossref Works API**, **ORCID Public API v3.0** (dated historical employments), **OpenCitations Index v2**, and **NCBI PMC Open Access JATS XML** (selective Campaign G provenance audits).

---

## CLI Usage (`estcheck-aletheia`)

```bash
# 1. Inspect the 21-table temporal multilayer DuckDB schema
estcheck-aletheia schema

# 2. Acquire open public registries into a local DuckDB warehouse
estcheck-aletheia acquire \
  --db ./aletheia.duckdb \
  --cache-dir ./cache \
  --openalex-partitions 4

# 3. Run Leiden discovery, Dimensions I-X, stratified baselines, and Baseline A-F ablation
estcheck-aletheia analyze \
  --db ./aletheia.duckdb \
  --as-of-year 2026 \
  --commit-ledger ./aletheia_ledger.db \
  --out ./aletheia_report.json

# 4. Run the hindsight-free controlled validation benchmark (as_of_2020 & as_of_2025)
estcheck-aletheia validate-benchmark --out ./benchmark.json

# 5. Record a ledger-committed public correction and list active corrections
estcheck-aletheia correct \
  --db ./aletheia.duckdb \
  --ledger ./aletheia_ledger.db \
  --target-type researcher \
  --target-id "https://openalex.org/A0000000000" \
  --correction-type identity_split \
  --summary "Homonym split verified via ORCID record" \
  --evidence-url "https://orcid.org/0000-0000-0000-0000" \
  --status applied

estcheck-aletheia corrections --db ./aletheia.duckdb
```

---

## Ten Investigative Dimensions

| Dimension | Module Function | Structural Measurement |
|---|---|---|
| **I. Reciprocal Citation** | [`compute_reciprocal_citations`](../../estcheck/aletheia/metrics.py) | Directed weighted reciprocity, dyadic/community HHI concentration, SCC fraction |
| **II. Credibility Dependency** | [`compute_credibility_dependency`](../../estcheck/aletheia/metrics.py) | 6-stage citation removal curve (self, coauthor, historical collaborator, shared institution, internal community) & effective citing-entity diversity |
| **III. Multilayer Reinforcement** | [`compute_multilayer_reinforcement`](../../estcheck/aletheia/metrics.py) | Cross-layer Jaccard overlap & multiplex convergence across citation, coauthorship, affiliation, venue/editorial, funding, and integrity layers |
| **IV. Nominal Independence** | [`compute_nominal_independence`](../../estcheck/aletheia/metrics.py) | Historical shared-institution bridges & ROR parent/child/successor links between nominally distinct institutions |
| **V. Temporal Coordination** | [`compute_temporal_coordination`](../../estcheck/aletheia/metrics.py) | Rolling-window citation/publication burst synchronization & post-notice change-point shifts |
| **VI. Editorial & Venue Networks** | [`compute_editorial_network_metrics`](../../estcheck/aletheia/metrics.py) | Venue HHI concentration & documented Crossref/editorial-board author overlap |
| **VII. Integrity Event Propagation** | [`compute_integrity_propagation`](../../estcheck/aletheia/metrics.py) | Retraction/correction density, taxonomy split (honest error vs. manipulation indicators), post-retraction citation continuation |
| **VIII. Cross-Entity Inconsistencies** | [`compute_cross_entity_inconsistencies`](../../estcheck/aletheia/metrics.py) | Affiliation chronology jumps, ORCID/identity collisions, unlinked duplicate venue attributions |
| **IX. Apparent Corroboration** | [`compute_apparent_corroboration_audit`](../../estcheck/aletheia/metrics.py) | Selective NCBI PMC OA full-text audit comparing citing group count vs. underlying dataset/cohort origins (e.g., UK Biobank, NHANES, TCGA, GEO) |
| **X. Network Resilience** | [`compute_network_resilience`](../../estcheck/aletheia/metrics.py) | Largest connected component fragmentation under targeted removal of top citing node, dominant institution, top venue, or retracted works |

---

## Independent Verification of Published Findings

Every batch manifest, ablation receipt, lead packet, and correction published on `https://estcheck.com/data` is signed into an EstCheck ledger export verifiable completely offline without contacting EstCheck servers:

```bash
estcheck-verify site/data/aletheia-ledger-export.json \
  --public-key site/data/aletheia_public_key.pem
```

See also: [Protocol Specification](../PROTOCOL.md) · [Independent Verification](../INDEPENDENT-VERIFICATION.md) · [Public Observatory](https://estcheck.com)
