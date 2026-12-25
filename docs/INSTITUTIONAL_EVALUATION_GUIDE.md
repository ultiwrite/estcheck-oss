# Institutional Evaluation & Adoption Guide

SPDX-License-Identifier: Apache-2.0 · Copyright 2026 DWS Offshore Fund

This guide helps systematic review groups, research-integrity offices, scientific publishers, funding agencies, and AI-evaluation teams evaluate EstCheck (`v0.7.0`) locally against their own corpora without external vendor lock-in.

## What EstCheck Replaces — And What It Does Not

- **Not a search engine:** EstCheck sits *above* OpenAlex, PubMed/PMC, Crossref, ORCID, ROR, arXiv, and Retraction Watch rather than duplicating scholarly indexing.
- **What it provides:** An auditable, open-source analytical and cryptographic-verification layer that measures the gap between nominal publication/citation counts and distinguishable underlying evidence foundations (cohorts, trials, datasets, benchmarks, harnesses, and pipelines).

## Recommended 30-Minute Pilot Protocol

| Stakeholder | Input Artifact | Command / Workflow | Key Decision Question Answered |
|---|---|---|---|
| **Systematic Review / HTA Team** | BibTeX/RIS of competing meta-analyses or candidate reviews | `estcheck analyze compare revA.edx.json revB.edx.json` + `compute_jackknife_cca` | Are two ostensibly independent meta-analyses actually drawing from the same underlying clinical trials? |
| **Research-Integrity Office / Publisher** | Manuscript reference list (`.bib` / `.ris`) + Retraction/Correction metadata | `estcheck analyze bib manuscript.bib` | Does a claim rest on a retracted/corrected foundation or on a single fragile foundational study? |
| **AI Evaluation / Safety Team** | Benchmark & harness manifest (EDX v0.1 JSON-LD) | `estcheck edx assess suite.edx.json` + `estcheck analyze simulate ... --remove` | If one flagship benchmark or LLM judge family is contaminated, what fraction of model evaluations lose support? |
| **Research Funder / Program Officer** | Portfolio DOIs across funded grants | `estcheck analyze bib portfolio.bib --out-edx portfolio.edx.json` | Is a portfolio genuinely diversifying evidence foundations or funding 20 analyses of the same cohort? |

## Independent Methodological Verification

Before trusting any EstCheck output inside an institutional workflow, run the built-in Phase II pure-stdlib cross-check and Phase VI falsification suite locally:

```bash
# Pure-stdlib cross-check + proof of v0.6.0 -> v0.7.0 mathematical corrections
estcheck analyze audit-instruments

# Full local deterministic CI + asset-boundary + offline ledger verification
python3 ops/run_ci_local.py
```

## Interoperability Without Full-Stack Lock-In

Organizations that do not wish to run EstCheck's Python CLI can adopt **`EDX v0.1`** (`docs/edx/SPECIFICATION.md` and `docs/edx/edx-v0.1.schema.json`) directly in any language supporting JSON Schema Draft 2020-12 and SHA-256, or consume standard **RO-Crate 1.1** descriptors (`ro-crate-metadata.json`).

## Licensing, Privacy & Independence

- **Software license:** Apache-2.0 (`LICENSE`, `NOTICE`). No telemetry, no phone-home analytics, and no account required.
- **Local-first execution:** Private bibliographies and internal review tables stay strictly on institutional infrastructure unless you choose to query public metadata APIs (`--offline` modes available for pre-constructed EDX bundles).
- **No implied SLA:** EstCheck is published as open-source research infrastructure with low-overhead stewardship; see `docs/GOVERNANCE.md`.
