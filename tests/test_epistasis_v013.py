# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Comprehensive tests for Project EPISTASIS (EstCheck v0.13.0)."""

from __future__ import annotations

import io
import itertools
import json
import math
import sys
import zipfile
from pathlib import Path

from estcheck.aletheia.epistasis.certified_mers import (
    CERT_STATUSES,
    compute_certified_mers,
    _pool_sig,
)
from estcheck.aletheia.epistasis.consequence import (
    apply_counterfactual_perturbation,
    evaluate_estimator_sensitivity,
    evaluate_loo_fragility,
)
from estcheck.aletheia.epistasis.discovery_methods import (
    evidence_depreciation_curve,
    extraction_fragility_gap,
    overlap_adjusted_disagreement,
)
from estcheck.aletheia.epistasis.extractors import (
    StudyDatum,
    detect_estimand_scale,
    enforce_scale_lock,
    extract_table_rows,
    extract_xml_article_multiscale,
    transform_binary_2x2,
    transform_correlation,
    transform_incidence_rate,
    transform_proportion,
)
from estcheck.aletheia.epistasis.forest_plot import (
    reconstruct_forest_pdf,
    reconstruct_forest_svg,
    render_synthetic_forest_pdf,
    render_synthetic_forest_svg,
)
from estcheck.aletheia.epistasis.propagation import (
    apply_published_correction,
    classify_temporal_exposure,
    trace_correction_propagation,
)
from estcheck.aletheia.epistasis.supplements import (
    parse_csv_bytes,
    parse_docx_bytes,
    parse_xlsx_bytes,
)
from estcheck.aletheia.epistasis.workflows import (
    compare_reconstructions,
    evaluate_dependency_sensitivity,
    evaluate_study_influence,
    export_reproduction_receipt,
    reconstruct_evidence,
    verify_reproduction_receipt,
)


def test_scale_transforms_and_zero_events() -> None:
    # Fisher's z
    z, vz = transform_correlation(0.5, 103)
    assert math.isclose(z, math.atanh(0.5), rel_tol=1e-12)
    assert math.isclose(vz, 0.01, rel_tol=1e-12)
    assert transform_correlation(1.0, 50) is None
    assert transform_correlation(0.2, 3) is None

    # Logit proportion with & without boundary continuity correction
    lp, vp = transform_proportion(0, 20)
    assert math.isclose(lp, math.log(0.5 / 20.5), rel_tol=1e-12)
    assert math.isclose(vp, 1.0 / 0.5 + 1.0 / 20.5, rel_tol=1e-12)
    assert transform_proportion(25, 20) is None

    # Log incidence rate
    lr, vr = transform_incidence_rate(0, 100.0)
    assert math.isclose(lr, math.log(0.5 / 100.0), rel_tol=1e-12)
    assert math.isclose(vr, 2.0, rel_tol=1e-12)
    assert transform_incidence_rate(5, 0.0) is None

    # Binary 2x2
    yi, vi = transform_binary_2x2(10, 50, 5, 50, scale="log_or")
    assert yi > 0 and vi > 0


def test_scale_lock_refuses_heterogeneous_pooling() -> None:
    s1 = StudyDatum("a", "A", 0.3, 0.04, estimand_scale="log_or")
    s2 = StudyDatum("b", "B", 0.2, 0.05, estimand_scale="smd")
    try:
        enforce_scale_lock([s1, s2])
        raise AssertionError("Expected ValueError for heterogeneous scales")
    except ValueError as exc:
        assert "Heterogeneous estimand scales" in str(exc)
    try:
        evaluate_estimator_sensitivity([s1, s2])
        raise AssertionError("Expected ValueError for heterogeneous scales")
    except ValueError as exc:
        assert "Heterogeneous estimand scales" in str(exc)


def test_multiscale_extractor_log_hr_body_scale_and_exclusion() -> None:
    # 1. Explicit log(HR) + SE table
    headers = ["Study", "log(HR)", "SE"]
    rows = [
        ["Alpha 2020", "0.35", "0.12"],
        ["Beta 2021", "0.52", "0.15"],
        ["Gamma 2022", "0.18", "0.10"],
        ["Pooled", "0.33", "0.07"],
    ]
    syns = extract_table_rows(headers, rows, pmcid="PMC1", table_id="t1", caption="Survival analysis")
    assert len(syns) == 1
    assert syns[0].estimand_scale == "log_hr"
    assert len(syns[0].studies) == 3
    assert syns[0].reported_pooled is not None

    # 2. Ambiguous table resolved via body text (explicitly tagged!)
    syns_b = extract_table_rows(
        ["Study", "Estimate (95% CI)"],
        [["A 2019", "1.40 (1.10-1.78)"], ["B 2020", "1.25 (0.98-1.59)"], ["C 2021", "1.62 (1.20-2.18)"]],
        pmcid="PMC2",
        table_id="t2",
        caption="Primary outcome",
        body_context="All effects are reported as Hazard Ratios (HR) in Table 2.",
    )
    assert len(syns_b) == 1
    assert syns_b[0].estimand_scale == "log_hr"
    assert syns_b[0].scale_source == "body_text_resolved"
    assert "scale_resolved_from_body_text_requires_spot_check" in syns_b[0].warnings

    # 3. Table 1 baseline characteristics MUST be excluded
    assert extract_table_rows(
        ["Study", "Estimate (95% CI)"],
        [["A", "1.2 (0.9-1.6)"], ["B", "1.3 (0.8-2.0)"], ["C", "1.1 (0.7-1.7)"]],
        caption="Table 1. Baseline demographic characteristics",
    ) == []


def test_xml_article_multiscale_smoke() -> None:
    xml = b"""<?xml version="1.0"?>
    <article>
      <front><article-meta><title-group><article-title>Test Meta</article-title></title-group></article-meta></front>
      <body>
        <p>Pooled hazard ratios are presented in <xref ref-type="table" rid="T1">Table 1</xref>.</p>
        <table-wrap id="T1">
          <caption><title>Individual study results</title></caption>
          <table>
            <thead><tr><th>Study</th><th>HR (95% CI)</th></tr></thead>
            <tbody>
              <tr><td>Smith 2019 [1]</td><td>1.45 (1.10, 1.91)</td></tr>
              <tr><td>Jones 2020</td><td>1.22 (0.95, 1.57)</td></tr>
              <tr><td>Lee 2021</td><td>1.60 (1.25, 2.05)</td></tr>
              <tr><td>Overall</td><td>1.41 (1.19, 1.67)</td></tr>
            </tbody>
          </table>
        </table-wrap>
      </body>
      <back><ref-list><ref id="r1"><label>1</label><pub-id pub-id-type="doi">10.1000/retr.example</pub-id></ref></ref-list></back>
    </article>"""
    res = extract_xml_article_multiscale(xml, pmcid="PMC999999", rw_map={"10.1000/retr.example": "retracted"})
    assert len(res["syntheses"]) == 1
    syn = res["syntheses"][0]
    assert syn.estimand_scale == "log_hr"
    assert len(syn.studies) == 3
    assert syn.studies[0].retraction_status == "retracted"
    assert syn.reported_pooled is not None


def test_supplements_csv_xlsx_docx() -> None:
    csv_data = b"Study,OR,95% CI\nA 2020,1.50 (1.10-2.05)\nB 2021,1.30 (0.95-1.78)\nC 2022,1.80 (1.25-2.59)\n"
    s_csv = parse_csv_bytes(csv_data, filename="data.csv", caption="Odds ratio analysis")
    assert len(s_csv) == 1 and s_csv[0].source_provenance == "supplement_csv"

    # Minimal DOCX with one wordprocessingML table
    doc_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
      <w:body>
        <w:p><w:r><w:t>Risk ratio summary</w:t></w:r></w:p>
        <w:tbl>
          <w:tr><w:tc><w:p><w:r><w:t>Study</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>RR (95% CI)</w:t></w:r></w:p></w:tc></w:tr>
          <w:tr><w:tc><w:p><w:r><w:t>S1 2019</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>1.40 (1.05, 1.87)</w:t></w:r></w:p></w:tc></w:tr>
          <w:tr><w:tc><w:p><w:r><w:t>S2 2020</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>1.15 (0.90, 1.47)</w:t></w:r></w:p></w:tc></w:tr>
          <w:tr><w:tc><w:p><w:r><w:t>S3 2021</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>1.55 (1.20, 2.00)</w:t></w:r></w:p></w:tc></w:tr>
        </w:tbl>
      </w:body>
    </w:document>""".encode("utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", doc_xml)
    s_docx = parse_docx_bytes(buf.getvalue(), filename="supp.docx")
    assert len(s_docx) == 1 and s_docx[0].source_provenance == "supplement_docx"

    # XLSX round-trip if openpyxl available
    try:
        import openpyxl  # type: ignore[import-untyped]
    except ImportError:
        return
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "OddsRatios"
    ws.append(["Study", "OR", "Lower", "Upper"])
    ws.append(["Trial 1", 1.4, 1.0, 1.96])
    ws.append(["Trial 2", 1.6, 1.1, 2.33])
    ws.append(["Trial 3", 1.25, 0.92, 1.70])
    xbuf = io.BytesIO()
    wb.save(xbuf)
    s_xlsx = parse_xlsx_bytes(xbuf.getvalue(), filename="meta.xlsx")
    assert len(s_xlsx) == 1 and s_xlsx[0].source_provenance == "supplement_xlsx"


def test_forest_plot_svg_pdf_and_abstention() -> None:
    gt = [("A 2019", 1.45, 1.05, 2.00), ("B 2020", 0.85, 0.60, 1.20), ("C 2021", 2.10, 1.40, 3.15)]
    svg = render_synthetic_forest_svg(gt, ticks=[0.5, 1.0, 2.0, 4.0], log_scale=True, include_printed=False)
    r_svg = reconstruct_forest_svg(svg, estimand_scale="log_or")
    assert r_svg.status == "RECONSTRUCTED" and len(r_svg.studies) == 3
    for s, g in zip(r_svg.studies, gt):
        assert s.value_origin == "geometric"
        assert s.extraction_uncertainty_se > 0
        assert abs(s.yi - math.log(g[1])) < 0.005

    pdf = render_synthetic_forest_pdf(gt, ticks=[0.5, 1.0, 2.0, 4.0], log_scale=True, include_printed=False)
    r_pdf = reconstruct_forest_pdf(pdf, estimand_scale="log_or")
    assert r_pdf.status == "RECONSTRUCTED" and len(r_pdf.studies) == 3
    assert max(abs(s.yi - math.log(g[1])) for s, g in zip(r_pdf.studies, gt)) < 0.005

    # Abstention on bad ticks
    bad = svg.replace(">2<", ">0.7<")
    assert reconstruct_forest_svg(bad, estimand_scale="log_or").status == "ABSTAINED"


def test_certified_mers_matches_brute_force_oracle() -> None:
    ids = [f"S{i}" for i in range(6)]
    yi = [0.65, 0.55, 0.10, 0.08, 0.05, 0.02]
    vi = [0.04, 0.05, 0.06, 0.06, 0.07, 0.08]
    res = compute_certified_mers(ids, yi, vi, max_depth=5, max_evals=5000)
    assert res["certification_status"] in CERT_STATUSES
    assert res["certification_status"] == "PROVEN_EXACT"

    # Brute-force oracle
    from estcheck.aletheia.aletheia_ii.math_frontier import _fe_fast_sig

    def _bf(idxs: list[int]) -> str:
        ws = sum(1.0 / vi[i] for i in idxs)
        wys = sum(yi[i] / vi[i] for i in idxs)
        cs, est = _fe_fast_sig(ws, wys)
        return "null" if not cs else ("sig_pos" if est > 0 else "sig_neg")

    all_idx = list(range(len(ids)))
    b_c = _bf(all_idx)
    oracle_min = None
    for d in range(1, len(ids)):
        for comb in itertools.combinations(all_idx, d):
            keep = [i for i in all_idx if i not in set(comb)]
            if _bf(keep) != b_c:
                oracle_min = d
                break
        if oracle_min is not None:
            break
    assert res["exact_mers_size"] == oracle_min
    assert res["lower_bound"] == res["upper_bound"] == oracle_min


def test_discovery_methods_and_counterexamples() -> None:
    # 1. Extraction fragility gap vanishes when sigma_ext -> 0
    g_tiny = extraction_fragility_gap([0.3, 0.4, 0.35], [0.02, 0.03, 0.025], [1e-5, 1e-5, 1e-5])
    assert abs(g_tiny["delta_f_ext_ci_inflation"]) < 1e-6
    g_big = extraction_fragility_gap([0.25, 0.22, 0.28], [0.015, 0.015, 0.015], [0.25, 0.25, 0.25])
    assert g_big["delta_f_ext_ci_inflation"] > 0.5
    assert g_big["induced_false_null_crossing"] is True

    # 2. Evidence depreciation without reversal counterexample!
    dep = evidence_depreciation_curve([0.5, 0.5, 0.5, 0.5], [0.04, 0.04, 0.04, 0.04], [2021, 2022, None, None], t0=2020, horizon_years=5)
    assert math.isclose(dep["final_D_t"], 0.5, rel_tol=1e-9)
    assert dep["survival_half_life_years"] == 2.0
    assert dep["depreciation_without_reversal_counterexample"] is True

    # 3. Overlap-adjusted disagreement lowers variance vs naive
    sa = {"s1": (0.4, 0.04), "s2": (0.3, 0.05), "s3": (0.5, 0.06)}
    sb = {"s1": (0.4, 0.04), "s2": (0.3, 0.05), "s4": (0.2, 0.06)}
    zo = overlap_adjusted_disagreement(sa, sb)
    assert zo["n_overlap"] == 2
    assert zo["var_overlap_adjusted"] < zo["var_naive"]


def test_propagation_and_reproduction_receipt_roundtrip() -> None:
    assert classify_temporal_exposure("2020-01-01", "2019-06-01")["window"] == "pre_notice"
    assert classify_temporal_exposure("2020-01-01", "2020-06-01")["window"] == "grace_period_0_12m"
    assert classify_temporal_exposure("2020-01-01", "2022-01-01")["eligible_post_12m"] is True

    syn = {"studies": [{"doi": "10.1000/abc", "yi": 0.4, "vi": 0.05, "retraction_status": "active"}]}
    corr = apply_published_correction(syn, target_doi="10.1000/abc", notice_type="retraction", notice_date="2021-03-10")
    assert syn["studies"][0]["retraction_status"] == "active"  # original immutable
    assert corr["studies"][0]["retraction_status"] == "retraction"
    assert len(corr["correction_history"]) == 1

    prop = trace_correction_propagation(
        "10.1000/retr",
        "2020-01-01",
        "retraction",
        [
            {"id": "d1", "pub_date": "2022-01-01", "has_crossref_update": True},
            {"id": "d2", "pub_date": "2022-06-01", "has_crossref_update": False},
            {"id": "d3", "pub_date": "2019-01-01", "has_crossref_update": False},
        ],
    )
    assert prop["counts"]["post_12m_exposed"] == 2
    assert prop["post_12m_update_rate"] == 0.5

    receipt = export_reproduction_receipt(
        tier="tier1_offline",
        release_version="0.13.0",
        checks=[{"name": "demo", "passed": True}],
        elapsed_seconds=1.23,
    )
    assert verify_reproduction_receipt(receipt)["valid"] is True
    tampered = json.loads(json.dumps(receipt))
    tampered["checks"][0]["passed"] = False
    assert verify_reproduction_receipt(tampered)["valid"] is False


def test_unified_workflow_contracts_and_independent_ref() -> None:
    payload = {
        "estimand_scale": "log_or",
        "studies": [
            {"study_id": "s1", "yi": 0.4, "vi": 0.04, "cluster_id": "c1"},
            {"study_id": "s2", "yi": 0.35, "vi": 0.05, "cluster_id": "c1"},
            {"study_id": "s3", "yi": 0.5, "vi": 0.06, "cluster_id": "c2"},
            {"study_id": "s4", "yi": 0.25, "vi": 0.05, "cluster_id": "c3"},
        ],
    }
    r = reconstruct_evidence(payload)
    assert r["synthesis"]["has_repeated_clusters"] is True
    inf = evaluate_study_influence(payload)
    assert inf["certified_mers"]["certification_status"] in CERT_STATUSES
    dep = evaluate_dependency_sensitivity(payload)
    assert dep["n_unique_clusters"] == 3
    cmp = compare_reconstructions({"review_a": payload["studies"], "review_b": payload["studies"][:3]})
    assert cmp["n_overlap"] == 3

    # Independent pure-stdlib reference check
    ref_dir = str(Path(__file__).resolve().parent.parent / "reproduce" / "epistasis_reference")
    if ref_dir not in sys.path:
        sys.path.insert(0, ref_dir)
    import independent_meta_ref as ref  # type: ignore[import-not-found]

    yi = [s["yi"] for s in payload["studies"]]
    vi = [s["vi"] for s in payload["studies"]]
    ec_reml = r["synthesis"]["estimators"]["REML"]
    rf_reml = ref.ref_pool_re(yi, vi, estimator="REML")
    assert abs(ec_reml["estimate"] - rf_reml["estimate"]) < 1e-6
    assert abs(ec_reml["se"] - rf_reml["se"]) < 1e-6


import unittest


class TestEpistasisV013(unittest.TestCase):
    """Unittest runner wrapper for ops/run_tests.py compatibility."""

    def test_01_scale_transforms_and_zero_events(self) -> None:
        test_scale_transforms_and_zero_events()

    def test_02_scale_lock_refuses_heterogeneous_pooling(self) -> None:
        test_scale_lock_refuses_heterogeneous_pooling()

    def test_03_multiscale_extractor_log_hr_body_scale_and_exclusion(self) -> None:
        test_multiscale_extractor_log_hr_body_scale_and_exclusion()

    def test_04_xml_article_multiscale_smoke(self) -> None:
        test_xml_article_multiscale_smoke()

    def test_05_supplements_csv_xlsx_docx(self) -> None:
        test_supplements_csv_xlsx_docx()

    def test_06_forest_plot_svg_pdf_and_abstention(self) -> None:
        test_forest_plot_svg_pdf_and_abstention()

    def test_07_certified_mers_matches_brute_force_oracle(self) -> None:
        test_certified_mers_matches_brute_force_oracle()

    def test_08_discovery_methods_and_counterexamples(self) -> None:
        test_discovery_methods_and_counterexamples()

    def test_09_propagation_and_reproduction_receipt_roundtrip(self) -> None:
        test_propagation_and_reproduction_receipt_roundtrip()

    def test_10_unified_workflow_contracts_and_independent_ref(self) -> None:
        test_unified_workflow_contracts_and_independent_ref()


if __name__ == "__main__":
    unittest.main()
