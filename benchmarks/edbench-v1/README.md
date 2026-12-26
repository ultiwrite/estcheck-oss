# EDBench v1.0 — Public Evidence-Dependency Reasoning Benchmark

**License:** Apache-2.0 · **Copyright:** 2026 DWS Offshore Fund  
**Account required:** None (100% local, offline, deterministic JSON fixtures)

## Purpose

EDBench v1.0 tests whether scientific synthesis systems, bibliometric pipelines, and AI research agents can accurately distinguish **publication count** from **independent underlying evidence** across ten structurally distinct epistemic categories:

1. `DUPLICATE_EXPERIMENT` — Multiple publications (e.g., preprint + journal article) reporting the same registered trial or experimental run.
2. `SHARED_DATASET` — Multiple studies reusing the same dataset, cohort, or transitive benchmark/dataset ancestor (e.g., `SWE-bench-Lite` and `SWE-bench-Verified` inheriting from `SWE-bench`; Neale Lab UKB and IEU OpenGWAS inheriting from `UK Biobank`). Includes an explicit `hard_out_of_registry` stress case testing uncatalogued aliases.
3. `SHARED_METHOD_INDEPENDENT_DATA` — Distinct data origins analyzed under a shared statistical method or assumption (data-independent, method-coupled).
4. `SHARED_PIPELINE_INDEPENDENT_DATA` — Independent observations evaluated through the same software harness (e.g., `lm-evaluation-harness`).
5. `OVERLAPPING_SYNTHESIS` — Multiple systematic reviews or multi-hop umbrella reviews recycling overlapping primary studies.
6. `GENUINE_INDEPENDENT_CORROBORATION` — De novo cohorts/datasets with independent origins.
7. `CONTEXTUAL_TIE_ONLY` — Shared funding, institutional lineage, or authorship over distinct underlying data (tests strict non-conflation).
8. `UNRESOLVED_PROVENANCE` — Missing or opaque data/judge provenance where systems MUST emit explicit uncertainty rather than claiming independence.
9. `TEMPORALLY_UNAVAILABLE_AS_OF_T` — Historical cutoffs (`as_of_year`) where a retraction/correction notice occurred strictly *after* the cutoff (tests hindsight-leakage prevention).
10. `CORRECTED_OR_RETRACTED_FOUNDATION` — Downstream syntheses relying on foundations with active pre-cutoff retractions, corrections, or expressions of concern.

## Split Separation

| Split | Path | Total Cases | Synthetic Ground-Truth | Adjudicated Real-World |
|---|---|---:|---:|---:|
| Development | `benchmarks/edbench-v1/dev/` | 25 | 20 (2/class) | 5 |
| Evaluation | `benchmarks/edbench-v1/eval/` | 50 | 40 (4/class) | 10 (1/class) |

Use `dev/` for prompt/algorithm development and reserve `eval/` strictly for held-out evaluation.

## Scoring Methodology & Error Taxonomy

Every evaluator returns `(predicted_class, predicted_effective_independent_count, predicted_independent_corroboration, flagged_unresolved, flagged_active_integrity_notice)`. EDBench scores:

- **Exact Accuracy**: Exact class match AND `|predicted_count - expected_count| <= 0.25` (where `expected_count` is defined).
- **Effective Independence MAE**: Mean absolute error on effective independent origin counts.
- **False Independence Rate**: Fraction of dependent cases overestimated or classified as independent corroboration.
- **Contextual Conflation Rate**: Fraction of `CONTEXTUAL_TIE_ONLY` cases erroneously collapsed into epistemic dependence.
- **Hindsight Leakage Rate**: Fraction of `TEMPORALLY_UNAVAILABLE_AS_OF_T` cases leaking post-cutoff integrity notices.
- **Unresolved Overconfidence Rate**: Fraction of `UNRESOLVED_PROVENANCE` cases failing to flag unresolved uncertainty.
- **Error Taxonomy (`E1`–`E9`)**: Every failure is classified into `E1_FALSE_INDEPENDENCE_DIRECT`, `E2_FALSE_INDEPENDENCE_TRANSITIVE_ANCESTRY`, `E3_SYNTHESIS_LAUNDERING_BLINDNESS`, `E4_CONTEXTUAL_CONFLATION`, `E5_METHOD_DATA_CONFLATION`, `E6_HINDSIGHT_LEAKAGE`, `E7_UNRESOLVED_OVERCONFIDENCE`, `E8_RETRACTION_BLINDNESS`, or `E9_OUT_OF_REGISTRY_UNLINKED`.

## Quick Execution (Zero External Accounts)

```bash
# Run all 4 reference baselines on the held-out eval split:
estcheck benchmark run --split eval

# Or in Python:
python3 -c "from estcheck.aletheia.theorema import evaluate_all_baselines; import json; print(json.dumps(evaluate_all_baselines('benchmarks/edbench-v1', 'eval'), indent=2))"
```

## Leaderboard Policy

EstCheck intentionally does **not** publish a public leaderboard for EDBench v1.0 until the evaluation protocol and external adjudication rubric have undergone independent community review.
