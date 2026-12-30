# EstCheck v0.12.0 — Integrations Guide

EstCheck exposes reproducible evidence-integrity, claim-lineage, and counterfactual meta-analysis reconstruction workflows through standard open interfaces.

## CLI

```bash
estcheck reconstruct studies.json
estcheck check-doi 10.1056/nejmoa2007621
estcheck temporal-diff --from 2018-12-31 --to 2026-12-25
```

## MCP Server (26 Tools)

Run via stdio:

```bash
python3 -m estcheck.mcp_server
```

New in `v0.12.0` (ALETHEIA II):
- `estcheck_reconstruct_meta_analysis` — pool across FE, DL, REML, HKSJ, and NN-GLS-RE, compute counterfactual removal shifts, and find study/cluster `MERS`.
- `estcheck_claim_lineage_classify` — classify citations/table rows into the 12-level dependence taxonomy.
- `estcheck_temporal_observatory_diff` — diff forward-masked cumulative snapshots (`2018-12-31` → `2026-12-25`).

## Jupyter Notebook

See [`examples/notebooks/estcheck_counterfactual_reconstruction.ipynb`](../examples/notebooks/estcheck_counterfactual_reconstruction.ipynb).

## Zotero / BibTeX / RIS Audit

```bash
python3 examples/zotero_evidence_audit.py my_library.bib --offline
```

Omit `--offline` to look DOIs up live in Crossref and OpenAlex. With `--offline`, almost every DOI is reported as `not_checked`, because the bundled records cover only papers in the published reconstructions.

## Browser Triage & Interactive Forest Plot

- Interactive Counterfactual Reconstruction & SVG Forest Plot: https://estcheck.com/reconstruct
- 60-second DOI / Bibliography Triage Workspace: https://estcheck.com/workspace
- Project ALETHEIA II Observatory & Temporal Timeline: https://estcheck.com/aletheia-ii
