---
title: 'EstCheck: Cross-Language Scientific Evidence-Dependency Infrastructure, Monotone GLS Independence, EDX v0.3.0, and Offline-Verifiable Ledgers'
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

Scientific literature reviews, meta-analyses, and AI-assisted research syntheses routinely treat distinct publications as independent corroborating evidence, even when those publications derive from the same clinical trial (`NCT`), shared population cohort (`UK Biobank`, `NHANES`, `TCGA`), reused benchmark subsets, or overlapping primary studies. **EstCheck** (`v0.10.0`, Apache-2.0) is open-source scientific infrastructure for representing, computing, exchanging, and cryptographically verifying **evidence dependency**. It delivers:

1. **EDX v0.3.0 (`Evidence Dependency Exchange`)**: A normative JSON-LD / strict RFC 8785 JCS exchange specification [@rfc8785] with bidirectional W3C PROV-JSON [@w3cprov], RO-Crate 1.1 [@rocrate], ClinicalTrials.gov v2, Crossref, DataCite, Zotero CSL-JSON, and GROOVE CSV interoperability, backed by **three zero-shared-code validators** in Python, zero-dependency Node.js ESM, and zero-dependency Go stdlib agreeing across **286/286** v0.3 conformance fixtures, **26/26** v0.2 backward-compatibility fixtures, and **14/14** adversarial cross-language differential edge cases.
2. **Monotone GLS Structural Independence & Partial Identification**: Replacing equal-weight Kish counts (which suffer non-monotone majority-cluster drowning when a small independent trial joins a prolific cohort), EstCheck computes strictly positive-definite orthogonal hierarchical correlation matrices $R$, monotone Generalized Least Squares (GLS / BLUE) effective counts $N_{\text{opt}} = \mathbf{1}^T R^{-1}\mathbf{1}$, zero-parameter distinct-origin baselines $S$, nested Manski [@manski1990] and Empirical-Bayes partial-identification bounds for missing provenance, Value of Information (VOI) provenance triage, and exact `as_of_date` withdrawal masking.
3. **EDBench v3.0**: A 220-case (`60 dev`, `160 eval`) equal-label-space benchmark anchored in live public registries (ClinicalTrials.gov v2, Europe PMC, Crossref, DataCite) plus multilingual out-of-distribution and noisy-extractor slices, scored by a zero-import Python stdlib evaluator (`benchmarks/edbench-v3/score_submission.py`) using strictly proper Winkler Interval Score, selective-prediction AURC, Brier score, and cluster-aware bootstrap confidence intervals.
4. **Offline Cryptographic Custody & 60-Second Workspace**: Ed25519-signed append-only ledgers, RFC 6962 Merkle proofs [@rfc6962], external RFC 3161 TSA timestamp verification [@rfc3161], and a 100% client-side browser Scientific Workspace (`https://estcheck.com/workspace`) with privacy-preserving `#edx=` URL-hash sharing.

# Statement of Need

Bibliometric registries such as OpenAlex [@priem2022openalex], Europe PMC, Crossref, ClinicalTrials.gov, and DataCite index scholarly metadata at global scale, while umbrella-review tools such as GROOVE [@perezbracchiglione2022groove] compute pairwise study overlap [@pieper2014]. However, researchers, systematic reviewers, integrity offices, and scientific AI systems lack an open, language-neutral exchange format and analytical toolkit that:

- separates **primary epistemic dependence** (shared trials, cohorts, derivative analyses, benchmark subsets) from **non-sufficient contextual ties** (shared funding, authorship, institutional lineage);
- avoids equal-weight **Kish drowning** while remaining honest about when simpler zero-parameter distinct-origin counting ($S$) matches or outperforms complex kernels;
- refuses to treat **unresolved / missing provenance** as independent evidence, surfacing assumption-free Manski intervals and VOI provenance recommendations instead;
- prevents **hindsight temporal leakage** by masking retractions and corrections strictly at `as_of_date`; and
- commits analytical findings and permanent scientific corrections to offline-verifiable ledgers without requiring trust in a central operator.

# Software Architecture, Scaling & Verification

EstCheck distributes a zero-required-dependency core Python package (`estcheck`, Python 3.11+) with an optional `[aletheia]` analytics extra (`numpy`, `scipy`, `requests`), a zero-dependency JavaScript/ESM validator (`packages/edx-js`), a zero-dependency Go 1.24 stdlib validator (`packages/edx-go`), 21 MCP tools, and a reusable GitHub Action (`.github/actions/estcheck-verify`). On graphs up to `N = 2,000` studies (`1.47 MB`), Go validates EDX v0.3.0 in `234 ms`, Node.js in `427 ms`, and Python in `1,179 ms`; dense GLS solves `N = 1,000` in `3.30 s` (`45.7 MB` peak RAM).

EstCheck enforces explicit non-adjudication invariants (`is_universal_truth_score: false`, `is_misconduct_determination: false`): structural dependency counts are diagnostic provenance summaries, not statistical effective sample sizes or misconduct verdicts. Every release publishes bit-for-bit reproducible wheels, SHA-256 checksums, a CycloneDX 1.5 SBOM, and a 5-minute offline reproduction challenge (`reproduce/praxis_challenge/run_quick_reproduction.py`).

# Disclosure of AI Assistance & Conflict of Interest

- **AI Assistance:** Software engineering, adversarial audits, differential testing, and manuscript drafting were assisted by automated coding agents under founder directives and verified deterministically against unit tests, 3-language conformance harnesses, and live public registries.
- **Conflicts of Interest & Funding:** Independent open-source project attributed to DWS Offshore Fund (`\$0.00` external grant funding received to date; no commercial sponsorship; `0` third-party human reproductions submitted to date).

# References
