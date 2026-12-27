# From Apparent Replication to Verifiable Independence: Strict Table Classification, Study-Identity Resolution, Cluster-Robust Inference, and Signed Self-Correction in Automated Meta-Analysis

**Status:** `PREPARED_NOT_SUBMITTED`  
**Project:** EstCheck v0.14.0 — Project ANANKE (`ESTCHECK-ANANKE-I`)  
**Author / Rights Holder:** DWS Offshore Fund (`Apache-2.0`)  
**Repository:** `https://github.com/ultiwrite/estcheck-oss`  
**Public Observatory:** `https://estcheck.com/ananke` (interactive reconstructor: `https://estcheck.com/reconstruct`)  
**Date:** 2026-12-27  
**Independent External Third-Party Reproductions:** `0` (software cross-checks are NOT external human replications)

---

## Abstract

Automated meta-analysis and research-integrity pipelines promise to detect statistical fragility, overlapping evidence, and retracted primary studies at scale. Yet automated extraction pipelines routinely fail silently by conflating outcome summaries, sensitivity rows, baseline demographics, and multi-adverse-event tables with independent primary-study tables—and by collapsing distinct studies that share naive first-word prefixes. Here we report **Project ANANKE (EstCheck v0.14.0)**, combining: (1) a self-audit of our own prior release (`v0.13.0`, Project EPISTASIS) issued as **Permanent Signed Correction #10**, (2) a strict 6-class primary-study-table classifier and 6-class structured study-identity resolver (`0/40 = 0.0%` hard-negative false-merge rate, `20/20 = 100.0%` recall), (3) 3-level REML and Pustejovsky–Tipton `CR2-RVE` cluster-robust variance estimation verified against `statsmodels 0.15.0` and published R `metafor::rma` (`dat.bcg`) (`11/11` checks), and (4) a **pre-acquisition Sectigo RFC 3161 timestamped** (`Dec 27 02:31:09 2026 GMT`) 4-channel empirical evaluation (`H_AK1–H_AK12`, BH-FDR `α = 0.05`, `\$0.00` external spend).

Our self-audit found that out of `131` syntheses (`54` PMCIDs) analyzed in `v0.13.0`, only **`15`** (`10` unique PMCIDs) were genuine primary-study tables; naive prefix clustering inflated mean `N/S` from **`1.0957`** to **`2.7890`** and inflated apparent repeated-cluster frequency on a matched denominator from **`3/131` (`2.3%`)** to **`83/131` (`63.4%`)** (`H_AK1` **`SUPPORTED`**: `-61.1 pp`, cluster-bootstrap 95% CI `[46.6, 73.4]` pp, `p = 0.002999`, `q = 0.010995`; descriptive conditional genuine-only rate `3/15 = 20.0%`, `-43.4 pp`). Following an isolated read-only adversarial review (`20` findings: `4` CRITICAL, `5` HIGH, `6` MEDIUM, `5` LOW), we restored **all 13 preregistered null scenarios** (no post-hoc exclusion of `S10–S12`) and added `REML` in `H_AK10`, flipping `H_AK10` from `SUPPORTED` → **`INCONCLUSIVE`** (`CR2-RVE` median FPR `0.0550`, worst `0.2350` vs `REML` worst `0.3750`, `DL` worst `0.3800`, `FE` worst `0.7150`; Pratt–Wilcoxon IUT `p_vs_0.08 = 0.276123`, `q = 0.433908`). Across `H_AK1–H_AK12`, **`1` is `SUPPORTED` (`H_AK1`), `0` are `FALSIFIED`, `10` are honestly `INCONCLUSIVE`, and `H_AK12` locks `28` unique 2024–2026 syntheses (`14` `fragile_target` + `14` `matched_robust_control`, zero `logit_prop`) under Sectigo RFC 3161 TSA (`Dec 27 03:21:00 2026 GMT`)** pending 2027–2029 outcomes. Two verified real-world retraction-enriched cases illustrate polar outcomes: `PMC3354728:tab4` suffers **complete evidence collapse** (`4/4` Yoshihiro Sato studies retracted, `orig_theta = -1.122478 → 0` remaining, all pre-notice), whereas `PMC10754263:T7:hdr_fb` (`k = 60`, `51` clusters) is **robust** to removing a single pre-notice retracted row (`Metformin-TOGETHER35`, `log_or`: `-0.441665 → -0.451574`, `|Δ| = 0.009909`).

---

## 1. Introduction & Epistemic Commitment

A core failure mode in automated metascience is confusing **syntactic extraction volume** with **genuine primary-study evidence**. When a parser reads JATS XML tables containing rows such as `SDNN`, `RMSSD`, `Excluding extreme outlier`, or `1 or more medical high risk`, or when a clustering heuristic merges rows by first-word prefix (`auth:aripirala`, `auth:durmus`, `auth:roy`, etc.), downstream statistical tests report artificially high redundancy and dramatic variance inflation that vanish upon inspection.

EstCheck follows a strict epistemic contract:
- Historical releases (`v0.4.0–v0.13.0`), signed ledgers, and prior Corrections `#1–#9` remain immutable.
- Methodological errors discovered in prior releases—and in our own pre-release adversarial audits—are recorded publicly through **Permanent Signed Corrections** and explicit verdict flips rather than silently overwritten.
- Retraction-enriched cohorts are **never** used to estimate general-literature retraction prevalence.
- Software baseline parity (`statsmodels`, published `metafor` values) is strictly distinguished from independent third-party human reproduction (`EXTERNALLY_REPRODUCED = 0`).
- Zero p-value truncation to `0.0`: permutation tests use exact Phipson–Smyth `(k + 1) / (B + 1)` bounds, and small exact p-values are reported in scientific notation.

---

## 2. Independent Self-Audit of Project EPISTASIS (`v0.13.0`) — Correction #10

Applying our strict 6-class table classifier (`estcheck/aletheia/ananke/study_table_classifier.py`) and structured identity resolver (`study_identity.py`) to all `131` fresh syntheses (`54` unique PMCIDs) from `v0.13.0` (`epistasis_syntheses.json`) yielded:

| Metric | `v0.13.0` Reported | `v0.14.0` Strict Audit | Change / Note |
|---|---:|---:|---|
| Total syntheses audited | 131 (`54` PMCIDs) | 15 genuine (`10` PMCIDs) | `90` outcome/risk-factor, `14` numeric/alignment, `9` sensitivity/model, `3` subgroup |
| Repeated-cluster rate | `83/131` (`63.4%`) | `3/131` (`2.3%`) unconditional / `3/15` (`20.0%`) conditional | **`-61.1 pp` unconditional** (cluster-bootstrap 95% CI `[46.6, 73.4]` pp, `54` PMCIDs); `-43.4 pp` conditional |
| `H_E7` mean `N/S` | `2.7890` | `1.0957` | Below `1.15` threshold |
| `H_E3` CI expansion ≥10% | `54/83` (`65.06%`) | `1/3` | Also relied on fixed `ρ = 0.60` sensitivity rather than empirical dependence |
| `H_E6` top-1 weight vs LOO flip | Spearman `0.2227` (`q = 0.0137`) | `0.0908` (`p = 0.7476`) | Underpowered on genuine tables alone |
| `H_E9` 4-estimator invariance | `99/131` (`75.6%`) | `14/15` (`93.3%`) | Prior test treated multiple tables per PMCID as independent |

Top naive colliding prefixes (actual dynamically extracted values from `ananke_research.json`) were `auth:aripirala` (`12` tables), `auth:durmus` (`12`), `auth:roy` (`12`), `auth:saltzman` (`12`), `auth:satyarth` (`12`), and `auth:yadav` (`12`), alongside `auth:alamoudi`, `auth:ansari`, `auth:ebrahimi`, `auth:fadhil`, `auth:fernandes`, and `auth:niranjani`. These findings are permanently recorded as **Correction #10** (`corr_v014_ananke_epistasis_table_clustering_audit`) in `site/data/corrections.json` and signed in **Ledger #11** (`key_id: d28b1479cadb25a0`, Sectigo RFC 3161 TSA `Dec 27 03:21:03 2026 GMT`).

---

## 3. Methods

### 3.1 Preregistration & Temporal Separation
The protocol `site/data/ananke_preregistration.json` (`SHA-256 ea28cce1ecad41153f9b0b568804f9bbc1ffe96eae66ee5ed15e54d248f7019d`, zero local workstation paths) was timestamped via live **Sectigo RFC 3161 TSA** at **`Dec 27 02:31:09 2026 GMT`** (`openssl ts -verify` = `Verification: OK`) strictly before post-TSA acquisition began at `02:32:04Z`.

### 3.2 Extraction Hygiene & Four-Channel Acquisition (`\$0.00` Spend)
We applied a uniform multi-scale JATS XML extractor plus a header-guided fallback across **all four channels** (eliminating channel-specific parser bias):
- Case-sensitive matching for short uppercase abbreviations (`OR`, `aOR`, `HR`, `aHR`, `RR`, `aRR`, `SMD`, `WMD`, `MD`, `RD`) so lowercase English words (e.g., `"1 or more medical high risk"`) never trigger `log_or`.
- Case-insensitive matching for full effect-measure phrases (`odds ratio`, `hazard ratio`, `risk ratio`, `relative risk`, `standardized mean difference`, `mean difference`, `risk difference`).
- Support for combined `est (lo, hi)` (including `/` delimiters), adjacent 2-column `(est, [lo, hi])`, and 3-column `(est, ci_lo, ci_hi)` layouts without scanning unrelated columns or fabricating rounded-zero log CIs (e.g., `0.01 (0.00, 0.02)` is skipped).
- Explicit rejection of baseline/demographic/recruitment captions, pooled subgroup cells (`"Cohort studies (5)"`), multi-`et al.` lists, non-study name prefixes (`"COVID-19 (2020-2022)"`), bare determinant phrases carrying review DOIs, and extreme `md`/`smd` outliers (`max(vi) > 100.0` or `max(|yi|) > 25.0`).
- Deterministic DuckDB `rw_notices` deduplication preferring `"retracted"` > `"expression_of_concern"` > `"corrected"` (recognizing `"updated to retraction"` / notice upgrades) and strict DOI/PMID/exact-label linking (no naive surname-only matching).
- Full `<xref ref-type="bibr">` → `refs_map` DOI/PMID lookup and bare-citation label enrichment (e.g., `[16]` → `Sato 1998 [16]`).
- Distinct-study floor: tables whose labels lack author-year/trial-ID patterns must contain at least `3` distinct resolved DOIs/PMIDs, rejecting multi-adverse-event tables that repeat `1–2` trial citations.

### 3.3 Statistical & Structural Inference
- **Study Identity (`study_identity.py`):** 6-class resolution using exact DOI, PMID, trial registry IDs (`NCT`, `ISRCTN`, `ACTRN`, `ChiCTR`, `EUCTR`, `UMIN`, `DRKS`), strict word-bounded cohort regexes (case-sensitive acronyms + case-insensitive full phrases), publication suffix overrides (`2020a` vs `2020b`), and sample-size discrepancies.
- **Dependence Estimation (`empirical_dependence.py`):** Olkin–Gleser shared-control correlation, 3-level REML (reporting non-identifiability when all clusters are singletons and explicitly noting that `ICC = σ_b²/(σ_b²+σ_w²)` is *not* sampling-error correlation `ρ`), and Pustejovsky–Tipton `CR2-RVE` with Bell–McCaffrey Satterthwaite degrees of freedom.
- **Multi-Granularity Certified `MERS` (`mers_v2.py`):** evaluates `publication`, `study_cluster`, and `cost_weighted` granularities alongside threshold-distance fragility `|Z_margin|`.
- **External Baseline Checks (`external_baselines.py`):** live `statsmodels 0.15.0`, published R `metafor::rma` (`dat.bcg`: `REML θ = -0.714532`, `SE = 0.179782`, `τ² = 0.313243`; Cochran `I² = 92.1173%` vs `metafor` `τ²/(τ²+ṽ) = 92.22%` explicitly noted), and exact Bell–McCaffrey CR2 analytical identity (`df = 5.0`).
- **Multiplicity Control:** Benjamini–Hochberg FDR (`α = 0.05`) across `H_AK1–H_AK11` (`B = 2,000`, seed `20261228`, Phipson–Smyth p-value floor); `H_AK12` is prospectively locked.

---

## 4. Empirical Results

### 4.1 Four-Channel Acquisition & Classification Funnels

| Channel | XMLs Parsed | Genuine Primary-Study Syntheses | Non-Study Tables Rejected (key classes) |
|---|---:|---:|---|
| **A: `natural_fresh`** (disjoint from `51,388` candidates; `178` supps) | 420 | **14** (`12` unique PMCIDs) | `137` outcome/risk-factor, `14` numeric/alignment, `6` subgroup, `3` sensitivity |
| **B: `retraction_enriched`** (non-prevalence; `96` RW `<xref>` hits / `49` PMCIDs) | 1,376 | **69** (`72` classified genuine; `2` flagged, `5` Retraction rows, `0` EoC) | `264` outcome/risk-factor, `25` numeric/alignment, `19` subgroup, `4` sensitivity |
| **C: `natural_experiments`** (updated/corrigendum/reanalysis) | 90 | **1** (`0` aligned pairs) | Standalone only |
| **Historical `ALETHEIA II` reanalysis** (disjoint from Ch B) | 829 | **31** | `422` outcome/risk-factor, `45` numeric/alignment, `13` subgroup, `8` sensitivity |

### 4.2 Confirmatory Hypothesis Scorecard (`H_AK1–H_AK12`)

| ID | Cohort | `n` | Estimate | raw `p` | BH `q` | Verdict | Key Empirical Summary |
|---|---|---:|---:|---:|---:|---|---|
| **`H_AK1`** | `epistasis_audit` | **131** | **`+0.6107`** | **`0.002999`** | **`0.010995`** | **`SUPPORTED`** | Matched-denominator (`131` vs `131`, `54` PMCIDs): naive `63.4%` (`83/131`) vs strict genuine `2.3%` (`3/131`); `-61.1 pp` (cluster-boot 95% CI `[46.6, 73.4]` pp). Descriptive conditional: `20.0%` (`3/15`, `-43.4 pp`). |
| `H_AK2` | `natural_fresh` | 14 | `0.21429` | `0.158360` | `0.290327` | `INCONCLUSIVE` | `3/14` (`21.4%`) verified/probable repeated clusters (`min_n = 25` unmet). |
| `H_AK3` | `natural_fresh` | 3 | `1.00000` | `0.001000` | `0.005500` | `INCONCLUSIVE` | `3/3` (`100.0%`) CR2-RVE CI expansion ≥10% vs naive REML (`min_n = 10` unmet). |
| `H_AK4` | `natural_fresh` | 3 | `0.60000` | `1.000000` | `1.000000` | `INCONCLUSIVE` | Strictly `natural_fresh` identifiable 3L-REML `n = 3` (`min_n = 10` unmet; exploratory `hist_n = 7`). Explicit caveat: ICC ≠ sampling-error `ρ`. |
| `H_AK5` | `natural_fresh` | 14 | `+0.52083` | `0.001000` | `0.005500` | `INCONCLUSIVE` | `AUROC(-|Z_margin|) = 1.0000` vs `AUROC(top1_weight) = 0.4792` (`b_valid = 1,999`, `12` PMCIDs; `min_n = 30` unmet). Note: `|Z_margin|` is mechanically coupled to LOO crossing. |
| `H_AK6` | `natural_fresh` | 14 | `0.64286` | `0.046740` | `0.128536` | `INCONCLUSIVE` | `9/14` (`64.3%`) 4-estimator invariant; `5/14` (`35.7%`) estimator-sensitive (`min_n = 30` unmet). |
| `H_AK7` | `retraction_enriched` | 2 | `+0.50000` | `1.000000` | `1.000000` | `INCONCLUSIVE` | Material shift `1/2` vs matched control `0/2` (`min_n = 10` unmet; **enriched, non-prevalence**). |
| `H_AK8` | `retraction_enriched` | 0 | `0.00000` | `1.000000` | `1.000000` | `INCONCLUSIVE` | `0/0` post-notice flagged rows (all `5` flagged rows were `pre_notice` Retractions, `0` EoC). |
| `H_AK9` | `natural_experiments` | 0 | `0.00000` | `1.000000` | `1.000000` | `INCONCLUSIVE` | `0` aligned original-vs-updated table pairs (`min_n = 8` unmet). |
| `H_AK10` | `adversarial_v2` | 13 null | `0.05500` | `0.276123` | `0.433908` | `INCONCLUSIVE` | All `13` preregistered null scenarios (no exclusions; incl. `REML`): `CR2-RVE` median FPR `0.0550`, worst `0.2350` vs `REML` worst `0.3750`, `DL` worst `0.3800`, `HKSJ` worst `0.3650`, `FE` worst `0.7150` (Pratt–Wilcoxon IUT `p_vs_0.08 = 0.276123`, `p_vs_REML = 2.441e-04`, `p_vs_DL = 2.441e-04`, `p_vs_FE = 1.221e-04`). Note: `adversarial_v2_summary.h_ak10_passed = true` reflects the point-estimate check only; the confirmatory IUT verdict is `INCONCLUSIVE`. |
| `H_AK11` | `identity_bench` | 40 | `0.00000` | `0.128512` | `0.282727` | `INCONCLUSIVE` | `0/40` (`0.0%`) hard-negative FMR, `20/20` (`100.0%`) recall; `n = 40` underpowered to reject `H0: FMR >= 0.05` (`0.95^40 = 0.128512`). |
| `H_AK12` | `prospective_tsa` | 28 | — | — | — | `PROSPECTIVE_LOCKED` | `28` unique 2024–2026 PMCIDs (`14` `fragile_target` + `14` `matched_robust_control`, zero `logit_prop`) frozen at `Dec 27 03:21:00 2026 GMT` (`SHA-256 ba7a585575245374...`) for 2027–2029 outcomes. |

### 4.3 Representative Verified Real-World Cases (from `27` in `site/data/ananke_case_studies.json`)
1. **Complete Evidence Collapse (`ananke_case_01`, `PMC3354728:tab4`, `smd`, `k = 4`):** All four pooled primary studies (`Sato 1998 [16]`, `Sato 2004 [17]`, `Sato 2005 [18]`, `Sato 2005 [19]`) carry subsequent Retraction Watch **Retraction** notices (`2017-11-14`, `2019-02-19`, `2019-05-16`, `2023-12-02`; all `pre_notice` relative to the 2012 review). Removing them leaves **`0` unflagged studies** (`orig_theta = -1.122478 → complete_evidence_collapse: true`).
2. **Robust Large Synthesis (`ananke_case_02`, `PMC10754263:T7:hdr_fb`, `log_or`, `k = 60`, `51` clusters, `N/S = 1.1765`):** Removing the single pre-notice **retracted** row (`Metformin-TOGETHER35`, `10.1016/j.lana.2021.100142`, upgraded `2025-10-21`) shifts pooled `log_or` from `-0.441665` to `-0.451574` (`|Δ| = 0.009909`, matched control `|Δ| = 0.02142`, no statistical flip).
3. **Overlapping/Multi-Row Clusters:** `PMC7354662:tab4:hdr_fb` (`N/S = 2.20`), `PMC7354662:tab5:hdr_fb` (`N/S = 2.00`), `PMC11412511:pntd.0012462.t001` (`N/S = 1.86`), `PMC4924060:ijerph-13-00603-t002:hdr_fb` (`N/S = 1.80`), `PMC13806072:medsci-14-00783-t003:hdr_fb` (`N/S = 1.75`).
4. **Estimator-Sensitive / Single-Point-of-Failure Cases:** `PMC10775721:T0002`, `PMC9716295:T3:hdr_fb`, `PMC9716295:T5:hdr_fb`, `PMC5730000:T2:hdr_fb`, `PMC9714643:ivac045-T2`, `PMC13411088:healthcare-14-02108-t004`, `PMC13822027:Tab2:hdr_fb`, `PMC7924601:jcm-10-00879-t002:disease_free_survival_re`.

### 4.4 Internal Arithmetic Consistency Check (`arithmetic_consistency.v2`)
Pure-Python fixed-effects recomputation matched `fits["FE"]["theta"]` within `1e-3` on **`49/50` (`98.0%`)** sampled syntheses (`830/830` finite scale-locked rows; max `|Δθ_FE| = 0.001704`). This is explicitly an internal arithmetic/schema check — **not** dual XML re-extraction or third-party human review.

---

## 5. Adversarial Self-Audit Remediation (`24_ADVERSARIAL_SUBAGENT_REVIEW.md`)

An isolated read-only subagent review identified `20` findings (`4` CRITICAL, `5` HIGH, `6` MEDIUM, `5` LOW) prior to merge. All were resolved before finalizing `ananke_research.json` and Ledger #11:

| ID(s) | Severity | Defect Identified | Remediation & Post-Fix Verification |
|---|---|---|---|
| **C1, H3** | CRITICAL/HIGH | `H_AK10` excluded `S10–S12` post-hoc; `adversarial_v2.py` omitted `REML` and used `1.96` alt coverage | Restored all `13` null scenarios, added `REML`, used `t.ppf(0.975, df)`, Pratt–Wilcoxon IUT; `H_AK10` flipped **`SUPPORTED` → `INCONCLUSIVE`** (`p_vs_0.08 = 0.276123`). |
| **C2, M5** | CRITICAL/MED | Unconditional DOI credit leaked pooled subgroups (`PMC7753617`), determinants (`PMC12060765`), multi-study cells (`PMC8037098`), and `"COVID-19 (2020-2022)"` | Required study syntax before DOI/PMID credit, blocked pooled subgroup & multi-`et al.` rows & non-study prefixes; all three PMCIDs eliminated from cases and `H_AK12`. |
| **C3** | CRITICAL | `H_AK4` pooled `hist` silently and compared 3L-REML ICC to sampling-error `ρ = 0.60` | Restricted `H_AK4` strictly to `natural_fresh` (`n = 3`, `INCONCLUSIVE`) with explicit ICC ≠ `ρ` disclosure. |
| **C4, L4, L5** | CRITICAL/LOW | Substring cohort check matched `'White'`/`'Whittaker'`→`'whi'` and `'Zaric'`→`'aric'` | Switched to strict case-sensitive word-bounded acronyms + word-bounded phrases; FMR improved **`1/40` (`2.5%`) → `0/40` (`0.0%`)**, `20/20` recall. |
| **H1, M2, L1** | HIGH/MED/LOW | Mixed `H_AK1` denominators (`131` vs `15`), `H_AK5` `z_margin_abs == 0.0` truthiness & `B` denominator | Matched `131`-vs-`131` PMCID-clustered bootstrap (`H_AK1` **`SUPPORTED`**, `-61.1 pp`), `is not None` check + `b_valid = 1,999` in `H_AK5`. |
| **H2** | HIGH | `extraction_accuracy_audit` computed unused `w_sum`/`wy_sum` | Replaced with real pure-Python FE recomputation (`arithmetic_consistency.v2`, `49/50` within `1e-3`, `max_diff = 0.001704`). |
| **H4, L5** | HIGH/LOW | `EDBench v6.0` leaked `caption`/`note`, overstated split claims, skipped missing hard negatives | Stripped leaks, added `White 2021` hard neg, relabeled `edbench-v6.0-fixtures`, incremented `hn_total` before `if pr is None` (`6/6` tracked). |
| **H5** | HIGH | `H_AK12` repeated PMCIDs, lacked controls, included `logit_prop` (`p=0.50`) | Unique PMCIDs only, excluded `logit_prop`, paired `14` `fragile_target` + `14` `matched_robust_control` (`28` total, TSA `Dec 27 03:21:00 2026 GMT`). |
| **M1, M3, M4, M6** | MEDIUM | Hardcoded C10 prefixes, EoC overwrite, naive `r_first==h_first` RW link, extreme BMI MD (`PMC10359013`), `/home/antigravity` paths | Dynamic C10 prefixes (`auth:aripirala`, ...), deterministic upgrade-aware RW dedup (`5` Retraction, `0` EoC), strict RW link, `md`/`smd` variance guard, env-var paths (`ZERO_HOME_ANTIGRAVITY_LEAKS`). |

---

## 6. Limitations

1. **Statistical Power After Strict Filtering:** Eliminating non-study tables reduced `natural_fresh` from hundreds of raw tables to `14` genuine primary-study tables (`12` PMCIDs), causing `H_AK2–H_AK6` to fail strict `min_n` thresholds despite directional signals. Larger open-access crawls (and forest-plot figure extraction) are required for well-powered confirmatory inference.
2. **Enriched Retraction Sample:** Only `2` retraction-enriched syntheses (`5` Retraction rows, all `pre_notice`) survived strict quantitative extraction across `1,376` XMLs; `H_AK7` and `H_AK8` remain `INCONCLUSIVE`.
3. **Zero Aligned Natural-Experiment Pairs:** Automated extraction recovered `1` standalone updated synthesis from `90` corrigendum/update XMLs, with `0` aligned original-vs-updated table pairs (`H_AK9` `INCONCLUSIVE`).
4. **Internal Authorship & Zero External Replication:** `edbench-v6.0-fixtures` (`30` cases, zero-import stdlib scorer) and `external_baselines` (`11/11`) are internally executed checks. External third-party human reproductions remain **`0`**.
5. **No Causal Attribution or Misconduct Judgment:** Retraction Watch notices and dependency clusters indicate structural relationships warranting human review, never automated determinations of intent or misconduct.

---

## 7. Reproducibility, Artifacts & AI-Use Disclosure

- **Exact Reproduction Command:** `python3 -I reproduce/ananke_tiers/run_ananke_reproduction.py`
- **Zero-Import Benchmark Scorer:** `python3 -I benchmarks/edbench-v6/score_submission.py benchmarks/edbench-v6/gold.json benchmarks/edbench-v6/sample_submission.json`
- **R Interoperability Bridge:** `examples/r_interop_metafor_bridge.R`
- **Cryptographic Proof Artifacts:** `site/data/ananke_preregistration.{json,tsr}`, `site/data/ananke_prospective_predictions.{json,tsr}`, `site/data/ananke-ledger-export.{json,tsr}`, `site/data/ananke_public_key.pem`, `site/data/corrections.json` (`10` entries).
- **AI-Use Disclosure:** Code implementation, statistical pipeline execution, adversarial audit scripting, and manuscript drafting were executed autonomously with AI assistance (Antigravity agentic coding system) under DWS Offshore Fund oversight. Note: venues prohibiting AI-generated prose (e.g., NLnet Restack grant applications) require independent human-authored text.

### Venue Fit Table

| Venue | Fit | Notes |
|---|---|---|
| **Research Integrity and Peer Review (BMC)** | High | Strong match for Correction #10 self-audit, `PMC3354728:tab4` Sato collapse, adversarial `H_AK10` flip, and honest `INCONCLUSIVE` scorecard |
| **Meta-Psychology / Quantitative Science Studies** | High | Direct alignment with Sectigo RFC 3161 preregistration, `CR2-RVE` simulation, and reproducible Apache-2.0 infrastructure |
| **JOSS (Journal of Open Source Software)** | High (companion software paper) | 1,159+ tests, CLI, 30 MCP tools, `edbench-v6.0-fixtures`, R bridge, `codemeta.json` |
| **MetaArXiv / OSF Preprints** | Ready | Zero-cost preprint option (pending owner-only submission authorization) |

*Prepared by DWS Offshore Fund — not yet submitted to any venue or preprint server.*
