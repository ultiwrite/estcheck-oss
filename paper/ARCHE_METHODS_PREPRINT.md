# Computable Scientific Evidence Dependency Under Incomplete Provenance: Monotone GLS Identification, Pre-Acquisition Audited Discovery Across 16,178 Scholarly Records, and Cross-Language Interoperability

> **PREPRINT STATUS: PREPARED DRAFT — NOT SUBMITTED.** Target venues: MetaArXiv preprint followed by *Quantitative Science Studies* (QSS) or *Research Synthesis Methods*. Requires founder author attribution sign-off and archival DOI activation prior to submission.  
> **Software Version:** EstCheck `v0.10.0` (Project PRAXIS, Apache-2.0, `https://github.com/ultiwrite/estcheck-oss`).

## Abstract

Scientific claims frequently appear supported by dozens of publications that draw upon a far smaller set of underlying clinical trials, population cohorts, or derivative datasets. Following an adversarial 15-point methodological audit of EstCheck `v0.9.0` (permanently logged as Signed Correction #7), we present **EstCheck v0.10.0 (Project PRAXIS)** and **EDX v0.3.0**. First, we prove that equal-weight Kish effective counts violate monotonicity via *majority-cluster drowning* (adding one independent trial alongside 100 papers from one biobank drops Kish from `1.247` to `1.272`, erasing `0.975` independent trials) and replace it with a strictly positive-definite orthogonal variance-tier kernel and monotone Generalized Least Squares (GLS / BLUE) effective count $N_{\text{opt}} = \mathbf{1}^T R^{-1}\mathbf{1}$ (`2.247`), alongside zero-parameter distinct-origin baselines ($S$) and nested Manski / Empirical-Bayes partial-identification bounds. Second, we execute a **pre-acquisition externally timestamped** empirical study (`Sectigo RFC 3161 TSA: 2026-12-26T11:40:49Z`, strictly prior to corpus fetch `11:46:35Z`) across **16,178 real scholarly records** spanning 5 public registries (Europe PMC, Crossref, ClinicalTrials.gov v2, DataCite, PubMed/MEDLINE), 12 disciplines, and 3 publication eras (`0` future-dated records): 7 of 8 confirmatory hypotheses are supported under BH-FDR (`q < 0.05`) while 1 (`H_P3`, synthesis concentration inflation floor) is honestly reported as `INCONCLUSIVE_UNDERPOWERED` (`q = 0.1759`). Notably, across 79 Crossref-dated retracted targets (`3,899` citing pairs), **`49.78%` (`1,941/3,899`)** of citing works were published $\ge 12$ months *after* official retraction disclosure, yet only **`1.97%` (`57/2,891`)** of citing abstracts explicitly mention retraction or critical stance. Third, on **EDBench v3.0** (`220` cases: `60 dev`, `160 eval`, zero-import stdlib scorer), we transparently document both strengths and unfavorable tradeoffs: zero-parameter distinct-origin counting (`B4`) achieves lower overall Winkler Interval Score (`0.71` vs `1.38`) on cleanly partitioned registries, while PRAXIS GLS + VOI (`B6`) leads on exact accuracy (`88.8%` vs `86.2%`), Macro-F1 (`0.890`), Brier (`0.044`), and selective-prediction AURC (`0.007`), while honestly achieving only `18.2%` exact accuracy on unstructured multilingual out-of-distribution texts. Fourth, three independent EDX v0.3.0 validators (Python, zero-dependency Node.js ESM, Go 1.24 stdlib) achieve `286/286` conformance and `0/14` adversarial differential disagreements.

## 1. Introduction, Adversarial Self-Audit & Epistemic Boundaries

Prior to extending EstCheck, we subjected `v0.9.0` (Project ARCHĒ) to an adversarial 15-point validity audit (`02_ARCHE_ADVERSARIAL_SCIENTIFIC_AUDIT.md`, permanently logged in Signed Correction #7), finding **8 invalidated** and **6 flawed** claims: (i) non-monotone equal-weight Kish drowning; (ii) factor-vector L2 normalization erasing `dependency_strength`; (iii) retrospective post-hoc TSA stamping misconstrued as pre-acquisition commitment; (iv) trivial Manski coverage compared against an incompatible within-10% point-accuracy baseline; (v) eval-leaked dataset regexes and unequal label spaces in EDBench v2.0; and (vi) 14 cross-language EDX edge-case discrepancies. All 14 technical and methodological defects were repaired in `v0.10.0` without rewriting immutable historical releases (`v0.4.0`–`v0.9.0`).

Throughout this work we enforce four non-negotiable epistemic boundaries:
1. Structural $N_{\text{opt}}$ and $S$ are provenance-graph summaries, **not** statistical effective sample sizes (ESS) unless study sampling covariances match the kernel.
2. Contextual ties (`SHARED_FUNDING`, `SHARED_AUTHORSHIP`, `SHARED_INSTITUTIONAL_LINEAGE`) are **non-sufficient** to establish epistemic dependence.
3. Counterfactual foundation removal measures structural fragility, **not** scientific falsity.
4. Cryptographic authenticity and RFC 3161 timestamps establish byte integrity and existence time, **not** scientific truth.

## 2. Identifiability, Monotone GLS & Partial Identification

### 2.1 Observational Equivalence & Fundamental Unidentifiability
From citation graphs and funding metadata alone, distinct studies sharing an undisclosed cohort versus genuinely independent cohorts are **fundamentally unidentifiable**: we construct explicit observationally equivalent 10-study pairs sharing identical citation graphs and funding edges whose true GLS effective counts differ by `7.281` (`2.719` vs `10.000`).

### 2.2 Strictly PD Orthogonal Variance-Tier Kernel & Monotone GLS $N_{\text{opt}}$
Each study $i$ receives orthogonal variance-tier loadings across empirical data/cohort ($\sigma_{\text{data}}^2 = 0.80$), methodological pipeline ($\sigma_{\text{meth}}^2 = 0.12$), and idiosyncratic residual ($\sigma_{\text{idio}}^2 = 0.08$), preserving actual `dependency_strength` and `overlap_weight` and propagating transitive derivative chains cleanly (`s3 -> s2 -> s1`). Because $\sigma_{\text{idio}}^2 > 0$, $R \succ 0$ strictly ($\lambda_{\min}(R) \ge \sigma_{\text{idio}}^2$). By Cauchy–Schwarz, the minimum-variance GLS / BLUE precision count $N_{\text{opt}} = \mathbf{1}^T R^{-1}\mathbf{1}$ is strictly monotone under independent study addition and satisfies $N_{\text{opt}} \ge N_{\text{Kish}}$ with drowning gap $\Delta_{\text{drown}} = N_{\text{opt}} - N_{\text{Kish}} \ge 0$ (Figure 1, `paper/figures/fig1_gls_vs_kish_drowning.svg`). On `100` UK Biobank papers plus `1` independent FinnGen trial, $N_{\text{opt}} = 2.2469$ whereas $N_{\text{Kish}} = 1.2718$ ($\Delta_{\text{drown}} = 0.9751$).

### 2.3 Nested Partial-Identification Bounds & Value of Information (VOI)
When $U$ of $N$ studies lack resolved primary origins, we compute nested intervals: assumption-free monotone Manski $[N_{\text{opt}}(\text{resolved}),\, N_{\text{opt}}(\text{resolved}) + U]$, $\alpha$-reuse sensitivity bounds, and Empirical-Bayes MCAR/MNAR intervals. Evaluating intervals with the strictly proper Winkler Interval Score $S_{0.05}([L,U], y)$ (Gneiting & Raftery, 2007) penalizes both miscoverage and trivial width. Our VOI triage (`recommend_next_evidence`) ranks unresolved studies (`-1.00` guaranteed Manski width reduction) and uncertain `INFERRED` edges to minimize provenance audit effort.

## 3. Pre-Acquisition Timestamped 16,178-Record Empirical Discovery Program

Prior to fetching any corpus records, `site/data/praxis_preregistration.json` (SHA-256 `2d7dd4fc...`) was timestamped by Sectigo Public Time Stamping Signer (`2026-12-26T11:40:49Z`). Corpus acquisition commenced strictly afterwards (`2026-12-26T11:46:35Z`) across 5 zero-key public registries (`10,752` stratified works across 12 disciplines $\times$ 3 eras, `341` ClinicalTrials.gov v2 trials with `964` `RESULT`/`DERIVED` PMIDs, `156` Crossref notices + `79` enriched retracted targets with `3,829` distinct citing works, and `554` DataCite dataset DOIs; `0` future-dated works; Figure 2, `paper/figures/fig2_praxis_16k_hypotheses.svg`):

| ID | Direction | Verdict | $p$ / BH-$q$ | Observed Result |
|---|---|---|---:|---|
| `H_P1` | Consensus Fragility (ClinicalTrials v2) | **SUPPORTED** | $p \le 4.998\times 10^{-4}$, $q = 5.711\times 10^{-4}$ | Median `3.00` papers/multi-pub NCT (`mean=5.66, n=143`); mean top-1 GLS loss `28.71%` (`K=44`) |
| `H_P2` | Dataset Reuse & Era Growth (12 Disc.) | **SUPPORTED** | $p \le 4.998\times 10^{-4}$, $q = 5.711\times 10^{-4}$ | $\chi^2 = 866.26$; observability rises `9.75%` (2010–15) $\to$ `11.38%` (2016–20) $\to$ `14.32%` (2021–26) |
| `H_P3` | Evidence Cascades via Synthesis | **INCONCLUSIVE_UNDERPOWERED** | $p = 0.1759$, $q = 0.1759$ | Honest partial negative: synthesis share higher in high-reuse cells (`38.7%` vs `22.9%`, $p=0.004$), but median $N/\text{GLS} = 1.345 < 1.50$ |
| `H_P4` | Temporal Robustness (`as_of_date`) | **SUPPORTED** | $p = 4.720\times 10^{-71}$, $q = 1.888\times 10^{-70}$ | `127/164 (77.44%)` historical hindsight contamination eliminated by exact `YYYY-MM-DD` masking |
| `H_P5` | Retraction Cascade Persistence | **SUPPORTED** | $p < 10^{-300}$, $q < 10^{-300}$ | `1,941/3,899 (49.78%)` citing papers published $\ge 12$ months *after* Crossref retraction; only `57/2,891 (1.97%)` abstracts note retraction/critique |
| `H_P6` | Missing Provenance Proper Scoring | **SUPPORTED** | $p \le 4.998\times 10^{-4}$, $q = 5.711\times 10^{-4}$ | Mean Winkler improvement `+1101.84` vs naive point count and `+95.89` vs EB-MCAR under real MNAR |
| `H_P7` | Value of Information (VOI) Triage | **SUPPORTED** | $p \le 4.998\times 10^{-4}$, $q = 5.711\times 10^{-4}$ | Mean fragility error `0.2410` (VOI) vs `0.2727` (random) |
| `H_P8` | Simplicity vs. Kish Drowning (`K=44`) | **SUPPORTED** | $p \le 4.998\times 10^{-4}$, $q = 5.711\times 10^{-4}$ | Median $|S - N_{\text{opt}}| = 0.2000$; median Kish drowning loss `1.7455` trials |

### Three Traceable Real-World Case Studies
1. **Cardiometabolic Phase 3 Trials (ClinicalTrials.gov v2):** `N = 101` papers derive from `S = 10` trials; GLS $N_{\text{opt}} = 13.87$ vs equal-weight Kish `4.14` (`9.72` independent trials drowned!). Top trial `NCT01794143` accounts for `53` papers (`51.5%` collapse upon removal).
2. **Biomedical Cohort Reuse & VOI Triage (Europe PMC):** `N = 41` papers (`35` resolved across `S = 4` cohorts, `6` unresolved); Manski `[4.82, 10.82]`, EB-MNAR `[4.82, 6.37]`; top VOI audit target `pmid:20299623` (`-1.00` guaranteed width reduction).
3. **NEJM Surgisphere Retraction Cascade (`doi:10.1056/nejmoa2007621`):** Published `2020-05-01`, retracted `2020-06-04` (`10.1056/nejmc2021225`); `25/25` captured citing papers published $\ge 12$ months post-retraction with only `1/25` abstract explicitly acknowledging retraction/critique.

## 4. EDBench v3.0 Equal-Label-Space Evaluation & Honest Failure Modes

On `EDBench v3.0` (`220` cases: `60 dev`, `160 eval`, zero-import stdlib scorer `score_submission.py`; Figure 3, `paper/figures/fig3_edbench_v3_winkler_ood.svg`), all 6 comparators predict across identical 8-label spaces with zero eval-leaked dataset regexes:

| Comparator | Exact Acc (Cluster Boot 95% CI) | Macro-F1 | Winkler $S_{0.05}$ ($\downarrow$) | AURC ($\downarrow$) | Noisy-Extractor | Multilingual OOD |
|---|---:|---:|---:|---:|---:|---:|
| `B1_pub_count` | `11.9% [0.063, 0.189]` | `0.026` | `53.93` | `0.865` | `0.0%` | `27.3%` |
| `B2_citation_graph` | `38.1% [0.296, 0.463]` | `0.312` | `25.16` | `0.327` | `0.0%` | `27.3%` |
| `B3_pieper_cca` | `50.6% [0.418, 0.591]` | `0.382` | `6.83` | `0.153` | `0.0%` | `0.0%` |
| `B4_simple_distinct_origins` | `86.2% [0.806, 0.913]` | `0.869` | **`0.71`** | `0.010` | `100.0%` | `0.0%` |
| `B5_estcheck_kish_v09` | `70.6% [0.623, 0.783]` | `0.667` | `2.31` | `0.099` | `0.0%` | `0.0%` |
| **`B6_estcheck_praxis_gls_voi`** | **`88.8% [0.833, 0.935]`** | **`0.890`** | `1.38` | **`0.007`** | **`100.0%`** | `18.2%` |

Two honest tradeoffs stand out: (i) zero-parameter `B4` beats `B6` on overall Winkler score (`0.71` vs `1.38`) on cleanly partitioned registries, confirming that practitioners should report $S$ alongside GLS $N_{\text{opt}}$; (ii) without memorized dataset regexes, `B6` achieves only `18.2%` exact accuracy on unstructured multilingual OOD texts, succeeding primarily through calibrated abstention (`AURC = 0.007`).

## 5. Reproducibility, External Verification Status & Disclosures

- **5-Minute Reproduction Challenge:** `python3 reproduce/praxis_challenge/run_quick_reproduction.py` verifies all 7 cryptographic, statistical, benchmark, and 3-language conformance checks offline in `< 6 s`.
- **Honest External Status:** As of `v0.10.0`, `0` unaffiliated third-party human reproductions have been submitted, `0` peer-reviewed venues have accepted this manuscript, and `\$0.00` in external funding has been received.
- **AI Assistance Disclosure:** Automated coding agents assisted with software engineering, testing, and drafting under founder direction; all empirical figures, timestamps, and statistical tests are deterministically reproducible from committed manifests and public APIs.
