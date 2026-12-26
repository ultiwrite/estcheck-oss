#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Minimal standalone EstCheck Python SDK quickstart (< 50 lines).

Constructs a 3-study evidence graph with 2 studies sharing a cohort + 1 opaque study,
computes guaranteed-PSD Kish N_eff & Manski [L, U] bounds, exports EDX v0.3.0, and validates it.
"""

from __future__ import annotations

import json

from estcheck.aletheia.axioma.assessment import compute_kish_effective_count
from estcheck.aletheia.axioma.model import (
    DependencyRelation,
    EvidenceIndependenceGraph,
    EvidenceNode,
    FoundationNode,
)
from estcheck.aletheia.edx import export_edx_bundle, validate_edx_bytes

g = EvidenceIndependenceGraph(graph_id="quickstart_demo", claim_context="Minimal 3-study cohort independence check")
for eid, title in [
    ("study_a", "Cohort Study A on UK Biobank"),
    ("study_b", "Cohort Study B on UK Biobank"),
    ("study_c", "Redacted Registry Study C"),
]:
    g.add_evidence(EvidenceNode(evidence_id=eid, title=title, pub_year=2025))

g.add_foundation(FoundationNode(foundation_id="cohort:uk_biobank", foundation_type="cohort", label="UK Biobank"))
g.add_foundation(FoundationNode(foundation_id="unresolved:study_c", foundation_type="dataset", label="Unresolved"))

g.add_relation(DependencyRelation("study_a", "cohort:uk_biobank", "SHARED_COHORT", "OBSERVED", 1.0, 0.0, "demo", valid_from=2025))
g.add_relation(DependencyRelation("study_b", "cohort:uk_biobank", "SHARED_COHORT", "OBSERVED", 1.0, 0.0, "demo", valid_from=2025))
g.add_relation(DependencyRelation("study_c", "unresolved:study_c", "SHARED_DATASET", "UNRESOLVED", 0.5, 1.0, "demo", valid_from=2025))

kish = compute_kish_effective_count(g)
edx_doc = export_edx_bundle(g, edx_version="0.3.0")
val = validate_edx_bytes(json.dumps(edx_doc, ensure_ascii=False).encode("utf-8"))
assert val["ok"], val["errors"]

print(json.dumps({
    "apparent_studies": 3,
    "resolved_only_psd_kish": kish["kish_effective_count_resolved_only"],
    "manski_partial_id_interval": kish["kish_partial_identification_interval"],
    "kernel_is_psd": kish["kernel_is_psd"],
    "edx_v03_valid": val["ok"],
    "edx_v03_sha256": val["computed_sha256"],
}, indent=2))
