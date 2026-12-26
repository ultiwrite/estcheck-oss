#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Example: Detect indirect retraction propagation (G0 -> G1 -> G2) & compute NN-GLS effective evidence.

Run from a fresh install:
    python3 examples/retraction_lineage_check.py
"""

from __future__ import annotations

import json

from estcheck.aletheia.anagnorisis.math_foundations import (
    compare_effective_evidence_estimators,
    suppressor_paradox_witness,
)
from estcheck.aletheia.axioma.model import (
    DependencyRelation,
    EvidenceIndependenceGraph,
    EvidenceNode,
    FoundationNode,
)
from estcheck.mcp_server import trace_indirect_retraction_payload


def main() -> None:
    print("1. Suppressor paradox witness (why NN-GLS beats unconstrained GLS):")
    sup = suppressor_paradox_witness()
    print(f"   N=3, min_eig={sup['min_eigenvalue']} (>0 PD)")
    print(f"   Unclamped GLS={sup['gls_unclamped_n_eff']} (weights={sup['gls_raw_weights']})")
    print(f"   NN-GLS={sup['nn_gls_n_eff']} (weights={sup['nn_gls_weights']}, nonnegative)")

    print("\n2. Indirect retraction chain (G0 -> G1 -> G2):")
    chain = {
        "schema_version": "0.3.0",
        "nodes": [
            {"id": "pmid:G0", "is_retracted": True, "generation": "G0_RETRACTED_PRIMARY"},
            {"id": "pmid:G1", "generation": "G1_SYNTHESIS_REVIEW"},
            {"id": "pmid:G2", "generation": "G2_INDIRECT_DOWNSTREAM"},
        ],
        "relations": [
            {"source_id": "pmid:G1", "target_id": "pmid:G0", "relation_type": "RETRACTION_DEPENDENCY"},
            {"source_id": "pmid:G2", "target_id": "pmid:G1", "relation_type": "DERIVATIVE_EVIDENCE"},
        ],
    }
    traced = trace_indirect_retraction_payload(json.dumps(chain))
    print(f"   Direct (G1):   {traced['direct_dependents_g1']}")
    print(f"   Indirect (G2): {traced['indirect_dependents_g2_plus']}")
    print(f"   Path to G2:    {' -> '.join(traced['paths']['pmid:G2'])}")

    print("\n3. 8-paradigm effective-evidence summary on a mixed cohort graph:")
    g = EvidenceIndependenceGraph(graph_id="example_cohort")
    g.add_foundation(FoundationNode("cohort:ukb", "cohort", "UK Biobank"))
    g.add_foundation(FoundationNode("cohort:finngen", "cohort", "FinnGen"))
    for i in range(6):
        g.add_evidence(EvidenceNode(f"ukb_{i}", f"UKB Study {i}"))
        g.add_relation(DependencyRelation(f"ukb_{i}", "cohort:ukb", "SHARED_COHORT", "OBSERVED", 1.0))
    g.add_evidence(EvidenceNode("fg_1", "FinnGen Replication"))
    g.add_relation(DependencyRelation("fg_1", "cohort:finngen", "SHARED_COHORT", "OBSERVED", 1.0))
    out = compare_effective_evidence_estimators(g)
    print(
        f"   N={out['apparent_N']}, S={out['estimators']['4_unique_origin_count_S']['value']}, "
        f"Kish={out['estimators']['1_equal_weight_kish']['value']}, "
        f"NN-GLS={out['estimators']['3_nn_gls']['value']}"
    )


if __name__ == "__main__":
    main()
