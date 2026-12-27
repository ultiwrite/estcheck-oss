# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""16-Scenario Adversarial Simulation Benchmark v2 (Project ANANKE, v0.14.0).

Tests FE, DL, REML, HKSJ, and CR2-RVE (Satterthwaite df) across 16 DGP scenarios
and alpha in {0.01, 0.05, 0.10} for Type I error, 95% coverage, bias, and RMSE.
Supports confirmatory hypothesis H_AK10.
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np
from scipy import stats

from estcheck.aletheia.ananke.empirical_dependence import fit_cr2_rve


def _fit_reml_fast(yi: np.ndarray, vi: np.ndarray) -> tuple[float, float, float]:
    from scipy import optimize

    def neg_reml_ll(t2: float) -> float:
        w = 1.0 / (vi + t2)
        sw = float(np.sum(w))
        mu = float(np.sum(w * yi) / sw)
        return 0.5 * (float(np.sum(np.log(vi + t2))) + math.log(sw) + float(np.sum(w * (yi - mu) ** 2)))

    hi = max(1.0, float(np.var(yi)) * 10.0)
    res = optimize.minimize_scalar(neg_reml_ll, bounds=(0.0, hi), method="bounded", options={"xatol": 1e-6})
    t2 = float(res.x) if res.success else 0.0
    if neg_reml_ll(0.0) <= neg_reml_ll(t2):
        t2 = 0.0
    w = 1.0 / (vi + t2)
    sw = float(np.sum(w))
    return float(np.sum(w * yi) / sw), math.sqrt(1.0 / sw), t2


def _sim_estimators_once(
    yi: np.ndarray,
    vi: np.ndarray,
    cids: list[str],
    alphas: tuple[float, ...] = (0.01, 0.05, 0.10),
) -> dict[str, dict[str, Any]]:
    k = len(yi)
    w0 = 1.0 / vi
    sw0 = float(np.sum(w0))
    th_fe = float(np.sum(w0 * yi) / sw0)
    se_fe = math.sqrt(1.0 / sw0)
    q = float(np.sum(w0 * (yi - th_fe) ** 2))
    c_dl = sw0 - float(np.sum(w0 * w0)) / sw0
    t2_dl = max(0.0, (q - (k - 1)) / c_dl) if c_dl > 1e-18 else 0.0

    w_dl = 1.0 / (vi + t2_dl)
    sw_dl = float(np.sum(w_dl))
    th_dl = float(np.sum(w_dl * yi) / sw_dl)
    se_dl = math.sqrt(1.0 / sw_dl)

    th_reml, se_reml, t2_reml = _fit_reml_fast(yi, vi)

    # Modified HKSJ (Knapp-Hartung with q_hk >= 1 floor, df = k - 1)
    q_hk = float(np.sum(w_dl * (yi - th_dl) ** 2)) / max(k - 1, 1)
    se_hksj = math.sqrt(max(1.0, q_hk) / sw_dl)
    # 2-level cluster-aware CR2-RVE using REML tau2
    cr2 = fit_cr2_rve(yi, vi, cids, working_rho=0.5, tau2=t2_reml, alpha=0.05)

    out: dict[str, dict[str, Any]] = {}
    for name, th, se, df in [
        ("FE", th_fe, se_fe, None),
        ("DL", th_dl, se_dl, None),
        ("REML", th_reml, se_reml, None),
        ("HKSJ", th_dl, se_hksj, max(k - 1, 1)),
        ("CR2-RVE", cr2["theta"], cr2["se"], cr2["df_satterthwaite"]),
    ]:
        p = float(2.0 * (stats.norm.sf(abs(th) / max(se, 1e-12)) if df is None else stats.t.sf(abs(th) / max(se, 1e-12), df=df)))
        out[name] = {
            "theta": th,
            "se": se,
            "df": df,
            "p": p,
            "reject": {str(a): (p < a) for a in alphas},
        }
    return out


def _generate_scenario_sample(rng: np.random.Generator, spec: dict[str, Any]) -> tuple[np.ndarray, np.ndarray, list[str], float]:
    """Generate one meta-analysis sample (yi, vi, cluster_ids, true_mu)."""
    true_mu = float(spec.get("true_mu", 0.0))
    m_clusters = int(spec.get("m_clusters", 12))
    rep_per = int(spec.get("rep_per_cluster", 1))
    tau2_b = float(spec.get("tau2_b", 0.0))
    tau2_w = float(spec.get("tau2_w", 0.0))
    rho_err = float(spec.get("rho_err", 0.0))
    kind = spec.get("kind", "normal")

    yi_list: list[float] = []
    vi_list: list[float] = []
    cids: list[str] = []

    for g in range(m_clusters):
        r_g = rep_per if kind != "unbalanced_clusters" else (5 if g < 2 else 1)
        u_b = float(rng.normal(0.0, math.sqrt(tau2_b))) if tau2_b > 0 else 0.0
        if kind == "heavy_tail":
            u_b = float(rng.standard_t(3.0) * math.sqrt(max(tau2_b, 0.04) / 3.0))
        elif kind == "outlier_cluster" and g == 0:
            u_b = 1.6

        v_base = rng.uniform(0.02, 0.14, size=r_g)
        if kind == "small_study_effect":
            v_base = rng.uniform(0.01, 0.25, size=r_g)
        if kind == "tiny_vi_extreme":
            v_base[0] = 0.002 if g == 0 else v_base[0]

        cov = np.diag(v_base)
        if r_g > 1 and rho_err > 0:
            sd = np.sqrt(v_base)
            for i in range(r_g):
                for j in range(i + 1, r_g):
                    cov[i, j] = cov[j, i] = rho_err * sd[i] * sd[j]
        errs = rng.multivariate_normal(np.zeros(r_g), cov) if r_g > 1 else np.array([rng.normal(0.0, math.sqrt(v_base[0]))])
        w_eff = rng.normal(0.0, math.sqrt(tau2_w), size=r_g) if tau2_w > 0 else np.zeros(r_g)
        for j in range(r_g):
            y_val = true_mu + u_b + float(w_eff[j]) + float(errs[j])
            if kind == "small_study_effect":
                y_val += 0.55 * math.sqrt(v_base[j])
            if kind == "outcome_dependent_inclusion" and y_val < -0.15 and rng.random() < 0.70:
                continue
            yi_list.append(y_val)
            vi_list.append(float(v_base[j]))
            cids.append(f"c{g}")

    if kind == "wrong_cluster_merge":
        cids = [f"c{int(c[1:]) // 2}" for c in cids]
    elif kind == "wrong_cluster_split":
        cids = [f"uniq_{i}" for i in range(len(cids))]

    if len(yi_list) < 3:
        return _generate_scenario_sample(rng, {**spec, "kind": "normal"})
    return np.array(yi_list, dtype=float), np.array(vi_list, dtype=float), cids, true_mu


SCENARIOS_16: list[dict[str, Any]] = [
    {"id": "S01_null_homogeneous", "label": "Null homogeneous independent (k=12)", "true_mu": 0.0, "m_clusters": 12, "rep_per_cluster": 1, "tau2_b": 0.0, "rho_err": 0.0, "is_null": True},
    {"id": "S02_null_moderate_het", "label": "Null moderate heterogeneity (tau2=0.08)", "true_mu": 0.0, "m_clusters": 12, "rep_per_cluster": 1, "tau2_b": 0.08, "rho_err": 0.0, "is_null": True},
    {"id": "S03_null_high_het_small_k", "label": "Null high heterogeneity small k=6", "true_mu": 0.0, "m_clusters": 6, "rep_per_cluster": 1, "tau2_b": 0.25, "rho_err": 0.0, "is_null": True},
    {"id": "S04_null_cluster_rho05", "label": "Null clustered 10x3 (rho=0.50)", "true_mu": 0.0, "m_clusters": 10, "rep_per_cluster": 3, "tau2_b": 0.08, "tau2_w": 0.02, "rho_err": 0.50, "is_null": True},
    {"id": "S05_null_cluster_rho08", "label": "Null high-dep clustered 8x4 (rho=0.80)", "true_mu": 0.0, "m_clusters": 8, "rep_per_cluster": 4, "tau2_b": 0.10, "tau2_w": 0.01, "rho_err": 0.80, "is_null": True},
    {"id": "S06_null_unbalanced_clusters", "label": "Null unbalanced clusters (2x5 + 8x1)", "true_mu": 0.0, "m_clusters": 10, "kind": "unbalanced_clusters", "tau2_b": 0.08, "rho_err": 0.70, "is_null": True},
    {"id": "S07_null_heavy_tail_t3", "label": "Null heavy-tailed t(df=3) heterogeneity", "true_mu": 0.0, "m_clusters": 12, "rep_per_cluster": 2, "tau2_b": 0.10, "rho_err": 0.40, "kind": "heavy_tail", "is_null": True},
    {"id": "S08_null_outlier_cluster", "label": "Null single extreme outlier cluster", "true_mu": 0.0, "m_clusters": 10, "rep_per_cluster": 2, "tau2_b": 0.04, "rho_err": 0.40, "kind": "outlier_cluster", "is_null": True},
    {"id": "S09_null_tiny_vi_study", "label": "Null dominant ultra-precise study", "true_mu": 0.0, "m_clusters": 10, "rep_per_cluster": 2, "tau2_b": 0.08, "rho_err": 0.40, "kind": "tiny_vi_extreme", "is_null": True},
    {"id": "S10_null_small_study_bias", "label": "Null with small-study publication bias", "true_mu": 0.0, "m_clusters": 14, "rep_per_cluster": 1, "tau2_b": 0.04, "kind": "small_study_effect", "is_null": True},
    {"id": "S11_null_outcome_dep_sel", "label": "Null outcome-dependent inclusion", "true_mu": 0.0, "m_clusters": 14, "rep_per_cluster": 1, "tau2_b": 0.06, "kind": "outcome_dependent_inclusion", "is_null": True},
    {"id": "S12_null_missed_clustering", "label": "Null missed clustering (split labels)", "true_mu": 0.0, "m_clusters": 8, "rep_per_cluster": 3, "tau2_b": 0.12, "rho_err": 0.70, "kind": "wrong_cluster_split", "is_null": True},
    {"id": "S13_null_overmerged_clusters", "label": "Null over-merged clusters", "true_mu": 0.0, "m_clusters": 12, "rep_per_cluster": 2, "tau2_b": 0.08, "rho_err": 0.30, "kind": "wrong_cluster_merge", "is_null": True},
    {"id": "S14_alt_true_effect_indep", "label": "True effect mu=0.35 independent", "true_mu": 0.35, "m_clusters": 12, "rep_per_cluster": 1, "tau2_b": 0.06, "is_null": False},
    {"id": "S15_alt_true_effect_dep", "label": "True effect mu=0.35 clustered rho=0.6", "true_mu": 0.35, "m_clusters": 10, "rep_per_cluster": 3, "tau2_b": 0.08, "rho_err": 0.60, "is_null": False},
    {"id": "S16_alt_small_k_clustered", "label": "True effect mu=0.50 small G=5 clustered", "true_mu": 0.50, "m_clusters": 5, "rep_per_cluster": 3, "tau2_b": 0.06, "rho_err": 0.60, "is_null": False},
]


def run_adversarial_v2(*, reps_per_scenario: int = 200, seed: int = 20261228) -> dict[str, Any]:
    """Run all 16 adversarial scenarios across alpha in (0.01, 0.05, 0.10).

    Primary preregistered summary evaluates ALL 13 null scenarios (zero post-hoc exclusions).
    The 10 well-specified null scenarios are reported separately as exploratory sensitivity.
    """
    rng = np.random.default_rng(seed)
    alphas = (0.01, 0.05, 0.10)
    est_names = ("FE", "DL", "REML", "HKSJ", "CR2-RVE")
    scenario_results: list[dict[str, Any]] = []

    for spec in SCENARIOS_16:
        stats_acc = {
            e: {"bias": [], "sq_err": [], "cov95": 0, "rej": {str(a): 0 for a in alphas}}
            for e in est_names
        }
        for _ in range(reps_per_scenario):
            yi, vi, cids, mu = _generate_scenario_sample(rng, spec)
            fits = _sim_estimators_once(yi, vi, cids, alphas=alphas)
            for e in est_names:
                th = fits[e]["theta"]
                df = fits[e]["df"]
                crit = float(stats.t.ppf(0.975, df)) if df is not None else float(stats.norm.ppf(0.975))
                stats_acc[e]["bias"].append(th - mu)
                stats_acc[e]["sq_err"].append((th - mu) ** 2)
                if abs(th - mu) <= crit * fits[e]["se"]:
                    stats_acc[e]["cov95"] += 1
                for a in alphas:
                    if fits[e]["reject"][str(a)]:
                        stats_acc[e]["rej"][str(a)] += 1

        summary_e: dict[str, Any] = {}
        for e in est_names:
            p05 = stats_acc[e]["rej"][str(0.05)] / reps_per_scenario
            summary_e[e] = {
                "rate_alpha_01": round(stats_acc[e]["rej"][str(0.01)] / reps_per_scenario, 4),
                "rate_alpha_05": round(p05, 4),
                "mc_se_alpha_05": round(math.sqrt(p05 * (1.0 - p05) / reps_per_scenario), 4),
                "rate_alpha_10": round(stats_acc[e]["rej"][str(0.10)] / reps_per_scenario, 4),
                "coverage_95": round(stats_acc[e]["cov95"] / reps_per_scenario, 4),
                "mean_bias": round(float(np.mean(stats_acc[e]["bias"])), 4),
                "rmse": round(math.sqrt(float(np.mean(stats_acc[e]["sq_err"]))), 4),
            }
        scenario_results.append(
            {
                "id": spec["id"],
                "label": spec["label"],
                "is_null": spec["is_null"],
                "reps": reps_per_scenario,
                "estimators": summary_e,
            }
        )

    # PRIMARY preregistered summary: ALL 13 null scenarios (no post-hoc exclusion)
    null_scens = [s for s in scenario_results if s["is_null"]]
    well_spec_null = [s for s in null_scens if s["id"] not in ("S10_null_small_study_bias", "S11_null_outcome_dep_sel", "S12_null_missed_clustering")]

    def _summarize(subset: list[dict[str, Any]]) -> dict[str, dict[str, float]]:
        return {
            e: {
                "median_fpr": round(float(np.median([s["estimators"][e]["rate_alpha_05"] for s in subset])), 4),
                "worst_fpr": round(float(max(s["estimators"][e]["rate_alpha_05"] for s in subset)), 4),
            }
            for e in est_names
        }

    primary_sum = _summarize(null_scens)
    expl_sum = _summarize(well_spec_null)

    return {
        "schema_version": "estcheck.ananke.adversarial_v2.v2",
        "seed": seed,
        "reps_per_scenario": reps_per_scenario,
        "n_scenarios": len(SCENARIOS_16),
        "n_null_scenarios": len(null_scens),
        "n_well_specified_null_scenarios": len(well_spec_null),
        "hksj_note": "Modified Knapp-Hartung (q_hk floored at 1.0, row-level df=k-1).",
        "null_summary_alpha_05": primary_sum,
        "exploratory_well_specified_null_10": expl_sum,
        "h_ak10_passed": bool(
            primary_sum["CR2-RVE"]["median_fpr"] <= 0.08
            and primary_sum["CR2-RVE"]["worst_fpr"] < primary_sum["DL"]["worst_fpr"]
            and primary_sum["CR2-RVE"]["worst_fpr"] < primary_sum["REML"]["worst_fpr"]
            and primary_sum["CR2-RVE"]["worst_fpr"] < primary_sum["FE"]["worst_fpr"]
        ),
        "scenarios": scenario_results,
    }
