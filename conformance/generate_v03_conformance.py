#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Generate and cross-validate the EDX v0.3.0 conformance corpus (260+ fixtures)
plus 200-trial property-based differential fuzzing across Python, JavaScript, and Go.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import random
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from estcheck.aletheia.edx import (
    EDX_V03_SCHEMA_ID,
    VALID_DERIVATION_KINDS,
    VALID_WITHDRAWAL_TYPES,
    compute_edx_content_sha256,
    migrate_to_v03,
    validate_edx_bytes,
)

SUITE_DIR = REPO_ROOT / "conformance" / "edx-v0.3"
V02_SUITE_DIR = REPO_ROOT / "conformance" / "edx-v0.2"


def _base_v03(bundle_id: str = "urn:edx:v03:base") -> dict[str, Any]:
    return {
        "@context": {
            "prov": "http://www.w3.org/ns/prov#",
            "edx": "https://estcheck.com/ns/edx/v0.3#",
            "cito": "http://purl.org/spar/cito/",
            "datacite": "http://purl.org/spar/datacite/",
        },
        "$schema": EDX_V03_SCHEMA_ID,
        "edx_version": "0.3.0",
        "min_compatible_reader": "0.3.0",
        "id": bundle_id,
        "type": ["prov:Bundle", "edx:EvidenceDependencyBundle"],
        "created_at": "2026-12-26T00:00:00Z",
        "license": "CC0-1.0",
        "epistemic_tier": "VALIDATED",
        "graph_completeness": "complete",
        "claim_context": "EDX v0.3.0 conformance fixture",
        "epistemic_contract": {
            "is_universal_truth_score": False,
            "is_misconduct_determination": False,
            "dependency_equated_with_invalidity": False,
            "contextual_ties_non_sufficient": True,
        },
        "evidence_items": [
            {"evidence_id": "doi:10.1000/study1", "title": "Primary Cohort Study 1", "pub_year": 2024},
            {"evidence_id": "doi:10.1000/study2", "title": "Primary Cohort Study 2", "pub_year": 2025},
        ],
        "foundations": [
            {"foundation_id": "cohort:uk_biobank", "foundation_type": "cohort", "label": "UK Biobank"},
        ],
        "relations": [
            {
                "relation_id": "rel:0001",
                "source_id": "doi:10.1000/study1",
                "target_id": "cohort:uk_biobank",
                "relation_type": "SHARED_COHORT",
                "epistemic_status": "OBSERVED",
                "dependency_strength": 1.0,
                "uncertainty": 0.0,
                "provenance": "pmc_jats_xml",
                "observed_at": "2026-12-26T00:00:00Z",
                "valid_from": 2024,
                "valid_to": 2025,
                "valid_from_date": "2024-01-15",
                "valid_to_date": "2025-06-30",
            }
        ],
        "ancestry_edges": [],
        "withdrawals": [],
        "retractions": [],
        "corrections": [],
    }


def _seal(doc: dict[str, Any], *, canonicalization: str = "rfc8785-jcs", sha_override: str | None = None) -> dict[str, Any]:
    out = copy.deepcopy(doc)
    out.pop("integrity", None)
    sha = sha_override if sha_override is not None else compute_edx_content_sha256(out)
    out["integrity"] = {
        "canonicalization": canonicalization,
        "content_sha256": sha,
        "estcheck_ledger_commitment": None,
    }
    return out


def _to_bytes(doc: Any) -> bytes:
    return (json.dumps(doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def build_all_fixtures() -> list[tuple[str, str, bool, list[str], bytes, str]]:
    cases: list[tuple[str, str, bool, list[str], bytes, str]] = []

    def add_doc(slug: str, cat: str, ok: bool, codes: list[str], doc: Any, desc: str = "") -> None:
        idx = len(cases) + 1
        fname = f"{idx:03d}_{slug}.edx.json"
        cases.append((fname, cat, ok, sorted(codes), _to_bytes(doc), desc or slug))

    def add_raw(slug: str, cat: str, ok: bool, codes: list[str], raw: bytes, desc: str = "") -> None:
        idx = len(cases) + 1
        fname = f"{idx:03d}_{slug}.edx.json"
        cases.append((fname, cat, ok, sorted(codes), raw, desc or slug))

    # =========================================================================
    # 1. valid_minimal (16 fixtures)
    # =========================================================================
    add_doc("valid_minimal_v03", "valid_minimal", True, [], _seal(_base_v03("urn:edx:v03:001")))

    d = _base_v03("urn:edx:v03:002")
    d["min_compatible_reader"] = "0.2.0"
    add_doc("valid_v03_min_reader_020", "valid_minimal", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:003")
    d["evidence_items"] = []
    d["foundations"] = []
    d["relations"] = []
    add_doc("valid_v03_empty_graph", "valid_minimal", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:004")
    d["graph_completeness"] = "partial_snapshot"
    d["scope_boundary"] = {"source_corpus": "Europe PMC", "as_of_date": "2026-12-26", "unobserved_scope_note": "Full text only"}
    add_doc("valid_v03_partial_snapshot", "valid_minimal", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:005")
    d["graph_completeness"] = "delta_patch"
    add_doc("valid_v03_delta_patch", "valid_minimal", True, [], _seal(d))

    for pred in ("cito:usesDataFrom", "cito:citesAsEvidence", "cito:extends", "cito:critiques", "cito:confirms"):
        d = _base_v03(f"urn:edx:v03:cito:{pred.split(':')[1]}")
        d["relations"][0]["cito_predicate"] = pred
        add_doc(f"valid_v03_{pred.replace(':', '_')}", "valid_minimal", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:011")
    d["withdrawals"] = [
        {"target_id": "doi:10.1000/study1", "notice_type": "retraction", "disclosed_at": "2026-01-15", "reason": "Confirmed data fabrication"}
    ]
    add_doc("valid_v03_withdrawal_retraction", "valid_minimal", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:012")
    d["withdrawals"] = [
        {"target_id": "cohort:uk_biobank", "notice_type": "correction", "disclosed_at": "2026-03-01"}
    ]
    add_doc("valid_v03_withdrawal_foundation_correction", "valid_minimal", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:013")
    d["missingness_bounds"] = {
        "unresolved_evidence_count": 3,
        "unobserved_edge_rate_upper": 0.25,
        "mnar_delta": 0.5,
        "effective_diversity_interval": [1.4, 4.2],
    }
    add_doc("valid_v03_missingness_bounds", "valid_minimal", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:014")
    d["custom_relation_vocabularies"] = [
        {"relation_type": "genomics:SHARED_GWAS_SUMSTATS", "epistemic_category": "primary_epistemic", "definition_uri": "https://example.org/vocab/gwas-sumstats"}
    ]
    d["relations"][0]["relation_type"] = "genomics:SHARED_GWAS_SUMSTATS"
    add_doc("valid_v03_custom_vocab", "valid_minimal", True, [], _seal(d))

    v02_doc = json.loads((V02_SUITE_DIR / "01_valid_v02_minimal.edx.json").read_text(encoding="utf-8"))
    add_doc("valid_backward_compat_v02", "valid_minimal", True, [], v02_doc)

    v01_doc = json.loads((V02_SUITE_DIR / "07_valid_v01_backward_compat.edx.json").read_text(encoding="utf-8"))
    add_doc("valid_backward_compat_v01", "valid_minimal", True, [], v01_doc)

    # =========================================================================
    # 2. complex_dependency_graphs (20 fixtures)
    # =========================================================================
    d = _base_v03("urn:edx:v03:dag_diamond")
    d["foundations"] = [
        {"foundation_id": "bench:d", "foundation_type": "benchmark", "label": "Root Benchmark"},
        {"foundation_id": "bench:b", "foundation_type": "benchmark", "label": "Derived B"},
        {"foundation_id": "bench:c", "foundation_type": "benchmark", "label": "Derived C"},
        {"foundation_id": "bench:a", "foundation_type": "benchmark", "label": "Composite A"},
    ]
    d["relations"][0]["target_id"] = "bench:a"
    d["ancestry_edges"] = [
        {"edge_id": "anc:1", "child_foundation_id": "bench:a", "parent_foundation_id": "bench:b", "derivation_kind": "derived_summary", "overlap_weight": 0.5},
        {"edge_id": "anc:2", "child_foundation_id": "bench:a", "parent_foundation_id": "bench:c", "derivation_kind": "derived_summary", "overlap_weight": 0.5},
        {"edge_id": "anc:3", "child_foundation_id": "bench:b", "parent_foundation_id": "bench:d", "derivation_kind": "item_subset", "overlap_weight": 1.0},
        {"edge_id": "anc:4", "child_foundation_id": "bench:c", "parent_foundation_id": "bench:d", "derivation_kind": "reannotated_subset", "overlap_weight": 0.8},
    ]
    add_doc("valid_dag_diamond", "complex_dependency_graphs", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:dag_10hop")
    d["foundations"] = [{"foundation_id": f"ds:n{i}", "foundation_type": "dataset", "label": f"Node {i}"} for i in range(11)]
    d["relations"][0]["target_id"] = "ds:n10"
    d["ancestry_edges"] = [
        {"edge_id": f"anc:hop{i}", "child_foundation_id": f"ds:n{i + 1}", "parent_foundation_id": f"ds:n{i}", "derivation_kind": "filtered_corpus", "overlap_weight": 0.9}
        for i in range(10)
    ]
    add_doc("valid_dag_10hop_chain", "complex_dependency_graphs", True, [], _seal(d))

    # All 7 derivation_kind values
    d = _base_v03("urn:edx:v03:all_7_derivation_kinds")
    dk_list = sorted(VALID_DERIVATION_KINDS)
    d["foundations"] = [{"foundation_id": "root:0", "foundation_type": "dataset", "label": "Root"}] + [
        {"foundation_id": f"child:{i}", "foundation_type": "dataset", "label": dk} for i, dk in enumerate(dk_list, 1)
    ]
    d["relations"][0]["target_id"] = "child:1"
    d["ancestry_edges"] = [
        {"edge_id": f"e:{i}", "child_foundation_id": f"child:{i}", "parent_foundation_id": "root:0", "derivation_kind": dk, "overlap_weight": 0.75}
        for i, dk in enumerate(dk_list, 1)
    ]
    add_doc("valid_all_7_derivation_kinds", "complex_dependency_graphs", True, [], _seal(d))

    # Surgisphere exact May 22 -> June 4 2020 sub-year ISO-8601 fixture
    d = _base_v03("urn:edx:v03:surgisphere_iso_dates")
    d["evidence_items"] = [
        {"evidence_id": "doi:10.1016/S0140-6736(20)31180-6", "title": "Mehra et al. Lancet 2020 (Retracted)", "pub_year": 2020},
        {"evidence_id": "doi:10.1000/pre_notice_2020_05_29", "title": "Pre-retraction commentary", "pub_year": 2020},
        {"evidence_id": "doi:10.1000/post_notice_2020_07_10", "title": "Post-retraction review", "pub_year": 2020},
    ]
    d["foundations"] = [{"foundation_id": "cohort:surgisphere_db", "foundation_type": "cohort", "label": "Surgisphere Hospital Database"}]
    d["relations"] = [
        {
            "relation_id": "rel:s1", "source_id": "doi:10.1016/S0140-6736(20)31180-6", "target_id": "cohort:surgisphere_db",
            "relation_type": "SHARED_COHORT", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0,
            "provenance": "retraction_watch", "valid_from": 2020, "valid_to": 2020, "valid_from_date": "2020-05-22", "valid_to_date": "2020-06-04",
        },
        {
            "relation_id": "rel:s2", "source_id": "doi:10.1000/pre_notice_2020_05_29", "target_id": "doi:10.1016/S0140-6736(20)31180-6",
            "relation_type": "RETRACTION_DEPENDENCY", "epistemic_status": "OBSERVED", "dependency_strength": 0.9, "uncertainty": 0.1,
            "provenance": "crossref", "valid_from_date": "2020-05-29", "valid_to_date": "2020-06-04",
        },
        {
            "relation_id": "rel:s3", "source_id": "doi:10.1000/post_notice_2020_07_10", "target_id": "doi:10.1016/S0140-6736(20)31180-6",
            "relation_type": "RETRACTION_DEPENDENCY", "epistemic_status": "OBSERVED", "dependency_strength": 0.2, "uncertainty": 0.1,
            "provenance": "crossref", "cito_predicate": "cito:critiques", "valid_from_date": "2020-07-10",
        },
    ]
    d["withdrawals"] = [{"target_id": "doi:10.1016/S0140-6736(20)31180-6", "notice_type": "retraction", "disclosed_at": "2020-06-04"}]
    add_doc("valid_surgisphere_iso_dates", "complex_dependency_graphs", True, [], _seal(d))

    # All 17 core relation types
    all_core_rels = [
        ("SHARED_DATASET", "primary_epistemic"), ("SHARED_COHORT", "primary_epistemic"),
        ("SHARED_EXPERIMENTAL_INFRASTRUCTURE", "primary_epistemic"), ("SHARED_ANALYTICAL_PIPELINE", "primary_epistemic"),
        ("REUSED_METHOD_ASSUMPTION", "primary_epistemic"), ("REUSED_BENCHMARK", "primary_epistemic"),
        ("SHARED_FOUNDATIONAL_REF", "primary_epistemic"), ("DERIVATIVE_EVIDENCE", "primary_epistemic"),
        ("CIRCULAR_SUPPORT", "primary_epistemic"), ("RETRACTION_DEPENDENCY", "primary_epistemic"),
        ("CORRECTION_DEPENDENCY", "primary_epistemic"), ("SHARED_FUNDING", "contextual_non_sufficient"),
        ("SHARED_INSTITUTIONAL_LINEAGE", "contextual_non_sufficient"), ("SHARED_AUTHORSHIP", "contextual_non_sufficient"),
        ("DIRECT_REPLICATION", "corroboration"), ("CONCEPTUAL_REPLICATION", "corroboration"),
        ("INDEPENDENT_CORROBORATION", "corroboration"),
    ]
    d = _base_v03("urn:edx:v03:all_17_core_relations")
    d["relations"] = [
        {
            "relation_id": f"rel:core_{i:02d}", "source_id": "doi:10.1000/study1",
            "target_id": "cohort:uk_biobank" if cat != "corroboration" else "doi:10.1000/study2",
            "relation_type": rtype, "epistemic_category": cat, "epistemic_status": "OBSERVED",
            "dependency_strength": 0.75, "uncertainty": 0.15, "provenance": "audit",
        }
        for i, (rtype, cat) in enumerate(all_core_rels, 1)
    ]
    add_doc("valid_all_17_core_relations", "complex_dependency_graphs", True, [], _seal(d))

    for ctype, rstate in (
        ("epistemic_contradiction", "open_dispute"),
        ("strength_divergence", "superseded"),
        ("identity_ambiguity", "adjudicated"),
        ("temporal_discrepancy", "open_dispute"),
    ):
        d = _base_v03(f"urn:edx:v03:conflict_{ctype}")
        d["relations"].append({
            "relation_id": "rel:0002", "source_id": "doi:10.1000/study1", "target_id": "doi:10.1000/study2",
            "relation_type": "INDEPENDENT_CORROBORATION", "epistemic_status": "INFERRED",
            "dependency_strength": 0.2, "uncertainty": 0.4, "provenance": "alt_extractor",
        })
        d["conflicts"] = [{"conflict_id": f"conf:{ctype}", "relation_ids": ["rel:0001", "rel:0002"], "conflict_type": ctype, "resolution_state": rstate}]
        add_doc(f"valid_conflict_{ctype}", "complex_dependency_graphs", True, [], _seal(d))

    for wtype in sorted(VALID_WITHDRAWAL_TYPES):
        d = _base_v03(f"urn:edx:v03:wd_{wtype}")
        d["withdrawals"] = [{"target_id": "doi:10.1000/study1", "notice_type": wtype, "disclosed_at": "2026-05-01"}]
        add_doc(f"valid_withdrawal_{wtype}", "complex_dependency_graphs", True, [], _seal(d))

    # Migrations
    add_doc("valid_migrated_v01_to_v03", "complex_dependency_graphs", True, [], migrate_to_v03(v01_doc))
    add_doc("valid_migrated_v02_to_v03", "complex_dependency_graphs", True, [], migrate_to_v03(v02_doc))

    # Wide 20x5 bipartite
    d = _base_v03("urn:edx:v03:wide_bipartite_20x5")
    d["evidence_items"] = [{"evidence_id": f"openalex:W{1000 + i}", "title": f"Study {i}", "pub_year": 2020 + (i % 6)} for i in range(20)]
    d["foundations"] = [{"foundation_id": f"dataset:d{j}", "foundation_type": "dataset", "label": f"Dataset {j}"} for j in range(5)]
    d["relations"] = [
        {
            "relation_id": f"rel:{i}_{j}", "source_id": f"openalex:W{1000 + i}", "target_id": f"dataset:d{j}",
            "relation_type": "SHARED_DATASET", "epistemic_status": "OBSERVED" if (i + j) % 2 == 0 else "INFERRED",
            "dependency_strength": round(0.2 + 0.15 * j, 4), "uncertainty": round(0.05 * j, 4), "provenance": "bulk_snapshot",
        }
        for i in range(20) for j in range(5) if (i + j) % 3 == 0
    ]
    add_doc("valid_wide_bipartite_20x5", "complex_dependency_graphs", True, [], _seal(d))

    # Multilayer + ancestry + contextual + withdrawal
    d = _base_v03("urn:edx:v03:full_multilayer")
    d["foundations"].append({"foundation_id": "fund:nih_r01", "foundation_type": "funding_program", "label": "NIH R01"})
    d["foundations"].append({"foundation_id": "cohort:biobank_root", "foundation_type": "cohort", "label": "Biobank Parent"})
    d["relations"].append({
        "relation_id": "rel:ctx1", "source_id": "doi:10.1000/study2", "target_id": "fund:nih_r01",
        "relation_type": "SHARED_FUNDING", "epistemic_category": "contextual_non_sufficient",
        "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "nih_reporter",
    })
    d["ancestry_edges"] = [{"edge_id": "anc:bb", "child_foundation_id": "cohort:uk_biobank", "parent_foundation_id": "cohort:biobank_root", "derivation_kind": "partial_cohort_overlap", "overlap_weight": 0.65}]
    d["withdrawals"] = [{"target_id": "doi:10.1000/study2", "notice_type": "correction", "disclosed_at": "2026-04-12"}]
    add_doc("valid_full_multilayer", "complex_dependency_graphs", True, [], _seal(d))

    # Evidence-to-evidence + shared harness ancestry + multi-withdrawals
    d = _base_v03("urn:edx:v03:e2e_derivation")
    d["relations"].append({
        "relation_id": "rel:e2e", "source_id": "doi:10.1000/study2", "target_id": "doi:10.1000/study1",
        "relation_type": "DERIVATIVE_EVIDENCE", "epistemic_status": "OBSERVED", "dependency_strength": 0.85, "uncertainty": 0.1, "provenance": "citation_context",
    })
    add_doc("valid_e2e_derivation", "complex_dependency_graphs", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:multi_withdrawals")
    d["withdrawals"] = [
        {"target_id": "doi:10.1000/study1", "notice_type": "expression_of_concern", "disclosed_at": "2025-02-10"},
        {"target_id": "doi:10.1000/study1", "notice_type": "retraction", "disclosed_at": "2025-09-18"},
    ]
    add_doc("valid_multi_withdrawals_escalation", "complex_dependency_graphs", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:shared_ontology_ancestry")
    d["foundations"].append({"foundation_id": "bench:parent_ont", "foundation_type": "benchmark", "label": "Parent"})
    d["ancestry_edges"] = [{"edge_id": "anc:ont", "child_foundation_id": "cohort:uk_biobank", "parent_foundation_id": "bench:parent_ont", "derivation_kind": "shared_ontology_only", "overlap_weight": 0.0, "observed_at": "2026-12-26T01:02:03Z"}]
    add_doc("valid_ancestry_zero_weight_with_observed_at", "complex_dependency_graphs", True, [], _seal(d))

    # =========================================================================
    # 3. invalid_identifiers (18 fixtures)
    # =========================================================================
    add_doc("invalid_id_space_root", "invalid_identifiers", False, ["INVALID_IDENTIFIER"], _seal(_base_v03("urn:edx: bad space")))
    add_doc("invalid_id_tab_root", "invalid_identifiers", False, ["INVALID_IDENTIFIER"], _seal(_base_v03("urn:edx:tab\tid")))
    add_doc("invalid_id_newline_root", "invalid_identifiers", False, ["INVALID_IDENTIFIER"], _seal(_base_v03("urn:edx:nl\nid")))
    add_doc("invalid_id_nul_root", "invalid_identifiers", False, ["INVALID_IDENTIFIER"], _seal(_base_v03("urn:edx:nul\x00id")))
    add_doc("invalid_id_del_root", "invalid_identifiers", False, ["INVALID_IDENTIFIER"], _seal(_base_v03("urn:edx:del\x7fid")))
    add_doc("valid_id_exact_512_chars", "invalid_identifiers", True, [], _seal(_base_v03("u" * 512)))
    add_doc("invalid_id_513_chars", "invalid_identifiers", False, ["INVALID_IDENTIFIER"], _seal(_base_v03("u" * 513)))

    d = _base_v03("urn:edx:v03:ev_space")
    d["evidence_items"][1]["evidence_id"] = "doi:10.1000/bad space"
    add_doc("invalid_evidence_id_space", "invalid_identifiers", False, ["INVALID_IDENTIFIER"], _seal(d))

    d = _base_v03("urn:edx:v03:fn_tab")
    d["foundations"].append({"foundation_id": "cohort:bad\tid", "foundation_type": "cohort", "label": "Bad"})
    add_doc("invalid_foundation_id_tab", "invalid_identifiers", False, ["INVALID_IDENTIFIER"], _seal(d))

    d = _base_v03("urn:edx:v03:rel_space")
    d["relations"][0]["relation_id"] = "rel:bad space"
    add_doc("invalid_relation_id_space", "invalid_identifiers", False, ["INVALID_IDENTIFIER"], _seal(d))

    d = _base_v03("urn:edx:v03:edge_space")
    d["foundations"].append({"foundation_id": "cohort:p", "foundation_type": "cohort", "label": "P"})
    d["ancestry_edges"] = [{"edge_id": "edge:bad space", "child_foundation_id": "cohort:uk_biobank", "parent_foundation_id": "cohort:p", "derivation_kind": "item_subset", "overlap_weight": 0.5}]
    add_doc("invalid_ancestry_edge_id_space", "invalid_identifiers", False, ["INVALID_IDENTIFIER"], _seal(d))

    d = _base_v03("urn:edx:v03:dangling_src")
    d["relations"][0]["source_id"] = "doi:10.1000/ghost"
    add_doc("invalid_dangling_relation_source", "invalid_identifiers", False, ["DANGLING_REFERENCE"], _seal(d))

    d = _base_v03("urn:edx:v03:dangling_tgt")
    d["relations"][0]["target_id"] = "cohort:nonexistent"
    add_doc("invalid_dangling_relation_target", "invalid_identifiers", False, ["DANGLING_REFERENCE"], _seal(d))

    d = _base_v03("urn:edx:v03:dangling_anc_child")
    d["ancestry_edges"] = [{"edge_id": "a1", "child_foundation_id": "cohort:missing", "parent_foundation_id": "cohort:uk_biobank", "derivation_kind": "item_subset", "overlap_weight": 1.0}]
    add_doc("invalid_dangling_ancestry_child", "invalid_identifiers", False, ["DANGLING_REFERENCE"], _seal(d))

    d = _base_v03("urn:edx:v03:dangling_anc_parent")
    d["ancestry_edges"] = [{"edge_id": "a1", "child_foundation_id": "cohort:uk_biobank", "parent_foundation_id": "cohort:missing", "derivation_kind": "item_subset", "overlap_weight": 1.0}]
    add_doc("invalid_dangling_ancestry_parent", "invalid_identifiers", False, ["DANGLING_REFERENCE"], _seal(d))

    d = _base_v03("urn:edx:v03:dangling_withdrawal")
    d["withdrawals"] = [{"target_id": "doi:10.1000/missing", "notice_type": "retraction", "disclosed_at": "2026-01-01"}]
    add_doc("invalid_dangling_withdrawal_target", "invalid_identifiers", False, ["DANGLING_REFERENCE"], _seal(d))

    d = _base_v03("urn:edx:v03:dangling_conflict")
    d["conflicts"] = [{"conflict_id": "c1", "relation_ids": ["rel:0001", "rel:ghost"], "conflict_type": "epistemic_contradiction", "resolution_state": "open_dispute"}]
    add_doc("invalid_dangling_conflict_rel", "invalid_identifiers", False, ["DANGLING_REFERENCE"], _seal(d))

    d = _base_v03("urn:edx:v03:ns_collision")
    d["foundations"].append({"foundation_id": "doi:10.1000/study1", "foundation_type": "study", "label": "Collision"})
    add_doc("invalid_node_namespace_collision", "invalid_identifiers", False, ["NODE_NAMESPACE_COLLISION"], _seal(d))

    # =========================================================================
    # 4. malformed_relations (20 fixtures)
    # =========================================================================
    d = _base_v03("urn:edx:v03:undeclared_rel")
    d["relations"][0]["relation_type"] = "custom:UNDECLARED_REL"
    add_doc("invalid_undeclared_custom_rel", "malformed_relations", False, ["INVALID_RELATION_TYPE"], _seal(d))

    d = _base_v03("urn:edx:v03:bad_vocab_syntax")
    d["custom_relation_vocabularies"] = [{"relation_type": "BadPrefix:lower", "epistemic_category": "primary_epistemic", "definition_uri": "https://example.org"}]
    add_doc("invalid_custom_vocab_syntax", "malformed_relations", False, ["INVALID_CUSTOM_VOCAB"], _seal(d))

    d = _base_v03("urn:edx:v03:vocab_no_uri")
    d["custom_relation_vocabularies"] = [{"relation_type": "bio:SHARED_CELL_LINE", "epistemic_category": "primary_epistemic"}]
    add_doc("invalid_custom_vocab_missing_uri", "malformed_relations", False, ["INVALID_CUSTOM_VOCAB"], _seal(d))

    d = _base_v03("urn:edx:v03:vocab_bad_cat")
    d["custom_relation_vocabularies"] = [{"relation_type": "bio:SHARED_CELL_LINE", "epistemic_category": "unknown_cat", "definition_uri": "https://example.org"}]
    add_doc("invalid_custom_vocab_category", "malformed_relations", False, ["INVALID_CUSTOM_VOCAB"], _seal(d))

    d = _base_v03("urn:edx:v03:bad_status")
    d["relations"][0]["epistemic_status"] = "PROVEN"
    add_doc("invalid_epistemic_status", "malformed_relations", False, ["INVALID_EPISTEMIC_STATUS"], _seal(d))

    d = _base_v03("urn:edx:v03:ctx_as_primary")
    d["relations"][0]["relation_type"] = "SHARED_FUNDING"
    d["relations"][0]["epistemic_category"] = "primary_epistemic"
    add_doc("invalid_contextual_marked_primary", "malformed_relations", False, ["INVALID_CONTRACT"], _seal(d))

    d = _base_v03("urn:edx:v03:ctx_authorship_primary")
    d["relations"][0]["relation_type"] = "SHARED_AUTHORSHIP"
    d["relations"][0]["epistemic_category"] = "primary_epistemic"
    add_doc("invalid_authorship_marked_primary", "malformed_relations", False, ["INVALID_CONTRACT"], _seal(d))

    for field, bad_val in (
        ("contextual_ties_non_sufficient", False),
        ("is_universal_truth_score", True),
        ("is_misconduct_determination", True),
        ("dependency_equated_with_invalidity", True),
    ):
        d = _base_v03(f"urn:edx:v03:contract_{field}")
        d["epistemic_contract"][field] = bad_val
        add_doc(f"invalid_contract_{field}", "malformed_relations", False, ["INVALID_CONTRACT"], _seal(d))

    d = _base_v03("urn:edx:v03:bad_cito")
    d["relations"][0]["cito_predicate"] = "usesDataFrom"
    add_doc("invalid_cito_no_prefix", "malformed_relations", False, ["INVALID_CITO_PREDICATE"], _seal(d))

    d = _base_v03("urn:edx:v03:bad_cito_chars")
    d["relations"][0]["cito_predicate"] = "cito:uses data!"
    add_doc("invalid_cito_whitespace", "malformed_relations", False, ["INVALID_CITO_PREDICATE"], _seal(d))

    d = _base_v03("urn:edx:v03:bad_anc_dk")
    d["foundations"].append({"foundation_id": "cohort:p", "foundation_type": "cohort", "label": "P"})
    d["ancestry_edges"] = [{"edge_id": "a1", "child_foundation_id": "cohort:uk_biobank", "parent_foundation_id": "cohort:p", "derivation_kind": "unknown_kind", "overlap_weight": 0.5}]
    add_doc("invalid_ancestry_derivation_kind", "malformed_relations", False, ["INVALID_ANCESTRY_EDGE"], _seal(d))

    d = _base_v03("urn:edx:v03:bad_anc_weight")
    d["foundations"].append({"foundation_id": "cohort:p", "foundation_type": "cohort", "label": "P"})
    d["ancestry_edges"] = [{"edge_id": "a1", "child_foundation_id": "cohort:uk_biobank", "parent_foundation_id": "cohort:p", "derivation_kind": "item_subset", "overlap_weight": 1.5}]
    add_doc("invalid_ancestry_overlap_weight", "malformed_relations", False, ["INVALID_ANCESTRY_EDGE"], _seal(d))

    d = _base_v03("urn:edx:v03:bad_wd_type")
    d["withdrawals"] = [{"target_id": "doi:10.1000/study1", "notice_type": "rumor", "disclosed_at": "2026-01-01"}]
    add_doc("invalid_withdrawal_notice_type", "malformed_relations", False, ["INVALID_WITHDRAWAL"], _seal(d))

    d = _base_v03("urn:edx:v03:bad_wd_missing_date")
    d["withdrawals"] = [{"target_id": "doi:10.1000/study1", "notice_type": "retraction"}]
    add_doc("invalid_withdrawal_missing_date", "malformed_relations", False, ["INVALID_WITHDRAWAL"], _seal(d))

    d = _base_v03("urn:edx:v03:bad_completeness")
    d["graph_completeness"] = "roughly_complete"
    add_doc("invalid_graph_completeness", "malformed_relations", False, ["INVALID_COMPLETENESS"], _seal(d))

    d = _base_v03("urn:edx:v03:bad_conflict_type")
    d["relations"].append({"relation_id": "rel:0002", "source_id": "doi:10.1000/study2", "target_id": "cohort:uk_biobank", "relation_type": "SHARED_COHORT", "epistemic_status": "OBSERVED", "dependency_strength": 0.5, "uncertainty": 0.1, "provenance": "x"})
    d["conflicts"] = [{"conflict_id": "c1", "relation_ids": ["rel:0001", "rel:0002"], "conflict_type": "bad_type", "resolution_state": "open_dispute"}]
    add_doc("invalid_conflict_type", "malformed_relations", False, ["INVALID_CONFLICT"], _seal(d))

    d = _base_v03("urn:edx:v03:bad_conflict_single_rel")
    d["conflicts"] = [{"conflict_id": "c1", "relation_ids": ["rel:0001"], "conflict_type": "epistemic_contradiction", "resolution_state": "open_dispute"}]
    add_doc("invalid_conflict_fewer_than_2_rels", "malformed_relations", False, ["INVALID_CONFLICT"], _seal(d))

    # =========================================================================
    # 5. duplicate_nodes (14 fixtures)
    # =========================================================================
    d = _base_v03("urn:edx:v03:dup_ev")
    d["evidence_items"].append({"evidence_id": "doi:10.1000/study1", "title": "Duplicate", "pub_year": 2024})
    add_doc("invalid_duplicate_evidence_id", "duplicate_nodes", False, ["DUPLICATE_ID"], _seal(d))

    d = _base_v03("urn:edx:v03:dup_fn")
    d["foundations"].append({"foundation_id": "cohort:uk_biobank", "foundation_type": "cohort", "label": "Dup"})
    add_doc("invalid_duplicate_foundation_id", "duplicate_nodes", False, ["DUPLICATE_ID"], _seal(d))

    d = _base_v03("urn:edx:v03:dup_rel")
    d["relations"].append(copy.deepcopy(d["relations"][0]))
    add_doc("invalid_duplicate_relation_id", "duplicate_nodes", False, ["DUPLICATE_ID"], _seal(d))

    d = _base_v03("urn:edx:v03:dup_anc")
    d["foundations"].append({"foundation_id": "cohort:p", "foundation_type": "cohort", "label": "P"})
    d["ancestry_edges"] = [
        {"edge_id": "anc:dup", "child_foundation_id": "cohort:uk_biobank", "parent_foundation_id": "cohort:p", "derivation_kind": "item_subset", "overlap_weight": 0.9},
        {"edge_id": "anc:dup", "child_foundation_id": "cohort:uk_biobank", "parent_foundation_id": "cohort:p", "derivation_kind": "filtered_corpus", "overlap_weight": 0.5},
    ]
    add_doc("invalid_duplicate_ancestry_edge_id", "duplicate_nodes", False, ["DUPLICATE_ID"], _seal(d))

    add_raw("invalid_dup_json_key_root", "duplicate_nodes", False, ["DUPLICATE_JSON_KEY"], b'{"edx_version":"0.3.0","edx_version":"0.3.0","id":"urn:x"}\n')
    add_raw("invalid_dup_json_key_integrity", "duplicate_nodes", False, ["DUPLICATE_JSON_KEY"], b'{"edx_version":"0.3.0","integrity":{"content_sha256":"a","content_sha256":"b"}}\n')
    add_raw("invalid_dup_json_key_nested_ext", "duplicate_nodes", False, ["DUPLICATE_JSON_KEY"], b'{"edx_version":"0.3.0","extensions":{"k":1,"k":2}}\n')
    add_raw("invalid_dup_json_key_inside_array", "duplicate_nodes", False, ["DUPLICATE_JSON_KEY"], b'{"edx_version":"0.3.0","evidence_items":[{"evidence_id":"a","evidence_id":"b"}]}\n')
    add_raw("invalid_dup_json_key_unicode_escape", "duplicate_nodes", False, ["DUPLICATE_JSON_KEY"], b'{"edx_version":"0.3.0","extensions":{"a":1,"\\u0061":2}}\n')
    add_raw("invalid_dup_json_key_contract_smuggle", "duplicate_nodes", False, ["DUPLICATE_JSON_KEY"], b'{"epistemic_contract":{"contextual_ties_non_sufficient":false,"contextual_ties_non_sufficient":true}}\n')
    add_raw("invalid_dup_json_key_empty_key", "duplicate_nodes", False, ["DUPLICATE_JSON_KEY"], b'{"extensions":{"":1,"":2}}\n')
    add_raw("invalid_dup_json_key_deep", "duplicate_nodes", False, ["DUPLICATE_JSON_KEY"], b'{"extensions":{"a":{"b":{"c":1,"c":2}}}}\n')

    d = _base_v03("urn:edx:v03:distinct_case_keys")
    d["extensions"] = {"Alpha": 1, "alpha": 2, "ALPHA": 3}
    add_doc("valid_distinct_case_keys", "duplicate_nodes", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:distinct_similar_ids")
    d["evidence_items"].append({"evidence_id": "doi:10.1000/study1a", "title": "Study 1a", "pub_year": 2024})
    add_doc("valid_distinct_similar_ids", "duplicate_nodes", True, [], _seal(d))

    # =========================================================================
    # 6. cyclic_ancestry (14 fixtures)
    # =========================================================================
    d = _base_v03("urn:edx:v03:cycle_self")
    d["ancestry_edges"] = [{"edge_id": "c1", "child_foundation_id": "cohort:uk_biobank", "parent_foundation_id": "cohort:uk_biobank", "derivation_kind": "item_subset", "overlap_weight": 1.0}]
    add_doc("invalid_ancestry_self_loop", "cyclic_ancestry", False, ["CYCLIC_ANCESTRY"], _seal(d))

    d = _base_v03("urn:edx:v03:cycle_2")
    d["foundations"].append({"foundation_id": "cohort:b", "foundation_type": "cohort", "label": "B"})
    d["ancestry_edges"] = [
        {"edge_id": "c1", "child_foundation_id": "cohort:uk_biobank", "parent_foundation_id": "cohort:b", "derivation_kind": "item_subset", "overlap_weight": 1.0},
        {"edge_id": "c2", "child_foundation_id": "cohort:b", "parent_foundation_id": "cohort:uk_biobank", "derivation_kind": "item_subset", "overlap_weight": 1.0},
    ]
    add_doc("invalid_ancestry_2_cycle", "cyclic_ancestry", False, ["CYCLIC_ANCESTRY"], _seal(d))

    for k in (3, 4, 5, 8):
        d = _base_v03(f"urn:edx:v03:cycle_{k}")
        d["foundations"] = [{"foundation_id": f"f:{i}", "foundation_type": "dataset", "label": f"F{i}"} for i in range(k)]
        d["relations"][0]["target_id"] = "f:0"
        d["ancestry_edges"] = [
            {"edge_id": f"c:{i}", "child_foundation_id": f"f:{i}", "parent_foundation_id": f"f:{(i + 1) % k}", "derivation_kind": "filtered_corpus", "overlap_weight": 0.8}
            for i in range(k)
        ]
        add_doc(f"invalid_ancestry_{k}_cycle", "cyclic_ancestry", False, ["CYCLIC_ANCESTRY"], _seal(d))

    d = _base_v03("urn:edx:v03:cycle_disconnected")
    d["foundations"].extend([
        {"foundation_id": "f:ok_parent", "foundation_type": "dataset", "label": "OK"},
        {"foundation_id": "f:x1", "foundation_type": "dataset", "label": "X1"},
        {"foundation_id": "f:x2", "foundation_type": "dataset", "label": "X2"},
        {"foundation_id": "f:x3", "foundation_type": "dataset", "label": "X3"},
    ])
    d["ancestry_edges"] = [
        {"edge_id": "ok1", "child_foundation_id": "cohort:uk_biobank", "parent_foundation_id": "f:ok_parent", "derivation_kind": "item_subset", "overlap_weight": 1.0},
        {"edge_id": "bad1", "child_foundation_id": "f:x1", "parent_foundation_id": "f:x2", "derivation_kind": "filtered_corpus", "overlap_weight": 0.5},
        {"edge_id": "bad2", "child_foundation_id": "f:x2", "parent_foundation_id": "f:x3", "derivation_kind": "reannotated_subset", "overlap_weight": 0.5},
        {"edge_id": "bad3", "child_foundation_id": "f:x3", "parent_foundation_id": "f:x1", "derivation_kind": "derived_summary", "overlap_weight": 0.5},
    ]
    add_doc("invalid_ancestry_disconnected_cycle", "cyclic_ancestry", False, ["CYCLIC_ANCESTRY"], _seal(d))

    d = _base_v03("urn:edx:v03:cycle_diamond_backedge")
    d["foundations"] = [{"foundation_id": f"f:{c}", "foundation_type": "dataset", "label": c} for c in ("a", "b", "c", "d")]
    d["relations"][0]["target_id"] = "f:a"
    d["ancestry_edges"] = [
        {"edge_id": "e1", "child_foundation_id": "f:a", "parent_foundation_id": "f:b", "derivation_kind": "derived_summary", "overlap_weight": 0.5},
        {"edge_id": "e2", "child_foundation_id": "f:a", "parent_foundation_id": "f:c", "derivation_kind": "derived_summary", "overlap_weight": 0.5},
        {"edge_id": "e3", "child_foundation_id": "f:b", "parent_foundation_id": "f:d", "derivation_kind": "item_subset", "overlap_weight": 1.0},
        {"edge_id": "e4", "child_foundation_id": "f:c", "parent_foundation_id": "f:d", "derivation_kind": "item_subset", "overlap_weight": 1.0},
        {"edge_id": "e5", "child_foundation_id": "f:d", "parent_foundation_id": "f:a", "derivation_kind": "filtered_corpus", "overlap_weight": 0.2},
    ]
    add_doc("invalid_ancestry_diamond_backedge", "cyclic_ancestry", False, ["CYCLIC_ANCESTRY"], _seal(d))

    d = _base_v03("urn:edx:v03:cycle_lasso")
    d["foundations"] = [{"foundation_id": f"f:{i}", "foundation_type": "dataset", "label": f"F{i}"} for i in range(4)]
    d["relations"][0]["target_id"] = "f:0"
    d["ancestry_edges"] = [
        {"edge_id": "e0", "child_foundation_id": "f:0", "parent_foundation_id": "f:1", "derivation_kind": "item_subset", "overlap_weight": 0.9},
        {"edge_id": "e1", "child_foundation_id": "f:1", "parent_foundation_id": "f:2", "derivation_kind": "item_subset", "overlap_weight": 0.9},
        {"edge_id": "e2", "child_foundation_id": "f:2", "parent_foundation_id": "f:3", "derivation_kind": "item_subset", "overlap_weight": 0.9},
        {"edge_id": "e3", "child_foundation_id": "f:3", "parent_foundation_id": "f:1", "derivation_kind": "item_subset", "overlap_weight": 0.9},
    ]
    add_doc("invalid_ancestry_lasso_cycle", "cyclic_ancestry", False, ["CYCLIC_ANCESTRY"], _seal(d))

    d = _base_v03("urn:edx:v03:cycle_harness")
    d["foundations"].append({"foundation_id": "harness:lm_eval", "foundation_type": "benchmark", "label": "Harness"})
    d["ancestry_edges"] = [
        {"edge_id": "j1", "child_foundation_id": "cohort:uk_biobank", "parent_foundation_id": "harness:lm_eval", "derivation_kind": "shared_harness_only", "overlap_weight": 0.3},
        {"edge_id": "j2", "child_foundation_id": "harness:lm_eval", "parent_foundation_id": "cohort:uk_biobank", "derivation_kind": "shared_ontology_only", "overlap_weight": 0.3},
    ]
    add_doc("invalid_ancestry_harness_cycle", "cyclic_ancestry", False, ["CYCLIC_ANCESTRY"], _seal(d))

    d = _base_v03("urn:edx:v03:valid_circular_support")
    d["relations"] = [
        {"relation_id": "r1", "source_id": "doi:10.1000/study1", "target_id": "doi:10.1000/study2", "relation_type": "CIRCULAR_SUPPORT", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "audit"},
        {"relation_id": "r2", "source_id": "doi:10.1000/study2", "target_id": "doi:10.1000/study1", "relation_type": "CIRCULAR_SUPPORT", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "audit"},
    ]
    add_doc("valid_circular_support_relations", "cyclic_ancestry", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:valid_parallel_ancestry")
    d["foundations"].append({"foundation_id": "cohort:p", "foundation_type": "cohort", "label": "P"})
    d["ancestry_edges"] = [
        {"edge_id": "p1", "child_foundation_id": "cohort:uk_biobank", "parent_foundation_id": "cohort:p", "derivation_kind": "item_subset", "overlap_weight": 0.9},
        {"edge_id": "p2", "child_foundation_id": "cohort:uk_biobank", "parent_foundation_id": "cohort:p", "derivation_kind": "shared_harness_only", "overlap_weight": 0.2},
    ]
    add_doc("valid_parallel_ancestry_dag", "cyclic_ancestry", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:valid_k22_dag")
    d["foundations"] = [{"foundation_id": f"f:{x}", "foundation_type": "dataset", "label": x} for x in ("c1", "c2", "p1", "p2")]
    d["relations"][0]["target_id"] = "f:c1"
    d["ancestry_edges"] = [
        {"edge_id": f"e:{c}_{p}", "child_foundation_id": f"f:{c}", "parent_foundation_id": f"f:{p}", "derivation_kind": "derived_summary", "overlap_weight": 0.5}
        for c in ("c1", "c2") for p in ("p1", "p2")
    ]
    add_doc("valid_k22_ancestry_dag", "cyclic_ancestry", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:valid_binary_tree_dag")
    d["foundations"] = [{"foundation_id": f"t:{i}", "foundation_type": "dataset", "label": f"T{i}"} for i in range(1, 16)]
    d["relations"][0]["target_id"] = "t:15"
    d["ancestry_edges"] = [
        {"edge_id": f"bt:{i}", "child_foundation_id": f"t:{i}", "parent_foundation_id": f"t:{i // 2}", "derivation_kind": "item_subset", "overlap_weight": 0.8}
        for i in range(2, 16)
    ]
    add_doc("valid_binary_tree_ancestry_dag", "cyclic_ancestry", True, [], _seal(d))

    # =========================================================================
    # 7. deeply_nested (12 fixtures)
    # =========================================================================
    def _nested_obj(extra_levels: int) -> Any:
        cur: Any = "leaf"
        for _ in range(extra_levels):
            cur = {"n": cur}
        return cur

    def _nested_arr(extra_levels: int) -> Any:
        cur: Any = 1
        for _ in range(extra_levels):
            cur = [cur]
        return cur

    for target_depth in (8, 16, 28, 31, 32):
        d = _base_v03(f"urn:edx:v03:depth_{target_depth}")
        d["extensions"] = _nested_obj(target_depth - 1)
        add_doc(f"valid_nesting_depth_{target_depth}", "deeply_nested", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:depth_32_arr")
    d["extensions"] = {"a": _nested_arr(30)}
    add_doc("valid_nesting_depth_32_array", "deeply_nested", True, [], _seal(d))

    for over_depth in (33, 40, 64):
        d = _base_v03(f"urn:edx:v03:over_depth_{over_depth}")
        d["extensions"] = _nested_obj(over_depth - 1)
        add_doc(f"invalid_nesting_depth_{over_depth}_obj", "deeply_nested", False, ["RESOURCE_LIMIT_EXCEEDED"], _seal(d))

    d = _base_v03("urn:edx:v03:over_depth_33_arr")
    d["extensions"] = {"a": _nested_arr(31)}
    add_doc("invalid_nesting_depth_33_array", "deeply_nested", False, ["RESOURCE_LIMIT_EXCEEDED"], _seal(d))

    cur: Any = "boom"
    for i in range(32):
        cur = [cur] if i % 2 == 0 else {"k": cur}
    d = _base_v03("urn:edx:v03:over_depth_33_mixed")
    d["extensions"] = cur
    add_doc("invalid_nesting_depth_33_mixed", "deeply_nested", False, ["RESOURCE_LIMIT_EXCEEDED"], _seal(d))

    d = _base_v03("urn:edx:v03:wide_200_keys")
    d["extensions"] = {f"k_{i:03d}": i for i in range(200)}
    add_doc("valid_wide_200_keys_shallow", "deeply_nested", True, [], _seal(d))

    # =========================================================================
    # 8. unicode_edge_cases (22 fixtures)
    # =========================================================================
    d = _base_v03("urn:edx:v03:unicode_nfd")
    d["claim_context"] = "cafe\u0301"
    add_doc("valid_unicode_nfd_preserved", "unicode_edge_cases", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:unicode_nfc")
    d["claim_context"] = "caf\u00e9"
    add_doc("valid_unicode_nfc_distinct", "unicode_edge_cases", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:unicode_nfc_and_nfd_keys")
    d["extensions"] = {"cafe\u0301": "nfd", "caf\u00e9": "nfc"}
    add_doc("valid_unicode_nfc_and_nfd_distinct_keys", "unicode_edge_cases", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:astral_key_order")
    d["extensions"] = {"\uE000": "private_use_bmp", "\U0001F600": "grinning_face_astral", "\u0080": "latin1", "\uFB33": "hebrew"}
    add_doc("valid_unicode_astral_utf16_key_sort", "unicode_edge_cases", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:rfc8785_section323")
    d["extensions"] = {
        "\r": "Carriage Return",
        "1": "One",
        "\u0080": "Control",
        "\ufb33": "Hebrew Letter Dalet With Dagesh",
        "\U0001F600": "Emoji: Grinning Face",
        "\u00f6": "Latin Small Letter O With Diaeresis",
        "\u20ac": "Euro Sign",
    }
    add_doc("valid_rfc8785_section323_sort", "unicode_edge_cases", True, [], _seal(d))

    for slug, text in (
        ("cjk_japanese", "独立証拠グラフ・日本語検証テスト"),
        ("arabic_rtl", "تحقق مستقل من الأدلة العلمية"),
        ("cyrillic_greek", "Проверка αβγδ ΔΣΩ 2026"),
        ("zwj_emoji", "👩‍🔬🧬🔬🧪"),
        ("math_symbols", "∀x∈ℝ: N_eff ≤ N ∧ ∑w_i = 1"),
        ("quotes_and_backslashes", 'He said "a\\b/c" & <tag>'),
        ("control_chars_escaped", "line1\nline2\tindented\r\b\f\x00\x01\x1f"),
        ("all_low_controls", "".join(chr(i) for i in range(0x20))),
        ("slash_and_html", "https://estcheck.com/api/v1?a=1&b=2<script>"),
        ("noncharacter_bmp", "test\ufffe\uffffend"),
        ("supplementary_ideograph", "𠀀𪛖"),
    ):
        d = _base_v03(f"urn:edx:v03:uni_{slug}")
        d["claim_context"] = text
        add_doc(f"valid_unicode_{slug}", "unicode_edge_cases", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:surrogate_pair")
    d["claim_context"] = "\U0001F600"
    raw_sp = (json.dumps(_seal(d), indent=2, ensure_ascii=True) + "\n").encode("utf-8")
    add_raw("valid_unicode_escaped_surrogate_pair", "unicode_edge_cases", True, [], raw_sp)

    d = _base_v03("urn:edx:v03:escaped_slash")
    d["claim_context"] = "a/b/c"
    raw_slash = _to_bytes(_seal(d)).replace(b"a/b/c", b"a\\/b\\/c")
    add_raw("valid_unicode_escaped_slash_invariance", "unicode_edge_cases", True, [], raw_slash)

    add_raw("invalid_lone_high_surrogate", "unicode_edge_cases", False, ["INVALID_JSON_SYNTAX"], b'{"edx_version":"0.3.0","claim_context":"\\uD800"}\n')
    add_raw("invalid_lone_low_surrogate", "unicode_edge_cases", False, ["INVALID_JSON_SYNTAX"], b'{"edx_version":"0.3.0","claim_context":"\\uDC00"}\n')
    add_raw("invalid_reversed_surrogate_pair", "unicode_edge_cases", False, ["INVALID_JSON_SYNTAX"], b'{"edx_version":"0.3.0","claim_context":"\\uDC00\\uD800"}\n')
    add_raw("invalid_utf8_bytes", "unicode_edge_cases", False, ["INVALID_JSON_SYNTAX"], b'{"edx_version":"0.3.0","claim_context":"\xff\xfe"}\n')

    # =========================================================================
    # 9. floating_point_boundaries (24 fixtures)
    # =========================================================================
    for slug, val in (
        ("neg_zero", -0.0), ("pos_zero", 0.0), ("int_one_float", 1.0), ("neg_one_float", -1.0),
        ("five_e_minus_5", 5e-5), ("one_e_minus_6", 1e-6), ("just_below_1e_6", 9.999999999999999e-7),
        ("one_e_minus_7", 1e-7), ("one_e_15", 1e15), ("one_e_16", 1e16), ("one_e_20", 1e20), ("one_e_21", 1e21),
        ("min_subnormal", 5e-324), ("min_normal", 2.2250738585072014e-308), ("max_ieee754", 1.7976931348623157e308),
        ("max_safe_int", 9007199254740991), ("point_one_plus_point_two", 0.1 + 0.2), ("one_third", 1.0 / 3.0),
    ):
        d = _base_v03(f"urn:edx:v03:fp_{slug}")
        d["extensions"] = {"val": val}
        add_doc(f"valid_fp_{slug}", "floating_point_boundaries", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:fp_strength_neg")
    d["relations"][0]["dependency_strength"] = -0.01
    add_doc("invalid_fp_strength_negative", "floating_point_boundaries", False, ["INVALID_RANGE"], _seal(d))

    d = _base_v03("urn:edx:v03:fp_strength_gt1")
    d["relations"][0]["dependency_strength"] = 1.0001
    add_doc("invalid_fp_strength_gt1", "floating_point_boundaries", False, ["INVALID_RANGE"], _seal(d))

    d = _base_v03("urn:edx:v03:fp_ci_inverted")
    d["relations"][0]["confidence_interval"] = [0.8, 0.2]
    add_doc("invalid_fp_ci_inverted", "floating_point_boundaries", False, ["INVALID_RANGE"], _seal(d))

    add_raw("invalid_fp_nan_literal", "floating_point_boundaries", False, ["INVALID_JSON_SYNTAX"], b'{"edx_version":"0.3.0","extensions":{"v":NaN}}\n')
    add_raw("invalid_fp_inf_literal", "floating_point_boundaries", False, ["INVALID_JSON_SYNTAX"], b'{"edx_version":"0.3.0","extensions":{"v":Infinity}}\n')
    add_raw("invalid_fp_overflow_1e400", "floating_point_boundaries", False, ["INVALID_JSON_SYNTAX"], b'{"edx_version":"0.3.0","extensions":{"v":1e400}}\n')

    # =========================================================================
    # 10. canonical_serialization (16 fixtures)
    # =========================================================================
    base_c = _seal(_base_v03("urn:edx:v03:canon_invariance"))
    rev_c = {k: base_c[k] for k in reversed(list(base_c.keys()))}
    add_raw("valid_canon_reversed_key_order", "canonical_serialization", True, [], (json.dumps(rev_c, indent=2) + "\n").encode("utf-8"))
    add_raw("valid_canon_compact_single_line", "canonical_serialization", True, [], json.dumps(base_c, separators=(",", ":")).encode("utf-8"))
    add_raw("valid_canon_crlf_whitespace", "canonical_serialization", True, [], (json.dumps(base_c, indent=4).replace("\n", "\r\n") + "\r\n").encode("utf-8"))

    d = _base_v03("urn:edx:v03:canon_1e0")
    d["extensions"] = {"n": 1}
    add_raw("valid_canon_scientific_1e0", "canonical_serialization", True, [], _to_bytes(_seal(d)).replace(b'"n": 1', b'"n": 1.0e+0'))

    d = _base_v03("urn:edx:v03:canon_neg0")
    d["extensions"] = {"z": 0}
    add_raw("valid_canon_neg_zero_invariance", "canonical_serialization", True, [], _to_bytes(_seal(d)).replace(b'"z": 0', b'"z": -0.0'))

    d = _base_v03("urn:edx:v03:canon_unicode_escape")
    d["claim_context"] = "caf\u00e9"
    add_raw("valid_canon_unicode_escape_invariance", "canonical_serialization", True, [], (json.dumps(_seal(d), indent=2, ensure_ascii=True) + "\n").encode("utf-8"))

    d = _seal(_base_v03("urn:edx:v03:canon_integrity_meta"))
    d["integrity"]["witness_note"] = "Excluded from content_sha256"
    add_doc("valid_canon_extra_integrity_field", "canonical_serialization", True, [], d)

    d = _seal(_base_v03("urn:edx:v03:tamper_claim"))
    d["claim_context"] = "TAMPERED"
    add_doc("invalid_tampered_claim_context", "canonical_serialization", False, ["INTEGRITY_MISMATCH"], d)

    d = _seal(_base_v03("urn:edx:v03:tamper_strength"))
    d["relations"][0]["dependency_strength"] = 0.9999999999999999
    add_doc("invalid_tampered_ulp_float", "canonical_serialization", False, ["INTEGRITY_MISMATCH"], d)

    d = _base_v03("urn:edx:v03:tamper_ext")
    d["extensions"] = {"secret": 1}
    d = _seal(d)
    d["extensions"]["secret"] = 2
    add_doc("invalid_tampered_extension_value", "canonical_serialization", False, ["INTEGRITY_MISMATCH"], d)

    d = _base_v03("urn:edx:v03:tamper_x_field")
    d["x_tag"] = "orig"
    d = _seal(d)
    d["x_tag"] = "mutated"
    add_doc("invalid_tampered_x_field", "canonical_serialization", False, ["INTEGRITY_MISMATCH"], d)

    d = _seal(_base_v03("urn:edx:v03:tamper_uppercase_sha"))
    d["integrity"]["content_sha256"] = d["integrity"]["content_sha256"].upper()
    add_doc("invalid_uppercase_sha256", "canonical_serialization", False, ["INTEGRITY_MISMATCH"], d)

    add_doc("invalid_short_sha256", "canonical_serialization", False, ["INTEGRITY_MISMATCH"], _seal(_base_v03("urn:edx:v03:tamper_short_sha"), sha_override="deadbeef"))
    add_doc("invalid_empty_sha256", "canonical_serialization", False, ["INTEGRITY_MISMATCH"], _seal(_base_v03("urn:edx:v03:tamper_empty_sha"), sha_override=""))

    d = _seal(_base_v03("urn:edx:v03:bad_canon_id"), canonicalization="edx-jcs-v1")
    add_doc("invalid_v03_wrong_canonicalization_label", "canonical_serialization", False, ["INTEGRITY_MISMATCH"], d)

    d = _seal(_base_v03("urn:edx:v03:tamper_non_object_integrity"))
    d["integrity"] = "bad"
    add_doc("invalid_non_object_integrity", "canonical_serialization", False, ["INTEGRITY_MISMATCH"], d)

    # =========================================================================
    # 11. unknown_extensions (16 fixtures)
    # =========================================================================
    d = _base_v03("urn:edx:v03:x_root")
    d["x_custom_pipeline"] = {"tool": "pytest", "version": 1}
    add_doc("valid_x_prefix_root", "unknown_extensions", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:x_evidence")
    d["evidence_items"][0]["x_mesh_terms"] = ["Cardiology", "Biobank"]
    add_doc("valid_x_prefix_evidence", "unknown_extensions", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:x_foundation")
    d["foundations"][0]["x_datacite_doi"] = "10.5281/zenodo.12345"
    add_doc("valid_x_prefix_foundation", "unknown_extensions", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:x_relation")
    d["relations"][0]["x_extractor_confidence"] = 0.92
    add_doc("valid_x_prefix_relation", "unknown_extensions", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:x_ancestry")
    d["foundations"].append({"foundation_id": "cohort:p", "foundation_type": "cohort", "label": "P"})
    d["ancestry_edges"] = [{"edge_id": "a1", "child_foundation_id": "cohort:uk_biobank", "parent_foundation_id": "cohort:p", "derivation_kind": "item_subset", "overlap_weight": 0.425, "x_overlap_pct": 42.5}]
    add_doc("valid_x_prefix_ancestry", "unknown_extensions", True, [], _seal(d))

    for proto_key in ("__proto__", "constructor", "prototype", "toString", "valueOf", "hasOwnProperty"):
        d = _base_v03(f"urn:edx:v03:proto_{proto_key}")
        d["extensions"] = {proto_key: {"polluted": True, "nested": [1, 2, 3]}}
        add_doc(f"valid_proto_safe_{proto_key}", "unknown_extensions", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:unknown_unprefixed")
    d["future_field_v04"] = {"experimental": True}
    add_doc("valid_unknown_unprefixed_warning", "unknown_extensions", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:ext_mixed_types")
    d["extensions"] = {"a": None, "b": True, "c": False, "d": [], "e": {}, "f": [None, True, 0, ""]}
    add_doc("valid_extensions_mixed_types", "unknown_extensions", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:ext_all_levels")
    d["extensions"] = {"level": "root"}
    d["evidence_items"][0]["extensions"] = {"level": "evidence"}
    d["foundations"][0]["extensions"] = {"level": "foundation"}
    d["relations"][0]["extensions"] = {"level": "relation"}
    add_doc("valid_extensions_all_levels", "unknown_extensions", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:x_proto")
    d["x_security"] = {"__proto__": {"isAdmin": True}}
    add_doc("valid_x_field_with_proto", "unknown_extensions", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:ext_empty")
    d["extensions"] = {}
    add_doc("valid_empty_extensions", "unknown_extensions", True, [], _seal(d))

    # =========================================================================
    # 12. unsupported_versions (14 fixtures)
    # =========================================================================
    for ver in ("0.4.0", "1.0.0", "2.0.0", "0.0.1", "v0.3.0", ""):
        d = _base_v03(f"urn:edx:v03:badver_{ver or 'empty'}")
        d["edx_version"] = ver
        add_doc(f"invalid_version_{ver.replace('.', '_') or 'empty'}", "unsupported_versions", False, ["UNSUPPORTED_VERSION"], _seal(d))

    d = _base_v03("urn:edx:v03:ver_num")
    d["edx_version"] = 0.3
    add_doc("invalid_version_numeric", "unsupported_versions", False, ["UNSUPPORTED_VERSION"], _seal(d))

    d = _base_v03("urn:edx:v03:min_reader_040")
    d["min_compatible_reader"] = "0.4.0"
    add_doc("invalid_min_reader_040", "unsupported_versions", False, ["UNSUPPORTED_VERSION"], _seal(d))

    d = _base_v03("urn:edx:v03:min_reader_100")
    d["min_compatible_reader"] = "1.0.0"
    add_doc("invalid_min_reader_100", "unsupported_versions", False, ["UNSUPPORTED_VERSION"], _seal(d))

    d = _base_v03("urn:edx:v03:contradictory_020_030")
    d["edx_version"] = "0.2.0"
    d["min_compatible_reader"] = "0.3.0"
    add_doc("invalid_contradictory_v02_min_030", "unsupported_versions", False, ["UNSUPPORTED_VERSION"], _seal(d))

    d = _base_v03("urn:edx:v03:min_reader_malformed")
    d["min_compatible_reader"] = "latest"
    add_doc("invalid_min_reader_malformed", "unsupported_versions", False, ["MISSING_REQUIRED_FIELD"], _seal(d))

    d = _base_v03("urn:edx:v03:missing_min_reader")
    del d["min_compatible_reader"]
    add_doc("invalid_missing_min_reader_v03", "unsupported_versions", False, ["MISSING_REQUIRED_FIELD"], _seal(d))

    d = _base_v03("urn:edx:v03:patch_039")
    d["edx_version"] = "0.3.9"
    d["min_compatible_reader"] = "0.3.5"
    add_doc("valid_patch_version_039", "unsupported_versions", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:min_reader_010")
    d["min_compatible_reader"] = "0.1.0"
    add_doc("valid_v03_min_reader_010", "unsupported_versions", True, [], _seal(d))

    # =========================================================================
    # 13. temporal_inconsistencies (18 fixtures)
    # =========================================================================
    d = _base_v03("urn:edx:v03:temp_bool_from")
    d["relations"][0]["valid_from"] = True
    add_doc("invalid_temporal_bool_from", "temporal_inconsistencies", False, ["INVALID_TEMPORAL_RANGE"], _seal(d))

    d = _base_v03("urn:edx:v03:temp_bool_to")
    d["relations"][0]["valid_to"] = False
    add_doc("invalid_temporal_bool_to", "temporal_inconsistencies", False, ["INVALID_TEMPORAL_RANGE"], _seal(d))

    d = _base_v03("urn:edx:v03:temp_float_from")
    d["relations"][0]["valid_from"] = 2024.5
    add_doc("invalid_temporal_float_from", "temporal_inconsistencies", False, ["INVALID_TEMPORAL_RANGE"], _seal(d))

    d = _base_v03("urn:edx:v03:temp_inverted_years")
    d["relations"][0]["valid_from"] = 2025
    d["relations"][0]["valid_to"] = 2024
    add_doc("invalid_temporal_inverted_years", "temporal_inconsistencies", False, ["INVALID_TEMPORAL_RANGE"], _seal(d))

    d = _base_v03("urn:edx:v03:temp_inverted_iso")
    d["relations"][0]["valid_from_date"] = "2020-06-04"
    d["relations"][0]["valid_to_date"] = "2020-05-22"
    add_doc("invalid_temporal_inverted_iso", "temporal_inconsistencies", False, ["INVALID_TEMPORAL_RANGE"], _seal(d))

    d = _base_v03("urn:edx:v03:temp_feb30")
    d["relations"][0]["valid_from_date"] = "2024-02-30"
    add_doc("invalid_temporal_feb30", "temporal_inconsistencies", False, ["INVALID_TEMPORAL_RANGE"], _seal(d))

    d = _base_v03("urn:edx:v03:temp_nonleap_feb29")
    d["relations"][0]["valid_from_date"] = "2023-02-29"
    add_doc("invalid_temporal_nonleap_feb29", "temporal_inconsistencies", False, ["INVALID_TEMPORAL_RANGE"], _seal(d))

    d = _base_v03("urn:edx:v03:temp_leap_feb29_valid")
    d["relations"][0]["valid_from_date"] = "2024-02-29"
    d["relations"][0]["valid_to_date"] = "2024-02-29"
    add_doc("valid_temporal_leap_feb29", "temporal_inconsistencies", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:temp_month13")
    d["relations"][0]["valid_from_date"] = "2024-13-01"
    add_doc("invalid_temporal_month13", "temporal_inconsistencies", False, ["INVALID_TEMPORAL_RANGE"], _seal(d))

    d = _base_v03("urn:edx:v03:temp_str_in_valid_from")
    d["relations"][0]["valid_from"] = "2024-01-01"
    add_doc("invalid_temporal_string_in_int_valid_from", "temporal_inconsistencies", False, ["INVALID_TEMPORAL_RANGE"], _seal(d))

    d = _base_v03("urn:edx:v03:temp_same_day_valid")
    d["relations"][0]["valid_from"] = 2020
    d["relations"][0]["valid_to"] = 2020
    d["relations"][0]["valid_from_date"] = "2020-05-22"
    d["relations"][0]["valid_to_date"] = "2020-06-04"
    add_doc("valid_temporal_same_year_iso_window", "temporal_inconsistencies", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:temp_bad_created_at")
    d["created_at"] = "2026-12-26"
    add_doc("invalid_created_at_not_rfc3339", "temporal_inconsistencies", False, ["INVALID_TEMPORAL_RANGE"], _seal(d))

    d = _base_v03("urn:edx:v03:temp_bad_observed_at")
    d["relations"][0]["observed_at"] = "yesterday"
    add_doc("invalid_observed_at_not_rfc3339", "temporal_inconsistencies", False, ["INVALID_TEMPORAL_RANGE"], _seal(d))

    d = _base_v03("urn:edx:v03:temp_bad_wd_date")
    d["withdrawals"] = [{"target_id": "doi:10.1000/study1", "notice_type": "retraction", "disclosed_at": "2024-02-30"}]
    add_doc("invalid_withdrawal_disclosed_date", "temporal_inconsistencies", False, ["INVALID_WITHDRAWAL"], _seal(d))

    d = _base_v03("urn:edx:v03:temp_rfc3339_frac")
    d["created_at"] = "2026-12-26T02:15:30.123456Z"
    d["relations"][0]["observed_at"] = "2026-12-26T00:15:30.5Z"
    add_doc("valid_rfc3339_fractional_utc", "temporal_inconsistencies", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:temp_null_bounds")
    d["relations"][0]["valid_from"] = None
    d["relations"][0]["valid_to"] = None
    d["relations"][0]["valid_from_date"] = None
    d["relations"][0]["valid_to_date"] = None
    add_doc("valid_temporal_null_bounds", "temporal_inconsistencies", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:temp_bad_anc_obs")
    d["foundations"].append({"foundation_id": "cohort:p", "foundation_type": "cohort", "label": "P"})
    d["ancestry_edges"] = [{"edge_id": "a1", "child_foundation_id": "cohort:uk_biobank", "parent_foundation_id": "cohort:p", "derivation_kind": "item_subset", "overlap_weight": 0.5, "observed_at": "not-a-timestamp"}]
    add_doc("invalid_ancestry_observed_at", "temporal_inconsistencies", False, ["INVALID_TEMPORAL_RANGE"], _seal(d))

    d = _base_v03("urn:edx:v03:temp_rfc3339_bad_hour")
    d["created_at"] = "2026-12-26T25:00:00Z"
    add_doc("invalid_created_at_hour_25", "temporal_inconsistencies", False, ["INVALID_TEMPORAL_RANGE"], _seal(d))

    # =========================================================================
    # 14. partial_graph_imports (16 fixtures)
    # =========================================================================
    for delta in (0.0, 0.25, 0.5, 0.75, 1.0):
        d = _base_v03(f"urn:edx:v03:partial_delta_{str(delta).replace('.', '_')}")
        d["graph_completeness"] = "partial_snapshot"
        d["missingness_bounds"] = {"unresolved_evidence_count": 2, "unobserved_edge_rate_upper": 0.3, "mnar_delta": delta, "effective_diversity_interval": [1.2, 2.0]}
        add_doc(f"valid_partial_mnar_delta_{str(delta).replace('.', '_')}", "partial_graph_imports", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:partial_unresolved_rel")
    d["graph_completeness"] = "partial_snapshot"
    d["relations"][0]["epistemic_status"] = "UNRESOLVED"
    d["relations"][0]["dependency_strength"] = 0.0
    d["relations"][0]["uncertainty"] = 1.0
    add_doc("valid_partial_unresolved_zero_strength", "partial_graph_imports", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:partial_bounds_equal")
    d["missingness_bounds"] = {"unresolved_evidence_count": 0, "unobserved_edge_rate_upper": 0.0, "mnar_delta": 0.0, "effective_diversity_interval": [2.0, 2.0]}
    add_doc("valid_partial_tight_bounds", "partial_graph_imports", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:partial_bad_uec_neg")
    d["missingness_bounds"] = {"unresolved_evidence_count": -1, "mnar_delta": 0.5}
    add_doc("invalid_missingness_uec_neg", "partial_graph_imports", False, ["INVALID_MISSINGNESS_BOUNDS"], _seal(d))

    d = _base_v03("urn:edx:v03:partial_bad_rate_gt1")
    d["missingness_bounds"] = {"unobserved_edge_rate_upper": 1.1}
    add_doc("invalid_missingness_rate_gt1", "partial_graph_imports", False, ["INVALID_MISSINGNESS_BOUNDS"], _seal(d))

    d = _base_v03("urn:edx:v03:partial_bad_delta_gt1")
    d["missingness_bounds"] = {"mnar_delta": 1.2}
    add_doc("invalid_missingness_delta_gt1", "partial_graph_imports", False, ["INVALID_MISSINGNESS_BOUNDS"], _seal(d))

    d = _base_v03("urn:edx:v03:partial_inverted_bounds")
    d["missingness_bounds"] = {"effective_diversity_interval": [3.0, 2.0]}
    add_doc("invalid_missingness_inverted_interval", "partial_graph_imports", False, ["INVALID_MISSINGNESS_BOUNDS"], _seal(d))

    d = _base_v03("urn:edx:v03:partial_neg_lower")
    d["missingness_bounds"] = {"effective_diversity_interval": [-1.0, 2.0]}
    add_doc("invalid_missingness_neg_lower", "partial_graph_imports", False, ["INVALID_MISSINGNESS_BOUNDS"], _seal(d))

    d = _base_v03("urn:edx:v03:partial_non_obj_bounds")
    d["missingness_bounds"] = [1.0, 2.0]
    add_doc("invalid_missingness_non_object", "partial_graph_imports", False, ["INVALID_MISSINGNESS_BOUNDS"], _seal(d))

    d = _base_v03("urn:edx:v03:partial_bool_delta")
    d["missingness_bounds"] = {"mnar_delta": True}
    add_doc("invalid_missingness_bool_delta", "partial_graph_imports", False, ["INVALID_MISSINGNESS_BOUNDS"], _seal(d))

    d = _base_v03("urn:edx:v03:partial_delta_patch_scope")
    d["graph_completeness"] = "delta_patch"
    d["scope_boundary"] = {"source_corpus": "Crossref", "as_of_date": "2026-12-26", "delta_base_sha256": "0" * 64}
    add_doc("valid_partial_delta_patch_scope", "partial_graph_imports", True, [], _seal(d))

    d = _base_v03("urn:edx:v03:partial_missing_completeness")
    del d["graph_completeness"]
    add_doc("invalid_partial_missing_completeness", "partial_graph_imports", False, ["INVALID_COMPLETENESS", "MISSING_REQUIRED_FIELD"], _seal(d))

    # =========================================================================
    # 15. syntax_and_resource_exhaustion (18 fixtures)
    # =========================================================================
    valid_bytes = _to_bytes(_seal(_base_v03("urn:edx:v03:trailing")))
    add_raw("invalid_syntax_trailing_text", "syntax_and_resource_exhaustion", False, ["INVALID_JSON_SYNTAX"], valid_bytes + b" GARBAGE\n")
    add_raw("invalid_syntax_trailing_json", "syntax_and_resource_exhaustion", False, ["INVALID_JSON_SYNTAX"], valid_bytes + b"{}\n")
    add_raw("invalid_syntax_trailing_comma_obj", "syntax_and_resource_exhaustion", False, ["INVALID_JSON_SYNTAX"], b'{"a": 1,}\n')
    add_raw("invalid_syntax_trailing_comma_arr", "syntax_and_resource_exhaustion", False, ["INVALID_JSON_SYNTAX"], b'{"a": [1, 2,]}\n')
    add_raw("invalid_syntax_single_quotes", "syntax_and_resource_exhaustion", False, ["INVALID_JSON_SYNTAX"], b"{'edx_version': '0.3.0'}\n")
    add_raw("invalid_syntax_c_comment", "syntax_and_resource_exhaustion", False, ["INVALID_JSON_SYNTAX"], b'/* comment */ {"edx_version": "0.3.0"}\n')
    add_raw("invalid_syntax_line_comment", "syntax_and_resource_exhaustion", False, ["INVALID_JSON_SYNTAX"], b'// comment\n{"edx_version": "0.3.0"}\n')
    add_raw("invalid_syntax_empty_file", "syntax_and_resource_exhaustion", False, ["INVALID_JSON_SYNTAX"], b"")
    add_raw("invalid_syntax_whitespace_only", "syntax_and_resource_exhaustion", False, ["INVALID_JSON_SYNTAX"], b"   \n\t  ")
    add_raw("invalid_syntax_truncated", "syntax_and_resource_exhaustion", False, ["INVALID_JSON_SYNTAX"], b'{"edx_version": "0.3.0"')
    add_raw("invalid_syntax_unescaped_newline", "syntax_and_resource_exhaustion", False, ["INVALID_JSON_SYNTAX"], b'{"a": "line1\nline2"}\n')
    add_raw("invalid_syntax_bad_escape", "syntax_and_resource_exhaustion", False, ["INVALID_JSON_SYNTAX"], b'{"a": "\\x20"}\n')
    add_raw("invalid_syntax_leading_zero", "syntax_and_resource_exhaustion", False, ["INVALID_JSON_SYNTAX"], b'{"a": 01}\n')
    add_raw("invalid_root_array", "syntax_and_resource_exhaustion", False, ["INVALID_ROOT"], b"[1, 2, 3]\n")
    add_raw("invalid_root_string", "syntax_and_resource_exhaustion", False, ["INVALID_ROOT"], b'"not_an_object"\n')
    add_raw("invalid_root_number", "syntax_and_resource_exhaustion", False, ["INVALID_ROOT"], b"42\n")
    add_raw("invalid_root_null", "syntax_and_resource_exhaustion", False, ["INVALID_ROOT"], b"null\n")
    add_raw("invalid_root_bool", "syntax_and_resource_exhaustion", False, ["INVALID_ROOT"], b"true\n")

    # =========================================================================
    # 16. fuzz_regression_bank (28 seeded property-based regression fixtures)
    # =========================================================================
    rng = random.Random(20260900)
    core_primary = [
        "SHARED_DATASET", "SHARED_COHORT", "SHARED_EXPERIMENTAL_INFRASTRUCTURE",
        "SHARED_ANALYTICAL_PIPELINE", "REUSED_METHOD_ASSUMPTION", "REUSED_BENCHMARK",
        "SHARED_FOUNDATIONAL_REF", "DERIVATIVE_EVIDENCE",
    ]
    dk_list = sorted(VALID_DERIVATION_KINDS)
    for k in range(28):
        d = _base_v03(f"urn:edx:v03:fuzz_{k:02d}")
        n_ev = rng.randint(1, 6)
        n_fn = rng.randint(1, 5)
        d["evidence_items"] = [{"evidence_id": f"doi:10.9999/f{k}_e{i}", "title": f"Fuzz {k} E{i}", "pub_year": rng.randint(2015, 2026)} for i in range(n_ev)]
        d["foundations"] = [{"foundation_id": f"ds:f{k}_n{j}", "foundation_type": "dataset", "label": f"F{k} N{j}"} for j in range(n_fn)]
        d["relations"] = []
        for r_idx in range(rng.randint(1, 5)):
            src = d["evidence_items"][rng.randrange(n_ev)]["evidence_id"]
            tgt = d["foundations"][rng.randrange(n_fn)]["foundation_id"]
            d["relations"].append({
                "relation_id": f"rel:f{k}_{r_idx}", "source_id": src, "target_id": tgt,
                "relation_type": rng.choice(core_primary),
                "epistemic_status": rng.choice(["OBSERVED", "INFERRED", "UNRESOLVED"]),
                "dependency_strength": round(rng.uniform(0.0, 1.0), 6),
                "uncertainty": round(rng.uniform(0.0, 1.0), 6),
                "provenance": "seeded_property_fuzzer",
                "valid_from_date": f"{rng.randint(2018, 2023)}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}",
                "valid_to_date": f"{rng.randint(2024, 2026)}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}",
            })
        d["ancestry_edges"] = []
        for j in range(1, n_fn):
            if rng.random() < 0.65:
                parent = rng.randrange(0, j)
                d["ancestry_edges"].append({
                    "edge_id": f"anc:f{k}_{j}_{parent}", "child_foundation_id": f"ds:f{k}_n{j}",
                    "parent_foundation_id": f"ds:f{k}_n{parent}", "derivation_kind": rng.choice(dk_list),
                    "overlap_weight": round(rng.uniform(0.1, 1.0), 4),
                })
        d["extensions"] = {
            "f_small": rng.choice([5e-5, 1e-6, 1e-7, -0.0, 0.0, 1.0, 1e16, 1e20, 1e21]),
            "f_rand": rng.uniform(-1e6, 1e6),
            "\uE000": k,
            "\U0001F600": "fuzz",
            "cafe\u0301": f"nfd_{k}",
        }
        if k == 20:
            d["foundations"] = [{"foundation_id": "ds:a", "foundation_type": "dataset", "label": "A"}, {"foundation_id": "ds:b", "foundation_type": "dataset", "label": "B"}]
            d["relations"] = [{"relation_id": "r1", "source_id": d["evidence_items"][0]["evidence_id"], "target_id": "ds:a", "relation_type": "SHARED_DATASET", "epistemic_status": "OBSERVED", "dependency_strength": 1.0, "uncertainty": 0.0, "provenance": "fuzz"}]
            d["ancestry_edges"] = [
                {"edge_id": "a1", "child_foundation_id": "ds:a", "parent_foundation_id": "ds:b", "derivation_kind": "item_subset", "overlap_weight": 0.9},
                {"edge_id": "a2", "child_foundation_id": "ds:b", "parent_foundation_id": "ds:a", "derivation_kind": "filtered_corpus", "overlap_weight": 0.8},
            ]
            add_doc(f"fuzz_{k:02d}_invalid_cycle", "fuzz_regression_bank", False, ["CYCLIC_ANCESTRY"], _seal(d))
        elif k == 21:
            d["relations"][0]["dependency_strength"] = 1.25
            add_doc(f"fuzz_{k:02d}_invalid_strength", "fuzz_regression_bank", False, ["INVALID_RANGE"], _seal(d))
        elif k == 22:
            d["relations"][0]["valid_from_date"] = "2026-08-01"
            d["relations"][0]["valid_to_date"] = "2026-07-31"
            add_doc(f"fuzz_{k:02d}_invalid_iso_order", "fuzz_regression_bank", False, ["INVALID_TEMPORAL_RANGE"], _seal(d))
        elif k == 23:
            d["relations"][0]["target_id"] = "ds:dangling_fuzz"
            add_doc(f"fuzz_{k:02d}_invalid_dangling", "fuzz_regression_bank", False, ["DANGLING_REFERENCE"], _seal(d))
        elif k == 24:
            sealed = _seal(d)
            sealed["extensions"]["f_small"] = 999
            add_doc(f"fuzz_{k:02d}_invalid_tampered", "fuzz_regression_bank", False, ["INTEGRITY_MISMATCH"], sealed)
        elif k == 25:
            d["relations"][0]["cito_predicate"] = "bad_cito"
            add_doc(f"fuzz_{k:02d}_invalid_cito", "fuzz_regression_bank", False, ["INVALID_CITO_PREDICATE"], _seal(d))
        elif k == 26:
            d["foundations"].append({"foundation_id": d["evidence_items"][0]["evidence_id"], "foundation_type": "dataset", "label": "Col"})
            add_doc(f"fuzz_{k:02d}_invalid_collision", "fuzz_regression_bank", False, ["NODE_NAMESPACE_COLLISION"], _seal(d))
        elif k == 27:
            d["relations"][0]["epistemic_status"] = "UNKNOWN"
            add_doc(f"fuzz_{k:02d}_invalid_status", "fuzz_regression_bank", False, ["INVALID_EPISTEMIC_STATUS"], _seal(d))
        else:
            add_doc(f"fuzz_{k:02d}_valid_random", "fuzz_regression_bank", True, [], _seal(d))

    return cases


def generate_suite() -> dict[str, Any]:
    SUITE_DIR.mkdir(parents=True, exist_ok=True)
    for old in SUITE_DIR.glob("*.edx.json"):
        old.unlink()

    cases = build_all_fixtures()
    manifest_entries = []
    for fname, cat, ok, codes, raw, desc in cases:
        fpath = SUITE_DIR / fname
        fpath.write_bytes(raw)
        py_r = validate_edx_bytes(raw)
        manifest_entries.append({
            "file": fname,
            "category": cat,
            "expected_ok": ok,
            "expected_error_codes": codes,
            "expected_sha256": py_r.get("computed_sha256"),
            "file_sha256": hashlib.sha256(raw).hexdigest(),
            "byte_length": len(raw),
            "description": desc,
        })

    manifest = {
        "suite_version": "0.3.0",
        "edx_specification": "docs/edx/EDX-0.3-SPECIFICATION.md",
        "total_fixtures": len(manifest_entries),
        "categories": sorted({e["category"] for e in manifest_entries}),
        "fixtures": manifest_entries,
    }
    (SUITE_DIR / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def run_property_based_fuzz(go_bin: Path, js_cli: Path, n_trials: int = 200, seed: int = 20260901) -> dict[str, Any]:
    rng = random.Random(seed)
    disagreements: list[dict[str, Any]] = []
    valid_count = 0
    invalid_count = 0
    t0 = time.monotonic()

    with tempfile.TemporaryDirectory(prefix="edx_fuzz_") as td:
        for i in range(n_trials):
            d = _base_v03(f"urn:edx:fuzz:{i}")
            exp = rng.randint(-300, 300)
            fval = rng.uniform(-9.9, 9.9) * (10.0 ** exp)
            if not math.isfinite(fval):
                fval = 0.5
            d["extensions"] = {
                "num": fval,
                "edge": rng.choice([-0.0, 0.0, 1.0, 5e-5, 1e-6, 1e-7, 1e16, 1e20, 1e21, 5e-324]),
                "uni": rng.choice(["cafe\u0301", "caf\u00e9", "\U0001F600", "a\nb\tc", "日本語"]),
                "\uE000": i,
                "\U0001F600": -i,
            }
            fault = rng.choice(["none", "none", "none", "bad_range", "bad_date", "cycle", "dangling", "tamper", "dup_key"])
            if fault == "bad_range":
                d["relations"][0]["dependency_strength"] = rng.choice([-0.5, 1.5])
                raw = _to_bytes(_seal(d))
            elif fault == "bad_date":
                d["relations"][0]["valid_from_date"] = rng.choice(["2024-02-30", "2023-02-29"])
                raw = _to_bytes(_seal(d))
            elif fault == "cycle":
                d["ancestry_edges"] = [{"edge_id": "a1", "child_foundation_id": "cohort:uk_biobank", "parent_foundation_id": "cohort:uk_biobank", "derivation_kind": "item_subset", "overlap_weight": 1.0}]
                raw = _to_bytes(_seal(d))
            elif fault == "dangling":
                d["relations"][0]["target_id"] = "cohort:nope"
                raw = _to_bytes(_seal(d))
            elif fault == "tamper":
                s = _seal(d)
                s["claim_context"] = "mutated"
                raw = _to_bytes(s)
            elif fault == "dup_key":
                raw = b'{"edx_version":"0.3.0","id":"x","id":"y"}\n'
            else:
                raw = _to_bytes(_seal(d))

            p = Path(td) / f"f_{i:03d}.json"
            p.write_bytes(raw)
            py_r = validate_edx_bytes(raw)
            js_r = json.loads(subprocess.run(["node", str(js_cli), str(p)], capture_output=True, text=True).stdout)
            go_r = json.loads(subprocess.run([str(go_bin), str(p)], capture_output=True, text=True).stdout)

            if py_r["ok"]:
                valid_count += 1
            else:
                invalid_count += 1

            agree = (
                py_r["ok"] == js_r["ok"] == go_r["ok"]
                and py_r["error_codes"] == js_r["error_codes"] == go_r["error_codes"]
                and py_r.get("computed_sha256") == js_r.get("computed_sha256") == go_r.get("computed_sha256")
            )
            if not agree:
                disagreements.append({"trial": i, "fault": fault, "py": py_r, "js": js_r, "go": go_r})

    return {
        "trials": n_trials,
        "seed": seed,
        "valid_trials": valid_count,
        "invalid_trials": invalid_count,
        "disagreements_count": len(disagreements),
        "disagreements": disagreements[:10],
        "elapsed_seconds": round(time.monotonic() - t0, 3),
    }


def run_oversized_payload_check(go_bin: Path, js_cli: Path) -> dict[str, Any]:
    big = b'{"edx_version":"0.3.0","x_pad":"' + (b"A" * (10 * 1024 * 1024 + 64)) + b'"}\n'
    with tempfile.NamedTemporaryFile(suffix=".edx.json", delete=False) as tf:
        tf.write(big)
        p = Path(tf.name)
    try:
        py_r = validate_edx_bytes(big)
        js_r = json.loads(subprocess.run(["node", str(js_cli), str(p)], capture_output=True, text=True).stdout)
        go_r = json.loads(subprocess.run([str(go_bin), str(p)], capture_output=True, text=True).stdout)
    finally:
        p.unlink(missing_ok=True)
    ok = (
        py_r["ok"] is False and js_r["ok"] is False and go_r["ok"] is False
        and py_r["error_codes"] == js_r["error_codes"] == go_r["error_codes"] == ["RESOURCE_LIMIT_EXCEEDED"]
    )
    return {
        "byte_size": len(big),
        "passed_3way": ok,
        "py_codes": py_r["error_codes"],
        "js_codes": js_r["error_codes"],
        "go_codes": go_r["error_codes"],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--generate", action="store_true")
    ap.add_argument("--fuzz-trials", type=int, default=200)
    ap.add_argument("--out", help="Write full conformance receipt JSON")
    args = ap.parse_args(argv)

    manifest = generate_suite() if (args.generate or not (SUITE_DIR / "manifest.json").exists()) else json.loads((SUITE_DIR / "manifest.json").read_text(encoding="utf-8"))
    js_cli = REPO_ROOT / "packages" / "edx-js" / "bin" / "edx-validate.mjs"
    go_dir = REPO_ROOT / "packages" / "edx-go"

    with tempfile.TemporaryDirectory(prefix="edx_v03_go_") as tmp:
        go_bin = Path(tmp) / "edx-validate"
        subprocess.run(["go", "build", "-o", str(go_bin), "./cmd/edx-validate"], cwd=str(go_dir), check=True, capture_output=True, text=True)

        t0 = time.monotonic()
        failures = []
        by_category: dict[str, dict[str, int]] = {}
        for entry in manifest["fixtures"]:
            cat = entry["category"]
            by_category.setdefault(cat, {"total": 0, "passed": 0, "failed": 0})
            by_category[cat]["total"] += 1

            fpath = SUITE_DIR / entry["file"]
            raw = fpath.read_bytes()
            py_r = validate_edx_bytes(raw)
            js_r = json.loads(subprocess.run(["node", str(js_cli), str(fpath)], capture_output=True, text=True).stdout)
            go_r = json.loads(subprocess.run([str(go_bin), str(fpath)], capture_output=True, text=True).stdout)

            exp_ok = entry["expected_ok"]
            exp_codes = sorted(entry["expected_error_codes"])
            ok_agree = (py_r["ok"] == js_r["ok"] == go_r["ok"] == exp_ok)
            codes_agree = (py_r["error_codes"] == js_r["error_codes"] == go_r["error_codes"] == exp_codes)
            sha_agree = (py_r.get("computed_sha256") == js_r.get("computed_sha256") == go_r.get("computed_sha256"))
            if ok_agree and codes_agree and sha_agree:
                by_category[cat]["passed"] += 1
            else:
                by_category[cat]["failed"] += 1
                failures.append({
                    "file": entry["file"],
                    "category": cat,
                    "expected_ok": exp_ok,
                    "expected_codes": exp_codes,
                    "py": {"ok": py_r["ok"], "codes": py_r["error_codes"], "sha": py_r.get("computed_sha256")},
                    "js": {"ok": js_r["ok"], "codes": js_r["error_codes"], "sha": js_r.get("computed_sha256")},
                    "go": {"ok": go_r["ok"], "codes": go_r["error_codes"], "sha": go_r.get("computed_sha256")},
                })

        suite_elapsed = round(time.monotonic() - t0, 3)
        fuzz_res = run_property_based_fuzz(go_bin, js_cli, n_trials=args.fuzz_trials)
        oversize_res = run_oversized_payload_check(go_bin, js_cli)

        runner_script = REPO_ROOT / "conformance" / "edx-conformance-runner.py"
        runner_js = json.loads(
            subprocess.run([sys.executable, str(runner_script), "--suite", str(SUITE_DIR), "--cmd", f"node {js_cli} {{file}}"], capture_output=True, text=True).stdout
        )
        runner_go = json.loads(
            subprocess.run([sys.executable, str(runner_script), "--suite", str(SUITE_DIR), "--cmd", f"{go_bin} {{file}}"], capture_output=True, text=True).stdout
        )

    total = len(manifest["fixtures"])
    passed = total - len(failures)
    all_passed = (
        len(failures) == 0
        and fuzz_res["disagreements_count"] == 0
        and oversize_res["passed_3way"]
        and runner_js["all_passed"]
        and runner_go["all_passed"]
    )
    report = {
        "schema_version": "estcheck.edx.v03-conformance-receipt.v1",
        "edx_specification_version": "0.3.0",
        "validators": [
            {"language": "Python 3.12", "module": "estcheck/aletheia/edx.py"},
            {"language": "JavaScript/ESM (Node 22, zero deps)", "module": "packages/edx-js/src/index.mjs"},
            {"language": "Go 1.24 (stdlib only)", "module": "packages/edx-go/cmd/edx-validate/main.go"},
        ],
        "suite_dir": "conformance/edx-v0.3",
        "total_fixtures": total,
        "passed_3way": passed,
        "failed_3way": len(failures),
        "elapsed_seconds": suite_elapsed,
        "by_category": by_category,
        "failures": failures[:20],
        "property_based_differential_fuzz": fuzz_res,
        "oversized_10mib_ceiling_check": oversize_res,
        "standalone_runner_verification": {
            "runner": "conformance/edx-conformance-runner.py",
            "js_passed": f"{runner_js['passed']}/{runner_js['total_fixtures']}",
            "js_all_passed": runner_js["all_passed"],
            "go_passed": f"{runner_go['passed']}/{runner_go['total_fixtures']}",
            "go_all_passed": runner_go["all_passed"],
        },
        "all_passed": all_passed,
    }
    text = json.dumps(report, indent=2) + "\n"
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print(text)
    return 0 if all_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
