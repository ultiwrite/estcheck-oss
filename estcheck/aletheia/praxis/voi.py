# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Value of Information (VOI) & Optimal Provenance Acquisition (`recommend_next_evidence`).

Answers PRAXIS §1 & §6 Direction G:
  "What additional provenance fact would most efficiently reduce uncertainty about
   independence or fragility?"

Ranks two concrete, actionable classes of provenance queries:
1. Resolving an UNRESOLVED study's underlying dataset/cohort/trial origin:
   - Computes expected Manski interval width reduction E[Delta W(u)] and fragility-decision
     impact (weighted by study influence / metadata signal, e.g., citation count or shared
     references/authors with the dominant hub).
2. Verifying an UNCERTAIN (`INFERRED`) dependency edge:
   - Computes exact expected shift |Delta N_opt(e)| weighted by edge uncertainty u_e if the
     inferred link is confirmed vs. refuted.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from estcheck.aletheia.axioma.model import (
    DependencyRelation,
    EvidenceIndependenceGraph,
    FoundationNode,
)
from estcheck.aletheia.praxis.identifiability import compute_nested_partial_identification_bounds
from estcheck.aletheia.praxis.models import compute_praxis_effective_evidence


def recommend_next_evidence(
    graph: EvidenceIndependenceGraph,
    *,
    top_k: int = 10,
    include_inferred_edge_audit: bool = True,
) -> dict[str, Any]:
    """Rank provenance verification actions by Expected Identification Width Reduction & GLS Impact."""
    bounds = compute_nested_partial_identification_bounds(graph)
    base_width = float(bounds["manski_assumption_free"]["width"])
    base_lo = float(bounds["manski_assumption_free"]["lower"])
    base_hi = float(bounds["manski_assumption_free"]["upper"])
    base_praxis = compute_praxis_effective_evidence(graph, include_sensitivity_regimes=False)
    base_gls = float(base_praxis["gls_optimal_n_eff"])

    # Compute empirical reuse prior from observed studies
    resolved_set: set[str] = set()
    f_counts: Counter[str] = Counter()
    ctx_neighbors: dict[str, set[str]] = {}
    ref_neighbors: dict[str, set[str]] = {}
    for rel in graph.relations:
        if rel.epistemic_status == "UNRESOLVED":
            continue
        if rel.is_contextual_only:
            ctx_neighbors.setdefault(rel.source_id, set()).add(rel.target_id)
            continue
        if rel.relation_type == "SHARED_FOUNDATIONAL_REF":
            ref_neighbors.setdefault(rel.source_id, set()).add(rel.target_id)
            continue
        if rel.is_primary_epistemic and rel.source_id in graph.evidence and rel.target_id in graph.foundations:
            resolved_set.add(rel.source_id)
            f_counts[rel.target_id] += 1

    n_res = len(resolved_set)
    s_obs = len(f_counts)
    p_novel_prior = (1.0 + min(s_obs, n_res)) / (2.0 + n_res)
    p_reuse_prior = 1.0 - p_novel_prior

    # Identify top hub & its contextual/reference signature to estimate hub-overlap probability
    top_hub = f_counts.most_common(1)[0][0] if f_counts else None
    hub_studies = {
        r.source_id
        for r in graph.relations
        if top_hub and r.target_id == top_hub and r.source_id in graph.evidence
    }
    hub_refs = {ref for s in hub_studies for ref in ref_neighbors.get(s, ())}
    hub_ctx = {c for s in hub_studies for c in ctx_neighbors.get(s, ())}

    unresolved_ids = sorted(eid for eid in graph.evidence if eid not in resolved_set)
    recommendations: list[dict[str, Any]] = []

    # 1. Rank unresolved studies
    for eid in unresolved_ids:
        enode = graph.evidence[eid]
        # Contextual/reference proximity does NOT count as primary dependence, ONLY as an active-learning
        # triage signal for WHICH unresolved paper to inspect first!
        ref_ov = len(ref_neighbors.get(eid, set()) & hub_refs)
        ctx_ov = len(ctx_neighbors.get(eid, set()) & hub_ctx)
        meta = enode.metadata or {}
        cited_by = int(meta.get("cited_by_count") or meta.get("citations") or 0)

        # Under monotone GLS Manski bounds:
        # - Resolving 1 unresolved study shrinks width W = U - L by EXACTLY 1.0 regardless of outcome!
        #   Wait: if it proves NOVEL -> L rises by +1.0, U stays fixed -> width drops by 1.0!
        #         if it proves SHARED with existing hub -> U drops by ~1.0, L stays fixed -> width drops by ~1.0!
        # - What differentiates studies is:
        #   (a) Expected fragility shift (if it maps onto the top hub, top-hub SPOF exposure increases),
        #   (b) Downstream citation impact / weight in literature synthesis,
        #   (c) Posterior probability of hub membership from bibliographic triage cues.
        hub_boost = min(0.35, 0.12 * ref_ov + 0.08 * ctx_ov)
        p_hub = min(0.95, p_reuse_prior + hub_boost) if top_hub else p_reuse_prior
        # Exact width drop for resolving one unresolved node under [max(1, N_opt(res)), N_opt(res) + U]:
        # - If novel: L' = L + 1, U' = U -> Delta W = 1.0
        # - If shared with existing hub: L' = L, U' = U - 1 -> Delta W = 1.0
        # Therefore exact guaranteed minimax width reduction = 1.0 (when base_width >= 1.0)!
        guaranteed_width_drop = min(base_width, 1.0)
        # Priority score combines guaranteed width reduction + fragility-decision leverage + citation visibility
        cite_factor = 1.0 + min(1.0, (cited_by ** 0.5) / 25.0) if cited_by > 0 else 1.0
        fragility_leverage = round(p_hub * cite_factor, 4)
        voi_score = round(guaranteed_width_drop * (1.0 + 0.5 * fragility_leverage), 4)

        rationale_parts = [f"Guaranteed Manski width reduction: -{guaranteed_width_drop:.2f} studies"]
        if top_hub and ref_ov > 0:
            rationale_parts.append(f"shares {ref_ov} foundational citation(s) with dominant hub `{top_hub}` (triage cue only)")
        if top_hub and ctx_ov > 0:
            rationale_parts.append(f"shares {ctx_ov} contextual tie(s) with hub studies (triage cue only)")
        if cited_by > 0:
            rationale_parts.append(f"{cited_by} citations (high literature visibility)")

        # Cost/availability-aware adaptive VOI fields (additive, backward-compatible)
        est_cost = float(meta.get("estimated_query_cost") or (1.0 if enode.doi else 2.0))
        avail_prior = float(meta.get("availability_prior") or (0.90 if est_cost <= 1.5 else 0.78))
        p_novel_i = max(0.05, min(0.90, p_novel_prior * (1.0 - 0.50 * p_hub)))
        adaptive_voi_per_cost = round((avail_prior * (guaranteed_width_drop * (0.5 + p_novel_i))) / max(est_cost, 0.25), 4)

        recommendations.append(
            {
                "query_type": "resolve_unresolved_study_origin",
                "target_id": eid,
                "title": enode.title or eid,
                "doi": enode.doi,
                "expected_width_reduction": round(guaranteed_width_drop, 4),
                "minimax_width_reduction": round(guaranteed_width_drop, 4),
                "estimated_hub_overlap_prior": round(p_hub, 4),
                "estimated_query_cost": round(est_cost, 2),
                "availability_prior": round(avail_prior, 2),
                "adaptive_voi_per_cost": adaptive_voi_per_cost,
                "fragility_leverage": fragility_leverage,
                "voi_priority_score": voi_score,
                "recommended_action": (
                    f"Inspect Methods / Data Availability of `{eid}` to determine dataset/cohort/trial accession "
                    f"(e.g., NCT, GEO, BioProject, or cohort name)."
                ),
                "rationale": "; ".join(rationale_parts),
            }
        )

    # 2. Rank uncertain INFERRED primary edges (confirming vs refuting shifts GLS N_opt)
    if include_inferred_edge_audit:
        inferred_primary = [
            (i, r)
            for i, r in enumerate(graph.relations)
            if r.epistemic_status == "INFERRED"
            and r.is_primary_epistemic
            and not r.is_contextual_only
            and r.relation_type != "SHARED_FOUNDATIONAL_REF"
            and float(r.uncertainty) > 0.05
        ]
        # Limit exact counterfactual evaluation to at most 40 highest-uncertainty edges for speed
        inferred_primary.sort(key=lambda pair: (-float(pair[1].uncertainty), pair[1].source_id, pair[1].target_id))
        for rel_idx, rel in inferred_primary[:40]:
            u_e = max(0.0, min(1.0, float(rel.uncertainty)))
            # Build refuted copy (remove edge) and confirmed copy (set OBSERVED, uncertainty=0)
            g_ref = EvidenceIndependenceGraph(graph_id="voi_ref")
            g_cnf = EvidenceIndependenceGraph(graph_id="voi_cnf")
            for en in graph.evidence.values():
                g_ref.add_evidence(en)
                g_cnf.add_evidence(en)
            for fn in graph.foundations.values():
                g_ref.add_foundation(fn)
                g_cnf.add_foundation(fn)
            for j, r2 in enumerate(graph.relations):
                if j == rel_idx:
                    g_cnf.add_relation(
                        DependencyRelation(
                            source_id=r2.source_id,
                            target_id=r2.target_id,
                            relation_type=r2.relation_type,
                            epistemic_status="OBSERVED",
                            dependency_strength=1.0,
                            uncertainty=0.0,
                            provenance=r2.provenance,
                        )
                    )
                else:
                    g_ref.add_relation(r2)
                    g_cnf.add_relation(r2)
            gls_ref = float(compute_praxis_effective_evidence(g_ref, include_sensitivity_regimes=False)["gls_optimal_n_eff"])
            gls_cnf = float(compute_praxis_effective_evidence(g_cnf, include_sensitivity_regimes=False)["gls_optimal_n_eff"])
            swing = abs(gls_ref - gls_cnf)
            exp_shift = u_e * swing
            if swing > 1e-4:
                recommendations.append(
                    {
                        "query_type": "verify_inferred_dependency_edge",
                        "target_id": f"{rel.source_id}->{rel.target_id}",
                        "source_id": rel.source_id,
                        "foundation_id": rel.target_id,
                        "relation_type": rel.relation_type,
                        "edge_uncertainty": round(u_e, 4),
                        "expected_width_reduction": round(exp_shift, 4),
                        "minimax_width_reduction": round(0.5 * swing, 4),
                        "gls_if_confirmed": round(gls_cnf, 4),
                        "gls_if_refuted": round(gls_ref, 4),
                        "gls_swing": round(swing, 4),
                        "voi_priority_score": round(exp_shift, 4),
                        "recommended_action": (
                            f"Verify inferred {rel.relation_type} link `{rel.source_id}` -> `{rel.target_id}` "
                            f"(uncertainty={u_e:.2f}; confirming vs refuting shifts GLS N_opt from {gls_cnf:.3f} to {gls_ref:.3f})."
                        ),
                        "rationale": f"Expected GLS N_opt shift = {exp_shift:.4f} (full swing {swing:.4f} x uncertainty {u_e:.2f})",
                    }
                )

    recommendations.sort(key=lambda r: (-float(r["voi_priority_score"]), str(r["target_id"])))
    top_recs = recommendations[:top_k]

    # Compute exact cumulative width reduction if top-K unresolved studies are resolved
    n_unres_in_top = sum(1 for r in top_recs if r["query_type"] == "resolve_unresolved_study_origin")
    cum_width_drop = min(base_width, float(n_unres_in_top))

    return {
        "schema_version": "estcheck.praxis.voi-recommendation.v1",
        "current_state": {
            "n_studies": len(graph.evidence),
            "n_resolved": n_res,
            "n_unresolved": len(unresolved_ids),
            "gls_optimal_n_eff": round(base_gls, 4),
            "manski_interval": [round(base_lo, 4), round(base_hi, 4)],
            "manski_width": round(base_width, 4),
            "dominant_hub": top_hub,
        },
        "total_candidate_queries": len(recommendations),
        "top_provenance_queries": top_recs,
        "cumulative_width_reduction_top_k_unresolved": round(cum_width_drop, 4),
        "residual_width_after_top_k": round(max(0.0, base_width - cum_width_drop), 4),
        "triage_epistemic_note": (
            "Contextual ties and shared references are used strictly to prioritize WHICH unresolved "
            "study to inspect first — they NEVER alter the primary epistemic correlation matrix R."
        ),
    }
