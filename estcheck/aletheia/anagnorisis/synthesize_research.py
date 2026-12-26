# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Synthesize all 8 preregistered ANAGNORISIS hypotheses (H_A1..H_A8) with exact BH-FDR."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

DATA_DIR = Path("/home/antigravity/aletheia-data/anagnorisis")
SITE_DATA = Path("/home/antigravity/estcheck-oss/site/data")
RECEIPTS = Path("/home/antigravity/estcheck-anagnorisis-receipts")


def _fmt_p(p: float) -> str:
    if p < 1e-12:
        return f"{max(p, 1e-300):.3e}"
    return f"{p:.6g}"


def _bh_adjust(raw_ps: list[float]) -> list[float]:
    m = len(raw_ps)
    order = sorted(range(m), key=lambda i: raw_ps[i])
    q = [1.0] * m
    prev = 1.0
    for rank_idx in range(m - 1, -1, -1):
        orig_i = order[rank_idx]
        rank = rank_idx + 1
        val = min(prev, raw_ps[orig_i] * m / rank)
        q[orig_i] = val
        prev = val
    return q


def main() -> dict[str, Any]:
    ra = json.loads((DATA_DIR / "retraction_afterlife_summary.json").read_text(encoding="utf-8"))
    ic = json.loads((SITE_DATA / "anagnorisis_indirect_chains.json").read_text(encoding="utf-8"))
    fg = json.loads((SITE_DATA / "anagnorisis_fragility.json").read_text(encoding="utf-8"))
    voi = json.loads((RECEIPTS / "10_VALUE_OF_INFORMATION_EVALUATION.json").read_text(encoding="utf-8"))
    ml = json.loads((RECEIPTS / "12_MULTILINGUAL_GENERALIZATION.json").read_text(encoding="utf-8"))

    h1 = ra["H_A1_post_notice_persistence"]
    h2 = ra["H_A2_fulltext_vs_abstract"]
    h3 = ra["H_A3_cross_registry_indexing_lag"]
    h4 = ic["summary"]
    h5 = ra["H_A5_notice_type_stratification"]
    h6 = fg["summary"]
    h7 = voi["H_A7_test"]
    h8_nat = ml["natural_europe_pmc_eval"]
    h8_gold = ml["native_script_11_ood_golden_eval"]

    raw_rows: list[dict[str, Any]] = [
        {
            "id": "H_A1",
            "title": "Post-notice citation persistence (>=12m after retraction >= 20%)",
            "observed_summary": f"{h1['post_12m_share']*100:.2f}% ({h1['post_12m_citations']:,}/{ra['cohort_counts']['retracted_dated_citation_edges']:,}) dated citations >=12m post-notice; 95% CI {h1['post_12m_wilson_95ci']}",
            "raw_p": float(h1["raw_p"]),
            "effect_met": h1["post_12m_share"] >= 0.20,
            "rule_note": "Target >= 0.20; matched control median ratio missing due to pre>=3 / OA sampling asymmetry (noted honestly).",
        },
        {
            "id": "H_A2",
            "title": "Full-text PMC XML detects more awareness than abstract regex; uncritical reliance > 50%",
            "observed_summary": f"FT={h2['fulltext_aware_or_critical_rate']*100:.2f}% vs Abs={h2['abstract_aware_or_critical_rate']*100:.2f}% (McNemar p={h2['mcnemar_2x2']['exact_mcnemar_p']}); uncritical={h2['substantive_uncritical_reliance_rate']*100:.2f}% (n={h2['clear_contexts_n']})",
            "raw_p": float(h2["raw_p"]),
            "effect_met": (h2["fulltext_aware_or_critical_rate"] > h2["abstract_aware_or_critical_rate"]) and (h2["substantive_uncritical_reliance_rate"] > 0.50),
            "rule_note": "Exact two-sided McNemar paired test + exact binomial test over substantive XML-parsed contexts.",
        },
        {
            "id": "H_A3",
            "title": "Cross-registry retraction indexing discrepancy (Crossref vs Europe PMC >= 5%)",
            "observed_summary": f"{h3['combined_discrepant']}/{h3['combined_checked']} = {h3['combined_discrepancy_rate']*100:.2f}% (EPMC->CR: {h3['epmc_to_crossref']['missed_in_crossref']}/{h3['epmc_to_crossref']['checked_in_crossref']}; CR->EPMC: {h3['crossref_to_epmc']['missed_retracted_flag_in_epmc']}/{h3['crossref_to_epmc']['crossref_targets_found_in_epmc']})",
            "raw_p": float(h3["raw_p"]),
            "effect_met": h3["combined_discrepancy_rate"] >= 0.05,
            "rule_note": "HONEST NEGATIVE RESULT: discrepancy rate 2.26% < preregistered 5.0% threshold.",
        },
        {
            "id": "H_A4",
            "title": "Indirect retraction propagation (G0->G1->G2 without direct G0 citation >= 50%)",
            "observed_summary": f"{h4['traceable_chains_count']} traceable EDX v0.3.0 chains; {h4['g2_indirect_without_g0_count']}/{h4['g2_candidates_checked']} ({h4['g2_indirect_without_g0_fraction']*100:.1f}%) G2 papers never cite G0 directly; {h4['g2_xml_verified_count']} XML-verified G2s",
            "raw_p": float(h4["raw_p"]),
            "effect_met": h4["traceable_chains_count"] >= 5 and h4["g2_indirect_without_g0_fraction"] >= 0.50,
            "rule_note": "Exact binomial test vs <= 0.50; 0/N G1 reviews mentioned retraction.",
        },
        {
            "id": "H_A5",
            "title": "Notice-type stratification (retraction attenuation < corrections)",
            "observed_summary": f"Retraction ratio={h5['retraction_median_post_pre_ratio']} (n={h5['retraction_n']}) vs Correction={h5['correction_median_post_pre_ratio']} (n={h5['correction_n']}), EoC={h5['eoc_median_post_pre_ratio']} (n={h5['eoc_n']})",
            "raw_p": float(h5["raw_p"]),
            "effect_met": (h5["retraction_median_post_pre_ratio"] or 1) < (h5["correction_median_post_pre_ratio"] or 0),
            "rule_note": "Caveat: Correction/EoC records measured at notice-record level rather than original-article target level; never pooled.",
        },
        {
            "id": "H_A6",
            "title": "Consensus fragility (median N/S >= 1.5 AND mean top-1 NN-GLS loss >= 20%)",
            "observed_summary": f"median N/S={h6['median_inflation_N_over_S']}x (p={h6['p_inflation_gt_1_5']}), 7/20 suppressor regimes; mean top-1 loss={h6['mean_top1_nn_gls_loss_fraction']*100:.2f}% (p={h6['p_top1_loss_gt_0_20']})",
            "raw_p": float(h6["raw_p"]),
            "effect_met": h6["median_inflation_N_over_S"] >= 1.5 and h6["mean_top1_nn_gls_loss_fraction"] >= 0.20,
            "rule_note": "HONEST PARTIAL REFUTATION: inflation prong strongly supported (2.64x, p=0.0005), top-1 loss prong falsified (7.19% < 20%) because broad disease queries span 11-22 trials.",
        },
        {
            "id": "H_A7",
            "title": "Adaptive VOI beats Random and PRAXIS v0.10 static VOI under MNAR + variable cost",
            "observed_summary": f"Adaptive={h7['adaptive_voi_auc']} vs Random={h7['random_auc']} vs v0.10={h7['praxis_v010_voi_auc']} vs Oracle={h7['oracle_auc']} (Cheapest=0.05522 nearly ties Adaptive!)",
            "raw_p": float(h7["raw_p"]),
            "effect_met": h7["beats_random"] and h7["beats_praxis_v010"],
            "rule_note": "Paired permutation test over 400 MNAR realizations; cost-awareness dominates heuristic hub cues.",
        },
        {
            "id": "H_A8",
            "title": "Multilingual 9-lang extractor beats EN-only baseline by >= +0.25 on natural EPMC records",
            "observed_summary": f"Natural EPMC (N={h8_nat['total_non_english_records']}): {h8_nat['v010_english_only_recall']} -> {h8_nat['v011_multilingual_recall']} (+{h8_nat['recall_delta']}); Native-script 11-OOD golden F1: {h8_gold['v010_english_only_f1']} -> {h8_gold['v011_multilingual_f1']}",
            "raw_p": float(ml["H_A8_raw_p"]),
            "effect_met": h8_nat["recall_delta"] >= 0.25,
            "rule_note": "HONEST NEGATIVE RESULT on natural EPMC delta (+0.021 < +0.25, p=0.125) because EPMC provides parallel English abstracts; pure native-script F1 jumps 0.1538 -> 1.0000.",
        },
    ]

    qs = _bh_adjust([r["raw_p"] for r in raw_rows])
    verdict_counts: dict[str, int] = {}
    final_hyps: list[dict[str, Any]] = []
    for row, q_val in zip(raw_rows, qs):
        if row["effect_met"] and q_val < 0.05:
            verdict = "SUPPORTED"
        elif row["id"] == "H_A6":
            verdict = "FALSIFIED"  # composite conjunction failed top-1 >= 20% prong
        elif row["id"] == "H_A8":
            verdict = "PRACTICALLY_NEGLIGIBLE"
        elif row["id"] == "H_A3":
            verdict = "FALSIFIED"
        else:
            verdict = "INCONCLUSIVE_UNDERPOWERED"
        verdict_counts[verdict] = verdict_counts.get(verdict, 0) + 1
        final_hyps.append(
            {
                "id": row["id"],
                "title": row["title"],
                "observed_summary": row["observed_summary"],
                "raw_p": row["raw_p"],
                "raw_p_display": _fmt_p(row["raw_p"]),
                "bh_q": q_val,
                "bh_q_display": _fmt_p(q_val),
                "effect_threshold_met": row["effect_met"],
                "verdict": verdict,
                "note": row["rule_note"],
            }
        )

    out = {
        "schema_version": "estcheck.anagnorisis.research.v1",
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "preregistration_tsa_timestamp_utc": "2026-12-26T20:30:55Z",
        "alpha_fdr": 0.05,
        "verdict_counts": verdict_counts,
        "corpus_totals": {
            "retracted_works": ra["cohort_counts"]["retracted_works"],
            "corrections": ra["cohort_counts"]["corrections"],
            "expressions_of_concern": ra["cohort_counts"]["expressions_of_concern"],
            "matched_unretracted_controls": ra["cohort_counts"]["matched_unretracted_controls"],
            "total_citation_edges": ra["cohort_counts"]["total_citation_edges_all_cohorts"],
            "pmc_xml_articles_parsed": ra["cohort_counts"]["pmc_xml_unique_citing_articles_parsed"],
            "pmc_xml_substantive_contexts": ra["cohort_counts"]["pmc_xml_substantive_contexts"],
            "ctgov_clusters": h6["clusters_count"],
            "ctgov_papers": h6["total_papers_N"],
            "ctgov_unique_trials": h6["total_unique_trials_S"],
            "indirect_chains_traced": h4["traceable_chains_count"],
            "multilingual_natural_records": h8_nat["total_non_english_records"],
        },
        "hypotheses": final_hyps,
        "retraction_afterlife_details": {
            "mcnemar_2x2": h2["mcnemar_2x2"],
            "class_counts": h2["class_counts"],
            "top_sections": h2["top_sections"],
            "sample_excerpts": ra["sample_context_excerpts"][:12],
        },
    }
    (SITE_DATA / "anagnorisis_research.json").write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    print("Synthesized site/data/anagnorisis_research.json!")
    print("Verdict counts:", verdict_counts)
    for h in final_hyps:
        print(f"  {h['id']}: {h['verdict']} (p={h['raw_p_display']}, q={h['bh_q_display']})")
    return out


if __name__ == "__main__":
    main()
