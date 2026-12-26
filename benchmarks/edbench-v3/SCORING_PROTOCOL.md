# EDBench v3.0 — Scoring Protocol & External Submission Guide

- **Version:** `3.0.0` (`220` cases: `60 dev` + `160 eval`)
- **Immutability:** `benchmarks/edbench-v1/` and `benchmarks/edbench-v2/` are preserved completely unchanged.
- **Leaderboard Status:** `leaderboard_published: false` (no competitive leaderboard until genuine external submissions exist).
- **Standalone Zero-Import Scorer:** `benchmarks/edbench-v3/score_submission.py` (Python 3 standard library only — zero `estcheck` imports).

## Provenance Slices

| Slice | Cases | Label Provenance | Purpose |
|---|---:|---|---|
| `registry_verified_nct` | 52 | ClinicalTrials.gov v2 NCT-to-PMID registry | Ground-truth shared trial vs distinct trial & Kish drowning |
| `biomedical_cohort_reuse` | 44 | Europe PMC observed cohorts + masked missingness | Non-citation cohort reuse, contextual negatives, MNAR abstention |
| `crossref_dated_retraction` | 38 | Crossref `updated-by` exact `YYYY-MM-DD` notices | Post-disclosure withdrawal vs pre-disclosure temporal traps |
| `datacite_ancestry_synthesis` | 32 | DataCite `relatedIdentifiers` lineage | Derivative synthesis overlap vs shared-method-only |
| `distribution_shift_unfamiliar` | 30 | Multilingual (ES/FR/DE/JA/ZH) novel registries | Real out-of-distribution generalization & honest failure rate |
| `conventional_wins_noisy_extractor` | 24 | Independent cohorts + noisy LLM edges | Penalizes uncalibrated graph over-collapse |

## Primary Metrics (Strictly Proper & Equal-Label-Space)
1. **Exact Accuracy + Cluster-Aware Bootstrap 95% CI** (resampling whole `cluster_id` groups, `B=1000`).
2. **Macro-F1** across all 8 valid classes.
3. **Strictly Proper Winkler Interval Score $S_{0.05}([L,U], y)$** (lower is better; penalizes BOTH miscoverage AND trivial wide intervals!).
4. **Selective-Prediction AURC** (Area Under Risk-Coverage Curve, lower is better; rewards honest low confidence on OOD/unresolved cases).
5. **Brier Score & Log-Loss** on binary material dependency change.
6. **Worst-Group Slice Accuracy** + explicit OOD (`distribution_shift_unfamiliar`) and `conventional_wins_noisy_extractor` breakdowns.

## How to Score Any External System (Zero EstCheck Imports)
```bash
python3 benchmarks/edbench-v3/score_submission.py \
  --ground-truth benchmarks/edbench-v3/eval.jsonl \
  --predictions benchmarks/edbench-v3/reference_praxis_eval_predictions.jsonl
```
