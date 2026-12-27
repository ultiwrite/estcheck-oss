# Changelog

## [0.12.0] — 2026-12-26 (Project ALETHEIA II)

### Added
- **Counterfactual Meta-Analysis Engine (`estcheck/aletheia/aletheia_ii/meta_engine.py`)**: supports binary 2×2 (`log_or`, `log_rr`, `rd`, exact Mantel-Haenszel), continuous (`md`, Hedges' `g`), and generic effect/CI rows across `FE`, `DL`, `REML` (exact analytic score gradient root-finding), `PM`, `HKSJ`, `GLS-RE`, and `NN-GLS-RE`, plus `LOO`/`LOCO`, Cook's distance, DFBETAS, and 95% Prediction Intervals.
- **Mathematical Frontier (`math_frontier.py`)**: Minimum Evidence Removal Sets (`MERS`) & fragility number `F_alpha` (study & cluster levels with witness `F_cluster = 1 < F_study = 2`), dependence-aware influence function, covariance partial-ID bounds, and Monte Carlo 95% CI coverage calibration (`FE 74.67%`, `DL/REML 81.83%`, `HKSJ 86.67%`, `GLS-RE/NN-GLS-RE 95.00%`).
- **Claim-Level Evidence Lineage (`claim_lineage.py`)**: 14 typed entities, 13 typed relations, deterministic 12-level dependence taxonomy fixing `<table-wrap>` misclassification and negated-retraction phrases, and backward-compatible EDX v0.3.0 `x_claim_lineage` bridge.
- **Real-World Corpus & Counterfactual Reconstruction**: `68,490` deduplicated Crossref Retraction Watch notices (`63,426` retractions, `3,409` EoCs), `600` OpenAlex seeds, `1,160` `G1` reviews (`101/144` dated pre-notice, `1,016` undated excluded), `15,228` NCBI `G2` citation edges, `265,770` broader verified reference edges, `51` exact matched nonretracted control clusters, and **`85` clean verified PMC OA JATS XML meta-analyses** (`6` `EXACT_WITHIN_TOL`, `6` `CLOSE_APPROX`, `6` RW-citing; `0` retracted rows in structured `<table-wrap>` after strict adversarial parser audit eliminating `21` pre-audit artifacts).
- **Pre-Acquisition Sectigo RFC 3161 Preregistration (`H_B1–H_B10`)**: locked at `2026-12-26T23:07:31Z`; post-audit results **`1 SUPPORTED` (`H_B9`: `99.55%` attenuation), `5 FALSIFIED` (`H_B1`, `H_B4`, `H_B6`, `H_B8`, `H_B10`), `4 INCONCLUSIVE` (`H_B2`, `H_B3`, `H_B5`, `H_B7`)**.
- **Forward-Masked Temporal Observatory (`2018-12-31` → `2026-12-25`)** and **EDBench v5.0** (`624` cases, zero leakage, zero-import stdlib scorer).
- **CLI, 26 MCP Tools & Integrations**: added `estcheck reconstruct|check-doi|temporal-diff`, 3 new MCP tools (verified live over `mcp.client.stdio`), Jupyter notebook, Zotero/BibTeX/RIS audit script, Conda recipe skeleton, `docs/INTEGRATIONS.md`, and 3-tier reproduction scripts (`tier3` pure stdlib `python3 -I`).
- **New Public Surfaces**: interactive SVG Forest Plot & counterfactual reconstructor (`/reconstruct`) and Project ALETHEIA II Observatory (`/aletheia-ii`).
- **Permanent Signed Correction #9**: independent 6-axis audit of `v0.11.0` showing matched nonretracted primary omission (`96.67%` vs `98.67%`, Fisher `p = 0.4476`), `6/10` pre-notice `G1` reviews, `DEFF = 2.0` (`N_eff = 75`), and `chain_01 (PMC8380115)` `<table-wrap>` mislabeling.

## [0.11.0] — 2026-12-26 (Project ANAGNORISIS)

### Added
- Exact nonnegative minimum-variance effective evidence count (`NN-GLS`) solving the unconstrained GLS suppressor paradox (`10.0 -> 2.0` on canonical PD bridge matrix; `7/20` real ClinicalTrials.gov v2 clusters).
- Scalable connected-component block decomposition, Woodbury identity solver, and Sherman-Morrison rank-1 updates verified up to `N = 10,000` (`max_rel_err = 8.76e-12`).
- Full-text NCBI PMC JATS XML retraction afterlife study (`83,348` citation edges, `599` citing articles, `1,481` substantive `<xref>` contexts; `96.19%` uncritical reliance).
- 10 XML-verified `G0 -> G1 -> G2` indirect retraction propagation chains (`0/10` G1 reviews mentioned retraction; `148/150` downstream 2023-2026 G2 papers never cite G0 directly, `p = 7.936e-42`).
- 9-language / 12-registry extraction engine (`EN/ES/PT/FR/DE/IT/ZH/JA/KO`, native-script 11-OOD golden F1 `0.1538 -> 1.0000`).
- EDBench v4.0 (`520` cases, `150 dev / 370 sealed eval`) strictly separating probabilistic Winkler scoring from partial-ID Hausdorff metrics.
- Two new MCP tools (`estcheck_nn_gls_assess`, `estcheck_trace_indirect_retraction`; 23 total, verified live over `mcp.client.stdio`).
- New `/anagnorisis` Observatory and `/lineage` Evidence Lineage Explorer.
- Permanent Signed Correction #8 (documenting the 20-point adversarial reaudit of `v0.10.0`).

### Fixed
- Fixed `FrozenInstanceError` in `import_prov_json()` on ancestry edges and implemented missing `import_ro_crate_metadata()`.
- Hardened `.github/actions/estcheck-verify/action.yml` (removed `--no-deps`, replaced shell interpolation with env vars).

All notable changes to EstCheck are documented in this file.

## [0.10.0] — 2026-12-26

**Project PRAXIS — Monotone GLS Effective Evidence $N_{\text{opt}}$, Pre-Acquisition TSA 16,178-Record Empirical Discovery, EDBench v3.0, VOI Triage, 3-Language EDX v0.3.0 Hardening & Signed Correction #7** (Apache-2.0).

### Added
- **Monotone GLS Effective Evidence, Identifiability, Proper Interval Scoring & VOI (`estcheck/aletheia/praxis/`)**:
  - Replaced non-monotone equal-weight Kish as primary structural estimator with strictly monotone generalized-least-squares **$N_{\text{opt}} = \mathbf{1}^\top R^{-1} \mathbf{1}$** over strictly positive-definite hierarchical variance kernels ($\lambda_{\min} \ge \sigma_{\text{idio}}^2 > 0$), eliminating Kish's single-source drowning paradox (e.g., 100 UK Biobank + 1 FinnGen: Kish collapses to `1.20` while GLS rises monotonically to `2.11`).
  - Decoupled shared analytical pipelines orthogonally (`sigma_pipeline^2`) from shared data origins (`sigma_origin^2`) and added iterative transitive derivative-chain inheritance, constructive observational-equivalence graph pairs (`gap > 5.0`), 4 nested partial-identification intervals (Manski, EB-MNAR, EB-MCAR, Naive), strictly proper Winkler Interval Scoring, selective risk-coverage AURC, cluster bootstrap CIs, and **Value-of-Information (`recommend_next_evidence`)** triage.
- **Pre-Acquisition RFC 3161 Timestamped 16,178-Record Empirical Program (`estcheck/aletheia/praxis/empirical.py`, `site/data/praxis_preregistration.{json,tsr}`, `site/data/praxis_research.json`, `site/data/praxis_case_studies.json`)**:
  - External Sectigo RFC 3161 timestamp minted and verified (`2026-12-26T11:40:49Z`) strictly BEFORE corpus acquisition began (`2026-12-26T11:46:35Z`).
  - Acquired `16,178` real scholarly records across 5 public registries (OpenAlex `10,752` stratified 12-discipline works across 3 eras, ClinicalTrials.gov v2 `341` trials / `964` PMIDs, Crossref `156` notices + `79` enriched retracted targets with `3,829` distinct Europe PMC citing works, DataCite `554` dataset DOIs; `0` future-dated works).
  - Confirmatory results (`B = 2,000` permutations + BH-FDR): `7/8` supported (`H_P1`, `H_P2`, `H_P4`, `H_P5`, `H_P6`, `H_P7`, `H_P8`) and `1/8` honestly preserved as `INCONCLUSIVE_UNDERPOWERED` (`H_P3`, `p = 0.1759`, zero silent retuning). Under `H_P5`, `1,941/3,899 (49.78%)` citing works were published $\ge 12$ months after official Crossref retraction while only `57/2,891 (1.97%)` citing abstracts mentioned retraction or critique.
  - Published three fully traceable real-world `EDX v0.3.0` case studies: (1) Cardiometabolic Phase 3 Trials (`NCT01794143` = `53` papers / `51.5%` collapse; `GLS = 13.87` vs Kish `4.14`), (2) Biomedical Cohort Reuse & VOI Triage (`pmid:20299623` top VOI = `-1.00`), and (3) NEJM Surgisphere Retraction Cascade (`doi:10.1056/nejmoa2007621`, `25/25` citing works $\ge 12$ months post-retraction, `1/25` critical abstract).
- **`EDBench v3.0` Benchmark & Zero-Import Standalone Scorer (`benchmarks/edbench-v3/`, `estcheck/aletheia/praxis/benchmark_v3.py`, `site/data/edbench_v3_results.json`)**:
  - Preserved `benchmarks/edbench-v1/` and `benchmarks/edbench-v2/` unchanged; constructed `220` cases (`60 dev / 160 eval`) across equal label spaces, noisy extraction, temporal masking, and multilingual OOD slices, with an isolated Python stdlib-only verifier (`python3 -I benchmarks/edbench-v3/score_submission.py`).
  - Honest comparator trade-offs on `160` eval cases: `B6 (PRAXIS GLS + VOI)` leads on exact accuracy (`88.8% [83.3%, 93.5%]`), Macro-F1 (`0.890`), Brier (`0.044`), and AURC (`0.007`), while zero-parameter `B4 (distinct origins)` beats `B6` on overall Winkler Interval Score (`0.71` vs `1.38`), `B5 (v0.9 Kish)` collapses to `0.0%` on noisy extraction, and `B6` achieves an honest `18.2%` on multilingual OOD.
- **Bidirectional Ecosystem Bridges, SDK, 21 MCP Tools, GitHub Action & 5-Minute Reproduction Challenge**:
  - Live-tested bidirectional importers/exporters with explicit information-loss matrices (`estcheck/aletheia/praxis/interop.py`): W3C PROV-JSON, RO-Crate 1.1, ClinicalTrials.gov v2, Crossref REST, DataCite REST, and Zotero CSL-JSON.
  - Exported all PRAXIS functions in `estcheck.sdk`, added `estcheck_praxis_assess` and `estcheck_recommend_next_evidence` to `estcheck/mcp_server.py` (21 total MCP tools), added reusable composite GitHub Action `.github/actions/estcheck-verify/action.yml`, and built the 5-minute offline reproduction challenge (`reproduce/praxis_challenge/run_quick_reproduction.py`, `site/reproduce.html`, `.github/ISSUE_TEMPLATE/reproduction_report.yml`).
- **Observatory & Workspace Upgrades (`site/praxis.html`, `site/workspace.html`, `site/assets/workspace-ui.js`)**:
  - Dedicated `/praxis` observatory with browser WebCrypto Ed25519 ledger verification and upgraded `/workspace` with pure-JS Cholesky monotone GLS `N_opt`, Kish drowning loss, VOI triage table, 1-click real case studies (`?case=0|1|2`), privacy-preserving `#edx=` shareable URL hashes, and explicit `OBSERVED`/`DERIVED`/`ASSUMED`/`UNRESOLVED`/`COUNTERFACTUAL` epistemic badges.
  - Dedicated Ed25519 PRAXIS ledger (`site/data/praxis-ledger-export.json`) stamped by a live **Sectigo RFC 3161 TSA** token (`site/data/praxis-ledger-export.tsr`) strictly post-dating the pre-acquisition preregistration TSA.

### Fixed
- **Signed Permanent Correction #7 (`corr_v010_praxis_arche_adversarial_audit` in `site/data/corrections.json`)**:
  - Remediated 15 adversarial findings from the independent audit of `v0.9.0` ARCHĒ (`8 INVALIDATED`, `6 FLAWED`, `1 QUALIFIED`): eliminated equal-weight Kish drowning via monotone GLS; replaced uncalibrated Gram assumptions with orthogonal variance-tier sensitivity envelopes; corrected the post-hoc Sectigo TSA scope overclaim in `site/arche.html`; replaced trivial interval coverage with strictly proper Winkler Interval Scoring; aligned EDBench v3.0 comparator label spaces; hardened Python, Node 22 ESM, and Go 1.24 `EDX v0.3.0` validators to `0/14` adversarial edge-case disagreements (exact `±2^53` integers, `pub_year`, semver overflow, Unicode NFC/UTF-16 byte/code-unit lengths, calendar dates, UTF-8 BOM, typed `conflicts`/`custom_relation_vocabularies`, cyclic `parent_foundation_id`, `import_edx_bundle` frozen-dataclass preservation of `ancestry_edges`/`withdrawals`, and `migrate_v01_to_v02` `source_version` parity); fixed all 4 client-side `workspace-ui.js` bugs; fixed `ops/build_release_artifacts.py` semver sorting for `v0.10.0`; and added Crossref + Europe PMC fallback on OpenAlex 429 in `estcheck/aletheia/axioma/workflows.py`.

## [0.9.0] — 2026-12-26

**Project ARCHĒ — Normative `EDX v0.3.0` (286/286 3-Lang Conformance), Equal-Information `EDBench v2.0`, Guaranteed-PSD Kish + Manski Partial-Identification Bounds, Preregistered Directions A–D & Signed Correction #6** (Apache-2.0).

### Added
- **Normative `EDX v0.3.0` Specification, 286-Fixture Differential Conformance Suite & Standalone Runner (`docs/edx/EDX-0.3-SPECIFICATION.md`, `docs/edx/edx-v0.3.schema.json`, `site/schemas/edx/v0.3.schema.json`, `docs/edx/IMPLEMENTATION-GUIDE.md`, `conformance/edx-v0.3/`, `conformance/edx-conformance-runner.py`)**:
  - Upgraded to strict RFC 8785 JCS (`rfc8785-jcs`, zero NFC mutation, UTF-16 code-unit sorting, ECMA-262 shortest float serialization), raw-JSON duplicate-key rejection (`DUPLICATE_JSON_KEY`), non-finite/overflow float rejection (`1e400`), depth-32 and 10 MiB resource ceilings (`RESOURCE_LIMIT_EXCEEDED`), acyclic `ancestry_edges[]`, ISO `YYYY-MM-DD` `withdrawals[]`, and `missingness_bounds`.
  - Three zero-shared-code validators (Python `estcheck/aletheia/edx.py`, zero-dep Node.js ESM `packages/edx-js` `0.3.0`, zero-dep Go 1.24 stdlib `packages/edx-go`) achieved **286/286 (100%) three-way agreement**, **200/200** zero-disagreement seeded property-based differential fuzz trials, **0/1,039** IEEE-754 float boundary diffs, and **26/26** backward compatibility on immutable `conformance/edx-v0.2/`.
- **Equal-Information `EDBench v2.0` (`benchmarks/edbench-v2/`, `estcheck/aletheia/arche/benchmark_v2.py`)**:
  - Preserved `benchmarks/edbench-v1/` unchanged; created 60 isolated-author cases (`20 dev`, `40 eval`) across 8 categories & 10 domains with strict `as_of_date` notice masking and 6 comparators (`C1–C6`).
  - Zero-shot eval: `C5_equal_input_estcheck_psd` achieved **95.0%** acceptable accuracy (95% Wilson CI `[83.5%, 98.6%]`, MAE `0.437`, Brier `0.035`) vs. `C1` (`30.0%`, MAE `1.475`) and `C3` Pieper CCA (`65.0%`, MAE `1.052`), while honestly losing to `C1` (`0.50` vs `0.75`) on the noisy-extractor `conventional_wins` slice where uncalibrated noisy graph collapse (`C4`) scored `0.00` (MAE `3.403`). No premature leaderboard published.
- **Preregistered ARCHĒ Scientific Research Directions A–D (`estcheck/aletheia/arche/investigations.py`, `site/data/arche_research.json`)**:
  - Analyzed 400 unbiased recent OpenAlex works across 5 disciplines (Medicine, Psychology, Economics, Machine Learning, Environmental Science), `B = 2,000` permutations, and 6,000 MCAR/MNAR masking trials: **5/7** hypotheses supported (`H_A1`, `H_B1`, `H_C1`, `H_D1`, `H_D2`) and **2/7** honestly falsified under the preregistered BH-FDR gate (`H_A2`, `H_C2`). Manski partial-ID bounds achieved `100.0%` coverage vs `0.06%` within-10% coverage for naive point estimates.
- **Upgraded Scientific Workspace, `/arche` Observatory, AI/RAG Layer & Standalone Examples (`site/workspace.html`, `site/arche.html`, `examples/ai_rag_corroboration/`, `examples/python/`, `examples/js/`, `examples/go/`, `paper/`, `.zenodo.json`, `GOVERNANCE.md`)**:
  - Interactive client-side SVG dependency graph, ISO `YYYY-MM-DD` temporal cutoff + Surgisphere pre/post-retraction preset, editable MNAR $\delta \in [0, 1]$ slider, explicit Missing Provenance banner, and reproducible analytical receipt JSON export.
  - Dedicated Ed25519 ARCHĒ ledger (`site/data/arche-ledger-export.json`, key `7e1fb175ebc2e4cb`) externally stamped by **Sectigo RFC 3161 TSA** (`site/data/arche-ledger-export.tsr`, `genTime: 2026-12-26T04:23:34Z`, `openssl ts -verify: OK`).

### Fixed
- **Signed Permanent Correction #6 (`corr_v090_arche_theorema_adversarial_audit` in `site/data/corrections.json`)**:
  - Remediated 20 concrete findings from the independent v0.8.0 adversarial audit: removed `round(q, 6)` truncation producing misleading `q = 0.000000`; replaced non-PSD pairwise-max similarity matrix in Kish $N_{\text{eff}}$ with guaranteed-PSD Gram-factor kernel $R = X X^T + \operatorname{diag}(1 - \|x_i\|_2^2)$; eliminated silent imputation of unresolved studies as independent via resolved-only Kish + Manski `[L, U]` intervals; added transitive ancestry expansion + monotone remaining support in foundation removal; removed dummy `[0.5]*11` BH-FDR padding in `reproduce/run_clean_reproduction.py`; fixed full ISO date notice granularity and trailing empty-string regex bug in `classify_retraction_citation_context`; promoted `numpy>=1.26.0` to core `pyproject.toml` dependencies so clean `pip install estcheck` executes all scientific CLI/SDK workflows immediately.

## [0.8.0] — 2026-12-25

**Project THEOREMA — Interoperable `EDX v0.2.0` (3 Independent Languages), `EDBench v1.0`, Pre-Registered Campaigns U–Z, Clean-Environment Reproduction & Client-Side Scientific Workspace** (Apache-2.0).

### Added
- **Normative `EDX v0.2.0` Specification, 3 Independent Language Validators & 26-Fixture Conformance Suite (`docs/edx/EDX-0.2-SPECIFICATION.md`, `docs/edx/edx-v0.2.schema.json`, `site/schemas/edx/v0.2.schema.json`, `packages/edx-js/`, `packages/edx-go/`, `conformance/`)**:
  - Formal RFC 2119 (`MUST`/`SHOULD`/`MAY`) specification defining `edx-jcs-v1` canonicalization, version negotiation, partial graph exchange, explicit conflict records, forward-compatible unknown-field preservation, `v0.1 -> v0.2` deterministic migration (`migrate_edx_v01_to_v02`), and 14 normative conformance error codes.
  - Three independently implemented validators — Python (`estcheck/aletheia/edx.py`), zero-dependency Node.js 22 ESM (`packages/edx-js/`), and zero-dependency Go 1.24 stdlib (`packages/edx-go/`) — achieving **26/26 (100%) three-way agreement** on validity, error codes, and bit-exact `edx-jcs-v1` SHA-256 digests (`conformance/run_conformance.py`), plus bit-exact three-way verification on live Campaign O and Campaign V bundles.
- **Transitive Dataset & Benchmark Ancestry DAG (`estcheck/aletheia/theorema/ancestry.py`)**:
  - 32 documented AI benchmark and biomedical cohort lineage edges (`SWE-bench Verified -> SWE-bench`, `GSM8K-Symbolic -> GSM8K`, `MMLU-Pro -> MMLU`, `UK Biobank` / `NHANES` / `MIMIC-IV` / `Framingham` / `Nurses' Health Study` derivatives) with cycle-safe root resolution and effective-diversity compression.
- **`EDBench v1.0` Reference Benchmark (`estcheck/aletheia/theorema/benchmark.py`, `benchmarks/edbench-v1/`)**:
  - 75 valid `EDX v0.2.0` cases split into `dev` (`25`: 20 synthetic + 5 adjudicated real-world) and `eval` (`50`: 40 synthetic + 10 adjudicated real-world) across 10 epistemic dependency classes, with 4 evaluated reasoning baselines (`conventional_pub_count`: `10.0%`, `citation_aware_heuristic`: `16.0%`, `edx_direct_relations`: `90.0%`, `theorema_dependency_graph_reasoning`: `98.0%`, transparently disclosing residual `E9_OUT_OF_REGISTRY_UNLINKED` miss; `leaderboard_published: false`).
- **Pre-Registered Scientific Campaigns U–Z & Live Sectigo RFC 3161 Witnessed Ledger (`site/data/theorema_campaigns.json`, `site/data/campaign_v_ancestry.edx.json`, `site/data/theorema-ledger-export.json`, `site/data/theorema-ledger-export.tsr`)**:
  - Campaign U (evidence laundering through clinical synthesis — `H_U1` falsified: only `2/26 = 7.7%` recycled `>=75%` prior studies), Campaign V (transitive ancestry collapse: `-21.2%` arXiv AI $D_2$, `-50.7%` PMC biomedical $D_2$), Campaign W (97 dated retraction/EoC/correction/control trajectories — `H_W1` falsified at `26.9%` persistent tail, `H_W2` supported: pre-notice velocity Spearman $\rho = 0.5104, p = 0.00021$), Campaign X (`2.027x` multi-model sensitivity envelope), Campaign Y (EDBench synthesis comparison), Campaign Z (6×6 cross-domain transfer matrix).
  - 9-record signed THEOREMA ledger independently timestamped via **Sectigo RFC 3161 TSA** (`genTime: 2026-12-25T23:38:52Z`, offline-verifiable via `openssl ts -verify`).
- **Clean-Environment Reproduction Architecture (`reproduce/`)**:
  - `reproduce/run_clean_reproduction.py`, `reproduce/manifest.json`, `reproduce/requirements-lock.txt`, and `reproduce/README.md` executing end-to-end verification in an isolated temp `HOME` / cache without development caches (`5/5` internal clean-env checks passing, explicitly labeled as internal clean-environment reproduction rather than third-party validation).
- **Stable Public Python SDK, CLI, & Scientific MCP Tools (`estcheck/sdk.py`, `docs/SDK_COMPATIBILITY.md`, `estcheck/cli.py`, `estcheck/mcp_server.py`)**:
  - Public `estcheck.sdk` facade including `import_groove_matrix_csv`, CLI commands (`estcheck edx migrate|from-groove`, `estcheck benchmark run`, `estcheck ancestry resolve`), and 4 new MCP scientific tools (`estcheck_edx_validate`, `estcheck_edx_migrate`, `estcheck_edx_assess`, `estcheck_ancestry_resolve` -> 19 total MCP tools).
- **Client-Side Scientific Workspace, THEOREMA Observatory & Hardened Distribution (`site/workspace.html`, `site/theorema.html`, `docs/TRUST_ARCHITECTURE.md`, `ops/build_release_artifacts.py`, `ops/maintain_observatory.py`)**:
  - 100% browser-side workspace supporting live Crossref DOI lookup, BibTeX/RIS/GROOVE CSV/`EDX v0.2` ingestion, `edx-jcs-v1` WebCrypto SHA-256 verification, `v0.1 -> v0.2` migration, temporal `as_of_year` slicing, 4-scenario uncertainty switching, foundation removal/weakening perturbation, and 2-collection comparison.
  - Hardened release builder emitting hash-pinned `requirements-estcheck-<ver>.txt` and `release-manifest.json` to mitigate `--extra-index-url` dependency confusion while `estcheck` remains unclaimed on public PyPI.

### Fixed
- **Signed `v0.8.0` Scientific Integrity Reconciliation (`corr_v080_theorema_axioma_reconciliation` in `site/data/corrections.json` & `site/data/theorema-ledger-export.json`)**:
  - Explicitly reconciled `v0.7.0` Campaign O (`raw p = 0.00498`, 12-family BH-FDR `q = 0.0598 > 0.05` -> NOT significant at 5% FDR; preregistered primary gate was single-test `alpha = 0.05` and post-hoc `B = 2000` yields `raw p = 0.0005, q = 0.006`), Campaign R (`n = 39` retraction/EoC/correction separation & temporal alignment), Campaign S (abstract-level vs. full-text judge-model opacity scope), and Kish structural $N_{\text{eff}}$ non-ESS disambiguation.

## [0.7.0] — 2026-12-25

**Project AXIOMA — First-Class Evidence Independence, EDX v0.1 Standard, Pre-Registered Campaigns O–T & Verified PEP 503 Distribution** (Apache-2.0).

### Added
- **First-Class Evidence Independence Engine (`estcheck/aletheia/axioma/`)**:
  - **Canonical 17-Class Ontology (`__init__.py`, `model.py`)**: Strictly separates 11 primary epistemic dependence classes (`SHARED_DATASET`, `SHARED_COHORT`, `REUSED_BENCHMARK`, `DERIVATIVE_EVIDENCE`, `RETRACTION_DEPENDENCY`, etc.), 3 non-sufficient contextual classes (`SHARED_FUNDING`, `SHARED_INSTITUTIONAL_LINEAGE`, `SHARED_AUTHORSHIP` defaulting to weight `0.0` in primary kernels), and 3 corroboration classes (`DIRECT_REPLICATION`, `CONCEPTUAL_REPLICATION`, `INDEPENDENT_CORROBORATION`), with `OBSERVED`/`INFERRED`/`UNRESOLVED` states, hindsight-free `slice_as_of(year)`, and 4-scenario `PlausibleGraphEnsemble` uncertainty bounds.
  - **Canonical 7-Question Assessment (`assessment.py`)**: `assess_evidence_independence`, `compare_evidence_collections`, `simulate_foundation_perturbation` (hard removal + partial weakening), Kish structural $N_{\text{eff}}$ + spectral $M_{\text{eff}}$ + connected-component floor (with explicit non-ESS contract), mass-conserving bipartite origin credit, unbiased leave-one-review-out jackknife CCA, and decomposed replication independence with `[lower, upper]` pipeline bounds.
  - **Phase II Mathematical Audit & Phase VI Adversarial Falsification (`audit.py`, `falsification.py`)**: Independent pure-stdlib cross-checks (`5/5` exact checks, `max_abs_error: 0.0`), Maslov–Sneppen bipartite degree-preserving null models (`200` permutations + Benjamini–Hochberg FDR), edge deletion/insertion sweeps, MCAR vs. MNAR missingness bias simulations, temporal zero-leakage controls, and domain-transfer stress tests.
- **Evidence Dependency Exchange (`EDX v0.1`) Open Specification (`estcheck/aletheia/edx.py`, `docs/edx/`, `site/schemas/edx/v0.1.schema.json`, `examples/edx/`)**: JSON-LD 1.1 / W3C PROV-O / RO-Crate 1.1 interoperable evidence-dependency bundles with Draft 2020-12 JSON Schema, lossless round-trip serialization, and canonical UTF-8 SHA-256 tamper-evident integrity envelopes.
- **Researcher-Facing CLI & Reproducible Examples (`estcheck/aletheia/axioma/workflows.py`, `estcheck/cli.py`, `examples/axioma_research_walkthrough.py`, `examples/axioma_research_walkthrough.ipynb`)**: `estcheck analyze doi|papers|bib|review|compare|simulate|audit-instruments` (supporting BibTeX `.bib`, RIS `.ris`, CSL-JSON `.json`) and `estcheck edx validate|to-ro-crate|assess`.
- **Observatory Evolution & Immutable Distribution (`site/axioma.html`, `site/assets/axioma-ui.js`, `ops/build_release_artifacts.py`, `ops/maintain_observatory.py`, `.github/workflows/publish-pypi.yml`, `.github/workflows/observatory-refresh.yml`)**: Live pre-registered hypothesis ledger (6 supported & 2 falsified across Campaigns O–T), client-side WebCrypto `EDX v0.1` validator & perturbation explorer, immutable static PEP 503 Simple Repository Index (`https://estcheck.com/releases/simple/`) with CycloneDX 1.5 SBOM, and bounded autonomous observatory health monitor.

### Fixed
- **Signed `v0.7.0` Phase II Methodology Self-Corrections (recorded in `site/data/corrections.json` & `site/data/axioma-ledger-export.json`)**:
  1. Fixed v0.6.0 multi-origin DAEG credit non-conservation (`1.25` vs. `S=2`) and silent `1.0` credit for unresolved publications via `compute_mass_conserving_origin_credit`.
  2. Fixed v0.6.0 column-bootstrap CCA upward bias (`[0.0204, 0.1429]` on 8 disjoint reviews) via unbiased `compute_jackknife_cca` (`[0.0, 0.0]`).
  3. Fixed v0.6.0 RII single-origin paradox and missing-pipeline optimism via `compute_decomposed_replication_independence`.
- Included arXiv CC0 abstract text (`summary`) in `search_arxiv_ai_papers` (`estcheck/aletheia/episteme/extractors.py`) so downstream extractors evaluate titles and abstracts together.

## [0.6.0] — 2026-12-25

**Project EPISTEME — Scientific Evidence Dependency, Five-Tier Validation & Reproducible Observatory** (Apache-2.0).

### Added
- **`estcheck.aletheia.episteme` Package (`estcheck/aletheia/episteme/`)**: Open-source scientific evidence-dependency engine quantifying the gap between publication count and independent underlying evidence origins.
  - **Typed Evidence-Dependency Graph (`graph.py`, `__init__.py`)**: 17 typed dependency edge classes (`SHARES_COHORT`, `SHARES_BENCHMARK`, `SHARES_PRIMARY_STUDY`, `SHARES_PIPELINE`, `DERIVATIVE_ANALYSIS`, `RETRACTED_RELIANCE`, etc.), 3 explicit epistemic states (`CONFIRMED`, `INFERRED`, `UNRESOLVED`), 13 origin types, 6 retraction citation-context classes, and 4 DuckDB tables (`episteme_evidence_origins`, `episteme_dependency_edges`, `episteme_citation_contexts`, `episteme_campaign_runs`).
  - **Eight Quantitative Instruments (`metrics.py`)**: Effective Evidence Origin Diversity (`D2` / `D1` with deterministic bootstrap 95% CIs), Apparent Evidence Inflation Ratio (`I2`), Epistemic Concentration Index (`HHI`, top-k collapse), Dependency-Adjusted Evidence Graph / Effective Independent Reviews (alongside Pieper et al. 2014 Corrected Covered Area `CCA`), Single-Point-of-Failure (`SPOF`) Removal Analysis, Counterfactual Evidence Resilience, Temporal Dependency Accumulation (elasticity & slope), and Replication Independence Index (`RII`).
  - **Cached Public-Registry Extractors (`extractors.py`)**: Disk-cached (`EpistemeCache`) extractors for NCBI PMC Open Access JATS XML cohorts/accessions/pipelines, systematic-review `<table-wrap>`/`<ref-list>` primary-study overlap, arXiv Atom API (CC0) AI benchmarks/model families, and unbiased PubMed ELink (`pubmed_pmc_refs`) 6-class retraction citing contexts (explicitly excluding publisher retraction/erratum notices themselves).
  - **Separated Five-Tier Validation & Temporal Leakage Audit (`validation.py`)**: Independent `N=48` Tier 1 holdout with 24 hard negatives, orthogonal `EΔ` (temporal/integrity) and `FΔ` (evidence-origin) ablation, real-corpus truncation-corrected global external citation ratios (`publications.cited_by_count`) with Benjamini–Hochberg FDR (`q <= 0.10`), Tier 4 adjudicated extraction benchmarks, 5-vector `as_of_year` temporal-leakage audit (masking retroactive OpenAlex `is_retracted` and snapshot-date `cited_by_count`), and edge-dropout / false-merge sensitivity sweeps.
  - **CLI & Local Reproducible CI (`estcheck/aletheia/cli.py`, `ops/run_ci_local.py`)**: Added `estcheck-aletheia episteme-schema`, `episteme-validate`, and `episteme-leakage-audit`, plus deterministic local CI mirroring `.github/workflows/ci.yml` and full reachable Git-history boundary auditing (`ops/check_asset_boundary.py --check-history`).
- **Observatory Surface & Research Metadata (`site/episteme.html`, `site/assets/episteme-ui.js`, `CITATION.cff`, `docs/episteme/REPRODUCIBILITY.md`)**: Interactive Evidence-Origin Explorer for Campaigns H–N, live in-browser Counterfactual SPOF Origin Removal Simulator over real per-paper origin vectors, live Browser WebCrypto verification of the 9-record signed EPISTEME ledger (`site/data/episteme-ledger-export.json`), `CITATION.cff` (CFF 1.2.0), Python/DuckDB/R reproducibility recipes, and methodology version history.

### Fixed
- Diagnosed and superseded v0.5.0's saturated `Experimental D == E` condition and `77/80` slice-truncation firing artifact (recorded as ledger-committed corrections in `site/data/corrections.json`).
- Sanitized local path strings in `estcheck/aletheia/packets.py` and `site/data/lead_packets.json`, and fixed homepage lead-table hydration in `site/assets/aletheia-ui.js`.

## [0.5.0] — 2026-12-24

**Project Aletheia — Scientific Network Integrity & Credibility Dependency Auditing** (Apache-2.0).

### Added
- **`estcheck.aletheia` Package (`estcheck/aletheia/`)**: Independently implemented, open-source metascience and research-integrity network auditing infrastructure (`pip install "estcheck[aletheia]"`).
  - **21-table DuckDB Temporal Multilayer Warehouse (`schema.py`)** with ZSTD Parquet snapshot export and strict `as_of_year` temporal isolation.
  - **Zero-Cost Open Registry Acquisition (`acquire.py`)**: Streams OpenAlex CC0 Apache Parquet directly from AWS Open Data S3 via DuckDB `httpfs` (plus PyArrow columnar ingestion for ROR v2.17 CC0 institutional lineage and Crossref/Retraction Watch notices, polite Crossref/ORCID enrichment, and selective NCBI PMC Open Access JATS XML evidence-origin inspection).
  - **5-State Reversible Entity Resolution (`entity_resolution.py`)**: Explicit `CONFIRMED`, `PROBABLE`, `POSSIBLE`, `UNRESOLVED`, and `REJECTED` identity states with reversible merge logs (`100%` precision, `0%` false-merge rate validated on real ORCID & ROR v2.17 pairs).
  - **Ten Structural Investigative Dimensions (`metrics.py`)**: Reciprocal citations, 6-stage credibility-dependency removal curves, multilayer mutual-reinforcement convergence, nominal institutional independence vs. ORCID/ROR lineage, temporal burst synchronization, editorial/venue concentration, integrity-event propagation (separating honest errors from manipulation indicators), cross-entity inconsistencies, selective OA apparent-corroboration audits, and network resilience ablation.
  - **Peer-Stratified Baselines & Ablation (`baselines.py`, `campaigns.py`, `prioritize.py`)**: Field/size/era-stratified comparison baselines (zero geographic or prestige proxies), decomposed non-adjudicative prioritization (`is_misconduct_determination: false`), hindsight-free controlled validation benchmark, and Baseline A–F empirical ablation.
  - **EstCheck Native Ledger Commitments & Public Corrections (`packets.py`, `corrections.py`, `cli.py`)**: Batch cryptographic commitment of corpus manifests, ablation receipts, investigative lead packets, and auditable public corrections into EstCheck's Ed25519 + RFC 6962 ledger, plus the `estcheck-aletheia` CLI.
- **Public Scientific Observatory (`site/`, `deploy/estcheck-web/`)**: Upgraded `estcheck.com` with interactive Multilayer Network Explorer (layer toggles, historical `as_of_year` snapshots, 6-stage removal sensitivity, provenance inspector, subset JSON export), Network Investigations, Researcher Profiles, Institution Profiles, Methods, Empirical Research & Ablation, Open Data + live browser WebCrypto ledger verification, Public Corrections Register, and Public-Interest Funding pages.
- **Asset-Boundary & IP Independence Enforcement (`ops/check_asset_boundary.py`)**: Automated checks blocking `.duckdb` binaries, raw `retraction_watch.csv` mirrors, and any proprietary Ultiwrite identifiers from entering the public repository.

## [0.4.0] — 2026-12-24

Initial standalone open-source release under the **Apache License, Version 2.0**.

### Included Capabilities
- **Core Evidence Ledger (`estcheck/ledger.py`, `estcheck/trust.py`)**: Append-only SQLite WAL ledger with SHA-256 hash chaining, per-record domain-separated v2 Ed25519 signing, key rotation, and single-writer serialization (`BEGIN IMMEDIATE`).
- **RFC 6962 / RFC 9162 Merkle Proofs (`estcheck/merkle.py`)**: Logarithmic inclusion proofs, batch proofs, and append-only consistency proofs.
- **External Timestamping & Anchoring (`estcheck/anchor.py`, `estcheck/timestamp.py`, `ops/witness_canonical.py`, `ops/upgrade_ots.py`)**: Signed versioned commitments, RFC 3161 TSA verification via OpenSSL, and OpenTimestamps submission/Bitcoin upgrade parsing.
- **Independent Clean-Room Verification (`verify_export.py`, `packaging/verify_standalone.py`, `ops/verify_anchor.py`)**: Standalone verifiers requiring no server, no account, and out-of-band pinned public keys (`verify_standalone.py` runs on Python stdlib only).
- **Evidence Interchange & Case Control (`estcheck/receipt.py`, `estcheck/evidence.py`, `estcheck/deliverable.py`, `estcheck/case_control.py`, `estcheck/case_batch.py`)**: Signed Counterparty Evidence Receipts, idempotent receipt issuance, signed JSONL dossiers, self-contained Evidence Packs, and offline case replay bundles.
- **Policy, Attestation & Agent Primitives (`estcheck/policy.py`, `estcheck/primitives.py`, `estcheck/profiles.py`, `estcheck/attestation.py`, `estcheck/delegation.py`)**: Caller-supplied policy evaluation with explicit abstention, domain-control attestation challenges, and scoped agent delegation.
- **Encrypted Off-Box Custody & Recovery (`estcheck/custody.py`, `estcheck/s3_custody.py`, `estcheck/corpus.py`)**: AES-256-GCM custody sets supporting local volumes, generic HTTPS, Cloudflare R2, and Backblaze B2 via zero-dependency AWS SigV4, with mandatory verify-only restores.
- **REST API & MCP Server (`estcheck/api.py`, `estcheck/mcp_server.py`, `docs/openapi.json`)**: Self-hosted HTTP API with OpenAPI 3.1 spec and stdio MCP transport for AI agents.
- **Read-Only Consumer Interop Boundary (`estcheck/interop.py`)**: Configurable affiliate detection and anti-circular-trust disclosures.
- **Serverless Edge Collector (`deploy/cf-collector/`)**: Zero-dependency Cloudflare Workers reference implementation with native WebCrypto Ed25519, D1 storage, and encrypted R2 custody.
- **Packaging, Containers & Examples**: PEP 621 `pyproject.toml` with console scripts (`estcheck`, `estcheck-verify`, `estcheck-mcp`), `Dockerfile`, `docker-compose.yml`, synthetic RFC 2606 sample ledger & evidence pack, and executable 10-step verification walkthrough.
