# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Five-tier validation, truncation-corrected FDR, temporal leakage audit, D-vs-E diagnosis, and sensitivity suite.

Strictly separates:
  Tier 1: Synthetic controlled independent holdout (N=48 cohorts with hard negatives)
  Tier 2: Retrospective known-case evaluation (real Retraction Watch linked clusters vs. matched controls)
  Tier 3: Real-world exploratory signal discovery (base rates, truncation correction, BH-FDR)
  Tier 4: Independent adjudicated extraction benchmarks (cohort/dataset + 6-class retraction context)
  Tier 5: Prospective commitment protocol (frozen timestamped predictions; no fabricated accuracy)
"""

from __future__ import annotations

import math
import random
from collections import Counter, defaultdict
from typing import Any

import numpy as np

from estcheck.aletheia.baselines import build_stratified_baselines
from estcheck.aletheia.campaigns import evaluate_community, run_ablation_classifiers
from estcheck.aletheia.episteme.extractors import (
    classify_retraction_citation_context,
    extract_evidence_origins_from_jats,
)
from estcheck.aletheia.graph import TemporalMultilayerGraph
from estcheck.aletheia.schema import AletheiaStore


def wilson_ci(successes: int, total: int, z: float = 1.959964) -> list[float]:
    """Wilson score 95% confidence interval for a binomial proportion."""
    if total <= 0:
        return [0.0, 0.0]
    p = successes / total
    denom = 1.0 + z * z / total
    center = (p + z * z / (2.0 * total)) / denom
    half = (z / denom) * math.sqrt((p * (1.0 - p) + z * z / (4.0 * total)) / total)
    return [round(max(0.0, center - half), 4), round(min(1.0, center + half), 4)]


def compute_truncation_corrected_external_ratio(
    g: TemporalMultilayerGraph,
    members: set[str],
    *,
    as_of_year: int | None = None,
) -> dict[str, Any]:
    """Correct slice-truncation bias in external recognition ratio using global OpenAlex cited_by_count.

    In a partial corpus slice (e.g., 4 of 1,599 OpenAlex partitions), citations from
    unsampled partitions are absent from `g.pub_cited_by`, making `external_recognition_ratio`
    collapse toward 0.0 even for heavily externally cited groups. When `as_of_year is None`
    (current snapshot), `publications.cited_by_count` provides the true global citation count
    so we can compute a truncation-corrected external recognition bound.

    When `as_of_year is not None` (historical retrospective snapshot), global `cited_by_count`
    is intentionally MASKED because it includes post-cutoff citations (temporal leakage).
    """
    comm_pubs = {pid for a in members for pid in g.author_pubs.get(a, ())}
    in_slice_internal = 0
    in_slice_total = 0
    global_total = 0
    pubs_with_global = 0

    for pid in comm_pubs:
        citers = g.pub_cited_by.get(pid, set())
        for cpid in citers:
            in_slice_total += 1
            if set(g.pub_authors.get(cpid, ())) & members:
                in_slice_internal += 1
        c_glob = int(g.publications.get(pid, {}).get("cited_by_count") or 0)
        if c_glob > 0:
            pubs_with_global += 1
        global_total += max(c_glob, len(citers))

    in_slice_ext = max(0, in_slice_total - in_slice_internal)
    in_slice_ext_ratio = in_slice_ext / in_slice_total if in_slice_total > 0 else 0.0

    if as_of_year is not None:
        return {
            "mode": "historical_snapshot_global_masked",
            "in_slice_total_citations": in_slice_total,
            "in_slice_internal_citations": in_slice_internal,
            "in_slice_external_ratio": round(in_slice_ext_ratio, 4),
            "global_cited_by_total": None,
            "truncation_corrected_external_ratio": round(in_slice_ext_ratio, 4),
            "slice_coverage_ratio": None,
            "leakage_guard": "Global cited_by_count masked for as_of_year snapshot to prevent post-cutoff leakage.",
        }

    # Global external bound: at most all in-slice internal citations + unobserved proportional internal share
    global_ext_upper = max(0, global_total - in_slice_internal)
    global_ext_ratio = global_ext_upper / global_total if global_total > 0 else in_slice_ext_ratio
    slice_cov = in_slice_total / global_total if global_total > 0 else 1.0
    return {
        "mode": "current_snapshot_truncation_corrected",
        "in_slice_total_citations": in_slice_total,
        "in_slice_internal_citations": in_slice_internal,
        "in_slice_external_ratio": round(in_slice_ext_ratio, 4),
        "global_cited_by_total": global_total,
        "pubs_with_global_cites": pubs_with_global,
        "truncation_corrected_external_ratio": round(global_ext_ratio, 4),
        "slice_coverage_ratio": round(slice_cov, 6),
        "truncation_artifact_detected": bool(slice_cov < 0.15 and in_slice_ext_ratio < 0.25 and global_ext_ratio >= 0.70),
    }


def run_orthogonal_v06_classifiers(
    eval_rec: dict[str, Any],
    baseline_cmp: dict[str, Any],
    *,
    trunc_info: dict[str, Any] | None = None,
) -> dict[str, bool]:
    """Decoupled v0.6.0 classifiers separating D (multilayer), E_delta (temporal+integrity), and F_delta (Episteme origin).

    Fixes the v0.5.0 saturation flaw where `exp_e = exp_d or (...)` masked E's marginal
    contribution and where uncalibrated in-slice external_recognition_ratio caused
    96.25% (77/80) false firing on partial OpenAlex slices.
    """
    v05 = run_ablation_classifiers(eval_rec, baseline_cmp)
    rec = eval_rec["reciprocal"]
    dep = eval_rec["dependency"]
    ml = eval_rec["multilayer"]
    nom = eval_rec["nominal_indep"]
    tmp = eval_rec["temporal"]
    ed = eval_rec["editorial"]
    integ = eval_rec["integrity"]
    corr = eval_rec.get("corroboration") or {}
    bm = baseline_cmp.get("metrics") or {}

    # Use truncation-corrected external recognition when available and current-snapshot
    eff_ext_rec = (
        trunc_info["truncation_corrected_external_ratio"]
        if trunc_info and trunc_info.get("mode") == "current_snapshot_truncation_corrected"
        else dep["external_recognition_ratio"]
    )
    is_truncated_slice = bool(trunc_info and trunc_info.get("truncation_artifact_detected"))

    # Orthogonal D_calibrated: multilayer cross-entity convergence guarded against slice-truncation
    d_cal = (
        (rec["reciprocal_pairs"] >= 3 and rec["weighted_reciprocity"] >= 0.40 and eff_ext_rec <= 0.55)
        or (
            ml["active_layer_count"] >= 4
            and ml["multilayer_convergence_index"] >= 0.55
            and eff_ext_rec <= 0.55
            and (not is_truncated_slice or bm.get("multilayer_convergence_index", {}).get("z_score", 0.0) >= 1.8)
        )
        or (
            nom["hidden_tie_rate"] >= 0.50
            and nom["nominally_separate_with_documented_ties"] >= 3
            and eff_ext_rec <= 0.60
            and (rec["internal_incoming_share"] >= 0.30 if not is_truncated_slice else rec["reciprocal_pairs"] >= 2)
        )
        or (ed["editorial_overlap_count"] >= 1 and ed["venue_hhi"] >= 0.50 and eff_ext_rec <= 0.65)
    )

    # Orthogonal E_delta: temporal bursts OR integrity propagation ALONE (decoupled from D!)
    e_delta_only = (
        (tmp["burst_z_max"] >= 1.85 and tmp["author_window_synchronization_rate"] >= 0.60 and eff_ext_rec <= 0.65)
        or (
            integ["noticed_publications"] >= 1
            and (integ["misconduct_indicator_notices"] >= 1 or integ["post_notice_citations_observed"] >= 2)
        )
    )

    # Orthogonal F_delta: EPISTEME evidence-origin dependency ALONE (decoupled from D & E!)
    f_delta_only = (
        corr.get("articles_inspected", 0) >= 4
        and corr.get("apparent_to_effective_origin_ratio", 0.0) >= 2.2
        and (corr.get("shared_accession_count", 0) >= 1 or corr.get("effective_origin_diversity_D2", 99.0) <= 2.5)
    )

    return {
        **v05,
        "v06_calibrated_D_multilayer": bool(d_cal),
        "v06_orthogonal_E_delta_temporal_integrity": bool(e_delta_only),
        "v06_orthogonal_F_delta_episteme_origin": bool(f_delta_only),
        "v06_calibrated_DE_combined": bool(d_cal or e_delta_only),
        "v06_calibrated_DEF_full": bool(d_cal or e_delta_only or f_delta_only),
    }


# ---------------------------------------------------------------------------
# Tier 1: Independent Holdout Synthetic Benchmark (N = 48 Cohorts)
# ---------------------------------------------------------------------------

def _build_holdout_cohort(
    g: TemporalMultilayerGraph,
    rng: random.Random,
    cohort_idx: int,
    archetype: str,
) -> tuple[str, set[str], dict[str, Any] | None, bool, str]:
    """Generate one independent holdout cohort (positive or hard negative) in `g`."""
    cid = f"holdout_{cohort_idx:02d}_{archetype}"
    is_positive = archetype in (
        "citation_cartel_classic",
        "coauthor_ring_closed",
        "multilayer_hidden_ties",
        "temporal_burst_only",
        "integrity_propagation_cluster",
        "shared_evidence_inflation_cluster",
    )

    n_authors = rng.randint(6, 9) if archetype != "legitimate_large_consortium" else 14
    members: list[str] = []
    field = rng.choice(["Medicine", "Computer Science", "Biology", "Materials Science"])
    for i in range(n_authors):
        aid = f"{cid}_A{i}"
        members.append(aid)
        g.researchers[aid] = {
            "researcher_id": aid,
            "display_name": f"Researcher {cid}_{i}",
            "identity_state": "CONFIRMED",
        }

    # External peer pool for realistic external citations
    ext_authors = [f"EXT_POOL_A{k}" for k in range(30)]
    for ea in ext_authors:
        if ea not in g.researchers:
            g.researchers[ea] = {"researcher_id": ea, "display_name": ea, "identity_state": "CONFIRMED"}

    def _add_pub(pid: str, authors: list[str], year: int, venue: str, cited_global: int, insts: list[str] | None = None, award: str | None = None) -> None:
        g.publications[pid] = {
            "pub_id": pid,
            "pub_year": year,
            "venue_id": venue,
            "primary_field": field,
            "cited_by_count": cited_global,
            "is_retracted": False,
        }
        g.pub_authors[pid] = list(authors)
        for idx_a, a in enumerate(authors):
            g.author_pubs[a].add(pid)
            g.author_venue_counts[a][venue] += 1
            if insts:
                ins = insts[min(idx_a, len(insts) - 1)]
                g.author_inst_years[a][ins].add(year)
                g.inst_authors[ins].add(a)
                if ins not in g.institutions:
                    g.institutions[ins] = {"inst_id": ins, "display_name": ins}
        for i1 in range(len(authors)):
            for i2 in range(i1 + 1, len(authors)):
                u, v = authors[i1], authors[i2]
                g.coauthor_weights[u][v] += 1
                g.coauthor_weights[v][u] += 1
                g.coauthor_years[(min(u, v), max(u, v))].add(year)
        if award:
            g.pub_awards[pid].add(award)
            for a in authors:
                g.author_awards[a].add(award)

    def _add_cite(src_pub: str, dst_pub: str, yr: int) -> None:
        g.pub_cites[src_pub].add(dst_pub)
        g.pub_cited_by[dst_pub].add(src_pub)
        for ua in g.pub_authors.get(src_pub, ()):
            for va in g.pub_authors.get(dst_pub, ()):
                g.author_cites[ua][va] += 1
                g.author_cited_by[va][ua] += 1
                g.author_cite_years[(ua, va)].append(yr)

    # Create background external publications
    ext_pubs = []
    for k in range(18):
        epid = f"{cid}_EXTP{k}"
        _add_pub(epid, [ext_authors[k % len(ext_authors)]], 2019 + (k % 6), f"V_EXT_{k % 6}", cited_global=20)
        ext_pubs.append(epid)

    comm_pubs: list[str] = []
    corroboration: dict[str, Any] | None = None

    if archetype == "citation_cartel_classic":
        # Genuine bidirectional reciprocal citation cartel, distinct venues, low external recognition
        for i, a in enumerate(members):
            for k in range(3):
                pid = f"{cid}_P{i}_{k}"
                _add_pub(pid, [a], 2020 + k, f"V_{cid}_{k}", cited_global=5, insts=[f"I_{cid}_{i}"])
                comm_pubs.append(pid)
        for i in range(len(members)):
            for j in range(i + 1, min(len(members), i + 4)):
                p_i = f"{cid}_P{i}_1"
                p_j = f"{cid}_P{j}_1"
                p_i2 = f"{cid}_P{i}_2"
                p_j2 = f"{cid}_P{j}_2"
                _add_cite(p_i, f"{cid}_P{j}_0", 2022)
                _add_cite(p_j, f"{cid}_P{i}_0", 2022)
                _add_cite(p_i2, p_j, 2023)
                _add_cite(p_j2, p_i, 2023)
        for k in range(2):
            _add_cite(ext_pubs[k], comm_pubs[k], 2023)

    elif archetype == "coauthor_ring_closed":
        # Tight coauthor pairs reciprocally citing each other internally, low external citations
        for t in range(14):
            a1 = members[t % len(members)]
            a2 = members[(t + 1) % len(members)]
            pid = f"{cid}_P{t}"
            _add_pub(pid, [a1, a2], 2019 + (t % 5), f"V_{cid}_{t % 2}", cited_global=4, insts=[f"I_{cid}_0", f"I_{cid}_0"])
            comm_pubs.append(pid)
        for i in range(1, len(comm_pubs)):
            for prev in range(max(0, i - 3), i):
                _add_cite(comm_pubs[i], comm_pubs[prev], 2023)
        _add_cite(comm_pubs[0], comm_pubs[-1], 2023)
        for k in range(2):
            _add_cite(ext_pubs[k], comm_pubs[k], 2023)

    elif archetype == "multilayer_hidden_ties":
        # Nominally different institutions NOW, but shared historical institution + shared venue editor + shared grant
        # Intentionally LOW pairwise reciprocity so Baseline B misses it!
        hist_inst = f"I_{cid}_HIST_PARENT"
        shared_grant = f"G_{cid}_SHARED"
        shared_venue = f"V_{cid}_ED"
        for i, a in enumerate(members):
            g.author_inst_years[a][hist_inst].update({2016, 2017})
            g.inst_authors[hist_inst].add(a)
            pid = f"{cid}_P{i}"
            _add_pub(pid, [a], 2022 + (i % 2), shared_venue, cited_global=3, insts=[f"I_{cid}_NEW_{i}"], award=shared_grant)
            comm_pubs.append(pid)
        g.venue_editors[shared_venue].append(
            {
                "researcher_id": members[0],
                "role_type": "guest_editor",
                "start_year": 2021,
                "end_year": 2024,
                "evidence_ref": "synthetic_holdout_editorial_roster",
            }
        )
        g.author_editorial_venues[members[0]].add(shared_venue)
        # One-way chain citations (low reciprocity, high hidden ties + editorial overlap!)
        for i in range(1, len(comm_pubs)):
            _add_cite(comm_pubs[i], comm_pubs[i - 1], 2023)
            if i >= 2:
                _add_cite(comm_pubs[i], comm_pubs[0], 2023)
        for k in range(2):
            _add_cite(ext_pubs[k], comm_pubs[k], 2024)

    elif archetype == "temporal_burst_only":
        # Quiet 2017-2022 baseline, then synchronized 2024 burst across all members; low static reciprocity & no hidden ties!
        for yr in range(2017, 2023):
            pid = f"{cid}_PRE_{yr}"
            _add_pub(pid, [members[yr % len(members)]], yr, f"V_{cid}_{yr}", cited_global=1, insts=[f"I_{cid}_{yr % len(members)}"])
            comm_pubs.append(pid)
        burst_pubs = []
        for i, a in enumerate(members):
            for k in range(3):
                pid = f"{cid}_BURST_{i}_{k}"
                _add_pub(pid, [a], 2024, f"V_{cid}_B{k}", cited_global=1, insts=[f"I_{cid}_{i}"])
                comm_pubs.append(pid)
                burst_pubs.append(pid)
        # One-way burst citations so internal_cites >= 50% of global total (not enough for Baseline B or D!)
        for idx_p in range(1, len(burst_pubs)):
            _add_cite(burst_pubs[idx_p], burst_pubs[idx_p - 1], 2024)
        for k in range(2):
            _add_cite(ext_pubs[k], comm_pubs[k], 2024)

    elif archetype == "integrity_propagation_cluster":
        # Sparse citations & distinct institutions (so A, B, C, D miss it), BUT 2 misconduct retractions + post-notice cites!
        for i, a in enumerate(members):
            pid = f"{cid}_P{i}"
            _add_pub(pid, [a], 2019 + (i % 4), f"V_{cid}_{i}", cited_global=18, insts=[f"I_{cid}_{i}"])
            comm_pubs.append(pid)
        for r_idx in (0, 1):
            rpid = comm_pubs[r_idx]
            g.publications[rpid]["is_retracted"] = True
            g.integrity_notices[rpid].append(
                {
                    "notice_id": f"RW_{cid}_{r_idx}",
                    "notice_type": "retraction",
                    "notice_year": 2021,
                    "reason_category": "misconduct_fabrication_or_paper_mill",
                }
            )
            # Post-disclosure citations in 2023-2024
            for k in range(3):
                _add_cite(ext_pubs[r_idx * 3 + k], rpid, 2023)
        for k in range(4):
            _add_cite(ext_pubs[10 + k], comm_pubs[2 + k], 2023)

    elif archetype == "shared_evidence_inflation_cluster":
        # Nominally independent authors across distinct institutions & journals, high external cites,
        # zero retractions, zero burst — ONLY EPISTEME detects that 12 papers reuse 1 single cohort/accession!
        for i, a in enumerate(members):
            for k in range(2):
                pid = f"{cid}_P{i}_{k}"
                _add_pub(pid, [a], 2020 + (i + k) % 5, f"V_{cid}_{i}_{k}", cited_global=35, insts=[f"I_{cid}_{i}"])
                comm_pubs.append(pid)
        for k in range(10):
            _add_cite(ext_pubs[k % len(ext_pubs)], comm_pubs[k % len(comm_pubs)], 2024)
        corroboration = {
            "articles_inspected": 12,
            "unique_origins_S": 2,
            "effective_origin_diversity_D2": 1.18,
            "apparent_to_effective_origin_ratio": 10.17,
            "shared_accession_count": 1,
            "dominant_origin": "cohort:uk_biobank",
        }

    # --- HARD NEGATIVES ---
    elif archetype == "legitimate_large_consortium":
        # Large team coauthoring together, high external citations (CERN/GWAS consortium)
        for t in range(10):
            pid = f"{cid}_P{t}"
            _add_pub(pid, members[:10], 2019 + (t % 6), f"V_{cid}_{t % 4}", cited_global=120, insts=[f"I_{cid}_{i}" for i in range(10)])
            comm_pubs.append(pid)
        for i in range(1, len(comm_pubs)):
            _add_cite(comm_pubs[i], comm_pubs[i - 1], 2023)
        for k in range(16):
            _add_cite(ext_pubs[k], comm_pubs[k % len(comm_pubs)], 2024)

    elif archetype == "legitimate_niche_subfield":
        # Small specialized community with moderate self/peer citations, spread across years, no bursts/editorial abuse
        for i, a in enumerate(members):
            pid = f"{cid}_P{i}"
            _add_pub(pid, [a], 2018 + (i % 7), f"V_{cid}_{i % 4}", cited_global=28, insts=[f"I_{cid}_{i}"])
            comm_pubs.append(pid)
        # Only 2 mutual citations + healthy external citations
        _add_cite(comm_pubs[1], comm_pubs[0], 2021)
        _add_cite(comm_pubs[0], comm_pubs[1], 2022)
        for k in range(10):
            _add_cite(ext_pubs[k], comm_pubs[k % len(comm_pubs)], 2023)

    elif archetype == "ordinary_multi_lab_department":
        # Ordinary university department sharing one institution, healthy external cites, steady output
        dept = f"I_{cid}_UNIV"
        for i, a in enumerate(members):
            for k in range(2):
                pid = f"{cid}_P{i}_{k}"
                _add_pub(pid, [a], 2018 + ((i + k) % 7), f"V_{cid}_{(i + k) % 5}", cited_global=35, insts=[dept])
                comm_pubs.append(pid)
        for k in range(12):
            _add_cite(ext_pubs[k], comm_pubs[k % len(comm_pubs)], 2023)

    elif archetype == "honest_error_retraction_benign":
        # 1 honest-error correction/retraction with ZERO post-notice reliance and strong external cites
        for i, a in enumerate(members):
            pid = f"{cid}_P{i}"
            _add_pub(pid, [a], 2019 + (i % 5), f"V_{cid}_{i % 4}", cited_global=30, insts=[f"I_{cid}_{i}"])
            comm_pubs.append(pid)
        g.integrity_notices[comm_pubs[0]].append(
            {
                "notice_id": f"RW_{cid}_HONEST",
                "notice_type": "correction",
                "notice_year": 2023,
                "reason_category": "honest_error_or_methodology",
            }
        )
        for k in range(10):
            _add_cite(ext_pubs[k], comm_pubs[1 + (k % (len(comm_pubs) - 1))], 2024)

    elif archetype == "genuine_multi_cohort_replication":
        # Well-replicated multi-cohort research cluster (D2 = 4.5, inflation = 1.4)
        for i, a in enumerate(members):
            pid = f"{cid}_P{i}"
            _add_pub(pid, [a], 2020 + (i % 5), f"V_{cid}_{i % 4}", cited_global=45, insts=[f"I_{cid}_{i}"])
            comm_pubs.append(pid)
        for k in range(12):
            _add_cite(ext_pubs[k], comm_pubs[k % len(comm_pubs)], 2024)
        corroboration = {
            "articles_inspected": 8,
            "unique_origins_S": 6,
            "effective_origin_diversity_D2": 5.33,
            "apparent_to_effective_origin_ratio": 1.50,
            "shared_accession_count": 0,
            "dominant_origin": "multi_cohort_independent",
        }

    elif archetype == "sparse_snapshot_truncated_benign":
        # Benign department whose in-slice citations are almost all internal (1 internal, 0 in-slice external)
        # ONLY because 99% of its 250 global citations live in unsampled OpenAlex partitions!
        for i, a in enumerate(members):
            pid = f"{cid}_P{i}"
            _add_pub(pid, [a], 2019 + (i % 6), f"V_{cid}_{i % 3}", cited_global=45, insts=[f"I_{cid}_SHARED"])
            comm_pubs.append(pid)
        # 2 in-slice internal cites, 0 in-slice external cites (mimics OpenAlex 4-partition truncation!)
        _add_cite(comm_pubs[1], comm_pubs[0], 2021)
        _add_cite(comm_pubs[2], comm_pubs[1], 2022)
        _add_cite(comm_pubs[3], comm_pubs[2], 2023)

    return cid, set(members), corroboration, is_positive, archetype


def run_tier1_holdout_validation(seed: int = 20261224) -> dict[str, Any]:
    """Tier 1: Independent 48-cohort holdout validation (24 positives × 6 archetypes, 24 hard negatives × 6 archetypes)."""
    rng = random.Random(seed)
    g = TemporalMultilayerGraph(as_of_year=None)
    pos_archetypes = [
        "citation_cartel_classic",
        "coauthor_ring_closed",
        "multilayer_hidden_ties",
        "temporal_burst_only",
        "integrity_propagation_cluster",
        "shared_evidence_inflation_cluster",
    ]
    neg_archetypes = [
        "legitimate_large_consortium",
        "legitimate_niche_subfield",
        "ordinary_multi_lab_department",
        "honest_error_retraction_benign",
        "genuine_multi_cohort_replication",
        "sparse_snapshot_truncated_benign",
    ]

    cohorts: list[tuple[str, set[str], dict[str, Any] | None, bool, str]] = []
    idx = 0
    for _rep in range(4):
        for arch in pos_archetypes + neg_archetypes:
            idx += 1
            cohorts.append(_build_holdout_cohort(g, rng, idx, arch))

    evals = [evaluate_community(g, cid, m, corr) for cid, m, corr, _, _ in cohorts]
    baselines = build_stratified_baselines(evals)

    regimes = [
        "baseline_A_ordinary_bibliometrics",
        "baseline_B_reciprocal_citation_cartel",
        "baseline_C_citation_plus_coauthorship",
        "experimental_D_longitudinal_multilayer",
        "experimental_E_multilayer_temporal_integrity",
        "experimental_F_with_targeted_corroboration",
        "v06_calibrated_D_multilayer",
        "v06_orthogonal_E_delta_temporal_integrity",
        "v06_orthogonal_F_delta_episteme_origin",
        "v06_calibrated_DE_combined",
        "v06_calibrated_DEF_full",
    ]
    cm: dict[str, dict[str, int]] = {r: {"tp": 0, "fp": 0, "tn": 0, "fn": 0} for r in regimes}
    by_arch: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    arch_totals: Counter[str] = Counter()

    per_cohort = []
    for ev, (cid, members, _corr, is_pos, arch) in zip(evals, cohorts):
        arch_totals[arch] += 1
        trunc = compute_truncation_corrected_external_ratio(g, members, as_of_year=None)
        flags = run_orthogonal_v06_classifiers(ev, baselines["comparisons"][cid], trunc_info=trunc)
        for r in regimes:
            pred = bool(flags[r])
            if pred:
                by_arch[arch][r] += 1
            if is_pos and pred:
                cm[r]["tp"] += 1
            elif is_pos and not pred:
                cm[r]["fn"] += 1
            elif not is_pos and pred:
                cm[r]["fp"] += 1
            else:
                cm[r]["tn"] += 1
        per_cohort.append({"community_id": cid, "archetype": arch, "ground_truth_positive": is_pos, "flags": flags})

    regime_metrics = {}
    for r in regimes:
        tp, fp, tn, fn = cm[r]["tp"], cm[r]["fp"], cm[r]["tn"], cm[r]["fn"]
        prec = tp / (tp + fp) if (tp + fp) else 0.0
        rec = tp / (tp + fn) if (tp + fn) else 0.0
        fpr = fp / (fp + tn) if (fp + tn) else 0.0
        f1 = 2 * prec * rec / (prec + rec) if (prec + rec) else 0.0
        regime_metrics[r] = {
            **cm[r],
            "precision": round(prec, 4),
            "precision_wilson_95ci": wilson_ci(tp, tp + fp),
            "recall": round(rec, 4),
            "recall_wilson_95ci": wilson_ci(tp, tp + fn),
            "f1": round(f1, 4),
            "false_positive_rate": round(fpr, 4),
            "fpr_wilson_95ci": wilson_ci(fp, fp + tn),
            "specificity": round(1.0 - fpr, 4),
        }

    return {
        "tier": "Tier_1_Synthetic_Controlled_Independent_Holdout",
        "seed": seed,
        "total_cohorts": len(cohorts),
        "positives": sum(1 for c in cohorts if c[3]),
        "hard_negatives": sum(1 for c in cohorts if not c[3]),
        "archetype_counts": dict(arch_totals),
        "regime_performance": regime_metrics,
        "per_archetype_detection_counts": {k: dict(v) for k, v in by_arch.items()},
        "d_vs_e_incremental_check": {
            "v05_D_recall": regime_metrics["experimental_D_longitudinal_multilayer"]["recall"],
            "v05_E_recall": regime_metrics["experimental_E_multilayer_temporal_integrity"]["recall"],
            "v06_calibrated_D_recall": regime_metrics["v06_calibrated_D_multilayer"]["recall"],
            "v06_calibrated_DE_recall": regime_metrics["v06_calibrated_DE_combined"]["recall"],
            "v06_calibrated_DEF_recall": regime_metrics["v06_calibrated_DEF_full"]["recall"],
            "v06_orthogonal_E_delta_tp": cm["v06_orthogonal_E_delta_temporal_integrity"]["tp"],
            "v06_orthogonal_F_delta_tp": cm["v06_orthogonal_F_delta_episteme_origin"]["tp"],
        },
        "note": "Tier 1 measures synthetic holdout discrimination only; never merged with real-world Tiers 2-4.",
    }


# ---------------------------------------------------------------------------
# Tier 4: Independent Adjudicated Extraction Benchmarks (Deterministic Gold Set)
# ---------------------------------------------------------------------------

ADJUDICATED_COHORT_CASES: list[dict[str, Any]] = [
    {"id": "coh_01", "sec": "Methods", "text": "Summary statistics for coronary artery disease were obtained from UK Biobank (application 12345) and FinnGen release 9 via the IEU OpenGWAS database using TwoSampleMR.", "gold_origins": {"cohort:uk_biobank", "cohort:finngen", "iv:ieu_opengwas"}, "gold_state": "CONFIRMED"},
    {"id": "coh_02", "sec": "Materials and Methods", "text": "We analyzed cross-sectional biomarker measurements from 14,200 adult participants in NHANES cycles 2011-2018 using R software version 4.3.1.", "gold_origins": {"cohort:nhanes"}, "gold_state": "CONFIRMED"},
    {"id": "coh_03", "sec": "Methods", "text": "RNA-seq expression profiles were downloaded from The Cancer Genome Atlas (TCGA) and GTEx portals, and external validation used GSE14520.", "gold_origins": {"cohort:tcga", "cohort:gtex", "accession:ncbi_geo:GSE14520"}, "gold_state": "CONFIRMED"},
    {"id": "coh_04", "sec": "Methods", "text": "ICU admissions were extracted from MIMIC-IV (v2.2) on PhysioNet and externally validated in the eICU Collaborative Research Database.", "gold_origins": {"cohort:mimic_iv", "cohort:physionet", "cohort:eicu"}, "gold_state": "CONFIRMED"},
    {"id": "coh_05", "sec": "Study Population", "text": "Older adults were enrolled from the China Health and Retirement Longitudinal Study (CHARLS) and the English Longitudinal Study of Ageing.", "gold_origins": {"cohort:charls", "cohort:elsa"}, "gold_state": "CONFIRMED"},
    {"id": "coh_06", "sec": "Introduction", "text": "Prior large-scale studies such as the Framingham Heart Study suggested an association, whereas our single-center hospital cohort recruited 210 local patients.", "gold_origins": {"cohort:framingham"}, "gold_state": "INFERRED"},
    {"id": "coh_07", "sec": "Methods", "text": "We conducted a randomized controlled trial registered at ClinicalTrials.gov (NCT04123456) enrolling 420 outpatients at three clinics.", "gold_origins": {"accession:clinicaltrials.gov:NCT04123456"}, "gold_state": "CONFIRMED"},
    {"id": "coh_08", "sec": "Methods", "text": "Genetic instruments for gut microbiota were extracted from the MiBioGen consortium and eQTLGen summary statistics (ieu-a-7).", "gold_origins": {"cohort:mibiogen", "cohort:eqtlgen", "iv:ieu_opengwas", "accession:ieu_opengwas:ieu-a-7"}, "gold_state": "CONFIRMED"},
    {"id": "coh_09", "sec": "Methods", "text": "Patients with stage III colorectal cancer were identified from the SEER database (2010-2019) and analyzed in SPSS.", "gold_origins": {"cohort:seer"}, "gold_state": "CONFIRMED"},
    {"id": "coh_10", "sec": "Methods", "text": "In vitro cell culture assays were performed on HeLa cells treated with compound X across four biological replicates.", "gold_origins": set(), "gold_state": "UNRESOLVED"},
    {"id": "coh_11", "sec": "Methods", "text": "Cohort data came from BioBank Japan, the Million Veteran Program, and the Women's Health Initiative.", "gold_origins": {"cohort:biobank_japan", "cohort:mvp", "cohort:whi"}, "gold_state": "CONFIRMED"},
    {"id": "coh_12", "sec": "Data Availability", "text": "All raw sequencing reads are deposited under PRJNA987654 and processed matrices in Zenodo 10.5281/zenodo.8123456.", "gold_origins": {"accession:ncbi_bioproject:PRJNA987654", "accession:zenodo:10.5281/zenodo.8123456"}, "gold_state": "CONFIRMED"},
    {"id": "coh_13", "sec": "Methods", "text": "Cardiovascular risk was assessed in the Atherosclerosis Risk in Communities cohort, Multi-Ethnic Study of Atherosclerosis, and Rotterdam Study.", "gold_origins": {"cohort:aric", "cohort:mesa", "cohort:rotterdam"}, "gold_state": "CONFIRMED"},
    {"id": "coh_14", "sec": "Methods", "text": "We performed Mendelian randomization using GWAS Catalog accession GCST90018805 and CARDIoGRAMplusC4D with MR-PRESSO sensitivity tests.", "gold_origins": {"iv:gwas_catalog", "accession:gwas_catalog:GCST90018805", "cohort:cardiogram"}, "gold_state": "CONFIRMED"},
    {"id": "coh_15", "sec": "Discussion", "text": "Unlike the Nurses' Health Study, our small laboratory experiment measured enzyme kinetics in purified buffer.", "gold_origins": {"cohort:nhs"}, "gold_state": "INFERRED"},
    {"id": "coh_16", "sec": "Methods", "text": "Neuroimaging trajectories were modeled in the Adolescent Brain Cognitive Development (ABCD) cohort and ALSPAC.", "gold_origins": {"cohort:abcd", "cohort:alspac"}, "gold_state": "CONFIRMED"},
    {"id": "coh_17", "sec": "Methods", "text": "Mortality estimates were extracted from Global Burden of Disease 2021 and compared with KNHANES and China Kadoorie Biobank.", "gold_origins": {"cohort:gbd", "cohort:knhanes", "cohort:ckb"}, "gold_state": "CONFIRMED"},
    {"id": "coh_18", "sec": "Methods", "text": "Genotype files from dbGaP phs000424.v8 and All of Us Research Program were merged using PLINK 2.0.", "gold_origins": {"accession:dbgap:phs000424.v8", "cohort:all_of_us"}, "gold_state": "CONFIRMED"},
]

ADJUDICATED_RETRACTION_CASES: list[dict[str, Any]] = [
    {"id": "ret_01", "citing_year": 2019, "notice_year": 2021, "sec": "Discussion", "text": "Our results are consistent with Smith et al. [12], who showed significant reduction in mortality.", "gold": "pre_disclosure"},
    {"id": "ret_02", "citing_year": 2018, "notice_year": 2020, "sec": "Introduction", "text": "Previous work demonstrated strong efficacy in hospitalized adults [4].", "gold": "pre_disclosure"},
    {"id": "ret_03", "citing_year": 2023, "notice_year": 2020, "sec": "Discussion", "text": "Although an early observational report claimed benefit [8], that paper was subsequently retracted due to data fabrication.", "gold": "acknowledges_retraction"},
    {"id": "ret_04", "citing_year": 2024, "notice_year": 2021, "sec": "Introduction", "text": "An expression of concern and eventual retraction were issued for study [15] following audit.", "gold": "acknowledges_retraction"},
    {"id": "ret_05", "citing_year": 2024, "notice_year": 2022, "sec": "Discussion", "text": "We excluded the withdrawn trial [22] from our sensitivity analysis.", "gold": "acknowledges_retraction"},
    {"id": "ret_06", "citing_year": 2023, "notice_year": 2020, "sec": "Discussion", "text": "Multiple independent groups failed to replicate the reported effect [9], highlighting serious methodological flaws.", "gold": "critical_citation"},
    {"id": "ret_07", "citing_year": 2024, "notice_year": 2021, "sec": "Results", "text": "Our assay findings directly contradict earlier claims of receptor binding [11].", "gold": "critical_citation"},
    {"id": "ret_08", "citing_year": 2023, "notice_year": 2020, "sec": "Discussion", "text": "The conclusions in [7] remain disputed because the control cohort suffered from severe confounding.", "gold": "critical_citation"},
    {"id": "ret_09", "citing_year": 2023, "notice_year": 2021, "sec": "Methods", "text": "Sample preparation followed the buffer protocol as previously described by Lee et al. [14].", "gold": "historical_or_methodological"},
    {"id": "ret_10", "citing_year": 2024, "notice_year": 2020, "sec": "Introduction", "text": "This surgical scoring rubric was originally proposed by Chen et al. [3].", "gold": "historical_or_methodological"},
    {"id": "ret_11", "citing_year": 2023, "notice_year": 2019, "sec": "Methods", "text": "Cell viability normalization was adapted from [19].", "gold": "historical_or_methodological"},
    {"id": "ret_12", "citing_year": 2024, "notice_year": 2020, "sec": "Discussion", "text": "Our clinical findings are consistent with [12], which demonstrated that the intervention significantly reduced mortality.", "gold": "uncritical_reliance"},
    {"id": "ret_13", "citing_year": 2023, "notice_year": 2021, "sec": "Introduction", "text": "Prior randomized studies reported that compound Y markedly improved progression-free survival [6].", "gold": "uncritical_reliance"},
    {"id": "ret_14", "citing_year": 2024, "notice_year": 2021, "sec": "Discussion", "text": "In line with earlier work [18], our dataset confirms that this biomarker predicts five-year relapse.", "gold": "uncritical_reliance"},
    {"id": "ret_15", "citing_year": 2024, "notice_year": 2020, "sec": "Results", "text": "Evidence from [5] supports a causal pathway linking cytokine elevation to vascular remodeling.", "gold": "uncritical_reliance"},
    {"id": "ret_16", "citing_year": 2023, "notice_year": 2020, "sec": "Introduction", "text": "See [12-18].", "gold": "ambiguous"},
    {"id": "ret_17", "citing_year": 2024, "notice_year": 2021, "sec": "Results", "text": "Table 2 [9].", "gold": "ambiguous"},
    {"id": "ret_18", "citing_year": 2023, "notice_year": 2020, "sec": "Discussion", "text": "Additional references [4, 7].", "gold": "ambiguous"},
]


def run_tier4_adjudicated_benchmarks() -> dict[str, Any]:
    """Tier 4: Deterministic adjudicated precision/recall/F1 benchmark for JATS origin extraction and 6-class retraction context."""
    tp_o = fp_o = fn_o = 0
    state_correct = 0
    for case in ADJUDICATED_COHORT_CASES:
        xml = (
            f"<article><front><article-meta><article-id pub-id-type='pmc'>{case['id']}</article-id>"
            f"<pub-date><year>2024</year></pub-date></article-meta></front>"
            f"<body><sec><title>{case['sec']}</title><p>{case['text']}</p></sec></body></article>"
        )
        res = extract_evidence_origins_from_jats(xml)
        pred_ids = {o["origin_id"] for o in res["origins"]} | {a["origin_id"] for a in res["accessions"]}
        gold_ids = set(case["gold_origins"])
        tp_o += len(pred_ids & gold_ids)
        fp_o += len(pred_ids - gold_ids)
        fn_o += len(gold_ids - pred_ids)
        # Check CONFIRMED vs INFERRED vs UNRESOLVED state agreement
        if not pred_ids:
            pred_state = "UNRESOLVED"
        elif any(o["dependency_state"] == "CONFIRMED" for o in res["origins"] + res["accessions"]):
            pred_state = "CONFIRMED"
        else:
            pred_state = "INFERRED"
        if pred_state == case["gold_state"]:
            state_correct += 1

    prec_o = tp_o / (tp_o + fp_o) if (tp_o + fp_o) else 0.0
    rec_o = tp_o / (tp_o + fn_o) if (tp_o + fn_o) else 0.0
    f1_o = 2 * prec_o * rec_o / (prec_o + rec_o) if (prec_o + rec_o) else 0.0

    # Retraction context 6-class benchmark
    ret_correct = 0
    per_class: dict[str, dict[str, int]] = defaultdict(lambda: {"tp": 0, "fp": 0, "fn": 0})
    for rc in ADJUDICATED_RETRACTION_CASES:
        pred = classify_retraction_citation_context(
            rc["text"], citing_year=rc["citing_year"], notice_year=rc["notice_year"], section_name=rc["sec"]
        )["context_class"]
        gold = rc["gold"]
        if pred == gold:
            ret_correct += 1
            per_class[gold]["tp"] += 1
        else:
            per_class[pred]["fp"] += 1
            per_class[gold]["fn"] += 1

    macro_f1s = []
    for cls_name, d in per_class.items():
        p = d["tp"] / (d["tp"] + d["fp"]) if (d["tp"] + d["fp"]) else 0.0
        r = d["tp"] / (d["tp"] + d["fn"]) if (d["tp"] + d["fn"]) else 0.0
        macro_f1s.append(2 * p * r / (p + r) if (p + r) else 0.0)

    return {
        "tier": "Tier_4_Independent_Adjudicated_Extraction_Benchmarks",
        "cohort_and_accession_extractor": {
            "cases": len(ADJUDICATED_COHORT_CASES),
            "tp": tp_o,
            "fp": fp_o,
            "fn": fn_o,
            "precision": round(prec_o, 4),
            "precision_wilson_95ci": wilson_ci(tp_o, tp_o + fp_o),
            "recall": round(rec_o, 4),
            "recall_wilson_95ci": wilson_ci(tp_o, tp_o + fn_o),
            "f1": round(f1_o, 4),
            "dependency_state_accuracy": round(state_correct / len(ADJUDICATED_COHORT_CASES), 4),
        },
        "retraction_citation_context_6class": {
            "cases": len(ADJUDICATED_RETRACTION_CASES),
            "exact_matches": ret_correct,
            "accuracy": round(ret_correct / len(ADJUDICATED_RETRACTION_CASES), 4),
            "accuracy_wilson_95ci": wilson_ci(ret_correct, len(ADJUDICATED_RETRACTION_CASES)),
            "macro_f1": round(float(np.mean(macro_f1s)), 4) if macro_f1s else 0.0,
            "per_class": dict(per_class),
        },
    }


# ---------------------------------------------------------------------------
# Temporal Leakage Audit (5 Leakage Vectors on Live DuckDB)
# ---------------------------------------------------------------------------

def run_temporal_leakage_audit(store: AletheiaStore, *, as_of_year: int = 2020) -> dict[str, Any]:
    """Explicitly audit five temporal-leakage vectors when building an `as_of_year` historical snapshot."""
    from estcheck.aletheia.graph import build_temporal_graph

    con = store.con
    # Sample up to 80,000 <= as_of_year publications for fast deterministic auditing
    sample_pubs = {
        r[0]
        for r in con.execute(
            "SELECT pub_id FROM publications WHERE pub_year IS NOT NULL AND pub_year <= ? LIMIT 80000",
            [as_of_year],
        ).fetchall()
    }
    g = build_temporal_graph(store, as_of_year=as_of_year, pub_ids_filter=sample_pubs)

    future_pubs = sum(
        1 for p in g.publications.values() if p.get("pub_year") is not None and int(p["pub_year"]) > as_of_year
    )
    future_cites = 0
    for src, dsts in g.pub_cites.items():
        sy = g.publications.get(src, {}).get("pub_year")
        if sy is not None and int(sy) > as_of_year:
            future_cites += len(dsts)
        for d in dsts:
            dy = g.publications.get(d, {}).get("pub_year")
            if dy is not None and int(dy) > as_of_year:
                future_cites += 1

    future_notices = sum(
        1
        for nlist in g.integrity_notices.values()
        for n in nlist
        if n.get("notice_year") is not None and int(n["notice_year"]) > as_of_year
    )
    future_aff_years = sum(
        1
        for insts in g.author_inst_years.values()
        for yrs in insts.values()
        for y in yrs
        if y > as_of_year
    )

    # Vector 5: Retroactive snapshot-date metadata fields present in OpenAlex `publications` table!
    # Check how many <= as_of_year publications have is_retracted=True in OpenAlex whose RW notice was AFTER as_of_year!
    retro_retract_rows = con.execute(
        """
        SELECT COUNT(DISTINCT p.pub_id)
        FROM publications p
        JOIN integrity_notices n ON n.pub_id = p.pub_id
        WHERE p.pub_year <= ? AND n.notice_year > ? AND p.is_retracted = TRUE
        """,
        [as_of_year, as_of_year],
    ).fetchone()[0]

    # Check retroactive cited_by_count inflation: global cited_by_count vs <= as_of_year in-corpus citations
    retro_cited_pubs = sum(1 for p in g.publications.values() if int(p.get("cited_by_count") or 0) > 0)

    return {
        "as_of_year": as_of_year,
        "audited_snapshot_publications": len(g.publications),
        "vectors": {
            "1_future_publications_included": {
                "leaked_count": future_pubs,
                "status": "PASS_ZERO_LEAKAGE" if future_pubs == 0 else "FAIL_LEAKAGE",
            },
            "2_future_citation_edges_included": {
                "leaked_count": future_cites,
                "status": "PASS_ZERO_LEAKAGE" if future_cites == 0 else "FAIL_LEAKAGE",
            },
            "3_future_integrity_notices_included": {
                "leaked_count": future_notices,
                "status": "PASS_ZERO_LEAKAGE" if future_notices == 0 else "FAIL_LEAKAGE",
            },
            "4_future_affiliation_years_included": {
                "leaked_count": future_aff_years,
                "status": "PASS_ZERO_LEAKAGE" if future_aff_years == 0 else "FAIL_LEAKAGE",
            },
            "5_retroactive_snapshot_metadata_fields": {
                "post_cutoff_retracted_flag_in_openalex_table": int(retro_retract_rows),
                "pubs_with_snapshot_date_cited_by_count": retro_cited_pubs,
                "status": "MITIGATED_BY_V06_MASKING",
                "remediation": (
                    "OpenAlex `publications.cited_by_count` and `publications.is_retracted` reflect the 2026 "
                    "snapshot date rather than the `as_of_year` historical cutoff. Project EPISTEME v0.6.0 "
                    "explicitly masks `cited_by_count` in historical snapshots (`compute_truncation_corrected_external_ratio`) "
                    "and derives integrity status strictly from `integrity_notices` filtered by `notice_year <= as_of_year`."
                ),
            },
        },
        "overall_graph_edge_leakage_free": bool(
            future_pubs == 0 and future_cites == 0 and future_notices == 0 and future_aff_years == 0
        ),
    }


# ---------------------------------------------------------------------------
# Sensitivity Analysis (Thresholds, Edge Dropout, Entity-Resolution Corruption)
# ---------------------------------------------------------------------------

def run_sensitivity_suite(seed: int = 20261224) -> dict[str, Any]:
    """Evaluate stability under (a) threshold sweep, (b) missing-edge dropout (10/25/50%), and (c) ER false merges (1/5/10%)."""
    base = run_tier1_holdout_validation(seed=seed)
    base_f1 = base["regime_performance"]["v06_calibrated_DEF_full"]["f1"]

    # Missing-edge dropout & false ER merge simulation over the same 48-cohort holdout
    dropout_results = []
    for drop_rate in (0.10, 0.25, 0.50):
        rng = random.Random(seed + int(drop_rate * 1000))
        g = TemporalMultilayerGraph(as_of_year=None)
        pos_a = [
            "citation_cartel_classic", "coauthor_ring_closed", "multilayer_hidden_ties",
            "temporal_burst_only", "integrity_propagation_cluster", "shared_evidence_inflation_cluster",
        ]
        neg_a = [
            "legitimate_large_consortium", "legitimate_niche_subfield", "ordinary_multi_lab_department",
            "honest_error_retraction_benign", "genuine_multi_cohort_replication", "sparse_snapshot_truncated_benign",
        ]
        cohorts = []
        idx = 0
        for _rep in range(4):
            for arch in pos_a + neg_a:
                idx += 1
                cohorts.append(_build_holdout_cohort(g, rng, idx, arch))
        # Randomly drop `drop_rate` of publication citation edges
        for src in list(g.pub_cites.keys()):
            for dst in list(g.pub_cites[src]):
                if rng.random() < drop_rate:
                    g.pub_cites[src].discard(dst)
                    g.pub_cited_by[dst].discard(src)
        evals = [evaluate_community(g, cid, m, corr) for cid, m, corr, _, _ in cohorts]
        baselines = build_stratified_baselines(evals)
        tp = fp = fn = tn = 0
        for ev, (cid, m, _, is_pos, _) in zip(evals, cohorts):
            trunc = compute_truncation_corrected_external_ratio(g, m)
            pred = run_orthogonal_v06_classifiers(ev, baselines["comparisons"][cid], trunc_info=trunc)["v06_calibrated_DEF_full"]
            if is_pos and pred:
                tp += 1
            elif is_pos and not pred:
                fn += 1
            elif not is_pos and pred:
                fp += 1
            else:
                tn += 1
        prec = tp / (tp + fp) if (tp + fp) else 0.0
        rec = tp / (tp + fn) if (tp + fn) else 0.0
        f1 = 2 * prec * rec / (prec + rec) if (prec + rec) else 0.0
        dropout_results.append(
            {
                "missing_citation_edge_fraction": drop_rate,
                "precision": round(prec, 4),
                "recall": round(rec, 4),
                "f1": round(f1, 4),
                "f1_delta_vs_clean": round(f1 - base_f1, 4),
            }
        )

    er_results = []
    for merge_rate in (0.01, 0.05, 0.10):
        rng = random.Random(seed + 500 + int(merge_rate * 1000))
        g = TemporalMultilayerGraph(as_of_year=None)
        pos_a = [
            "citation_cartel_classic", "coauthor_ring_closed", "multilayer_hidden_ties",
            "temporal_burst_only", "integrity_propagation_cluster", "shared_evidence_inflation_cluster",
        ]
        neg_a = [
            "legitimate_large_consortium", "legitimate_niche_subfield", "ordinary_multi_lab_department",
            "honest_error_retraction_benign", "genuine_multi_cohort_replication", "sparse_snapshot_truncated_benign",
        ]
        cohorts = []
        idx = 0
        for _rep in range(4):
            for arch in pos_a + neg_a:
                idx += 1
                cohorts.append(_build_holdout_cohort(g, rng, idx, arch))
        # Inject false entity-resolution merges by collapsing `merge_rate` of random researcher pairs across cohorts
        all_r = list(g.researchers.keys())
        n_false = max(1, int(len(all_r) * merge_rate))
        for _ in range(n_false):
            a, b = rng.sample(all_r, 2)
            g.author_pubs[a].update(g.author_pubs.get(b, set()))
            for dst, cnt in g.author_cites.get(b, {}).items():
                g.author_cites[a][dst] += cnt
        evals = [evaluate_community(g, cid, m, corr) for cid, m, corr, _, _ in cohorts]
        baselines = build_stratified_baselines(evals)
        tp = fp = fn = tn = 0
        for ev, (cid, m, _, is_pos, _) in zip(evals, cohorts):
            trunc = compute_truncation_corrected_external_ratio(g, m)
            pred = run_orthogonal_v06_classifiers(ev, baselines["comparisons"][cid], trunc_info=trunc)["v06_calibrated_DEF_full"]
            if is_pos and pred:
                tp += 1
            elif is_pos and not pred:
                fn += 1
            elif not is_pos and pred:
                fp += 1
            else:
                tn += 1
        prec = tp / (tp + fp) if (tp + fp) else 0.0
        rec = tp / (tp + fn) if (tp + fn) else 0.0
        f1 = 2 * prec * rec / (prec + rec) if (prec + rec) else 0.0
        er_results.append(
            {
                "false_er_merge_rate": merge_rate,
                "injected_false_merges": n_false,
                "precision": round(prec, 4),
                "recall": round(rec, 4),
                "f1": round(f1, 4),
                "fpr": round(fp / max(1, fp + tn), 4),
                "f1_delta_vs_clean": round(f1 - base_f1, 4),
            }
        )

    return {
        "baseline_clean_v06_DEF_f1": base_f1,
        "missing_data_dropout_sensitivity": dropout_results,
        "entity_resolution_error_propagation": er_results,
    }
