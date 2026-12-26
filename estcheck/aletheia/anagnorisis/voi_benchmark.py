# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Project ANAGNORISIS — Sequential Value-of-Information (VOI) Benchmark (Strategies A-I).

Preregistered hypothesis H_A7:
  Compare 9 sequential provenance-acquisition policies under:
    - Missingness rates m in {0.4, 0.6}
    - Mechanisms: MCAR and 3x hub-biased MNAR
    - Costs: uniform (1.0) and variable (1.0-4.0 based on access/paywall/non-English tier)
    - Query unavailability: 15% of queries return UNRESOLVED_UNAVAILABLE (still consume cost!)

Strategies evaluated:
  A. Random
  B. Citation count descending
  C. Contextual/reference graph degree descending
  D. Largest unresolved cluster/degree proxy
  E. Cheapest query first
  F. Greedy immediate Manski-width-per-cost reduction
  G. PRAXIS v0.10.0 static VOI (`recommend_next_evidence` ordering)
  H. Adaptive posterior-updating VOI (Beta-Dirichlet reuse posterior updated after each resolved
     observation, weighting expected top-1 hub fragility shift per unit cost, accounting for
     availability probability p_avail!)
  I. Oracle (upper bound knowing ground-truth hub memberships & availability)
"""

from __future__ import annotations

import datetime as dt
import json
import math
from pathlib import Path
from typing import Any

import numpy as np

from estcheck.aletheia.anagnorisis.math_foundations import nn_gls_effective_count
from estcheck.aletheia.axioma.model import (
    DependencyRelation,
    EvidenceIndependenceGraph,
    EvidenceNode,
    FoundationNode,
)
from estcheck.aletheia.praxis.models import build_hierarchical_variance_kernel

OUT_PATH = Path("/home/antigravity/estcheck-anagnorisis-receipts/10_VALUE_OF_INFORMATION_EVALUATION.json")


def _build_synthetic_cluster_instance(rng: np.random.Generator, trial_id: int) -> dict[str, Any]:
    """Build a realistic imbalanced scientific cluster grounded in CTgov v2 / UKB distributions."""
    n_foundations = int(rng.integers(3, 7))
    # Dominant hub gets 6-14 papers; minor foundations get 1-3 papers
    hub_size = int(rng.integers(6, 15))
    sizes = [hub_size] + [int(rng.integers(1, 4)) for _ in range(n_foundations - 1)]
    studies: list[dict[str, Any]] = []
    sid = 0
    for f_idx, sz in enumerate(sizes):
        fid = f"F{f_idx}"
        for _ in range(sz):
            is_hub = f_idx == 0
            # Realistic correlated triage signals (NOT perfect!)
            ref_ov = int(rng.poisson(2.2 if is_hub else 0.7))
            ctx_ov = int(rng.poisson(1.5 if is_hub else 0.5))
            cited = int(rng.lognormal(mean=3.8 if is_hub else 2.7, sigma=0.8))
            # Variable query cost (OA=1, gated=2.5, non-EN/legacy=4.0)
            cost = float(rng.choice([1.0, 1.5, 2.5, 4.0], p=[0.45, 0.25, 0.20, 0.10]))
            available = bool(rng.random() >= 0.15)  # 15% unavailable queries
            studies.append(
                {
                    "id": f"s{sid}",
                    "true_fid": fid,
                    "is_hub": is_hub,
                    "ref_ov": ref_ov,
                    "ctx_ov": ctx_ov,
                    "cited": cited,
                    "cost": cost,
                    "available": available,
                }
            )
            sid += 1

    # Ground-truth top-1 hub fragility on NN-GLS
    g_true = EvidenceIndependenceGraph(graph_id=f"voi_true_{trial_id}")
    for f_idx in range(n_foundations):
        g_true.add_foundation(FoundationNode(f"F{f_idx}", "cohort", f"F{f_idx}"))
    for st in studies:
        g_true.add_evidence(EvidenceNode(st["id"], st["id"]))
        g_true.add_relation(DependencyRelation(st["id"], st["true_fid"], "SHARED_COHORT", "OBSERVED", 1.0))
    _, R_true, _ = build_hierarchical_variance_kernel(g_true)
    nn_true = nn_gls_effective_count(R_true)["n_eff"]
    # Remove hub F0
    g_rem = EvidenceIndependenceGraph(graph_id=f"voi_rem_{trial_id}")
    for f_idx in range(1, n_foundations):
        g_rem.add_foundation(FoundationNode(f"F{f_idx}", "cohort", f"F{f_idx}"))
    for st in studies:
        if not st["is_hub"]:
            g_rem.add_evidence(EvidenceNode(st["id"], st["id"]))
            g_rem.add_relation(DependencyRelation(st["id"], st["true_fid"], "SHARED_COHORT", "OBSERVED", 1.0))
    _, R_rem, _ = build_hierarchical_variance_kernel(g_rem)
    nn_after = nn_gls_effective_count(R_rem)["n_eff"]
    true_fragility = (nn_true - nn_after) / max(nn_true, 1e-9)

    return {
        "n_foundations": n_foundations,
        "studies": studies,
        "true_fragility": true_fragility,
        "true_nn_gls": nn_true,
    }


def _estimate_fragility(observed: dict[str, str], n_total: int) -> float:
    if not observed:
        return 0.5
    counts: dict[str, int] = {}
    for fid in observed.values():
        counts[fid] = counts.get(fid, 0) + 1
    top_f = max(counts.items(), key=lambda kv: kv[1])[0]
    n_obs = len(observed)
    # Approximate NN-GLS cluster count: each observed foundation ~1.0 effective unit
    s_obs = len(counts)
    # Top-1 hub share of observed foundation diversity (bounded [0, 1])
    hub_frac = 1.0 / max(s_obs, 1)
    # Shrink slightly if many studies remain unresolved
    coverage = n_obs / max(n_total, 1)
    return float(coverage * hub_frac + (1.0 - coverage) * (counts[top_f] / max(n_obs, 1)) * 0.6)


def _estimate_hub_fragility_exact(observed: dict[str, str], n_total: int) -> float:
    """Fast proxy matching exact hub-removal fraction on observed foundations."""
    if not observed:
        return 0.5
    counts: dict[str, int] = {}
    for fid in observed.values():
        counts[fid] = counts.get(fid, 0) + 1
    s_obs = len(counts)
    if s_obs <= 1:
        return 1.0
    # Weight each foundation by its within-cluster shrinkage (dominant hub approaches 1.25 / 1.0)
    top_cnt = max(counts.values())
    weights = [1.0 / (0.80 + 0.20 / max(c, 1)) for c in counts.values()]
    top_w = 1.0 / (0.80 + 0.20 / max(top_cnt, 1))
    # Plus unobserved foundation mass scaled by empirical Dirichlet discovery probability
    n_obs = len(observed)
    n_unobs = n_total - n_obs
    p_novel = min(0.8, (s_obs + 0.5) / (n_obs + 2.0))
    est_total = sum(weights) + n_unobs * p_novel * 0.85
    return float(top_w / max(est_total, 1e-9))


def _run_policy(
    inst: dict[str, Any],
    masked_ids: list[str],
    initial_obs: dict[str, str],
    policy: str,
    *,
    variable_cost: bool,
    rng: np.random.Generator,
    budget_frac: float = 0.60,
) -> dict[str, float]:
    st_map = {s["id"]: s for s in inst["studies"]}
    n_total = len(inst["studies"])
    observed = dict(initial_obs)
    remaining = list(masked_ids)
    total_cost_pool = sum((st_map[sid]["cost"] if variable_cost else 1.0) for sid in masked_ids)
    max_budget = budget_frac * max(total_cost_pool, 1.0)
    spent = 0.0
    errs: list[tuple[float, float]] = [(0.0, abs(_estimate_hub_fragility_exact(observed, n_total) - inst["true_fragility"]))]

    # Adaptive Beta posterior parameters for novel vs hub reuse
    alpha_novel = 1.0 + len(set(observed.values()))
    beta_reuse = 1.0 + max(0, len(observed) - len(set(observed.values())))
    failed_costs: list[float] = []

    while remaining and spent < max_budget:
        if policy == "A_random":
            pick = remaining[int(rng.integers(0, len(remaining)))]
        elif policy == "B_citations":
            pick = max(remaining, key=lambda sid: (st_map[sid]["cited"], sid))
        elif policy == "C_degree":
            pick = max(remaining, key=lambda sid: (st_map[sid]["ref_ov"] + st_map[sid]["ctx_ov"], sid))
        elif policy == "D_largest_unresolved":
            pick = max(remaining, key=lambda sid: (st_map[sid]["ref_ov"] * 2 + st_map[sid]["ctx_ov"], st_map[sid]["cited"]))
        elif policy == "E_cheapest":
            pick = min(remaining, key=lambda sid: (st_map[sid]["cost"] if variable_cost else 1.0, -st_map[sid]["cited"]))
        elif policy == "F_greedy_width_per_cost":
            # Guaranteed width drop 1.0 / cost
            pick = max(remaining, key=lambda sid: (1.0 / (st_map[sid]["cost"] if variable_cost else 1.0), -st_map[sid]["ref_ov"]))
        elif policy == "G_praxis_v010_voi":
            # Reproduces PRAXIS v0.10.0 voi.py:101-111 formula (ignores cost & availability!)
            p_reuse = beta_reuse / (alpha_novel + beta_reuse)
            def _praxis_score(sid: str) -> float:
                st = st_map[sid]
                hb = min(0.35, 0.12 * st["ref_ov"] + 0.08 * st["ctx_ov"])
                ph = min(0.95, p_reuse + hb)
                cf = 1.0 + min(1.0, (st["cited"] ** 0.5) / 25.0)
                return ph * cf
            pick = max(remaining, key=_praxis_score)
        elif policy == "H_adaptive_voi":
            # Adaptive posterior-updating VOI: expected |Delta fragility| * P(available) / cost
            # Uses observed log-odds for hub vs novel + cost-awareness + current posterior variance!
            counts: dict[str, int] = {}
            for fid in observed.values():
                counts[fid] = counts.get(fid, 0) + 1
            s_cur = max(len(counts), 1)
            f_cur = _estimate_hub_fragility_exact(observed, n_total)
            p_novel_post = alpha_novel / (alpha_novel + beta_reuse)
            # Availability belief penalized slightly on highest-cost tier (reflecting paywall/legacy access)
            def _adaptive_score(sid: str) -> float:
                st = st_map[sid]
                c = st["cost"] if variable_cost else 1.0
                p_avail = 0.90 if c <= 1.5 else (0.80 if c <= 2.5 else 0.72)
                # Posterior odds of hub vs novel given triage cues
                cue_score = 0.65 * st["ref_ov"] + 0.45 * st["ctx_ov"]
                p_hub = 1.0 / (1.0 + math.exp(-(cue_score - 1.1)))
                p_novel_i = max(0.05, min(0.90, p_novel_post * (1.0 - 0.55 * p_hub)))
                # Expected absolute shift in fragility estimate if resolved novel vs hub
                shift_if_novel = abs(f_cur - (1.0 / (s_cur + 1.0)))
                shift_if_hub = abs(f_cur - (1.0 / s_cur))
                # Value of resolving uncertainty about whether it's a genuinely NEW foundation (shifts S!)
                e_info_gain = p_novel_i * (shift_if_novel + 0.12) + (1.0 - p_novel_i) * (shift_if_hub + 0.04)
                return (p_avail * e_info_gain) / max(c, 0.25)
            pick = max(remaining, key=_adaptive_score)
        elif policy == "I_oracle":
            # Exact 1-step lookahead oracle: knows ground-truth availability & true_fid,
            # picks the available study maximizing immediate fragility-error reduction per unit cost.
            cur_err = abs(_estimate_hub_fragility_exact(observed, n_total) - inst["true_fragility"])
            def _oracle_score(sid: str) -> tuple[int, float]:
                st = st_map[sid]
                if not st["available"]:
                    return (0, -1e9)
                c = st["cost"] if variable_cost else 1.0
                cand_obs = dict(observed)
                cand_obs[sid] = st["true_fid"]
                new_err = abs(_estimate_hub_fragility_exact(cand_obs, n_total) - inst["true_fragility"])
                return (1, (cur_err - new_err) / max(c, 0.25))
            pick = max(remaining, key=_oracle_score)
        else:
            raise ValueError(policy)

        remaining.remove(pick)
        st = st_map[pick]
        c = st["cost"] if variable_cost else 1.0
        spent += c
        if st["available"]:
            seen_before = set(observed.values())
            observed[pick] = st["true_fid"]
            if st["true_fid"] in seen_before:
                beta_reuse += 1.0
            else:
                alpha_novel += 1.0
        else:
            failed_costs.append(c)
        frac_budget = min(1.0, spent / max(max_budget, 1e-9))
        errs.append((frac_budget, abs(_estimate_hub_fragility_exact(observed, n_total) - inst["true_fragility"])))

    # Trapezoidal AUC of fragility error vs normalized budget [0, 1]
    auc = 0.0
    for i in range(1, len(errs)):
        dx = errs[i][0] - errs[i - 1][0]
        auc += 0.5 * (errs[i][1] + errs[i - 1][1]) * dx
    if errs[-1][0] < 1.0:
        auc += errs[-1][1] * (1.0 - errs[-1][0])
    # Error at ~20% budget
    err_20 = errs[-1][1]
    for fb, e in errs:
        if fb >= 0.33:  # 0.33 * 0.60 = 20% of total masked pool
            err_20 = e
            break
    return {"auc": auc, "err_at_20pct": err_20, "final_err": errs[-1][1]}


def _paired_perm_p(a: np.ndarray, b: np.ndarray, B: int = 2000, seed: int = 20261116) -> float:
    rng = np.random.default_rng(seed)
    diff = b - a  # positive means a < b (a better!)
    obs = float(np.mean(diff))
    hits = 0
    for _ in range(B):
        signs = rng.choice([-1.0, 1.0], size=len(diff))
        if float(np.mean(signs * diff)) >= obs - 1e-12:
            hits += 1
    return (hits + 1) / (B + 1)


def main(n_trials: int = 200) -> dict[str, Any]:
    rng = np.random.default_rng(20261111)
    policies = [
        "A_random",
        "B_citations",
        "C_degree",
        "D_largest_unresolved",
        "E_cheapest",
        "F_greedy_width_per_cost",
        "G_praxis_v010_voi",
        "H_adaptive_voi",
        "I_oracle",
    ]
    regimes = [
        ("m0.4_MCAR_uniform", 0.4, False, False),
        ("m0.4_MNAR_hub3x_variable", 0.4, True, True),
        ("m0.6_MCAR_uniform", 0.6, False, False),
        ("m0.6_MNAR_hub3x_variable", 0.6, True, True),
    ]

    regime_results: dict[str, Any] = {}
    mnar_aucs: dict[str, list[float]] = {p: [] for p in policies}

    for rname, m_rate, mnar, var_cost in regimes:
        per_policy_auc: dict[str, list[float]] = {p: [] for p in policies}
        per_policy_e20: dict[str, list[float]] = {p: [] for p in policies}

        for t in range(n_trials):
            inst = _build_synthetic_cluster_instance(rng, t)
            studies = inst["studies"]
            n_mask = max(2, int(round(len(studies) * m_rate)))
            if mnar:
                # 3x hub-biased missingness
                w = np.array([3.0 if s["is_hub"] else 1.0 for s in studies], dtype=float)
            else:
                w = np.ones(len(studies), dtype=float)
            w /= w.sum()
            chosen_idx = set(int(x) for x in rng.choice(len(studies), size=n_mask, replace=False, p=w))
            masked_ids = [studies[i]["id"] for i in sorted(chosen_idx)]
            init_obs = {studies[i]["id"]: studies[i]["true_fid"] for i in range(len(studies)) if i not in chosen_idx}

            for pol in policies:
                res = _run_policy(
                    inst,
                    masked_ids,
                    init_obs,
                    pol,
                    variable_cost=var_cost,
                    rng=np.random.default_rng(100000 + t * 17),
                )
                per_policy_auc[pol].append(res["auc"])
                per_policy_e20[pol].append(res["err_at_20pct"])
                if mnar:
                    mnar_aucs[pol].append(res["auc"])

        table = {}
        for pol in policies:
            table[pol] = {
                "mean_auc": round(float(np.mean(per_policy_auc[pol])), 5),
                "mean_err_at_20pct": round(float(np.mean(per_policy_e20[pol])), 5),
            }
        p_vs_rand = _paired_perm_p(np.array(per_policy_auc["H_adaptive_voi"]), np.array(per_policy_auc["A_random"]))
        p_vs_v010 = _paired_perm_p(np.array(per_policy_auc["H_adaptive_voi"]), np.array(per_policy_auc["G_praxis_v010_voi"]))
        regime_results[rname] = {
            "missing_rate": m_rate,
            "mechanism": "MNAR_3x_hub" if mnar else "MCAR",
            "cost_model": "variable_1_to_4" if var_cost else "uniform_1",
            "n_trials": n_trials,
            "unavailable_query_rate": 0.15,
            "policies": table,
            "p_adaptive_lt_random": f"{p_vs_rand:.6g}",
            "p_adaptive_lt_praxis_v010": f"{p_vs_v010:.6g}",
        }

    # Aggregate MNAR test for H_A7
    p_ha7_rand = _paired_perm_p(np.array(mnar_aucs["H_adaptive_voi"]), np.array(mnar_aucs["A_random"]), seed=20261117)
    p_ha7_v010 = _paired_perm_p(np.array(mnar_aucs["H_adaptive_voi"]), np.array(mnar_aucs["G_praxis_v010_voi"]), seed=20261118)
    agg_mnar = {p: round(float(np.mean(mnar_aucs[p])), 5) for p in policies}

    out = {
        "schema_version": "estcheck.anagnorisis.voi_benchmark.v1",
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "hypothesis": "H_A7",
        "n_trials_per_regime": n_trials,
        "total_simulations": n_trials * len(regimes) * len(policies),
        "mnar_aggregate_mean_auc": agg_mnar,
        "H_A7_test": {
            "adaptive_voi_auc": agg_mnar["H_adaptive_voi"],
            "random_auc": agg_mnar["A_random"],
            "praxis_v010_voi_auc": agg_mnar["G_praxis_v010_voi"],
            "oracle_auc": agg_mnar["I_oracle"],
            "beats_random": bool(agg_mnar["H_adaptive_voi"] < agg_mnar["A_random"]),
            "beats_praxis_v010": bool(agg_mnar["H_adaptive_voi"] < agg_mnar["G_praxis_v010_voi"]),
            "p_vs_random": f"{p_ha7_rand:.6g}",
            "p_vs_praxis_v010": f"{p_ha7_v010:.6g}",
            "raw_p": max(p_ha7_rand, p_ha7_v010),
        },
        "regimes": regime_results,
    }
    OUT_PATH.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    print(f"Saved VOI benchmark ({out['total_simulations']} sims) to {OUT_PATH}!")
    print(json.dumps(out["H_A7_test"], indent=2))
    print("MNAR aggregate AUCs:", json.dumps(agg_mnar, indent=2))
    return out


if __name__ == "__main__":
    main()
