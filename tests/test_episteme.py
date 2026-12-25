# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Unit and integration tests for Project EPISTEME (metrics, graph, extractors, 5-tier validation, CLI)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from estcheck.aletheia.episteme import DEPENDENCY_EDGE_TYPES, DEPENDENCY_STATES
from estcheck.aletheia.episteme.extractors import (
    classify_retraction_citation_context,
    extract_evidence_origins_from_jats,
    extract_meta_analysis_primary_studies_from_jats,
    extract_retraction_citing_contexts_from_jats,
    populate_graph_from_jats_extractions,
)
from estcheck.aletheia.episteme.graph import (
    DependencyEdge,
    EvidenceDependencyGraph,
    ensure_episteme_tables,
    export_dependency_schema,
)
from estcheck.aletheia.episteme.metrics import (
    build_dependency_adjusted_evidence_graph,
    compute_corrected_covered_area_and_overlap,
    compute_effective_evidence_origin_diversity,
    compute_epistemic_concentration_index,
    compute_replication_independence_index,
    compute_spof_and_counterfactual_resilience,
    compute_temporal_dependency_accumulation,
    summarize_graph_episteme_bundle,
)
from estcheck.aletheia.episteme.validation import (
    run_sensitivity_suite,
    run_tier1_holdout_validation,
    run_tier4_adjudicated_benchmarks,
)


SAMPLE_COHORT_JATS = """<article>
  <front>
    <article-meta>
      <article-id pub-id-type="pmc">PMC9900001</article-id>
      <article-id pub-id-type="doi">10.1234/test.episteme.1</article-id>
      <title-group><article-title>Two-sample Mendelian randomization of biomarker X using UK Biobank and FinnGen</article-title></title-group>
      <pub-date pub-type="epub"><year>2024</year></pub-date>
    </article-meta>
  </front>
  <body>
    <sec sec-type="intro"><title>Introduction</title><p>Framingham Heart Study previously explored observational correlations.</p></sec>
    <sec sec-type="methods"><title>Materials and Methods</title>
      <p>GWAS summary statistics were obtained from UK Biobank and FinnGen via IEU OpenGWAS (ieu-a-7). Analyses used TwoSampleMR and MR-PRESSO in R version 4.3.1.</p>
    </sec>
  </body>
  <back><notes notes-type="data-availability"><p>Expression replication used GSE14520.</p></notes></back>
</article>"""

SAMPLE_META_REVIEW_1 = """<article>
  <front><article-meta><article-id pub-id-type="pmc">PMC8800001</article-id><pub-date><year>2023</year></pub-date></article-meta></front>
  <body>
    <sec><title>Results</title>
      <table-wrap id="t1"><caption><title>Characteristics of included studies</title></caption>
        <table><tbody>
          <tr><td>Trial A <xref ref-type="bibr" rid="r1">[1]</xref></td></tr>
          <tr><td>Trial B <xref ref-type="bibr" rid="r2">[2]</xref></td></tr>
          <tr><td>Trial C <xref ref-type="bibr" rid="r3">[3]</xref></td></tr>
          <tr><td>Trial D <xref ref-type="bibr" rid="r4">[4]</xref></td></tr>
        </tbody></table>
      </table-wrap>
    </sec>
  </body>
  <back><ref-list>
    <ref id="r1"><mixed-citation><pub-id pub-id-type="doi">10.1056/NEJMoa1911303</pub-id><year>2019</year></mixed-citation></ref>
    <ref id="r2"><mixed-citation><pub-id pub-id-type="doi">10.1056/NEJMoa2022190</pub-id><year>2020</year></mixed-citation></ref>
    <ref id="r3"><mixed-citation><pub-id pub-id-type="doi">10.1056/NEJMoa2107038</pub-id><year>2021</year></mixed-citation></ref>
    <ref id="r4"><mixed-citation><pub-id pub-id-type="doi">10.1056/NEJMoa2206286</pub-id><year>2022</year></mixed-citation></ref>
  </ref-list></back>
</article>"""

SAMPLE_META_REVIEW_2 = SAMPLE_META_REVIEW_1.replace("PMC8800001", "PMC8800002").replace(
    "10.1056/NEJMoa2206286", "10.1016/S0140-6736(22)01500-0"
)

SAMPLE_RETRACT_CITING_JATS = """<article>
  <front><article-meta><article-id pub-id-type="pmc">PMC7700001</article-id><article-id pub-id-type="doi">10.1234/citer.1</article-id><pub-date><year>2024</year></pub-date></article-meta></front>
  <body>
    <sec><title>Discussion</title>
      <p>Our clinical trial results are consistent with earlier reports that demonstrated significant mortality reduction <xref ref-type="bibr" rid="r1">[1]</xref>.</p>
      <p>Note that a separate study <xref ref-type="bibr" rid="r2">[2]</xref> was subsequently retracted due to data fabrication.</p>
    </sec>
  </body>
  <back><ref-list>
    <ref id="r1"><mixed-citation><pub-id pub-id-type="doi">10.9999/retracted.one</pub-id></mixed-citation></ref>
    <ref id="r2"><mixed-citation><pub-id pub-id-type="doi">10.9999/retracted.two</pub-id></mixed-citation></ref>
  </ref-list></back>
</article>"""


class TestEpistemeCore(unittest.TestCase):
    def test_schema_spec_complete(self) -> None:
        spec = export_dependency_schema()
        self.assertEqual(spec["license"], "Apache-2.0")
        self.assertFalse(spec["epistemic_contract"]["dependency_equals_misconduct"])
        self.assertEqual(len(spec["seven_non_interchangeable_quantities"]), 7)
        self.assertEqual(set(spec["dependency_edge_types"]), set(DEPENDENCY_EDGE_TYPES))
        self.assertEqual(set(spec["dependency_states"]), set(DEPENDENCY_STATES))

    def test_diversity_inflation_spof_and_temporal_instruments(self) -> None:
        # 10 papers where 8 use UKB alone, 1 uses UKB+FinnGen, 1 uses NHANES
        pub_origins = {f"P{i}": {"cohort:uk_biobank"} for i in range(8)}
        pub_origins["P8"] = {"cohort:uk_biobank", "cohort:finngen"}
        pub_origins["P9"] = {"cohort:nhanes"}

        div = compute_effective_evidence_origin_diversity(pub_origins, n_bootstrap=100)
        self.assertEqual(div["publication_count"], 10)
        self.assertEqual(div["raw_origin_richness_S"], 3)
        self.assertLess(div["effective_origin_diversity_D2"], 1.5)
        self.assertGreater(div["apparent_evidence_inflation_ratio_I2"], 6.0)
        self.assertEqual(len(div["bootstrap_95ci"]["D2_inv_simpson"]), 2)

        adj = build_dependency_adjusted_evidence_graph(pub_origins)
        self.assertAlmostEqual(adj["raw_publication_support"], 10.0)
        self.assertLess(adj["dependency_adjusted_support"], 3.5)

        spof = compute_spof_and_counterfactual_resilience(pub_origins)
        self.assertEqual(spof["spof_origins"][0]["origin_id"], "cohort:uk_biobank")
        # Removing UKB collapses 8 of 10 papers (only P8[FinnGen] and P9[NHANES] survive)
        self.assertAlmostEqual(spof["counterfactual_removals"][0]["surviving_fraction"], 0.2, places=3)
        self.assertAlmostEqual(spof["counterfactual_removals"][0]["collapse_fraction"], 0.8, places=3)

        dated = [(2020 + (i // 3), f"P{i}", pub_origins[f"P{i}"]) for i in range(10)]
        temp = compute_temporal_dependency_accumulation(dated)
        self.assertEqual(temp["first_year"], 2020)
        self.assertGreater(temp["inflation_I2_annual_slope"], 0.5)

        rep = compute_replication_independence_index(pub_origins)
        self.assertLess(rep["data_independent_pair_fraction"], 0.30)

        eci = compute_epistemic_concentration_index(pub_origins=pub_origins)
        self.assertGreater(eci["epistemic_concentration_index"], 0.65)

    def test_cca_meta_analysis_overlap(self) -> None:
        r1 = extract_meta_analysis_primary_studies_from_jats(SAMPLE_META_REVIEW_1)
        r2 = extract_meta_analysis_primary_studies_from_jats(SAMPLE_META_REVIEW_2)
        self.assertTrue(r1["ok"] and r2["ok"])
        self.assertEqual(r1["extraction_mode"], "table_wrap_included_studies")
        self.assertEqual(r1["dependency_state"], "CONFIRMED")
        mapping = {
            r1["review_id"]: {s["study_id"] for s in r1["primary_studies"]},
            r2["review_id"]: {s["study_id"] for s in r2["primary_studies"]},
        }
        cca = compute_corrected_covered_area_and_overlap(mapping, n_bootstrap=0)
        # 5 unique primary studies across 2 reviews, 8 total occurrences -> CCA = (8-5)/(10-5) = 0.60
        self.assertAlmostEqual(cca["cca"], 0.60, places=4)
        self.assertEqual(cca["cca_band_pieper_2014"], "very_high_gt15pct")
        self.assertLess(cca["episteme_effective_independent_reviews"], 2.0)

    def test_jats_extraction_and_duckdb_persistence(self) -> None:
        ext = extract_evidence_origins_from_jats(SAMPLE_COHORT_JATS)
        self.assertTrue(ext["ok"])
        origin_map = {o["origin_id"]: o for o in ext["origins"]}
        self.assertEqual(origin_map["cohort:uk_biobank"]["dependency_state"], "CONFIRMED")
        self.assertEqual(origin_map["cohort:framingham"]["dependency_state"], "INFERRED")
        self.assertTrue(any(a["accession"] == "GSE14520" for a in ext["accessions"]))
        self.assertTrue(any(p["origin_id"] == "pipe:twosamplemr" for p in ext["pipelines"]))

        g = populate_graph_from_jats_extractions([ext])
        bundle = summarize_graph_episteme_bundle(g, n_bootstrap=20)
        self.assertEqual(bundle["graph_summary"]["publications"], 1)

        try:
            import duckdb
        except ImportError:
            self.skipTest("duckdb optional extra not installed")
        with tempfile.TemporaryDirectory() as td:
            con = duckdb.connect(str(Path(td) / "episteme_test.duckdb"))
            ensure_episteme_tables(con)
            persisted = g.persist_to_duckdb(con)
            self.assertGreaterEqual(persisted["origins_persisted"], 4)
            self.assertGreaterEqual(persisted["edges_persisted"], 5)
            con.close()

    def test_retraction_citing_context_extraction(self) -> None:
        c1 = extract_retraction_citing_contexts_from_jats(
            SAMPLE_RETRACT_CITING_JATS, target_doi="10.9999/retracted.one", notice_year=2021
        )
        c2 = extract_retraction_citing_contexts_from_jats(
            SAMPLE_RETRACT_CITING_JATS, target_doi="10.9999/retracted.two", notice_year=2021
        )
        self.assertEqual(len(c1), 1)
        self.assertEqual(c1[0]["context_class"], "uncritical_reliance")
        self.assertEqual(len(c2), 1)
        self.assertEqual(c2[0]["context_class"], "acknowledges_retraction")

        pre = classify_retraction_citation_context(
            "Consistent with earlier work [1].", citing_year=2019, notice_year=2021, section_name="Discussion"
        )
        self.assertEqual(pre["context_class"], "pre_disclosure")

    def test_tier1_holdout_tier4_adjudicated_and_sensitivity(self) -> None:
        t1 = run_tier1_holdout_validation(seed=20261224)
        self.assertEqual(t1["total_cohorts"], 48)
        self.assertEqual(t1["positives"], 24)
        self.assertEqual(t1["hard_negatives"], 24)
        # Orthogonal E_delta and F_delta MUST strictly add discoveries beyond calibrated D!
        d_rec = t1["regime_performance"]["v06_calibrated_D_multilayer"]["recall"]
        de_rec = t1["regime_performance"]["v06_calibrated_DE_combined"]["recall"]
        def_rec = t1["regime_performance"]["v06_calibrated_DEF_full"]["recall"]
        self.assertGreater(de_rec, d_rec)
        self.assertGreater(def_rec, de_rec)
        self.assertLessEqual(t1["regime_performance"]["v06_calibrated_DEF_full"]["false_positive_rate"], 0.15)

        t4 = run_tier4_adjudicated_benchmarks()
        self.assertGreaterEqual(t4["cohort_and_accession_extractor"]["f1"], 0.90)
        self.assertGreaterEqual(t4["retraction_citation_context_6class"]["accuracy"], 0.85)

        sens = run_sensitivity_suite(seed=20261224)
        self.assertEqual(len(sens["missing_data_dropout_sensitivity"]), 3)
        self.assertEqual(len(sens["entity_resolution_error_propagation"]), 3)

    def test_cli_episteme_schema(self) -> None:
        from estcheck.aletheia.cli import main as aletheia_main
        import io
        from contextlib import redirect_stdout

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = aletheia_main(["episteme-schema"])
        self.assertEqual(rc, 0)
        parsed = json.loads(buf.getvalue())
        self.assertEqual(parsed["schema_version"], "estcheck.episteme.dependency.v1")


if __name__ == "__main__":
    unittest.main()
