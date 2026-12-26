# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Regression tests for Project ARCHĒ (EstCheck v0.9.0):
- §2 adversarial fixes (zero 0.000000 p/q truncation, guaranteed-PSD Gram Kish,
  resolved-only vs Manski [L, U] bounds, monotone transitive foundation removal,
  ISO YYYY-MM-DD notice chronology, retraction citation context regex).
- §3–§4 normative EDX v0.3.0 (RFC 8785 JCS, duplicate key & float overflow rejection,
  depth/size ceilings, ancestry cycles, withdrawals, missingness_bounds, v0.1/v0.2->v0.3).
- §5 EDBench v2.0 (isolated-author 60-case corpus, equal-information C1-C6, as_of_date masking).
- §8 AI/RAG corroboration audit example.
"""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

from estcheck.aletheia.arche.benchmark_v2 import _visible_packet, evaluate_edbench_v2
from estcheck.aletheia.axioma.assessment import (
    compute_kish_effective_count,
    simulate_foundation_perturbation,
)
from estcheck.aletheia.axioma.falsification import benjamini_hochberg_fdr, format_p_value
from estcheck.aletheia.axioma.model import (
    DependencyRelation,
    EvidenceIndependenceGraph,
    EvidenceNode,
    FoundationNode,
)
from estcheck.aletheia.edx import (
    export_edx_bundle,
    migrate_to_v03,
    validate_edx_bytes,
)
from estcheck.aletheia.episteme.extractors import classify_retraction_citation_context

REPO_ROOT = Path(__file__).resolve().parents[1]


class TestArcheScientificFixes(unittest.TestCase):
    def test_no_zero_truncation_on_small_p_and_q(self) -> None:
        qs = benjamini_hochberg_fdr([1e-12, 1e-8, 0.04])
        self.assertGreater(qs[0], 0.0)
        self.assertLess(qs[0], 1e-10)
        disp = format_p_value(1 / 2001, n_permutations=2000)
        self.assertNotIn("0.000000", disp)
        self.assertIn("4.998e-04", disp)

    def test_psd_gram_kernel_and_manski_bounds(self) -> None:
        g = EvidenceIndependenceGraph(graph_id="psd_test")
        for i in range(6):
            g.add_evidence(EvidenceNode(evidence_id=f"s{i}", pub_year=2025))
        g.add_foundation(FoundationNode(foundation_id="f1", foundation_type="cohort"))
        g.add_foundation(FoundationNode(foundation_id="f2", foundation_type="cohort"))
        g.add_foundation(FoundationNode(foundation_id="u1", foundation_type="dataset"))
        # Mixed multi-foundation overlap + unresolved studies
        g.add_relation(DependencyRelation("s0", "f1", "SHARED_COHORT", "OBSERVED", 1.0, 0.0, "t"))
        g.add_relation(DependencyRelation("s1", "f1", "SHARED_COHORT", "OBSERVED", 1.0, 0.0, "t"))
        g.add_relation(DependencyRelation("s1", "f2", "SHARED_COHORT", "OBSERVED", 1.0, 0.0, "t"))
        g.add_relation(DependencyRelation("s2", "f2", "SHARED_COHORT", "OBSERVED", 1.0, 0.0, "t"))
        g.add_relation(DependencyRelation("s3", "f1", "SHARED_COHORT", "OBSERVED", 0.7, 0.2, "t"))
        g.add_relation(DependencyRelation("s4", "u1", "SHARED_DATASET", "UNRESOLVED", 0.5, 1.0, "t"))
        # s5 has zero edges -> also unresolved

        res = compute_kish_effective_count(g)
        self.assertTrue(res["kernel_is_psd"])
        self.assertGreaterEqual(res["kernel_min_eigenvalue"], -1e-9)
        self.assertEqual(res["resolved_studies_count"], 4)
        self.assertEqual(res["unresolved_studies_count"], 2)
        lo, hi = res["kish_partial_identification_interval"]
        self.assertLessEqual(lo, res["kish_effective_count"])
        self.assertLessEqual(res["kish_effective_count"], hi)
        self.assertLess(lo, hi)

    def test_monotone_transitive_foundation_removal(self) -> None:
        g = EvidenceIndependenceGraph(graph_id="mono_test")
        for eid in ("e1", "e2", "e3"):
            g.add_evidence(EvidenceNode(evidence_id=eid, pub_year=2025))
        for fid in ("benchmark:swe_bench", "benchmark:swe_bench_lite", "benchmark:gpqa"):
            g.add_foundation(FoundationNode(foundation_id=fid, foundation_type="benchmark_suite"))
        g.add_relation(DependencyRelation("e1", "benchmark:swe_bench_lite", "REUSED_BENCHMARK", "OBSERVED", 1.0, 0.0, "t"))
        g.add_relation(DependencyRelation("e2", "benchmark:swe_bench", "REUSED_BENCHMARK", "OBSERVED", 1.0, 0.0, "t"))
        g.add_relation(DependencyRelation("e3", "benchmark:gpqa", "REUSED_BENCHMARK", "OBSERVED", 1.0, 0.0, "t"))

        pert = simulate_foundation_perturbation(g, remove_foundations=("benchmark:swe_bench",))
        self.assertLessEqual(pert["monotone_remaining_support_after"], pert["monotone_remaining_support_before"])
        self.assertIn("benchmark:swe_bench_lite", pert["transitively_removed_foundations"])

    def test_retraction_citation_context_no_empty_wildcard(self) -> None:
        # Must NOT match arbitrary text as acknowledging due to trailing empty regex
        cls = classify_retraction_citation_context(
            "This study replicated prior results using standard methods.",
            citing_year=2025,
            notice_year=2020,
        )
        self.assertNotEqual(cls, "acknowledges_disclosure")


class TestEdxV03Normative(unittest.TestCase):
    def test_valid_v03_export_and_strict_checks(self) -> None:
        g = EvidenceIndependenceGraph(graph_id="edx03_test")
        g.add_evidence(EvidenceNode(evidence_id="e1", title="P1", pub_year=2025))
        g.add_foundation(FoundationNode(foundation_id="f:root", foundation_type="benchmark_suite"))
        g.add_foundation(FoundationNode(foundation_id="f:child", foundation_type="benchmark_suite"))
        g.add_relation(DependencyRelation("e1", "f:child", "REUSED_BENCHMARK", "OBSERVED", 1.0, 0.0, "t", valid_from=2025))

        doc = export_edx_bundle(
            g,
            edx_version="0.3.0",
            ancestry_edges=[{
                "edge_id": "anc:1",
                "child_foundation_id": "f:child",
                "parent_foundation_id": "f:root",
                "derivation_kind": "item_subset",
                "overlap_weight": 1.0,
            }],
            withdrawals=[{"target_id": "e1", "notice_type": "correction", "disclosed_at": "2025-06-01"}],
        )
        raw = json.dumps(doc, ensure_ascii=False).encode("utf-8")
        res = validate_edx_bytes(raw)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(res["edx_version"], "0.3.0")

    def test_reject_duplicate_json_key_and_float_overflow(self) -> None:
        dup_raw = b'{"edx_version":"0.3.0","edx_version":"0.3.0"}'
        res_dup = validate_edx_bytes(dup_raw)
        self.assertFalse(res_dup["ok"])
        self.assertIn("DUPLICATE_JSON_KEY", res_dup["error_codes"])

        ovf_raw = b'{"edx_version":"0.3.0","x":1e400}'
        res_ovf = validate_edx_bytes(ovf_raw)
        self.assertFalse(res_ovf["ok"])
        self.assertIn("INVALID_JSON_SYNTAX", res_ovf["error_codes"])

    def test_reject_cyclic_ancestry(self) -> None:
        cyc_path = REPO_ROOT / "conformance" / "edx-v0.3" / "089_cyclic_ancestry_self_loop.edx.json"
        if cyc_path.exists():
            res = validate_edx_bytes(cyc_path.read_bytes())
            self.assertFalse(res["ok"])
            self.assertIn("CYCLIC_ANCESTRY", res["error_codes"])

    def test_migrate_v02_to_v03_is_valid(self) -> None:
        v02_path = REPO_ROOT / "conformance" / "edx-v0.2" / "01_valid_v02_minimal.edx.json"
        v02_doc = json.loads(v02_path.read_text(encoding="utf-8"))
        v03_doc = migrate_to_v03(v02_doc)
        res = validate_edx_bytes(json.dumps(v03_doc, ensure_ascii=False).encode("utf-8"))
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(v03_doc["integrity"]["canonicalization"], "rfc8785-jcs")


class TestEdBenchV2AndAiLayer(unittest.TestCase):
    def test_edbench_v2_manifest_and_eval_invariants(self) -> None:
        m = json.loads((REPO_ROOT / "benchmarks" / "edbench-v2" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(m["total_cases"], 60)
        self.assertEqual(m["dev_cases"], 20)
        self.assertEqual(m["eval_cases"], 40)

        rep = evaluate_edbench_v2(split="eval")
        self.assertFalse(rep["leaderboard_published"])
        self.assertTrue(rep["edbench_v1_unchanged"])
        c1 = rep["comparators"]["C1_publication_count"]
        c5 = rep["comparators"]["C5_equal_input_estcheck_psd"]
        self.assertTrue(c1["equal_information_fair"])
        self.assertTrue(c5["equal_information_fair"])
        self.assertGreater(c5["acceptable_accuracy"], c1["acceptable_accuracy"])
        self.assertLess(c5["mae_neff"], c1["mae_neff"])

    def test_as_of_date_masks_future_retraction(self) -> None:
        case = {
            "raw_evidence_packet": {
                "as_of_date": "2020-05-29",
                "papers": [
                    {
                        "paper_id": "p1",
                        "notice": {"notice_type": "retraction", "disclosed_at": "2020-06-04", "note": "Retracted"},
                    }
                ],
            }
        }
        pkt = _visible_packet(case)
        self.assertIsNone(pkt["papers"][0]["notice"])

    def test_ai_rag_and_quickstart_examples_execute(self) -> None:
        for rel in (
            "examples/ai_rag_corroboration/rag_dependency_check.py",
            "examples/python/quickstart_edx.py",
        ):
            proc = subprocess.run(
                [sys.executable, str(REPO_ROOT / rel)],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                check=True,
            )
            payload = json.loads(proc.stdout)
            self.assertTrue(payload["edx_v03_valid"])


if __name__ == "__main__":
    unittest.main()
