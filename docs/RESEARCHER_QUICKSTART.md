# Researcher Quickstart (5-Minute Verified Workflow)

SPDX-License-Identifier: Apache-2.0 · Copyright 2026 DWS Offshore Fund

Go from zero to an audited, dependency-adjusted evidence assessment and offline cryptographic verification in under five minutes — with no account, API key, or proprietary backend required.

## 1. Install EstCheck `v0.7.0`

```bash
python3 -m venv .venv && source .venv/bin/activate

# Install core package + optional scientific network analytics from EstCheck's verified PEP 503 index
pip install --extra-index-url https://estcheck.com/releases/simple/ "estcheck[aletheia]==0.7.0"
```

*(Prefer installing straight from GitHub source? `pip install "git+https://github.com/ultiwrite/estcheck-oss.git@v0.7.0#egg=estcheck[aletheia]"`.)*

## 2. Inspect & Validate an Evidence Dependency Exchange (`EDX v0.1`) Bundle

```bash
# Download or use a local EDX v0.1 JSON-LD bundle
curl -fsSLO https://estcheck.com/data/campaign_o_ai_eval.edx.json

# Validate JSON Schema, semantic constraints, and canonical SHA-256 integrity envelope
estcheck edx validate campaign_o_ai_eval.edx.json

# Run the canonical 7-question AXIOMA assessment workflow on the bundle
estcheck edx assess campaign_o_ai_eval.edx.json
```

## 3. Simulate Removal or Partial Weakening of a Foundational Dependency

```bash
# What happens if a single dominant benchmark or cohort is removed or weakened by 50%?
estcheck analyze simulate campaign_o_ai_eval.edx.json --remove benchmark:mmlu
estcheck analyze simulate campaign_o_ai_eval.edx.json --weaken benchmark:mmlu=0.5
```

## 4. Analyze Your Own DOI, Paper Set, Bibliography, or Open-Access Systematic Review

```bash
# Single DOI (resolves OpenAlex + PMC metadata; keeps contextual institution/funding ties segregated!)
estcheck analyze doi 10.1056/NEJMoa1911303

# BibTeX (.bib), RIS (.ris), CSL-JSON (.json), or plain DOI list -> full 7-question assessment + EDX export
estcheck analyze bib references.bib --out-edx my_review.edx.json

# Compare two collections to detect hidden shared underlying datasets/trials
estcheck analyze compare collection_a.edx.json collection_b.edx.json

# Wrap an EDX bundle in an RO-Crate 1.1 archival package
estcheck edx to-ro-crate my_review.edx.json --out ro-crate-metadata.json
```

## 5. Offline Cryptographic Verification & Tamper Detection

```bash
curl -fsSLO https://estcheck.com/data/axioma-ledger-export.json
curl -fsSLO https://estcheck.com/data/axioma_public_key.pem

# Verify every Ed25519 signature, SHA-256 hash chain link, and RFC 6962 Merkle root offline
estcheck-verify axioma-ledger-export.json --public-key axioma_public_key.pem

# Confirm tampering is immediately rejected
sed 's/axioma_campaign/axioma_TAMPERED/' axioma-ledger-export.json > tampered.json
estcheck-verify tampered.json --public-key axioma_public_key.pem   # exits non-zero!
```

## Epistemic Interpretation Contract

- **Dependency is not misconduct or invalidity.** High single-point-of-failure (SPOF) exposure on UK Biobank, ImageNet, or a landmark trial measures structural concentration, not research defect.
- **Contextual ties are never conflated with primary epistemic dependence.** Shared funding, authorship, or institutional lineage default to coupling weight `0.0` in the primary kernel and appear only when explicitly activated in sensitivity branches.
- **Kish structural $N_{\text{eff}}$ is not a universal truth score** and is not equivalent to a statistically validated inverse-variance effective sample size (ESS) unless empirical effect covariances match the explicit typed kernel $R_{ij}$.
