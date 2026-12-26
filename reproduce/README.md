# Independent Clean-Environment Reproduction Guide (EstCheck v0.8.0)

**License:** Apache-2.0 · **Copyright:** 2026 DWS Offshore Fund

This directory enables an unaffiliated researcher to independently reproduce EstCheck's published empirical calculations, statistical null models, 3-language EDX v0.2.0 conformance checks, EDBench v1.0 evaluations, and Ed25519/RFC-6962 cryptographic ledger verifications **without contacting the founder, accessing private datasets, or inheriting local development caches**.

> **Epistemic Transparency Notice:** Reproductions executed by the EstCheck maintainers inside clean isolated environments are recorded as **`internal_clean_env_reproduction`** — never as independent third-party validation. Independent third-party validation requires execution by an unaffiliated group.

## What Is Included

- [`manifest.json`](manifest.json) — Machine-readable inventory of every major empirical result (`Campaigns O–Z`, `EDBench v1.0`, `EDX v0.2.0` 3-language conformance, and signed ledgers), specifying hypotheses, preregistration SHA-256 commitments, inclusion/exclusion criteria, source acquisition procedures, dataset versions, exact analysis commands, random seeds, expected numerical values, acceptable tolerances, statistical methods, known limitations, and cryptographic verification steps.
- [`requirements-lock.txt`](requirements-lock.txt) — Deterministic dependency pin for Python 3.12+.
- [`run_clean_reproduction.py`](run_clean_reproduction.py) — Zero-cache clean-environment runner that isolates `HOME`, `XDG_CACHE_HOME`, and temp directories, executes all deterministic checks against the public repository artifacts, asserts numerical tolerances, tests 1-byte tamper rejection on every signed ledger, and writes a verifiable JSON receipt.

## Five-Minute Clean Reproduction

```bash
git clone https://github.com/ultiwrite/estcheck-oss.git
cd estcheck-oss
git checkout v0.8.0

python3 -m venv /tmp/estcheck-repro-venv
/tmp/estcheck-repro-venv/bin/pip install -r reproduce/requirements-lock.txt
/tmp/estcheck-repro-venv/bin/pip install --no-deps .

/tmp/estcheck-repro-venv/bin/python reproduce/run_clean_reproduction.py \
  --out /tmp/estcheck-repro-receipt.json
```

## Non-Redistributable Upstream Sources

EstCheck never redistributes copyrighted full-text articles or proprietary third-party databases. Where upstream records cannot be bundled directly (e.g., live Crossref notices, Europe PMC citation graphs, NCBI PMC OA JATS XML articles, arXiv metadata), `manifest.json` publishes exact API queries, persistent identifiers (DOIs / PMCIDs / arXiv IDs), acquisition instructions, and SHA-256 digests of the resulting derived EDX graphs so any third party can reconstruct the corpus directly from the original public registries.
