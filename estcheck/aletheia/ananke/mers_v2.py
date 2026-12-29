# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Multi-Granularity Certified MERS v2 (Project ANANKE, v0.14.0).

Computes provenance-certified Minimum Evidence Removal Sets (MERS) across 4 granularities:
  1. publication      (individual extracted rows)
  2. study_cluster    (verified study-identity clusters)
  3. dataset_cohort   (shared underlying cohort/database roots)
  4. cost_weighted    (greedy & BFS weighted by inverse sample size or curation cost)

Strictly preserves the 6 honest certification statuses from `certified_mers.py`:
  PROVEN_EXACT, CERTIFIED_BOUND, EXHAUSTIVE_ENUM_NO_FLIP, HEURISTIC_CANDIDATE,
  INCOMPLETE_EXPLORATION, UNRESOLVED
Never emits an unproven lower_bound.
"""
from __future__ import annotations

import itertools
import math
import random
from typing import Any

import numpy as np

from estcheck.aletheia.ananke.empirical_dependence import Z95, fit_cr2_rve
from estcheck.aletheia.ananke.study_identity import build_identity_graph
from estcheck.aletheia.epistasis.certified_mers import compute_certified_mers


def _conclusion_fe(yi: np.ndarray, vi: np.ndarray, keep: list[int], z_crit: float = Z95) -> str:
    w = 1.0 / np.maximum(vi[keep], 1e-12)
    sw = float(np.sum(w))
    th = float(np.sum(w * yi[keep]) / sw)
    se = math.sqrt(1.0 / sw)
    if th - z_crit * se > 0.0:
        return "sig_pos"
    if th + z_crit * se < 0.0:
        return "sig_neg"
    return "null"


def _conclusion_cr2(yi: np.ndarray, vi: np.ndarray, cids: list[str], keep: list[int], rho: float = 0.5) -> str:
    sub_c = [cids[i] for i in keep]
    if len(set(sub_c)) < 2:
        return _conclusion_fe(yi, vi, keep)
    r = fit_cr2_rve(yi[keep], vi[keep], sub_c, working_rho=rho)
    if r["ci_lo"] > 0.0:
        return "sig_pos"
    if r["ci_hi"] < 0.0:
        return "sig_neg"
    return "null"


def compute_multi_granularity_mers(
    studies: list[dict[str, Any]],
    *,
    max_depth: int = 3,
    max_evals: int = 600,
    rho: float = 0.5,
    seed: int = 20261228,
) -> dict[str, Any]:
    """Compute MERS across publication, study_cluster, dataset_cohort, and cost_weighted units,
    plus dependence-robust CR2 witness validation and baseline comparisons.
    """
    n = len(studies)
    if n < 2:
        return {"certification_status": "UNRESOLVED", "n": n, "granularities": {}}

    yi = np.array([float(s["yi"]) for s in studies], dtype=float)
    vi = np.maximum(np.array([float(s["vi"]) for s in studies], dtype=float), 1e-12)
    pub_ids = [str(s.get("study_id") or f"s_{i}") for i, s in enumerate(studies)]
    # Removal sets are keyed by id, so rows that share a study_id must stay individually addressable.
    pub_ids = [f"{p}#row{i}" if pub_ids.count(p) > 1 else p for i, p in enumerate(pub_ids)]

    # 1. Publication granularity (exact FE certified BFS)
    mers_pub = compute_certified_mers(
        pub_ids, yi.tolist(), vi.tolist(),
        max_depth=max_depth if n <= 14 else 2,
        max_evals=max_evals, max_witnesses=4,
    )

    # 2. Study-cluster granularity (aggregate each cluster via IVW before certified BFS)
    ig = build_identity_graph(studies)
    cids = ig["cluster_ids"]
    clusters_map: dict[str, list[int]] = {}
    for i, cid in enumerate(cids):
        clusters_map.setdefault(cid, []).append(i)

    cl_ids: list[str] = []
    cl_yi: list[float] = []
    cl_vi: list[float] = []
    for cid, idxs in clusters_map.items():
        w = 1.0 / vi[idxs]
        sw = float(np.sum(w))
        cl_ids.append(cid)
        cl_yi.append(float(np.sum(w * yi[idxs]) / sw))
        cl_vi.append(1.0 / sw)
    mers_cluster = compute_certified_mers(
        cl_ids, cl_yi, cl_vi,
        max_depth=max_depth if len(cl_ids) <= 14 else 2,
        max_evals=max_evals, max_witnesses=4,
    )

    # 3. Dataset/cohort granularity (group rows sharing named cohort token)
    coh_map: dict[str, list[int]] = {}
    for i, s in enumerate(studies):
        ck = str(s.get("cohort") or "").strip().lower() or cids[i]
        coh_map.setdefault(ck, []).append(i)
    co_ids: list[str] = []
    co_yi: list[float] = []
    co_vi: list[float] = []
    for ck, idxs in coh_map.items():
        w = 1.0 / vi[idxs]
        sw = float(np.sum(w))
        co_ids.append(ck)
        co_yi.append(float(np.sum(w * yi[idxs]) / sw))
        co_vi.append(1.0 / sw)
    mers_cohort = compute_certified_mers(
        co_ids, co_yi, co_vi,
        max_depth=max_depth if len(co_ids) <= 14 else 2,
        max_evals=max_evals, max_witnesses=4,
    )

    # 4. Cost-weighted greedy (cost = sample_size if present else 1/vi)
    costs = []
    for i, s in enumerate(studies):
        ns = s.get("sample_size")
        costs.append(float(ns) if isinstance(ns, (int, float)) and ns > 0 else float(1.0 / vi[i]))
    base_fe = _conclusion_fe(yi, vi, list(range(n)))
    # Rank by signed leverage per unit cost
    weights = 1.0 / vi
    sw_all = float(np.sum(weights))
    th_all = float(np.sum(weights * yi) / sw_all)
    sign_dir = 1.0 if th_all >= 0 else -1.0
    score_cost = [(sign_dir * weights[i] * yi[i]) / max(costs[i], 1e-6) for i in range(n)]
    order_cost = sorted(range(n), key=lambda i: score_cost[i], reverse=True)
    cost_witness: list[str] = []
    cost_total = 0.0
    for idx in order_cost:
        cost_witness.append(pub_ids[idx])
        cost_total += costs[idx]
        keep = [i for i in range(n) if pub_ids[i] not in set(cost_witness)]
        if not keep:
            break
        if _conclusion_fe(yi, vi, keep) != base_fe:
            break
    else:
        cost_witness = []

    # Baseline comparisons on publication granularity: LOO, largest-weight, random-baseline
    loo_flips = sum(
        1 for i in range(n)
        if _conclusion_fe(yi, vi, [j for j in range(n) if j != i]) != base_fe
    )
    lw_idx = int(np.argmax(weights))
    lw_flips = _conclusion_fe(yi, vi, [j for j in range(n) if j != lw_idx]) != base_fe

    rng = random.Random(seed)
    rand_sizes = []
    for _ in range(40):
        perm = list(range(n))
        rng.shuffle(perm)
        for step in range(1, n):
            keep = perm[step:]
            if _conclusion_fe(yi, vi, keep) != base_fe:
                rand_sizes.append(step)
                break

    # Check if publication-level primary witness also flips CR2-RVE conclusion
    cr2_base = _conclusion_cr2(yi, vi, cids, list(range(n)), rho=rho)
    cr2_witness_confirmed = None
    if mers_pub.get("witnesses"):
        rem_set = set(mers_pub["witnesses"][0])
        keep_w = [i for i in range(n) if pub_ids[i] not in rem_set]
        if len(keep_w) >= 2:
            cr2_witness_confirmed = (_conclusion_cr2(yi, vi, cids, keep_w, rho=rho) != cr2_base)

    return {
        "n_publications": n,
        "n_study_clusters": len(cl_ids),
        "n_dataset_cohorts": len(co_ids),
        "baseline_fe_conclusion": base_fe,
        "baseline_cr2_conclusion": cr2_base,
        "granularities": {
            "publication": mers_pub,
            "study_cluster": mers_cluster,
            "dataset_cohort": mers_cohort,
            "cost_weighted": {
                "witness_ids": cost_witness,
                "witness_size": len(cost_witness) if cost_witness else None,
                "total_cost_removed": round(cost_total, 2) if cost_witness else None,
                "status": "HEURISTIC_CANDIDATE" if cost_witness else "INCOMPLETE_EXPLORATION",
            },
        },
        "cr2_dependence_robust_witness_flip": cr2_witness_confirmed,
        "baselines": {
            "loo_flip_count": loo_flips,
            "largest_weight_flips": bool(lw_flips),
            "random_removal_mean_size_to_flip": round(float(np.mean(rand_sizes)), 3) if rand_sizes else None,
        },
    }
