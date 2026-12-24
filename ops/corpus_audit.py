#!/usr/bin/env python3
"""Corpus intelligence audit & Historical Scarcity Index CLI (Front E)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from estcheck import provenance, scarcity


def render_markdown(report: dict, unsigned_report: dict) -> str:
    m = report["metrics"]
    hsi = report["historical_scarcity_index"]
    lines = [
        f"# Corpus Audit & Historical Scarcity Report",
        "",
        f"- **Generated:** `{report['generated_at']}`",
        f"- **Database:** `{report['db_path']}`",
        f"- **Ledger ID:** `{report['lineage']['ledger_id']}`",
        f"- **Chain head:** `{report['lineage']['head_hash']}` ({report['lineage']['record_count']} records)",
        f"- **RFC 6962 Merkle root:** `{report['lineage']['merkle_root']}`",
        "",
        "## 1. Empirical Corpus Metrics",
        "",
        "| Metric | Measured Value |",
        "|---|---|",
        f"| Distinct domains | {m['distinct_domains']} |",
        f"| Resolved entity rows | {m['resolved_entities_rows']} (legal names populated: {m['entities_with_legal_name']}) |",
        f"| Entity resolution confidence | `{m['entity_resolution_confidence']}` |",
        f"| Total observations | {m['total_observations']} |",
        f"| Unique (domain, source, payload) observations | {m['unique_observations']} |",
        f"| Exact duplicates / near-duplicate content objects | {m['exact_duplicate_observations']} / {m['near_duplicate_content_objects']} |",
        f"| Historical depth (hours) | {m['historical_depth_hours']} (`{m['first_observed_at']}` → `{m['last_observed_at']}`) |",
        f"| Median per-domain depth (hours) | {m['median_domain_depth_hours']} |",
        f"| Domains with ≥2 readings | {m['multi_reading_domains']} / {m['distinct_domains']} |",
        f"| Missing intervals (> cadence) | {m['missing_intervals_gt_cadence']} |",
        f"| Commercial changes (total / consequential / uncertain) | {m['total_changes']} / {m['consequential_changes']} / {m['uncertain_changes']} |",
        f"| Propositions / contradictions | {m['propositions_total']} / {m['contradictory_representations']} |",
        f"| Disappeared surfaces / bot-walled reads | {m['disappeared_surfaces']} / {m['botwalled_or_restricted_reads']} |",
        f"| Distinct sources / concentration (HHI) | {m['distinct_sources']} / {m['source_concentration_hhi']} |",
        f"| Signed / unsigned observations | {m['signed_observations']} / {m['unsigned_observations']} ({m['signed_coverage_ratio']*100:.2f}%) |",
        f"| Externally witnessed commitments | {m['externally_witnessed_commitments']} |",
        "",
        "## 2. Unsigned Record Provenance Classification",
        "",
        f"- **Chain linkage intact:** `{unsigned_report['chain_linkage_intact']}`",
        f"- **Unexplained post-signing anomalies:** `{unsigned_report['has_unexplained_anomalies']}`",
        f"- **Breakdown:** `{json.dumps(unsigned_report['counts'])}`",
        "",
        "## 3. Historical Scarcity Index (v1 — Research Instrument)",
        "",
        "> " + hsi["research_disclaimer"],
        "",
        "| Component | Score (0–1) | Basis | Uncertainty |",
        "|---|---|---|---|",
    ]
    for k, v in hsi["components"].items():
        lines.append(f"| `{k}` | **{v['score']}** | {v['basis']} | {v['uncertainty']} |")
    lines += [
        "",
        "### Weight-Sensitivity Analysis",
        "",
        "| Weighting Profile | Weighted Score |",
        "|---|---|",
    ]
    for prof, val in hsi["weight_sensitivity"].items():
        lines.append(f"| `{prof}` | {val} |")
    lines.append(
        f"\nSensitivity range: **{hsi['score_range']['min']} – {hsi['score_range']['max']}** "
        f"(spread `{hsi['score_range']['spread']}`)."
    )
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, help="path to SQLite ledger.db")
    parser.add_argument("--db-label", default=None, help="logical database label to record in output instead of raw host path")
    parser.add_argument("--external-witnesses", type=int, default=0, help="external RFC 3161/OTS witness count for this lineage")
    parser.add_argument("--cadence-hours", type=float, default=24.0, help="expected collection cadence in hours")
    parser.add_argument("--json-out", help="write full JSON report here")
    parser.add_argument("--md-out", help="write markdown report here")
    args = parser.parse_args()

    report = scarcity.audit_corpus(
        args.db,
        external_witness_count=args.external_witnesses,
        expected_cadence_hours=args.cadence_hours,
    )
    unsigned_report = provenance.classify_unsigned_records(args.db)
    if args.db_label:
        report["db_path"] = args.db_label
        unsigned_report["db_path"] = args.db_label
    combined = {**report, "unsigned_classification": unsigned_report}

    if args.json_out:
        out = Path(args.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(combined, indent=2) + "\n", encoding="utf-8")
    if args.md_out:
        md = Path(args.md_out)
        md.parent.mkdir(parents=True, exist_ok=True)
        md.write_text(render_markdown(report, unsigned_report), encoding="utf-8")

    print(json.dumps(combined, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
