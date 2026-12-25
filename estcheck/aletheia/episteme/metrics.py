# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Original and integrated quantitative instruments for Project EPISTEME.

All diversity and inflation estimates include deterministic bootstrap 95% CIs.
Every metric distinguishes structural dependence from misconduct or invalidity.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from typing import Any

import numpy as np

from estcheck.aletheia.episteme.graph import EvidenceDependencyGraph


def _hill_metrics_from_counts(counts: list[int]) -> dict[str, float]:
    vals = [int(c) for c in counts if c > 0]
    total = sum(vals)
    if total <= 0 or not vals:
        return {
            "total_mentions": 0.0,
            "richness_S": 0.0,
            "shannon_H": 0.0,
            "hill_D1_shannon_exp": 0.0,
            "hill_D2_inv_simpson": 0.0,
            "hhi": 0.0,
            "evenness_D2_over_S": 0.0,
            "top1_share": 0.0,
            "top3_share": 0.0,
        }
    probs = [v / total for v in vals]
    hhi = sum(p * p for p in probs)
    shannon_h = -sum(p * math.log(p) for p in probs if p > 0)
    d1 = math.exp(shannon_h)
    d2 = 1.0 / hhi if hhi > 0 else 0.0
    s_sorted = sorted(vals, reverse=True)
    return {
        "total_mentions": float(total),
        "richness_S": float(len(vals)),
        "shannon_H": round(shannon_h, 4),
        "hill_D1_shannon_exp": round(d1, 4),
        "hill_D2_inv_simpson": round(d2, 4),
        "hhi": round(hhi, 4),
        "evenness_D2_over_S": round(d2 / len(vals), 4),
        "top1_share": round(s_sorted[0] / total, 4),
        "top3_share": round(sum(s_sorted[:3]) / total, 4),
    }


def compute_effective_evidence_origin_diversity(
    pub_origins: dict[str, set[str]],
    *,
    n_bootstrap: int = 400,
    seed: int = 20261224,
) -> dict[str, Any]:
    """Instrument 1 & 2: Effective Evidence Origin Diversity (Hill D1, D2) & Apparent Evidence Inflation Ratio.

    Each publication with k origins contributes 1/k fractional weight to each origin
    so multi-cohort studies do not artificially inflate origin mention totals, while
    also tracking raw mention counts and bootstrap 95% confidence intervals across
    publications.
    """
    pub_ids = sorted(pub_origins.keys())
    n_pubs = len(pub_ids)
    pubs_with_origin = [p for p in pub_ids if pub_origins[p]]
    n_resolved = len(pubs_with_origin)
    if n_pubs == 0 or n_resolved == 0:
        return {
            "publication_count": n_pubs,
            "publications_with_resolved_origin": 0,
            "unresolved_origin_fraction": 1.0 if n_pubs else 0.0,
            "raw_origin_richness_S": 0,
            "effective_origin_diversity_D1": 0.0,
            "effective_origin_diversity_D2": 0.0,
            "apparent_evidence_inflation_ratio_I1": 0.0,
            "apparent_evidence_inflation_ratio_I2": 0.0,
            "hhi": 0.0,
            "top_origins": [],
            "bootstrap_95ci": {},
            "interpretation_note": "No resolved evidence origins observed in sample.",
        }

    # Fractional weight per publication (sums strictly to n_resolved)
    def _eval_sample(sample_pubs: list[str]) -> tuple[float, float, float, float, float]:
        weights: dict[str, float] = defaultdict(float)
        for p in sample_pubs:
            origs = pub_origins[p]
            if not origs:
                continue
            w = 1.0 / len(origs)
            for o in origs:
                weights[o] += w
        tot = sum(weights.values())
        if tot <= 0:
            return (0.0, 0.0, 0.0, 0.0, 0.0)
        probs = [v / tot for v in weights.values() if v > 0]
        hhi = sum(pr * pr for pr in probs)
        h_val = -sum(pr * math.log(pr) for pr in probs if pr > 0)
        d1 = math.exp(h_val)
        d2 = 1.0 / hhi if hhi > 0 else 0.0
        i1 = len(sample_pubs) / d1 if d1 > 0 else 0.0
        i2 = len(sample_pubs) / d2 if d2 > 0 else 0.0
        return (d1, d2, hhi, i1, i2)

    d1, d2, hhi, i1, i2 = _eval_sample(pubs_with_origin)

    raw_counts: Counter[str] = Counter()
    frac_weights: dict[str, float] = defaultdict(float)
    for p in pubs_with_origin:
        origs = pub_origins[p]
        for o in origs:
            raw_counts[o] += 1
            frac_weights[o] += 1.0 / len(origs)

    rng = np.random.default_rng(seed)
    b_d1, b_d2, b_i1, b_i2 = [], [], [], []
    if n_resolved >= 3 and n_bootstrap > 0:
        arr = np.array(pubs_with_origin, dtype=object)
        for _ in range(n_bootstrap):
            idxs = rng.integers(0, n_resolved, size=n_resolved)
            s_d1, s_d2, _h, s_i1, s_i2 = _eval_sample([arr[i] for i in idxs])
            b_d1.append(s_d1)
            b_d2.append(s_d2)
            b_i1.append(s_i1)
            b_i2.append(s_i2)

    def _ci(vals: list[float]) -> list[float]:
        if not vals:
            return [0.0, 0.0]
        lo, hi = np.percentile(vals, [2.5, 97.5])
        return [round(float(lo), 4), round(float(hi), 4)]

    top_origins = [
        {
            "origin_id": oid,
            "publication_mentions": int(cnt),
            "publication_share": round(cnt / n_resolved, 4),
            "fractional_weight": round(frac_weights[oid], 3),
            "fractional_share": round(frac_weights[oid] / n_resolved, 4),
        }
        for oid, cnt in raw_counts.most_common(15)
    ]

    return {
        "publication_count": n_pubs,
        "publications_with_resolved_origin": n_resolved,
        "unresolved_origin_fraction": round((n_pubs - n_resolved) / n_pubs, 4),
        "raw_origin_richness_S": len(raw_counts),
        "effective_origin_diversity_D1": round(d1, 4),
        "effective_origin_diversity_D2": round(d2, 4),
        "evenness_D2_over_S": round(d2 / len(raw_counts), 4) if raw_counts else 0.0,
        "hhi": round(hhi, 4),
        "top1_origin_share": top_origins[0]["publication_share"] if top_origins else 0.0,
        "top3_origin_fractional_share": round(sum(x["fractional_share"] for x in top_origins[:3]), 4),
        "apparent_evidence_inflation_ratio_I1": round(i1, 3),
        "apparent_evidence_inflation_ratio_I2": round(i2, 3),
        "bootstrap_95ci": {
            "D1_shannon_exp": _ci(b_d1),
            "D2_inv_simpson": _ci(b_d2),
            "I1_inflation_ratio": _ci(b_i1),
            "I2_inflation_ratio": _ci(b_i2),
            "n_bootstrap": n_bootstrap,
        },
        "top_origins": top_origins,
        "interpretation_note": (
            "Descriptive structural redundancy ratio (resolved publications divided by effective origin diversity). "
            "Does not claim statistical bias, invalidity, or misconduct."
        ),
    }


def compute_epistemic_concentration_index(
    *,
    pub_origins: dict[str, set[str]],
    pub_pipelines: dict[str, set[str]] | None = None,
    pub_institutions: dict[str, set[str]] | None = None,
    pub_funders: dict[str, set[str]] | None = None,
) -> dict[str, Any]:
    """Instrument 3: Multi-factor Epistemic Concentration Index (ECI) across data, method, institution, and funding layers."""
    layers: dict[str, dict[str, set[str]]] = {"data_origin": pub_origins}
    if pub_pipelines:
        layers["software_pipeline"] = pub_pipelines
    if pub_institutions:
        layers["institution_lineage"] = pub_institutions
    if pub_funders:
        layers["funding_program"] = pub_funders

    per_layer: dict[str, Any] = {}
    hhis: list[float] = []
    for name, mapping in layers.items():
        cnts: Counter[str] = Counter()
        resolved = 0
        for _p, vals in mapping.items():
            if vals:
                resolved += 1
                for v in vals:
                    cnts[v] += 1
        m = _hill_metrics_from_counts(list(cnts.values()))
        per_layer[name] = {
            "resolved_publications": resolved,
            "richness_S": int(m["richness_S"]),
            "hill_D1": m["hill_D1_shannon_exp"],
            "hill_D2": m["hill_D2_inv_simpson"],
            "hhi": m["hhi"],
            "top1_share": m["top1_share"],
            "top3_share": m["top3_share"],
            "top_entities": [{"id": k, "count": int(v)} for k, v in cnts.most_common(8)],
        }
        if resolved > 0:
            hhis.append(m["hhi"])

    # Geometric-mean / root-mean-square composite concentration across observed layers (0 = diffuse, 1 = single bottleneck)
    composite_eci = round(math.sqrt(sum(h * h for h in hhis) / len(hhis)), 4) if hhis else 0.0
    return {
        "epistemic_concentration_index": composite_eci,
        "layers_measured": list(per_layer.keys()),
        "per_layer": per_layer,
    }


def compute_corrected_covered_area_and_overlap(
    review_to_primary_studies: dict[str, set[str]],
    *,
    n_bootstrap: int = 300,
    seed: int = 20261224,
) -> dict[str, Any]:
    """Campaign I Instrument: Pieper et al. (2014) Corrected Covered Area (CCA) vs. Episteme Origin Diversity & SPOF trials.

    Formula: CCA = (N - r) / (r * c - r)
      where N = total primary-study occurrences across all reviews,
            r = number of unique primary studies (rows),
            c = number of reviews/meta-analyses (columns).
    Pieper thresholds: 0-5% slight, 6-10% moderate, 11-15% high, >15% very high overlap.
    """
    reviews = sorted(k for k, v in review_to_primary_studies.items() if v)
    c = len(reviews)
    if c < 2:
        return {"review_count_c": c, "unique_primary_studies_r": 0, "total_occurrences_N": 0, "cca": 0.0, "cca_band": "insufficient_reviews"}

    study_counts: Counter[str] = Counter()
    for rev in reviews:
        for s in review_to_primary_studies[rev]:
            study_counts[s] += 1

    r = len(study_counts)
    n_occ = sum(study_counts.values())
    denom = r * c - r
    cca = (n_occ - r) / denom if denom > 0 else 0.0

    if cca <= 0.05:
        band = "slight_0_5pct"
    elif cca <= 0.10:
        band = "moderate_6_10pct"
    elif cca <= 0.15:
        band = "high_11_15pct"
    else:
        band = "very_high_gt15pct"

    # Pairwise Jaccard matrix summary
    jaccards: list[float] = []
    max_pair: dict[str, Any] | None = None
    for i in range(c):
        sa = review_to_primary_studies[reviews[i]]
        for j in range(i + 1, c):
            sb = review_to_primary_studies[reviews[j]]
            inter = len(sa & sb)
            union = len(sa | sb)
            jac = inter / union if union else 0.0
            jaccards.append(jac)
            if max_pair is None or jac > max_pair["jaccard"]:
                max_pair = {
                    "review_a": reviews[i],
                    "review_b": reviews[j],
                    "shared_studies": inter,
                    "union_studies": union,
                    "jaccard": round(jac, 4),
                }

    # Episteme dependency-adjusted effective independent review count:
    # Each review gets credit sum_{s in rev} (1 / count(s)) / |rev|
    indep_review_equivalents = 0.0
    per_review_novelty: list[dict[str, Any]] = []
    for rev in reviews:
        st = review_to_primary_studies[rev]
        uniq_share = sum(1.0 / study_counts[s] for s in st) / len(st)
        indep_review_equivalents += uniq_share
        shared_with_others = sum(1 for s in st if study_counts[s] >= 2)
        per_review_novelty.append(
            {
                "review_id": rev,
                "primary_studies_cited": len(st),
                "shared_with_peer_reviews": shared_with_others,
                "shared_fraction": round(shared_with_others / len(st), 4),
                "dependency_adjusted_weight": round(uniq_share, 4),
            }
        )

    spof_studies = [
        {
            "primary_study_id": sid,
            "reviews_depending_on_study": int(cnt),
            "review_coverage_fraction": round(cnt / c, 4),
        }
        for sid, cnt in study_counts.most_common(12)
        if cnt >= 2
    ]

    # Bootstrap CI over reviews for CCA and effective independent reviews
    rng = np.random.default_rng(seed)
    b_cca = []
    if c >= 4 and n_bootstrap > 0:
        for _ in range(n_bootstrap):
            sample = [reviews[int(i)] for i in rng.integers(0, c, size=c)]
            sc: Counter[str] = Counter()
            for rv in sample:
                for s in review_to_primary_studies[rv]:
                    sc[s] += 1
            rb = len(sc)
            nb = sum(sc.values())
            db = rb * c - rb
            if db > 0:
                b_cca.append((nb - rb) / db)

    return {
        "review_count_c": c,
        "unique_primary_studies_r": r,
        "total_occurrences_N": n_occ,
        "studies_in_ge2_reviews": sum(1 for v in study_counts.values() if v >= 2),
        "cca": round(cca, 4),
        "cca_percent": round(cca * 100.0, 2),
        "cca_band_pieper_2014": band,
        "cca_bootstrap_95ci": (
            [round(float(np.percentile(b_cca, 2.5)), 4), round(float(np.percentile(b_cca, 97.5)), 4)]
            if b_cca
            else None
        ),
        "mean_pairwise_jaccard": round(float(np.mean(jaccards)), 4) if jaccards else 0.0,
        "median_pairwise_jaccard": round(float(np.median(jaccards)), 4) if jaccards else 0.0,
        "max_overlap_pair": max_pair,
        "episteme_effective_independent_reviews": round(indep_review_equivalents, 3),
        "episteme_synthesis_inflation_ratio": round(c / max(1e-9, indep_review_equivalents), 3),
        "spof_primary_studies": spof_studies,
        "per_review_novelty": per_review_novelty,
    }


def build_dependency_adjusted_evidence_graph(
    pub_origins: dict[str, set[str]],
    pub_weights: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Instrument 4: Dependency-Adjusted Evidence Graph preventing derivative publications from counting as independent corroboration.

    Every publication sharing origin o with m_o other publications receives origin-adjusted
    weight w_adj(p) = (1/|O(p)|) * sum_{o in O(p)} (1 / m_o), so the sum across all
    publications sharing origin o equals 1.0 origin-unit regardless of how many derivative
    papers were published on o.
    """
    origin_counts: Counter[str] = Counter()
    for _p, origs in pub_origins.items():
        for o in origs:
            origin_counts[o] += 1

    raw_support = 0.0
    adjusted_support = 0.0
    per_pub: list[dict[str, Any]] = []
    for p, origs in sorted(pub_origins.items()):
        w_raw = float((pub_weights or {}).get(p, 1.0))
        raw_support += w_raw
        if not origs:
            w_adj = w_raw  # unresolved origin kept transparent, flagged separately
            state = "unresolved_origin_unadjusted"
        else:
            # Downweight strictly by shared origin multiplicity
            w_adj = w_raw * (sum(1.0 / origin_counts[o] for o in origs) / len(origs))
            state = "dependency_adjusted"
        adjusted_support += w_adj
        per_pub.append(
            {
                "pub_id": p,
                "raw_weight": round(w_raw, 4),
                "dependency_adjusted_weight": round(w_adj, 4),
                "origin_count": len(origs),
                "state": state,
            }
        )

    return {
        "raw_publication_support": round(raw_support, 3),
        "dependency_adjusted_support": round(adjusted_support, 3),
        "compression_factor": round(raw_support / max(1e-9, adjusted_support), 3) if raw_support > 0 else 0.0,
        "distinct_origins": len(origin_counts),
        "sample_adjusted_weights": per_pub[:20],
    }


def compute_spof_and_counterfactual_resilience(
    pub_origins: dict[str, set[str]],
) -> dict[str, Any]:
    """Instrument 5 & 6: Scientific Single-Point-of-Failure (SPOF) & Counterfactual Evidence Resilience.

    Measures what fraction of a literature cluster retains >=1 remaining underlying
    evidence origin when the top-1, top-2, and top-3 origins are removed counterfactually.
    """
    resolved_pubs = {p: set(o) for p, o in pub_origins.items() if o}
    n = len(resolved_pubs)
    if n == 0:
        return {"resolved_publications": 0, "spof_origins": [], "counterfactual_removals": []}

    origin_pubs: dict[str, set[str]] = defaultdict(set)
    for p, origs in resolved_pubs.items():
        for o in origs:
            origin_pubs[o].add(p)

    # Exclusive dependency: publications that depend ONLY on origin o (0 backup origins)
    ranked = sorted(origin_pubs.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    spof_list = []
    for oid, pset in ranked[:10]:
        exclusive = sum(1 for p in pset if len(resolved_pubs[p]) == 1)
        spof_list.append(
            {
                "origin_id": oid,
                "affected_publications": len(pset),
                "affected_fraction": round(len(pset) / n, 4),
                "sole_origin_publications": exclusive,
                "sole_origin_collapse_fraction": round(exclusive / n, 4),
                "multi_origin_buffered_publications": len(pset) - exclusive,
            }
        )

    removals = []
    for k in (1, 2, 3, 5):
        removed = {oid for oid, _ in ranked[:k]}
        surviving_pubs = sum(1 for p, origs in resolved_pubs.items() if bool(origs - removed))
        fully_unaffected = sum(1 for p, origs in resolved_pubs.items() if not (origs & removed))
        removals.append(
            {
                "top_k_removed": k,
                "removed_origins": sorted(removed),
                "surviving_with_alt_origin": surviving_pubs,
                "surviving_fraction": round(surviving_pubs / n, 4),
                "collapse_fraction": round(1.0 - surviving_pubs / n, 4),
                "fully_unaffected_fraction": round(fully_unaffected / n, 4),
            }
        )

    return {
        "resolved_publications": n,
        "spof_origins": spof_list,
        "counterfactual_removals": removals,
        "interpretation_note": (
            "Counterfactual origin removal quantifies structural concentration and single-source exposure; "
            "it does not imply that the removed cohort or benchmark is flawed."
        ),
    }


def compute_temporal_dependency_accumulation(
    pub_year_and_origins: list[tuple[int, str, set[str]]],
) -> dict[str, Any]:
    """Instrument 7: Temporal Dependency Accumulation across cumulative publication years.

    Examines whether effective origin diversity D2 grows proportionally with publication
    count N_pub(t), stagnates, or falls behind (increasing inflation ratio I2 over time).
    """
    valid = [(int(y), p, set(o)) for y, p, o in pub_year_and_origins if y is not None and o]
    if not valid:
        return {"years": [], "trend_classification": "insufficient_data"}

    years = sorted({y for y, _p, _o in valid})
    series = []
    for yr in years:
        cum = {p: o for y, p, o in valid if y <= yr}
        yr_only = {p: o for y, p, o in valid if y == yr}
        cum_div = compute_effective_evidence_origin_diversity(cum, n_bootstrap=0)
        yr_div = compute_effective_evidence_origin_diversity(yr_only, n_bootstrap=0)
        series.append(
            {
                "year": yr,
                "annual_publications": len(yr_only),
                "annual_effective_D2": yr_div["effective_origin_diversity_D2"],
                "cumulative_publications": len(cum),
                "cumulative_richness_S": cum_div["raw_origin_richness_S"],
                "cumulative_effective_D2": cum_div["effective_origin_diversity_D2"],
                "cumulative_inflation_I2": cum_div["apparent_evidence_inflation_ratio_I2"],
                "cumulative_top1_share": cum_div["top1_origin_share"],
            }
        )

    # Trend slope of cumulative inflation ratio I2 over time
    if len(series) >= 3:
        xs = np.array([row["year"] for row in series], dtype=float)
        ys_i2 = np.array([row["cumulative_inflation_I2"] for row in series], dtype=float)
        ys_d2 = np.array([row["cumulative_effective_D2"] for row in series], dtype=float)
        slope_i2 = float(np.polyfit(xs, ys_i2, 1)[0])
        slope_d2 = float(np.polyfit(xs, ys_d2, 1)[0])
        # Publication-to-diversity elasticity: delta_log(D2) / delta_log(N)
        n0, n1 = max(1, series[0]["cumulative_publications"]), max(1, series[-1]["cumulative_publications"])
        d0, d1 = max(1e-6, series[0]["cumulative_effective_D2"]), max(1e-6, series[-1]["cumulative_effective_D2"])
        elasticity = (math.log(d1) - math.log(d0)) / math.log(n1 / n0) if n1 > n0 else 0.0
        if slope_i2 > 0.25 and elasticity < 0.35:
            trend = "accelerating_dependency_concentration"
        elif slope_i2 > 0.05:
            trend = "moderate_dependency_accumulation"
        elif elasticity >= 0.70:
            trend = "broadly_diversifying"
        else:
            trend = "stable_or_stagnant_diversity"
    else:
        slope_i2 = 0.0
        slope_d2 = 0.0
        elasticity = 0.0
        trend = "short_span"

    return {
        "first_year": years[0],
        "last_year": years[-1],
        "inflation_I2_annual_slope": round(slope_i2, 4),
        "effective_D2_annual_slope": round(slope_d2, 4),
        "diversity_to_publication_elasticity": round(elasticity, 4),
        "trend_classification": trend,
        "yearly_series": series,
    }


def compute_replication_independence_index(
    pub_origins: dict[str, set[str]],
    pub_pipelines: dict[str, set[str]] | None = None,
) -> dict[str, Any]:
    """Instrument 8: Replication Independence Index distinguishing independent replication from overlapping secondary reanalysis.

    Computes the fraction of publication pairs (i, j) that share ZERO primary evidence
    origins (data-independent pairs), and separately the fraction that share neither
    primary origins nor identical analytical software pipelines (strictly independent pairs).
    """
    pubs = sorted(p for p, o in pub_origins.items() if o)
    n = len(pubs)
    if n < 2:
        return {"resolved_publications": n, "pair_count": 0, "data_independent_pair_fraction": 0.0, "strict_independent_pair_fraction": 0.0}

    # Cap exhaustive pairing smoothly for large N via deterministic strided pairs if n > 400
    data_indep = 0
    strict_indep = 0
    same_origin_same_pipe = 0
    multi_origin_pubs = sum(1 for p in pubs if len(pub_origins[p]) >= 2)
    pipes = pub_pipelines or {}

    total_pairs = 0
    for i in range(n):
        oa = pub_origins[pubs[i]]
        pa = pipes.get(pubs[i], set())
        for j in range(i + 1, n):
            ob = pub_origins[pubs[j]]
            pb = pipes.get(pubs[j], set())
            total_pairs += 1
            disjoint_data = len(oa & ob) == 0
            disjoint_pipe = (not pa or not pb) or (len(pa & pb) == 0)
            if disjoint_data:
                data_indep += 1
                if disjoint_pipe:
                    strict_indep += 1
            elif pa and pb and len(pa & pb) > 0:
                same_origin_same_pipe += 1

    return {
        "resolved_publications": n,
        "multi_origin_replication_publications": multi_origin_pubs,
        "multi_origin_publication_fraction": round(multi_origin_pubs / n, 4),
        "pair_count": total_pairs,
        "data_independent_pair_fraction": round(data_indep / total_pairs, 4),
        "strict_independent_pair_fraction": round(strict_indep / total_pairs, 4),
        "overlapping_data_and_pipeline_pair_fraction": round(same_origin_same_pipe / total_pairs, 4),
        "replication_independence_index": round(
            0.5 * (data_indep / total_pairs) + 0.5 * (multi_origin_pubs / n), 4
        ),
    }


def summarize_graph_episteme_bundle(
    g: EvidenceDependencyGraph,
    *,
    n_bootstrap: int = 400,
) -> dict[str, Any]:
    """Run all core Project EPISTEME quantitative instruments over an EvidenceDependencyGraph."""
    pub_origins = {pid: set(g.pub_to_origins.get(pid, ())) for pid in g.publications}
    pub_pipes = {pid: set(g.pub_to_pipelines.get(pid, ())) for pid in g.publications}
    pub_insts = {pid: set(g.pub_to_institutions.get(pid, ())) for pid in g.publications}
    dated = [
        (meta["pub_year"], pid, pub_origins[pid])
        for pid, meta in g.publications.items()
        if meta.get("pub_year") is not None
    ]
    return {
        "graph_summary": g.summary(),
        "effective_evidence_origin_diversity": compute_effective_evidence_origin_diversity(
            pub_origins, n_bootstrap=n_bootstrap
        ),
        "epistemic_concentration": compute_epistemic_concentration_index(
            pub_origins=pub_origins,
            pub_pipelines=pub_pipes if any(pub_pipes.values()) else None,
            pub_institutions=pub_insts if any(pub_insts.values()) else None,
        ),
        "dependency_adjusted_graph": build_dependency_adjusted_evidence_graph(pub_origins),
        "spof_and_counterfactual_resilience": compute_spof_and_counterfactual_resilience(pub_origins),
        "temporal_dependency_accumulation": compute_temporal_dependency_accumulation(dated),
        "replication_independence": compute_replication_independence_index(pub_origins, pub_pipes),
    }
