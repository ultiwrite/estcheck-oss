# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Stratified comparison baselines and sensitivity analysis for scientific network auditing.

Matches communities against peers stratified by:
  - Scientific discipline (primary_field)
  - Community size bucket (small 3-6, medium 7-15, large 16-40)
  - Publication era bucket (pre-2015, 2015-2020, 2021+)
  - Publication volume bucket

Explicitly avoids defining structural weakness via nationality, geography,
institutional prestige, or low absolute citation counts.
"""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Any


def size_bucket(n: int) -> str:
    if n <= 6:
        return "small_3_6"
    if n <= 15:
        return "medium_7_15"
    return "large_16_plus"


def era_bucket(median_year: int | None) -> str:
    if median_year is None:
        return "unknown_era"
    if median_year < 2015:
        return "pre_2015"
    if median_year <= 2020:
        return "2015_2020"
    return "2021_plus"


def _stats(vals: list[float]) -> dict[str, float]:
    if not vals:
        return {"n": 0.0, "mean": 0.0, "median": 0.0, "std": 0.0, "p90": 0.0}
    s = sorted(vals)
    n = len(s)
    mean = sum(s) / n
    var = sum((x - mean) ** 2 for x in s) / max(1, n)
    med = s[n // 2] if n % 2 == 1 else 0.5 * (s[n // 2 - 1] + s[n // 2])
    p90 = s[min(n - 1, int(0.90 * (n - 1)))]
    return {
        "n": float(n),
        "mean": round(mean, 4),
        "median": round(med, 4),
        "std": round(math.sqrt(var), 4),
        "p90": round(p90, 4),
    }


def _percentile_rank(val: float, cohort_vals: list[float]) -> float:
    if not cohort_vals:
        return 0.5
    below = sum(1 for x in cohort_vals if x < val)
    equal = sum(1 for x in cohort_vals if x == val)
    return round((below + 0.5 * equal) / len(cohort_vals), 4)


def _robust_z(val: float, cohort_vals: list[float]) -> float:
    if len(cohort_vals) < 2:
        return 0.0
    st = _stats(cohort_vals)
    if st["std"] < 1e-6:
        return 0.0
    return round((val - st["mean"]) / st["std"], 3)


def build_stratified_baselines(community_records: list[dict[str, Any]]) -> dict[str, Any]:
    """Build peer comparison distributions grouped by (field, size_bucket, era_bucket) with clean fallbacks."""
    metric_keys = [
        "weighted_reciprocity",
        "internal_dependency_ratio",
        "multilayer_convergence_index",
        "hidden_tie_rate",
        "burst_z_max",
        "venue_hhi",
        "notice_rate",
        "max_lcc_fragmentation_drop",
    ]
    by_full_stratum: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    by_field_size: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    by_size: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for rec in community_records:
        fld = rec.get("primary_field") or "Unknown"
        sb = size_bucket(int(rec.get("member_count") or 0))
        eb = era_bucket(rec.get("median_pub_year"))
        by_full_stratum[(fld, sb, eb)].append(rec)
        by_field_size[(fld, sb)].append(rec)
        by_size[sb].append(rec)

    comparisons: dict[str, dict[str, Any]] = {}
    for rec in community_records:
        cid = rec["community_id"]
        fld = rec.get("primary_field") or "Unknown"
        sb = size_bucket(int(rec.get("member_count") or 0))
        eb = era_bucket(rec.get("median_pub_year"))

        # Select finest stratum with >=5 peers; fall back cleanly while preserving explicit match level
        if len(by_full_stratum[(fld, sb, eb)]) >= 5:
            peers = by_full_stratum[(fld, sb, eb)]
            stratum_used = f"{fld}|{sb}|{eb}"
            match_level = "field_size_era"
        elif len(by_field_size[(fld, sb)]) >= 5:
            peers = by_field_size[(fld, sb)]
            stratum_used = f"{fld}|{sb}"
            match_level = "field_size"
        elif len(by_size[sb]) >= 5:
            peers = by_size[sb]
            stratum_used = f"all_fields|{sb}"
            match_level = "size_matched_cross_field"
        else:
            peers = community_records
            stratum_used = "global_corpus"
            match_level = "corpus_wide_fallback"

        peer_excl_self = [p for p in peers if p["community_id"] != cid] or peers
        metric_diffs: dict[str, Any] = {}
        for mk in metric_keys:
            v = float(rec.get(mk, 0.0) or 0.0)
            pvals = [float(p.get(mk, 0.0) or 0.0) for p in peer_excl_self]
            st = _stats(pvals)
            metric_diffs[mk] = {
                "observed": round(v, 4),
                "peer_median": st["median"],
                "peer_mean": st["mean"],
                "peer_p90": st["p90"],
                "z_score": _robust_z(v, pvals),
                "percentile": _percentile_rank(v, pvals),
            }

        # Baseline sensitivity check: compare z_score under finest stratum vs. cross-field size stratum
        alt_peers = [p for p in by_size[sb] if p["community_id"] != cid] or community_records
        alt_conv_z = _robust_z(
            float(rec.get("multilayer_convergence_index", 0.0) or 0.0),
            [float(p.get("multilayer_convergence_index", 0.0) or 0.0) for p in alt_peers],
        )
        primary_conv_z = metric_diffs["multilayer_convergence_index"]["z_score"]
        stable_across_baselines = (primary_conv_z >= 1.0 and alt_conv_z >= 0.75) or (primary_conv_z < 1.0 and alt_conv_z < 1.0)

        comparisons[cid] = {
            "stratum_used": stratum_used,
            "match_level": match_level,
            "peer_count": len(peer_excl_self),
            "metrics": metric_diffs,
            "sensitivity": {
                "primary_convergence_z": primary_conv_z,
                "size_only_convergence_z": alt_conv_z,
                "stable_across_baseline_choices": stable_across_baselines,
            },
        }

    return {
        "total_communities_baselined": len(community_records),
        "strata_counts": {
            "field_size_era": len(by_full_stratum),
            "field_size": len(by_field_size),
            "size_buckets": {k: len(v) for k, v in by_size.items()},
        },
        "comparisons": comparisons,
    }
