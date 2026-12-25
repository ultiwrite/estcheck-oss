# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Command-line interface for EstCheck Project Aletheia (`estcheck-aletheia`)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from estcheck.aletheia.acquire import ingest_openalex_parquet_works, ingest_retraction_watch_csv, ingest_ror_dump
from estcheck.aletheia.campaigns import analyze_communities_and_ablate, build_controlled_validation_benchmark
from estcheck.aletheia.corrections import list_authoritative_corrections, submit_and_apply_correction
from estcheck.aletheia.graph import build_temporal_graph
from estcheck.aletheia.metrics import detect_communities_leiden
from estcheck.aletheia.schema import AletheiaStore, export_schema_spec


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="estcheck-aletheia",
        description="EstCheck Project Aletheia — Scientific Network Integrity & Credibility Dependency Auditing",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("schema", help="Print machine-readable temporal multilayer graph schema JSON")

    p_acq = sub.add_parser("acquire", help="Acquire public bulk scholarly snapshots into DuckDB")
    p_acq.add_argument("--db", required=True, help="Path to DuckDB store")
    p_acq.add_argument("--cache-dir", required=True, help="Directory for cached bulk downloads")
    p_acq.add_argument("--openalex-partitions", type=int, default=2, help="Number of OpenAlex Parquet partitions to stream")
    p_acq.add_argument("--skip-ror", action="store_true")
    p_acq.add_argument("--skip-retraction-watch", action="store_true")

    p_an = sub.add_parser("analyze", help="Run Leiden discovery, Dimensions I-X, baselines, and ablation")
    p_an.add_argument("--db", required=True, help="Path to DuckDB store")
    p_an.add_argument("--as-of-year", type=int, default=None)
    p_an.add_argument("--max-leads", type=int, default=12)
    p_an.add_argument("--out", help="Optional path to write JSON report")

    p_val = sub.add_parser("validate-benchmark", help="Run controlled synthetic + legitimate cohort ablation benchmark")
    p_val.add_argument("--out", help="Optional path to write JSON validation receipt")

    p_corr = sub.add_parser("correct", help="Submit and cryptographically commit a public correction")
    p_corr.add_argument("--db", required=True)
    p_corr.add_argument("--ledger-db", required=True)
    p_corr.add_argument("--target-type", required=True)
    p_corr.add_argument("--target-id", required=True)
    p_corr.add_argument("--correction-type", required=True)
    p_corr.add_argument("--summary", required=True)
    p_corr.add_argument("--evidence-url", required=True)

    p_clist = sub.add_parser("corrections", help="List authoritative public corrections")
    p_clist.add_argument("--db", required=True)

    sub.add_parser("episteme-schema", help="Print Project EPISTEME typed evidence-dependency schema JSON")

    p_ev = sub.add_parser("episteme-validate", help="Run Project EPISTEME Tier 1 holdout, Tier 4 adjudicated, and sensitivity benchmarks")
    p_ev.add_argument("--seed", type=int, default=20261224)
    p_ev.add_argument("--out", help="Optional path to write JSON validation receipt")

    p_lk = sub.add_parser("episteme-leakage-audit", help="Run 5-vector temporal leakage audit on a DuckDB snapshot")
    p_lk.add_argument("--db", required=True)
    p_lk.add_argument("--as-of-year", type=int, default=2020)
    p_lk.add_argument("--out", help="Optional path to write JSON audit receipt")

    args = parser.parse_args(argv)

    if args.cmd == "schema":
        print(json.dumps(export_schema_spec(), indent=2))
        return 0

    if args.cmd == "episteme-schema":
        from estcheck.aletheia.episteme.graph import export_dependency_schema

        print(json.dumps(export_dependency_schema(), indent=2))
        return 0

    if args.cmd == "episteme-validate":
        from estcheck.aletheia.episteme.validation import (
            run_sensitivity_suite,
            run_tier1_holdout_validation,
            run_tier4_adjudicated_benchmarks,
        )

        res = {
            "tier1_holdout": run_tier1_holdout_validation(seed=args.seed),
            "tier4_adjudicated": run_tier4_adjudicated_benchmarks(),
            "sensitivity": run_sensitivity_suite(seed=args.seed),
        }
        txt = json.dumps(res, indent=2)
        if args.out:
            Path(args.out).write_text(txt + "\n", encoding="utf-8")
        print(txt)
        return 0

    if args.cmd == "episteme-leakage-audit":
        from estcheck.aletheia.episteme.validation import run_temporal_leakage_audit

        with AletheiaStore(args.db) as store:
            res = run_temporal_leakage_audit(store, as_of_year=args.as_of_year)
        txt = json.dumps(res, indent=2)
        if args.out:
            Path(args.out).write_text(txt + "\n", encoding="utf-8")
        print(txt)
        return 0

    if args.cmd == "validate-benchmark":
        res = build_controlled_validation_benchmark()
        txt = json.dumps(res, indent=2)
        if args.out:
            Path(args.out).write_text(txt + "\n", encoding="utf-8")
        print(txt)
        return 0

    if args.cmd == "acquire":
        out = {}
        with AletheiaStore(args.db) as store:
            if not args.skip_retraction_watch:
                out["retraction_watch"] = ingest_retraction_watch_csv(store, args.cache_dir)
            if not args.skip_ror:
                out["ror"] = ingest_ror_dump(store, args.cache_dir)
            if args.openalex_partitions > 0:
                out["openalex_works"] = ingest_openalex_parquet_works(store, n_partitions=args.openalex_partitions)
            out["table_counts"] = store.table_counts()
        print(json.dumps(out, indent=2))
        return 0

    if args.cmd == "analyze":
        with AletheiaStore(args.db) as store:
            g = build_temporal_graph(store, as_of_year=args.as_of_year)
            comms = detect_communities_leiden(g)
            tagged = [(f"net_{i + 1:03d}", members, None) for i, members in enumerate(comms[:100])]
            res = analyze_communities_and_ablate(g, tagged, max_lead_packets=args.max_leads)
            res["graph_summary"] = g.summary()
        txt = json.dumps(res, indent=2)
        if args.out:
            Path(args.out).write_text(txt + "\n", encoding="utf-8")
        print(txt)
        return 0

    if args.cmd == "correct":
        with AletheiaStore(args.db) as store:
            res = submit_and_apply_correction(
                store,
                args.ledger_db,
                target_type=args.target_type,
                target_id=args.target_id,
                correction_type=args.correction_type,
                summary=args.summary,
                evidence_url=args.evidence_url,
            )
        print(json.dumps(res, indent=2))
        return 0

    if args.cmd == "corrections":
        with AletheiaStore(args.db) as store:
            print(json.dumps(list_authoritative_corrections(store), indent=2))
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
