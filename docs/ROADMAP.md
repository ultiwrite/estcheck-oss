# EstCheck Public Roadmap

SPDX-License-Identifier: Apache-2.0 · Copyright 2026 DWS Offshore Fund

This roadmap reflects verified technical milestones and planned open-source workstreams. It makes no unverified claims of external adoption, partnerships, or awarded funding.

## Completed Milestones

- **`v0.4.0` — Standalone Open-Source Core:** Ed25519 v2 signing, SHA-256 hash-chained SQLite ledger, RFC 6962 Merkle proofs, RFC 3161 TSA anchoring, standalone offline verifier (`estcheck-verify`), MCP server, and zero private dependencies.
- **`v0.5.0` — Project Aletheia:** Temporal multilayer scientific relationship graph (OpenAlex, Crossref, PubMed/PMC, ORCID, ROR, Retraction Watch) with reversible entity resolution and signed batch ledger commitments.
- **`v0.6.0` — Project EPISTEME:** Eight quantitative dependency instruments, Campaigns H–N across ~1.26M examined works, browser-side WebCrypto verification, interactive counterfactual removal UI, and `v0.5.0` self-corrections.
- **`v0.7.0` — Project AXIOMA (Current):**
  - Independent mathematical audit of all v0.6.0 instruments + 3 documented and fixed edge-case defects.
  - Canonical 17-class evidence-independence graph with strict contextual non-conflation and `PlausibleGraphEnsemble` uncertainty bounds.
  - Canonical 7-question dependency-adjusted assessment workflow + researcher CLI (`estcheck analyze ...`, `estcheck edx ...`).
  - `EDX v0.1` open JSON-LD / W3C PROV / RO-Crate 1.1 evidence-dependency exchange standard + Draft 2020-12 JSON Schema.
  - Pre-registered empirical Campaigns O–T (explicitly publishing falsified hypotheses alongside supported findings) + Phase VI degree-preserving null & adversarial falsification suite.
  - Immutable static PEP 503 Simple Repository Index (`https://estcheck.com/releases/simple/`) + CycloneDX 1.5 SBOM + autonomous bounded observatory monitor.

## Planned Workstreams (`v0.8.0` and Beyond)

1. **PyPI Trusted Publishing & Zenodo Archival (Owner-Triggered):** Activate OIDC Trusted Publishing (`publish-pypi.yml`) and Zenodo concept/version DOIs once owner account registration is completed.
2. **EDX v0.2 Multi-Agent Provenance & Tool Adapters:** Lightweight adapters emitting `EDX` bundles from `inspect_ai` / `lm-evaluation-harness` evaluation logs, Zotero/CSL libraries, and Cochrane/GROOVE primary-study overlap matrices.
3. **Full-Text Cohort & Trial Extraction Benchmarks:** Gold-standard human-adjudicated extraction benchmark measuring precision/recall of automated dataset/cohort/NCT/harness extraction across clinical, genomics, and ML full texts.
4. **Hindsight-Free Longitudinal Retraction Surveillance:** Automated weekly alerting (`ops/maintain_observatory.py`) tracking newly disclosed retractions and expressions of concern affecting high-centrality systematic reviews.
