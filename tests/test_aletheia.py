# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Regression and integrity tests for EstCheck Project Aletheia (`estcheck.aletheia`)."""

from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

HAS_ALETHEIA_DEPS = all(
    importlib.util.find_spec(mod) is not None
    for mod in ("duckdb", "networkx", "igraph")
)


class TestAletheiaEntityResolutionAndTaxonomy(unittest.TestCase):
    """Tests requiring only standard library (always run in base CI)."""

    def test_retraction_reason_taxonomy_separates_honest_error_from_misconduct(self):
        from estcheck.aletheia.acquire import classify_retraction_reason

        cat1, misc1, err1 = classify_retraction_reason("+Error in Data;+Error in Results and/or Conclusions", "Retraction")
        self.assertEqual(cat1, "honest_error_or_publisher_error")
        self.assertFalse(misc1)
        self.assertTrue(err1)

        cat2, misc2, err2 = classify_retraction_reason("+Paper Mill;+Fake Peer Review", "Retraction")
        self.assertEqual(cat2, "paper_mill_or_peer_review_manipulation")
        self.assertTrue(misc2)
        self.assertFalse(err2)

        cat3, misc3, err3 = classify_retraction_reason("+Manipulation of Citations;+Authorship", "Retraction")
        self.assertEqual(cat3, "citation_manipulation_or_authorship")
        self.assertTrue(misc3)
        self.assertFalse(err3)

    def test_researcher_and_institution_resolution_states(self):
        from estcheck.aletheia.entity_resolution import (
            InstitutionRecord,
            ResearcherRecord,
            resolve_institution_pair,
            resolve_researcher_pair,
            validate_entity_resolution,
        )

        # Exact ORCID -> CONFIRMED
        r1 = ResearcherRecord("r1", "Jane Doe", orcid="0000-0001-2345-6789")
        r2 = ResearcherRecord("r2", "J. Doe", orcid="https://orcid.org/0000-0001-2345-6789")
        self.assertEqual(resolve_researcher_pair(r1, r2).state, "CONFIRMED")

        # Conflicting ORCIDs -> REJECTED even with identical name
        r3 = ResearcherRecord("r3", "Jane Doe", orcid="0000-0009-9999-9999")
        self.assertEqual(resolve_researcher_pair(r1, r3).state, "REJECTED")

        # Homonym with no shared affiliation/coauthor/field -> UNRESOLVED (never silently collapsed!)
        h1 = ResearcherRecord("h1", "Wei Zhang", affiliations={"MIT"}, fields={"Physics"}, pub_years={2020})
        h2 = ResearcherRecord("h2", "Wei Zhang", affiliations={"Oxford"}, fields={"Botany"}, pub_years={2020})
        self.assertEqual(resolve_researcher_pair(h1, h2).state, "UNRESOLVED")

        # Same name + shared affiliation + shared coauthor -> PROBABLE
        p1 = ResearcherRecord("p1", "Maria Silva", affiliations={"University of Lisbon"}, coauthors={"A1", "A2"}, fields={"Genomics"}, pub_years={2019, 2020})
        p2 = ResearcherRecord("p2", "M. Silva", affiliations={"University of Lisbon"}, coauthors={"A1", "A3"}, fields={"Genomics"}, pub_years={2021})
        self.assertEqual(resolve_researcher_pair(p1, p2).state, "PROBABLE")

        # Institution exact ROR -> CONFIRMED; conflicting ROR -> REJECTED; parent-child -> POSSIBLE
        i1 = InstitutionRecord("i1", "MIT", ror_id="https://ror.org/042nb2s44", country_code="US")
        i2 = InstitutionRecord("i2", "Massachusetts Institute of Technology", ror_id="042nb2s44", country_code="US")
        self.assertEqual(resolve_institution_pair(i1, i2).state, "CONFIRMED")

        i3 = InstitutionRecord("i3", "MIT Lincoln Lab", ror_id="https://ror.org/05x62x536", country_code="US", parent_rors={"https://ror.org/042nb2s44"})
        self.assertEqual(resolve_institution_pair(i1, i3).state, "POSSIBLE")

        val = validate_entity_resolution(
            [(r1, r2, True), (r1, r3, False), (h1, h2, False), (p1, p2, True)],
            [(i1, i2, True), (i1, i3, False)],
        )
        self.assertEqual(val["researcher_resolution"]["fp"], 0)
        self.assertEqual(val["researcher_resolution"]["precision"], 1.0)
        self.assertEqual(val["institution_resolution"]["fp"], 0)

    def test_apparent_corroboration_shared_evidence_concentration(self):
        from estcheck.aletheia.metrics import compute_apparent_corroboration_audit

        inspections = [
            {"pmcid": f"PMC{i}", "accessions_and_cohorts": [{"repository": "NCBI GEO", "identifier": "GSE12345"}], "secondary_analysis_cues": 3, "critical_citation_cues": 0}
            for i in range(6)
        ] + [
            {"pmcid": "PMC99", "accessions_and_cohorts": [{"repository": "NCBI GEO", "identifier": "GSE99999"}], "secondary_analysis_cues": 0, "critical_citation_cues": 1}
        ]
        audit = compute_apparent_corroboration_audit(inspections)
        self.assertEqual(audit["articles_inspected"], 7)
        self.assertEqual(audit["shared_accession_count"], 1)
        self.assertGreater(audit["apparent_to_effective_origin_ratio"], 2.0)


@unittest.skipUnless(HAS_ALETHEIA_DEPS, "Optional [aletheia] dependencies (duckdb/networkx/igraph) not installed")
class TestAletheiaGraphAblationAndLedger(unittest.TestCase):
    """End-to-end tests for DuckDB storage, reversible merges, ablation, ledger commitment, and corrections."""

    def test_store_reversible_merge_temporal_snapshot_and_corrections(self):
        from estcheck.aletheia.corrections import apply_corrections_overlay, list_authoritative_corrections, submit_and_apply_correction
        from estcheck.aletheia.entity_resolution import ResolutionDecision, record_reversible_merge, revert_merge
        from estcheck.aletheia.graph import build_temporal_graph
        from estcheck.aletheia.packets import commit_batch_to_estcheck_ledger
        from estcheck.aletheia.schema import AletheiaStore
        from estcheck import cleanroom
        from estcheck.ledger import Ledger
        import verify_export as verify_export_mod

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "aletheia.duckdb"
            ledger_db = Path(tmp) / "estcheck_ledger.db"
            snap_dir = Path(tmp) / "snap_2018"

            with AletheiaStore(db_path) as store:
                # Insert two publications: one in 2016, one in 2024 citing the 2016 paper
                store.con.execute(
                    "INSERT INTO publications (pub_id, doi, title, pub_year, primary_field) VALUES "
                    "('p1', '10.1/p1', 'Early Work', 2016, 'Physics'), "
                    "('p2', '10.1/p2', 'Later Work', 2024, 'Physics')"
                )
                store.con.execute(
                    "INSERT INTO researchers (researcher_id, canonical_name, identity_state, resolution_confidence) VALUES "
                    "('a1', 'Alice Smith', 'CONFIRMED', 0.99), ('a1_dup', 'A. Smith', 'PROBABLE', 0.85), ('a2', 'Bob Jones', 'CONFIRMED', 0.99)"
                )
                store.con.execute(
                    "INSERT INTO edges_authorship (pub_id, researcher_id, pub_year) VALUES ('p1', 'a1', 2016), ('p2', 'a2', 2024)"
                )
                store.con.execute(
                    "INSERT INTO edges_citation (citing_pub_id, cited_pub_id, citing_year, cited_year) VALUES ('p2', 'p1', 2024, 2016)"
                )

                # Temporal isolation: as_of_year=2018 must NOT see 2024 paper or citation!
                g2018 = build_temporal_graph(store, as_of_year=2018)
                self.assertEqual(len(g2018.publications), 1)
                self.assertEqual(sum(len(v) for v in g2018.pub_cites.values()), 0)

                g2025 = build_temporal_graph(store, as_of_year=2025)
                self.assertEqual(len(g2025.publications), 2)
                self.assertEqual(sum(len(v) for v in g2025.pub_cites.values()), 1)

                # Reversible merge test
                dec = ResolutionDecision("researcher", "a1_dup", "a1", "PROBABLE", 0.88, {"reason": "test"})
                mid = record_reversible_merge(store, dec)
                self.assertIsNotNone(mid)
                self.assertTrue(revert_merge(store, mid))
                self.assertFalse(revert_merge(store, mid))

                # Parquet snapshot export
                manifest = store.export_parquet_snapshot(snap_dir, as_of_year=2018)
                self.assertEqual(manifest["tables"]["publications"]["rows"], 1)

                # Cryptographic ledger commitment + independent offline verify_export check
                receipt = commit_batch_to_estcheck_ledger(
                    ledger_db,
                    object_type="graph_snapshot_manifest",
                    object_id="snap_2018",
                    payload=manifest,
                )
                self.assertEqual(receipt["tree_size"], 1)
                self.assertTrue(receipt["merkle_root_rfc6962"])

                # Public correction submitted -> committed to ledger -> propagated to lead overlay
                corr_res = submit_and_apply_correction(
                    store,
                    ledger_db,
                    target_type="network_lead",
                    target_id="net_001",
                    correction_type="analytical_error_correction",
                    summary="Updated affiliation window per primary university archive.",
                    evidence_url="https://example.org/archive",
                )
                self.assertEqual(corr_res["estcheck_receipt"]["tree_size"], 2)
                corrs = list_authoritative_corrections(store)
                self.assertEqual(len(corrs), 1)
                overlaid = apply_corrections_overlay([{"network_id": "net_001", "candidate_state": "PUBLISHED"}], corrs)
                self.assertEqual(overlaid[0]["candidate_state"], "CORRECTED")
                self.assertEqual(len(overlaid[0]["authoritative_corrections"]), 1)

                # Export and verify offline using standalone verify_export.py (zero estcheck imports!)
                export_path = Path(tmp) / "export.json"
                pub_path = Path(tmp) / "pub.pem"
                pub_path.write_text(receipt["public_key_pem"], encoding="utf-8")
                led = Ledger(db_path=ledger_db, keys_dir=ledger_db.parent / "keys")
                try:
                    cleanroom.export_ledger(led, export_path)
                finally:
                    led.close()
                export_doc = json.loads(export_path.read_text(encoding="utf-8"))
                keys_map = {receipt["key_id"]: verify_export_mod.load_public_key(pub_path)}
                ver = verify_export_mod.verify(export_doc, keys_map, [])
                self.assertTrue(ver["ok"], ver)
                self.assertEqual(ver["records_authenticated"], 2)

    def test_controlled_validation_ablation_proves_multilayer_lift_and_zero_false_positives(self):
        from estcheck.aletheia.campaigns import build_controlled_validation_benchmark

        bench = build_controlled_validation_benchmark(seed=20261224)
        snap25 = bench["snapshots"]["as_of_2025"]
        perf = snap25["method_performance"]

        # Experimental D must discover multilayer hidden-tie network missed by Baselines A and B
        self.assertIn("syn_positive_multilayer_hidden_ties", snap25["unique_multilayer_D_invisible_to_AB"])
        # Experimental E must catch temporal burst + integrity cluster
        self.assertIn("syn_positive_temporal_burst_integrity", perf["experimental_E_multilayer_temporal_integrity"]["true_positives_caught"])
        # Experimental F must uniquely catch shared-evidence apparent corroboration cluster
        self.assertIn("syn_positive_shared_evidence_corroboration", snap25["unique_experimental_F_invisible_to_E"])
        # Zero false positives on legitimate consortium & 6 ordinary matched peers under Experimental D/E/F!
        self.assertEqual(perf["experimental_D_longitudinal_multilayer"]["fp"], 0)
        self.assertEqual(perf["experimental_E_multilayer_temporal_integrity"]["fp"], 0)
        self.assertEqual(perf["experimental_F_with_targeted_corroboration"]["fp"], 0)
        self.assertEqual(perf["experimental_F_with_targeted_corroboration"]["recall"], 1.0)

        # Pre-disclosure hindsight check: in as_of_2020 (3 years BEFORE 2023 retractions),
        # temporal burst cluster must already be caught by Experimental E using ONLY pre-2021 data!
        snap20 = bench["snapshots"]["as_of_2020"]
        self.assertEqual(snap20["graph_summary"]["integrity_noticed_publications"], 0)
        self.assertIn(
            "syn_positive_temporal_burst_integrity",
            snap20["method_performance"]["experimental_E_multilayer_temporal_integrity"]["true_positives_caught"],
        )


if __name__ == "__main__":
    unittest.main()
