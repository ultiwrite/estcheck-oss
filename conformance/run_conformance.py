#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Generate and execute the 26-fixture cross-language EDX v0.2 Conformance Suite.

Verifies 100% agreement across THREE independent, zero-shared-runtime validators:
1. Python reference implementation (`estcheck.aletheia.edx`)
2. Independent Node.js / ESM JavaScript implementation (`packages/edx-js/bin/edx-validate.mjs`)
3. Independent Go 1.24 implementation (`packages/edx-go/cmd/edx-validate/main.go`)

Checks exact agreement on:
- `ok` boolean verdict
- Normative `error_codes` set
- Bit-for-bit `computed_sha256` under `edx-jcs-v1`
- Lossless Python vs. JS `v0.1 -> v0.2` migration byte-for-byte hash equality
"""

from __future__ import annotations

import argparse
import copy
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from estcheck.aletheia.edx import (
    compute_edx_content_sha256,
    migrate_v01_to_v02,
    validate_edx_bundle,
)

SUITE_DIR = REPO_ROOT / "conformance" / "edx-v0.2"


def _seal(doc: dict[str, Any], *, canonicalization: str = "edx-jcs-v1") -> dict[str, Any]:
    out = copy.deepcopy(doc)
    out.pop("integrity", None)
    sha = compute_edx_content_sha256(out)
    out["integrity"] = {
        "canonicalization": canonicalization,
        "content_sha256": sha,
        "estcheck_ledger_commitment": None,
    }
    return out


def _base_v02(bid: str = "urn:estcheck:edx:conformance:base") -> dict[str, Any]:
    return {
        "@context": {
            "prov": "http://www.w3.org/ns/prov#",
            "edx": "https://estcheck.com/ns/edx/v0.2#",
        },
        "$schema": "https://estcheck.com/schemas/edx/v0.2.schema.json",
        "edx_version": "0.2.0",
        "min_compatible_reader": "0.2.0",
        "id": bid,
        "type": ["prov:Bundle", "edx:EvidenceDependencyBundle"],
        "created_at": "2026-12-25T22:00:00Z",
        "license": "CC0-1.0",
        "epistemic_tier": "VALIDATED",
        "graph_completeness": "complete",
        "claim_context": "Conformance fixture",
        "epistemic_contract": {
            "is_universal_truth_score": False,
            "is_misconduct_determination": False,
            "dependency_equated_with_invalidity": False,
            "contextual_ties_non_sufficient": True,
        },
        "evidence_items": [
            {"evidence_id": "doi:10.1000/study1", "title": "Study 1", "pub_year": 2024},
            {"evidence_id": "doi:10.1000/study2", "title": "Study 2", "pub_year": 2025},
        ],
        "foundations": [
            {"foundation_id": "cohort:ukb", "foundation_type": "cohort", "label": "UK Biobank"},
        ],
        "relations": [
            {
                "relation_id": "rel:0001",
                "source_id": "doi:10.1000/study1",
                "target_id": "cohort:ukb",
                "relation_type": "SHARED_COHORT",
                "epistemic_status": "OBSERVED",
                "dependency_strength": 1.0,
                "uncertainty": 0.0,
                "provenance": "pmc_jats_xml",
                "observed_at": "2026-12-25T22:00:00Z",
                "valid_from": 2024,
                "valid_to": 2025,
            }
        ],
        "retractions": [],
        "corrections": [],
    }


def generate_fixtures() -> list[dict[str, Any]]:
    SUITE_DIR.mkdir(parents=True, exist_ok=True)
    specs: list[tuple[str, str, bool, list[str], Any]] = []

    # 1-8: Valid fixtures
    specs.append(("01_valid_v02_minimal.edx.json", "valid", True, [], _seal(_base_v02("urn:edx:01"))))

    f2 = _base_v02("urn:edx:02")
    f2["graph_completeness"] = "partial_snapshot"
    f2["scope_boundary"] = {
        "source_corpus": "NCBI PMC Open Access Subset",
        "as_of_date": "2026-12-25",
        "unobserved_scope_note": "Closed-access clinical journals unobserved.",
    }
    specs.append(("02_valid_v02_partial_snapshot_with_scope.edx.json", "valid", True, [], _seal(f2)))

    f3 = _base_v02("urn:edx:03")
    f3["relations"].append(
        {
            "relation_id": "rel:0002",
            "source_id": "doi:10.1000/study2",
            "target_id": "doi:10.1000/study1",
            "relation_type": "INDEPENDENT_CORROBORATION",
            "epistemic_status": "INFERRED",
            "dependency_strength": 0.2,
            "uncertainty": 0.4,
            "provenance": "nlp_extractor_v1",
        }
    )
    f3["conflicts"] = [
        {
            "conflict_id": "conf:001",
            "relation_ids": ["rel:0001", "rel:0002"],
            "conflict_type": "epistemic_contradiction",
            "resolution_state": "open_dispute",
            "notes": "Curator A reports shared UKB subcohort; Curator B reports disjoint replication.",
        }
    ]
    specs.append(("03_valid_v02_conflict_reconciliation.edx.json", "valid", True, [], _seal(f3)))

    f4 = _base_v02("urn:edx:04")
    f4["custom_relation_vocabularies"] = [
        {
            "relation_type": "genomics:SHARED_GWAS_SUMMARY_STATS",
            "epistemic_category": "primary_epistemic",
            "definition_uri": "https://estcheck.com/vocab/genomics#SHARED_GWAS_SUMMARY_STATS",
            "description": "Two Mendelian randomization studies share GWAS summary statistics.",
        }
    ]
    f4["relations"].append(
        {
            "relation_id": "rel:0002",
            "source_id": "doi:10.1000/study2",
            "target_id": "cohort:ukb",
            "relation_type": "genomics:SHARED_GWAS_SUMMARY_STATS",
            "epistemic_status": "OBSERVED",
            "dependency_strength": 0.95,
            "uncertainty": 0.05,
            "provenance": "ieu_opengwas",
        }
    )
    f4["x_forward_compat_flag"] = True
    f4["extensions"] = {"lab_pipeline": "nf-core/gwas", "version": 2}
    specs.append(("04_valid_v02_custom_vocab_and_extensions.edx.json", "valid", True, [], _seal(f4)))

    f5 = _base_v02("urn:edx:05")
    f5["foundations"].append({"foundation_id": "grant:NIH-R01", "foundation_type": "funding_award", "label": "NIH R01"})
    f5["relations"].append(
        {
            "relation_id": "rel:0002",
            "source_id": "doi:10.1000/study2",
            "target_id": "grant:NIH-R01",
            "relation_type": "SHARED_FUNDING",
            "epistemic_status": "OBSERVED",
            "dependency_strength": 1.0,
            "uncertainty": 0.0,
            "provenance": "crossref_funder",
            "is_primary_epistemic": False,
        }
    )
    specs.append(("05_valid_v02_contextual_non_conflation.edx.json", "valid", True, [], _seal(f5)))

    f6 = _base_v02("urn:edx:06")
    f6["graph_completeness"] = "delta_patch"
    f6["relations"][0]["confidence_interval"] = [0.65, 0.92]
    f6["relations"][0]["temporal_relation_to_notice"] = "pre_notice_retrospective_exposure"
    specs.append(("06_valid_v02_delta_patch_and_ci.edx.json", "valid", True, [], _seal(f6)))

    f7 = {
        "@context": {"prov": "http://www.w3.org/ns/prov#", "edx": "https://estcheck.com/ns/edx/v0.1#"},
        "$schema": "https://estcheck.com/schemas/edx/v0.1.schema.json",
        "edx_version": "0.1.0",
        "id": "urn:edx:07_v01",
        "created_at": "2026-12-25T20:00:00Z",
        "claim_context": "v0.1 backward compatibility fixture",
        "epistemic_contract": {
            "is_misconduct_determination": False,
            "dependency_equated_with_invalidity": False,
            "contextual_ties_non_sufficient": True,
        },
        "evidence_items": [{"evidence_id": "doi:10.1000/v01a", "title": "Legacy Study", "pub_year": 2023}],
        "foundations": [{"foundation_id": "dataset:mnist", "foundation_type": "benchmark", "label": "MNIST"}],
        "relations": [
            {
                "source_id": "doi:10.1000/v01a",
                "target_id": "dataset:mnist",
                "relation_type": "REUSED_BENCHMARK",
                "epistemic_status": "OBSERVED",
                "dependency_strength": 1.0,
                "uncertainty": 0.0,
                "provenance": "arxiv",
            }
        ],
        "retractions": [],
        "corrections": [],
    }
    specs.append(
        ("07_valid_v01_backward_compat.edx.json", "valid", True, [], _seal(f7, canonicalization="utf8-sorted-keys-compact-jcs-numbers"))
    )

    f8 = _base_v02("urn:edx:08_unicode_jcs")
    f8["claim_context"] = "Épidémiologie · α-synuclein · 日本語ベンチマーク"
    f8["extensions"] = {"neg_zero": -0.0, "int_float": 1.0, "half": 0.5, "big_int": 9007199254740991}
    specs.append(("08_valid_v02_unicode_and_jcs_numbers.edx.json", "valid", True, [], _seal(f8)))

    # 9-12: Boundary, ambiguous, adversarial-valid
    f9 = _base_v02("urn:edx:09_boundary")
    f9["relations"][0].update(
        {"dependency_strength": 0.0, "uncertainty": 1.0, "confidence_interval": [0.0, 1.0], "valid_from": 2024, "valid_to": 2024}
    )
    specs.append(("09_boundary_strength_zero_and_one.edx.json", "boundary", True, [], _seal(f9)))

    f10 = _base_v02("urn:edx:10_ambiguous")
    f10["foundations"] = []
    f10["relations"] = [
        {
            "relation_id": "rel:unres",
            "source_id": "doi:10.1000/study1",
            "target_id": "doi:10.1000/study2",
            "relation_type": "SHARED_DATASET",
            "epistemic_status": "UNRESOLVED",
            "dependency_strength": 0.0,
            "uncertainty": 1.0,
            "provenance": "incomplete_abstract_only",
        }
    ]
    specs.append(("10_ambiguous_unresolved_zero_foundations.edx.json", "ambiguous", True, [], _seal(f10)))

    f11 = _base_v02("urn:edx:11_cycle")
    f11["relations"] = [
        {
            "relation_id": "rel:c1",
            "source_id": "doi:10.1000/study1",
            "target_id": "doi:10.1000/study2",
            "relation_type": "CIRCULAR_SUPPORT",
            "epistemic_status": "OBSERVED",
            "dependency_strength": 1.0,
            "uncertainty": 0.0,
            "provenance": "audit",
        },
        {
            "relation_id": "rel:c2",
            "source_id": "doi:10.1000/study2",
            "target_id": "doi:10.1000/study1",
            "relation_type": "CIRCULAR_SUPPORT",
            "epistemic_status": "OBSERVED",
            "dependency_strength": 1.0,
            "uncertainty": 0.0,
            "provenance": "audit",
        },
    ]
    specs.append(("11_adversarial_circular_support_cycle.edx.json", "adversarial_valid", True, [], _seal(f11)))

    f12 = _base_v02("urn:edx:12_proto_key")
    f12["extensions"] = {"__proto__": {"polluted": True}, "constructor": "safe_value"}
    specs.append(("12_adversarial_proto_key_in_extensions.edx.json", "adversarial_valid", True, [], _seal(f12)))

    # 13-26: Invalid & adversarial-reject fixtures
    specs.append(("13_invalid_root_array.edx.json", "invalid", False, ["INVALID_ROOT"], [1, 2, 3]))

    f14 = _base_v02("urn:edx:14")
    f14["edx_version"] = "0.9.0"
    specs.append(("14_invalid_unsupported_version.edx.json", "invalid", False, ["UNSUPPORTED_VERSION"], _seal(f14)))

    f15 = _base_v02("urn:edx:15")
    f15["min_compatible_reader"] = "0.3.0"
    specs.append(("15_invalid_future_min_reader.edx.json", "invalid", False, ["UNSUPPORTED_VERSION"], _seal(f15)))

    f16 = _base_v02("urn:edx:16")
    del f16["graph_completeness"]
    specs.append(
        ("16_invalid_missing_completeness.edx.json", "invalid", False, ["INVALID_COMPLETENESS", "MISSING_REQUIRED_FIELD"], _seal(f16))
    )

    f17 = _base_v02("urn:edx:17")
    f17["epistemic_contract"]["contextual_ties_non_sufficient"] = False
    specs.append(("17_invalid_contextual_conflation_contract.edx.json", "invalid", False, ["INVALID_CONTRACT"], _seal(f17)))

    f18 = _base_v02("urn:edx:18")
    f18["relations"][0]["relation_type"] = "SHARED_FUNDING"
    f18["relations"][0]["is_primary_epistemic"] = True
    specs.append(("18_invalid_contextual_edge_marked_primary.edx.json", "invalid", False, ["INVALID_CONTRACT"], _seal(f18)))

    f19 = _base_v02("urn:edx:19")
    f19["relations"][0]["relation_type"] = "genomics:UNDECLARED_TYPE"
    specs.append(("19_invalid_undeclared_custom_relation.edx.json", "invalid", False, ["INVALID_RELATION_TYPE"], _seal(f19)))

    f20 = _base_v02("urn:edx:20")
    f20["custom_relation_vocabularies"] = [
        {"relation_type": "BAD FORMAT", "epistemic_category": "invalid_cat", "definition_uri": ""}
    ]
    specs.append(("20_invalid_bad_custom_vocab_syntax.edx.json", "invalid", False, ["INVALID_CUSTOM_VOCAB"], _seal(f20)))

    f21 = _base_v02("urn:edx:21")
    f21["relations"][0]["target_id"] = "cohort:does_not_exist"
    specs.append(("21_invalid_dangling_target_ref.edx.json", "invalid", False, ["DANGLING_REFERENCE"], _seal(f21)))

    f22 = _base_v02("urn:edx:22")
    f22["evidence_items"].append({"evidence_id": "doi:10.1000/study1", "title": "Dup"})
    specs.append(("22_invalid_duplicate_evidence_id.edx.json", "invalid", False, ["DUPLICATE_ID"], _seal(f22)))

    f23 = _base_v02("urn:edx:23")
    f23["relations"][0]["valid_from"] = 2025
    f23["relations"][0]["valid_to"] = 2020
    specs.append(("23_invalid_inverted_temporal_range.edx.json", "invalid", False, ["INVALID_TEMPORAL_RANGE"], _seal(f23)))

    f24 = _base_v02("urn:edx:24")
    f24["relations"][0]["confidence_interval"] = [0.8, 0.4]
    specs.append(("24_invalid_out_of_range_ci.edx.json", "invalid", False, ["INVALID_RANGE"], _seal(f24)))

    f25 = _base_v02("urn:edx:25")
    f25["conflicts"] = [
        {
            "conflict_id": "c_bad",
            "relation_ids": ["rel:0001", "rel:missing_999"],
            "conflict_type": "epistemic_contradiction",
            "resolution_state": "open_dispute",
        }
    ]
    specs.append(("25_invalid_conflict_dangling_relation.edx.json", "invalid", False, ["DANGLING_REFERENCE"], _seal(f25)))

    f26 = _seal(_base_v02("urn:edx:26_tampered"))
    f26["relations"][0]["dependency_strength"] = 0.25  # tamper AFTER sealing!
    specs.append(("26_invalid_tampered_sha256.edx.json", "adversarial_invalid", False, ["INTEGRITY_MISMATCH"], f26))

    manifest_entries = []
    for fname, category, expected_ok, expected_codes, payload in specs:
        fpath = SUITE_DIR / fname
        fpath.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        manifest_entries.append(
            {
                "file": fname,
                "category": category,
                "expected_ok": expected_ok,
                "expected_error_codes": sorted(expected_codes),
            }
        )

    manifest = {
        "schema_version": "estcheck.edx.conformance-manifest.v2",
        "edx_spec_version": "0.2.0",
        "fixture_count": len(manifest_entries),
        "fixtures": manifest_entries,
    }
    (SUITE_DIR / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest_entries


def run_cross_language_conformance(*, regenerate: bool = False) -> dict[str, Any]:
    if regenerate or not (SUITE_DIR / "manifest.json").exists():
        generate_fixtures()
    manifest = json.loads((SUITE_DIR / "manifest.json").read_text(encoding="utf-8"))
    js_cli = REPO_ROOT / "packages" / "edx-js" / "bin" / "edx-validate.mjs"
    go_dir = REPO_ROOT / "packages" / "edx-go"

    with tempfile.TemporaryDirectory(prefix="edx_go_bin_") as tmp:
        go_bin = Path(tmp) / "edx-validate"
        subprocess.run(
            ["go", "build", "-o", str(go_bin), "./cmd/edx-validate"],
            cwd=str(go_dir),
            check=True,
            capture_output=True,
            text=True,
        )

        results = []
        all_passed = True
        for entry in manifest["fixtures"]:
            fpath = SUITE_DIR / entry["file"]
            doc = json.loads(fpath.read_text(encoding="utf-8"))
            py_res = validate_edx_bundle(doc)

            js_proc = subprocess.run(["node", str(js_cli), str(fpath)], capture_output=True, text=True)
            js_res = json.loads(js_proc.stdout)

            go_proc = subprocess.run([str(go_bin), str(fpath)], capture_output=True, text=True)
            go_res = json.loads(go_proc.stdout)

            exp_ok = entry["expected_ok"]
            exp_codes = sorted(entry["expected_error_codes"])

            ok_agree = (py_res["ok"] == js_res["ok"] == go_res["ok"] == exp_ok)
            codes_agree = (py_res["error_codes"] == js_res["error_codes"] == go_res["error_codes"] == exp_codes)
            sha_agree = True
            if isinstance(doc, dict):
                sha_agree = (
                    py_res.get("computed_sha256") == js_res.get("computed_sha256") == go_res.get("computed_sha256")
                    and bool(py_res.get("computed_sha256"))
                )
            passed = ok_agree and codes_agree and sha_agree
            if not passed:
                all_passed = False
            results.append(
                {
                    "file": entry["file"],
                    "category": entry["category"],
                    "expected_ok": exp_ok,
                    "ok_3way_agree": ok_agree,
                    "error_codes_3way_agree": codes_agree,
                    "sha256_3way_agree": sha_agree,
                    "passed": passed,
                    "py_codes": py_res["error_codes"],
                    "js_codes": js_res["error_codes"],
                    "go_codes": go_res["error_codes"],
                }
            )

        # Also verify live Campaign O bundle (324 papers, 436 relations) across all 3 languages!
        camp_o_path = REPO_ROOT / "site" / "data" / "campaign_o_ai_eval.edx.json"
        camp_o_3way = {}
        if camp_o_path.exists():
            py_o = validate_edx_bundle(json.loads(camp_o_path.read_text(encoding="utf-8")))
            js_o = json.loads(subprocess.run(["node", str(js_cli), str(camp_o_path)], capture_output=True, text=True).stdout)
            go_o = json.loads(subprocess.run([str(go_bin), str(camp_o_path)], capture_output=True, text=True).stdout)
            camp_o_3way = {
                "all_ok": bool(py_o["ok"] and js_o["ok"] and go_o["ok"]),
                "sha256_3way_equal": py_o["computed_sha256"] == js_o["computed_sha256"] == go_o["computed_sha256"],
                "sha256": py_o["computed_sha256"],
            }
            if not (camp_o_3way["all_ok"] and camp_o_3way["sha256_3way_equal"]):
                all_passed = False

        # Verify Python vs. JS lossless v0.1 -> v0.2 migration produces bit-for-bit identical SHA-256!
        v01_fixture = SUITE_DIR / "07_valid_v01_backward_compat.edx.json"
        py_mig = migrate_v01_to_v02(json.loads(v01_fixture.read_text(encoding="utf-8")))
        js_mig_code = f"""
import {{ readFileSync }} from 'node:fs';
import {{ migrateV01ToV02, validateEdxBundle }} from '{(REPO_ROOT / "packages/edx-js/src/index.mjs").as_posix()}';
const doc = JSON.parse(readFileSync('{v01_fixture.as_posix()}', 'utf8'));
const mig = await migrateV01ToV02(doc);
const val = await validateEdxBundle(mig);
console.log(JSON.stringify({{ ok: val.ok, sha256: mig.integrity.content_sha256 }}));
"""
        js_mig = json.loads(subprocess.run(["node", "--input-type=module", "-e", js_mig_code], capture_output=True, text=True, check=True).stdout)
        mig_agree = (py_mig["integrity"]["content_sha256"] == js_mig["sha256"]) and js_mig["ok"] and validate_edx_bundle(py_mig)["ok"]
        if not mig_agree:
            all_passed = False

    return {
        "schema_version": "estcheck.edx.conformance-report.v2",
        "validators": [
            "python:estcheck.aletheia.edx",
            "javascript:packages/edx-js (Node 22 ESM)",
            "go:packages/edx-go (Go 1.24 stdlib)",
        ],
        "all_passed": all_passed,
        "fixtures_passed": sum(1 for r in results if r["passed"]),
        "fixtures_total": len(results),
        "live_campaign_o_3way": camp_o_3way,
        "v01_to_v02_migration_py_js_bit_exact": mig_agree,
        "migrated_v02_sha256": py_mig["integrity"]["content_sha256"],
        "results": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate & run 3-language EDX v0.2 conformance suite.")
    parser.add_argument("--generate", action="store_true", help="Regenerate fixtures before running")
    parser.add_argument("--out", help="Write conformance JSON report to path")
    args = parser.parse_args()
    rep = run_cross_language_conformance(regenerate=args.generate)
    txt = json.dumps(rep, indent=2)
    if args.out:
        Path(args.out).write_text(txt + "\n", encoding="utf-8")
    print(txt)
    return 0 if rep["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
