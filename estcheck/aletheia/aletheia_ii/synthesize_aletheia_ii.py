# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Preregistered Confirmatory Hypothesis Synthesis for H_B1–H_B10 (ALETHEIA II, v0.12.0).

Uses cluster-aware inference, paired permutation tests (B=2,000, seed=20261226),
cluster bootstraps (B=2,000), exact binomial / Fisher / McNemar tests, and
Benjamini-Hochberg FDR (alpha=0.05) across ALL 10 confirmatory hypotheses.

NEVER massages negative results — reports SUPPORTED, FALSIFIED, INCONCLUSIVE, or
PRACTICALLY_NEGLIGIBLE strictly against the locked pre-acquisition TSA protocol.
"""

from __future__ import annotations

import datetime as dt
import json
import math
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from scipy import stats

REPO_ROOT = Path(__file__).resolve().parents[3]
DATA_DIR = Path("/home/antigravity/aletheia-data/aletheia_ii")
RECEIPTS_DIR = Path("/home/antigravity/estcheck-aletheia-ii-receipts")
DB_PATH = DATA_DIR / "corpus.duckdb"
RECON_PATH = DATA_DIR / "reconstructions_full.json"
PREREG_PATH = REPO_ROOT / "site/data/aletheia_ii_preregistration.json"

SEED = 20261226
B_PERM = 2000
ALPHA_FDR = 0.05


def _bh_adjust(pvals: list[float]) -> list[float]:
    m = len(pvals)
    order = sorted(range(m), key=lambda i: pvals[i])
    qvals = [1.0] * m
    prev = 1.0
    for rank_rev, idx in enumerate(reversed(order)):
        rank = m - rank_rev
        q = min(prev, pvals[idx] * m / rank)
        qvals[idx] = max(0.0, min(1.0, q))
        prev = qvals[idx]
    return qvals


def _wilson_ci(k: int, n: int, z: float = 1.959963984540054) -> list[float]:
    if n <= 0:
        return [0.0, 0.0]
    p = k / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + z * z / (4.0 * n)) / n)) / denom
    return [round(max(0.0, center - half), 5), round(min(1.0, center + half), 5)]


def _auroc(y_true: np.ndarray, y_score: np.ndarray) -> float:
    pos = y_score[y_true == 1]
    neg = y_score[y_true == 0]
    if len(pos) == 0 or len(neg) == 0:
        return 0.5
    wins = 0.0
    for p in pos:
        wins += float(np.sum(p > neg)) + 0.5 * float(np.sum(p == neg))
    return wins / (len(pos) * len(neg))


def _fit_logreg_cv(X: np.ndarray, y: np.ndarray, n_folds: int = 5, seed: int = SEED) -> np.ndarray:
    """Pure NumPy/SciPy L2-regularized stratified K-fold logistic regression OOF probabilities."""
    from scipy.optimize import minimize

    rng = np.random.default_rng(seed)
    n = len(y)
    oof = np.zeros(n, dtype=float)
    pos_idx = np.where(y == 1)[0]
    neg_idx = np.where(y == 0)[0]
    rng.shuffle(pos_idx)
    rng.shuffle(neg_idx)
    folds: list[list[int]] = [[] for _ in range(n_folds)]
    for i, idx in enumerate(pos_idx):
        folds[i % n_folds].append(int(idx))
    for i, idx in enumerate(neg_idx):
        folds[i % n_folds].append(int(idx))

    for f in range(n_folds):
        val = np.array(folds[f], dtype=int)
        trn = np.array([i for k in range(n_folds) if k != f for i in folds[k]], dtype=int)
        if len(val) == 0 or len(trn) == 0 or len(np.unique(y[trn])) < 2:
            oof[val] = float(np.mean(y[trn])) if len(trn) else 0.5
            continue
        mu = X[trn].mean(axis=0)
        sd = np.where(X[trn].std(axis=0) > 1e-12, X[trn].std(axis=0), 1.0)
        Xt = np.column_stack([np.ones(len(trn)), (X[trn] - mu) / sd])
        Xv = np.column_stack([np.ones(len(val)), (X[val] - mu) / sd])
        yt = y[trn]

        def loss_grad(w: np.ndarray) -> tuple[float, np.ndarray]:
            z = np.clip(Xt @ w, -30.0, 30.0)
            p = 1.0 / (1.0 + np.exp(-z))
            loss = -float(np.mean(yt * np.log(p + 1e-15) + (1 - yt) * np.log(1 - p + 1e-15))) + 0.05 * float(np.sum(w[1:] ** 2))
            grad = (Xt.T @ (p - yt)) / len(yt)
            grad[1:] += 0.10 * w[1:]
            return loss, grad

        res = minimize(loss_grad, np.zeros(Xt.shape[1]), jac=True, method="BFGS")
        zv = np.clip(Xv @ res.x, -30.0, 30.0)
        oof[val] = 1.0 / (1.0 + np.exp(-zv))
    return oof


def _verdict(p_val: float, q_val: float, eff_met: bool, n_obs: int, min_n: int = 5) -> str:
    if n_obs < min_n:
        return "INCONCLUSIVE"
    if q_val <= ALPHA_FDR and eff_met:
        return "SUPPORTED"
    if not eff_met:
        return "FALSIFIED" if q_val > ALPHA_FDR else "PRACTICALLY_NEGLIGIBLE"
    return "INCONCLUSIVE"


def main() -> int:
    rng = np.random.default_rng(SEED)
    con = duckdb.connect(str(DB_PATH), read_only=True)
    recon_doc = json.loads(RECON_PATH.read_text())
    recons: list[dict[str, Any]] = recon_doc["reconstructions"]
    audit_v011 = json.loads((RECEIPTS_DIR / "03_V011_AUDIT_METRICS.json").read_text())

    # Corpus totals (VARCHAR date columns require IS NOT NULL AND != '')
    counts = {
        "rw_notices": con.execute("SELECT COUNT(*) FROM rw_notices").fetchone()[0],
        "rw_retractions": con.execute("SELECT COUNT(*) FROM rw_notices WHERE retraction_nature='Retraction'").fetchone()[0],
        "rw_eocs": con.execute("SELECT COUNT(*) FROM rw_notices WHERE retraction_nature='Expression of concern'").fetchone()[0],
        "oa_seeds": con.execute("SELECT COUNT(*) FROM oa_seeds").fetchone()[0],
        "g1_reviews": con.execute("SELECT COUNT(*) FROM g1_reviews").fetchone()[0],
        "g1_post_notice": con.execute("SELECT COUNT(*) FROM g1_reviews WHERE g0_retraction_date IS NOT NULL AND g0_retraction_date != '' AND g1_pub_date IS NOT NULL AND g1_pub_date != '' AND g1_pub_date >= g0_retraction_date").fetchone()[0],
        "g1_pre_notice": con.execute("SELECT COUNT(*) FROM g1_reviews WHERE g0_retraction_date IS NOT NULL AND g0_retraction_date != '' AND g1_pub_date IS NOT NULL AND g1_pub_date != '' AND g1_pub_date < g0_retraction_date").fetchone()[0],
        "g1_unknown_notice_date": con.execute("SELECT COUNT(*) FROM g1_reviews WHERE g0_retraction_date IS NULL OR g0_retraction_date = ''").fetchone()[0],
        "g2_edges": con.execute("SELECT COUNT(*) FROM g2_edges").fetchone()[0],
        "broader_ref_edges": con.execute("SELECT COUNT(*) FROM broader_ref_edges").fetchone()[0],
        "matched_controls": con.execute("SELECT COUNT(*) FROM matched_controls").fetchone()[0],
        "xml_scanned": recon_doc["total_xml_scanned"],
        "meta_reconstructed": len(recons),
        "meta_retraction_affected": sum(1 for r in recons if r["retracted_rows_in_table"] > 0),
        "meta_eoc_affected": sum(1 for r in recons if r["eoc_rows_in_table"] > 0),
        "meta_cites_rw_anywhere": sum(1 for r in recons if r["article_cites_rw_count"] > 0),
        "meta_exact_pool_match": recon_doc["exact_pool_match_count"],
        "meta_close_pool_match": recon_doc["close_pool_match_count"],
    }

    mc_rows = con.execute("SELECT g1_oa_id, g0_oa_id, g2_total, g2_omit_g0, g2_omit_ctrl FROM matched_controls").fetchall()
    mc_post_rows = con.execute("""
        SELECT mc.g1_oa_id, mc.g0_oa_id, mc.g2_total, mc.g2_omit_g0, mc.g2_omit_ctrl
        FROM matched_controls mc
        JOIN g1_reviews g1 ON mc.g1_oa_id = g1.g1_oa_id AND mc.g0_oa_id = g1.g0_oa_id
        WHERE g1.g0_retraction_date IS NOT NULL AND g1.g0_retraction_date != ''
          AND g1.g1_pub_date IS NOT NULL AND g1.g1_pub_date != ''
          AND g1.g1_pub_date >= g1.g0_retraction_date
    """).fetchall()
    con.close()

    # Affected pool (strictly retracted primary study rows in table)
    ret_recons = [r for r in recons if r["retracted_rows_in_table"] > 0 and r.get("counterfactual_remove_retracted")]
    eoc_recons = [r for r in recons if (r["retracted_rows_in_table"] > 0 or r["eoc_rows_in_table"] > 0) and r.get("counterfactual_remove_retracted_and_eoc")]

    def _clopper_pearson(k: int, n: int, alpha: float = 0.05) -> list[float]:
        if n <= 0:
            return [0.0, 0.0]
        lo = 0.0 if k == 0 else float(stats.beta.ppf(alpha / 2.0, k, n - k + 1))
        hi = 1.0 if k == n else float(stats.beta.ppf(1.0 - alpha / 2.0, k + 1, n - k))
        return [round(lo, 5), round(hi, 5)]

    hypotheses: list[dict[str, Any]] = []

    # ── H_B1: Post-notice G1 substantive/quantitative incorporation of retracted G0 ──
    # Strictly separate post-notice subset vs full RW-citing table-inclusion rate
    citing_rw = [r for r in recons if r["article_cites_rw_count"] > 0]
    rw_post_pool = [
        r for r in ret_recons
        if any(
            s["retraction_status"] == "retracted"
            and s.get("retraction_date")
            and (r.get("pub_date") or "")[:10] >= s["retraction_date"][:10]
            for s in r["studies"]
        )
    ]
    rw_pre_pool = [r for r in ret_recons if r not in rw_post_pool]
    unique_ret_dois_in_recons = {
        s["doi"] for r in ret_recons for s in r["studies"]
        if s["retraction_status"] == "retracted" and s.get("doi")
    }
    k_b1 = len(rw_post_pool)
    n_b1_all = len(citing_rw)
    rate_b1_post = k_b1 / n_b1_all if n_b1_all else 0.0
    rate_b1_any = len(ret_recons) / n_b1_all if n_b1_all else 0.0
    p_b1 = float(stats.binomtest(k_b1, n_b1_all, p=0.10, alternative="greater").pvalue) if n_b1_all else 1.0
    hypotheses.append({
        "id": "H_B1",
        "title": "Post-notice G1 reviews incorporate retracted G0 quantitatively (beyond passing mention)",
        "n_obs": n_b1_all,
        "events": k_b1,
        "estimate": round(rate_b1_post, 5),
        "ci_95": _clopper_pearson(k_b1, n_b1_all),
        "threshold": 0.10,
        "raw_p": p_b1,
        "effect_threshold_met": rate_b1_post >= 0.10 and n_b1_all >= 5,
        "observed_summary": (
            f"Strictly post-notice: {k_b1}/{n_b1_all} ({100*rate_b1_post:.2f}%) RW-citing reconstructed syntheses "
            f"quantitatively pool >=1 already-retracted row; all-timing (incl. {len(rw_pre_pool)} pre-notice): "
            f"{len(ret_recons)}/{n_b1_all} ({100*rate_b1_any:.2f}%), {len(unique_ret_dois_in_recons)} unique retracted DOIs."
        ),
        "method": "Exact binomial test (Clopper-Pearson CI) over strictly post-notice table inclusions vs H0: p <= 0.10.",
        "sensitivity_all_timing": {
            "events": len(ret_recons),
            "n_obs": n_b1_all,
            "rate": round(rate_b1_any, 5),
            "unique_retracted_dois": len(unique_ret_dois_in_recons),
        },
    })

    # ── H_B2: Material pooled estimate shift (|rel|>=10% or |abs|>=0.10) on removing retracted studies ──
    # Note: compare_counterfactual().conclusion_materially_changed also triggers on |ΔI²|>=15 pp (tracked in H_B3).
    k_b2 = sum(
        1 for r in ret_recons
        if abs(r["counterfactual_remove_retracted"]["relative_effect_change_pct"]) >= 10.0
        or abs(r["counterfactual_remove_retracted"]["abs_effect_change"]) >= 0.10
    )
    k_b2_abs_only = sum(
        1 for r in ret_recons
        if abs(r["counterfactual_remove_retracted"]["abs_effect_change"]) >= 0.10
    )
    n_b2 = len(ret_recons)
    rate_b2 = k_b2 / n_b2 if n_b2 else 0.0
    p_b2 = float(stats.binomtest(k_b2, n_b2, p=0.15, alternative="greater").pvalue) if n_b2 else 1.0
    eoc_shift = sum(
        1 for r in eoc_recons
        if abs(r["counterfactual_remove_retracted_and_eoc"]["relative_effect_change_pct"]) >= 10.0
        or abs(r["counterfactual_remove_retracted_and_eoc"]["abs_effect_change"]) >= 0.10
    )
    hypotheses.append({
        "id": "H_B2",
        "title": "Retracted studies materially shift pooled estimates (|rel|>=10% or |abs|>=0.10 REML)",
        "n_obs": n_b2,
        "events": k_b2,
        "estimate": round(rate_b2, 5),
        "ci_95": _clopper_pearson(k_b2, n_b2),
        "threshold": 0.15,
        "raw_p": p_b2,
        "effect_threshold_met": rate_b2 >= 0.15 and n_b2 >= 5,
        "observed_summary": (
            f"{k_b2}/{n_b2} ({100*rate_b2:.2f}%) retraction-affected syntheses shift >=10% relative or >=0.10 log/SMD units "
            f"under REML (|abs|>=0.10 alone: {k_b2_abs_only}/{n_b2}; incl. EoC: {eoc_shift}/{len(eoc_recons)}; "
            f"unique retracted DOIs: {len(unique_ret_dois_in_recons)})."
        ),
        "method": "Exact binomial test (Clopper-Pearson CI) vs H0: p <= 0.15 (REML); EoC & |ΔI²| sensitivity separated.",
    })

    # ── H_B3: Conclusion/interpretation flip (sig flip OR dir flip OR |delta I^2| >= 15 pp) ──
    sig_flips = sum(1 for r in ret_recons if r["counterfactual_remove_retracted"]["ci_crosses_null_flip"])
    dir_flips = sum(1 for r in ret_recons if r["counterfactual_remove_retracted"]["direction_reversal"])
    i2_shifts = sum(1 for r in ret_recons if abs(r["counterfactual_remove_retracted"]["delta_i2"]) >= 15.0)
    k_b3 = sum(
        1 for r in ret_recons
        if r["counterfactual_remove_retracted"]["ci_crosses_null_flip"]
        or r["counterfactual_remove_retracted"]["direction_reversal"]
        or abs(r["counterfactual_remove_retracted"]["delta_i2"]) >= 15.0
    )
    n_b3 = len(ret_recons)
    rate_b3 = k_b3 / n_b3 if n_b3 else 0.0
    p_b3 = float(stats.binomtest(k_b3, n_b3, p=0.10, alternative="greater").pvalue) if n_b3 else 1.0
    hypotheses.append({
        "id": "H_B3",
        "title": "Removing retracted studies flips significance, direction, or heterogeneity (|ΔI²|>=15 pp)",
        "n_obs": n_b3,
        "events": k_b3,
        "estimate": round(rate_b3, 5),
        "ci_95": _clopper_pearson(k_b3, n_b3),
        "threshold": 0.10,
        "raw_p": p_b3,
        "effect_threshold_met": rate_b3 >= 0.10 and n_b3 >= 5,
        "observed_summary": f"{k_b3}/{n_b3} ({100*rate_b3:.2f}%): sig_flip={sig_flips}, dir_flip={dir_flips}, |ΔI²|>=15pp={i2_shifts}.",
        "method": "Exact binomial test (Clopper-Pearson CI) vs H0: p <= 0.10 (REML).",
    })

    # ── H_B4: Retracted vs matched nonretracted primary omission rate (paired cluster permutation) ──
    diffs_b4 = np.array([(r[3] / r[2]) - (r[4] / r[2]) for r in mc_rows if r[2] > 0], dtype=float)
    unique_mc_seeds = len({r[1] for r in mc_rows if r[2] > 0})
    tot_g2_b4 = sum(r[2] for r in mc_rows)
    tot_omit_g0 = sum(r[3] for r in mc_rows)
    tot_omit_ctrl = sum(r[4] for r in mc_rows)
    mean_g0_b4 = float(np.mean([r[3] / r[2] for r in mc_rows if r[2] > 0])) if len(diffs_b4) else 0.0
    mean_ctrl_b4 = float(np.mean([r[4] / r[2] for r in mc_rows if r[2] > 0])) if len(diffs_b4) else 0.0
    obs_diff_b4 = float(np.mean(diffs_b4)) if len(diffs_b4) else 0.0
    if len(diffs_b4) >= 2:
        signs = rng.choice([-1.0, 1.0], size=(B_PERM, len(diffs_b4)))
        perm_means = np.mean(signs * diffs_b4, axis=1)
        p_b4 = float((np.sum(np.abs(perm_means) >= abs(obs_diff_b4)) + 1.0) / (B_PERM + 1.0))
    else:
        p_b4 = 1.0
    hypotheses.append({
        "id": "H_B4",
        "title": "Indirect omission rate differs between retracted vs matched nonretracted primaries",
        "n_obs": len(diffs_b4),
        "events": int(tot_omit_g0),
        "estimate": round(obs_diff_b4, 5),
        "threshold": 0.05,
        "raw_p": p_b4,
        "effect_threshold_met": abs(obs_diff_b4) >= 0.05,
        "observed_summary": (
            f"K={len(diffs_b4)} G1 pairs ({unique_mc_seeds} unique seeds, {tot_g2_b4} G2 pairs; "
            f"{len(mc_post_rows)} post-notice, {len(diffs_b4) - len(mc_post_rows)} pre-notice): "
            f"cluster-mean retracted omit={100*mean_g0_b4:.2f}% vs control={100*mean_ctrl_b4:.2f}% (diff={100*obs_diff_b4:+.2f} pp); "
            f"pooled {tot_omit_g0}/{tot_g2_b4} ({100*tot_omit_g0/max(1,tot_g2_b4):.2f}%) vs {tot_omit_ctrl}/{tot_g2_b4} ({100*tot_omit_ctrl/max(1,tot_g2_b4):.2f}%)."
        ),
        "method": f"Two-sided paired cluster sign-flip permutation test on cluster-mean diffs (B={B_PERM}).",
    })

    # ── H_B5: Explicit retraction awareness attenuates quantitative inclusion/reliance ──
    aware_yes_ret_in = sum(1 for r in citing_rw if r["mentions_retraction_fulltext"] and r["retracted_rows_in_table"] > 0)
    aware_yes_ret_out = sum(1 for r in citing_rw if r["mentions_retraction_fulltext"] and r["retracted_rows_in_table"] == 0)
    aware_no_ret_in = sum(1 for r in citing_rw if not r["mentions_retraction_fulltext"] and r["retracted_rows_in_table"] > 0)
    aware_no_ret_out = sum(1 for r in citing_rw if not r["mentions_retraction_fulltext"] and r["retracted_rows_in_table"] == 0)
    n_aw_y = aware_yes_ret_in + aware_yes_ret_out
    n_aw_n = aware_no_ret_in + aware_no_ret_out
    r_aw_y = aware_yes_ret_in / n_aw_y if n_aw_y else 0.0
    r_aw_n = aware_no_ret_in / n_aw_n if n_aw_n else 0.0
    diff_b5 = r_aw_n - r_aw_y  # positive = awareness reduces pooling of retracted study
    if n_aw_y > 0 and n_aw_n > 0:
        _or5, p_b5 = stats.fisher_exact([[aware_yes_ret_in, aware_yes_ret_out], [aware_no_ret_in, aware_no_ret_out]])
        p_b5 = float(p_b5)
    else:
        p_b5 = 1.0
    hypotheses.append({
        "id": "H_B5",
        "title": "Explicit full-text retraction awareness attenuates quantitative pooling of retracted rows",
        "n_obs": len(citing_rw),
        "events": aware_yes_ret_in + aware_no_ret_in,
        "underpowered_zero_events": bool(n_aw_y < 2 or n_aw_n < 2 or (aware_yes_ret_in + aware_no_ret_in == 0)),
        "estimate": round(diff_b5, 5),
        "threshold": 0.15,
        "raw_p": p_b5,
        "effect_threshold_met": diff_b5 >= 0.15 and n_aw_y >= 2 and n_aw_n >= 2,
        "observed_summary": f"Aware={aware_yes_ret_in}/{n_aw_y} ({100*r_aw_y:.1f}%) vs Unaware={aware_no_ret_in}/{n_aw_n} ({100*r_aw_n:.1f}%) pool retracted row; attenuation={100*diff_b5:+.1f} pp (unstratified Fisher exact; underpowered/zero events).",
        "method": "Two-sided unstratified Fisher exact test across RW-citing reconstructed meta-analyses.",
    })

    # ── H_B6: Shared cohorts/clusters inflate apparent independent evidence (N/S >= 1.50 & CI expansion) ──
    ns_ratios = np.array([r["inflation_n_over_s"] for r in recons], dtype=float)
    ci_exp = np.array([r["ci_expand_pct_nngls_vs_reml"] for r in recons], dtype=float)
    med_ns = float(np.median(ns_ratios)) if len(ns_ratios) else 1.0
    n_inflated = int(np.sum(ns_ratios > 1.0))
    n_ci_exp10 = int(np.sum(ci_exp >= 10.0))
    p_b6 = float(stats.binomtest(int(np.sum(ns_ratios >= 1.50)), len(ns_ratios), p=0.5, alternative="greater").pvalue) if len(ns_ratios) else 1.0
    p_b6_ci = (
        float(stats.wilcoxon(ci_exp, alternative="greater").pvalue)
        if len(ci_exp) >= 5 and np.any(ci_exp > 0)
        else 1.0
    )
    hypotheses.append({
        "id": "H_B6",
        "title": "Shared-cohort/author-year clustering inflates apparent independent evidence (median N/S >= 1.50)",
        "n_obs": len(ns_ratios),
        "events": int(np.sum(ns_ratios >= 1.50)),
        "estimate": round(med_ns, 4),
        "threshold": 1.50,
        "raw_p": p_b6,
        "effect_threshold_met": med_ns >= 1.50,
        "observed_summary": (
            f"Across {len(recons)} real meta-analyses: median N/S={med_ns:.3f}x, {n_inflated}/{len(recons)} have >=1 repeated cluster, "
            f"{n_ci_exp10}/{len(recons)} expand CI >=10% under NN-GLS-RE (rho=0.60; Wilcoxon p={p_b6_ci:.3g}); mean N/S={float(np.mean(ns_ratios)):.3f}x."
        ),
        "method": "One-sided exact sign test on N/S >= 1.50 across reconstructed syntheses (CI-expansion Wilcoxon reported as secondary).",
    })

    # ── H_B7: Preregistered dependency features beat citations+k predicting LOO fragility ──
    # Strictly preregistered dependency features ONLY (excludes |theta|/se which is a test-statistic proxy).
    y_frag = np.array([1 if r["any_loo_flip"] else 0 for r in recons], dtype=int)
    X_base = np.array([[r["k_studies"], math.log1p(max(0, r["article_cites_rw_count"]))] for r in recons], dtype=float)
    X_dep = np.array([
        [
            r["top1_weight_pct_reml"],
            r["baseline"]["REML"]["i2"],
            r["inflation_n_over_s"],
            r["baseline"]["REML"]["n_eff_weights"],
        ]
        for r in recons
    ], dtype=float)
    X_dep_with_z = np.column_stack([
        X_dep,
        np.array([abs(r["baseline"]["REML"]["theta"]) / max(r["baseline"]["REML"]["se"], 1e-6) for r in recons], dtype=float),
    ])
    if len(np.unique(y_frag)) == 2 and len(y_frag) >= 20:
        oof_base = _fit_logreg_cv(X_base, y_frag, n_folds=5, seed=SEED)
        oof_dep = _fit_logreg_cv(X_dep, y_frag, n_folds=5, seed=SEED)
        oof_dep_z = _fit_logreg_cv(X_dep_with_z, y_frag, n_folds=5, seed=SEED)
        auc_base = _auroc(y_frag, oof_base)
        auc_dep = _auroc(y_frag, oof_dep)
        auc_dep_z = _auroc(y_frag, oof_dep_z)
        delta_auc = auc_dep - auc_base
        # Paired bootstrap over static out-of-fold predictions on ΔAUROC
        boot_d = []
        for _ in range(B_PERM):
            idx = rng.integers(0, len(y_frag), size=len(y_frag))
            if len(np.unique(y_frag[idx])) < 2:
                continue
            boot_d.append(_auroc(y_frag[idx], oof_dep[idx]) - _auroc(y_frag[idx], oof_base[idx]))
        p_b7 = float((sum(1 for d in boot_d if d <= 0.0) + 1.0) / (len(boot_d) + 1.0)) if boot_d else 1.0
    else:
        auc_base = auc_dep = auc_dep_z = 0.5
        delta_auc = 0.0
        p_b7 = 1.0
    hypotheses.append({
        "id": "H_B7",
        "title": "Evidence-dependency features predict LOO conclusion flips better than k + citation count (ΔAUROC >= 0.10)",
        "n_obs": len(y_frag),
        "events": int(np.sum(y_frag)),
        "estimate": round(delta_auc, 5),
        "threshold": 0.10,
        "raw_p": p_b7,
        "effect_threshold_met": delta_auc >= 0.10,
        "observed_summary": (
            f"5-fold CV over {len(y_frag)} real meta-analyses ({int(np.sum(y_frag))} LOO-fragile): "
            f"Preregistered Dependency AUROC={auc_dep:.4f} vs Baseline AUROC={auc_base:.4f} (ΔAUROC={delta_auc:+.4f}). "
            f"Non-preregistered sensitivity (+|z|): AUROC={auc_dep_z:.4f}."
        ),
        "method": f"Stratified 5-fold CV L2 logistic regression on preregistered dependency features only; paired bootstrap over static OOF predictions (B={B_PERM}).",
    })

    # ── H_B8: Adaptive top-weight/structural triage beats best simple heuristic under variable inspection cost ──
    if len(recons) >= 10 and np.sum(y_frag) >= 3:
        costs = np.array([2.0 + 0.25 * r["k_studies"] for r in recons], dtype=float)

        def _cost_curve_auc(order: np.ndarray) -> float:
            cum_c = np.cumsum(costs[order]) / np.sum(costs)
            cum_f = np.cumsum(y_frag[order]) / np.sum(y_frag)
            return float(np.trapezoid(cum_f, cum_c))

        ord_dep = np.argsort(-np.array([r["top1_weight_pct_reml"] / (2.0 + 0.25 * r["k_studies"]) for r in recons]))
        ord_cheap = np.argsort(costs)
        ord_k = np.argsort(-np.array([r["k_studies"] for r in recons]))
        auc_triage_dep = _cost_curve_auc(ord_dep)
        auc_triage_cheap = _cost_curve_auc(ord_cheap)
        auc_triage_k = _cost_curve_auc(ord_k)
        best_simple_auc = max(auc_triage_cheap, auc_triage_k)
        best_simple_ord = ord_cheap if auc_triage_cheap >= auc_triage_k else ord_k
        rand_aucs = np.array([_cost_curve_auc(rng.permutation(len(recons))) for _ in range(B_PERM)])
        auc_rand = float(np.mean(rand_aucs))
        gain_vs_best_simple = auc_triage_dep - best_simple_auc
        gain_vs_rand = auc_triage_dep - auc_rand
        # Paired bootstrap vs BEST SIMPLE heuristic (matching preregistered null!)
        boot_d8 = []
        for _ in range(B_PERM):
            idx = rng.integers(0, len(recons), size=len(recons))
            y_b, c_b = y_frag[idx], costs[idx]
            if np.sum(y_b) == 0:
                continue
            sc_d = np.array([recons[i]["top1_weight_pct_reml"] / c_b[pos] for pos, i in enumerate(idx)])
            od = np.argsort(-sc_d)
            oc = np.argsort(c_b)
            ok = np.argsort(-np.array([recons[i]["k_studies"] for i in idx]))
            ad = float(np.trapezoid(np.cumsum(y_b[od]) / np.sum(y_b), np.cumsum(c_b[od]) / np.sum(c_b)))
            ac = float(np.trapezoid(np.cumsum(y_b[oc]) / np.sum(y_b), np.cumsum(c_b[oc]) / np.sum(c_b)))
            ak = float(np.trapezoid(np.cumsum(y_b[ok]) / np.sum(y_b), np.cumsum(c_b[ok]) / np.sum(c_b)))
            boot_d8.append(ad - max(ac, ak))
        p_b8_vs_best_simple = float((sum(1 for d in boot_d8 if d <= 0.0) + 1.0) / (len(boot_d8) + 1.0)) if boot_d8 else 1.0
        p_b8_vs_rand = float((np.sum(rand_aucs >= auc_triage_dep) + 1.0) / (B_PERM + 1.0))
    else:
        auc_triage_dep = auc_triage_cheap = auc_triage_k = auc_rand = 0.5
        gain_vs_best_simple = gain_vs_rand = 0.0
        p_b8_vs_best_simple = p_b8_vs_rand = 1.0
    hypotheses.append({
        "id": "H_B8",
        "title": "Structure/cost-aware triage beats best simple heuristic by >= 0.10 cost-normalized AUC",
        "n_obs": len(recons),
        "estimate": round(gain_vs_best_simple, 5),
        "threshold": 0.10,
        "raw_p": p_b8_vs_best_simple,
        "effect_threshold_met": gain_vs_best_simple >= 0.10,
        "observed_summary": (
            f"Cost-AUC: Adaptive={auc_triage_dep:.4f} vs Cheapest={auc_triage_cheap:.4f} vs Largest-k={auc_triage_k:.4f} "
            f"vs Random={auc_rand:.4f}; Δ vs best simple={gain_vs_best_simple:+.4f} (boot p={p_b8_vs_best_simple:.4g}), "
            f"Δ vs random={gain_vs_rand:+.4f} (perm p={p_b8_vs_rand:.4g})."
        ),
        "method": f"Cost-normalized cumulative fragility AUC; paired bootstrap vs best simple heuristic (B={B_PERM}).",
    })

    # ── H_B9: Attenuation of naive flagged rate after temporal ordering + semantics + matched controls ──
    # Unadjusted naive v0.11.0 flagged indirect rate = 148/150 (98.67%)
    naive_rate = audit_v011["axis_a_matched_controls"]["retracted_omit_rate"]
    # Consistent cluster-mean excess over matched controls for BOTH point estimate and bootstrap
    arr_g0 = np.array([r[3] / r[2] for r in mc_rows if r[2] > 0], dtype=float)
    arr_ct = np.array([r[4] / r[2] for r in mc_rows if r[2] > 0], dtype=float)
    excess_over_ctrl = max(0.0, float(np.mean(arr_g0) - np.mean(arr_ct))) if len(arr_g0) else 0.0
    # Fraction of dated G1 reviews in DuckDB that were pre-notice (EMPTY STRINGS EXCLUDED!)
    dated_total = counts["g1_pre_notice"] + counts["g1_post_notice"]
    g1_pre_frac = counts["g1_pre_notice"] / max(1, dated_total)
    adj_rate = (1.0 - g1_pre_frac) * excess_over_ctrl
    attenuation = (naive_rate - adj_rate) / max(naive_rate, 1e-12)
    # Sensitivity restricted strictly to post-notice matched-control clusters
    arr_g0_p = np.array([r[3] / r[2] for r in mc_post_rows if r[2] > 0], dtype=float)
    arr_ct_p = np.array([r[4] / r[2] for r in mc_post_rows if r[2] > 0], dtype=float)
    post_excess = max(0.0, float(np.mean(arr_g0_p) - np.mean(arr_ct_p))) if len(arr_g0_p) else 0.0
    post_att = (naive_rate - post_excess) / max(naive_rate, 1e-12)
    boot_att = []
    if len(arr_g0) >= 2:
        for _ in range(B_PERM):
            idx = rng.integers(0, len(arr_g0), size=len(arr_g0))
            ex = max(0.0, float(np.mean(arr_g0[idx]) - np.mean(arr_ct[idx])))
            boot_att.append((naive_rate - (1.0 - g1_pre_frac) * ex) / max(naive_rate, 1e-12))
        p_b9 = float((sum(1 for x in boot_att if x <= 0.50) + 1.0) / (len(boot_att) + 1.0))
        ci_b9 = [round(float(np.percentile(boot_att, 2.5)), 5), round(float(np.percentile(boot_att, 97.5)), 5)]
    else:
        p_b9 = 1.0
        ci_b9 = [0.0, 0.0]
    hypotheses.append({
        "id": "H_B9",
        "title": "Apparent contamination attenuates >= 50% after temporal ordering + semantics + controls",
        "n_obs": len(arr_g0),
        "estimate": round(attenuation, 5),
        "ci_95": ci_b9,
        "threshold": 0.50,
        "raw_p": p_b9,
        "effect_threshold_met": attenuation >= 0.50,
        "observed_summary": (
            f"Naive v0.11.0 flagged={100*naive_rate:.2f}% -> adjusted post-notice excess over control={100*adj_rate:.2f}% "
            f"(dated G1 pre-notice={counts['g1_pre_notice']}/{dated_total} = {100*g1_pre_frac:.1f}%, "
            f"undated excluded={counts['g1_unknown_notice_date']}, cluster-mean excess={100*excess_over_ctrl:.2f} pp); "
            f"attenuation={100*attenuation:.2f}%. Strictly post-notice K={len(arr_g0_p)}: excess={100*post_excess:.2f} pp, attenuation={100*post_att:.2f}%."
        ),
        "method": f"Cluster bootstrap (B={B_PERM}) over matched G1 control clusters (consistent cluster-mean estimator) vs H0: attenuation <= 0.50.",
    })

    # ── H_B10: Consequential table/cohort dependencies missed by abstract-only/direct-reference screening ──
    missed_by_abstract = sum(
        1 for r in recons
        if (r["retracted_rows_in_table"] > 0 and not r["mentions_retraction_abstract"])
        or (r["inflation_n_over_s"] >= 1.50 and r["ci_expand_pct_nngls_vs_reml"] >= 10.0)
    )
    n_b10 = len(recons)
    rate_b10 = missed_by_abstract / max(1, n_b10)
    p_b10 = float(stats.binomtest(missed_by_abstract, n_b10, p=0.10, alternative="greater").pvalue) if n_b10 else 1.0
    hypotheses.append({
        "id": "H_B10",
        "title": "EstCheck detects consequential table/cohort dependencies missed by abstract-only screening (>=10%)",
        "n_obs": n_b10,
        "events": missed_by_abstract,
        "estimate": round(rate_b10, 5),
        "ci_95": _clopper_pearson(missed_by_abstract, n_b10),
        "threshold": 0.10,
        "raw_p": p_b10,
        "effect_threshold_met": rate_b10 >= 0.10,
        "observed_summary": f"{missed_by_abstract}/{n_b10} ({100*rate_b10:.2f}%) syntheses harbor retracted table rows undisclosed in abstracts OR repeated-cohort clustering inflating CIs >=10%.",
        "method": "Exact binomial test (Clopper-Pearson CI) vs H0: recovery <= 0.10 across all reconstructed syntheses.",
    })

    # Apply BH-FDR across all 10 confirmatory hypotheses
    qvals = _bh_adjust([h["raw_p"] for h in hypotheses])
    verdict_counts: dict[str, int] = {}
    for h, q in zip(hypotheses, qvals):
        h["bh_q"] = q
        h["raw_p_display"] = f"{h['raw_p']:.3e}" if h["raw_p"] < 0.001 else f"{h['raw_p']:.6f}"
        h["bh_q_display"] = f"{q:.3e}" if q < 0.001 else f"{q:.6f}"
        h["verdict"] = "INCONCLUSIVE" if h.get("underpowered_zero_events") else _verdict(h["raw_p"], q, h["effect_threshold_met"], h["n_obs"])
        verdict_counts[h["verdict"]] = verdict_counts.get(h["verdict"], 0) + 1

    # Format final JSON artifacts
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    research_out = {
        "schema_version": "estcheck.aletheia_ii.research.v1",
        "generated_at_utc": now,
        "preregistration_tsa_timestamp_utc": "2026-12-26T23:07:31Z",
        "preregistration_sha256": "51a1bff380233f04815b8c4368f51c87392969520a6caa905c017a619e0a0607",
        "alpha_fdr": ALPHA_FDR,
        "permutation_replicates": B_PERM,
        "random_seed": SEED,
        "corpus_totals": counts,
        "verdict_counts": verdict_counts,
        "hypotheses": hypotheses,
        "v011_audit_headline": {
            "retracted_omit_rate": audit_v011["axis_a_matched_controls"]["retracted_omit_rate"],
            "matched_control_omit_rate": audit_v011["axis_a_matched_controls"]["matched_control_omit_rate"],
            "risk_difference_pp": audit_v011["axis_a_matched_controls"]["risk_difference_pp"],
            "fisher_p": audit_v011["axis_a_matched_controls"]["fisher_exact_p"],
            "g1_pre_notice_count": audit_v011["axis_b_temporal_ordering"]["buckets"].get("before_notice", 0),
            "h_a4_deff": audit_v011["axis_c_clustering_inference"]["h_a4_indirect_chains"]["deff"],
            "h_a4_n_eff": audit_v011["axis_c_clustering_inference"]["h_a4_indirect_chains"]["n_eff"],
        },
    }
    (REPO_ROOT / "site/data/aletheia_ii_research.json").write_text(json.dumps(research_out, indent=2))
    (RECEIPTS_DIR / "09_HYPOTHESES_HB1_HB10_RESULTS.json").write_text(json.dumps(research_out, indent=2))

    # Write 07_CORPUS_AND_LINEAGE_REPORT.md
    (RECEIPTS_DIR / "07_CORPUS_AND_LINEAGE_REPORT.md").write_text(
        f"""# 07 — Real-World Corpus Expansion & Claim-Level Lineage Report

- **Generated UTC:** `{now}`
- **Pre-acquisition Sectigo RFC 3161 TSA:** `2026-12-26T23:07:31Z` (strictly prior to ingestion)
- **Retraction Watch CSV notices (deduplicated, `<= 2026-12-25`):** `{counts['rw_notices']:,}` (`{counts['rw_retractions']:,}` retractions, `{counts['rw_eocs']:,}` expressions of concern)
- **Resolved high-impact OpenAlex seeds:** `{counts['oa_seeds']:,}`
- **Candidate G1 reviews/meta-analyses:** `{counts['g1_reviews']:,}` (`{counts['g1_post_notice']:,}` post-notice, `{counts['g1_pre_notice']:,}` pre-notice)
- **Downstream G2 citation edges:** `{counts['g2_edges']:,}`
- **Broader `referenced_works` relationships:** `{counts['broader_ref_edges']:,}`
- **Matched nonretracted G1 primary-control pairs:** `{counts['matched_controls']:,}`
- **PMC OA JATS XML articles scanned:** `{counts['xml_scanned']:,}`
"""
    )

    # Write 08_COUNTERFACTUAL_RECONSTRUCTIONS.md
    top_rows = []
    for r in recons[:15]:
        cf = r.get("counterfactual_remove_retracted")
        cf_str = (
            f"Δ={cf['relative_effect_change_pct']:+.1f}%, flip={cf['ci_crosses_null_flip'] or cf['direction_reversal']}, ΔI²={cf['delta_i2']:+.1f}"
            if cf else "no retracted row"
        )
        top_rows.append(
            f"| `{r['pmcid']}` | {r['scale']} | {r['k_studies']} | {r['s_clusters']} | {r['retracted_rows_in_table']} | `{r['repro_status']}` | {cf_str} |"
        )
    (RECEIPTS_DIR / "08_COUNTERFACTUAL_RECONSTRUCTIONS.md").write_text(
        f"""# 08 — Counterfactual Meta-Analysis Reconstructions Summary

- **Total real PMC XML meta-analyses reconstructed:** **`{counts['meta_reconstructed']}`**
- **Pool A (retracted row directly inside `<table-wrap>`):** `{counts['meta_retraction_affected']}` (EoC rows: `{counts['meta_eoc_affected']}`)
- **RW-citing meta-analyses reconstructed:** `{counts['meta_cites_rw_anywhere']}`
- **Reported pooled estimate reproduction:** `EXACT_WITHIN_TOL = {counts['meta_exact_pool_match']}`, `CLOSE_APPROX = {counts['meta_close_pool_match']}`
- **Material shift on retraction removal:** `{recon_doc['material_change_on_ret_removal']}` (sig/direction flip: `{recon_doc['sig_or_dir_flip_on_ret_removal']}`)

| PMCID | Scale | Studies (k) | Clusters (S) | Retracted Rows | Pool Match | Counterfactual Removal (REML) |
|---|---|---|---|---|---|---|
""" + "\n".join(top_rows) + "\n"
    )

    print("[synthesize] Verdict counts:", verdict_counts)
    for h in hypotheses:
        print(f"  {h['id']}: {h['verdict']} (p={h['raw_p_display']}, q={h['bh_q_display']}) | {h['observed_summary']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
