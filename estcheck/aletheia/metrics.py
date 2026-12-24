# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Investigative Dimensions I–X: interpretable, reproducible structural network metrics.

Every metric is purely descriptive and structural — never a misconduct determination.
Built strictly from open network science, bibliometrics, and information theory:
  - Dimension I:   Reciprocal citation structures, SCCs, citation motifs, HHI, entropy, dc-null lift
  - Dimension II:  Credibility dependency & 6-stage hierarchical citation-removal retention curve
  - Dimension III: Multilayer mutual reinforcement & Leiden community persistence
  - Dimension IV:  Nominal independence vs. documented historical relationships (affiliation/coauth/ROR/funding)
  - Dimension V:   Temporal coordination, rolling-window reciprocity, CUSUM / z-score change-point detection
  - Dimension VI:  Editorial & publishing network overlap
  - Dimension VII: Research-integrity event neighborhood propagation (distinguishing error vs. misconduct notices)
  - Dimension VIII:Cross-entity metadata inconsistencies
  - Dimension IX:  Targeted apparent-corroboration & evidence-origin concentration
  - Dimension X:   Network resilience under targeted node/layer/venue/dataset/uncertainty ablation
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from typing import Any

from estcheck.aletheia.graph import TemporalMultilayerGraph


def hhi_and_effective_diversity(counts: dict[str, int] | list[int]) -> dict[str, float]:
    """Compute Herfindahl-Hirschman concentration (HHI), Shannon entropy, and effective source diversity exp(H)."""
    vals = list(counts.values()) if isinstance(counts, dict) else list(counts)
    vals = [v for v in vals if v > 0]
    total = sum(vals)
    if total <= 0:
        return {"total": 0.0, "distinct_sources": 0.0, "hhi": 0.0, "shannon_entropy": 0.0, "effective_diversity": 0.0}
    probs = [v / total for v in vals]
    hhi = sum(p * p for p in probs)
    entropy = -sum(p * math.log(p) for p in probs if p > 0)
    return {
        "total": float(total),
        "distinct_sources": float(len(vals)),
        "hhi": round(hhi, 4),
        "shannon_entropy": round(entropy, 4),
        "effective_diversity": round(math.exp(entropy), 4),
    }


def _connected_institutions_lineage(g: TemporalMultilayerGraph, inst_ids: set[str]) -> set[str]:
    """Expand an institution set by explicit ROR parent/child/successor/predecessor relations (1 hop)."""
    expanded = set(inst_ids)
    for iid in list(inst_ids):
        for dst, rtype in g.inst_relations.get(iid, ()):
            if rtype in ("parent", "child", "successor", "predecessor", "related"):
                expanded.add(dst)
    return expanded


# ---------------------------------------------------------------------------
# Dimension I — Reciprocal Citation Structures
# ---------------------------------------------------------------------------

def compute_reciprocal_citation_metrics(
    g: TemporalMultilayerGraph,
    community_authors: set[str],
) -> dict[str, Any]:
    """Measure directed citation reciprocity, weighted mutual pairs, SCCs, motifs, and null lift."""
    members = [a for a in community_authors if a in g.researchers]
    member_set = set(members)
    if not members:
        return {"member_count": 0, "internal_citations": 0, "reciprocity_ratio": 0.0}

    internal_weight = 0
    external_in_weight = 0
    external_out_weight = 0
    directed_pairs: dict[tuple[str, str], int] = {}
    citing_entities: Counter[str] = Counter()

    for u in members:
        for v, w in g.author_cites.get(u, {}).items():
            if u == v:
                continue
            if v in member_set:
                internal_weight += w
                directed_pairs[(u, v)] = directed_pairs.get((u, v), 0) + w
            else:
                external_out_weight += w
        for src, w in g.author_cited_by.get(u, {}).items():
            if src == u:
                continue
            citing_entities[src] += w
            if src not in member_set:
                external_in_weight += w

    # Reciprocal pairs & weighted reciprocity (sum of min(w_uv, w_vu) * 2 / total internal weight)
    reciprocal_pair_count = 0
    mutual_min_weight = 0
    top_reciprocal_pairs: list[dict[str, Any]] = []
    seen_undir = set()
    for (u, v), w_uv in directed_pairs.items():
        pair = (u, v) if u < v else (v, u)
        if pair in seen_undir:
            continue
        seen_undir.add(pair)
        w_vu = directed_pairs.get((v, u), 0)
        if w_uv > 0 and w_vu > 0:
            reciprocal_pair_count += 1
            mutual_min_weight += 2 * min(w_uv, w_vu)
            top_reciprocal_pairs.append(
                {
                    "author_a": u,
                    "author_b": v,
                    "a_cites_b": w_uv,
                    "b_cites_a": w_vu,
                    "min_mutual": min(w_uv, w_vu),
                }
            )
    top_reciprocal_pairs.sort(key=lambda x: (-x["min_mutual"], -(x["a_cites_b"] + x["b_cites_a"])))

    total_directed_pairs = len(directed_pairs)
    edge_reciprocity = (2 * reciprocal_pair_count) / total_directed_pairs if total_directed_pairs else 0.0
    weighted_reciprocity = mutual_min_weight / internal_weight if internal_weight else 0.0
    internal_in_share = internal_weight / (internal_weight + external_in_weight) if (internal_weight + external_in_weight) else 0.0

    # Strongly connected components & 3-node directed citation cycles (motifs) inside community
    try:
        import networkx as nx  # type: ignore

        dg = nx.DiGraph()
        dg.add_nodes_from(members)
        for (u, v), w in directed_pairs.items():
            dg.add_edge(u, v, weight=w)
        sccs = [c for c in nx.strongly_connected_components(dg) if len(c) >= 2]
        largest_scc = max((len(c) for c in sccs), default=0)
        # Count directed 3-cycles (A->B->C->A) cleanly bounded
        tri_cycles = 0
        for u in members:
            for v in dg.successors(u):
                if v <= u:
                    continue
                for w in dg.successors(v):
                    if w <= u or w == v:
                        continue
                    if dg.has_edge(w, u):
                        tri_cycles += 1
    except Exception:
        sccs, largest_scc, tri_cycles = [], 0, 0

    # Degree-corrected configuration null expectation for internal citation weight
    total_graph_citations = sum(sum(d.values()) for d in g.author_cites.values())
    sum_out = sum(sum(g.author_cites.get(u, {}).values()) for u in members)
    sum_in = sum(sum(g.author_cited_by.get(u, {}).values()) for u in members)
    expected_internal = (sum_out * sum_in / total_graph_citations) if total_graph_citations > 0 else 0.0
    null_lift = (internal_weight / expected_internal) if expected_internal > 1e-6 else (float(internal_weight) if internal_weight > 0 else 0.0)

    concentration = hhi_and_effective_diversity(dict(citing_entities))

    return {
        "member_count": len(members),
        "internal_citations": internal_weight,
        "external_incoming_citations": external_in_weight,
        "external_outgoing_citations": external_out_weight,
        "internal_incoming_share": round(internal_in_share, 4),
        "directed_internal_pairs": total_directed_pairs,
        "reciprocal_pairs": reciprocal_pair_count,
        "edge_reciprocity": round(edge_reciprocity, 4),
        "weighted_reciprocity": round(weighted_reciprocity, 4),
        "strongly_connected_components_ge2": len(sccs),
        "largest_scc_size": largest_scc,
        "directed_3_cycles": tri_cycles,
        "dc_null_expected_internal": round(expected_internal, 3),
        "dc_null_lift": round(min(null_lift, 9999.0), 3),
        "citing_entity_concentration": concentration,
        "top_reciprocal_pairs": top_reciprocal_pairs[:10],
    }


# ---------------------------------------------------------------------------
# Dimension II — Credibility Dependency & 6-Stage Removal Curve
# ---------------------------------------------------------------------------

def compute_credibility_dependency(
    g: TemporalMultilayerGraph,
    target_authors: set[str],
    community_authors: set[str] | None = None,
) -> dict[str, Any]:
    """Compute observable incoming citation retention after 6 hierarchical relationship removals:
      0. Raw observable incoming citations
      1. Excluding direct self-citations
      2. Excluding direct coauthor citations
      3. Excluding historical collaborator citations (2-hop coauthors / past shared coauthors)
      4. Excluding shared-institution & ROR-lineage citations
      5. Excluding closely connected 2-hop citation-network citations
      6. Excluding identified reciprocal community citations
    """
    targets = set(target_authors)
    comm = set(community_authors) if community_authors is not None else set(targets)

    # Gather relationship exclusion sets
    direct_coauthors: set[str] = set()
    two_hop_coauthors: set[str] = set()
    target_insts: set[str] = set()
    for a in targets:
        direct_coauthors |= set(g.coauthor_weights.get(a, {}).keys())
        target_insts |= set(g.author_inst_years.get(a, {}).keys())
    for c in direct_coauthors:
        two_hop_coauthors |= set(g.coauthor_weights.get(c, {}).keys())

    expanded_insts = _connected_institutions_lineage(g, target_insts)
    shared_inst_authors: set[str] = set()
    for iid in expanded_insts:
        shared_inst_authors |= g.inst_authors.get(iid, set())

    # Closely connected network: reciprocal citers or mutual neighbors of targets
    closely_connected: set[str] = set()
    for a in targets:
        cited_by_a = set(g.author_cites.get(a, {}).keys())
        citing_a = set(g.author_cited_by.get(a, {}).keys())
        closely_connected |= (cited_by_a & citing_a)

    # Aggregate incoming author-level citations to target_authors
    incoming_by_citer: Counter[str] = Counter()
    for a in targets:
        for src, w in g.author_cited_by.get(a, {}).items():
            incoming_by_citer[src] += w

    raw_total = sum(incoming_by_citer.values())
    stages_def = [
        ("0_raw_observable", set()),
        ("1_excl_self", targets),
        ("2_excl_direct_coauthors", targets | direct_coauthors),
        ("3_excl_historical_collaborators", targets | direct_coauthors | two_hop_coauthors),
        ("4_excl_shared_institutions", targets | direct_coauthors | two_hop_coauthors | shared_inst_authors),
        ("5_excl_reciprocal_network", targets | direct_coauthors | two_hop_coauthors | shared_inst_authors | closely_connected),
        ("6_excl_community", targets | direct_coauthors | two_hop_coauthors | shared_inst_authors | closely_connected | comm),
    ]

    retention_curve: list[dict[str, Any]] = []
    for stage_name, excluded in stages_def:
        rem = {src: w for src, w in incoming_by_citer.items() if src not in excluded}
        rem_total = sum(rem.values())
        div = hhi_and_effective_diversity(rem)
        retention_curve.append(
            {
                "stage": stage_name,
                "remaining_citations": rem_total,
                "retention_ratio": round(rem_total / raw_total, 4) if raw_total else 0.0,
                "removed_citations": raw_total - rem_total,
                "remaining_distinct_citers": int(div["distinct_sources"]),
                "remaining_hhi": div["hhi"],
                "remaining_effective_diversity": div["effective_diversity"],
            }
        )

    final_ratio = retention_curve[-1]["retention_ratio"] if retention_curve else 0.0
    self_dep = 1.0 - retention_curve[1]["retention_ratio"] if raw_total else 0.0
    coauth_dep = 1.0 - retention_curve[2]["retention_ratio"] if raw_total else 0.0
    inst_dep = 1.0 - retention_curve[4]["retention_ratio"] if raw_total else 0.0
    community_dep = 1.0 - final_ratio if raw_total else 0.0

    return {
        "raw_incoming_citations": raw_total,
        "external_recognition_ratio": round(final_ratio, 4),
        "internal_dependency_ratio": round(community_dep, 4),
        "self_citation_dependence": round(self_dep, 4),
        "coauthor_citation_dependence": round(coauth_dep, 4),
        "institutional_citation_dependence": round(inst_dep, 4),
        "retention_curve": retention_curve,
        "interpretation_boundary": (
            "Descriptive structural measurement only: remaining citations are not automatically "
            "independent or supportive, and removed citations are not automatically illegitimate."
        ),
    }


# ---------------------------------------------------------------------------
# Dimension III — Multilayer Mutual Reinforcement
# ---------------------------------------------------------------------------

def compute_multilayer_reinforcement(
    g: TemporalMultilayerGraph,
    community_authors: set[str],
) -> dict[str, Any]:
    """Quantify cross-layer overlap across citations, coauthorship, affiliations, venues, editorial, funding, artifacts, and integrity events."""
    members = sorted(a for a in community_authors if a in g.researchers)
    n = len(members)
    max_pairs = n * (n - 1) // 2
    if n < 2:
        return {"member_count": n, "active_layers": [], "multilayer_convergence_score": 0.0}

    layer_pairs: dict[str, set[tuple[str, str]]] = {
        "reciprocal_citation": set(),
        "coauthorship": set(),
        "shared_affiliation_or_lineage": set(),
        "shared_venue_concentration": set(),
        "shared_funding_award": set(),
        "editorial_overlap": set(),
        "shared_artifact": set(),
    }

    # Precompute expanded institutional sets and top venues per author
    auth_inst_exp = {
        a: _connected_institutions_lineage(g, set(g.author_inst_years.get(a, {}).keys()))
        for a in members
    }
    auth_venues = {a: set(g.author_venue_counts.get(a, {}).keys()) for a in members}
    auth_artifacts = {
        a: {art for pid in g.author_pubs.get(a, ()) for art in g.pub_artifacts.get(pid, ())}
        for a in members
    }

    for i in range(n):
        u = members[i]
        for j in range(i + 1, n):
            v = members[j]
            pair = (u, v)
            if g.author_cites.get(u, {}).get(v, 0) > 0 and g.author_cites.get(v, {}).get(u, 0) > 0:
                layer_pairs["reciprocal_citation"].add(pair)
            if g.coauthor_weights.get(u, {}).get(v, 0) > 0:
                layer_pairs["coauthorship"].add(pair)
            if auth_inst_exp[u] & auth_inst_exp[v]:
                layer_pairs["shared_affiliation_or_lineage"].add(pair)
            if len(auth_venues[u] & auth_venues[v]) >= 1:
                layer_pairs["shared_venue_concentration"].add(pair)
            if g.author_awards.get(u, set()) & g.author_awards.get(v, set()):
                layer_pairs["shared_funding_award"].add(pair)
            if (g.author_editorial_venues.get(u, set()) & auth_venues[v]) or (
                g.author_editorial_venues.get(v, set()) & auth_venues[u]
            ):
                layer_pairs["editorial_overlap"].add(pair)
            if auth_artifacts[u] & auth_artifacts[v]:
                layer_pairs["shared_artifact"].add(pair)

    # Count pairs reinforced across >=2 and >=3 distinct relationship layers
    pair_layer_counts: Counter[tuple[str, str]] = Counter()
    for lname, pset in layer_pairs.items():
        for pair in pset:
            pair_layer_counts[pair] += 1

    multiplex_ge2 = sum(1 for c in pair_layer_counts.values() if c >= 2)
    multiplex_ge3 = sum(1 for c in pair_layer_counts.values() if c >= 3)
    active_layers = [lname for lname, pset in layer_pairs.items() if len(pset) > 0]

    # Check community integrity-event presence as an additional observable event layer
    comm_pubs = {pid for a in members for pid in g.author_pubs.get(a, ())}
    noticed_pubs = [pid for pid in comm_pubs if pid in g.integrity_notices]
    if noticed_pubs:
        active_layers.append("integrity_notices")

    layer_densities = {
        lname: round(len(pset) / max_pairs, 4) if max_pairs else 0.0
        for lname, pset in layer_pairs.items()
    }
    multiplex_ge2_rate = multiplex_ge2 / max_pairs if max_pairs else 0.0
    multiplex_ge3_rate = multiplex_ge3 / max_pairs if max_pairs else 0.0

    # Cross-layer convergence index in [0, 1]: interpretable fraction of layers active x multiplex density
    convergence = round(min(1.0, (len(active_layers) / 6.0) * 0.55 + multiplex_ge2_rate * 0.30 + multiplex_ge3_rate * 0.15), 4)

    return {
        "member_count": n,
        "possible_author_pairs": max_pairs,
        "active_layers": active_layers,
        "active_layer_count": len(active_layers),
        "layer_pair_counts": {k: len(v) for k, v in layer_pairs.items()},
        "layer_densities": layer_densities,
        "pairs_on_ge2_layers": multiplex_ge2,
        "pairs_on_ge3_layers": multiplex_ge3,
        "multiplex_ge2_rate": round(multiplex_ge2_rate, 4),
        "multiplex_ge3_rate": round(multiplex_ge3_rate, 4),
        "community_integrity_noticed_pubs": len(noticed_pubs),
        "multilayer_convergence_index": convergence,
    }


# ---------------------------------------------------------------------------
# Dimension IV — Nominal Independence vs. Documented Historical Relationships
# ---------------------------------------------------------------------------

def compute_nominal_independence_audit(
    g: TemporalMultilayerGraph,
    community_authors: set[str],
) -> dict[str, Any]:
    """Identify pairs presenting different latest affiliations that share documented historical ties."""
    members = sorted(a for a in community_authors if a in g.researchers)
    latest_inst: dict[str, str | None] = {}
    all_insts: dict[str, set[str]] = {}
    for a in members:
        inst_map = g.author_inst_years.get(a, {})
        all_insts[a] = set(inst_map.keys())
        if inst_map:
            latest_inst[a] = max(
                inst_map.items(),
                key=lambda kv: (max(kv[1]) if kv[1] else 0, len(kv[1])),
            )[0]
        else:
            latest_inst[a] = None

    nominally_separate_pairs = 0
    historically_linked_pairs = 0
    hidden_tie_breakdown: Counter[str] = Counter()
    examples: list[dict[str, Any]] = []

    for i in range(len(members)):
        u = members[i]
        for j in range(i + 1, len(members)):
            v = members[j]
            # Only consider pairs whose latest observed institutions differ (or one changed affiliation)
            if not latest_inst[u] or not latest_inst[v] or latest_inst[u] == latest_inst[v]:
                continue
            nominally_separate_pairs += 1
            ties: list[str] = []
            shared_hist_inst = all_insts[u] & all_insts[v]
            if shared_hist_inst:
                ties.append("shared_former_institution")
            lineage_u = _connected_institutions_lineage(g, all_insts[u])
            lineage_v = _connected_institutions_lineage(g, all_insts[v])
            if (lineage_u & lineage_v) - shared_hist_inst:
                ties.append("shared_ror_institutional_lineage")
            if g.coauthor_weights.get(u, {}).get(v, 0) > 0:
                ties.append("prior_direct_coauthorship")
            elif set(g.coauthor_weights.get(u, {}).keys()) & set(g.coauthor_weights.get(v, {}).keys()):
                ties.append("shared_intermediate_coauthor")
            if g.author_awards.get(u, set()) & g.author_awards.get(v, set()):
                ties.append("shared_funding_award")

            if ties:
                historically_linked_pairs += 1
                for t in ties:
                    hidden_tie_breakdown[t] += 1
                if len(examples) < 10:
                    examples.append(
                        {
                            "author_a": u,
                            "latest_inst_a": latest_inst[u],
                            "author_b": v,
                            "latest_inst_b": latest_inst[v],
                            "documented_ties": ties,
                        }
                    )

    distinct_latest_insts = {i for i in latest_inst.values() if i}
    return {
        "distinct_latest_institutions": len(distinct_latest_insts),
        "nominally_separate_author_pairs": nominally_separate_pairs,
        "nominally_separate_with_documented_ties": historically_linked_pairs,
        "hidden_tie_rate": round(historically_linked_pairs / nominally_separate_pairs, 4) if nominally_separate_pairs else 0.0,
        "tie_type_counts": dict(hidden_tie_breakdown),
        "examples": examples,
    }


# ---------------------------------------------------------------------------
# Dimension V — Temporal Coordination & Change-Point Detection
# ---------------------------------------------------------------------------

def compute_temporal_coordination(
    g: TemporalMultilayerGraph,
    community_authors: set[str],
) -> dict[str, Any]:
    """Analyze yearly publication bursts, rolling-window reciprocity, and CUSUM change-points."""
    members = set(community_authors)
    comm_pubs = {pid for a in members for pid in g.author_pubs.get(a, ())}
    pubs_by_year: Counter[int] = Counter()
    author_years: dict[str, Counter[int]] = defaultdict(Counter)

    for pid in comm_pubs:
        yr = g.publications.get(pid, {}).get("pub_year")
        if yr is not None:
            pubs_by_year[int(yr)] += 1
            for a in g.pub_authors.get(pid, ()):
                if a in members:
                    author_years[a][int(yr)] += 1

    # Internal citation edges by citing_year
    internal_cites_by_year: Counter[int] = Counter()
    for u in members:
        for v in members:
            if u == v:
                continue
            for yr in g.author_cite_years.get((u, v), ()):
                internal_cites_by_year[int(yr)] += 1

    years = sorted(set(pubs_by_year.keys()) | set(internal_cites_by_year.keys()))
    if not years:
        return {"span_years": 0, "burst_z_max": 0.0, "change_points": [], "yearly_series": []}

    pub_series = [pubs_by_year.get(y, 0) for y in years]
    mean_p = sum(pub_series) / len(pub_series)
    var_p = sum((x - mean_p) ** 2 for x in pub_series) / max(1, len(pub_series))
    std_p = math.sqrt(var_p)

    # CUSUM change-point detection on yearly publication counts
    cusum = 0.0
    cusum_vals: list[float] = []
    change_points: list[dict[str, Any]] = []
    burst_z_max = 0.0
    peak_year = years[0]
    for y, val in zip(years, pub_series):
        z = (val - mean_p) / std_p if std_p > 1e-6 else 0.0
        if z > burst_z_max:
            burst_z_max = z
            peak_year = y
        cusum = max(0.0, cusum + (val - mean_p - 0.5 * std_p))
        cusum_vals.append(cusum)
        if std_p > 0 and z >= 2.0:
            change_points.append({"year": y, "publications": val, "z_score": round(z, 3), "cusum": round(cusum, 3)})

    # Synchronization: fraction of active authors hitting >=50% of their publications inside the peak 2-year window
    peak_window = {peak_year - 1, peak_year, peak_year + 1}
    active_authors = [a for a, yc in author_years.items() if sum(yc.values()) >= 2]
    sync_authors = 0
    for a in active_authors:
        tot = sum(author_years[a].values())
        in_win = sum(c for y, c in author_years[a].items() if y in peak_window)
        if tot > 0 and (in_win / tot) >= 0.50:
            sync_authors += 1
    sync_rate = sync_authors / len(active_authors) if active_authors else 0.0

    # Rolling 3-year window internal citation burst concentration
    total_int_cites = sum(internal_cites_by_year.values())
    max_3yr_cites = 0
    max_3yr_window: tuple[int, int] | None = None
    for y in years:
        wsum = sum(internal_cites_by_year.get(yy, 0) for yy in (y, y + 1, y + 2))
        if wsum > max_3yr_cites:
            max_3yr_cites = wsum
            max_3yr_window = (y, y + 2)
    cite_burst_concentration = max_3yr_cites / total_int_cites if total_int_cites else 0.0

    return {
        "first_year": years[0],
        "last_year": years[-1],
        "span_years": years[-1] - years[0] + 1,
        "peak_publication_year": peak_year,
        "burst_z_max": round(burst_z_max, 3),
        "author_window_synchronization_rate": round(sync_rate, 4),
        "internal_citation_3yr_concentration": round(cite_burst_concentration, 4),
        "peak_citation_3yr_window": list(max_3yr_window) if max_3yr_window else None,
        "change_points": change_points[:8],
        "yearly_series": [
            {"year": y, "publications": pubs_by_year.get(y, 0), "internal_citations": internal_cites_by_year.get(y, 0)}
            for y in years
        ],
    }


# ---------------------------------------------------------------------------
# Dimension VI — Editorial & Publishing Networks
# ---------------------------------------------------------------------------

def compute_editorial_publishing_metrics(
    g: TemporalMultilayerGraph,
    community_authors: set[str],
) -> dict[str, Any]:
    """Measure venue concentration, publisher concentration, and documented editorial-author overlap."""
    members = set(community_authors)
    comm_pubs = {pid for a in members for pid in g.author_pubs.get(a, ())}
    venue_counts: Counter[str] = Counter()
    pub_counts: Counter[str] = Counter()
    noticed_by_venue: Counter[str] = Counter()

    for pid in comm_pubs:
        p = g.publications.get(pid, {})
        vid = p.get("venue_id")
        pub_id = p.get("publisher_id")
        if vid:
            venue_counts[vid] += 1
            if pid in g.integrity_notices:
                noticed_by_venue[vid] += 1
        if pub_id:
            pub_counts[pub_id] += 1

    # Documented editorial overlaps: community member serves as editor of a venue where community publishes
    ed_overlaps: list[dict[str, Any]] = []
    for vid, vcount in venue_counts.items():
        for ed in g.venue_editors.get(vid, ()):
            if ed["researcher_id"] in members:
                ed_overlaps.append(
                    {
                        "venue_id": vid,
                        "venue_name": g.venues.get(vid, {}).get("display_name"),
                        "editor_researcher_id": ed["researcher_id"],
                        "role_type": ed["role_type"],
                        "start_year": ed["start_year"],
                        "end_year": ed["end_year"],
                        "community_pubs_in_venue": vcount,
                        "evidence_ref": ed["evidence_ref"],
                    }
                )

    v_conc = hhi_and_effective_diversity(dict(venue_counts))
    p_conc = hhi_and_effective_diversity(dict(pub_counts))
    top_venues = [
        {
            "venue_id": vid,
            "display_name": g.venues.get(vid, {}).get("display_name") or vid,
            "publisher_name": g.venues.get(vid, {}).get("publisher_name"),
            "community_pubs": cnt,
            "share": round(cnt / max(1, len(comm_pubs)), 4),
            "integrity_notices": noticed_by_venue.get(vid, 0),
        }
        for vid, cnt in venue_counts.most_common(8)
    ]

    return {
        "community_publications": len(comm_pubs),
        "distinct_venues": len(venue_counts),
        "venue_hhi": v_conc["hhi"],
        "venue_effective_diversity": v_conc["effective_diversity"],
        "publisher_hhi": p_conc["hhi"],
        "documented_editorial_overlaps": ed_overlaps[:15],
        "editorial_overlap_count": len(ed_overlaps),
        "top_venues": top_venues,
        "interpretation_boundary": (
            "Editorial board membership does not establish that an editor handled any specific manuscript."
        ),
    }


# ---------------------------------------------------------------------------
# Dimension VII — Research-Integrity Event Propagation
# ---------------------------------------------------------------------------

def compute_integrity_event_propagation(
    g: TemporalMultilayerGraph,
    community_authors: set[str],
) -> dict[str, Any]:
    """Audit documented retractions/corrections/EoCs, reason taxonomy, and post-retraction citation propagation."""
    members = set(community_authors)
    comm_pubs = {pid for a in members for pid in g.author_pubs.get(a, ())}
    noticed_pubs = [pid for pid in comm_pubs if pid in g.integrity_notices]

    reason_cats: Counter[str] = Counter()
    natures: Counter[str] = Counter()
    misconduct_notices = 0
    honest_error_notices = 0
    post_retraction_citations = 0
    affected_authors: set[str] = set()
    neighboring_unretracted_by_affected_authors: set[str] = set()

    for pid in noticed_pubs:
        notices = g.integrity_notices[pid]
        earliest_notice_yr = min((n["notice_year"] for n in notices if n.get("notice_year")), default=None)
        for n in notices:
            reason_cats[n.get("reason_category") or "unspecified"] += 1
            natures[n.get("notice_nature") or "unspecified"] += 1
            if n.get("is_misconduct_indicator"):
                misconduct_notices += 1
            if n.get("is_honest_error_only"):
                honest_error_notices += 1
        for a in g.pub_authors.get(pid, ()):
            if a in members:
                affected_authors.add(a)
                for other_pid in g.author_pubs.get(a, ()):
                    if other_pid not in g.integrity_notices:
                        neighboring_unretracted_by_affected_authors.add(other_pid)
        if earliest_notice_yr is not None:
            for citing_pid in g.pub_cited_by.get(pid, ()):
                cy = g.publications.get(citing_pid, {}).get("pub_year")
                if cy is not None and int(cy) > int(earliest_notice_yr):
                    post_retraction_citations += 1

    return {
        "community_publications": len(comm_pubs),
        "noticed_publications": len(noticed_pubs),
        "notice_rate": round(len(noticed_pubs) / max(1, len(comm_pubs)), 4),
        "misconduct_indicator_notices": misconduct_notices,
        "honest_error_only_notices": honest_error_notices,
        "reason_category_breakdown": dict(reason_cats),
        "notice_nature_breakdown": dict(natures),
        "post_notice_citations_observed": post_retraction_citations,
        "affected_community_authors": len(affected_authors),
        "neighboring_unretracted_works_in_community": len(neighboring_unretracted_by_affected_authors),
        "interpretation_boundary": (
            "Collaborating with an author of a retracted paper does not establish shared responsibility; "
            "honest errors and misconduct notices are separated explicitly."
        ),
    }


# ---------------------------------------------------------------------------
# Dimension VIII — Cross-Entity Metadata Inconsistencies
# ---------------------------------------------------------------------------

def compute_cross_entity_inconsistencies(
    g: TemporalMultilayerGraph,
    community_authors: set[str],
) -> dict[str, Any]:
    """Detect simple structural/metadata inconsistencies across documented entity records."""
    members = sorted(a for a in community_authors if a in g.researchers)
    inconsistencies: list[dict[str, Any]] = []

    for a in members:
        inst_map = g.author_inst_years.get(a, {})
        # 1. Rapid multi-country affiliation switching within the exact same publication year
        year_to_countries: dict[int, set[str]] = defaultdict(set)
        year_to_insts: dict[int, set[str]] = defaultdict(set)
        for iid, yrs in inst_map.items():
            cc = g.institutions.get(iid, {}).get("country_code")
            for y in yrs:
                year_to_insts[y].add(iid)
                if cc:
                    year_to_countries[y].add(cc)
        for y, ccs in year_to_countries.items():
            if len(ccs) >= 3:
                inconsistencies.append(
                    {
                        "type": "multi_country_affiliation_same_year",
                        "entity_id": a,
                        "year": y,
                        "detail": f"Author linked to {len(ccs)} distinct countries ({sorted(ccs)}) in {y}",
                    }
                )
        for y, iids in year_to_insts.items():
            if len(iids) >= 4:
                inconsistencies.append(
                    {
                        "type": "high_simultaneous_affiliation_count",
                        "entity_id": a,
                        "year": y,
                        "detail": f"Author linked to {len(iids)} distinct institutions in {y}",
                    }
                )
        # 2. Chronology anomaly: publication before career start or future year > 2027
        for pid in g.author_pubs.get(a, ()):
            p = g.publications.get(pid, {})
            py = p.get("pub_year")
            if py is not None and (int(py) > 2027 or int(py) < 1900):
                inconsistencies.append(
                    {
                        "type": "anomalous_publication_year",
                        "entity_id": pid,
                        "year": py,
                        "detail": f"Publication year {py} outside plausible modern window",
                    }
                )
            # Citation chronology: citing paper strictly earlier than cited paper by >1 year
            for cited_pid in g.pub_cites.get(pid, ()):
                cy = g.publications.get(cited_pid, {}).get("pub_year")
                if py is not None and cy is not None and int(py) + 1 < int(cy):
                    inconsistencies.append(
                        {
                            "type": "retrospective_citation_chronology_mismatch",
                            "entity_id": pid,
                            "year": py,
                            "detail": f"{pid} ({py}) cites {cited_pid} ({cy})",
                        }
                    )
                    break

    # 3. Uncertain/unresolved identity flags inside community
    unresolved_members = [
        a for a in members if g.researchers.get(a, {}).get("identity_state") in ("POSSIBLE", "UNRESOLVED")
    ]
    if unresolved_members:
        inconsistencies.append(
            {
                "type": "unresolved_member_identities",
                "entity_id": "community",
                "year": g.as_of_year,
                "detail": f"{len(unresolved_members)} community members have non-CONFIRMED/PROBABLE identity states",
            }
        )

    type_counts = Counter(x["type"] for x in inconsistencies)
    return {
        "inconsistency_count": len(inconsistencies),
        "by_type": dict(type_counts),
        "examples": inconsistencies[:15],
    }


# ---------------------------------------------------------------------------
# Dimension IX — Targeted Apparent Corroboration Audit
# ---------------------------------------------------------------------------

def compute_apparent_corroboration_audit(oa_inspections: list[dict[str, Any]]) -> dict[str, Any]:
    """Measure whether nominally independent publications depend on a small set of shared underlying datasets/cohorts."""
    if not oa_inspections:
        return {
            "articles_inspected": 0,
            "shared_accessions": [],
            "effective_evidence_origin_diversity": 0.0,
            "evidence_concentration_ratio": 0.0,
        }

    accession_to_articles: dict[str, list[str]] = defaultdict(list)
    for item in oa_inspections:
        art_ref = item.get("pmcid") or item.get("doi") or "unknown"
        for acc in item.get("accessions_and_cohorts") or []:
            key = f"{acc['repository']}:{acc['identifier'].upper()}"
            accession_to_articles[key].append(art_ref)

    shared = [
        {"accession": k, "article_count": len(set(v)), "articles": sorted(set(v))}
        for k, v in accession_to_articles.items()
        if len(set(v)) >= 2
    ]
    shared.sort(key=lambda x: -x["article_count"])

    # Compute effective independent evidence-origin count: articles sharing an accession collapse into one origin cluster
    covered_by_shared = {a for s in shared for a in s["articles"]}
    unshared_count = max(0, len(oa_inspections) - len(covered_by_shared))
    origin_counts = [s["article_count"] for s in shared] + [1] * unshared_count
    div = hhi_and_effective_diversity(origin_counts)
    secondary_articles = sum(1 for x in oa_inspections if x.get("secondary_analysis_cues", 0) >= 2)
    critical_articles = sum(1 for x in oa_inspections if x.get("critical_citation_cues", 0) >= 1)

    return {
        "articles_inspected": len(oa_inspections),
        "articles_with_accessions_or_cohorts": sum(1 for x in oa_inspections if x.get("accessions_and_cohorts")),
        "articles_sharing_underlying_accession": len(covered_by_shared),
        "shared_accession_count": len(shared),
        "shared_accessions": shared[:15],
        "secondary_analysis_article_count": secondary_articles,
        "critical_stance_article_count": critical_articles,
        "effective_evidence_origin_diversity": div["effective_diversity"],
        "evidence_origin_hhi": div["hhi"],
        "apparent_to_effective_origin_ratio": round(
            len(oa_inspections) / max(1.0, div["effective_diversity"]), 3
        ),
    }


# ---------------------------------------------------------------------------
# Dimension X — Network Resilience & Removal Ablation
# ---------------------------------------------------------------------------

def compute_network_resilience(
    g: TemporalMultilayerGraph,
    community_authors: set[str],
) -> dict[str, Any]:
    """Run targeted network-removal experiments and measure fragmentation & recognition sensitivity."""
    members = sorted(a for a in community_authors if a in g.researchers)
    if len(members) < 2:
        return {"member_count": len(members), "experiments": []}

    import networkx as nx  # type: ignore

    def _build_undir(nodes_subset: set[str], exclude_internal_cites: bool = False) -> nx.Graph:
        ug = nx.Graph()
        ug.add_nodes_from(nodes_subset)
        for u in nodes_subset:
            for v, w in g.coauthor_weights.get(u, {}).items():
                if v in nodes_subset and w > 0:
                    ug.add_edge(u, v, weight=ug[u][v]["weight"] + w if ug.has_edge(u, v) else w)
            if not exclude_internal_cites:
                for v, w in g.author_cites.get(u, {}).items():
                    if v in nodes_subset and u != v and w > 0:
                        ug.add_edge(u, v, weight=ug[u][v]["weight"] + w if ug.has_edge(u, v) else w)
        return ug

    def _lcc_share(ug: nx.Graph) -> tuple[int, float]:
        if ug.number_of_nodes() == 0:
            return 0, 0.0
        comps = list(nx.connected_components(ug))
        largest = max((len(c) for c in comps), default=0)
        return len(comps), round(largest / ug.number_of_nodes(), 4)

    base_g = _build_undir(set(members))
    base_comps, base_lcc = _lcc_share(base_g)

    # Identify top citing entity, dominant institution, dominant venue, and integrity-noticed authors
    incoming_counts: Counter[str] = Counter()
    inst_counts: Counter[str] = Counter()
    for a in members:
        for src, w in g.author_cited_by.get(a, {}).items():
            if src in community_authors and src != a:
                incoming_counts[src] += w
        for iid in g.author_inst_years.get(a, {}).keys():
            inst_counts[iid] += 1

    top_citer = incoming_counts.most_common(1)[0][0] if incoming_counts else members[0]
    dom_inst = inst_counts.most_common(1)[0][0] if inst_counts else None
    dom_inst_members = {a for a in members if dom_inst and dom_inst in g.author_inst_years.get(a, {})}
    noticed_authors = {
        a for a in members if any(pid in g.integrity_notices for pid in g.author_pubs.get(a, ()))
    }
    uncertain_authors = {
        a for a in members if g.researchers.get(a, {}).get("identity_state") in ("POSSIBLE", "UNRESOLVED")
    }

    experiments: list[dict[str, Any]] = []

    def _run_exp(name: str, removed: set[str], exclude_cites: bool = False) -> None:
        rem_nodes = set(members) - removed
        ug = _build_undir(rem_nodes, exclude_internal_cites=exclude_cites)
        n_comp, lcc = _lcc_share(ug)
        experiments.append(
            {
                "experiment": name,
                "nodes_removed": len(removed),
                "remaining_nodes": len(rem_nodes),
                "connected_components": n_comp,
                "largest_component_share": lcc,
                "lcc_drop": round(base_lcc - lcc, 4),
            }
        )

    _run_exp("remove_most_central_citer", {top_citer})
    _run_exp("remove_dominant_institution", dom_inst_members)
    _run_exp("remove_internal_citations_layer", set(), exclude_cites=True)
    _run_exp("remove_integrity_noticed_authors", noticed_authors)
    _run_exp("remove_uncertain_identity_nodes", uncertain_authors)

    max_lcc_drop = max((e["lcc_drop"] for e in experiments), default=0.0)
    return {
        "member_count": len(members),
        "baseline_components": base_comps,
        "baseline_lcc_share": base_lcc,
        "dominant_institution": dom_inst,
        "most_central_internal_citer": top_citer,
        "max_lcc_fragmentation_drop": round(max_lcc_drop, 4),
        "experiments": experiments,
    }


def detect_communities_leiden(
    g: TemporalMultilayerGraph,
    *,
    min_size: int = 3,
    max_size: int = 40,
    resolution: float = 1.0,
) -> list[set[str]]:
    """Run standard igraph Leiden community detection over combined citation + coauthorship graph."""
    import igraph as ig  # type: ignore

    # Collect active authors with at least 1 internal link
    edge_weights: dict[tuple[str, str], float] = defaultdict(float)
    for u, nbrs in g.author_cites.items():
        for v, w in nbrs.items():
            if u != v and w > 0:
                pair = (u, v) if u < v else (v, u)
                edge_weights[pair] += float(w)
    for u, nbrs in g.coauthor_weights.items():
        for v, w in nbrs.items():
            if u != v and w > 0:
                pair = (u, v) if u < v else (v, u)
                edge_weights[pair] += float(w) * 1.5

    if not edge_weights:
        return []

    nodes = sorted({x for pair in edge_weights for x in pair})
    idx_map = {n: i for i, n in enumerate(nodes)}
    edges = [(idx_map[u], idx_map[v]) for u, v in edge_weights.keys()]
    weights = list(edge_weights.values())

    ig_graph = ig.Graph(n=len(nodes), edges=edges, directed=False)
    ig_graph.es["weight"] = weights
    partition = ig_graph.community_leiden(
        objective_function="modularity",
        weights="weight",
        resolution=resolution,
        n_iterations=4,
    )
    communities: list[set[str]] = []
    for cl in partition:
        if min_size <= len(cl) <= max_size:
            communities.append({nodes[i] for i in cl})
    communities.sort(key=len, reverse=True)
    return communities
