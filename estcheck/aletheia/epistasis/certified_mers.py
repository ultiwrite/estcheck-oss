# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Lane E — Provenance-Certified Minimum Evidence Removal Sets (MERS).

Guarantees honest optimality claims across 6 explicit certification statuses:
  1. PROVEN_EXACT           — exhaustive BFS verified no subset of size < r flips C, witness of size r flips C
  2. CERTIFIED_BOUND        — witness of size u flips C (upper bound); lower_bound emitted ONLY if proven exhaustively
  3. EXHAUSTIVE_ENUM_NO_FLIP — all subsets up to max_depth evaluated with zero flips
  4. HEURISTIC_CANDIDATE    — greedy witness flips C without optimality proof (lower_bound = None)
  5. INCOMPLETE_EXPLORATION — budget exhausted with no flip found (lower_bound = None)
  6. UNRESOLVED             — trivial (m <= 1) or invalid inputs

Also enumerates up to M distinct minimal flipping subsets and computes pairwise
Jaccard overlap to distinguish single-point-of-failure from distributed redundancy.
"""

from __future__ import annotations

import itertools
import math
from typing import Any

from estcheck.aletheia.aletheia_ii.math_frontier import _fe_fast_sig

CERT_STATUSES = frozenset(
    {
        "PROVEN_EXACT",
        "CERTIFIED_BOUND",
        "EXHAUSTIVE_ENUM_NO_FLIP",
        "HEURISTIC_CANDIDATE",
        "INCOMPLETE_EXPLORATION",
        "UNRESOLVED",
    }
)


def _mean_jaccard(subsets: list[list[str]]) -> float | None:
    if len(subsets) < 2:
        return None
    sets = [set(s) for s in subsets]
    sims: list[float] = []
    for i in range(len(sets)):
        for j in range(i + 1, len(sets)):
            u = len(sets[i] | sets[j])
            sims.append(len(sets[i] & sets[j]) / u if u else 1.0)
    return sum(sims) / len(sims)


def _pool_sig(yi: list[float], vi: list[float], keep_idx: list[int], z_crit: float = 1.959963984540054) -> str:
    w_sum = 0.0
    wy_sum = 0.0
    for i in keep_idx:
        w = 1.0 / vi[i]
        w_sum += w
        wy_sum += w * yi[i]
    sig, est = _fe_fast_sig(w_sum, wy_sum, z=z_crit)
    if not sig:
        return "null"
    return "sig_pos" if est > 0 else "sig_neg"


def compute_certified_mers(
    unit_ids: list[str],
    yi: list[float],
    vi: list[float],
    *,
    max_depth: int = 4,
    max_evals: int = 2000,
    max_witnesses: int = 8,
    z_crit: float = 1.959963984540054,
) -> dict[str, Any]:
    """Compute provenance-certified Minimum Evidence Removal Set(s) over unit_ids.

    Never emits an unproven `lower_bound`.
    """
    m = len(unit_ids)
    if m <= 1 or len(yi) != m or len(vi) != m or any(v <= 0 or not math.isfinite(v) for v in vi):
        return {
            "certification_status": "UNRESOLVED",
            "reason": "trivial_or_invalid_inputs",
            "m": m,
            "baseline_conclusion": None,
            "exact_mers_size": None,
            "upper_bound": None,
            "lower_bound": None,
            "witnesses": [],
            "mean_witness_jaccard": None,
            "evals_performed": 0,
            "proven_exhaustive_through_depth": 0,
        }

    all_idx = list(range(m))
    base_c = _pool_sig(yi, vi, all_idx, z_crit=z_crit)
    evals = 1
    proven_depth = 0
    witnesses: list[list[str]] = []
    min_flip_depth: int | None = None
    limit_depth = min(max_depth, m - 1)
    budget_hit = False

    # Level-by-level BFS guarantees exact optimality when depth completes without hitting budget
    for depth in range(1, limit_depth + 1):
        # Stop descending once we already collected witnesses at strictly smaller depth
        if min_flip_depth is not None and depth > min_flip_depth:
            break
        level_complete = True
        for combo in itertools.combinations(all_idx, depth):
            if evals >= max_evals:
                level_complete = False
                budget_hit = True
                break
            rem = set(combo)
            keep = [i for i in all_idx if i not in rem]
            if not keep:
                continue
            c = _pool_sig(yi, vi, keep, z_crit=z_crit)
            evals += 1
            if c != base_c:
                min_flip_depth = depth
                witnesses.append([unit_ids[i] for i in combo])
                if len(witnesses) >= max_witnesses:
                    # Level may still have other witnesses, but size == depth is proven exact because depth-1 completed
                    break
        if level_complete and min_flip_depth is None:
            proven_depth = depth
        if budget_hit:
            break

    if min_flip_depth is not None:
        # Since BFS checks depths 1, 2, ..., k strictly in order and stops only after completing 1..(k-1)
        exact_proven = (proven_depth == min_flip_depth - 1)
        if exact_proven:
            return {
                "certification_status": "PROVEN_EXACT",
                "m": m,
                "baseline_conclusion": base_c,
                "exact_mers_size": min_flip_depth,
                "upper_bound": min_flip_depth,
                "lower_bound": min_flip_depth,
                "witnesses": witnesses,
                "n_distinct_witnesses": len(witnesses),
                "mean_witness_jaccard": _mean_jaccard(witnesses),
                "evals_performed": evals,
                "proven_exhaustive_through_depth": proven_depth,
            }
        # Should not happen for BFS unless budget hit mid-level before finding flip (handled below)
        return {
            "certification_status": "CERTIFIED_BOUND",
            "m": m,
            "baseline_conclusion": base_c,
            "exact_mers_size": None,
            "upper_bound": min_flip_depth,
            "lower_bound": proven_depth + 1 if proven_depth > 0 else None,
            "witnesses": witnesses,
            "n_distinct_witnesses": len(witnesses),
            "mean_witness_jaccard": _mean_jaccard(witnesses),
            "evals_performed": evals,
            "proven_exhaustive_through_depth": proven_depth,
        }

    # No flip found during BFS -> try greedy inverse-variance leverage heuristic
    weights = [1.0 / v for v in vi]
    order = sorted(all_idx, key=lambda i: weights[i], reverse=True)
    removed: list[int] = []
    heuristic_witness: list[str] | None = None
    for idx in order:
        if len(removed) >= m - 1:
            break
        removed.append(idx)
        rem = set(removed)
        keep = [i for i in all_idx if i not in rem]
        c = _pool_sig(yi, vi, keep, z_crit=z_crit)
        evals += 1
        if c != base_c:
            heuristic_witness = [unit_ids[i] for i in removed]
            break

    if heuristic_witness is not None:
        if proven_depth > 0:
            return {
                "certification_status": "CERTIFIED_BOUND",
                "m": m,
                "baseline_conclusion": base_c,
                "exact_mers_size": None,
                "upper_bound": len(heuristic_witness),
                "lower_bound": proven_depth + 1,
                "witnesses": [heuristic_witness],
                "n_distinct_witnesses": 1,
                "mean_witness_jaccard": None,
                "evals_performed": evals,
                "proven_exhaustive_through_depth": proven_depth,
            }
        return {
            "certification_status": "HEURISTIC_CANDIDATE",
            "m": m,
            "baseline_conclusion": base_c,
            "exact_mers_size": None,
            "upper_bound": len(heuristic_witness),
            "lower_bound": None,  # strictly forbidden when non-exhaustive!
            "witnesses": [heuristic_witness],
            "n_distinct_witnesses": 1,
            "mean_witness_jaccard": None,
            "evals_performed": evals,
            "proven_exhaustive_through_depth": 0,
        }

    if not budget_hit:
        return {
            "certification_status": "EXHAUSTIVE_ENUM_NO_FLIP",
            "m": m,
            "baseline_conclusion": base_c,
            "exact_mers_size": None,
            "upper_bound": None,
            "lower_bound": proven_depth + 1 if proven_depth < m - 1 else m,
            "witnesses": [],
            "n_distinct_witnesses": 0,
            "mean_witness_jaccard": None,
            "evals_performed": evals,
            "proven_exhaustive_through_depth": proven_depth,
        }

    return {
        "certification_status": "INCOMPLETE_EXPLORATION",
        "m": m,
        "baseline_conclusion": base_c,
        "exact_mers_size": None,
        "upper_bound": None,
        "lower_bound": proven_depth + 1 if proven_depth > 0 else None,
        "witnesses": [],
        "n_distinct_witnesses": 0,
        "mean_witness_jaccard": None,
        "evals_performed": evals,
        "proven_exhaustive_through_depth": proven_depth,
    }
