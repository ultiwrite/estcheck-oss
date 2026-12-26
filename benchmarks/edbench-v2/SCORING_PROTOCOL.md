# EDBench v2.0 — Independent Evidence-Dependency Benchmark & Scoring Protocol

- **Version:** `2.0.0` (EstCheck `v0.9.0`, Project ARCHĒ)
- **License:** Apache-2.0 (`2026 DWS Offshore Fund`)
- **Predecessor Preservation:** `benchmarks/edbench-v1/` (75 cases) is preserved byte-for-byte unchanged.
- **Public Leaderboard Status:** **Not published.** Per Project ARCHĒ §5, EstCheck will not publish a competitive leaderboard until external third-party submissions exist under comparable information-access rules.

## 1. Design Principles & Information-Access Fairness

EDBench v1.0 (`v0.8.0`) suffered from a representational asymmetry identified during the Project ARCHĒ adversarial audit: the graph baseline received structured `primary_relations` while publication-count and citation baselines read only paper counts/citation lists.

EDBench v2.0 eliminates that asymmetry by enforcing an **Equal-Information Contract**:

1. **Isolated Case Authorship:** All 60 cases (`20 dev`, `40 eval`) were authored independently by isolated authors with **zero access** to EstCheck's solver code (`estcheck/aletheia/`).
2. **Equal Raw Input (`raw_evidence_packet`):** Every fair comparator receives **only** `raw_evidence_packet` (claim text, `as_of_date`, and raw paper metadata: titles, abstracts, `stated_data_origins`, `stated_methods`, `authors`, `institutions`, `funding`, `citations_in_packet`, and `notice` objects strictly filtered to `disclosed_at <= as_of_date`).
3. **Zero Hindsight Leakage:** The harness strips any retraction, expression of concern, or correction whose `disclosed_at > as_of_date` before invoking any comparator. For example, the Surgisphere hydroxychloroquine corpus is evaluated both pre-retraction (`2020-05-29`) and post-retraction (`2020-06-15`).
4. **Separate Ablation Channel (`noisy_extracted_edges`):** Automatically extracted edges—containing deliberate false positives (homonym acronyms, negated mentions, commodity software, contextual grants/coauthors)—are exposed **only** to explicit ablation baselines (`C4` and `C6`) to decompose extraction noise vs. algorithmic reasoning vs. oracle representation.

## 2. Corpus Structure (60 Cases Across 8 Categories & 10 Domains)

| Category | Dev | Eval | Total | Purpose |
|---|---:|---:|---:|---|
| `synthetic_structural` | 2 | 4 | 6 | Known exact structural graphs (cohorts, cascades, diamond ancestry) |
| `adversarial` | 2 | 4 | 6 | Homonyms (`NHIS` across 4 nations), negated mentions, disguised derivative corpora, contextual-only traps |
| `real_world` | 3 | 7 | 10 | Documented metascience cases (UK Biobank GWAS, Framingham, TCGA, MIMIC, ImageNet/MMLU/SWE-bench, etc.) |
| `incomplete_evidence` | 3 | 7 | 10 | Redacted proprietary EHRs, missing provenance, partial identification required |
| `multi_interpretation` | 2 | 4 | 6 | Genuinely ambiguous boundary cases with multiple defensible `acceptable_labels` |
| `null_no_change` | 2 | 4 | 6 | Distinct studies sharing only commodity software (`Python/R/PyTorch`) or funding; adjustment must NOT collapse |
| `conventional_wins` | 2 | 4 | 6 | Clean independent studies plagued by noisy automated edge extractors where simple counting beats noisy graph collapse |
| `withdrawal_and_ancestry` | 4 | 6 | 10 | Pre- vs. post-retraction chronology, minor errata vs. fatal retractions, transitive dataset/benchmark ancestry |
| **Total** | **20** | **40** | **60** | **10 disciplines** |

## 3. Canonical Label Set

- `GENUINELY_INDEPENDENT`
- `SHARED_PRIMARY_ORIGIN`
- `SHARED_METHOD_OR_BENCHMARK_ONLY`
- `DERIVATIVE_OR_SYNTHESIS_OVERLAP`
- `SUPERSEDED_OR_WITHDRAWN`
- `UNRESOLVED_AMBIGUOUS`
- `NO_MATERIAL_DEPENDENCY_CHANGE`

## 4. Reference Comparators (C1–C6)

- **Fair Equal-Information Comparators (read `raw_evidence_packet` only):**
  - `C1_publication_count`: Naive publication count ($N_{\text{eff}} = N$, naive notice check).
  - `C2_citation_pagerank`: Internal citation PageRank / reciprocity adjustment.
  - `C3_pieper_cca_synthesis`: Adapted Pieper (2014) Corrected Covered Area + exact-string origin overlap + notice filter.
  - `C5_equal_input_estcheck_psd`: EstCheck `v0.9.0` guaranteed-PSD Gram-factor Kish + contextual quarantine + negation/homonym guards + Manski partial-identification `[L, U]` bounds.
- **Attribution Ablations (explicitly flagged `equal_information_fair: false`):**
  - `C4_naive_graph_noisy_edges_ablation`: Uncalibrated graph collapse over `noisy_extracted_edges` (including false positives & contextual ties).
  - `C6_oracle_clean_graph_ablation`: Same PSD Kish kernel over noise-free pre-extracted edges (`is_false_positive == false`, contextual quarantined).

## 5. Metrics Reported

1. **Exact & Acceptable Classification Accuracy** with Wilson 95% confidence intervals.
2. **Effective Independent Count MAE** against the midpoint of `true_effective_independent_range`.
3. **Uncertainty Interval Coverage**: whether `[pred_lo, pred_hi]` overlaps `[true_lo, true_hi]` (within `0.15` numerical tolerance).
4. **Probability Calibration**: Brier score and 5-bin Expected Calibration Error (ECE) on `should_adjustment_materially_change_conclusion`.
5. **Runtime Cost**: Wall-clock milliseconds per case.
6. **Missing-Evidence Degradation Curve**: Accuracy and interval coverage as stated origins are randomly dropped at rates `0%`, `20%`, `40%`, and `60%` (5 seeded trials per non-zero drop rate).
7. **Attribution Decomposition**: Explicit separation of algorithmic gain (`C5 - C1`, `C5 - C3`), denoising/quarantine gain (`C5 - C4`), oracle edge gap (`C6 - C5`), and the `conventional_wins` slice.

## 6. Reproducible Execution

```bash
# Run held-out evaluation split (zero network access, no EstCheck account required)
estcheck benchmark run --bench-dir benchmarks/edbench-v2 --split eval

# Run development split
estcheck benchmark run --bench-dir benchmarks/edbench-v2 --split dev
```

To evaluate an external system, read `benchmarks/edbench-v2/eval.jsonl`, strip `ground_truth` and `noisy_extracted_edges`, enforce `disclosed_at <= raw_evidence_packet.as_of_date`, emit `{pred_label, pred_neff, pred_interval, prob_material_change}`, and score with `estcheck.aletheia.arche.benchmark_v2`.
