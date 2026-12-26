# EDBench v4.0

- Total cases: `520` (`150 dev` / `370 sealed eval` across `8` slices).
- Strictly separates **probabilistic prediction interval scoring** (Winkler S_0.05) from **assumption-free partial-identification set scoring** (containment, width, Hausdorff distance).
- Includes 9-language multilingual slice (EN/ES/PT/FR/DE/IT/ZH/JA/KO), suppressor bridge topology, temporal cutoff traps, and indirect retraction reliance.
- Standalone zero-import scorer: `python3 -I benchmarks/edbench-v4/score_submission.py <gold.jsonl> <preds.jsonl>`.
