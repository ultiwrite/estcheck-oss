#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""EstCheck §8 AI Evidence-Dependency Layer — Python RAG / Multi-Agent Corroboration Audit.

Demonstrates how a retrieval-augmented generation (RAG) or scientific AI synthesis pipeline
uses EstCheck BEFORE summarizing retrieved papers into a claim:
  1. Ingests retrieved study metadata + stated origins + contextual funding/authorship.
  2. Resolves transitive benchmark/cohort ancestry (e.g., SWE-bench-Lite & SWE-bench-Verified
     -> SWE-bench; UKB-Imaging & IEU-OpenGWAS-UKB -> UK Biobank).
  3. Quarantines contextual ties (shared grants/institutions) so they never collapse genuine
     independent replications.
  4. Computes guaranteed-PSD Gram-factor Kish N_eff (resolved-only) + Manski partial-ID [L, U]
     bounds for opaque/unresolved retrieved documents.
  5. Emits an agent-ready corroboration gate JSON AND exports a verified EDX v0.3.0 bundle.

Zero LLM API key or external server required.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from estcheck.aletheia.axioma.assessment import (
    assess_evidence_independence,
    compute_kish_effective_count,
)
from estcheck.aletheia.axioma.model import (
    DependencyRelation,
    EvidenceIndependenceGraph,
    EvidenceNode,
    FoundationNode,
)
from estcheck.aletheia.edx import export_edx_bundle, validate_edx_bytes
from estcheck.aletheia.theorema.ancestry import resolve_root_ancestors


def audit_rag_retrieved_sources(
    claim: str,
    retrieved_docs: list[dict[str, Any]],
    *,
    as_of_date: str = "2026-12-26",
    out_edx_path: Path | None = None,
) -> dict[str, Any]:
    """Audit apparent vs. structurally independent corroboration across RAG-retrieved docs."""
    g = EvidenceIndependenceGraph(graph_id="rag_corroboration_audit", claim_context=claim)
    seen_foundations: set[str] = set()
    ancestry_edges: list[dict[str, Any]] = []
    withdrawals: list[dict[str, Any]] = []
    seen_anc: set[tuple[str, str]] = set()
    active_withdrawals: list[str] = []

    for doc in retrieved_docs:
        eid = doc["doc_id"]
        g.add_evidence(EvidenceNode(evidence_id=eid, title=doc["title"], pub_year=doc.get("pub_year")))

        # Enforce hindsight-free withdrawal check strictly <= as_of_date
        notice = doc.get("withdrawal_notice")
        if isinstance(notice, dict) and str(notice.get("disclosed_at", "9999-12-31")) <= as_of_date:
            withdrawals.append(
                {
                    "target_id": eid,
                    "notice_type": notice["notice_type"],
                    "disclosed_at": notice["disclosed_at"],
                }
            )
            active_withdrawals.append(eid)

        # Primary empirical origins (with transitive ancestry resolution)
        origins = doc.get("stated_origins") or []
        if not origins:
            ufid = f"unresolved:opaque_provenance:{eid}"
            if ufid not in seen_foundations:
                g.add_foundation(FoundationNode(foundation_id=ufid, foundation_type="dataset", label="Unresolved provenance"))
                seen_foundations.add(ufid)
            g.add_relation(
                DependencyRelation(
                    source_id=eid,
                    target_id=ufid,
                    relation_type="SHARED_DATASET",
                    epistemic_status="UNRESOLVED",
                    dependency_strength=0.5,
                    uncertainty=1.0,
                    provenance="rag_retriever_opaque_abstract",
                    valid_from=doc.get("pub_year"),
                )
            )
        else:
            for orig in origins:
                if orig not in seen_foundations:
                    ftype = "benchmark_suite" if orig.startswith("benchmark:") else "cohort"
                    g.add_foundation(FoundationNode(foundation_id=orig, foundation_type=ftype, label=orig))
                    seen_foundations.add(orig)
                roots = resolve_root_ancestors(orig)
                for root in roots:
                    if root != orig:
                        if root not in seen_foundations:
                            ftype = "benchmark_suite" if root.startswith("benchmark:") else "cohort"
                            g.add_foundation(FoundationNode(foundation_id=root, foundation_type=ftype, label=f"{root} (root)"))
                            seen_foundations.add(root)
                        if (orig, root) not in seen_anc:
                            ancestry_edges.append(
                                {
                                    "edge_id": f"anc:{len(ancestry_edges) + 1:03d}",
                                    "child_foundation_id": orig,
                                    "parent_foundation_id": root,
                                    "derivation_kind": "item_subset",
                                    "overlap_weight": 1.0,
                                }
                            )
                            seen_anc.add((orig, root))
                g.add_relation(
                    DependencyRelation(
                        source_id=eid,
                        target_id=roots[0],
                        relation_type="REUSED_BENCHMARK" if orig.startswith("benchmark:") else "SHARED_COHORT",
                        epistemic_status="OBSERVED",
                        dependency_strength=1.0,
                        uncertainty=0.05,
                        provenance=f"rag_doc_metadata:{orig}",
                        valid_from=doc.get("pub_year"),
                    )
                )

        # Contextual funding ties (quarantined; must NEVER reduce independent corroboration)
        for funder in doc.get("funders") or []:
            if funder not in seen_foundations:
                g.add_foundation(FoundationNode(foundation_id=funder, foundation_type="funder_program", label=funder))
                seen_foundations.add(funder)
            g.add_relation(
                DependencyRelation(
                    source_id=eid,
                    target_id=funder,
                    relation_type="SHARED_FUNDING",
                    epistemic_status="OBSERVED",
                    dependency_strength=1.0,
                    uncertainty=0.0,
                    provenance="rag_doc_funding_metadata",
                    valid_from=doc.get("pub_year"),
                )
            )

    assessment = assess_evidence_independence(g)
    edx_doc = export_edx_bundle(
        g,
        edx_version="0.3.0",
        ancestry_edges=ancestry_edges,
        withdrawals=withdrawals,
    )
    edx_bytes = (json.dumps(edx_doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    val = validate_edx_bytes(edx_bytes)
    assert val["ok"], f"Exported EDX v0.3.0 failed validation: {val['errors']}"

    if out_edx_path is not None:
        out_edx_path.write_bytes(edx_bytes)

    q1 = assessment["q1_apparent_supporting_studies"]
    kish = compute_kish_effective_count(g)
    apparent_n = int(q1["total_studies_N"])
    resolved_neff = float(kish["kish_effective_count_resolved_only"])
    manski_iv = kish["kish_partial_identification_interval"]
    unresolved_n = int(kish["unresolved_studies_count"])
    resolved_n = int(kish["resolved_studies_count"])
    ctx_count = int(assessment["graph_summary"]["relations_by_type"].get("SHARED_FUNDING", 0))

    if active_withdrawals:
        warning = f"CAUTION: {len(active_withdrawals)} retrieved source(s) have active withdrawal notices as of {as_of_date}."
    elif resolved_neff < 0.65 * max(1, resolved_n):
        warning = "CORROBORATION_INFLATION_DETECTED: Multiple retrieved documents collapse onto shared underlying foundations/ancestry."
    else:
        warning = "STRUCTURALLY_DIVERSE_WITH_UNCERTAINTY_BOUNDS"

    return {
        "claim": claim,
        "as_of_date": as_of_date,
        "apparent_retrieved_papers": apparent_n,
        "resolved_papers": resolved_n,
        "unresolved_opaque_papers": unresolved_n,
        "psd_kish_effective_independent_resolved": round(resolved_neff, 4),
        "manski_partial_identification_interval": manski_iv,
        "contextual_ties_quarantined": ctx_count,
        "active_withdrawals": active_withdrawals,
        "agent_corroboration_signal": warning,
        "edx_v03_valid": val["ok"],
        "edx_v03_sha256": val["computed_sha256"],
        "epistemic_caveat": "Structural dependency check only; does not adjudicate claim truth or substitute for statistical ESS.",
    }


def main() -> None:
    sample_retrieved = [
        {
            "doc_id": "rag_paper_1",
            "title": "Autonomous Repo Repair Agent Alpha on SWE-bench-Lite",
            "pub_year": 2024,
            "stated_origins": ["benchmark:swe_bench_lite"],
            "funders": ["funder:nsf_ai_grant"],
        },
        {
            "doc_id": "rag_paper_2",
            "title": "Multi-Agent Patch Verification on SWE-bench-Verified",
            "pub_year": 2025,
            "stated_origins": ["benchmark:swe_bench_verified"],
            "funders": ["funder:nsf_ai_grant"],
        },
        {
            "doc_id": "rag_paper_3",
            "title": "Code Repair Scaling Study on SWE-bench-Multimodal",
            "pub_year": 2025,
            "stated_origins": ["benchmark:swe_bench_multimodal"],
            "funders": [],
        },
        {
            "doc_id": "rag_paper_4",
            "title": "Independent Graduate Science Reasoning Benchmark (GPQA)",
            "pub_year": 2025,
            "stated_origins": ["benchmark:gpqa"],
            "funders": ["funder:nsf_ai_grant"],
        },
        {
            "doc_id": "rag_paper_5",
            "title": "Proprietary Enterprise Benchmark Evaluation (Dataset Redacted)",
            "pub_year": 2026,
            "stated_origins": [],
            "funders": [],
        },
    ]
    out_path = Path("/tmp/estcheck_rag_audit.edx.json")
    report = audit_rag_retrieved_sources(
        "Five retrieved papers report improvements in autonomous coding & reasoning agents",
        sample_retrieved,
        out_edx_path=out_path,
    )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
