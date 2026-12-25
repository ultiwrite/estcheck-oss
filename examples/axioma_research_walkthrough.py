#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Reproducible 60-second Project AXIOMA researcher walkthrough (offline, zero credentials).

Demonstrates:
1. Building a canonical 17-class EvidenceIndependenceGraph separating primary epistemic
   dependencies from contextual social/funding ties (strict non-conflation).
2. Running the canonical 7-question dependency-adjusted assessment with PlausibleGraphEnsemble bounds.
3. Simulating removal and 50% weakening of a foundational dependency.
4. Exporting, validating, tamper-testing, and wrapping an EDX v0.1 JSON-LD bundle as RO-Crate 1.1.
"""

from __future__ import annotations

import copy
import json

from estcheck.aletheia.axioma import (
    DependencyRelation,
    EvidenceIndependenceGraph,
    EvidenceNode,
    FoundationNode,
    assess_evidence_independence,
    simulate_foundation_perturbation,
)
from estcheck.aletheia.edx import export_edx_bundle, export_ro_crate_metadata, validate_edx_bundle


def build_demo_graph() -> EvidenceIndependenceGraph:
    g = EvidenceIndependenceGraph(
        graph_id="demo_cardiology_sglt2_overlap",
        claim_context="Synthetic demonstration of clinical trial reuse vs. shared funding non-conflation",
    )
    g.add_foundation(FoundationNode("trial:DAPA-HF", "clinical_trial", "DAPA-HF (NCT03036124)"))
    g.add_foundation(FoundationNode("trial:EMPEROR-Reduced", "clinical_trial", "EMPEROR-Reduced (NCT03057977)"))
    g.add_foundation(FoundationNode("trial:DELIVER", "clinical_trial", "DELIVER (NCT03619213)"))
    g.add_foundation(FoundationNode("grant:PUBLIC-001", "funding_award", "Shared Public Grant (Contextual Only)"))

    specs = [
        ("meta_1", 2022, ["trial:DAPA-HF", "trial:EMPEROR-Reduced"]),
        ("meta_2", 2023, ["trial:DAPA-HF", "trial:EMPEROR-Reduced"]),
        ("meta_3", 2023, ["trial:DAPA-HF"]),
        ("meta_4", 2024, ["trial:DAPA-HF", "trial:DELIVER"]),
        ("meta_5", 2025, ["trial:DELIVER"]),
        ("meta_6_unresolved", 2025, []),
    ]
    for eid, yr, trials in specs:
        g.add_evidence(EvidenceNode(evidence_id=eid, title=f"Synthesis {eid}", pub_year=yr, study_type="meta_analysis"))
        g.add_relation(DependencyRelation(eid, "grant:PUBLIC-001", "SHARED_FUNDING", "OBSERVED", provenance="demo"))
        for t in trials:
            g.add_relation(DependencyRelation(eid, t, "DERIVATIVE_EVIDENCE", "OBSERVED", provenance="demo", valid_from=yr))
    return g


def main() -> int:
    g = build_demo_graph()
    assess = assess_evidence_independence(g, n_bootstrap=100, n_perturb=20, seed=42)
    cf_rm = simulate_foundation_perturbation(g, remove_foundations=("trial:DAPA-HF",))
    cf_wk = simulate_foundation_perturbation(g, weaken_foundations={"trial:DAPA-HF": 0.5})

    bundle = export_edx_bundle(g, assessment=assess, epistemic_tier="EXPLORATORY")
    val_ok = validate_edx_bundle(bundle)

    tampered = copy.deepcopy(bundle)
    tampered["relations"][0]["dependency_strength"] = 0.1
    val_tampered = validate_edx_bundle(tampered)

    ro_crate = export_ro_crate_metadata(bundle)

    summary = {
        "ok": bool(val_ok["ok"] and not val_tampered["ok"]),
        "apparent_studies_N": assess["q1_apparent_supporting_studies"]["total_studies_N"],
        "unresolved_studies": assess["q1_apparent_supporting_studies"]["unresolved_studies"],
        "distinct_foundations_S": assess["q2_independent_evidence_foundations"]["distinct_foundations_S"],
        "hill_D2": assess["q2_independent_evidence_foundations"]["hill_D2_effective_origins"],
        "kish_primary_N_eff": assess["q2_independent_evidence_foundations"]["kish_structural_N_eff"],
        "plausible_ensemble_interval": assess["q2_independent_evidence_foundations"]["plausible_ensemble_interval"],
        "contextual_funding_delta_N_eff": assess["q7_sensitivity_envelope"]["contextual_tie_sensitivity_delta_N_eff"],
        "remove_dapa_hf_collapse_fraction": cf_rm["collapse_fraction"],
        "weaken_dapa_hf_50pct_affected_fraction": cf_wk["weakened_or_collapsed_fraction"],
        "edx_valid": val_ok["ok"],
        "edx_tamper_rejected": not val_tampered["ok"],
        "ro_crate_context": ro_crate["@context"],
    }
    print(json.dumps(summary, indent=2))
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
