# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""EstCheck Stable Public Python SDK (v0.8.0+).

Provides a single, documented import surface for external researchers, AI agents,
systematic-review pipelines, and independent verification tools. See
`docs/SDK_COMPATIBILITY.md` for semantic versioning and stability guarantees.

Zero-account, offline-first usage example:
    from estcheck import sdk
    result = sdk.validate_edx_bundle(bundle_dict)
    v02 = sdk.migrate_v01_to_v02(v01_bundle_dict)
    roots = sdk.resolve_root_ancestors("benchmark:swe_bench_verified")
"""

from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import Any

from estcheck import __version__ as SDK_VERSION
from estcheck.aletheia.axioma import (
    AXIOMA_RELATION_TYPES,
    CONTEXTUAL_NON_SUFFICIENT_TYPES,
    CORROBORATION_RELATION_TYPES,
    EPISTEMIC_OBSERVATION_STATES,
    PRIMARY_EPISTEMIC_DEPENDENCE_TYPES,
)
from estcheck.aletheia.axioma.model import (
    DependencyRelation,
    EvidenceIndependenceGraph,
    EvidenceNode,
    FoundationNode,
)
from estcheck.aletheia.edx import (
    EDX_JSONLD_CONTEXT,
    EDX_SCHEMA_ID,
    EDX_SPEC_VERSION,
    EDX_V02_SCHEMA_ID,
    EDX_V02_SPEC_VERSION,
    EDX_V03_SCHEMA_ID,
    EDX_V03_SPEC_VERSION,
    VALID_DERIVATION_KINDS,
    VALID_WITHDRAWAL_TYPES,
    canonical_edx_payload_bytes,
    canonicalize_rfc8785,
    compute_edx_content_sha256,
    export_edx_bundle,
    export_edx_v02_bundle,
    export_edx_v03_bundle,
    export_ro_crate_metadata,
    format_rfc8785_number,
    import_edx_bundle,
    migrate_to_v03,
    migrate_v01_to_v02,
    validate_edx_bundle,
    validate_edx_bytes,
)
from estcheck.aletheia.theorema.ancestry import (
    BENCHMARK_ANCESTRY_DAG,
    DATASET_ANCESTRY_DAG,
    AncestryEdge,
    collapse_origins_to_root_ancestors,
    evaluate_ancestry_compression,
    resolve_root_ancestors,
)
from estcheck.aletheia.theorema.benchmark import (
    BENCHMARK_CLASSES,
    EDBENCH_VERSION,
    ERROR_TAXONOMY,
    PARADIGMS,
    BenchmarkPrediction,
    evaluate_all_baselines,
    generate_edbench_corpus,
    load_edbench_split,
    score_evaluator,
)
from estcheck.cleanroom import export_ledger, verify_export
from estcheck.ledger import Ledger

try:
    from estcheck.aletheia.axioma.assessment import (
        assess_evidence_independence,
        compare_evidence_collections,
        compute_decomposed_replication_independence,
        compute_jackknife_cca,
        compute_kish_effective_count,
        compute_mass_conserving_origin_credit,
        simulate_foundation_perturbation,
    )
    from estcheck.aletheia.axioma.workflows import (
        analyze_bibliography,
        analyze_doi,
        analyze_papers,
        analyze_systematic_review,
        parse_bibliography_file,
    )
    from estcheck.aletheia.praxis.identifiability import (
        compute_nested_partial_identification_bounds,
        construct_observationally_equivalent_pair,
        identifiability_classification_summary,
    )
    from estcheck.aletheia.praxis.models import (
        build_hierarchical_variance_kernel,
        compute_praxis_effective_evidence,
        simulate_praxis_foundation_removal,
    )
    from estcheck.aletheia.praxis.scoring import (
        binary_log_loss,
        brier_score,
        cluster_bootstrap_ci,
        evaluate_interval_predictions,
        selective_risk_coverage,
        winkler_interval_score,
    )
    from estcheck.aletheia.praxis.voi import recommend_next_evidence
except ImportError:  # pragma: no cover - core install without optional [aletheia] extra
    assess_evidence_independence = None  # type: ignore[assignment]
    compare_evidence_collections = None  # type: ignore[assignment]
    compute_decomposed_replication_independence = None  # type: ignore[assignment]
    compute_jackknife_cca = None  # type: ignore[assignment]
    compute_kish_effective_count = None  # type: ignore[assignment]
    compute_mass_conserving_origin_credit = None  # type: ignore[assignment]
    simulate_foundation_perturbation = None  # type: ignore[assignment]
    analyze_bibliography = None  # type: ignore[assignment]
    analyze_doi = None  # type: ignore[assignment]
    analyze_papers = None  # type: ignore[assignment]
    analyze_systematic_review = None  # type: ignore[assignment]
    parse_bibliography_file = None  # type: ignore[assignment]
    compute_nested_partial_identification_bounds = None  # type: ignore[assignment]
    construct_observationally_equivalent_pair = None  # type: ignore[assignment]
    identifiability_classification_summary = None  # type: ignore[assignment]
    build_hierarchical_variance_kernel = None  # type: ignore[assignment]
    compute_praxis_effective_evidence = None  # type: ignore[assignment]
    simulate_praxis_foundation_removal = None  # type: ignore[assignment]
    binary_log_loss = None  # type: ignore[assignment]
    brier_score = None  # type: ignore[assignment]
    cluster_bootstrap_ci = None  # type: ignore[assignment]
    evaluate_interval_predictions = None  # type: ignore[assignment]
    selective_risk_coverage = None  # type: ignore[assignment]
    winkler_interval_score = None  # type: ignore[assignment]
    recommend_next_evidence = None  # type: ignore[assignment]

from estcheck.aletheia.praxis.interop import (
    export_csl_json,
    export_prov_json,
    import_clinicaltrials_studies,
    import_crossref_works,
    import_csl_json,
    import_datacite_records,
    import_prov_json,
)


def import_groove_matrix_csv(
    csv_source: str | Path,
    *,
    graph_id: str = "groove_overlap_matrix",
    claim_context: str = "Systematic-review primary-study overlap matrix imported from GROOVE/RevMan CSV",
) -> dict[str, Any]:
    """Import a GROOVE / RevMan primary-study × systematic-review incidence matrix CSV into EDX v0.2.0.

    Expected CSV shape:
      - First column: primary study identifier (e.g. `Trial_ID`, `Author_Year`, or DOI)
      - Remaining columns: one column per systematic review (values `1`/`x`/`yes`/`true` indicate inclusion)

    Returns a dict containing the `EvidenceIndependenceGraph`, normative `edx_v02_bundle`,
    and leave-one-review-out jackknife `cca` (when `estcheck[aletheia]` is installed).
    """
    if isinstance(csv_source, Path) or (isinstance(csv_source, str) and "\n" not in csv_source and Path(csv_source).exists()):
        text = Path(csv_source).read_text(encoding="utf-8-sig")
    else:
        text = str(csv_source)

    reader = csv.reader(io.StringIO(text.strip()))
    rows = [r for r in reader if any(cell.strip() for cell in r)]
    if len(rows) < 2 or len(rows[0]) < 2:
        raise ValueError("GROOVE/RevMan CSV requires a header row with >=1 review column and >=1 primary-study row")

    review_names = [h.strip() or f"review_{idx}" for idx, h in enumerate(rows[0][1:], start=1)]
    g = EvidenceIndependenceGraph(graph_id=graph_id, claim_context=claim_context)
    review_map: dict[str, set[str]] = {r: set() for r in review_names}

    for rname in review_names:
        g.add_evidence(EvidenceNode(evidence_id=rname, title=rname, study_type="systematic_review"))

    truthy = {"1", "x", "yes", "true", "y", "included"}
    for row in rows[1:]:
        study_id = row[0].strip()
        if not study_id:
            continue
        fid = study_id if ":" in study_id else f"primary_study:{study_id}"
        if fid not in g.foundations:
            g.add_foundation(FoundationNode(foundation_id=fid, foundation_type="primary_study", label=study_id))
        for idx, rname in enumerate(review_names, start=1):
            val = row[idx].strip().lower() if idx < len(row) else ""
            if val in truthy:
                review_map[rname].add(fid)
                g.add_relation(
                    DependencyRelation(
                        source_id=rname,
                        target_id=fid,
                        relation_type="DERIVATIVE_EVIDENCE",
                        epistemic_status="OBSERVED",
                        dependency_strength=1.0,
                        uncertainty=0.0,
                        provenance="groove_revman_matrix_csv",
                    )
                )

    cca_summary = compute_jackknife_cca(review_map) if compute_jackknife_cca is not None else None
    edx_v02 = export_edx_v02_bundle(
        g,
        epistemic_tier="EXPLORATORY",
        graph_completeness="complete",
        extensions={"groove_cca": cca_summary} if cca_summary else None,
    )
    return {
        "reviews_count": len(review_names),
        "unique_primary_studies": len(g.foundations),
        "cca": cca_summary,
        "edx_bundle": edx_v02,
    }


__all__ = [
    "AXIOMA_RELATION_TYPES",
    "AncestryEdge",
    "BENCHMARK_ANCESTRY_DAG",
    "BENCHMARK_CLASSES",
    "BenchmarkPrediction",
    "CONTEXTUAL_NON_SUFFICIENT_TYPES",
    "CORROBORATION_RELATION_TYPES",
    "DATASET_ANCESTRY_DAG",
    "DependencyRelation",
    "EDBENCH_VERSION",
    "EDX_JSONLD_CONTEXT",
    "EDX_SCHEMA_ID",
    "EDX_SPEC_VERSION",
    "EDX_V02_SCHEMA_ID",
    "EDX_V02_SPEC_VERSION",
    "EDX_V03_SCHEMA_ID",
    "EDX_V03_SPEC_VERSION",
    "EPISTEMIC_OBSERVATION_STATES",
    "ERROR_TAXONOMY",
    "EvidenceIndependenceGraph",
    "EvidenceNode",
    "FoundationNode",
    "Ledger",
    "PARADIGMS",
    "PRIMARY_EPISTEMIC_DEPENDENCE_TYPES",
    "SDK_VERSION",
    "VALID_DERIVATION_KINDS",
    "VALID_WITHDRAWAL_TYPES",
    "analyze_bibliography",
    "analyze_doi",
    "analyze_papers",
    "analyze_systematic_review",
    "assess_evidence_independence",
    "binary_log_loss",
    "brier_score",
    "build_hierarchical_variance_kernel",
    "canonical_edx_payload_bytes",
    "canonicalize_rfc8785",
    "cluster_bootstrap_ci",
    "collapse_origins_to_root_ancestors",
    "compare_evidence_collections",
    "compute_decomposed_replication_independence",
    "compute_edx_content_sha256",
    "compute_jackknife_cca",
    "compute_kish_effective_count",
    "compute_mass_conserving_origin_credit",
    "compute_nested_partial_identification_bounds",
    "compute_praxis_effective_evidence",
    "construct_observationally_equivalent_pair",
    "evaluate_all_baselines",
    "evaluate_ancestry_compression",
    "evaluate_interval_predictions",
    "export_csl_json",
    "export_edx_bundle",
    "export_edx_v02_bundle",
    "export_edx_v03_bundle",
    "export_ledger",
    "export_prov_json",
    "export_ro_crate_metadata",
    "format_rfc8785_number",
    "generate_edbench_corpus",
    "identifiability_classification_summary",
    "import_clinicaltrials_studies",
    "import_crossref_works",
    "import_csl_json",
    "import_datacite_records",
    "import_edx_bundle",
    "import_groove_matrix_csv",
    "import_prov_json",
    "load_edbench_split",
    "migrate_to_v03",
    "migrate_v01_to_v02",
    "parse_bibliography_file",
    "recommend_next_evidence",
    "resolve_root_ancestors",
    "score_evaluator",
    "selective_risk_coverage",
    "simulate_foundation_perturbation",
    "simulate_praxis_foundation_removal",
    "validate_edx_bundle",
    "validate_edx_bytes",
    "verify_export",
    "winkler_interval_score",
]
