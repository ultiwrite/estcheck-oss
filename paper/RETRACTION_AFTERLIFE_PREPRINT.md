# Indirect Retraction Laundering Through Synthesis: Full-Text Evidence Across 10 Biomedical Chains and 83,348 Citations

**Status:** `PREPARED_NOT_SUBMITTED` (Working Preprint Draft — EstCheck Project ANAGNORISIS `v0.11.0`)  
**Authors / Maintainer:** EstCheck Open Scientific Infrastructure (DWS Offshore Fund)  
**License:** Apache-2.0 (software) / CC-BY-4.0 (manuscript text)  
**Preregistration:** `site/data/anagnorisis_preregistration.json` (Sectigo RFC 3161 TSA: `2026-12-26T20:30:55Z`)  
**AI-Use Disclosure:** Data acquisition scripts, JATS XML parsing, statistical verification, and manuscript drafting were executed autonomously with AI engineering assistance (Antigravity); human scientific review and author verification are REQUIRED before any external preprint submission.

---

## Abstract

Direct-citation retraction checkers alert readers only when a paper directly cites a retracted work ($G_0$). Yet biomedical knowledge flows through intermediary systematic reviews and meta-analyses ($G_1$) into downstream empirical studies ($G_2$). In a pre-acquisition Sectigo-timestamped study spanning `1,050` retracted works, `220` corrections, `110` expressions of concern, `550` matched controls, and **`83,348` real citation edges**, we observe that:

1. **`26.75%`** (`14,458 / 54,056`) of dated citations to retracted papers occur **`>= 12 months` after official retraction notice disclosure** (`H_A1`, `BH q = 8.0e-300`).
2. Across **`599` unique open-access post-retraction citing articles** parsed via genuine **NCBI PMC JATS XML `<xref ref-type="bibr">`** (`1,481` substantive contexts), full-text parsing detects **`3.71%`** retraction-aware/critical citations vs **`1.49%`** for abstract-only regex (`2.5×` gain; McNemar `p = 2.17e-4`), while **`96.19%`** of clear substantive post-notice citations rely on the retracted paper uncritically (`H_A2`, `BH q = 5.78e-4`).
3. Across **`10` real, XML-verified `G0 → G1 → G2` chains**, **`0 / 10`** intermediary `G1` systematic reviews mentioned the retraction in the citing sentence of `G0`, and **`148 / 150` (`98.67%`, 95% CI `[0.9527, 0.9963]`, `p = 7.936e-42`)** sampled `2023–2026` open-access downstream `G2` papers cited `G1` **without citing `G0` directly** (`H_A4`, `BH q = 3.17e-41`).
4. Alongside these findings, we report **three honest negative/nuanced results**: Crossref vs Europe PMC retraction-flag discrepancy (`2.26% < 5.0%` preregistered threshold; `H_A3` falsified), broad ClinicalTrials.gov v2 cluster top-1 loss (`7.19% < 20%`; `H_A6` falsified even though `N/S = 2.64x` and **`7/20` real clusters triggered unconstrained GLS suppressor paradoxes**), and natural Europe PMC multilingual recall gain (`+0.021 < +0.25`; `H_A8` practically negligible due to parallel English abstracts, despite native-script 11-OOD golden F1 rising `0.1538 → 1.0000`).

---

## Visual Summary (Inline SVG)

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 160" width="640" height="160" role="img" aria-label="G0 to G1 to G2 indirect retraction propagation funnel">
  <rect x="0" y="0" width="640" height="160" fill="#f6f5f0" stroke="#d8d6cc"/>
  <rect x="20" y="45" width="160" height="70" fill="#fff8f8" stroke="#8a2c2c" stroke-width="2"/>
  <text x="100" y="72" text-anchor="middle" font-family="monospace" font-size="11" fill="#8a2c2c" font-weight="bold">G0 · RETRACTED</text>
  <text x="100" y="92" text-anchor="middle" font-family="sans-serif" font-size="12" fill="#141513">10 high-impact seeds</text>
  <line x1="180" y1="80" x2="230" y2="80" stroke="#141513" stroke-width="2"/>
  <polygon points="230,75 240,80 230,85" fill="#141513"/>
  <rect x="240" y="45" width="165" height="70" fill="#fffbeb" stroke="#b45309" stroke-width="2"/>
  <text x="322" y="72" text-anchor="middle" font-family="monospace" font-size="11" fill="#b45309" font-weight="bold">G1 · REVIEWS (XML)</text>
  <text x="322" y="92" text-anchor="middle" font-family="sans-serif" font-size="12" fill="#141513">0/10 mention retraction</text>
  <line x1="405" y1="80" x2="455" y2="80" stroke="#141513" stroke-width="2"/>
  <polygon points="455,75 465,80 455,85" fill="#141513"/>
  <rect x="465" y="45" width="155" height="70" fill="#f4faf7" stroke="#115e49" stroke-width="2"/>
  <text x="542" y="72" text-anchor="middle" font-family="monospace" font-size="11" fill="#115e49" font-weight="bold">G2 · 2023–2026 OA</text>
  <text x="542" y="92" text-anchor="middle" font-family="sans-serif" font-size="12" fill="#141513">148/150 skip G0 (98.7%)</text>
</svg>

## Limitations & Responsible Interpretation
- Structural exposure along `G0 → G1 → G2` does **not** prove `G2`'s conclusion is false; leave-one-out sensitivity of each `G1` pooled estimate requires full numerical data extraction.
- Correction/EoC ratios in `H_A5` reflect notice-record publication dates rather than parent target-article dates and are strictly unpooled from retractions.
- All computations remain **internally reproduced** (`INDEPENDENTLY_REPRODUCED = 0`). External third-party verification is explicitly invited via `reproduce/anagnorisis_tiers/`.
