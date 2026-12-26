# Computable Scientific Evidence Dependency Under Incomplete Provenance: Formal Bounds, Cross-Language Interoperability, and Empirical Audit Across Five Disciplines

> **PREPRINT STATUS: PREPARED DRAFT — NOT SUBMITTED.** Target venues: MetaArXiv preprint followed by *Quantitative Science Studies* (QSS) or *Research Synthesis Methods*. Requires founder author attribution approval and archival DOI activation prior to submission.
> **Software Version:** EstCheck `v0.9.0` (Project ARCHĒ, Apache-2.0, `https://github.com/ultiwrite/estcheck-oss`).

## Abstract

Scientific claims frequently appear corroborated by dozens of publications that in fact draw upon a small number of shared cohorts, benchmark derivatives, or overlapping primary studies. Existing bibliometric indicators conflate publication volume with independent empirical support, while naive graph-collapse heuristics silently misclassify opaque metadata as independent evidence and break under extraction noise. We introduce **EstCheck v0.9.0** and **EDX v0.3.0** (Evidence Dependency Exchange), an open cross-language specification and reference implementation for computable scientific evidence dependency. First, we formalize a guaranteed positive-semidefinite (PSD) Gram-factor Kish structural diversity kernel paired with Manski partial-identification intervals $[L, U]$ that remain valid under Missing-Not-At-Random (MNAR) provenance opacity. Second, we validate `EDX v0.3.0` (RFC 8785 JCS) across three independent implementations (Python, zero-dependency JavaScript/ESM, and Go stdlib) with 286/286 differential conformance and 0/200 fuzz disagreements. Third, we evaluate six comparators on **EDBench v2.0**, a 60-case equal-information benchmark authored in isolation from solver code (`40` held-out cases): under identical raw inputs, EstCheck PSD achieves 95.0% acceptable accuracy (95% Wilson CI `[83.5%, 98.6%]`, MAE `0.437`) versus 30.0% for publication counting and 65.0% for adapted Pieper CCA, while transparently losing to publication counting on a noisy-extraction `conventional_wins` slice (`0.50` vs `0.75`) where uncalibrated graph collapse fails (`0.00`, MAE `3.40`). Fourth, in a preregistered empirical study across 400 unbiased OpenAlex articles spanning five disciplines (Medicine, Psychology, Economics, Machine Learning, Environmental Science), 5 of 7 confirmatory hypotheses are supported and 2 (`H_A2`, `H_C2`) are honestly falsified under the preregistered BH-FDR gate. Across 6,000 MCAR and adversarial MNAR masking trials, Manski partial-identification bounds achieve 100.0% empirical coverage compared to 0.06% within-10% coverage for naive point estimates.

## 1. Introduction & Epistemic Scope

Evidence synthesis requires distinguishing publication volume ($N$), distinct stated foundations ($S$), and structurally independent support ($N_{\text{eff}}$). Crucially, we maintain four strict epistemic boundaries throughout:
1. Structural Kish $N_{\text{eff}}$ [@kish1965] is a graph-level concentration summary, **not** a statistical effective sample size (ESS) for meta-analytic variance estimation unless sampling covariance assumptions are independently verified.
2. Contextual ties (shared funding, institutional affiliation, coauthorship) are **non-sufficient** to establish scientific dependence and are strictly quarantined from primary epistemic coupling.
3. Counterfactual removal of a foundational node quantifies structural fragility, **not** scientific falsity.
4. Cryptographic authenticity (Ed25519 signatures, RFC 6962 Merkle proofs, RFC 3161 timestamps) attests to provenance integrity and existence time, **not** factual truth.

## 2. Methodological Corrections & Mathematical Formulation

An independent adversarial audit of EstCheck `v0.8.0` identified 20 code and inferential defects, permanently recorded in Signed Correction #6 (`site/data/corrections.json`, Ed25519 key `7e1fb175ebc2e4cb`, externally timestamped by Sectigo RFC 3161 TSA). Key methodological hardening in `v0.9.0`:

- **Guaranteed-PSD Gram-Factor Kernel:** Replacing pairwise-max correlation matrices (which can yield negative eigenvalues on asymmetric overlaps), each study $i$ is mapped to a normalized foundation-incidence factor vector $x_i$ with $\|x_i\|_2^2 \le 1$, yielding $R = X X^T + \operatorname{diag}(1 - \|x_i\|_2^2)$. Since $X X^T \succeq 0$ and $1 - \|x_i\|_2^2 \ge 0$, $R$ is strictly positive semidefinite ($\lambda_{\min}(R) \ge 0$ verified numerically on every run), and $N_{\text{eff}} = N^2 / \mathbf{1}^T R \mathbf{1} \in [1, N]$.
- **Manski Partial-Identification Bounds Under Missing Provenance:** Following @manski1990, when $U$ of $N$ studies have unresolved primary origins, we refuse to impute them as independent. Instead we report resolved-only $N_{\text{eff}}$ alongside sharp structural bounds $[L, U]$, where $L$ clusters all unresolved studies onto the modal active foundation (worst-case MNAR, $\delta = 1$) and $U$ assigns each unresolved study a mutually disjoint origin ($\delta = 0$).
- **Monotone Transitive Foundation Removal:** Removing foundation $f$ transitively expands to all descendant foundations in the documented ancestry DAG, ensuring monotone non-increasing remaining support across perturbations (0 monotonicity violations across 5 tested ecosystems).
- **Precision Reporting:** Eliminated 6-decimal rounding that previously printed `q = 0.000000`; all permutation $p$-values report scientific notation and explicit Monte Carlo floor $p \le 1 / (B + 1)$ alongside Benjamini–Hochberg FDR $q$-values [@benjamini1995].

## 3. Cross-Language Interoperability (`EDX v0.3.0`)

`EDX v0.3.0` adopts strict RFC 8785 JSON Canonicalization Scheme [@rfc8785] (zero Unicode NFC mutation, UTF-16 code-unit sorting, ECMA-262 shortest float serialization), raw-JSON duplicate-key rejection, depth-32 and 10 MiB resource ceilings, acyclic `ancestry_edges[]`, ISO `YYYY-MM-DD` `withdrawals[]`, and `missingness_bounds`. Independent validators in Python, Node.js ESM (zero deps), and Go 1.24 (stdlib only) achieve **286/286** 3-way agreement across `conformance/edx-v0.3/`, **26/26** backward compatibility on immutable `conformance/edx-v0.2/`, **0/1,039** float-boundary differences, and **0/200** seeded differential fuzz disagreements.

## 4. Equal-Information Benchmark Evaluation (`EDBench v2.0`)

To eliminate representational asymmetry present in `EDBench v1.0`, two isolated authors without access to EstCheck solver code constructed 60 cases (`20 dev`, `40 eval`) spanning 8 categories and 10 domains. All fair comparators read identical raw evidence packets with strict `as_of_date` notice masking.

| Comparator | Fair Equal-Info? | Exact Acc | Acceptable Acc (95% CI) | Interval Cov | MAE ($N_{\text{eff}}$) | Brier |
|---|---:|---:|---|---:|---:|---:|
| `C1_publication_count` | Yes | 0.200 | 0.300 `[0.181, 0.454]` | 0.550 | 1.475 | 0.372 |
| `C2_citation_pagerank` | Yes | 0.150 | 0.175 `[0.088, 0.320]` | 0.425 | 1.328 | 0.370 |
| `C3_pieper_cca_synthesis` | Yes | 0.475 | 0.650 `[0.495, 0.779]` | 0.600 | 1.052 | 0.102 |
| `C4_naive_graph_noisy_edges_ablation` | Ablation | 0.600 | 0.700 `[0.546, 0.819]` | 0.525 | 1.278 | 0.169 |
| **`C5_equal_input_estcheck_psd`** | **Yes** | **0.875** | **0.950 `[0.835, 0.986]`** | **0.825** | **0.437** | **0.035** |
| `C6_oracle_clean_graph_ablation` | Ablation | 0.775 | 0.850 `[0.709, 0.929]` | 0.800 | 0.712 | 0.067 |

Crucially, on the 4 held-out `conventional_wins` cases featuring noisy extracted edges over clean independent studies, `C1` (`0.75`, MAE `0.175`) outperformed `C5` (`0.50`, MAE `0.175`) and vastly outperformed uncalibrated graph collapse `C4` (`0.00`, MAE `3.403`). As provenance is randomly dropped from `0%` to `60%`, `C5` point accuracy degrades transparently (`0.950 -> 0.385`) while Manski interval coverage remains stable (`0.825 -> 0.840`). No public leaderboard is published until external third-party submissions exist.

## 5. Preregistered Empirical Study Across Five Disciplines (Directions A–D)

Before corpus ingestion, seven confirmatory hypotheses (`H_A1`–`H_D2`) and BH-FDR thresholds ($q < 0.05$, $B = 2{,}000$ permutations) were frozen. We sampled 400 unbiased recent open-access OpenAlex articles [@priem2022openalex] (`80` per discipline: Medicine, Psychology, Economics, Machine Learning, Environmental Science):

- **`H_A1` (SUPPORTED, $p \le 4.998\times 10^{-4}$, $q = 0.0017$):** Primary-origin counts differ sharply across the 6 separated categories ($\chi^2 = 348.0$), led by shared foundational references (`116` papers) vs. explicit cohorts (`0` in abstract-only unbiased samples).
- **`H_A2` (FALSIFIED, $p = 0.0625$, $q = 0.0635$):** Contextual tie conflation shifted $N_{\text{eff}}$ by a median of `8.45%` (below the preregistered `10%` threshold; range `2.27%` in Environmental Science to `20.06%` in Psychology).
- **`H_B1` (SUPPORTED, $p \le 4.998\times 10^{-4}$, $q = 0.0017$):** Top-1 removal produces `21.06%` monotone support loss in Campaign O (`50.45%` top-3) and `16.17%` in Campaign V (`62.67%` top-3) with `0` monotonicity violations across all 5 ecosystems.
- **`H_C1` (SUPPORTED, $p = 0.0055$, $q = 0.0077$):** Strict empirical-origin abstract observability differs significantly across disciplines ($\chi^2 = 14.21$): Psychology `0.0%`, Medicine `3.75%`, Economics `3.75%`, Machine Learning `5.0%`, Environmental Science `12.5%`.
- **`H_C2` (FALSIFIED under confirmatory gate, $p = 0.0635$, $q = 0.0635$):** Although **5/5 disciplines** showed descriptive naive-vs-resolved inflation $\ge 1.5\times$ (Medicine `4.66x`, EnvSci `4.09x`, Economics `3.14x`, Psychology `3.14x`, ML `2.20x`), the cluster-level test over $K=5$ disciplines fell above $q = 0.05$ and is reported strictly as falsified without post-hoc test switching.
- **`H_D1` (SUPPORTED, $p = 0.0015$, $q = 0.0035$) & `H_D2` (SUPPORTED, $p = 0.0020$, $q = 0.0035$):** Across 6,000 MCAR and hub-correlated MNAR masking trials ($m \in \{0.1 \dots 0.6\}$, $N=60$, true $N_{\text{eff}} = 4.852$), Manski intervals achieved **100.0% coverage** versus **0.06%** within-10% coverage for naive point estimates, with strictly monotone bound-width growth (Spearman $\rho = 1.000$).

## 6. Reproducibility, Data Availability & Disclosures

- **Code & Data Availability:** Apache-2.0 source, 286 conformance fixtures, EDBench v2.0 (`benchmarks/edbench-v2/`), and Directions A–D scripts (`estcheck/aletheia/arche/investigations.py`) are archived at `https://github.com/ultiwrite/estcheck-oss` (`v0.9.0`) and `https://estcheck.com/arche`.
- **Signed Corrections & Temporal Anchoring:** Correction #6 and empirical receipts are signed in `site/data/arche-ledger-export.json` and externally stamped by Sectigo RFC 3161 TSA (`site/data/arche-ledger-export.tsr`).
- **Limitations:** OpenAlex abstract metadata exhibits substantial provenance opacity (`46%–76%` unresolved primary origins); EDBench v2.0 cases, though authored in isolation from solver code, were not authored by external third-party labs (`external_third_party_replication: false`).
- **AI Assistance, Funding & COI:** Automated coding agents assisted with implementation, testing, and drafting under human directives; external funding received to date is `\$0.00`; EstCheck is developed independently of private commercial entities.

## References

See `paper/paper.bib` for full BibTeX entries.
