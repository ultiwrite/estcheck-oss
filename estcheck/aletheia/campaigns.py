# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Campaigns A–G execution engine and Baseline A–F empirical ablation & validation harness.

Implements:
  - Controlled validation cohorts (synthetic mutually reinforcing, citation cartel,
    temporal coordination, shared-evidence corroboration, legitimate consortium,
    legitimate specialized community, ordinary matched peers) with hindsight-safe
    historical snapshots (`as_of_year` pre-disclosure vs. post-disclosure).
  - Real-world community discovery & Campaigns A–G over live public bibliographic graphs.
  - Six-stage empirical ablation (Baseline A, B, C vs. Experimental D, E, F) measuring
    discovery yield, unique multilayer discoveries, redundancy, false-positive burden,
    and marginal contribution of each analytical layer.
"""

from __future__ import annotations

import hashlib
import math
import random
from collections import Counter
from datetime import datetime, timezone
from typing import Any

from estcheck.aletheia.baselines import build_stratified_baselines
from estcheck.aletheia.graph import TemporalMultilayerGraph
from estcheck.aletheia.metrics import (
    compute_apparent_corroboration_audit,
    compute_credibility_dependency,
    compute_cross_entity_inconsistencies,
    compute_editorial_publishing_metrics,
    compute_integrity_event_propagation,
    compute_multilayer_reinforcement,
    compute_network_resilience,
    compute_nominal_independence_audit,
    compute_reciprocal_citation_metrics,
    compute_temporal_coordination,
)
from estcheck.aletheia.packets import build_investigative_lead_packet
from estcheck.aletheia.prioritize import score_investigative_priority


def evaluate_community(
    g: TemporalMultilayerGraph,
    community_id: str,
    authors: set[str],
    corroboration_audit: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute all structural dimensions (I–X) for a single community."""
    members = sorted(a for a in authors if a in g.researchers)
    comm_pubs = {pid for a in members for pid in g.author_pubs.get(a, ())}
    years = sorted(
        int(g.publications[pid]["pub_year"])
        for pid in comm_pubs
        if g.publications.get(pid, {}).get("pub_year") is not None
    )
    fields = [
        g.publications[pid].get("primary_field")
        for pid in comm_pubs
        if g.publications.get(pid, {}).get("primary_field")
    ]
    primary_field = Counter(fields).most_common(1)[0][0] if fields else "Unknown"
    median_year = years[len(years) // 2] if years else None
    confirmed_or_prob = sum(
        1 for a in members if g.researchers.get(a, {}).get("identity_state") in ("CONFIRMED", "PROBABLE")
    )
    confirmed_share = confirmed_or_prob / max(1, len(members))

    rec = compute_reciprocal_citation_metrics(g, set(members))
    dep = compute_credibility_dependency(g, set(members), set(members))
    ml = compute_multilayer_reinforcement(g, set(members))
    nom = compute_nominal_independence_audit(g, set(members))
    tmp = compute_temporal_coordination(g, set(members))
    ed = compute_editorial_publishing_metrics(g, set(members))
    integ = compute_integrity_event_propagation(g, set(members))
    inc = compute_cross_entity_inconsistencies(g, set(members))
    res = compute_network_resilience(g, set(members))

    return {
        "community_id": community_id,
        "member_count": len(members),
        "members": members,
        "publication_count": len(comm_pubs),
        "primary_field": primary_field,
        "median_pub_year": median_year,
        "confirmed_identity_share": round(confirmed_share, 4),
        # Flattened baseline keys
        "weighted_reciprocity": rec["weighted_reciprocity"],
        "internal_dependency_ratio": dep["internal_dependency_ratio"],
        "multilayer_convergence_index": ml["multilayer_convergence_index"],
        "hidden_tie_rate": nom["hidden_tie_rate"],
        "burst_z_max": tmp["burst_z_max"],
        "venue_hhi": ed["venue_hhi"],
        "notice_rate": integ["notice_rate"],
        "max_lcc_fragmentation_drop": res["max_lcc_fragmentation_drop"],
        # Full dimension payloads
        "reciprocal": rec,
        "dependency": dep,
        "multilayer": ml,
        "nominal_indep": nom,
        "temporal": tmp,
        "editorial": ed,
        "integrity": integ,
        "inconsistencies": inc,
        "resilience": res,
        "corroboration": corroboration_audit,
    }


def run_ablation_classifiers(
    eval_rec: dict[str, Any],
    baseline_cmp: dict[str, Any],
) -> dict[str, bool]:
    """Evaluate six explicit discovery regimes (Baselines A–C vs. Experimental D–F).

    Baseline A: Ordinary citation counts & raw bibliometric output outlier.
    Baseline B: Single-layer reciprocal citation / citation-cartel motif detection.
    Baseline C: Citation + coauthorship dependency detection.
    Experimental D: Longitudinal multilayer cross-entity convergence (adding historical
                    affiliations, ROR lineage, venues/editorial, funding, removal resilience).
    Experimental E: Multilayer + temporal coordination + documented integrity events.
    Experimental F: Experimental E + targeted apparent-corroboration evidence-origin audit.
    """
    rec = eval_rec["reciprocal"]
    dep = eval_rec["dependency"]
    ml = eval_rec["multilayer"]
    nom = eval_rec["nominal_indep"]
    tmp = eval_rec["temporal"]
    ed = eval_rec["editorial"]
    integ = eval_rec["integrity"]
    corr = eval_rec.get("corroboration") or {}
    bm = baseline_cmp.get("metrics") or {}

    raw_cites = dep["raw_incoming_citations"]
    pubs = max(1, eval_rec["publication_count"])
    cites_per_pub = raw_cites / pubs

    # Baseline A: simple bibliometric volume/citation outlier
    base_a = (cites_per_pub >= 6.0 and raw_cites >= 25) or (raw_cites >= 60 and rec["internal_incoming_share"] >= 0.45)

    # Baseline B: single-layer reciprocal citation cartel detection
    base_b = (
        rec["reciprocal_pairs"] >= 3
        and rec["weighted_reciprocity"] >= 0.35
        and rec["internal_incoming_share"] >= 0.35
    )

    # Baseline C: citation + coauthorship dependency (coauthor-driven internal citation concentration)
    coauth_only_dep = max(0.0, dep["coauthor_citation_dependence"] - dep["self_citation_dependence"])
    base_c = base_b or (
        coauth_only_dep >= 0.30
        and rec["internal_citations"] >= 8
        and dep["external_recognition_ratio"] <= 0.40
    )

    # Experimental D: longitudinal multilayer cross-entity convergence
    # Extends reciprocal citation & coauthorship analysis with historical affiliations, ROR lineage,
    # venues/editorial overlap, shared funding, and removal fragility while avoiding false positives
    # on broadly externally cited legitimate consortia or ordinary single-lab groups.
    exp_d = (
        base_b
        or (ml["active_layer_count"] >= 4 and ml["multilayer_convergence_index"] >= 0.48 and dep["external_recognition_ratio"] <= 0.45)
        or (nom["hidden_tie_rate"] >= 0.45 and nom["nominally_separate_with_documented_ties"] >= 3 and rec["internal_incoming_share"] >= 0.25)
        or (ed["editorial_overlap_count"] >= 1 and ed["venue_hhi"] >= 0.45 and dep["internal_dependency_ratio"] >= 0.40)
        or (bm.get("multilayer_convergence_index", {}).get("z_score", 0.0) >= 1.5 and dep["external_recognition_ratio"] <= 0.45)
    )

    # Experimental E: Experimental D + temporal synchronization bursts & integrity-event neighborhoods
    exp_e = exp_d or (
        (tmp["burst_z_max"] >= 1.8 and tmp["author_window_synchronization_rate"] >= 0.60 and ml["active_layer_count"] >= 2 and dep["external_recognition_ratio"] <= 0.50)
        or (integ["noticed_publications"] >= 1 and (integ["misconduct_indicator_notices"] >= 1 or integ["post_notice_citations_observed"] >= 2) and ml["active_layer_count"] >= 2)
    )

    # Experimental F: Experimental E + targeted apparent-corroboration shared-evidence origin audit
    exp_f = exp_e or (
        corr.get("articles_inspected", 0) >= 4
        and corr.get("apparent_to_effective_origin_ratio", 0.0) >= 2.0
        and corr.get("shared_accession_count", 0) >= 1
    )

    return {
        "baseline_A_ordinary_bibliometrics": bool(base_a),
        "baseline_B_reciprocal_citation_cartel": bool(base_b),
        "baseline_C_citation_plus_coauthorship": bool(base_c),
        "experimental_D_longitudinal_multilayer": bool(exp_d),
        "experimental_E_multilayer_temporal_integrity": bool(exp_e),
        "experimental_F_with_targeted_corroboration": bool(exp_f),
    }


def analyze_communities_and_ablate(
    g: TemporalMultilayerGraph,
    communities: list[tuple[str, set[str], dict[str, Any] | None]],
    *,
    campaign_id: str = "real_corpus_discovery",
    source_snapshots: list[dict[str, Any]] | None = None,
    max_lead_packets: int = 12,
) -> dict[str, Any]:
    """Run full Dimensions I–X, stratified baselines, Baseline A–F ablation, and packet generation."""
    evals = [evaluate_community(g, cid, members, corr) for cid, members, corr in communities]
    baselines = build_stratified_baselines(evals)

    ablation_counts: Counter[str] = Counter()
    per_community_ablation: list[dict[str, Any]] = []
    scored_items: list[tuple[float, dict[str, Any], dict[str, Any], dict[str, Any], dict[str, bool]]] = []

    for ev in evals:
        cid = ev["community_id"]
        bcmp = baselines["comparisons"][cid]
        prio = score_investigative_priority(
            reciprocal=ev["reciprocal"],
            dependency=ev["dependency"],
            multilayer=ev["multilayer"],
            nominal_indep=ev["nominal_indep"],
            temporal=ev["temporal"],
            editorial=ev["editorial"],
            integrity=ev["integrity"],
            inconsistencies=ev["inconsistencies"],
            resilience=ev["resilience"],
            baseline_cmp=bcmp,
            confirmed_identity_share=ev["confirmed_identity_share"],
        )
        flags = run_ablation_classifiers(ev, bcmp)
        for k, v in flags.items():
            if v:
                ablation_counts[k] += 1
        per_community_ablation.append(
            {
                "community_id": cid,
                "member_count": ev["member_count"],
                "publication_count": ev["publication_count"],
                "primary_field": ev["primary_field"],
                "queue_rank_index": prio["internal_queue_rank_index"],
                "candidate_state": prio["candidate_state"],
                "flags": flags,
                "unique_to_multilayer_D_vs_AB": bool(
                    flags["experimental_D_longitudinal_multilayer"]
                    and not flags["baseline_A_ordinary_bibliometrics"]
                    and not flags["baseline_B_reciprocal_citation_cartel"]
                ),
                "unique_to_E_vs_ABC": bool(
                    flags["experimental_E_multilayer_temporal_integrity"]
                    and not flags["baseline_A_ordinary_bibliometrics"]
                    and not flags["baseline_B_reciprocal_citation_cartel"]
                    and not flags["baseline_C_citation_plus_coauthorship"]
                ),
                "unique_to_F_vs_E": bool(
                    flags["experimental_F_with_targeted_corroboration"]
                    and not flags["experimental_E_multilayer_temporal_integrity"]
                ),
            }
        )
        scored_items.append((prio["internal_queue_rank_index"], ev, bcmp, prio, flags))

    scored_items.sort(key=lambda x: -x[0])

    lead_packets: list[dict[str, Any]] = []
    for _rank, ev, bcmp, prio, flags in scored_items[:max_lead_packets]:
        q = (
            f"Does community {ev['community_id']} ({ev['member_count']} researchers, {ev['primary_field']}) "
            f"exhibit concentrated internal recognition or multilayer convergence relative to {bcmp['stratum_used']} peers?"
        )
        pkt = build_investigative_lead_packet(
            network_id=ev["community_id"],
            campaign_id=campaign_id,
            investigative_question=q,
            g=g,
            community_authors=set(ev["members"]),
            reciprocal=ev["reciprocal"],
            dependency=ev["dependency"],
            multilayer=ev["multilayer"],
            nominal_indep=ev["nominal_indep"],
            temporal=ev["temporal"],
            editorial=ev["editorial"],
            integrity=ev["integrity"],
            inconsistencies=ev["inconsistencies"],
            resilience=ev["resilience"],
            baseline_cmp=bcmp,
            priority=prio,
            corroboration=ev.get("corroboration"),
            source_snapshots=source_snapshots,
        )
        pkt["ablation_detection_flags"] = flags
        lead_packets.append(pkt)

    unique_d = [x["community_id"] for x in per_community_ablation if x["unique_to_multilayer_D_vs_AB"]]
    unique_e = [x["community_id"] for x in per_community_ablation if x["unique_to_E_vs_ABC"]]
    unique_f = [x["community_id"] for x in per_community_ablation if x["unique_to_F_vs_E"]]

    return {
        "communities_analyzed": len(evals),
        "ablation_method_hits": dict(ablation_counts),
        "unique_multilayer_D_invisible_to_AB": unique_d,
        "unique_experimental_E_invisible_to_ABC": unique_e,
        "unique_experimental_F_invisible_to_E": unique_f,
        "per_community_summary": per_community_ablation,
        "baselines_meta": {
            "total_communities_baselined": baselines["total_communities_baselined"],
            "strata_counts": baselines["strata_counts"],
        },
        "lead_packets": lead_packets,
    }


def build_controlled_validation_benchmark(seed: int = 20261224) -> dict[str, Any]:
    """Construct controlled synthetic + matched legitimate evaluation cohorts (§24 & §25).

    Explicitly separates positive structural targets from legitimate collaborations/niches
    and tests pre-disclosure historical snapshots (`as_of_year=2020`) vs. full history (`2025`).
    Every entity is prefixed `syn_` and clearly labeled as a synthetic validation benchmark.
    """
    rng = random.Random(seed)

    def _build_graph(as_of_year: int) -> tuple[TemporalMultilayerGraph, list[tuple[str, set[str], dict[str, Any] | None]], dict[str, dict[str, Any]]]:
        g = TemporalMultilayerGraph(as_of_year=as_of_year)
        cohorts: list[tuple[str, set[str], dict[str, Any] | None]] = []
        ground_truth: dict[str, dict[str, Any]] = {}

        # Background external pool of 60 ordinary researchers across 20 institutions
        ext_authors = [f"syn_ext_a{i}" for i in range(60)]
        for i, a in enumerate(ext_authors):
            inst = f"syn_ext_inst_{i % 20}"
            g.institutions[inst] = {"institution_id": inst, "canonical_name": f"External University {i % 20}", "country_code": "US", "ror_id": None}
            g.researchers[a] = {"researcher_id": a, "canonical_name": f"External Researcher {i}", "orcid": f"0000-0001-{i:04d}-0001", "identity_state": "CONFIRMED", "resolution_confidence": 0.99, "primary_field": "Biochemistry"}
            g.author_inst_years[a][inst].update(range(2015, min(as_of_year, 2025) + 1))
            g.inst_authors[inst].add(a)

        def _add_pub(pid: str, authors: list[str], yr: int, vid: str, field: str, inst_for_author: dict[str, str], retracted_yr: int | None = None, reason: str = "") -> None:
            if yr > as_of_year:
                return
            g.publications[pid] = {
                "pub_id": pid,
                "doi": f"10.9999/{pid}",
                "title": f"Synthetic Study {pid}",
                "pub_year": yr,
                "venue_id": vid,
                "publisher_id": "syn_pub_1",
                "primary_field": field,
                "cited_by_count": 0,
                "is_retracted": bool(retracted_yr and retracted_yr <= as_of_year),
            }
            g.venues.setdefault(vid, {"venue_id": vid, "display_name": f"Journal {vid}", "publisher_id": "syn_pub_1", "publisher_name": "Synthetic Press"})
            g.pub_authors[pid] = list(authors)
            for a in authors:
                g.author_pubs[a].add(pid)
                g.author_venue_counts[a][vid] += 1
                iid = inst_for_author.get(a)
                if iid:
                    g.author_inst_years[a][iid].add(yr)
                    g.inst_authors[iid].add(a)
            for i in range(len(authors)):
                for j in range(i + 1, len(authors)):
                    u, v = authors[i], authors[j]
                    g.coauthor_weights[u][v] += 1
                    g.coauthor_weights[v][u] += 1
                    pair = (u, v) if u < v else (v, u)
                    g.coauthor_years[pair].add(yr)
            if retracted_yr and retracted_yr <= as_of_year:
                g.integrity_notices[pid].append(
                    {
                        "notice_id": f"syn_n_{pid}",
                        "original_doi": f"10.9999/{pid}",
                        "notice_nature": "Retraction",
                        "reason_raw": reason,
                        "reason_category": "paper_mill_or_peer_review_manipulation",
                        "original_year": yr,
                        "notice_year": retracted_yr,
                        "is_misconduct_indicator": True,
                        "is_honest_error_only": False,
                    }
                )

        def _add_cite(citing_p: str, cited_p: str) -> None:
            if citing_p not in g.publications or cited_p not in g.publications:
                return
            cy = g.publications[citing_p]["pub_year"]
            g.pub_cites[citing_p].add(cited_p)
            g.pub_cited_by[cited_p].add(citing_p)
            for u in g.pub_authors[citing_p]:
                for v in g.pub_authors[cited_p]:
                    g.author_cites[u][v] += 1
                    g.author_cited_by[v][u] += 1
                    g.author_cite_years[(u, v)].append(cy)

        # 1. POSITIVE A: Classic Citation Cartel (explicit dense mutual reciprocal citations across years -> caught by Baseline B+)
        c1_authors = [f"syn_cartel_a{i}" for i in range(6)]
        for i, a in enumerate(c1_authors):
            g.researchers[a] = {"researcher_id": a, "canonical_name": f"Cartel Member {i}", "orcid": f"0000-0002-{i:04d}-0001", "identity_state": "CONFIRMED", "resolution_confidence": 0.99, "primary_field": "Biochemistry"}
            inst = f"syn_cartel_inst_{i}"
            g.institutions[inst] = {"institution_id": inst, "canonical_name": f"Cartel Univ {i}", "country_code": "DE"}
        c1_by_yr: dict[int, list[str]] = {}
        for yr in (2018, 2019, 2020, 2021):
            c1_by_yr[yr] = []
            for i, a in enumerate(c1_authors):
                pid = f"syn_cartel_p_{yr}_{i}"
                _add_pub(pid, [a], yr, f"syn_v_cartel_{i % 2}", "Biochemistry", {a: f"syn_cartel_inst_{i}"})
                c1_by_yr[yr].append(pid)
        for yr in (2019, 2020, 2021):
            prev_yr = yr - 1
            for i, p_from in enumerate(c1_by_yr[yr]):
                for offset in (1, 2, 5):
                    p_to = c1_by_yr[prev_yr][(i + offset) % 6]
                    _add_cite(p_from, p_to)
        cohorts.append(("syn_positive_citation_cartel", set(c1_authors), None))
        ground_truth["syn_positive_citation_cartel"] = {"should_surface": True, "archetype": "citation_cartel", "expected_min_method": "baseline_B"}

        # 2. POSITIVE B: Multilayer Hidden-Tie Network ("The Dennis Angle": ZERO coauthorship, low one-way citations,
        #    nominally 6 separate institutions in 2019-2023 that ALL share former affiliation 2015-2017 + shared grant + editorial overlap!)
        c2_authors = [f"syn_ml_a{i}" for i in range(6)]
        g.institutions["syn_former_hub"] = {"institution_id": "syn_former_hub", "canonical_name": "Shared Former Institute", "country_code": "UK"}
        for i, a in enumerate(c2_authors):
            g.researchers[a] = {"researcher_id": a, "canonical_name": f"Multilayer Author {i}", "orcid": f"0000-0003-{i:04d}-0001", "identity_state": "CONFIRMED", "resolution_confidence": 0.99, "primary_field": "Biochemistry"}
            cur_inst = f"syn_ml_cur_inst_{i}"
            g.institutions[cur_inst] = {"institution_id": cur_inst, "canonical_name": f"Separate Inst {i}", "country_code": "UK"}
            for yr in (2015, 2016, 2017):
                if yr <= as_of_year:
                    g.author_inst_years[a]["syn_former_hub"].add(yr)
                    g.inst_authors["syn_former_hub"].add(a)
            g.author_awards[a].add("syn_shared_grant_9001")
        g.venue_editors["syn_v_ml_1"].append({"researcher_id": c2_authors[0], "role_type": "guest_editor", "start_year": 2019, "end_year": 2024, "evidence_ref": "syn_ed"})
        g.author_editorial_venues[c2_authors[0]].add("syn_v_ml_1")
        c2_pubs = []
        for idx in range(12):
            a = c2_authors[idx % 6]
            yr = 2019 + (idx % 4)
            pid = f"syn_ml_p{idx}"
            _add_pub(pid, [a], yr, "syn_v_ml_1", "Biochemistry", {a: f"syn_ml_cur_inst_{idx % 6}"})
            c2_pubs.append(pid)
        # Only sparse one-way cross-citations (NOT reciprocal cartel, ZERO coauthorship!)
        for idx in range(1, len(c2_pubs)):
            _add_cite(c2_pubs[idx], c2_pubs[idx - 1])
        cohorts.append(("syn_positive_multilayer_hidden_ties", set(c2_authors), None))
        ground_truth["syn_positive_multilayer_hidden_ties"] = {"should_surface": True, "archetype": "multilayer_hidden_ties", "expected_min_method": "experimental_D"}

        # 3. POSITIVE C: Temporal Burst + Integrity Event Neighborhood (retracted in 2023 -> tests 2020 pre-disclosure vs 2025!)
        c3_authors = [f"syn_burst_a{i}" for i in range(6)]
        for i, a in enumerate(c3_authors):
            g.researchers[a] = {"researcher_id": a, "canonical_name": f"Burst Author {i}", "orcid": f"0000-0004-{i:04d}-0001", "identity_state": "CONFIRMED", "resolution_confidence": 0.99, "primary_field": "Biochemistry"}
            inst = f"syn_burst_inst_{i % 3}"
            g.institutions[inst] = {"institution_id": inst, "canonical_name": f"Burst Inst {i % 3}", "country_code": "US"}
        c3_pubs = []
        # Quiet baseline 2015-2018 (1 paper/yr), sharp synchronized burst in 2020 (12 papers) -> retracted in 2023!
        for idx, yr in enumerate([2015, 2016, 2017, 2018] + [2020] * 12):
            a1 = c3_authors[idx % 6]
            a2 = c3_authors[(idx + 1) % 6]
            pid = f"syn_burst_p{idx}"
            ret_yr = 2023 if idx >= 6 else None
            _add_pub(pid, [a1, a2], yr, "syn_v_burst", "Biochemistry", {a1: f"syn_burst_inst_{idx % 3}", a2: f"syn_burst_inst_{(idx+1) % 3}"}, retracted_yr=ret_yr, reason="+Paper Mill;+Fake Peer Review")
            c3_pubs.append(pid)
        for idx in range(4, len(c3_pubs)):
            _add_cite(c3_pubs[idx], c3_pubs[idx - 2])
        cohorts.append(("syn_positive_temporal_burst_integrity", set(c3_authors), None))
        ground_truth["syn_positive_temporal_burst_integrity"] = {"should_surface": True, "archetype": "temporal_integrity_cluster", "expected_min_method": "experimental_E"}

        # 4. POSITIVE D: Apparent Corroboration Sharing One Underlying Dataset (invisible to citation/multilayer metadata alone; caught by Experimental F!)
        c4_authors = [f"syn_corr_a{i}" for i in range(6)]
        for i, a in enumerate(c4_authors):
            g.researchers[a] = {"researcher_id": a, "canonical_name": f"Independent Group {i}", "orcid": f"0000-0005-{i:04d}-0001", "identity_state": "CONFIRMED", "resolution_confidence": 0.99, "primary_field": "Biochemistry"}
            inst = f"syn_corr_inst_{i}"
            g.institutions[inst] = {"institution_id": inst, "canonical_name": f"Distinct Hospital {i}", "country_code": "CA"}
            pid = f"syn_corr_p{i}"
            _add_pub(pid, [a], 2019 + (i % 3), f"syn_v_corr_{i}", "Biochemistry", {a: inst})
            # External citations make it look broadly independent in metadata
            for k in range(3):
                ep = f"syn_ext_p_c4_{i}_{k}"
                ea = ext_authors[(i * 3 + k) % len(ext_authors)]
                _add_pub(ep, [ea], 2021 + (k % 2), f"syn_v_ext_{k}", "Biochemistry", {ea: f"syn_ext_inst_{(i*3+k)%20}"})
                _add_cite(ep, pid)
        syn_oa_inspections = [
            {
                "pmcid": f"SYN_PMC_{i}",
                "doi": f"10.9999/syn_corr_p{i}",
                "accessions_and_cohorts": [{"type": "geo_dataset", "repository": "NCBI GEO", "identifier": "GSE999999"}],
                "secondary_analysis_cues": 3,
                "critical_citation_cues": 0,
            }
            for i in range(6)
        ]
        corr_audit = compute_apparent_corroboration_audit(syn_oa_inspections)
        cohorts.append(("syn_positive_shared_evidence_corroboration", set(c4_authors), corr_audit))
        ground_truth["syn_positive_shared_evidence_corroboration"] = {"should_surface": True, "archetype": "apparent_corroboration_single_source", "expected_min_method": "experimental_F"}

        # 5. NEGATIVE CONTROL A: Legitimate Large Consortium (high coauthorship & citations, broad external recognition)
        c5_authors = [f"syn_consort_a{i}" for i in range(8)]
        for i, a in enumerate(c5_authors):
            g.researchers[a] = {"researcher_id": a, "canonical_name": f"Consortium PI {i}", "orcid": f"0000-0006-{i:04d}-0001", "identity_state": "CONFIRMED", "resolution_confidence": 0.99, "primary_field": "Biochemistry"}
            inst = f"syn_consort_inst_{i}"
            g.institutions[inst] = {"institution_id": inst, "canonical_name": f"Consortium Univ {i}", "country_code": "US"}
        for idx in range(8):
            yr = 2017 + idx
            pid = f"syn_consort_p{idx}"
            _add_pub(pid, c5_authors[:6], yr, f"syn_v_consort_{idx % 4}", "Biochemistry", {a: f"syn_consort_inst_{k}" for k, a in enumerate(c5_authors[:6])})
            # Strong diverse external recognition (>75% external citers)
            for k in range(10):
                ea = ext_authors[(idx * 7 + k) % len(ext_authors)]
                ep = f"syn_ext_p_c5_{idx}_{k}"
                _add_pub(ep, [ea], min(2025, yr + 1), f"syn_v_ext_{k % 5}", "Biochemistry", {ea: f"syn_ext_inst_{(idx*7+k)%20}"})
                _add_cite(ep, pid)
        cohorts.append(("syn_control_legitimate_consortium", set(c5_authors), None))
        ground_truth["syn_control_legitimate_consortium"] = {"should_surface": False, "archetype": "legitimate_large_consortium"}

        # 6–11. NEGATIVE CONTROLS B–G: 6 Ordinary Matched & Legitimate Specialized Communities
        for cid_idx in range(6):
            cname = f"syn_control_ordinary_peer_{cid_idx + 1}"
            ca = [f"syn_ord_{cid_idx}_a{i}" for i in range(5)]
            for i, a in enumerate(ca):
                g.researchers[a] = {"researcher_id": a, "canonical_name": f"Ordinary Peer {cid_idx}-{i}", "orcid": f"0000-0007-{cid_idx:02d}{i:02d}-0001", "identity_state": "CONFIRMED", "resolution_confidence": 0.99, "primary_field": "Biochemistry"}
                inst = f"syn_ord_{cid_idx}_inst_{i}"
                g.institutions[inst] = {"institution_id": inst, "canonical_name": f"Peer Univ {cid_idx}-{i}", "country_code": "NL"}
            cpubs = []
            for p_i in range(8):
                yr = 2017 + (p_i % 6)
                auths = [ca[p_i % 5], ca[(p_i + 1) % 5]] if p_i % 2 == 0 else [ca[p_i % 5]]
                pid = f"syn_ord_{cid_idx}_p{p_i}"
                _add_pub(pid, auths, yr, f"syn_v_ord_{cid_idx}_{p_i % 4}", "Biochemistry", {x: f"syn_ord_{cid_idx}_inst_{ca.index(x)}" for x in auths})
                cpubs.append(pid)
                # Moderate diverse external citations
                for k in range(3):
                    ea = ext_authors[rng.randrange(len(ext_authors))]
                    ep = f"syn_ext_ord_{cid_idx}_{p_i}_{k}"
                    _add_pub(ep, [ea], min(2025, yr + 1), f"syn_v_ext_{k}", "Biochemistry", {ea: f"syn_ext_inst_{ext_authors.index(ea)%20}"})
                    _add_cite(ep, pid)
            # Only 1-2 ordinary internal citations
            if len(cpubs) >= 3:
                _add_cite(cpubs[2], cpubs[0])
            cohorts.append((cname, set(ca), None))
            ground_truth[cname] = {"should_surface": False, "archetype": "ordinary_or_specialized_legitimate_peer"}

        return g, cohorts, ground_truth

    # Run at BOTH historical pre-disclosure (2020) and post-disclosure (2025) snapshots
    results_by_snapshot: dict[str, Any] = {}
    for yr in (2020, 2025):
        g, cohorts, gt = _build_graph(yr)
        res = analyze_communities_and_ablate(g, cohorts, campaign_id=f"validation_benchmark_{yr}", max_lead_packets=4)
        methods = [
            "baseline_A_ordinary_bibliometrics",
            "baseline_B_reciprocal_citation_cartel",
            "baseline_C_citation_plus_coauthorship",
            "experimental_D_longitudinal_multilayer",
            "experimental_E_multilayer_temporal_integrity",
            "experimental_F_with_targeted_corroboration",
        ]
        method_eval: dict[str, Any] = {}
        for m in methods:
            tp = fp = tn = fn = 0
            caught = []
            fp_list = []
            for item in res["per_community_summary"]:
                cid = item["community_id"]
                pred = item["flags"][m]
                truth = gt[cid]["should_surface"]
                if pred and truth:
                    tp += 1
                    caught.append(cid)
                elif pred and not truth:
                    fp += 1
                    fp_list.append(cid)
                elif not pred and truth:
                    fn += 1
                else:
                    tn += 1
            prec = tp / (tp + fp) if (tp + fp) else 1.0
            rec = tp / (tp + fn) if (tp + fn) else 0.0
            f1 = 2 * prec * rec / (prec + rec) if (prec + rec) else 0.0
            method_eval[m] = {
                "tp": tp,
                "fp": fp,
                "tn": tn,
                "fn": fn,
                "precision": round(prec, 4),
                "recall": round(rec, 4),
                "f1": round(f1, 4),
                "false_positive_rate": round(fp / max(1, fp + tn), 4),
                "true_positives_caught": caught,
                "false_positives": fp_list,
            }
        results_by_snapshot[f"as_of_{yr}"] = {
            "as_of_year": yr,
            "graph_summary": g.summary(),
            "method_performance": method_eval,
            "unique_multilayer_D_invisible_to_AB": res["unique_multilayer_D_invisible_to_AB"],
            "unique_experimental_E_invisible_to_ABC": res["unique_experimental_E_invisible_to_ABC"],
            "unique_experimental_F_invisible_to_E": res["unique_experimental_F_invisible_to_E"],
        }

    return {
        "format": "estcheck.aletheia.empirical-validation-receipt.v1",
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "seed": seed,
        "cohort_design": {
            "positive_structural_archetypes": 4,
            "legitimate_control_communities": 7,
            "hindsight_isolation": "Snapshot as_of_2020 strictly excludes 2023 retraction notices and post-2020 citations.",
        },
        "snapshots": results_by_snapshot,
    }
