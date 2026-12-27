import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from estcheck import comparison, config, engine, entities, receipt
from estcheck.ledger import Ledger


def counterparty_payload(domain: str) -> dict:
    with Ledger() as ledger:
        v = engine.verify_domain(ledger, domain)
        v["tenure_summary"] = entities.tenure_report(ledger, domain)
        v["evidence_references"] = v.get("sources", {})
        v["provenance"] = sorted({o["provenance_class"] for o in ledger.observations(domain=domain)})
        return v


def receipt_payload(receipt_id: str) -> str:
    key = os.environ.get("ESTCHECK_MCP_RECEIPT_API_KEY")
    if not key:
        return json.dumps({"error": "receipt retrieval is not configured"})
    with Ledger() as ledger:
        status, payload = receipt.read_delivered_receipt(ledger, receipt_id, key)
        return payload if status == 200 else json.dumps(payload)


def _register_receipt_tool(server):
    if os.environ.get("ESTCHECK_MCP_RECEIPT_API_KEY"):
        @server.tool()
        def estcheck_receipt(receipt_id: str) -> str:
            """Retrieve previously issued signed receipt JSON without running a new check."""
            return receipt_payload(receipt_id)
    return server


def history_payload(domain: str, at: str | None = None,
                    include_excerpt: bool = False,
                    mode: str = "as_observed") -> dict:
    with Ledger() as ledger:
        return ledger.history_at(domain, at or config.utcnow(),
                                 include_excerpt=bool(include_excerpt), mode=mode)


def comparison_payload(domain: list[str] | None = None) -> dict:
    with Ledger() as ledger:
        document = comparison.compare(ledger, [d for d in (domain or []) if d] or None)
    document["generated_at"] = config.utcnow()
    return document


def changes_payload(domain: str, since: str | None = None) -> dict:
    from estcheck import consequence
    with Ledger() as ledger:
        rows = ledger.changes(domain=domain, since=since)
    annotated = consequence.annotate(rows)
    verdicts: dict[str, int] = {}
    for item in annotated:
        verdicts[item["verdict"]] = verdicts.get(item["verdict"], 0) + 1
    return {"domain": domain, "verdict_counts": verdicts,
            "changes": [dict(row, **{"verdict": item["verdict"],
                                     "consequences": item["consequences"],
                                     "material_delta": item["material_delta"],
                                     "verdict_note": item["note"]})
                        for row, item in zip(rows, annotated)]}


def propositions_payload(domain: str = "", predicate: str = "",
                         as_of: str = "") -> dict:
    with Ledger() as ledger:
        rows = ledger.propositions(config.normalize_domain(domain) if domain else None,
                                   predicate=predicate or None)
        if as_of:
            rows = [row for row in rows if row["created_at"] <= as_of]
        return {"domain": domain or None, "as_of": as_of or config.utcnow(),
                "count": len(rows),
                "propositions": [{key: row[key] for key in
                                  ("id", "domain", "predicate", "object", "conditions",
                                   "exceptions", "geography", "temporal", "source",
                                   "evidentiary_status", "limitations", "relevance",
                                   "observation_id", "created_at")}
                                 for row in rows],
                "limitations": ["a proposition is an observed representation, not an "
                                "independently verified fact"]}


def product_payload() -> dict:
    from estcheck import product
    return product.descriptor()


def assets_payload() -> dict:
    with Ledger() as ledger:
        return ledger.assets_summary()


def evidence_bundle_payload(domain: str, at: str | None = None,
                            limit: int = 100) -> dict:
    from estcheck import evidence
    with Ledger() as ledger:
        return evidence.build_bundle(ledger, domain, at=at or None,
                                     history_limit=limit)


def outcomes_payload(subject: str) -> dict:
    from estcheck import outcomes
    with Ledger() as ledger:
        return {"schema_version": 1, "subject": subject,
                "public_only": True,
                "outcomes": outcomes.list_outcomes(ledger, subject, public_only=True)}


def commitments_payload(commitment_id: str | None = None) -> dict:
    """Published commitments, or the verification of one commitment's timestamp."""
    from estcheck import commitments as commitments_mod
    if commitment_id:
        return commitments_mod.verify(commitment_id)
    return commitments_mod.load()


def attestation_payload(attestation_id: str) -> dict:
    """One attestation with its signature, effect at this instant and explicit limits."""
    from estcheck import attestation as att_mod
    with Ledger() as ledger:
        row = ledger.attestation(attestation_id)
        if row is None:
            return {"found": False, "attestation_id": attestation_id,
                    "reason": "no attestation with that identifier"}
        check = att_mod.verify(row, ledger=ledger)
        public = {key: row.get(key) for key in
                  ("id", "issuer", "subject", "assertion_type", "scope", "issued_at",
                   "effective_from", "expires_at", "status", "supersedes", "correction_of")}
        return {"found": True, "attestation": public, "verification": check}


def attestations_payload(subject: str | None = None,
                         assertion_type: str | None = None) -> dict:
    with Ledger() as ledger:
        rows = ledger.attestations(subject=subject, assertion_type=assertion_type)
        return {"count": len(rows), "attestations": [
            {key: row.get(key) for key in
             ("id", "issuer", "subject", "assertion_type", "issued_at", "expires_at", "status")}
            for row in rows]}


def assess_payload(domain: str, profile: str, at: str | None = None) -> dict:
    """Assess one commercial action profile. Never authorises a transaction."""
    from estcheck import profiles as profiles_mod
    with Ledger() as ledger:
        return profiles_mod.assess(ledger, domain, profile, at=at or None)


def profiles_payload() -> dict:
    from estcheck import profiles as profiles_mod
    return profiles_mod.catalogue()


def policy_payload(domain: str, policy_document: str, at: str | None = None) -> dict:
    """Evaluate a caller-supplied policy document. Satisfying it is not permission to transact."""
    from estcheck import policy as policy_mod
    document = json.loads(policy_document)
    with Ledger() as ledger:
        return policy_mod.evaluate(ledger, domain, document, at=at or None)


def monitor_events_payload(domain: str | None = None) -> dict:
    """Configured monitors and any recorded events for a domain."""
    with Ledger() as ledger:
        monitors = ledger.monitors()
        if domain:
            wanted = config.normalize_domain(domain)
            monitors = [item for item in monitors if (item.get("domain") or "") == wanted]
        events = []
        for monitor in monitors:
            events.extend(ledger.monitor_events(monitor["id"]))
        return {"schema_version": 1, "domain": domain, "count": len(monitors),
                "monitors": monitors, "events": events,
                "action_authorised": False,
                "note": ("an event records that a monitored surface changed; delivery to an "
                         "external endpoint is reported separately and is not implied")}


def edx_validate_payload(edx_json: str) -> dict:
    """Validate an EDX v0.1, v0.2, or v0.3 bundle JSON string using strict RFC 8259 + RFC 8785 JCS checks."""
    from estcheck.aletheia.edx import validate_edx_bytes
    return validate_edx_bytes(edx_json.encode("utf-8"))


def edx_migrate_payload(
    edx_v01_json: str,
    graph_completeness: str = "partial_snapshot",
    target_version: str = "0.2.0",
) -> dict:
    """Deterministically migrate an EDX bundle JSON string to EDX v0.2.0 or v0.3.0."""
    from estcheck.aletheia.edx import migrate_to_v03, migrate_v01_to_v02
    doc = json.loads(edx_v01_json)
    if target_version == "0.3.0":
        return migrate_to_v03(doc, graph_completeness=graph_completeness)
    return migrate_v01_to_v02(doc, graph_completeness=graph_completeness)


def edx_assess_payload(edx_json: str) -> dict:
    """Assess an EDX bundle using the canonical 7-question AXIOMA independence assessment."""
    from estcheck.aletheia.axioma.assessment import assess_evidence_independence
    from estcheck.aletheia.edx import import_edx_bundle
    doc = json.loads(edx_json)
    graph = import_edx_bundle(doc)
    return assess_evidence_independence(graph, n_bootstrap=0, n_perturb=20)


def ancestry_resolve_payload(origin_ids: list[str]) -> dict:
    """Resolve benchmark or biomedical sub-cohort identifiers to transitive root ancestors."""
    from estcheck.aletheia.theorema.ancestry import resolve_root_ancestors
    return {
        "schema_version": "estcheck.theorema.ancestry-resolve.v1",
        "resolved_root_ancestors": {oid: resolve_root_ancestors(oid) for oid in (origin_ids or [])},
    }


def praxis_assess_payload(edx_json: str) -> dict:
    """Run Project PRAXIS monotone GLS N_opt, Kish drowning gap, nested Manski/EB bounds, and simple baseline S."""
    from estcheck.aletheia.edx import import_edx_bundle
    from estcheck.aletheia.praxis.identifiability import compute_nested_partial_identification_bounds
    from estcheck.aletheia.praxis.models import compute_praxis_effective_evidence

    doc = json.loads(edx_json)
    graph = import_edx_bundle(doc)
    return {
        "schema_version": "estcheck.praxis.mcp-assess.v1",
        "effective_evidence": compute_praxis_effective_evidence(graph),
        "partial_identification_bounds": compute_nested_partial_identification_bounds(graph),
    }


def recommend_next_evidence_payload(edx_json: str, top_k: int = 5) -> dict:
    """Rank unresolved studies and uncertain INFERRED edges by Value of Information (Manski width reduction)."""
    from estcheck.aletheia.edx import import_edx_bundle
    from estcheck.aletheia.praxis.voi import recommend_next_evidence

    doc = json.loads(edx_json)
    graph = import_edx_bundle(doc)
    return recommend_next_evidence(graph, top_k=max(1, min(int(top_k), 25)))


def nn_gls_assess_payload(edx_json: str) -> dict:
    """Run Project ANAGNORISIS 8-paradigm effective-evidence assessment including exact NN-GLS and suppressor diagnostics."""
    from estcheck.aletheia.anagnorisis.math_foundations import compare_effective_evidence_estimators
    from estcheck.aletheia.edx import import_edx_bundle

    doc = json.loads(edx_json)
    graph = import_edx_bundle(doc)
    return {
        "schema_version": "estcheck.anagnorisis.mcp-nn-gls.v1",
        "assessment": compare_effective_evidence_estimators(graph),
    }


def trace_indirect_retraction_payload(edx_json: str) -> dict:
    """Trace direct and indirect (G0->G1->G2/G3) retraction dependency exposure across an EDX bundle."""
    from collections import defaultdict, deque

    doc = json.loads(edx_json)
    retracted_roots: set[str] = set()
    for node in (doc.get("nodes") or []) + (doc.get("evidence_items") or []):
        nid = str(node.get("id") or node.get("evidence_id") or "")
        if nid and (node.get("is_retracted") or str(node.get("generation") or "").startswith("G0_RETRACTED")):
            retracted_roots.add(nid)

    reverse_adj: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for rel in doc.get("relations") or []:
        src = str(rel.get("source_id") or "")
        tgt = str(rel.get("target_id") or "")
        rt = str(rel.get("relation_type") or "")
        if not src or not tgt:
            continue
        if rt == "RETRACTION_DEPENDENCY" and tgt not in retracted_roots:
            retracted_roots.add(tgt)
        if rt in ("RETRACTION_DEPENDENCY", "DERIVATIVE_EVIDENCE", "CIRCULAR_SUPPORT"):
            reverse_adj[tgt].append((src, rt))

    # BFS from retracted roots to compute shortest hop depth (0 = retracted, 1 = direct, >=2 = indirect)
    hops: dict[str, int] = {r: 0 for r in retracted_roots}
    via: dict[str, list[str]] = {r: [r] for r in retracted_roots}
    q: deque[str] = deque(sorted(retracted_roots))
    while q:
        cur = q.popleft()
        for nxt, _rt in reverse_adj.get(cur, ()):
            if nxt not in hops:
                hops[nxt] = hops[cur] + 1
                via[nxt] = via[cur] + [nxt]
                q.append(nxt)

    direct = sorted(nid for nid, h in hops.items() if h == 1)
    indirect = sorted(nid for nid, h in hops.items() if h >= 2)
    return {
        "schema_version": "estcheck.anagnorisis.indirect-retraction-trace.v1",
        "retracted_roots_g0": sorted(retracted_roots),
        "direct_dependents_g1": direct,
        "indirect_dependents_g2_plus": indirect,
        "paths": {nid: via[nid] for nid in sorted(hops) if hops[nid] >= 1},
        "disclaimer": (
            "Identifies structural exposure to retracted sources across multi-hop citation/derivation chains; "
            "does NOT establish that downstream conclusions are false."
        ),
    }


def _server():
    try:
        from mcp.server.fastmcp import FastMCP
        return FastMCP("estcheck")
    except Exception:
        from mcp.server.mcpserver import MCPServer
        return MCPServer("estcheck")


def build_server():
    """Register every operation once, whatever MCP package is installed.

    The tool surface must not depend on which transport library imported first: an
    agent that can verify a commitment on one install and cannot on another would
    be reading two different products.
    """
    server = _server()

    @server.tool()
    def estcheck_counterparty(domain: str) -> str:
        """Check a merchant/counterparty domain: verdict, tenure, churn events, evidence references, uncertainty, provenance."""
        return json.dumps(counterparty_payload(domain), ensure_ascii=False)

    @server.tool()
    def estcheck_history(domain: str, at: str = "", include_excerpt: bool = False,
                         mode: str = "as_observed") -> str:
        """What had been observed for a counterparty by an instant: observations, representations, applicable periods, coverage and what was never observed. mode=as_observed answers what was known by the cutoff; mode=retrospective also admits records acquired later that the source itself dates before it, each labelled acquired_after_cutoff. Retained page text is withheld unless include_excerpt is set."""
        return json.dumps(history_payload(domain, at or None, include_excerpt, mode),
                          ensure_ascii=False)

    @server.tool()
    def estcheck_propositions(domain: str = "", predicate: str = "",
                              as_of: str = "") -> str:
        """Commercial propositions observed for a domain: predicate, object, conditions, exceptions, geography, temporal block, evidentiary status, commercial actions supported."""
        return json.dumps(propositions_payload(domain, predicate, as_of),
                          ensure_ascii=False)

    @server.tool()
    def estcheck_comparison(domain: list[str] | None = None) -> str:
        """Cross-counterparty snapshot of conditions that mean the same thing across providers: whether a refund position is stated and which way, the refund window, automatic renewal, and a documented machine-callable interface (MCP), each with the observation identity behind it. The unknown rate is counted over every observed counterparty, so silence is visible rather than filled in, and a stated denial is reported as an answer rather than an absence. Prices are excluded because their units do not convert. No retained page text is returned."""
        return json.dumps(comparison_payload(domain), ensure_ascii=False)

    @server.tool()
    def estcheck_changes(domain: str, since: str = "") -> str:
        """Commercial change history for a counterparty, separated from cosmetic and failed retrievals. A change with nothing extractable is reported unresolved, not harmless."""
        return json.dumps(changes_payload(domain, since or None), ensure_ascii=False)

    @server.tool()
    def estcheck_evidence_bundle(domain: str, at: str = "", limit: int = 100) -> str:
        """Signed evidence bundle: observations, assertions, provenance, authentication, temporal blocks, changes, attestations, uncertainty."""
        return json.dumps(evidence_bundle_payload(domain, at or None, limit),
                          ensure_ascii=False)

    @server.tool()
    def estcheck_outcomes(subject: str) -> str:
        """Confirmed public commercial outcomes for a subject, with provenance levels and explicit limitations. A self-reported outcome is never presented as provider-confirmed."""
        return json.dumps(outcomes_payload(subject), ensure_ascii=False)

    @server.tool()
    def estcheck_commitments(commitment_id: str = "") -> str:
        """Published commitments to the ledger chain position, or verification of one commitment's independent RFC 3161 timestamp. Establishes that these bytes existed before gen_time, not that any record is accurate."""
        return json.dumps(commitments_payload(commitment_id or None), ensure_ascii=False)

    @server.tool()
    def estcheck_attestation(attestation_id: str) -> str:
        """Verify one attestation: signature, issuer versus signer, scope, expiry, revocation. Domain control is not legal identity."""
        return json.dumps(attestation_payload(attestation_id), ensure_ascii=False)

    @server.tool()
    def estcheck_attestations(subject: str = "", assertion_type: str = "") -> str:
        """List attestations about a subject or of one type, with status and expiry. An empty list is not evidence that none exists."""
        return json.dumps(attestations_payload(subject or None, assertion_type or None),
                          ensure_ascii=False)

    @server.tool()
    def estcheck_profiles() -> str:
        """Commercial action profiles: what each decision context requires, its freshness limits and abstention conditions."""
        return json.dumps(profiles_payload(), ensure_ascii=False)

    @server.tool()
    def estcheck_assess(domain: str, profile: str, at: str = "") -> str:
        """Assess one decision context against the evidence held. action_authorised is always false: a satisfied profile is not permission to transact."""
        return json.dumps(assess_payload(domain, profile, at or None), ensure_ascii=False)

    @server.tool()
    def estcheck_policy(domain: str, policy_document: str, at: str = "") -> str:
        """Evaluate a caller-supplied policy document over recorded evidence, including explicit abstention. Satisfying a policy does not authorise a transaction."""
        return json.dumps(policy_payload(domain, policy_document, at or None),
                          ensure_ascii=False)

    @server.tool()
    def estcheck_product() -> str:
        """The purchasable evidence pack: buyer question, contents, measured coverage and historical depth, verification command that needs no repository access, pricing hypothesis with its validation status, and listing state."""
        return json.dumps(product_payload(), ensure_ascii=False)

    @server.tool()
    def estcheck_monitors(domain: str = "") -> str:
        """Configured monitors and their events. Delivery to an external endpoint is reported separately and is not implied."""
        return json.dumps(monitor_events_payload(domain or None), ensure_ascii=False)

    @server.tool()
    def estcheck_edx_validate(edx_json: str) -> str:
        """Validate an EDX v0.1, v0.2, or v0.3 evidence-dependency bundle JSON (strict RFC 8259, non-conflation, acyclic ancestry, and RFC 8785 JCS SHA-256)."""
        return json.dumps(edx_validate_payload(edx_json), ensure_ascii=False)

    @server.tool()
    def estcheck_edx_migrate(
        edx_v01_json: str,
        graph_completeness: str = "partial_snapshot",
        target_version: str = "0.2.0",
    ) -> str:
        """Deterministically migrate an EDX bundle JSON to EDX v0.2.0 or v0.3.0 with recomputed RFC 8785 JCS SHA-256."""
        return json.dumps(
            edx_migrate_payload(edx_v01_json, graph_completeness=graph_completeness, target_version=target_version),
            ensure_ascii=False,
        )

    @server.tool()
    def estcheck_edx_assess(edx_json: str) -> str:
        """Run the canonical 7-question AXIOMA dependency-adjusted evidence assessment over an EDX bundle. Structural coupling does not equate to misconduct or falsity."""
        return json.dumps(edx_assess_payload(edx_json), ensure_ascii=False)

    @server.tool()
    def estcheck_ancestry_resolve(origin_ids: list[str]) -> str:
        """Transitively resolve AI benchmark or biomedical sub-cohort identifiers onto documented root ancestors."""
        return json.dumps(ancestry_resolve_payload(origin_ids), ensure_ascii=False)

    @server.tool()
    def estcheck_praxis_assess(edx_json: str) -> str:
        """Compute PRAXIS monotone GLS effective evidence N_opt, Kish drowning gap, nested Manski/Empirical-Bayes partial-identification bounds, and zero-parameter distinct-origin count S."""
        return json.dumps(praxis_assess_payload(edx_json), ensure_ascii=False)

    @server.tool()
    def estcheck_recommend_next_evidence(edx_json: str, top_k: int = 5) -> str:
        """Value of Information (VOI) triage: rank unresolved studies and uncertain INFERRED relations by guaranteed Manski bound width reduction and fragility leverage."""
        return json.dumps(recommend_next_evidence_payload(edx_json, top_k=top_k), ensure_ascii=False)

    @server.tool()
    def estcheck_nn_gls_assess(edx_json: str) -> str:
        """Run Project ANAGNORISIS 8-paradigm effective-evidence comparison including exact nonnegative NN-GLS, unclamped GLS suppressor paradox detection, Kish, unique-origin S, random-effects proxy, robust sensitivity set, Manski bounds, and spectral rank."""
        return json.dumps(nn_gls_assess_payload(edx_json), ensure_ascii=False)

    @server.tool()
    def estcheck_trace_indirect_retraction(edx_json: str) -> str:
        """Trace direct (G1) and indirect multi-hop (G2+) structural exposure to retracted primary sources (G0) across an EDX evidence-dependency bundle."""
        return json.dumps(trace_indirect_retraction_payload(edx_json), ensure_ascii=False)

    @server.tool()
    def estcheck_reconstruct_meta_analysis(studies_json: str) -> str:
        """Reconstruct a meta-analysis across FE, DL, REML, HKSJ, and NN-GLS-RE, compute counterfactual removal shifts, and find Minimum Evidence Removal Sets (MERS) at study and cluster levels."""
        from estcheck.aletheia.aletheia_ii.workflows import reconstruct_payload

        return json.dumps(reconstruct_payload(studies_json), ensure_ascii=False)

    @server.tool()
    def estcheck_claim_lineage_classify(
        excerpt: str,
        section: str = "",
        in_table: bool = False,
        in_pooled_model: bool = False,
        counterfactual_conclusion_changed: bool = False,
    ) -> str:
        """Classify a citation or evidence link into the 12-level ALETHEIA II dependence taxonomy (separating background mention from quantitative incorporation and conclusion-changing dependence)."""
        from estcheck.aletheia.aletheia_ii.workflows import claim_lineage_payload

        return json.dumps(
            claim_lineage_payload(
                excerpt,
                section=section,
                in_table=in_table,
                in_pooled_model=in_pooled_model,
                counterfactual_conclusion_changed=counterfactual_conclusion_changed,
            ),
            ensure_ascii=False,
        )

    @server.tool()
    def estcheck_temporal_observatory_diff(
        from_date: str = "2018-12-31",
        to_date: str = "2026-12-25",
    ) -> str:
        """Compare forward-masked cumulative snapshots of the EstCheck Temporal Scientific Observatory between two cutoff dates (2018-12-31 through 2026-12-25)."""
        from estcheck.aletheia.aletheia_ii.workflows import temporal_diff_payload

        return json.dumps(temporal_diff_payload(from_date=from_date, to_date=to_date), ensure_ascii=False)

    @server.tool()
    def estcheck_epistasis_evaluate(operation: str, payload_json: str) -> str:
        """Run unified Project EPISTASIS v0.13.0 workflow contracts: reconstruct_evidence, compare_reconstructions (Z_overlap), evaluate_study_influence (certified MERS), evaluate_dependency_sensitivity, apply_published_correction, trace_correction_propagation, or verify_reproduction_receipt."""
        from estcheck.aletheia.epistasis.workflows import dispatch_operation

        return json.dumps(dispatch_operation(operation, json.loads(payload_json)), ensure_ascii=False)

    @server.tool()
    def estcheck_epistasis_forest_svg(svg_text: str, estimand_scale: str = "log_or") -> str:
        """Reconstruct study effects from a vector SVG forest plot with strict OLS axis calibration (R^2 >= 0.995), explicit printed-vs-geometric provenance, propagated extraction_uncertainty_se, and automatic abstention on ambiguous axes."""
        from estcheck.aletheia.epistasis.forest_plot import reconstruct_forest_svg

        return json.dumps(reconstruct_forest_svg(svg_text, estimand_scale=estimand_scale).to_dict(), ensure_ascii=False)

    @server.tool()
    def estcheck_ananke_assess(studies_json: str, rho: float = 0.5) -> str:
        """Project ANANKE v0.14.0: strict 6-class primary-study table classification, study-identity resolution, 3-level REML, Pustejovsky-Tipton CR2-RVE with Satterthwaite df, sensitivity curve across rho, Z_margin fragility, and multi-granularity certified MERS."""
        from estcheck.aletheia.ananke.workflows import ananke_assess_payload

        raw = json.loads(studies_json)
        studies = raw.get("studies", raw) if isinstance(raw, dict) else raw
        return json.dumps(ananke_assess_payload(studies, rho=rho), ensure_ascii=False)

    @server.tool()
    def estcheck_ananke_resolve_identities(studies_json: str) -> str:
        """Project ANANKE v0.14.0: resolve pairwise study-identity and overlap edges across 6 classes (CONFIRMED_SAME_STUDY, CONFIRMED_OVERLAPPING, PROBABLE_OVERLAP, POSSIBLE_OVERLAP, DISTINCT_STUDIES, INSUFFICIENT_EVIDENCE) using DOI/PMID/NCT/cohort/author-year+N signals."""
        from estcheck.aletheia.ananke.workflows import ananke_resolve_identities_payload

        raw = json.loads(studies_json)
        studies = raw.get("studies", raw) if isinstance(raw, dict) else raw
        return json.dumps(ananke_resolve_identities_payload(studies), ensure_ascii=False)

    return _register_receipt_tool(server)


def main():
    build_server().run()


if __name__ == "__main__":
    main()
