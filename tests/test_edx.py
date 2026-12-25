# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Unit tests for Evidence Dependency Exchange (EDX v0.1) schema, round-trip, tamper detection, and RO-Crate."""

from __future__ import annotations

import copy
import json
import subprocess
import sys
import unittest
from pathlib import Path

from estcheck.aletheia.axioma.model import (
    DependencyRelation,
    EvidenceIndependenceGraph,
    EvidenceNode,
    FoundationNode,
)
from estcheck.aletheia.edx import (
    compute_edx_content_sha256,
    export_edx_bundle,
    export_ro_crate_metadata,
    import_edx_bundle,
    validate_edx_bundle,
)


class TestEDXStandard(unittest.TestCase):
    def _sample_graph(self) -> EvidenceIndependenceGraph:
        g = EvidenceIndependenceGraph(graph_id="edx_unit_graph", claim_context="SGLT2 HF overlap test")
        g.add_evidence(EvidenceNode("rev:1", title="Review 1", doi="10.1000/r1", pub_year=2024))
        g.add_evidence(EvidenceNode("rev:2", title="Review 2", doi="10.1000/r2", pub_year=2025, is_corrected=True, correction_year=2025))
        g.add_foundation(FoundationNode("trial:A", "clinical_trial", label="Trial A", canonical_uri="https://clinicaltrials.gov/study/NCT00000001"))
        g.add_relation(
            DependencyRelation(
                source_id="rev:1",
                target_id="trial:A",
                relation_type="DERIVATIVE_EVIDENCE",
                epistemic_status="OBSERVED",
                dependency_strength=1.0,
                uncertainty=0.0,
                provenance="pmc_jats",
                valid_from=2024,
            )
        )
        g.add_relation(
            DependencyRelation(
                source_id="rev:2",
                target_id="trial:A",
                relation_type="DERIVATIVE_EVIDENCE",
                epistemic_status="OBSERVED",
                dependency_strength=1.0,
                uncertainty=0.0,
                provenance="pmc_jats",
                valid_from=2025,
            )
        )
        return g

    def test_export_validate_and_lossless_roundtrip(self) -> None:
        g = self._sample_graph()
        bundle = export_edx_bundle(g, epistemic_tier="VALIDATED")
        val = validate_edx_bundle(bundle)
        self.assertTrue(val["ok"], val)
        self.assertTrue(val["content_sha256_verified"])
        self.assertEqual(val["evidence_count"], 2)
        self.assertEqual(val["foundation_count"], 1)
        self.assertEqual(val["relation_count"], 2)

        g2 = import_edx_bundle(bundle)
        self.assertEqual(set(g2.evidence.keys()), set(g.evidence.keys()))
        self.assertEqual(set(g2.foundations.keys()), set(g.foundations.keys()))
        self.assertEqual(len(g2.relations), len(g.relations))
        self.assertEqual(g2.relations[0].relation_type, "DERIVATIVE_EVIDENCE")

    def test_tamper_detection_fails_validation(self) -> None:
        bundle = export_edx_bundle(self._sample_graph())
        tampered = copy.deepcopy(bundle)
        tampered["relations"][0]["dependency_strength"] = 0.25
        val = validate_edx_bundle(tampered)
        self.assertFalse(val["ok"])
        self.assertFalse(val["content_sha256_verified"])

    def test_semantic_constraint_rejections(self) -> None:
        bundle = export_edx_bundle(self._sample_graph())
        bad = copy.deepcopy(bundle)
        bad["relations"][0]["source_id"] = "nonexistent:node"
        bad["relations"][0]["valid_from"] = 2026
        bad["relations"][0]["valid_to"] = 2020
        bad["integrity"]["content_sha256"] = compute_edx_content_sha256(bad)
        val = validate_edx_bundle(bad)
        self.assertFalse(val["ok"])
        self.assertTrue(any("not found" in e for e in val["errors"]))
        self.assertTrue(any("valid_from" in e for e in val["errors"]))

    def test_ro_crate_interoperability(self) -> None:
        bundle = export_edx_bundle(self._sample_graph())
        crate = export_ro_crate_metadata(bundle, bundle_filename="test.edx.json")
        self.assertEqual(crate["@context"], "https://w3id.org/ro/crate/1.1/context")
        graph_ids = {x["@id"] for x in crate["@graph"]}
        self.assertIn("ro-crate-metadata.json", graph_ids)
        self.assertIn("test.edx.json", graph_ids)
        self.assertIn("https://doi.org/10.1000/r1", graph_ids)

    def test_bundled_example_validates_via_cli(self) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        sample = repo_root / "examples" / "edx" / "sample_clinical_overlap.edx.json"
        proc = subprocess.run(
            [sys.executable, "-m", "estcheck.cli", "edx", "validate", str(sample)],
            capture_output=True,
            text=True,
            check=True,
        )
        res = json.loads(proc.stdout)
        self.assertTrue(res["ok"])
        self.assertTrue(res["content_sha256_verified"])


if __name__ == "__main__":
    unittest.main()
