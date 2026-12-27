# Matched-Control Attenuation and Automated `<table-wrap>` Limits Across 1,169 Open-Access Meta-Analyses

**Author / Maintainer:** DWS Offshore Fund — EstCheck Open Scientific Infrastructure  
**Software Release:** EstCheck `v0.12.0` (Project ALETHEIA II) · Apache-2.0  
**Preregistration Commitment:** Sectigo RFC 3161 TSA `2026-12-26T23:07:31Z` (SHA-256 `51a1bff380233f04815b8c4368f51c87392969520a6caa905c017a619e0a0607`, strictly pre-acquisition)  
**Status:** `PREPARED_NOT_SUBMITTED`  
**AI-Use Disclosure:** This draft manuscript, accompanying analysis software, and internal verification scripts were developed with AI coding and research assistance under founder-specified governance directives. No human external peer review or third-party human reproduction has yet occurred (`INDEPENDENTLY_REPRODUCED = 0`, `EXTERNALLY_ADOPTED = 0`, `PEER_REVIEWED = 0`).

---

## Abstract

Prior citation-graph audits established that retracted primary studies remain linked to downstream literature through intermediary systematic reviews (`G0 → G1 → G2`), yet indirect citation omission alone fails to distinguish genuine consequential dependence from ordinary scholarly citation behavior. Under a pre-acquisition Sectigo RFC 3161 timestamped protocol (`H_B1–H_B10`, BH-FDR `α = 0.05`, `B = 2,000`), we (1) audit our prior `v0.11.0` indirect-omission claim against matched nonretracted primary-study controls, (2) ingest `68,490` deduplicated Crossref Retraction Watch notices (`63,426` retractions, `3,409` expressions of concern), `600` high-impact OpenAlex seeds, `1,160` `G1` reviews/meta-analyses (`101/144` dated pre-notice; `1,016` undated excluded), `15,228` live NCBI `G2` citation edges, `265,770` broader verified reference edges, and `51` exact same-`G1` matched control clusters, and (3) apply an adversarially hardened JATS `<table-wrap>` parser across `1,169` real top-level NCBI PMC OA XML articles to reconstruct **`85` explicit-scale, uniform-mode quantitative meta-analyses** (`64` `ratio_ci`, `20` `diff_ci`, `1` `2x2`; `6` exact pool matches within `0.05`, `6` close approximations within `0.20`). **One hypothesis is supported (`H_B9`), five are falsified (`H_B1`, `H_B4`, `H_B6`, `H_B8`, `H_B10`), and four are inconclusive (`H_B2`, `H_B3`, `H_B5`, `H_B7`).** Most notably: (i) **`99.55%` of `v0.11.0`'s naive `98.67%` indirect-omission signal disappears** after introducing matched controls and notice chronology (`H_B9`, 95% CI `[98.79%, 100.0%]`, `q = 0.004998`; strictly post-notice `K = 13`: `96.15%` attenuation; retracted cluster-mean `97.85%` vs matched control `96.36%`, `p = 0.2544`, `H_B4` falsified); and (ii) **removing heuristic `mean ± SD`, unanchored `2x2`, and Table 1 parser fallbacks eliminated all `21` pre-audit "retracted row" hits (`21 → 0`),** demonstrating that automated JATS `<table-wrap>` parsing alone cannot reliably detect retracted primary inputs without forest-plot image extraction and manual curation.

---

## 1. Self-Correction of `v0.11.0` (`Correction #9`)

An independent 6-axis audit of EstCheck `v0.11.0` (`site/data/anagnorisis_indirect_chains.json`) established four material qualifications, recorded permanently as **Signed Correction #9**:

1. **Matched nonretracted controls:** In the exact same `10` `G1` reviews, downstream `G2` papers omitted **nonretracted** matched primary studies `145/150` (`96.67%`) vs retracted primaries `148/150` (`98.67%`) — risk difference **`+2.00 pp`**, two-sided Fisher exact **`p = 0.4476`**. Omitting `G0` from `G2`'s bibliography is standard citation compression, not unique concealment of retracted studies.
2. **Pre-notice chronology:** `6/10` `G1` reviews in `v0.11.0` were published *before* `G0`'s retraction notice. Only `4/10` (`1` within `0–12m`, `3` beyond `12m`) were post-notice.
3. **Clustering:** Seed-level clustering yields `ICC = 0.0714`, `DEFF = 2.0`, reducing `H_A4` effective sample size from `150` to `75.0`.
4. **Table-wrap misclassification:** `chain_01 (PMC8380115)` actually included the retracted Surgisphere NEJM paper (`n = 89,105`) inside a descriptive Table 1 `<table-wrap>` mislabeled as `passing_background` in `v0.11.0`, motivating our table-aware 12-level claim-lineage classifier.

---

## 2. Methods, Adversarial Parser Audit & Preregistered Protocol

- **Acquisition & Quota Adaptation:** Crossref Retraction Watch CSV (`68,490` deduplicated notices, cutoff `<= 2026-12-25`) and `600` high-impact OpenAlex seeds were persisted first. OpenAlex returned HTTP 429 shared-IP daily budget exhaustion (`$0.0005 remaining`); `G1` reviews (`1,160`), `G2` edges (`15,228`), and `51` exact matched control clusters were harvested live via zero-key NCBI E-utilities, supplemented by verified OpenAlex S3 cache edges (`265,770` broader reference edges).
- **Adversarial Parser Hardening (Pre-Signing):** Two independent read-only reviews caught critical false positives in an earlier heuristic parser (`517` tables, `21` apparent retracted-row hits). Removing flattened `mean ± SD` regex matching (which mistook `[17]` citations and drug doses for `n1`/`n2`), anchoring `2x2` matching to dedicated cells (`(?<![.\d±])e/n(?![.\d])`), excluding Table 1/baseline/demographic/subgroup captions, requiring explicit non-null scale with uppercase-only `OR`/`HR`/`RR`/`SMD`/`MD` matching, separating `<thead>`/`<tbody>`, and enforcing uniform `(scale, input_mode)` dropped the pool to **`85` clean verified reconstructions and `0` retracted `<table-wrap>` rows** before signing Ledger #9.
- **Counterfactual Meta-Analysis Engine:** Supports binary 2×2 (`log_or`, `log_rr`, `rd`, exact Mantel-Haenszel guarded to binary scales), continuous (`md`, Hedges' `g`), and generic effect/CI rows across `FE`, `DL`, `REML` (exact analytic score gradient; residual `0.0`), `PM` (`Q(tau^2) - (k-1)` residual `4.44e-15`), `HKSJ`, `GLS-RE`, and `NN-GLS-RE`, plus `LOO`/`LOCO`, Cook's distance, DFBETAS, and 95% Prediction Intervals. Under correlated study clusters (`rho = 0.70`, `n_reps = 600`), empirical 95% CI coverage was `FE = 74.67%`, `DL/REML = 81.83%`, `HKSJ = 86.67%`, and **`GLS-RE/NN-GLS-RE = 95.00%`**.
- **Minimum Evidence Removal Set (`MERS`):** Exact branch-and-bound / leverage-ordered BFS (`k <= 22`) and greedy certified upper bounds (`lower_bound = null` when non-exhaustive) for study-level and cluster-level fragility numbers `F_alpha`. Under within-cluster same-sign monotonicity, `F_cluster <= F_study` (witness `F_cluster = 1 < F_study = 2`); cancelling clusters can reverse this inequality.

---

## 3. Confirmatory Results (`H_B1–H_B10`, BH-FDR `α = 0.05`)

| ID | Summary Finding | raw `p` | BH `q` | Verdict |
|---|---|---|---|---|
| `H_B1` | Strictly post-notice `0/6` (`0.00%`) RW-citing clean reconstructions pool `>=1` retracted row in `<table-wrap>` (all-timing `0/6`) | `1.000000` | `1.000000` | **FALSIFIED** |
| `H_B2` | `0/0` retraction-affected syntheses shift `>=10%` rel or `>=0.10` log/SMD under REML (`0` verified retracted rows in structured tables) | `1.000000` | `1.000000` | **INCONCLUSIVE** |
| `H_B3` | `0/0`: `sig_flip = 0`, `dir_flip = 0`, `|ΔI²| >= 15 pp = 0` | `1.000000` | `1.000000` | **INCONCLUSIVE** |
| `H_B4` | `K = 51` G1 pairs (`23` unique seeds, `707` G2 pairs; `13` post-notice, `38` pre-notice): cluster-mean retracted omit `97.85%` vs control `96.36%` (`+1.49 pp`); pooled `690/707` vs `687/707` | `0.254373` | `0.847909` | **FALSIFIED** |
| `H_B5` | Full-text aware `0/1` (`0.0%`) vs unaware `0/5` (`0.0%`) pool retracted row (underpowered / zero events) | `1.000000` | `1.000000` | **INCONCLUSIVE** |
| `H_B6` | `85` clean MAs: median `N/S = 1.000x`, `8/85` repeat cluster, `4/85` expand CI `>= +10%` (Wilcoxon `p = 0.00586`); mean `N/S = 1.328x` | `1.000000` | `1.000000` | **FALSIFIED** |
| `H_B7` | 5-fold CV (`85` MAs, `29` LOO-fragile): preregistered `X_dep` AUROC `0.4637` vs Baseline `0.3248` (`+0.1389`); non-preregistered `+|z|` sensitivity `0.7278` | `0.021989` | `0.109945` | **INCONCLUSIVE** |
| `H_B8` | Cost-AUC: Adaptive `0.6067` vs Cheapest `0.6258` vs Largest-k `0.3732` vs Random `0.5001`; `Δ` vs best simple `-0.0191` | `0.878061` | `1.000000` | **FALSIFIED** |
| `H_B9` | Naive `98.67%` → adjusted post-notice excess over control `0.45%` (**`99.55%` attenuation**, 95% CI `[98.79%, 100.0%]`; `K = 13` post-notice `96.15%`) | `4.998e-04` | `0.004998` | **SUPPORTED** |
| `H_B10` | `4/85` (`4.71%`) clean syntheses harbor repeated-cohort clustering inflating CIs `>= 10%` (with `0` undisclosed retracted table rows) | `0.975488` | `1.000000` | **FALSIFIED** |

---

## 4. Limitations & Honest Boundaries

1. **Automated `<table-wrap>` extraction limits:** Even among `6` clean reconstructions whose reference lists cite Retraction Watch articles (`PMC7397416`, `PMC12254980`, `PMC8308478`, `PMC5962059`, `PMC11861228`, `PMC9370368`), `0/85` structured `<table-wrap>` tables carried a verified retracted effect row. Most biomedical meta-analyses embed study-level 2×2 counts and effect sizes inside **raster forest-plot images** or supplementary files, making multimodal figure extraction and human curation essential before claiming empirical prevalence.
2. **Multi-endpoint & subgroup table nuances:** Caption exclusion does not guarantee every parsed row is a distinct primary study — e.g., `PMC10043095` (`k = 16`, `S = 1`) tabulates 16 adverse-event outcomes from a single trial, and `PMC11465923` (`k = 12`) tabulates subgroup strata (`Asia`, `Non-Asia`, `< 65`).
3. **Zero external validation to date:** All results are `INTERNALLY_REPRODUCED` only. Independent verification is invited via `python3 -I reproduce/aletheia_ii_tiers/tier3_zero_import_meta_reference.py` and <https://estcheck.com/reconstruct>.
