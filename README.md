# EstCheck

> **Current `main`: `v0.14.0` — Project ANANKE (`fd534cd`, Apache-2.0)** · **Latest tagged release / live `estcheck.com`: `v0.12.0`**  
> Open-source **scientific evidence-dependency & independent verification infrastructure** · `1,202` passing tests (`84` modules, run through [local CI](CONTRIBUTING.md#local-ci)) · `30` MCP tools · `EDX v0.3.0` (`286/286` 3-language conformance) · `10` permanently signed self-corrections (`Ledger #11`, Sectigo RFC 3161 TSA) · R `metafor` interop bridge · Zero proprietary dependencies  
> Observatory: <https://estcheck.com> · Interactive Forest Plot: <https://estcheck.com/reconstruct> · Lineage Explorer: <https://estcheck.com/lineage> · Reviewer Guide: [`docs/REVIEWER_VERIFICATION_GUIDE.md`](docs/REVIEWER_VERIFICATION_GUIDE.md)

**Evidence should outlive the system that created it.**

EstCheck investigates whether apparently independent scientific evidence is actually independent, reconstructs reported meta-analyses under removal of retracted or overlapping studies, and publishes cryptographically signed, RFC 3161-timestamped records of its own findings and corrections.

## Who can use EstCheck?

| Team | Decision | What to inspect |
| --- | --- | --- |
| Systematic reviewers | Can these papers be counted separately? | [`estcheck review`](docs/REVIEW_YOUR_TABLE.md) on your own table: study identity matches and unresolved cohort overlaps |
| Editors and publishers | Which findings need a second look after a retraction? | Pooled estimates before and after removal |
| AI research developers | Does a generated answer rely on repeated evidence? | [MCP tools](estcheck/mcp_server.py) for study matching, lineage and sensitivity analysis |
| Funders and research libraries | Can another reviewer check the record? | [Reproduction instructions](docs/REVIEWER_VERIFICATION_GUIDE.md), signed records and corrections |

## Two-minute quickstart (zero account, zero paid API)

```bash
# 1. Verify the Project ANANKE (v0.14.0) offline reproduction pack & EDBench v6.0 fixtures (Python stdlib only)
git clone https://github.com/ultiwrite/estcheck-oss.git
cd estcheck-oss
python3 -I reproduce/ananke_tiers/run_ananke_reproduction.py
python3 -I benchmarks/edbench-v6/score_submission.py \
  benchmarks/edbench-v6/gold.json benchmarks/edbench-v6/sample_submission.json

# 2. Install EstCheck locally (core CLI, API, verification, cryptography + optional MCP/scientific extras)
python3 -m venv .venv && source .venv/bin/activate
pip install ".[aletheia,mcp]"
estcheck demo          # self-contained offline demonstration
```

### Check your own evidence table

```bash
estcheck review my_table.csv --measure or --retractions retraction_watch.csv
```

Lists retracted and overlapping studies in your own spreadsheet and shows the pooled result before and after. Start with [`docs/REVIEW_YOUR_TABLE.md`](docs/REVIEW_YOUR_TABLE.md), which includes a real 60-row example.

For the latest **tagged** release (`v0.12.0`) via hash-pinned requirements while `estcheck` remains unclaimed on public PyPI:

```bash
pip install --no-deps --require-hashes \
  -r https://estcheck.com/releases/v0.12.0/requirements-estcheck-0.12.0.txt
pip install "cryptography>=42.0.0" "numpy>=1.26.0" "requests>=2.31.0"
```

See [`docs/RELEASING.md`](docs/RELEASING.md) and [`site/releases/v0.14.0/SHA256SUMS.txt`](site/releases/v0.14.0/SHA256SUMS.txt) for wheel/sdist checksums and CycloneDX SBOM.

<!-- mcp-name: io.github.ultiwrite/estcheck-oss -->

### Verified Real-World Findings (15-Second Overview)

| Example | What EstCheck Measured | Result |
|---|---|---|
| **Complete collapse (`PMC3354728:tab4`)** | Removed 4 pre-notice subsequently retracted Yoshihiro Sato primary studies (`smd`) | **`orig_theta = -1.122478` → `0` studies left** (`complete_evidence_collapse: true`) |
| **Robust conclusion (`PMC10754263:T7:hdr_fb`)** | Removed 1 pre-notice retracted row (`Metformin-TOGETHER35`, `k = 60`, `51` clusters) | **`-0.441665` → `-0.451574`** (`\|Δ\| = 0.009909`, survives intact) |
| **Self-correction (`Correction #10`)** | Re-audited EstCheck's own `v0.13.0` (`131` syntheses, `54` PMCIDs) with strict table filtering | Only `15/131` genuine tables; repeated rate **`63.4% → 2.3%`** (`-61.1 pp`, `H_AK1` `SUPPORTED`) |

*Full provenance, Sectigo RFC 3161 timestamps, and `Corrections #1–#10`: [`site/data/corrections.json`](site/data/corrections.json) · [`paper/ANANKE_FLAGSHIP_MANUSCRIPT.md`](paper/ANANKE_FLAGSHIP_MANUSCRIPT.md). Retraction-enriched cohorts are never used to infer population retraction prevalence.*

### MCP Server (30 Tools) & Citation

```json
{
  "mcpServers": {
    "estcheck": {
      "command": "estcheck-mcp"
    }
  }
}
```

Cite EstCheck via [`CITATION.cff`](CITATION.cff) (GitHub **"Cite this repository"** button) or [`codemeta.json`](codemeta.json).

EstCheck combines nine tightly integrated open-source layers:

- **Project ANANKE (`estcheck.aletheia.ananke`, `benchmarks/edbench-v6`, `reproduce/ananke_tiers`, v0.14.0 on `main`)** — strict 6-class primary-study-table classifier; 6-class word-bounded study-identity resolver (`0/40` hard-negative FMR, `20/20` recall); 3-level REML, Pustejovsky–Tipton `CR2-RVE` (`11/11` parity vs `statsmodels 0.15.0`, published R `metafor::rma` `dat.bcg`, and analytical identities), and multi-granularity `MERS`; **Permanent Signed Correction #10** (auditing `v0.13.0`: `15/131` genuine primary-study tables, matched-denominator repeated-cluster drop `63.4% → 2.3%`, `-61.1 pp`, `H_AK1` **`SUPPORTED`**); pre-acquisition Sectigo RFC 3161 preregistration (`H_AK1–H_AK12`: `1 SUPPORTED / 0 FALSIFIED / 10 INCONCLUSIVE / 1 PROSPECTIVE_LOCKED` across `28` unique 2024–2026 syntheses); isolated adversarial self-audit remediating `20` findings (honestly flipping `H_AK10` `SUPPORTED → INCONCLUSIVE`); `30` MCP tools; R `metafor` interop (`examples/r_interop_metafor_bridge.R`); `paper/ANANKE_FLAGSHIP_MANUSCRIPT.md`; and **Signed Ledger #11**.
- **Project EPISTASIS (`estcheck.aletheia.epistasis`, v0.13.0)** — multi-scale JATS XML & supplementary evidence recovery, pure-Python SVG/vector-PDF forest-plot reconstruction, provenance-certified `MERS`, and pure-stdlib independent meta-analysis reference (`reproduce/epistasis_reference/independent_meta_ref.py`).
- **Project ALETHEIA II (`estcheck.aletheia.aletheia_ii`, v0.12.0)** — counterfactual meta-analysis engine (`FE/DL/REML/PM/HKSJ/GLS-RE/NN-GLS-RE/MH`), claim-level lineage taxonomy, `EDBench v5.0` (`624` cases), and **Signed Correction #9** (`99.55%` attenuation of naive `v0.11.0` omission signal).
- **Project ANAGNORISIS (`estcheck.aletheia.anagnorisis`, v0.11.0)** — exact nonnegative `NN-GLS` effective evidence count, Woodbury/Sherman–Morrison scaling to `N = 10,000`, 9-language extraction, `EDBench v4.0` (`520` cases), and **Signed Correction #8**.
- **Project PRAXIS (`estcheck.aletheia.praxis`, `benchmarks/edbench-v3`, `reproduce/praxis_challenge`, v0.10.0)** — monotone GLS **$N_{\text{opt}} = \mathbf{1}^\top R^{-1} \mathbf{1}$**, Winkler Interval Scoring, Value-of-Information (`VOI`) triage, `16,178`-record multi-registry program, `EDBench v3.0` (`220` cases), W3C PROV/RO-Crate/Crossref/DataCite/Zotero bridges, and **Signed Correction #7**.
- **Project ARCHĒ, `EDX v0.3.0` & `EDBench v2.0` (`estcheck.aletheia.arche`, `packages/edx-js`, `packages/edx-go`, `conformance/edx-v0.3`)** — normative RFC 2119 **Evidence Dependency Exchange (`EDX v0.3.0`, RFC 8785 JCS)** verified **286/286** across three independent language validators (Python, Node 22 ESM, Go 1.24 stdlib), Manski bounds, `EDBench v2.0` (60 cases), and **Signed Correction #6**. See [`docs/edx/EDX-0.3-SPECIFICATION.md`](docs/edx/EDX-0.3-SPECIFICATION.md).
- **Project THEOREMA (`estcheck.sdk`, `estcheck.aletheia.theorema`, `reproduce/`)** — `EDX v0.2.0` validator suite (26/26), `EDBench v1.0` (75 cases), browser Scientific Workspace (`estcheck.com/workspace`), and stable Python SDK (`estcheck.sdk`).
- **Project AXIOMA & EPISTEME (`estcheck.aletheia.axioma`, `estcheck.aletheia.episteme`)** — 17-class typed evidence-independence graph, `PlausibleGraphEnsemble` bounds, and quantitative dependency instruments (`Hill D2`, `I2`, Jackknife `CCA`, `SPOF` ablation).
- **Project Aletheia & Core Evidence Ledger (`estcheck`, `estcheck.aletheia`)** — DuckDB multilayer bibliographic auditing + append-only SQLite ledger (SHA-256 chain, Ed25519 v2, RFC 6962 Merkle proofs, RFC 3161 / OpenTimestamps anchoring, AES-256-GCM off-box custody, OpenAPI 3.1 REST API, and **30 native MCP tools**).

**Epistemic & Adoption Disclosure:** EstCheck records what was observed, authenticated, unresolved, and corrected — never misconduct verdicts or universal truth scores (`is_universal_truth_score: false`, `is_misconduct_determination: false`, `action_authorised: false`). All releases, benchmarks, conformance suites, and corpora are internally verified; **independent third-party human reproductions, institutional deployments, peer-reviewed publications, and external grants received are currently `0`**.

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
| **APIs & AI-agent surfaces** | [`estcheck/api.py`](estcheck/api.py), [`estcheck/mcp_server.py`](estcheck/mcp_server.py), [`docs/openapi.json`](docs/openapi.json) | Self-hosted REST API with OpenAPI 3.1 spec, API-key rate limiting, health/readiness endpoints, and stdio MCP server with 30 tools (15 core + 15 scientific tools). |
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
| [`docs/REVIEW_YOUR_TABLE.md`](docs/REVIEW_YOUR_TABLE.md) | Check a meta-analysis spreadsheet for retracted and overlapping studies |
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
# Everything hosted CI would run, plus ledger, benchmark and reproduction gates (about 2 minutes)
pip install -e ".[dev]"
python3 ops/run_ci_local.py --summary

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
