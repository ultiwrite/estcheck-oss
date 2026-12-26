---
title: 'EstCheck: Cross-Language Scientific Evidence-Dependency Infrastructure, EDX v0.3.0, and Offline-Verifiable Ledgers'
tags:
  - Python
  - JavaScript
  - Go
  - metascience
  - research integrity
  - evidence synthesis
  - provenance
  - cryptographic verification
authors:
  - name: DWS Offshore Fund Maintainers (Author Approval Pending — Do Not Submit Without Founder Sign-Off)
    affiliation: 1
affiliations:
  - name: EstCheck Open Scientific Infrastructure (https://estcheck.com)
    index: 1
date: 26 December 2026
bibliography: paper.bib
---

> **SUBMISSION STATUS: PREPARED DRAFT — NOT SUBMITTED.** Requires founder author-name sign-off, conflict-of-interest review, and Zenodo archival DOI activation prior to any submission to *Journal of Open Source Software* (JOSS).

# Summary

Scientific literature reviews, meta-analyses, and AI-assisted research syntheses routinely treat distinct publications as independent corroborating evidence, even when those publications derive from overlapping clinical cohorts, reused benchmark subsets, or shared primary studies. **EstCheck** (`v0.9.0`, Apache-2.0) is open-source scientific infrastructure for representing, computing, exchanging, and cryptographically verifying **evidence dependency**. It delivers:

1. **EDX v0.3.0 (`Evidence Dependency Exchange`)**: A normative JSON-LD / RFC 8785 JCS exchange specification [@rfc8785] interoperable with W3C PROV [@w3cprov] and RO-Crate [@rocrate], backed by **three zero-shared-code validators** in Python, zero-dependency Node.js ESM, and zero-dependency Go stdlib agreeing across **286/286** differential conformance fixtures and **200/200** seeded property-based fuzz trials.
2. **Calibrated Structural Independence Instruments**: Guaranteed positive-semidefinite (PSD) Gram-factor Kish effective counts [@kish1965] paired with Manski partial-identification `[L, U]` intervals [@manski1990] for missing provenance, leave-one-review-out jackknife Corrected Covered Area (CCA) [@pieper2014], transitive dataset/benchmark ancestry collapse, and monotone counterfactual foundation removal.
3. **EDBench v2.0**: A 60-case equal-information evidence-dependency benchmark (`20 dev`, `40 eval`) with isolated case authorship, strict `as_of_date` notice masking, 6 reference comparators, and explicit attribution ablations.
4. **Offline Cryptographic Verification**: Ed25519-signed append-only ledgers, RFC 6962 Merkle proofs [@rfc6962], external RFC 3161 TSA timestamp verification [@rfc3161], and a 100% client-side browser Scientific Workspace (`https://estcheck.com/workspace`).

# Statement of Need

Bibliometric platforms such as OpenAlex [@priem2022openalex], Crossref, and PubMed index publications and citations at global scale, while specialized overlap tools such as GROOVE [@perezbracchiglione2022groove] measure primary-study overlap inside pairwise umbrella reviews. However, researchers, systematic reviewers, integrity analysts, and scientific AI pipelines lack an open, language-neutral exchange format and reference implementation that:

- separates **primary epistemic dependence** (shared cohorts, benchmark subsets, reused control arms) from **non-sufficient contextual ties** (shared grants, coauthorship, institutional lineage);
- explicitly represents **unresolved / missing provenance** via partial-identification bounds rather than silently imputing missing origins as independent;
- prevents **hindsight temporal leakage** by masking retractions and corrections strictly at `as_of_date`; and
- commits analytical outputs and permanent scientific corrections to offline-verifiable, externally timestamped cryptographic ledgers without requiring relying parties to trust an operator server.

EstCheck fills this analytical and verification layer above open bibliographic registries without competing with them as a search engine.

# Software Architecture and Verification

EstCheck is distributed as a Python package (`estcheck`, requiring Python 3.11+, `cryptography`, `numpy`, and `requests`), a zero-dependency JavaScript/ESM validator (`packages/edx-js`), and a zero-dependency Go 1.24 stdlib validator (`packages/edx-go`). External implementers can test any validator CLI against the 286-fixture corpus using `conformance/edx-conformance-runner.py`.

Every release publishes bit-for-bit reproducible wheels, SHA-256 checksums, hash-pinned requirements, a CycloneDX 1.5 SBOM, and a full local CI verification suite (`ops/run_ci_local.py`). EstCheck explicitly enforces non-adjudication invariants (`is_universal_truth_score: false`, `is_misconduct_determination: false`): structural dependency measures are diagnostic tools, not statistical effective sample sizes or misconduct verdicts.

# Disclosure of AI Assistance & Conflict of Interest

- **AI Assistance:** Software engineering, differential testing, and manuscript drafting were assisted by automated coding agents under explicit founder directives and verified deterministically against unit tests, 3-language conformance harnesses, and live public APIs.
- **Conflicts of Interest & Funding:** Developed as an independent open-source project attributed to DWS Offshore Fund (`\$0.00` external grant funding received to date; no commercial sponsorship).

# References
