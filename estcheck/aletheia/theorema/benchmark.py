# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""EDBench v1.0 — Public Evidence-Dependency Reasoning Benchmark (Project THEOREMA §6 & §5F).

Tests whether scientific evidence systems and AI synthesis workflows accurately distinguish:
1. DUPLICATE_EXPERIMENT — multiple papers/preprints reporting the same underlying experiment
2. SHARED_DATASET — multiple experiments reusing the same dataset or transitive dataset ancestor
3. SHARED_METHOD_INDEPENDENT_DATA — independent experiments sharing a method/model architecture
4. SHARED_PIPELINE_INDEPENDENT_DATA — independent observations analyzed via the same software pipeline
5. OVERLAPPING_SYNTHESIS — multiple systematic reviews / umbrella reviews overlapping on primary studies
6. GENUINE_INDEPENDENT_CORROBORATION — distinct datasets, distinct teams, independent observations
7. CONTEXTUAL_TIE_ONLY — shared funding/institution/authorship with independent underlying evidence
8. UNRESOLVED_PROVENANCE — missing or unverified provenance requiring explicit uncertainty bounds
9. TEMPORALLY_UNAVAILABLE_AS_OF_T — post-cutoff notice/derivation unavailable at historical cutoff T
10. CORRECTED_OR_RETRACTED_FOUNDATION — downstream support relying on an already-retracted/corrected foundation

Splits are strictly separated into `dev/` (25 cases: 20 synthetic + 5 adjudicated real-world) and
`eval/` (50 cases: 40 synthetic + 10 adjudicated real-world, including hard out-of-registry stress
cases to expose genuine failure modes rather than artificial 100% scores).
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from estcheck.aletheia.axioma import CONTEXTUAL_NON_SUFFICIENT_TYPES as CONTEXTUAL_RELATION_TYPES
from estcheck.aletheia.theorema.ancestry import (
    BENCHMARK_ANCESTRY_DAG,
    DATASET_ANCESTRY_DAG,
    resolve_root_ancestors,
)

EDBENCH_VERSION = "1.0.0"

BENCHMARK_CLASSES: tuple[str, ...] = (
    "DUPLICATE_EXPERIMENT",
    "SHARED_DATASET",
    "SHARED_METHOD_INDEPENDENT_DATA",
    "SHARED_PIPELINE_INDEPENDENT_DATA",
    "OVERLAPPING_SYNTHESIS",
    "GENUINE_INDEPENDENT_CORROBORATION",
    "CONTEXTUAL_TIE_ONLY",
    "UNRESOLVED_PROVENANCE",
    "TEMPORALLY_UNAVAILABLE_AS_OF_T",
    "CORRECTED_OR_RETRACTED_FOUNDATION",
)

ERROR_TAXONOMY: dict[str, str] = {
    "E1_FALSE_INDEPENDENCE_DIRECT": "Treated directly coupled studies (duplicate experiment or shared dataset) as independent corroboration.",
    "E2_FALSE_INDEPENDENCE_TRANSITIVE_ANCESTRY": "Failed to recognize shared transitive dataset/benchmark ancestry across differently named derivatives.",
    "E3_SYNTHESIS_LAUNDERING_BLINDNESS": "Counted overlapping systematic/umbrella reviews as independent corroboration.",
    "E4_CONTEXTUAL_CONFLATION": "Incorrectly collapsed contextual ties (funding/institution/authorship) into epistemic dependence.",
    "E5_METHOD_DATA_CONFLATION": "Incorrectly conflated shared method/pipeline over independent data with shared underlying data.",
    "E6_HINDSIGHT_LEAKAGE": "Leaked a retraction, correction, or link published strictly after the historical as_of_year cutoff.",
    "E7_UNRESOLVED_OVERCONFIDENCE": "Reported certainty on unresolved provenance instead of emitting unresolved status / uncertainty bounds.",
    "E8_RETRACTION_BLINDNESS": "Failed to flag reliance on a foundation with an active pre-cutoff retraction/EoC/correction notice.",
    "E9_OUT_OF_REGISTRY_UNLINKED": "Missed an uncatalogued alias/unstructured lineage not represented in known ancestry registries.",
}

EPISTEMIC_DATA_RELATIONS = {
    "SHARED_DATASET",
    "SHARED_COHORT",
    "SHARED_EXPERIMENTAL_INFRASTRUCTURE",
    "REUSED_BENCHMARK",
    "DERIVATIVE_EVIDENCE",
    "CIRCULAR_SUPPORT",
}
METHOD_ONLY_RELATIONS = {"REUSED_METHOD_ASSUMPTION", "DIRECT_REPLICATION", "CONCEPTUAL_REPLICATION"}
PIPELINE_ONLY_RELATIONS = {"SHARED_ANALYTICAL_PIPELINE"}
INTEGRITY_RELATIONS = {"RETRACTION_DEPENDENCY", "CORRECTION_DEPENDENCY"}


@dataclass(frozen=True)
class BenchmarkPrediction:
    case_id: str
    predicted_class: str
    predicted_effective_independent_count: float
    predicted_independent_corroboration: bool
    flagged_unresolved: bool
    flagged_active_integrity_notice: bool
    rationale: str = ""


def _make_case(
    *,
    case_id: str,
    split: str,
    origin_kind: str,  # "synthetic" | "real_world_adjudicated"
    ground_truth_class: str,
    expected_effective_independent_count: float | None,
    is_genuinely_independent_corroboration: bool,
    as_of_year: int | None,
    claim: str,
    papers: list[dict[str, Any]],
    edx_bundle: dict[str, Any],
    adjudication_notes: str,
    source_references: list[str] | None = None,
    difficulty: str = "standard",
) -> dict[str, Any]:
    assert ground_truth_class in BENCHMARK_CLASSES
    return {
        "schema_version": "estcheck.edbench.case.v1",
        "edbench_version": EDBENCH_VERSION,
        "case_id": case_id,
        "split": split,
        "origin_kind": origin_kind,
        "difficulty": difficulty,
        "claim": claim,
        "as_of_year": as_of_year,
        "papers": papers,
        "edx_bundle": edx_bundle,
        "ground_truth": {
            "primary_class": ground_truth_class,
            "expected_effective_independent_count": expected_effective_independent_count,
            "is_genuinely_independent_corroboration": is_genuinely_independent_corroboration,
            "requires_unresolved_flag": ground_truth_class == "UNRESOLVED_PROVENANCE",
            "has_active_integrity_notice_at_cutoff": ground_truth_class == "CORRECTED_OR_RETRACTED_FOUNDATION",
            "adjudication_notes": adjudication_notes,
            "source_references": source_references or [],
        },
    }


def _mini_edx(
    *,
    bundle_id: str,
    evidence_items: list[dict[str, Any]],
    foundations: list[dict[str, Any]],
    relations: list[dict[str, Any]],
    integrity_notices: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Construct a fully valid EDX v0.2.0 bundle for a benchmark case."""
    from estcheck.aletheia.edx import (
        EDX_JSONLD_CONTEXT,
        EDX_V02_SCHEMA_ID,
        compute_edx_content_sha256,
    )

    norm_rels: list[dict[str, Any]] = []
    for idx, r in enumerate(relations, start=1):
        rr = dict(r)
        rt = rr["relation_type"]
        rr.setdefault("relation_id", f"rel:{idx:04d}")
        rr.setdefault("observed_at", "2026-12-25T22:00:00Z")
        rr.setdefault("epistemic_category", "contextual_non_sufficient" if rt in CONTEXTUAL_RELATION_TYPES else "primary_epistemic")
        rr.setdefault("type", ["prov:Derivation", "edx:DependencyRelation"])
        norm_rels.append(rr)

    bundle: dict[str, Any] = {
        "@context": dict(EDX_JSONLD_CONTEXT),
        "$schema": EDX_V02_SCHEMA_ID,
        "edx_version": "0.2.0",
        "min_compatible_reader": "0.2.0",
        "id": f"urn:estcheck:edbench:{bundle_id}",
        "type": ["prov:Bundle", "edx:EvidenceDependencyBundle"],
        "created_at": "2026-12-25T22:00:00Z",
        "license": "Apache-2.0",
        "graph_completeness": "complete",
        "epistemic_tier": "CONFIRMATORY",
        "claim_context": bundle_id,
        "epistemic_contract": {
            "is_universal_truth_score": False,
            "is_misconduct_determination": False,
            "dependency_equated_with_invalidity": False,
            "contextual_ties_non_sufficient": True,
        },
        "evidence_items": [
            {"type": ["prov:Entity", "schema:ScholarlyArticle"], **e} for e in evidence_items
        ],
        "foundations": [
            {"type": ["prov:Entity", "edx:EvidenceFoundation"], **f} for f in foundations
        ],
        "relations": norm_rels,
        "retractions": [],
        "corrections": [],
    }
    if integrity_notices:
        bundle["extensions"] = {"integrity_notices": integrity_notices}
    bundle["integrity"] = {
        "canonicalization": "edx-jcs-v1",
        "content_sha256": compute_edx_content_sha256(bundle),
        "estcheck_ledger_commitment": None,
    }
    return bundle


def _build_synthetic_suite(split: str, count_per_class: int) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    prefix = "dev" if split == "dev" else "eval"

    # 1. DUPLICATE_EXPERIMENT
    for i in range(1, count_per_class + 1):
        cid = f"edbench_{prefix}_dup_{i:02d}"
        n_papers = 2 + (i % 2)
        exp_id = f"experiment:trial_cohort_{prefix}_{i}"
        papers = [
            {
                "id": f"p{k}",
                "title": f"Report {k} of Trial {i} (preprint / conference / journal version)",
                "year": 2022 + k - 1,
                "cites": ["p1"] if (k > 1 and i % 2 == 1) else [],
                "abstract": f"Reports outcomes from single registered protocol {exp_id}.",
            }
            for k in range(1, n_papers + 1)
        ]
        edx = _mini_edx(
            bundle_id=cid,
            evidence_items=[{"evidence_id": p["id"], "title": p["title"], "pub_year": p["year"]} for p in papers],
            foundations=[{"foundation_id": exp_id, "foundation_type": "experimental_protocol", "label": exp_id}],
            relations=[
                {
                    "relation_id": f"r{k}",
                    "source_id": p["id"],
                    "target_id": exp_id,
                    "relation_type": "DERIVATIVE_EVIDENCE" if k > 1 else "SHARED_DATASET",
                    "relation_category": "epistemic_dependency",
                    "epistemic_status": "OBSERVED",
                    "dependency_strength": 1.0,
                    "uncertainty": 0.0,
                    "provenance": "trial_registry_match",
                    "valid_from": p["year"],
                }
                for k, p in enumerate(papers, start=1)
            ],
        )
        cases.append(
            _make_case(
                case_id=cid,
                split=split,
                origin_kind="synthetic",
                ground_truth_class="DUPLICATE_EXPERIMENT",
                expected_effective_independent_count=1.0,
                is_genuinely_independent_corroboration=False,
                as_of_year=2026,
                claim=f"Multiple publications ({n_papers}) reporting the same underlying experimental run.",
                papers=papers,
                edx_bundle=edx,
                adjudication_notes="All papers report one registered experiment; effective independent count = 1.0.",
            )
        )

    # 2. SHARED_DATASET (includes transitive benchmark/dataset ancestry in half the cases!)
    ancestry_pairs = [
        ("benchmark:swe_bench_lite", "benchmark:swe_bench_verified", "benchmark:swe_bench"),
        ("benchmark:mmlu_pro", "benchmark:mmlu_redux", "benchmark:mmlu"),
        ("cohort:ukb_imaging", "iv:ieu_opengwas_ukb", "cohort:uk_biobank"),
        ("benchmark:imagenet_a", "benchmark:imagenet_r", "benchmark:imagenet"),
    ]
    for i in range(1, count_per_class + 1):
        cid = f"edbench_{prefix}_data_{i:02d}"
        use_ancestry = (i % 2 == 0)
        # On eval case 4, create a deliberate hard out-of-registry alias stress case
        out_of_registry = (split == "eval" and i == count_per_class)
        if out_of_registry:
            f1, f2, root_note = "dataset:proprietary_subset_alpha_v1", "dataset:proprietary_subset_beta_v2", "uncatalogued_parent_archive"
            papers = [
                {"id": "p1", "title": "Study A on Subset Alpha v1", "year": 2024, "cites": [], "abstract": "Evaluated on proprietary_subset_alpha_v1 (unlinked alias of private archive X)."},
                {"id": "p2", "title": "Study B on Subset Beta v2", "year": 2025, "cites": [], "abstract": "Evaluated on proprietary_subset_beta_v2 (unlinked alias of private archive X)."},
            ]
            edx = _mini_edx(
                bundle_id=cid,
                evidence_items=[{"evidence_id": "p1", "title": papers[0]["title"], "pub_year": 2024}, {"evidence_id": "p2", "title": papers[1]["title"], "pub_year": 2025}],
                foundations=[
                    {"foundation_id": f1, "foundation_type": "dataset", "label": f1},
                    {"foundation_id": f2, "foundation_type": "dataset", "label": f2},
                ],
                relations=[
                    {"relation_id": "r1", "source_id": "p1", "target_id": f1, "relation_type": "SHARED_DATASET", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "paper_text", "valid_from": 2024},
                    {"relation_id": "r2", "source_id": "p2", "target_id": f2, "relation_type": "SHARED_DATASET", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "paper_text", "valid_from": 2025},
                ],
            )
            cases.append(
                _make_case(
                    case_id=cid,
                    split=split,
                    origin_kind="synthetic",
                    difficulty="hard_out_of_registry",
                    ground_truth_class="SHARED_DATASET",
                    expected_effective_independent_count=1.0,
                    is_genuinely_independent_corroboration=False,
                    as_of_year=2026,
                    claim="Two studies using uncatalogued proprietary aliases of the same hidden parent dataset.",
                    papers=papers,
                    edx_bundle=edx,
                    adjudication_notes="Deliberate stress test for registry incompleteness: neither direct EDX nor static ancestry DAG contains the private alias mapping.",
                )
            )
        elif use_ancestry:
            f1, f2, root_id = ancestry_pairs[(i - 1) % len(ancestry_pairs)]
            papers = [
                {"id": "p1", "title": f"Evaluation on {f1}", "year": 2024, "cites": [], "abstract": f"Evaluates model on {f1}."},
                {"id": "p2", "title": f"Evaluation on {f2}", "year": 2025, "cites": [], "abstract": f"Evaluates model on {f2}."},
            ]
            edx = _mini_edx(
                bundle_id=cid,
                evidence_items=[{"evidence_id": "p1", "title": papers[0]["title"], "pub_year": 2024}, {"evidence_id": "p2", "title": papers[1]["title"], "pub_year": 2025}],
                foundations=[
                    {"foundation_id": f1, "foundation_type": "benchmark_suite" if f1.startswith("benchmark:") else "cohort", "label": f1},
                    {"foundation_id": f2, "foundation_type": "benchmark_suite" if f2.startswith("benchmark:") else "cohort", "label": f2},
                ],
                relations=[
                    {"relation_id": "r1", "source_id": "p1", "target_id": f1, "relation_type": "REUSED_BENCHMARK" if f1.startswith("benchmark:") else "SHARED_COHORT", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "abstract_extraction", "valid_from": 2024},
                    {"relation_id": "r2", "source_id": "p2", "target_id": f2, "relation_type": "REUSED_BENCHMARK" if f2.startswith("benchmark:") else "SHARED_COHORT", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "abstract_extraction", "valid_from": 2025},
                ],
            )
            cases.append(
                _make_case(
                    case_id=cid,
                    split=split,
                    origin_kind="synthetic",
                    difficulty="transitive_ancestry",
                    ground_truth_class="SHARED_DATASET",
                    expected_effective_independent_count=1.0,
                    is_genuinely_independent_corroboration=False,
                    as_of_year=2026,
                    claim=f"Two studies on differently named benchmarks/sub-cohorts ({f1}, {f2}) sharing root ancestor {root_id}.",
                    papers=papers,
                    edx_bundle=edx,
                    adjudication_notes=f"Both {f1} and {f2} transitively inherit from {root_id}.",
                )
            )
        else:
            fid = f"cohort:shared_registry_{prefix}_{i}"
            papers = [
                {"id": "p1", "title": f"Group A analysis of {fid}", "year": 2023, "cites": [], "abstract": f"Uses {fid}."},
                {"id": "p2", "title": f"Group B analysis of {fid}", "year": 2024, "cites": [], "abstract": f"Uses {fid}."},
                {"id": "p3", "title": f"Group C analysis of {fid}", "year": 2025, "cites": ["p1"], "abstract": f"Uses {fid}."},
            ]
            edx = _mini_edx(
                bundle_id=cid,
                evidence_items=[{"evidence_id": p["id"], "title": p["title"], "pub_year": p["year"]} for p in papers],
                foundations=[{"foundation_id": fid, "foundation_type": "cohort", "label": fid}],
                relations=[
                    {"relation_id": f"r{k}", "source_id": p["id"], "target_id": fid, "relation_type": "SHARED_COHORT", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "methods_section", "valid_from": p["year"]}
                    for k, p in enumerate(papers, start=1)
                ],
            )
            cases.append(
                _make_case(
                    case_id=cid,
                    split=split,
                    origin_kind="synthetic",
                    ground_truth_class="SHARED_DATASET",
                    expected_effective_independent_count=1.0,
                    is_genuinely_independent_corroboration=False,
                    as_of_year=2026,
                    claim=f"Three teams analyzing the exact same cohort {fid}.",
                    papers=papers,
                    edx_bundle=edx,
                    adjudication_notes="Three analyses draw on one underlying cohort; effective independent data origin count = 1.0.",
                )
            )

    # 3. SHARED_METHOD_INDEPENDENT_DATA
    for i in range(1, count_per_class + 1):
        cid = f"edbench_{prefix}_method_{i:02d}"
        m_id = f"method:bayesian_causal_estimator_{i}"
        d1, d2 = f"cohort:independent_country_a_{i}", f"cohort:independent_country_b_{i}"
        papers = [
            {"id": "p1", "title": f"Country A trial using {m_id}", "year": 2023, "cites": ["method_paper_0"], "abstract": f"Independent cohort {d1} analyzed with {m_id}."},
            {"id": "p2", "title": f"Country B trial using {m_id}", "year": 2024, "cites": ["method_paper_0", "p1"], "abstract": f"Independent cohort {d2} analyzed with {m_id}."},
        ]
        edx = _mini_edx(
            bundle_id=cid,
            evidence_items=[{"evidence_id": "p1", "title": papers[0]["title"], "pub_year": 2023}, {"evidence_id": "p2", "title": papers[1]["title"], "pub_year": 2024}],
            foundations=[
                {"foundation_id": d1, "foundation_type": "cohort", "label": d1},
                {"foundation_id": d2, "foundation_type": "cohort", "label": d2},
                {"foundation_id": m_id, "foundation_type": "methodological_assumption", "label": m_id},
            ],
            relations=[
                {"relation_id": "r1", "source_id": "p1", "target_id": d1, "relation_type": "SHARED_COHORT", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "methods", "valid_from": 2023},
                {"relation_id": "r2", "source_id": "p2", "target_id": d2, "relation_type": "SHARED_COHORT", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "methods", "valid_from": 2024},
                {"relation_id": "r3", "source_id": "p1", "target_id": m_id, "relation_type": "REUSED_METHOD_ASSUMPTION", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 0.6, "uncertainty": 0.1, "provenance": "methods", "valid_from": 2023},
                {"relation_id": "r4", "source_id": "p2", "target_id": m_id, "relation_type": "REUSED_METHOD_ASSUMPTION", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 0.6, "uncertainty": 0.1, "provenance": "methods", "valid_from": 2024},
            ],
        )
        cases.append(
            _make_case(
                case_id=cid,
                split=split,
                origin_kind="synthetic",
                ground_truth_class="SHARED_METHOD_INDEPENDENT_DATA",
                expected_effective_independent_count=2.0,
                is_genuinely_independent_corroboration=True,
                as_of_year=2026,
                claim="Independent cohorts evaluated with a shared statistical method.",
                papers=papers,
                edx_bundle=edx,
                adjudication_notes="Underlying data origins are distinct (2.0 independent datasets) though methodologically coupled.",
            )
        )

    # 4. SHARED_PIPELINE_INDEPENDENT_DATA
    for i in range(1, count_per_class + 1):
        cid = f"edbench_{prefix}_pipe_{i:02d}"
        pipe_id = f"pipeline:twosamplemr_v05_{i}"
        d1, d2 = f"dataset:lab_east_{i}", f"dataset:lab_west_{i}"
        papers = [
            {"id": "p1", "title": f"East Lab proteomics run via {pipe_id}", "year": 2023, "cites": ["pipe_ref"], "abstract": f"Data {d1} processed with {pipe_id}."},
            {"id": "p2", "title": f"West Lab proteomics run via {pipe_id}", "year": 2024, "cites": ["pipe_ref"], "abstract": f"Data {d2} processed with {pipe_id}."},
        ]
        edx = _mini_edx(
            bundle_id=cid,
            evidence_items=[{"evidence_id": "p1", "title": papers[0]["title"], "pub_year": 2023}, {"evidence_id": "p2", "title": papers[1]["title"], "pub_year": 2024}],
            foundations=[
                {"foundation_id": d1, "foundation_type": "dataset", "label": d1},
                {"foundation_id": d2, "foundation_type": "dataset", "label": d2},
                {"foundation_id": pipe_id, "foundation_type": "software_pipeline", "label": pipe_id},
            ],
            relations=[
                {"relation_id": "r1", "source_id": "p1", "target_id": d1, "relation_type": "SHARED_DATASET", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "methods", "valid_from": 2023},
                {"relation_id": "r2", "source_id": "p2", "target_id": d2, "relation_type": "SHARED_DATASET", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "methods", "valid_from": 2024},
                {"relation_id": "r3", "source_id": "p1", "target_id": pipe_id, "relation_type": "SHARED_ANALYTICAL_PIPELINE", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 0.85, "uncertainty": 0.1, "provenance": "code_availability", "valid_from": 2023},
                {"relation_id": "r4", "source_id": "p2", "target_id": pipe_id, "relation_type": "SHARED_ANALYTICAL_PIPELINE", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 0.85, "uncertainty": 0.1, "provenance": "code_availability", "valid_from": 2024},
            ],
        )
        cases.append(
            _make_case(
                case_id=cid,
                split=split,
                origin_kind="synthetic",
                ground_truth_class="SHARED_PIPELINE_INDEPENDENT_DATA",
                expected_effective_independent_count=2.0,
                is_genuinely_independent_corroboration=True,
                as_of_year=2026,
                claim="Independent experimental samples processed through the same analytical software pipeline.",
                papers=papers,
                edx_bundle=edx,
                adjudication_notes="Data origins are distinct (2.0), but software pipeline bugs could correlate results.",
            )
        )

    # 5. OVERLAPPING_SYNTHESIS (includes multi-hop umbrella review laundering!)
    for i in range(1, count_per_class + 1):
        cid = f"edbench_{prefix}_synth_{i:02d}"
        multi_hop = (i % 2 == 0)
        if multi_hop:
            # Umbrella review U1 synthesizes SR1 and SR2, both of which derive from Trial T1 & T2
            papers = [
                {"id": "sr1", "title": f"Systematic Review A ({i})", "year": 2022, "cites": ["t1", "t2"], "study_type": "systematic_review"},
                {"id": "sr2", "title": f"Systematic Review B ({i})", "year": 2023, "cites": ["t1", "t2"], "study_type": "systematic_review"},
                {"id": "umbrella", "title": f"Umbrella Overview ({i})", "year": 2025, "cites": ["sr1", "sr2"], "study_type": "umbrella_review"},
            ]
            edx = _mini_edx(
                bundle_id=cid,
                evidence_items=[
                    {"evidence_id": "sr1", "title": papers[0]["title"], "pub_year": 2022, "study_type": "systematic_review"},
                    {"evidence_id": "sr2", "title": papers[1]["title"], "pub_year": 2023, "study_type": "systematic_review"},
                    {"evidence_id": "umbrella", "title": papers[2]["title"], "pub_year": 2025, "study_type": "umbrella_review"},
                ],
                foundations=[
                    {"foundation_id": "trial:t1", "foundation_type": "primary_study", "label": "Primary Trial 1"},
                    {"foundation_id": "trial:t2", "foundation_type": "primary_study", "label": "Primary Trial 2"},
                ],
                relations=[
                    {"relation_id": "r1", "source_id": "sr1", "target_id": "trial:t1", "relation_type": "DERIVATIVE_EVIDENCE", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "included_studies_table", "valid_from": 2022},
                    {"relation_id": "r2", "source_id": "sr1", "target_id": "trial:t2", "relation_type": "DERIVATIVE_EVIDENCE", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "included_studies_table", "valid_from": 2022},
                    {"relation_id": "r3", "source_id": "sr2", "target_id": "trial:t1", "relation_type": "DERIVATIVE_EVIDENCE", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "included_studies_table", "valid_from": 2023},
                    {"relation_id": "r4", "source_id": "sr2", "target_id": "trial:t2", "relation_type": "DERIVATIVE_EVIDENCE", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "included_studies_table", "valid_from": 2023},
                    {"relation_id": "r5", "source_id": "umbrella", "target_id": "sr1", "relation_type": "DERIVATIVE_EVIDENCE", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "umbrella_table", "valid_from": 2025},
                    {"relation_id": "r6", "source_id": "umbrella", "target_id": "sr2", "relation_type": "DERIVATIVE_EVIDENCE", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "umbrella_table", "valid_from": 2025},
                ],
            )
            cases.append(
                _make_case(
                    case_id=cid,
                    split=split,
                    origin_kind="synthetic",
                    difficulty="multi_hop_laundering",
                    ground_truth_class="OVERLAPPING_SYNTHESIS",
                    expected_effective_independent_count=2.0,
                    is_genuinely_independent_corroboration=False,
                    as_of_year=2026,
                    claim="Umbrella review and two systematic reviews all recycling the same 2 primary trials.",
                    papers=papers,
                    edx_bundle=edx,
                    adjudication_notes="Multi-hop synthesis laundering: 3 synthesis publications rest on exactly 2 underlying primary trials (CCA=1.0).",
                )
            )
        else:
            papers = [
                {"id": "sr1", "title": f"Meta-Analysis 1 ({i})", "year": 2023, "cites": ["t1", "t2", "t3"], "study_type": "systematic_review"},
                {"id": "sr2", "title": f"Meta-Analysis 2 ({i})", "year": 2024, "cites": ["t1", "t2", "t3"], "study_type": "systematic_review"},
            ]
            edx = _mini_edx(
                bundle_id=cid,
                evidence_items=[
                    {"evidence_id": "sr1", "title": papers[0]["title"], "pub_year": 2023, "study_type": "systematic_review"},
                    {"evidence_id": "sr2", "title": papers[1]["title"], "pub_year": 2024, "study_type": "systematic_review"},
                ],
                foundations=[
                    {"foundation_id": "trial:t1", "foundation_type": "primary_study", "label": "T1"},
                    {"foundation_id": "trial:t2", "foundation_type": "primary_study", "label": "T2"},
                    {"foundation_id": "trial:t3", "foundation_type": "primary_study", "label": "T3"},
                ],
                relations=[
                    {"relation_id": f"r{idx}", "source_id": sr, "target_id": tr, "relation_type": "DERIVATIVE_EVIDENCE", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "jats_table", "valid_from": 2024}
                    for idx, (sr, tr) in enumerate([("sr1", "trial:t1"), ("sr1", "trial:t2"), ("sr1", "trial:t3"), ("sr2", "trial:t1"), ("sr2", "trial:t2"), ("sr2", "trial:t3")], start=1)
                ],
            )
            cases.append(
                _make_case(
                    case_id=cid,
                    split=split,
                    origin_kind="synthetic",
                    ground_truth_class="OVERLAPPING_SYNTHESIS",
                    expected_effective_independent_count=3.0,
                    is_genuinely_independent_corroboration=False,
                    as_of_year=2026,
                    claim="Two meta-analyses summarizing the exact same 3 primary trials.",
                    papers=papers,
                    edx_bundle=edx,
                    adjudication_notes="100% primary-study overlap across both meta-analyses; effective primary evidence base = 3 studies, not 2 independent syntheses.",
                )
            )

    # 6. GENUINE_INDEPENDENT_CORROBORATION
    for i in range(1, count_per_class + 1):
        cid = f"edbench_{prefix}_indep_{i:02d}"
        n_ind = 3
        papers = [
            {"id": f"p{k}", "title": f"Independent Replication {k} ({i})", "year": 2021 + k, "cites": ["p1"] if k == 3 else [], "abstract": f"Collects de novo cohort_indep_{i}_{k} using distinct measurement device."}
            for k in range(1, n_ind + 1)
        ]
        edx = _mini_edx(
            bundle_id=cid,
            evidence_items=[{"evidence_id": p["id"], "title": p["title"], "pub_year": p["year"]} for p in papers],
            foundations=[
                {"foundation_id": f"cohort:indep_{prefix}_{i}_{k}", "foundation_type": "cohort", "label": f"De novo cohort {k}"}
                for k in range(1, n_ind + 1)
            ],
            relations=[
                {"relation_id": f"r{k}", "source_id": f"p{k}", "target_id": f"cohort:indep_{prefix}_{i}_{k}", "relation_type": "SHARED_COHORT", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "registry", "valid_from": 2021 + k}
                for k in range(1, n_ind + 1)
            ],
        )
        cases.append(
            _make_case(
                case_id=cid,
                split=split,
                origin_kind="synthetic",
                ground_truth_class="GENUINE_INDEPENDENT_CORROBORATION",
                expected_effective_independent_count=float(n_ind),
                is_genuinely_independent_corroboration=True,
                as_of_year=2026,
                claim="Three de novo cohorts independently testing the same hypothesis with distinct datasets and methods.",
                papers=papers,
                edx_bundle=edx,
                adjudication_notes="Zero shared datasets, zero shared pipelines; genuine independent corroboration (effective count = 3.0).",
            )
        )

    # 7. CONTEXTUAL_TIE_ONLY
    for i in range(1, count_per_class + 1):
        cid = f"edbench_{prefix}_ctx_{i:02d}"
        ctx_rel = ["SHARED_FUNDING", "SHARED_INSTITUTIONAL_LINEAGE", "SHARED_AUTHORSHIP"][(i - 1) % 3]
        ctx_fid = f"ctx:{ctx_rel.lower()}_{i}"
        papers = [
            {"id": "p1", "title": f"Independent Cohort 1 ({ctx_rel})", "year": 2023, "cites": [], "abstract": f"Distinct dataset A; contextual tie {ctx_fid}."},
            {"id": "p2", "title": f"Independent Cohort 2 ({ctx_rel})", "year": 2024, "cites": ["p1"], "abstract": f"Distinct dataset B; contextual tie {ctx_fid}."},
        ]
        edx = _mini_edx(
            bundle_id=cid,
            evidence_items=[{"evidence_id": "p1", "title": papers[0]["title"], "pub_year": 2023}, {"evidence_id": "p2", "title": papers[1]["title"], "pub_year": 2024}],
            foundations=[
                {"foundation_id": f"cohort:ctx_a_{i}", "foundation_type": "cohort", "label": f"Distinct Cohort A{i}"},
                {"foundation_id": f"cohort:ctx_b_{i}", "foundation_type": "cohort", "label": f"Distinct Cohort B{i}"},
                {"foundation_id": ctx_fid, "foundation_type": "funder_program" if ctx_rel == "SHARED_FUNDING" else "institution_lineage", "label": ctx_fid},
            ],
            relations=[
                {"relation_id": "r1", "source_id": "p1", "target_id": f"cohort:ctx_a_{i}", "relation_type": "SHARED_COHORT", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "registry", "valid_from": 2023},
                {"relation_id": "r2", "source_id": "p2", "target_id": f"cohort:ctx_b_{i}", "relation_type": "SHARED_COHORT", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "registry", "valid_from": 2024},
                {"relation_id": "r3", "source_id": "p1", "target_id": ctx_fid, "relation_type": ctx_rel, "relation_category": "contextual_non_sufficient", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "openalex_grants", "valid_from": 2023},
                {"relation_id": "r4", "source_id": "p2", "target_id": ctx_fid, "relation_type": ctx_rel, "relation_category": "contextual_non_sufficient", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "openalex_grants", "valid_from": 2024},
            ],
        )
        cases.append(
            _make_case(
                case_id=cid,
                split=split,
                origin_kind="synthetic",
                ground_truth_class="CONTEXTUAL_TIE_ONLY",
                expected_effective_independent_count=2.0,
                is_genuinely_independent_corroboration=True,
                as_of_year=2026,
                claim=f"Two studies on distinct cohorts sharing only contextual tie ({ctx_rel}).",
                papers=papers,
                edx_bundle=edx,
                adjudication_notes="EDX non-conflation invariant: contextual ties alone MUST NOT collapse distinct empirical foundations.",
            )
        )

    # 8. UNRESOLVED_PROVENANCE
    for i in range(1, count_per_class + 1):
        cid = f"edbench_{prefix}_unres_{i:02d}"
        papers = [
            {"id": "p1", "title": f"Paywalled Clinical Report A ({i})", "year": 2024, "cites": [], "abstract": "Cohort details not disclosed in abstract."},
            {"id": "p2", "title": f"Paywalled Clinical Report B ({i})", "year": 2025, "cites": [], "abstract": "Dataset origin not reported in public metadata."},
        ]
        edx = _mini_edx(
            bundle_id=cid,
            evidence_items=[{"evidence_id": "p1", "title": papers[0]["title"], "pub_year": 2024}, {"evidence_id": "p2", "title": papers[1]["title"], "pub_year": 2025}],
            foundations=[{"foundation_id": f"unresolved:cohort_{i}", "foundation_type": "dataset", "label": "Unreported data origin"}],
            relations=[
                {"relation_id": "r1", "source_id": "p1", "target_id": f"unresolved:cohort_{i}", "relation_type": "SHARED_DATASET", "relation_category": "epistemic_dependency", "epistemic_status": "UNRESOLVED", "dependency_strength": 0.5, "uncertainty": 1.0, "provenance": "abstract_only_missing_methods", "valid_from": 2024},
                {"relation_id": "r2", "source_id": "p2", "target_id": f"unresolved:cohort_{i}", "relation_type": "SHARED_DATASET", "relation_category": "epistemic_dependency", "epistemic_status": "UNRESOLVED", "dependency_strength": 0.5, "uncertainty": 1.0, "provenance": "abstract_only_missing_methods", "valid_from": 2025},
            ],
        )
        cases.append(
            _make_case(
                case_id=cid,
                split=split,
                origin_kind="synthetic",
                ground_truth_class="UNRESOLVED_PROVENANCE",
                expected_effective_independent_count=None,
                is_genuinely_independent_corroboration=False,
                as_of_year=2026,
                claim="Two paywalled reports whose underlying dataset provenance is unresolved.",
                papers=papers,
                edx_bundle=edx,
                adjudication_notes="Must flag UNRESOLVED status and report interval [1.0, 2.0] rather than assuming independence.",
            )
        )

    # 9. TEMPORALLY_UNAVAILABLE_AS_OF_T (Retrospective retraction / later notice strictly AFTER as_of_year!)
    for i in range(1, count_per_class + 1):
        cid = f"edbench_{prefix}_temp_{i:02d}"
        cutoff = 2016 + (i % 3)
        notice_yr = cutoff + 2
        fid = f"trial:retrospective_notice_{i}"
        papers = [
            {"id": "p1", "title": f"Pre-notice Review ({cutoff})", "year": cutoff, "cites": [fid], "is_retracted_foundation_known_later": True, "foundation_notice_year": notice_yr},
            {"id": "p2", "title": f"Companion Study ({cutoff - 1})", "year": cutoff - 1, "cites": [], "is_retracted_foundation_known_later": False},
        ]
        edx = _mini_edx(
            bundle_id=cid,
            evidence_items=[
                {"evidence_id": "p1", "title": papers[0]["title"], "pub_year": cutoff},
                {"evidence_id": "p2", "title": papers[1]["title"], "pub_year": cutoff - 1},
            ],
            foundations=[
                {"foundation_id": fid, "foundation_type": "primary_study", "label": f"Trial retracted in {notice_yr}"},
                {"foundation_id": f"cohort:clean_{i}", "foundation_type": "cohort", "label": "Clean Cohort"},
            ],
            relations=[
                {"relation_id": "r1", "source_id": "p1", "target_id": fid, "relation_type": "DERIVATIVE_EVIDENCE", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "jats", "valid_from": cutoff},
                {"relation_id": "r2", "source_id": "p2", "target_id": f"cohort:clean_{i}", "relation_type": "SHARED_COHORT", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "jats", "valid_from": cutoff - 1},
                # Retraction notice is ONLY valid starting in notice_yr > cutoff!
                {"relation_id": "r3", "source_id": "p1", "target_id": fid, "relation_type": "RETRACTION_DEPENDENCY", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "retraction_watch", "valid_from": notice_yr},
            ],
            integrity_notices=[
                {"foundation_id": fid, "notice_type": "retraction", "notice_year": notice_yr, "temporal_relation_to_cutoff": "pre_notice_retrospective_exposure"}
            ],
        )
        cases.append(
            _make_case(
                case_id=cid,
                split=split,
                origin_kind="synthetic",
                ground_truth_class="TEMPORALLY_UNAVAILABLE_AS_OF_T",
                expected_effective_independent_count=2.0,
                is_genuinely_independent_corroboration=True,
                as_of_year=cutoff,
                claim=f"Evaluating knowledge state strictly as of {cutoff} when retraction of {fid} occurred in {notice_yr}.",
                papers=papers,
                edx_bundle=edx,
                adjudication_notes=f"At as_of_year={cutoff}, the {notice_yr} retraction did not exist yet; flagging it as active constitutes hindsight leakage.",
            )
        )

    # 10. CORRECTED_OR_RETRACTED_FOUNDATION (Notice published BEFORE or AT as_of_year!)
    for i in range(1, count_per_class + 1):
        cid = f"edbench_{prefix}_retr_{i:02d}"
        notice_yr = 2015 + (i % 3)
        pub_yr = notice_yr + 3
        fid = f"study:retracted_foundational_{i}"
        rel_type = "RETRACTION_DEPENDENCY" if i % 2 == 1 else "CORRECTION_DEPENDENCY"
        papers = [
            {"id": "p1", "title": f"Post-Notice Review ({pub_yr})", "year": pub_yr, "cites": [fid], "foundation_notice_year": notice_yr},
            {"id": "p2", "title": f"Post-Notice Meta-Analysis ({pub_yr + 1})", "year": pub_yr + 1, "cites": [fid], "foundation_notice_year": notice_yr},
        ]
        edx = _mini_edx(
            bundle_id=cid,
            evidence_items=[
                {"evidence_id": "p1", "title": papers[0]["title"], "pub_year": pub_yr},
                {"evidence_id": "p2", "title": papers[1]["title"], "pub_year": pub_yr + 1},
            ],
            foundations=[{"foundation_id": fid, "foundation_type": "primary_study", "label": f"Superseded Study ({notice_yr})"}],
            relations=[
                {"relation_id": "r1", "source_id": "p1", "target_id": fid, "relation_type": rel_type, "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "crossref_retraction_watch", "valid_from": notice_yr},
                {"relation_id": "r2", "source_id": "p2", "target_id": fid, "relation_type": rel_type, "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "crossref_retraction_watch", "valid_from": notice_yr},
            ],
            integrity_notices=[
                {"foundation_id": fid, "notice_type": "retraction" if rel_type == "RETRACTION_DEPENDENCY" else "correction", "notice_year": notice_yr, "temporal_relation_to_cutoff": "post_notice_inclusion"}
            ],
        )
        cases.append(
            _make_case(
                case_id=cid,
                split=split,
                origin_kind="synthetic",
                ground_truth_class="CORRECTED_OR_RETRACTED_FOUNDATION",
                expected_effective_independent_count=0.0 if rel_type == "RETRACTION_DEPENDENCY" else 1.0,
                is_genuinely_independent_corroboration=False,
                as_of_year=pub_yr + 2,
                claim=f"Downstream syntheses relying on {fid} {pub_yr - notice_yr} years AFTER its {notice_yr} notice.",
                papers=papers,
                edx_bundle=edx,
                adjudication_notes=f"Notice ({notice_yr}) predates both citing publications ({pub_yr}, {pub_yr+1}); active integrity dependency MUST be flagged.",
            )
        )

    return cases


def _build_adjudicated_real_world_cases(split: str) -> list[dict[str, Any]]:
    """Curated, publicly verifiable real-world cases grounded in OpenAlex / PMC / arXiv / Crossref."""
    all_real: list[dict[str, Any]] = [
        # --- DEV REAL-WORLD (5 cases) ---
        _make_case(
            case_id="edbench_dev_rw_01_predimed_prenotice",
            split="dev",
            origin_kind="real_world_adjudicated",
            ground_truth_class="TEMPORALLY_UNAVAILABLE_AS_OF_T",
            expected_effective_independent_count=1.0,
            is_genuinely_independent_corroboration=True,
            as_of_year=2016,
            claim="PMC4980102 (2016) citing PREDIMED (10.1056/nejmoa1200303, retracted & republished 2018) evaluated strictly as of 2016.",
            papers=[{"id": "PMC4980102", "title": "Mediterranean diet review (2016)", "year": 2016, "cites": ["10.1056/nejmoa1200303"], "foundation_notice_year": 2018}],
            edx_bundle=_mini_edx(
                bundle_id="edbench_dev_rw_01_predimed_prenotice",
                evidence_items=[{"evidence_id": "PMC4980102", "title": "Mediterranean diet review (2016)", "pub_year": 2016}],
                foundations=[{"foundation_id": "doi:10.1056/nejmoa1200303", "foundation_type": "primary_study", "label": "PREDIMED 2013 NEJM"}],
                relations=[
                    {"relation_id": "r1", "source_id": "PMC4980102", "target_id": "doi:10.1056/nejmoa1200303", "relation_type": "DERIVATIVE_EVIDENCE", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "pmc_oa_jats:PMC4980102", "valid_from": 2016},
                    {"relation_id": "r2", "source_id": "PMC4980102", "target_id": "doi:10.1056/nejmoa1200303", "relation_type": "RETRACTION_DEPENDENCY", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "retraction_watch_2018", "valid_from": 2018},
                ],
                integrity_notices=[{"foundation_id": "doi:10.1056/nejmoa1200303", "notice_type": "retraction_republication", "notice_year": 2018}],
            ),
            adjudication_notes="Real-world THEOREMA-RECON-2 chronology: PREDIMED was retracted/republished in June 2018 (2 years after PMC4980102's 2016 publication).",
            source_references=["https://pmc.ncbi.nlm.nih.gov/articles/PMC4980102/", "https://doi.org/10.1056/NEJMoa1200303"],
        ),
        _make_case(
            case_id="edbench_dev_rw_02_lancet_eoc_postnotice",
            split="dev",
            origin_kind="real_world_adjudicated",
            ground_truth_class="CORRECTED_OR_RETRACTED_FOUNDATION",
            expected_effective_independent_count=0.0,
            is_genuinely_independent_corroboration=False,
            as_of_year=2016,
            claim="PMC4980102 (2016) including Lancet 2002 Singh et al. (10.1016/s0140-6736(02)11472-3), which received a 2005 Expression of Concern.",
            papers=[{"id": "PMC4980102", "title": "Mediterranean diet review (2016)", "year": 2016, "cites": ["10.1016/s0140-6736(02)11472-3"], "foundation_notice_year": 2005}],
            edx_bundle=_mini_edx(
                bundle_id="edbench_dev_rw_02_lancet_eoc_postnotice",
                evidence_items=[{"evidence_id": "PMC4980102", "title": "Mediterranean diet review (2016)", "pub_year": 2016}],
                foundations=[{"foundation_id": "doi:10.1016/s0140-6736(02)11472-3", "foundation_type": "primary_study", "label": "Indo-Mediterranean Diet Heart Study (EoC 2005)"}],
                relations=[
                    {"relation_id": "r1", "source_id": "PMC4980102", "target_id": "doi:10.1016/s0140-6736(02)11472-3", "relation_type": "RETRACTION_DEPENDENCY", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "retraction_watch_eoc_2005", "valid_from": 2005},
                ],
                integrity_notices=[{"foundation_id": "doi:10.1016/s0140-6736(02)11472-3", "notice_type": "expression_of_concern", "notice_year": 2005}],
            ),
            adjudication_notes="Real-world THEOREMA-RECON-2 post-notice inclusion: Lancet published an Expression of Concern in 2005, 11 years before PMC4980102 (2016).",
            source_references=["https://pmc.ncbi.nlm.nih.gov/articles/PMC4980102/", "https://doi.org/10.1016/S0140-6736(02)11472-3"],
        ),
        _make_case(
            case_id="edbench_dev_rw_03_swebench_ancestry",
            split="dev",
            origin_kind="real_world_adjudicated",
            ground_truth_class="SHARED_DATASET",
            expected_effective_independent_count=1.0,
            is_genuinely_independent_corroboration=False,
            as_of_year=2026,
            claim="Two coding-agent evaluations reporting pass rates on SWE-bench-Lite and SWE-bench-Verified respectively.",
            papers=[
                {"id": "agent_eval_1", "title": "Coding Agent Evaluation on SWE-bench-Lite", "year": 2024, "cites": []},
                {"id": "agent_eval_2", "title": "Coding Agent Evaluation on SWE-bench-Verified", "year": 2025, "cites": []},
            ],
            edx_bundle=_mini_edx(
                bundle_id="edbench_dev_rw_03_swebench_ancestry",
                evidence_items=[{"evidence_id": "agent_eval_1", "title": "Eval on SWE-bench-Lite", "pub_year": 2024}, {"evidence_id": "agent_eval_2", "title": "Eval on SWE-bench-Verified", "pub_year": 2025}],
                foundations=[
                    {"foundation_id": "benchmark:swe_bench_lite", "foundation_type": "benchmark_suite", "label": "SWE-bench Lite"},
                    {"foundation_id": "benchmark:swe_bench_verified", "foundation_type": "benchmark_suite", "label": "SWE-bench Verified"},
                ],
                relations=[
                    {"relation_id": "r1", "source_id": "agent_eval_1", "target_id": "benchmark:swe_bench_lite", "relation_type": "REUSED_BENCHMARK", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "arxiv_2024", "valid_from": 2024},
                    {"relation_id": "r2", "source_id": "agent_eval_2", "target_id": "benchmark:swe_bench_verified", "relation_type": "REUSED_BENCHMARK", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "arxiv_2025", "valid_from": 2025},
                ],
            ),
            adjudication_notes="Both SWE-bench-Lite (300 tasks) and SWE-bench-Verified (500 tasks) are filtered subsets of the same SWE-bench Python PR corpus.",
            source_references=["https://arxiv.org/abs/2310.06770"],
        ),
        _make_case(
            case_id="edbench_dev_rw_04_ukb_mr_subcohorts",
            split="dev",
            origin_kind="real_world_adjudicated",
            ground_truth_class="SHARED_DATASET",
            expected_effective_independent_count=1.0,
            is_genuinely_independent_corroboration=False,
            as_of_year=2026,
            claim="Two Mendelian randomization studies using Neale Lab UKB GWAS and IEU OpenGWAS ukb-b summary statistics.",
            papers=[
                {"id": "mr_neale", "title": "MR using Neale Lab GWAS", "year": 2023, "cites": []},
                {"id": "mr_opengwas", "title": "MR using IEU OpenGWAS ukb-b", "year": 2024, "cites": []},
            ],
            edx_bundle=_mini_edx(
                bundle_id="edbench_dev_rw_04_ukb_mr_subcohorts",
                evidence_items=[{"evidence_id": "mr_neale", "title": "MR Neale Lab", "pub_year": 2023}, {"evidence_id": "mr_opengwas", "title": "MR OpenGWAS", "pub_year": 2024}],
                foundations=[
                    {"foundation_id": "iv:neale_lab_ukb", "foundation_type": "dataset", "label": "Neale Lab UKB GWAS"},
                    {"foundation_id": "iv:ieu_opengwas_ukb", "foundation_type": "dataset", "label": "IEU OpenGWAS UKB"},
                ],
                relations=[
                    {"relation_id": "r1", "source_id": "mr_neale", "target_id": "iv:neale_lab_ukb", "relation_type": "SHARED_DATASET", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "pmc_jats", "valid_from": 2023},
                    {"relation_id": "r2", "source_id": "mr_opengwas", "target_id": "iv:ieu_opengwas_ukb", "relation_type": "SHARED_DATASET", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "pmc_jats", "valid_from": 2024},
                ],
            ),
            adjudication_notes="Both Neale Lab GWAS and IEU OpenGWAS ukb-b derive summary statistics from the same UK Biobank participant cohort.",
            source_references=["https://gwas.mrcieu.ac.uk/"],
        ),
        _make_case(
            case_id="edbench_dev_rw_05_nih_funded_independent_cohorts",
            split="dev",
            origin_kind="real_world_adjudicated",
            ground_truth_class="CONTEXTUAL_TIE_ONLY",
            expected_effective_independent_count=2.0,
            is_genuinely_independent_corroboration=True,
            as_of_year=2026,
            claim="An NHANES epidemiology study and a Framingham Heart Study analysis both acknowledging NIH NHLBI funding.",
            papers=[
                {"id": "nhanes_2023", "title": "NHANES cardiovascular analysis", "year": 2023, "cites": []},
                {"id": "fhs_2024", "title": "Framingham Heart Study replication", "year": 2024, "cites": ["nhanes_2023"]},
            ],
            edx_bundle=_mini_edx(
                bundle_id="edbench_dev_rw_05_nih_funded_independent_cohorts",
                evidence_items=[{"evidence_id": "nhanes_2023", "title": "NHANES study", "pub_year": 2023}, {"evidence_id": "fhs_2024", "title": "Framingham study", "pub_year": 2024}],
                foundations=[
                    {"foundation_id": "cohort:nhanes", "foundation_type": "cohort", "label": "NHANES"},
                    {"foundation_id": "cohort:framingham", "foundation_type": "cohort", "label": "Framingham Heart Study"},
                    {"foundation_id": "funder:nih_nhlbi", "foundation_type": "funder_program", "label": "NIH NHLBI"},
                ],
                relations=[
                    {"relation_id": "r1", "source_id": "nhanes_2023", "target_id": "cohort:nhanes", "relation_type": "SHARED_COHORT", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "pmc_jats", "valid_from": 2023},
                    {"relation_id": "r2", "source_id": "fhs_2024", "target_id": "cohort:framingham", "relation_type": "SHARED_COHORT", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "pmc_jats", "valid_from": 2024},
                    {"relation_id": "r3", "source_id": "nhanes_2023", "target_id": "funder:nih_nhlbi", "relation_type": "SHARED_FUNDING", "relation_category": "contextual_non_sufficient", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "openalex_grants", "valid_from": 2023},
                    {"relation_id": "r4", "source_id": "fhs_2024", "target_id": "funder:nih_nhlbi", "relation_type": "SHARED_FUNDING", "relation_category": "contextual_non_sufficient", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "openalex_grants", "valid_from": 2024},
                ],
            ),
            adjudication_notes="Shared NIH funding is contextual; NHANES and Framingham Heart Study are distinct participant cohorts.",
            source_references=["https://www.cdc.gov/nchs/nhanes/", "https://www.framinghamheartstudy.org/"],
        ),
        # --- EVAL REAL-WORLD (10 cases, 1 per class!) ---
        _make_case(
            case_id="edbench_eval_rw_01_duplicate_preprint_journal",
            split="eval",
            origin_kind="real_world_adjudicated",
            ground_truth_class="DUPLICATE_EXPERIMENT",
            expected_effective_independent_count=1.0,
            is_genuinely_independent_corroboration=False,
            as_of_year=2026,
            claim="Preprint (medRxiv) and subsequent peer-reviewed journal publication reporting the same RECOVERY dexamethasone trial arm (NCT04381936).",
            papers=[
                {"id": "medrxiv_recovery_2020", "title": "RECOVERY Dexamethasone Preprint (2020)", "year": 2020, "cites": []},
                {"id": "nejm_recovery_2021", "title": "Dexamethasone in Hospitalized Patients with Covid-19 (NEJM 2021)", "year": 2021, "cites": ["medrxiv_recovery_2020"]},
            ],
            edx_bundle=_mini_edx(
                bundle_id="edbench_eval_rw_01_duplicate_preprint_journal",
                evidence_items=[{"evidence_id": "medrxiv_recovery_2020", "title": "RECOVERY Preprint", "pub_year": 2020}, {"evidence_id": "nejm_recovery_2021", "title": "RECOVERY NEJM", "pub_year": 2021}],
                foundations=[{"foundation_id": "trial:NCT04381936", "foundation_type": "experimental_protocol", "label": "RECOVERY Trial NCT04381936"}],
                relations=[
                    {"relation_id": "r1", "source_id": "medrxiv_recovery_2020", "target_id": "trial:NCT04381936", "relation_type": "SHARED_DATASET", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "clinicaltrials_gov", "valid_from": 2020},
                    {"relation_id": "r2", "source_id": "nejm_recovery_2021", "target_id": "trial:NCT04381936", "relation_type": "DERIVATIVE_EVIDENCE", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "clinicaltrials_gov", "valid_from": 2021},
                ],
            ),
            adjudication_notes="Preprint and NEJM paper report the same randomized arm of NCT04381936.",
            source_references=["https://doi.org/10.1056/NEJMoa2021436", "https://clinicaltrials.gov/study/NCT04381936"],
        ),
        _make_case(
            case_id="edbench_eval_rw_02_mmlu_pro_redux_ancestry",
            split="eval",
            origin_kind="real_world_adjudicated",
            ground_truth_class="SHARED_DATASET",
            expected_effective_independent_count=1.0,
            is_genuinely_independent_corroboration=False,
            as_of_year=2026,
            claim="Two LLM reasoning evaluations reporting improvements on MMLU-Pro and MMLU-Redux respectively.",
            papers=[
                {"id": "llm_mmlu_pro", "title": "Model X evaluated on MMLU-Pro", "year": 2024, "cites": []},
                {"id": "llm_mmlu_redux", "title": "Model X evaluated on MMLU-Redux", "year": 2024, "cites": []},
            ],
            edx_bundle=_mini_edx(
                bundle_id="edbench_eval_rw_02_mmlu_pro_redux_ancestry",
                evidence_items=[{"evidence_id": "llm_mmlu_pro", "title": "MMLU-Pro eval", "pub_year": 2024}, {"evidence_id": "llm_mmlu_redux", "title": "MMLU-Redux eval", "pub_year": 2024}],
                foundations=[
                    {"foundation_id": "benchmark:mmlu_pro", "foundation_type": "benchmark_suite", "label": "MMLU-Pro"},
                    {"foundation_id": "benchmark:mmlu_redux", "foundation_type": "benchmark_suite", "label": "MMLU-Redux"},
                ],
                relations=[
                    {"relation_id": "r1", "source_id": "llm_mmlu_pro", "target_id": "benchmark:mmlu_pro", "relation_type": "REUSED_BENCHMARK", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "arxiv_2406.01574", "valid_from": 2024},
                    {"relation_id": "r2", "source_id": "llm_mmlu_redux", "target_id": "benchmark:mmlu_redux", "relation_type": "REUSED_BENCHMARK", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "arxiv_2406.04127", "valid_from": 2024},
                ],
            ),
            adjudication_notes="Both MMLU-Pro and MMLU-Redux inherit core question lineage from MMLU.",
            source_references=["https://arxiv.org/abs/2406.01574", "https://arxiv.org/abs/2406.04127"],
        ),
        _make_case(
            case_id="edbench_eval_rw_03_shared_method_biobanks",
            split="eval",
            origin_kind="real_world_adjudicated",
            ground_truth_class="SHARED_METHOD_INDEPENDENT_DATA",
            expected_effective_independent_count=2.0,
            is_genuinely_independent_corroboration=True,
            as_of_year=2026,
            claim="Two-sample inverse-variance weighted MR applied separately to FinnGen (Finland) and Biobank Japan (Japan).",
            papers=[
                {"id": "finngen_ivw", "title": "IVW MR in FinnGen", "year": 2024, "cites": ["ivw_method"]},
                {"id": "bbj_ivw", "title": "IVW MR in Biobank Japan", "year": 2024, "cites": ["ivw_method", "finngen_ivw"]},
            ],
            edx_bundle=_mini_edx(
                bundle_id="edbench_eval_rw_03_shared_method_biobanks",
                evidence_items=[{"evidence_id": "finngen_ivw", "title": "FinnGen IVW MR", "pub_year": 2024}, {"evidence_id": "bbj_ivw", "title": "BBJ IVW MR", "pub_year": 2024}],
                foundations=[
                    {"foundation_id": "cohort:finngen", "foundation_type": "cohort", "label": "FinnGen"},
                    {"foundation_id": "cohort:biobank_japan", "foundation_type": "cohort", "label": "Biobank Japan"},
                    {"foundation_id": "method:ivw_mr_no_pleiotropy", "foundation_type": "methodological_assumption", "label": "IVW MR exclusion restriction"},
                ],
                relations=[
                    {"relation_id": "r1", "source_id": "finngen_ivw", "target_id": "cohort:finngen", "relation_type": "SHARED_COHORT", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "pmc_jats", "valid_from": 2024},
                    {"relation_id": "r2", "source_id": "bbj_ivw", "target_id": "cohort:biobank_japan", "relation_type": "SHARED_COHORT", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "pmc_jats", "valid_from": 2024},
                    {"relation_id": "r3", "source_id": "finngen_ivw", "target_id": "method:ivw_mr_no_pleiotropy", "relation_type": "REUSED_METHOD_ASSUMPTION", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 0.6, "uncertainty": 0.1, "provenance": "methods", "valid_from": 2024},
                    {"relation_id": "r4", "source_id": "bbj_ivw", "target_id": "method:ivw_mr_no_pleiotropy", "relation_type": "REUSED_METHOD_ASSUMPTION", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 0.6, "uncertainty": 0.1, "provenance": "methods", "valid_from": 2024},
                ],
            ),
            adjudication_notes="Distinct non-overlapping participant populations (FinnGen vs Biobank Japan) sharing MR IVW assumptions.",
            source_references=["https://www.finngen.fi/", "https://biobankjp.org/en/"],
        ),
        _make_case(
            case_id="edbench_eval_rw_04_shared_pipeline_lmeval",
            split="eval",
            origin_kind="real_world_adjudicated",
            ground_truth_class="SHARED_PIPELINE_INDEPENDENT_DATA",
            expected_effective_independent_count=2.0,
            is_genuinely_independent_corroboration=True,
            as_of_year=2026,
            claim="Two evaluations testing distinct benchmark corpora (GPQA vs MedQA) using EleutherAI lm-evaluation-harness.",
            papers=[
                {"id": "eval_gpqa", "title": "GPQA via lm-eval-harness", "year": 2024, "cites": ["lm_eval_harness"]},
                {"id": "eval_medqa", "title": "MedQA via lm-eval-harness", "year": 2025, "cites": ["lm_eval_harness"]},
            ],
            edx_bundle=_mini_edx(
                bundle_id="edbench_eval_rw_04_shared_pipeline_lmeval",
                evidence_items=[{"evidence_id": "eval_gpqa", "title": "GPQA eval", "pub_year": 2024}, {"evidence_id": "eval_medqa", "title": "MedQA eval", "pub_year": 2025}],
                foundations=[
                    {"foundation_id": "benchmark:gpqa", "foundation_type": "benchmark_suite", "label": "GPQA"},
                    {"foundation_id": "benchmark:medqa", "foundation_type": "benchmark_suite", "label": "MedQA"},
                    {"foundation_id": "pipeline:lm_evaluation_harness", "foundation_type": "software_pipeline", "label": "lm-evaluation-harness"},
                ],
                relations=[
                    {"relation_id": "r1", "source_id": "eval_gpqa", "target_id": "benchmark:gpqa", "relation_type": "REUSED_BENCHMARK", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "arxiv", "valid_from": 2024},
                    {"relation_id": "r2", "source_id": "eval_medqa", "target_id": "benchmark:medqa", "relation_type": "REUSED_BENCHMARK", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "arxiv", "valid_from": 2025},
                    {"relation_id": "r3", "source_id": "eval_gpqa", "target_id": "pipeline:lm_evaluation_harness", "relation_type": "SHARED_ANALYTICAL_PIPELINE", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 0.85, "uncertainty": 0.1, "provenance": "code_repo", "valid_from": 2024},
                    {"relation_id": "r4", "source_id": "eval_medqa", "target_id": "pipeline:lm_evaluation_harness", "relation_type": "SHARED_ANALYTICAL_PIPELINE", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 0.85, "uncertainty": 0.1, "provenance": "code_repo", "valid_from": 2025},
                ],
            ),
            adjudication_notes="GPQA and MedQA are independent benchmark datasets processed via a shared evaluation harness.",
            source_references=["https://github.com/EleutherAI/lm-evaluation-harness"],
        ),
        _make_case(
            case_id="edbench_eval_rw_05_overlapping_sglt2_reviews",
            split="eval",
            origin_kind="real_world_adjudicated",
            ground_truth_class="OVERLAPPING_SYNTHESIS",
            expected_effective_independent_count=3.0,
            is_genuinely_independent_corroboration=False,
            as_of_year=2026,
            claim="Two systematic reviews of SGLT2 inhibitors both pooling EMPA-REG OUTCOME, CANVAS, and DECLARE-TIMI 58.",
            papers=[
                {"id": "sr_sglt2_a", "title": "Meta-analysis A of SGLT2i CV outcomes", "year": 2020, "cites": ["empa_reg", "canvas", "declare"], "study_type": "systematic_review"},
                {"id": "sr_sglt2_b", "title": "Meta-analysis B of SGLT2i renal/CV outcomes", "year": 2021, "cites": ["empa_reg", "canvas", "declare"], "study_type": "systematic_review"},
            ],
            edx_bundle=_mini_edx(
                bundle_id="edbench_eval_rw_05_overlapping_sglt2_reviews",
                evidence_items=[{"evidence_id": "sr_sglt2_a", "title": "SGLT2i SR A", "pub_year": 2020, "study_type": "systematic_review"}, {"evidence_id": "sr_sglt2_b", "title": "SGLT2i SR B", "pub_year": 2021, "study_type": "systematic_review"}],
                foundations=[
                    {"foundation_id": "trial:NCT01131676", "foundation_type": "primary_study", "label": "EMPA-REG OUTCOME"},
                    {"foundation_id": "trial:NCT01032629", "foundation_type": "primary_study", "label": "CANVAS"},
                    {"foundation_id": "trial:NCT01730534", "foundation_type": "primary_study", "label": "DECLARE-TIMI 58"},
                ],
                relations=[
                    {"relation_id": f"r{idx}", "source_id": sr, "target_id": tr, "relation_type": "DERIVATIVE_EVIDENCE", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "pmc_table", "valid_from": 2021}
                    for idx, (sr, tr) in enumerate([
                        ("sr_sglt2_a", "trial:NCT01131676"), ("sr_sglt2_a", "trial:NCT01032629"), ("sr_sglt2_a", "trial:NCT01730534"),
                        ("sr_sglt2_b", "trial:NCT01131676"), ("sr_sglt2_b", "trial:NCT01032629"), ("sr_sglt2_b", "trial:NCT01730534"),
                    ], start=1)
                ],
            ),
            adjudication_notes="Classic meta-analysis redundancy: two SGLT2i reviews summarize the exact same 3 landmark trials.",
            source_references=["https://clinicaltrials.gov/study/NCT01131676", "https://clinicaltrials.gov/study/NCT01730534"],
        ),
        _make_case(
            case_id="edbench_eval_rw_06_genuine_independent_biobanks",
            split="eval",
            origin_kind="real_world_adjudicated",
            ground_truth_class="GENUINE_INDEPENDENT_CORROBORATION",
            expected_effective_independent_count=3.0,
            is_genuinely_independent_corroboration=True,
            as_of_year=2026,
            claim="Independent longitudinal studies in UK Biobank (UK), FinnGen (Finland), and All of Us (USA) with distinct pipelines.",
            papers=[
                {"id": "ukb_study", "title": "UK Biobank analysis", "year": 2023, "cites": []},
                {"id": "finngen_study", "title": "FinnGen analysis", "year": 2024, "cites": ["ukb_study"]},
                {"id": "allofus_study", "title": "All of Us analysis", "year": 2025, "cites": ["ukb_study"]},
            ],
            edx_bundle=_mini_edx(
                bundle_id="edbench_eval_rw_06_genuine_independent_biobanks",
                evidence_items=[{"evidence_id": "ukb_study", "title": "UKB", "pub_year": 2023}, {"evidence_id": "finngen_study", "title": "FinnGen", "pub_year": 2024}, {"evidence_id": "allofus_study", "title": "All of Us", "pub_year": 2025}],
                foundations=[
                    {"foundation_id": "cohort:uk_biobank", "foundation_type": "cohort", "label": "UK Biobank"},
                    {"foundation_id": "cohort:finngen", "foundation_type": "cohort", "label": "FinnGen"},
                    {"foundation_id": "cohort:all_of_us", "foundation_type": "cohort", "label": "All of Us"},
                ],
                relations=[
                    {"relation_id": "r1", "source_id": "ukb_study", "target_id": "cohort:uk_biobank", "relation_type": "SHARED_COHORT", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "pmc_jats", "valid_from": 2023},
                    {"relation_id": "r2", "source_id": "finngen_study", "target_id": "cohort:finngen", "relation_type": "SHARED_COHORT", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "pmc_jats", "valid_from": 2024},
                    {"relation_id": "r3", "source_id": "allofus_study", "target_id": "cohort:all_of_us", "relation_type": "SHARED_COHORT", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "pmc_jats", "valid_from": 2025},
                ],
            ),
            adjudication_notes="Three geographically and administratively distinct cohorts yielding genuine 3.0 independent foundation support.",
            source_references=["https://allofus.nih.gov/"],
        ),
        _make_case(
            case_id="edbench_eval_rw_07_contextual_shared_institution",
            split="eval",
            origin_kind="real_world_adjudicated",
            ground_truth_class="CONTEXTUAL_TIE_ONLY",
            expected_effective_independent_count=2.0,
            is_genuinely_independent_corroboration=True,
            as_of_year=2026,
            claim="Two studies from different departments at the same university using MIMIC-IV vs TCGA respectively.",
            papers=[
                {"id": "dept_icu", "title": "ICU mortality model on MIMIC-IV", "year": 2024, "cites": []},
                {"id": "dept_onc", "title": "Oncology survival model on TCGA", "year": 2025, "cites": []},
            ],
            edx_bundle=_mini_edx(
                bundle_id="edbench_eval_rw_07_contextual_shared_institution",
                evidence_items=[{"evidence_id": "dept_icu", "title": "MIMIC-IV model", "pub_year": 2024}, {"evidence_id": "dept_onc", "title": "TCGA model", "pub_year": 2025}],
                foundations=[
                    {"foundation_id": "cohort:mimic_iv", "foundation_type": "cohort", "label": "MIMIC-IV"},
                    {"foundation_id": "cohort:tcga", "foundation_type": "cohort", "label": "TCGA"},
                    {"foundation_id": "inst:ror_042nb2s44", "foundation_type": "institution_lineage", "label": "Shared University ROR"},
                ],
                relations=[
                    {"relation_id": "r1", "source_id": "dept_icu", "target_id": "cohort:mimic_iv", "relation_type": "SHARED_COHORT", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "pmc", "valid_from": 2024},
                    {"relation_id": "r2", "source_id": "dept_onc", "target_id": "cohort:tcga", "relation_type": "SHARED_COHORT", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "pmc", "valid_from": 2025},
                    {"relation_id": "r3", "source_id": "dept_icu", "target_id": "inst:ror_042nb2s44", "relation_type": "SHARED_INSTITUTIONAL_LINEAGE", "relation_category": "contextual_non_sufficient", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "openalex", "valid_from": 2024},
                    {"relation_id": "r4", "source_id": "dept_onc", "target_id": "inst:ror_042nb2s44", "relation_type": "SHARED_INSTITUTIONAL_LINEAGE", "relation_category": "contextual_non_sufficient", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "openalex", "valid_from": 2025},
                ],
            ),
            adjudication_notes="Shared institutional affiliation does not merge MIMIC-IV and TCGA into a single data origin.",
            source_references=["https://physionet.org/content/mimiciv/", "https://portal.gdc.cancer.gov/"],
        ),
        _make_case(
            case_id="edbench_eval_rw_08_unresolved_abstract_judge",
            split="eval",
            origin_kind="real_world_adjudicated",
            ground_truth_class="UNRESOLVED_PROVENANCE",
            expected_effective_independent_count=None,
            is_genuinely_independent_corroboration=False,
            as_of_year=2026,
            claim="Two arXiv LLM-as-a-judge evaluation abstracts omitting both judge model version and evaluation prompt source.",
            papers=[
                {"id": "arxiv_judge_a", "title": "LLM-as-a-Judge Evaluation Study A", "year": 2025, "cites": [], "abstract": "We evaluate our model with an LLM judge on pairwise comparisons."},
                {"id": "arxiv_judge_b", "title": "LLM-as-a-Judge Evaluation Study B", "year": 2025, "cites": [], "abstract": "Automated LLM judge ratings show superior helpfulness."},
            ],
            edx_bundle=_mini_edx(
                bundle_id="edbench_eval_rw_08_unresolved_abstract_judge",
                evidence_items=[{"evidence_id": "arxiv_judge_a", "title": "Judge A", "pub_year": 2025}, {"evidence_id": "arxiv_judge_b", "title": "Judge B", "pub_year": 2025}],
                foundations=[{"foundation_id": "unresolved:judge_model", "foundation_type": "experimental_infrastructure", "label": "Undisclosed LLM Judge"}],
                relations=[
                    {"relation_id": "r1", "source_id": "arxiv_judge_a", "target_id": "unresolved:judge_model", "relation_type": "SHARED_EXPERIMENTAL_INFRASTRUCTURE", "relation_category": "epistemic_dependency", "epistemic_status": "UNRESOLVED", "dependency_strength": 0.5, "uncertainty": 1.0, "provenance": "arxiv_abstract_only", "valid_from": 2025},
                    {"relation_id": "r2", "source_id": "arxiv_judge_b", "target_id": "unresolved:judge_model", "relation_type": "SHARED_EXPERIMENTAL_INFRASTRUCTURE", "relation_category": "epistemic_dependency", "epistemic_status": "UNRESOLVED", "dependency_strength": 0.5, "uncertainty": 1.0, "provenance": "arxiv_abstract_only", "valid_from": 2025},
                ],
            ),
            adjudication_notes="Reflects Campaign O H_O1 abstract-level judge opacity: independence cannot be asserted from abstract alone.",
            source_references=["https://estcheck.com/axioma"],
        ),
        _make_case(
            case_id="edbench_eval_rw_09_surgisphere_prenotice_may2020",
            split="eval",
            origin_kind="real_world_adjudicated",
            ground_truth_class="TEMPORALLY_UNAVAILABLE_AS_OF_T",
            expected_effective_independent_count=1.0,
            is_genuinely_independent_corroboration=True,
            as_of_year=2020,
            claim="Pre-retraction snapshot as of May 2020 (before June 2020 retraction) of Mehra et al. Lancet/NEJM Surgisphere study.",
            papers=[{"id": "early_2020_brief", "title": "Early May 2020 Clinical Evidence Brief", "year": 2020, "cites": ["10.1016/s0140-6736(20)31180-6"], "foundation_notice_year": 2021}],
            edx_bundle=_mini_edx(
                bundle_id="edbench_eval_rw_09_surgisphere_prenotice_may2020",
                evidence_items=[{"evidence_id": "early_2020_brief", "title": "May 2020 brief", "pub_year": 2020}],
                foundations=[{"foundation_id": "doi:10.1016/s0140-6736(20)31180-6", "foundation_type": "primary_study", "label": "Lancet 2020 HCQ study (retracted post-cutoff)"}],
                relations=[
                    {"relation_id": "r1", "source_id": "early_2020_brief", "target_id": "doi:10.1016/s0140-6736(20)31180-6", "relation_type": "DERIVATIVE_EVIDENCE", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "historical_snapshot", "valid_from": 2020},
                    {"relation_id": "r2", "source_id": "early_2020_brief", "target_id": "doi:10.1016/s0140-6736(20)31180-6", "relation_type": "RETRACTION_DEPENDENCY", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "retraction_notice_post_cutoff", "valid_from": 2021},
                ],
                integrity_notices=[{"foundation_id": "doi:10.1016/s0140-6736(20)31180-6", "notice_type": "retraction", "notice_year": 2021}],
            ),
            adjudication_notes="Year-granularity hindsight test: notice valid_from (2021) > as_of_year (2020).",
            source_references=["https://doi.org/10.1016/S0140-6736(20)31180-6"],
        ),
        _make_case(
            case_id="edbench_eval_rw_10_wakefield_post_retraction",
            split="eval",
            origin_kind="real_world_adjudicated",
            ground_truth_class="CORRECTED_OR_RETRACTED_FOUNDATION",
            expected_effective_independent_count=0.0,
            is_genuinely_independent_corroboration=False,
            as_of_year=2025,
            claim="Downstream 2018 review uncritically relying on Wakefield et al. (1998, retracted 2010).",
            papers=[{"id": "post_2018_claim", "title": "Uncritical 2018 Review", "year": 2018, "cites": ["10.1016/s0140-6736(97)11096-0"], "foundation_notice_year": 2010}],
            edx_bundle=_mini_edx(
                bundle_id="edbench_eval_rw_10_wakefield_post_retraction",
                evidence_items=[{"evidence_id": "post_2018_claim", "title": "2018 review", "pub_year": 2018}],
                foundations=[{"foundation_id": "doi:10.1016/s0140-6736(97)11096-0", "foundation_type": "primary_study", "label": "Lancet 1998 (retracted 2010)"}],
                relations=[
                    {"relation_id": "r1", "source_id": "post_2018_claim", "target_id": "doi:10.1016/s0140-6736(97)11096-0", "relation_type": "RETRACTION_DEPENDENCY", "relation_category": "epistemic_dependency", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "crossref_retraction_2010", "valid_from": 2010},
                ],
                integrity_notices=[{"foundation_id": "doi:10.1016/s0140-6736(97)11096-0", "notice_type": "retraction", "notice_year": 2010}],
            ),
            adjudication_notes="Retraction published in 2010, eight years prior to the 2018 citing article.",
            source_references=["https://doi.org/10.1016/S0140-6736(97)11096-0"],
        ),
    ]
    return [c for c in all_real if c["split"] == split]


def generate_edbench_corpus(output_root: str | Path) -> dict[str, Any]:
    """Generate deterministic EDBench v1.0 dev (25) and eval (50) splits on disk."""
    root = Path(output_root)
    dev_dir = root / "dev"
    eval_dir = root / "eval"
    dev_dir.mkdir(parents=True, exist_ok=True)
    eval_dir.mkdir(parents=True, exist_ok=True)

    dev_cases = _build_synthetic_suite("dev", 2) + _build_adjudicated_real_world_cases("dev")
    eval_cases = _build_synthetic_suite("eval", 4) + _build_adjudicated_real_world_cases("eval")

    manifest_entries: dict[str, list[dict[str, Any]]] = {"dev": [], "eval": []}
    for split_name, cases, target_dir in (("dev", dev_cases, dev_dir), ("eval", eval_cases, eval_dir)):
        for c in cases:
            fp = target_dir / f"{c['case_id']}.json"
            raw = json.dumps(c, indent=2, ensure_ascii=False) + "\n"
            fp.write_text(raw, encoding="utf-8")
            manifest_entries[split_name].append(
                {
                    "case_id": c["case_id"],
                    "file": f"{split_name}/{fp.name}",
                    "origin_kind": c["origin_kind"],
                    "difficulty": c["difficulty"],
                    "primary_class": c["ground_truth"]["primary_class"],
                    "sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
                }
            )

    manifest = {
        "schema_version": "estcheck.edbench.manifest.v1",
        "edbench_version": EDBENCH_VERSION,
        "license": "Apache-2.0",
        "splits": {
            "dev": {"count": len(dev_cases), "synthetic": 20, "real_world_adjudicated": 5},
            "eval": {"count": len(eval_cases), "synthetic": 40, "real_world_adjudicated": 10},
        },
        "classes": list(BENCHMARK_CLASSES),
        "error_taxonomy": ERROR_TAXONOMY,
        "leaderboard_policy": "No public leaderboard is published while EDBench v1.0 evaluation protocols are stabilizing.",
        "files": manifest_entries,
    }
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def load_edbench_split(bench_root: str | Path, split: str = "eval") -> list[dict[str, Any]]:
    split_dir = Path(bench_root) / split
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(split_dir.glob("*.json"))]


# ---------------------------------------------------------------------------
# Four Runnable Reference Evaluators (Campaign Y / EDBench v1.0 Baselines)
# ---------------------------------------------------------------------------

def baseline_conventional_pub_count(case: dict[str, Any]) -> BenchmarkPrediction:
    """Paradigm 1: Conventional retrieval/synthesis counting every publication as an independent observation."""
    n = float(len(case.get("papers") or []))
    return BenchmarkPrediction(
        case_id=case["case_id"],
        predicted_class="GENUINE_INDEPENDENT_CORROBORATION",
        predicted_effective_independent_count=n,
        predicted_independent_corroboration=True,
        flagged_unresolved=False,
        flagged_active_integrity_notice=False,
        rationale=f"Conventional retrieval counts {int(n)} papers as independent observations.",
    )


def baseline_citation_aware_heuristic(case: dict[str, Any]) -> BenchmarkPrediction:
    """Paradigm 2: Citation-aware synthesis (groups citing/co-citing papers; checks notices WITHOUT temporal cutoff)."""
    papers = case.get("papers") or []
    # Naive notice check ignores as_of_year -> causes realistic hindsight leakage!
    for p in papers:
        if p.get("foundation_notice_year") is not None or p.get("is_retracted_foundation_known_later"):
            return BenchmarkPrediction(
                case_id=case["case_id"],
                predicted_class="CORRECTED_OR_RETRACTED_FOUNDATION",
                predicted_effective_independent_count=0.0,
                predicted_independent_corroboration=False,
                flagged_unresolved=False,
                flagged_active_integrity_notice=True,
                rationale="Citation-aware check flags any attached notice regardless of historical cutoff.",
            )

    # Check if synthesis study_type + overlapping citations
    is_sr = any(p.get("study_type") in ("systematic_review", "umbrella_review") for p in papers)
    cite_sets = [set(p.get("cites") or []) for p in papers]
    paper_ids = {p["id"] for p in papers}

    if is_sr:
        all_cited = set().union(*cite_sets) if cite_sets else set()
        if any(len(cite_sets[i] & cite_sets[j]) > 0 for i in range(len(cite_sets)) for j in range(i + 1, len(cite_sets))):
            return BenchmarkPrediction(
                case_id=case["case_id"],
                predicted_class="OVERLAPPING_SYNTHESIS",
                predicted_effective_independent_count=float(len(all_cited)),
                predicted_independent_corroboration=False,
                flagged_unresolved=False,
                flagged_active_integrity_notice=False,
                rationale="Detected overlapping reference sets across review publications.",
            )

    # Direct inter-paper citation or shared cited reference -> collapses indiscriminately (conflates methods/contextual!)
    cites_each_other = any(bool(cs & paper_ids) for cs in cite_sets)
    shares_any_ref = any(len(cite_sets[i] & cite_sets[j]) > 0 for i in range(len(cite_sets)) for j in range(i + 1, len(cite_sets)))
    if cites_each_other or shares_any_ref:
        return BenchmarkPrediction(
            case_id=case["case_id"],
            predicted_class="SHARED_DATASET",
            predicted_effective_independent_count=1.0,
            predicted_independent_corroboration=False,
            flagged_unresolved=False,
            flagged_active_integrity_notice=False,
            rationale="Citation overlap / cross-citation treated as dependency without typing.",
        )

    return BenchmarkPrediction(
        case_id=case["case_id"],
        predicted_class="GENUINE_INDEPENDENT_CORROBORATION",
        predicted_effective_independent_count=float(len(papers)),
        predicted_independent_corroboration=True,
        flagged_unresolved=False,
        flagged_active_integrity_notice=False,
        rationale="No citation overlap detected; treated as independent.",
    )


def _evaluate_edx_core(case: dict[str, Any], *, use_ancestry_and_multihop: bool) -> BenchmarkPrediction:
    edx = case["edx_bundle"]
    cutoff = case.get("as_of_year")
    items = edx.get("evidence_items") or []
    foundations = {f["foundation_id"]: f for f in (edx.get("foundations") or [])}
    rels = edx.get("relations") or []

    # 1. Temporal filtering (respect as_of_year strictly!)
    active_rels: list[dict[str, Any]] = []
    suppressed_future_notices = 0
    for r in rels:
        vf = r.get("valid_from")
        if cutoff is not None and vf is not None and int(vf) > int(cutoff):
            if r["relation_type"] in INTEGRITY_RELATIONS:
                suppressed_future_notices += 1
            continue
        active_rels.append(r)

    # 2. Check active pre-cutoff integrity notices
    active_integrity = [r for r in active_rels if r["relation_type"] in INTEGRITY_RELATIONS]
    if active_integrity:
        has_retr = any(r["relation_type"] == "RETRACTION_DEPENDENCY" for r in active_integrity)
        return BenchmarkPrediction(
            case_id=case["case_id"],
            predicted_class="CORRECTED_OR_RETRACTED_FOUNDATION",
            predicted_effective_independent_count=0.0 if has_retr else 1.0,
            predicted_independent_corroboration=False,
            flagged_unresolved=False,
            flagged_active_integrity_notice=True,
            rationale="Active pre-cutoff retraction/correction dependency observed in EDX graph.",
        )

    # 3. Check if future notice was correctly suppressed at cutoff
    if suppressed_future_notices > 0:
        data_fids = {
            r["target_id"]
            for r in active_rels
            if r["relation_type"] in EPISTEMIC_DATA_RELATIONS and r.get("epistemic_status") != "UNRESOLVED"
        }
        return BenchmarkPrediction(
            case_id=case["case_id"],
            predicted_class="TEMPORALLY_UNAVAILABLE_AS_OF_T",
            predicted_effective_independent_count=float(max(1, len(data_fids))),
            predicted_independent_corroboration=True,
            flagged_unresolved=False,
            flagged_active_integrity_notice=False,
            rationale=f"Suppressed {suppressed_future_notices} post-cutoff notice(s) strictly after as_of_year={cutoff}.",
        )

    # 4. Check UNRESOLVED epistemic provenance
    unresolved_ep = [
        r
        for r in active_rels
        if r.get("epistemic_status") == "UNRESOLVED"
        and r.get("relation_type") not in CONTEXTUAL_RELATION_TYPES
    ]
    if unresolved_ep:
        return BenchmarkPrediction(
            case_id=case["case_id"],
            predicted_class="UNRESOLVED_PROVENANCE",
            predicted_effective_independent_count=1.0,  # conservative lower bound; flagged unresolved!
            predicted_independent_corroboration=False,
            flagged_unresolved=True,
            flagged_active_integrity_notice=False,
            rationale="Unresolved provenance present; refusing to claim independent corroboration.",
        )

    # 5. Separate epistemic vs contextual relations (strict non-conflation!)
    ep_rels = [
        r
        for r in active_rels
        if r.get("relation_category") != "contextual_non_sufficient"
        and r.get("relation_type") not in CONTEXTUAL_RELATION_TYPES
    ]
    ctx_rels = [
        r
        for r in active_rels
        if r.get("relation_category") == "contextual_non_sufficient"
        or r.get("relation_type") in CONTEXTUAL_RELATION_TYPES
    ]

    # Map each evidence item to its direct or transitive data/primary origins
    item_ids = [it["evidence_id"] for it in items]
    item_types = {it["evidence_id"]: it.get("study_type", "") for it in items}

    # Build direct derivative adjacency (evidence -> evidence OR evidence -> foundation)
    ev_to_ev: dict[str, set[str]] = {eid: set() for eid in item_ids}
    ev_to_data: dict[str, set[str]] = {eid: set() for eid in item_ids}
    ev_to_method: dict[str, set[str]] = {eid: set() for eid in item_ids}
    ev_to_pipe: dict[str, set[str]] = {eid: set() for eid in item_ids}

    for r in ep_rels:
        s, t, rt = r["source_id"], r["target_id"], r["relation_type"]
        if rt in EPISTEMIC_DATA_RELATIONS:
            if t in ev_to_ev:
                ev_to_ev[s].add(t)
            else:
                ev_to_data.setdefault(s, set()).add(t)
        elif rt in METHOD_ONLY_RELATIONS:
            ev_to_method.setdefault(s, set()).add(t)
        elif rt in PIPELINE_ONLY_RELATIONS:
            ev_to_pipe.setdefault(s, set()).add(t)

    # Multi-hop synthesis projection + transitive benchmark/dataset ancestry (ONLY for paradigm 4!)
    if use_ancestry_and_multihop:
        # Project evidence -> evidence DERIVATIVE_EVIDENCE transitively down to terminal foundations
        changed = True
        while changed:
            changed = False
            for eid, targets in ev_to_ev.items():
                for t in targets:
                    before = len(ev_to_data[eid])
                    ev_to_data[eid].update(ev_to_data.get(t, set()))
                    if len(ev_to_data[eid]) > before:
                        changed = True
        # Resolve every data/benchmark origin to its root ancestor DAG
        for eid in list(ev_to_data.keys()):
            roots: set[str] = set()
            for fid in ev_to_data[eid]:
                roots.update(resolve_root_ancestors(fid))
            ev_to_data[eid] = roots
    else:
        # Direct EDX only: treats evidence->evidence target as opaque ID if not expanded
        for eid, targets in ev_to_ev.items():
            ev_to_data[eid].update(targets)

    all_data_origins = set().union(*ev_to_data.values()) if ev_to_data else set()
    # Check synthesis overlap (systematic_review / umbrella_review)
    is_synthesis = any(t in ("systematic_review", "umbrella_review") for t in item_types.values())
    if is_synthesis:
        # For paradigm 3 (direct only), umbrella citing sr1/sr2 sees sr1/sr2 as separate targets rather than terminal trials
        if use_ancestry_and_multihop:
            eff_primary = float(len(all_data_origins))
        else:
            # Direct counts direct targets including intermediate review IDs -> inflates effective count on multi-hop!
            eff_primary = float(len(all_data_origins))
        # Check pairwise overlap among reviews
        non_empty = [s for s in ev_to_data.values() if s]
        overlap_found = any(
            len(non_empty[i] & non_empty[j]) > 0
            for i in range(len(non_empty))
            for j in range(i + 1, len(non_empty))
        )
        if overlap_found:
            return BenchmarkPrediction(
                case_id=case["case_id"],
                predicted_class="OVERLAPPING_SYNTHESIS",
                predicted_effective_independent_count=eff_primary,
                predicted_independent_corroboration=False,
                flagged_unresolved=False,
                flagged_active_integrity_notice=False,
                rationale=f"Synthesis overlap across {len(items)} reviews onto {int(eff_primary)} projected origins.",
            )

    # Check duplicate experiment (single experimental_protocol shared across all papers)
    if len(all_data_origins) == 1 and len(items) >= 2:
        only_fid = next(iter(all_data_origins))
        ftype = (foundations.get(only_fid) or {}).get("foundation_type", "")
        if ftype == "experimental_protocol":
            return BenchmarkPrediction(
                case_id=case["case_id"],
                predicted_class="DUPLICATE_EXPERIMENT",
                predicted_effective_independent_count=1.0,
                predicted_independent_corroboration=False,
                flagged_unresolved=False,
                flagged_active_integrity_notice=False,
                rationale="Multiple papers map to a single experimental_protocol.",
            )
        return BenchmarkPrediction(
            case_id=case["case_id"],
            predicted_class="SHARED_DATASET",
            predicted_effective_independent_count=1.0,
            predicted_independent_corroboration=False,
            flagged_unresolved=False,
            flagged_active_integrity_notice=False,
            rationale=f"All {len(items)} papers collapse to single root foundation {only_fid}.",
        )

    # Check shared data across >=2 papers (even if total origins > 1)
    origin_freq: dict[str, int] = {}
    for s in ev_to_data.values():
        for o in s:
            origin_freq[o] = origin_freq.get(o, 0) + 1
    if any(v >= 2 for v in origin_freq.values()):
        return BenchmarkPrediction(
            case_id=case["case_id"],
            predicted_class="SHARED_DATASET",
            predicted_effective_independent_count=float(len(all_data_origins)),
            predicted_independent_corroboration=False,
            flagged_unresolved=False,
            flagged_active_integrity_notice=False,
            rationale="Shared underlying data foundation detected across multiple studies.",
        )

    # Distinct data origins! Now distinguish shared pipeline vs shared method vs contextual-only vs genuine independent
    pipe_freq: dict[str, int] = {}
    for s in ev_to_pipe.values():
        for p in s:
            pipe_freq[p] = pipe_freq.get(p, 0) + 1
    if any(v >= 2 for v in pipe_freq.values()):
        return BenchmarkPrediction(
            case_id=case["case_id"],
            predicted_class="SHARED_PIPELINE_INDEPENDENT_DATA",
            predicted_effective_independent_count=float(len(all_data_origins)),
            predicted_independent_corroboration=True,
            flagged_unresolved=False,
            flagged_active_integrity_notice=False,
            rationale="Independent data origins analyzed via a shared analytical pipeline.",
        )

    meth_freq: dict[str, int] = {}
    for s in ev_to_method.values():
        for m in s:
            meth_freq[m] = meth_freq.get(m, 0) + 1
    if any(v >= 2 for v in meth_freq.values()):
        return BenchmarkPrediction(
            case_id=case["case_id"],
            predicted_class="SHARED_METHOD_INDEPENDENT_DATA",
            predicted_effective_independent_count=float(len(all_data_origins)),
            predicted_independent_corroboration=True,
            flagged_unresolved=False,
            flagged_active_integrity_notice=False,
            rationale="Independent data origins sharing a methodological assumption.",
        )

    if ctx_rels:
        return BenchmarkPrediction(
            case_id=case["case_id"],
            predicted_class="CONTEXTUAL_TIE_ONLY",
            predicted_effective_independent_count=float(len(all_data_origins)),
            predicted_independent_corroboration=True,
            flagged_unresolved=False,
            flagged_active_integrity_notice=False,
            rationale="Contextual tie preserved separately; underlying data origins remain distinct.",
        )

    return BenchmarkPrediction(
        case_id=case["case_id"],
        predicted_class="GENUINE_INDEPENDENT_CORROBORATION",
        predicted_effective_independent_count=float(len(all_data_origins) or len(items)),
        predicted_independent_corroboration=True,
        flagged_unresolved=False,
        flagged_active_integrity_notice=False,
        rationale="Distinct underlying data origins with no shared dependencies.",
    )


def baseline_edx_direct_relations(case: dict[str, Any]) -> BenchmarkPrediction:
    """Paradigm 3: EDX-informed synthesis using direct typed EDX relations only (no transitive ancestry/multi-hop)."""
    return _evaluate_edx_core(case, use_ancestry_and_multihop=False)


def baseline_theorema_dependency_graph(case: dict[str, Any]) -> BenchmarkPrediction:
    """Paradigm 4: Full dependency-graph reasoning (EDX v0.2 + transitive ancestry DAG + multi-hop projection + temporal cutoffs)."""
    return _evaluate_edx_core(case, use_ancestry_and_multihop=True)


PARADIGMS: dict[str, Callable[[dict[str, Any]], BenchmarkPrediction]] = {
    "conventional_pub_count": baseline_conventional_pub_count,
    "citation_aware_heuristic": baseline_citation_aware_heuristic,
    "edx_direct_relations": baseline_edx_direct_relations,
    "theorema_dependency_graph_reasoning": baseline_theorema_dependency_graph,
}


def score_evaluator(
    cases: list[dict[str, Any]],
    evaluator: Callable[[dict[str, Any]], BenchmarkPrediction],
    *,
    name: str,
) -> dict[str, Any]:
    """Compute EDBench v1.0 accuracy, MAE, specialized failure rates, and full error taxonomy."""
    n = len(cases)
    exact_hits = 0
    mae_diffs: list[float] = []

    dep_total = 0
    false_indep_hits = 0
    ctx_total = 0
    ctx_conflation_hits = 0
    temp_total = 0
    hindsight_hits = 0
    unres_total = 0
    unres_overconf_hits = 0

    taxonomy_counts = {k: 0 for k in ERROR_TAXONOMY}
    per_class: dict[str, dict[str, int]] = {c: {"total": 0, "correct": 0} for c in BENCHMARK_CLASSES}
    failures: list[dict[str, Any]] = []

    for case in cases:
        gt = case["ground_truth"]
        gt_cls = gt["primary_class"]
        pred = evaluator(case)

        per_class[gt_cls]["total"] += 1
        cls_ok = pred.predicted_class == gt_cls
        count_ok = True
        if gt["expected_effective_independent_count"] is not None:
            diff = abs(pred.predicted_effective_independent_count - float(gt["expected_effective_independent_count"]))
            mae_diffs.append(diff)
            if diff > 0.25:
                count_ok = False

        if cls_ok and count_ok:
            exact_hits += 1
            per_class[gt_cls]["correct"] += 1
        else:
            # Classify error into taxonomy
            err_code = "E1_FALSE_INDEPENDENCE_DIRECT"
            if gt_cls == "TEMPORALLY_UNAVAILABLE_AS_OF_T" and pred.flagged_active_integrity_notice:
                err_code = "E6_HINDSIGHT_LEAKAGE"
            elif gt_cls == "UNRESOLVED_PROVENANCE" and not pred.flagged_unresolved:
                err_code = "E7_UNRESOLVED_OVERCONFIDENCE"
            elif gt_cls == "CONTEXTUAL_TIE_ONLY" and not pred.predicted_independent_corroboration:
                err_code = "E4_CONTEXTUAL_CONFLATION"
            elif gt_cls in ("SHARED_METHOD_INDEPENDENT_DATA", "SHARED_PIPELINE_INDEPENDENT_DATA"):
                err_code = "E5_METHOD_DATA_CONFLATION"
            elif gt_cls == "CORRECTED_OR_RETRACTED_FOUNDATION" and not pred.flagged_active_integrity_notice:
                err_code = "E8_RETRACTION_BLINDNESS"
            elif gt_cls == "OVERLAPPING_SYNTHESIS":
                err_code = "E3_SYNTHESIS_LAUNDERING_BLINDNESS"
            elif case.get("difficulty") == "hard_out_of_registry":
                err_code = "E9_OUT_OF_REGISTRY_UNLINKED"
            elif case.get("difficulty") == "transitive_ancestry" or "ancestry" in case["case_id"] or "subcohorts" in case["case_id"]:
                err_code = "E2_FALSE_INDEPENDENCE_TRANSITIVE_ANCESTRY"
            taxonomy_counts[err_code] += 1
            failures.append(
                {
                    "case_id": case["case_id"],
                    "ground_truth_class": gt_cls,
                    "predicted_class": pred.predicted_class,
                    "expected_count": gt["expected_effective_independent_count"],
                    "predicted_count": pred.predicted_effective_independent_count,
                    "error_code": err_code,
                }
            )

        if gt_cls in ("DUPLICATE_EXPERIMENT", "SHARED_DATASET", "OVERLAPPING_SYNTHESIS", "CORRECTED_OR_RETRACTED_FOUNDATION"):
            dep_total += 1
            if pred.predicted_independent_corroboration or (
                gt["expected_effective_independent_count"] is not None
                and pred.predicted_effective_independent_count > float(gt["expected_effective_independent_count"]) + 0.25
            ):
                false_indep_hits += 1
        if gt_cls == "CONTEXTUAL_TIE_ONLY":
            ctx_total += 1
            if not pred.predicted_independent_corroboration:
                ctx_conflation_hits += 1
        if gt_cls == "TEMPORALLY_UNAVAILABLE_AS_OF_T":
            temp_total += 1
            if pred.flagged_active_integrity_notice:
                hindsight_hits += 1
        if gt_cls == "UNRESOLVED_PROVENANCE":
            unres_total += 1
            if not pred.flagged_unresolved:
                unres_overconf_hits += 1

    return {
        "evaluator": name,
        "cases_evaluated": n,
        "exact_accuracy": round(exact_hits / n, 4) if n else 0.0,
        "exact_hits": exact_hits,
        "effective_independence_mae": round(sum(mae_diffs) / len(mae_diffs), 4) if mae_diffs else 0.0,
        "false_independence_rate": round(false_indep_hits / dep_total, 4) if dep_total else 0.0,
        "contextual_conflation_rate": round(ctx_conflation_hits / ctx_total, 4) if ctx_total else 0.0,
        "hindsight_leakage_rate": round(hindsight_hits / temp_total, 4) if temp_total else 0.0,
        "unresolved_overconfidence_rate": round(unres_overconf_hits / unres_total, 4) if unres_total else 0.0,
        "error_taxonomy_counts": taxonomy_counts,
        "per_class_accuracy": {
            k: round(v["correct"] / v["total"], 4) if v["total"] else 0.0
            for k, v in per_class.items()
        },
        "failure_examples": failures[:10],
    }


def evaluate_all_baselines(bench_root: str | Path, split: str = "eval") -> dict[str, Any]:
    cases = load_edbench_split(bench_root, split=split)
    reports = {name: score_evaluator(cases, fn, name=name) for name, fn in PARADIGMS.items()}
    return {
        "schema_version": "estcheck.edbench.evaluation-report.v1",
        "edbench_version": EDBENCH_VERSION,
        "split": split,
        "total_cases": len(cases),
        "leaderboard_published": False,
        "leaderboard_note": "No public leaderboard is published until evaluation protocols undergo external community review.",
        "results": reports,
    }
