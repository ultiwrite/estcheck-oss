# EDBench v6.0 Fixtures (Project ANANKE, EstCheck v0.14.0)

> **Disclosure:** This directory provides an **internally curated synthetic schema & regression fixture suite** (`30` cases across `4` tasks) to smoke-test the zero-import scorer. It is **not** a blinded or temporally held-out external benchmark, and `sample_submission.json` is strictly a format smoke test (expected `30/30`). External third-party submissions: `0`.

## Tasks

1. **`table_classification`** (8 cases) — `exact_match_accuracy` across the 6 table classes.
2. **`study_identity_resolution`** (10 cases, including 6 `hard_negative` pairs such as `White 2021` with distinct DOIs) — `exact_match_accuracy` plus `hard_negative_false_merge_rate` (missing hard negatives remain in `hard_negative_total` and are counted in `hard_negative_missing`).
3. **`dependence_calibration`** (6 cases) — `exact_match_accuracy`.
4. **`counterfactual_consequence`** (6 cases) — `exact_match_accuracy`.

## Run the zero-import scorer

```bash
python3 -I benchmarks/edbench-v6/score_submission.py \
  benchmarks/edbench-v6/gold.json \
  benchmarks/edbench-v6/sample_submission.json
```
