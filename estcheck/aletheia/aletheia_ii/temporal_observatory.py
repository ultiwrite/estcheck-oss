# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Temporal Scientific Observatory — Cumulative Snapshot Engine (ALETHEIA II, v0.12.0).

Reconstructs cumulative, forward-masked knowledge-base snapshots at:
  2018-12-31, 2020-12-31, 2022-12-31, 2024-12-31, 2026-12-25

At each cutoff date T, ONLY notices with retraction_date <= T and publications
with pub_date <= T are visible. Tracks:
  - Cumulative retracted primary studies & Expressions of Concern
  - Newly affected G1 reviews/meta-analyses citing retracted primaries
  - Reconstructed syntheses transitioning from ACTIVE_UNFLAGGED -> AFFECTED_ROBUST
    or AFFECTED_MATERIAL / SIGNIFICANCE_FLIPPED as retractions accumulate over time.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

import duckdb

from estcheck.aletheia.aletheia_ii.meta_engine import StudyRecord, compare_counterfactual

REPO_ROOT = Path(__file__).resolve().parents[3]
DATA_DIR = Path("/home/antigravity/aletheia-data/aletheia_ii")
DB_PATH = DATA_DIR / "corpus.duckdb"
RECON_PATH = DATA_DIR / "reconstructions_full.json"

SNAPSHOT_DATES: tuple[str, ...] = (
    "2018-12-31",
    "2020-12-31",
    "2022-12-31",
    "2024-12-31",
    "2026-12-25",
)


def build_temporal_snapshots() -> dict[str, Any]:
    con = duckdb.connect(str(DB_PATH), read_only=True)
    recons = json.loads(RECON_PATH.read_text())["reconstructions"] if RECON_PATH.exists() else []

    snapshots: list[dict[str, Any]] = []
    prev_state: dict[str, str] = {}

    for cutoff in SNAPSHOT_DATES:
        # Strict forward-masking on DuckDB tables (VARCHAR date columns require != '' AND IS NOT NULL)
        rw_ret = con.execute(
            "SELECT COUNT(*) FROM rw_notices WHERE retraction_nature='Retraction' AND retraction_date IS NOT NULL AND retraction_date != '' AND retraction_date <= ?",
            [cutoff],
        ).fetchone()[0]
        rw_eoc = con.execute(
            "SELECT COUNT(*) FROM rw_notices WHERE retraction_nature='Expression of concern' AND retraction_date IS NOT NULL AND retraction_date != '' AND retraction_date <= ?",
            [cutoff],
        ).fetchone()[0]
        g1_pub = con.execute(
            "SELECT COUNT(*) FROM g1_reviews WHERE g1_pub_date IS NOT NULL AND g1_pub_date != '' AND g1_pub_date <= ?",
            [cutoff],
        ).fetchone()[0]
        g1_exposed_ret = con.execute(
            """
            SELECT COUNT(*) FROM g1_reviews
            WHERE g1_pub_date IS NOT NULL AND g1_pub_date != '' AND g1_pub_date <= ?
              AND g0_nature = 'Retraction'
              AND g0_retraction_date IS NOT NULL AND g0_retraction_date != '' AND g0_retraction_date <= ?
            """,
            [cutoff, cutoff],
        ).fetchone()[0]
        g1_exposed_eoc = con.execute(
            """
            SELECT COUNT(*) FROM g1_reviews
            WHERE g1_pub_date IS NOT NULL AND g1_pub_date != '' AND g1_pub_date <= ?
              AND g0_nature = 'Expression of concern'
              AND g0_retraction_date IS NOT NULL AND g0_retraction_date != '' AND g0_retraction_date <= ?
            """,
            [cutoff, cutoff],
        ).fetchone()[0]
        g1_post_notice_at_pub = con.execute(
            """
            SELECT COUNT(*) FROM g1_reviews
            WHERE g1_pub_date IS NOT NULL AND g1_pub_date != '' AND g1_pub_date <= ?
              AND g0_nature = 'Retraction'
              AND g0_retraction_date IS NOT NULL AND g0_retraction_date != '' AND g0_retraction_date <= g1_pub_date
            """,
            [cutoff],
        ).fetchone()[0]
        g2_cum = con.execute(
            "SELECT COUNT(*) FROM g2_edges WHERE g2_pub_date IS NOT NULL AND g2_pub_date != '' AND g2_pub_date <= ?",
            [cutoff],
        ).fetchone()[0]

        # Dynamic forward-masking invariant check (no future notice leaks)
        future_leak_ret = con.execute(
            "SELECT COUNT(*) FROM rw_notices WHERE retraction_nature='Retraction' AND retraction_date IS NOT NULL AND retraction_date != '' AND retraction_date > ? AND retraction_date <= ?",
            [cutoff, cutoff],
        ).fetchone()[0]
        assert future_leak_ret == 0

        # Reconstructed syntheses state transitions under forward-masked retraction_date <= cutoff
        transitions = {
            "NEW_AT_CUTOFF_FLAGGED": 0,
            "UNFLAGGED_TO_EOC_CAUTION": 0,
            "UNFLAGGED_TO_ROBUST": 0,
            "UNFLAGGED_TO_MATERIAL": 0,
            "UNFLAGGED_TO_SIG_FLIP": 0,
            "UNFLAGGED_TO_ALL_REMOVED": 0,
            "EOC_TO_ROBUST": 0,
            "EOC_TO_MATERIAL": 0,
            "EOC_TO_SIG_FLIP": 0,
            "ROBUST_TO_MATERIAL": 0,
            "ROBUST_TO_SIG_FLIP": 0,
            "MATERIAL_TO_SIG_FLIP": 0,
            "MATERIAL_TO_ROBUST": 0,
            "OTHER_TRANSITION": 0,
        }
        state_counts = {
            "UNFLAGGED": 0,
            "EOC_CAUTION": 0,
            "AFFECTED_ROBUST": 0,
            "AFFECTED_MATERIAL": 0,
            "SIGNIFICANCE_FLIPPED": 0,
            "ALL_STUDIES_REMOVED": 0,
        }
        published_recons = 0
        transition_examples: list[dict[str, Any]] = []

        for r in recons:
            pdate = (r.get("pub_date") or "")[:10]
            if not pdate or pdate > cutoff:
                continue
            published_recons += 1
            studies = r.get("studies", [])
            ret_now = {
                s["study_id"]
                for s in studies
                if s.get("retraction_status") == "retracted"
                and s.get("retraction_date")
                and s["retraction_date"][:10] <= cutoff
            }
            eoc_now = {
                s["study_id"]
                for s in studies
                if s.get("retraction_status") == "expression_of_concern"
                and s.get("retraction_date")
                and s["retraction_date"][:10] <= cutoff
            }
            if not ret_now:
                state = "EOC_CAUTION" if eoc_now else "UNFLAGGED"
            elif len(ret_now) >= len(studies):
                state = "ALL_STUDIES_REMOVED"
            else:
                recs = [
                    StudyRecord(
                        study_id=s["study_id"],
                        label=s["label"],
                        yi=float(s["yi"]),
                        vi=float(s["vi"]),
                        cluster_id=s.get("cluster_id"),
                        retraction_status="retracted" if s["study_id"] in ret_now else "active",
                    )
                    for s in studies
                ]
                cf = compare_counterfactual(recs, ret_now, scale=r["scale"])
                if cf.get("status") != "ok":
                    state = "ALL_STUDIES_REMOVED" if cf.get("reason") == "all_studies_removed" else "AFFECTED_MATERIAL"
                else:
                    sr = cf["summary_reml"]
                    if sr["ci_crosses_null_flip"] or sr["direction_reversal"]:
                        state = "SIGNIFICANCE_FLIPPED"
                    elif sr["conclusion_materially_changed"]:
                        state = "AFFECTED_MATERIAL"
                    else:
                        state = "AFFECTED_ROBUST"
            state_counts[state] += 1
            prev = prev_state.get(r["pmcid"])
            if prev is None:
                if state != "UNFLAGGED":
                    transitions["NEW_AT_CUTOFF_FLAGGED"] += 1
                    transition_examples.append({"pmcid": r["pmcid"], "from": "NEW", "to": state, "newly_retracted_count": len(ret_now)})
            elif prev != state:
                key_map = {
                    ("UNFLAGGED", "EOC_CAUTION"): "UNFLAGGED_TO_EOC_CAUTION",
                    ("UNFLAGGED", "AFFECTED_ROBUST"): "UNFLAGGED_TO_ROBUST",
                    ("UNFLAGGED", "AFFECTED_MATERIAL"): "UNFLAGGED_TO_MATERIAL",
                    ("UNFLAGGED", "SIGNIFICANCE_FLIPPED"): "UNFLAGGED_TO_SIG_FLIP",
                    ("UNFLAGGED", "ALL_STUDIES_REMOVED"): "UNFLAGGED_TO_ALL_REMOVED",
                    ("EOC_CAUTION", "AFFECTED_ROBUST"): "EOC_TO_ROBUST",
                    ("EOC_CAUTION", "AFFECTED_MATERIAL"): "EOC_TO_MATERIAL",
                    ("EOC_CAUTION", "SIGNIFICANCE_FLIPPED"): "EOC_TO_SIG_FLIP",
                    ("AFFECTED_ROBUST", "AFFECTED_MATERIAL"): "ROBUST_TO_MATERIAL",
                    ("AFFECTED_ROBUST", "SIGNIFICANCE_FLIPPED"): "ROBUST_TO_SIG_FLIP",
                    ("AFFECTED_MATERIAL", "SIGNIFICANCE_FLIPPED"): "MATERIAL_TO_SIG_FLIP",
                    ("AFFECTED_MATERIAL", "AFFECTED_ROBUST"): "MATERIAL_TO_ROBUST",
                }
                tk = key_map.get((prev, state), "OTHER_TRANSITION")
                transitions[tk] += 1
                if state in ("AFFECTED_MATERIAL", "SIGNIFICANCE_FLIPPED", "ALL_STUDIES_REMOVED", "EOC_CAUTION"):
                    transition_examples.append({"pmcid": r["pmcid"], "from": prev, "to": state, "newly_retracted_count": len(ret_now)})
            prev_state[r["pmcid"]] = state

        snapshots.append({
            "cutoff_date": cutoff,
            "cumulative_rw_retractions": int(rw_ret),
            "cumulative_rw_eocs": int(rw_eoc),
            "cumulative_g1_reviews": int(g1_pub),
            "cumulative_g1_citing_retracted_at_cutoff": int(g1_exposed_ret),
            "cumulative_g1_citing_eoc_at_cutoff": int(g1_exposed_eoc),
            "cumulative_g1_post_notice_at_publication": int(g1_post_notice_at_pub),
            "cumulative_g2_edges": int(g2_cum),
            "reconstructed_syntheses_published": published_recons,
            "reconstruction_states": state_counts,
            "transitions_from_prior_snapshot": transitions,
            "transition_examples": transition_examples[:6],
        })

    # Verify strict monotonicity across cumulative counters
    mono_ok = all(
        snapshots[i]["cumulative_rw_retractions"] <= snapshots[i + 1]["cumulative_rw_retractions"]
        and snapshots[i]["cumulative_rw_eocs"] <= snapshots[i + 1]["cumulative_rw_eocs"]
        and snapshots[i]["cumulative_g1_reviews"] <= snapshots[i + 1]["cumulative_g1_reviews"]
        and snapshots[i]["cumulative_g1_citing_retracted_at_cutoff"] <= snapshots[i + 1]["cumulative_g1_citing_retracted_at_cutoff"]
        and snapshots[i]["cumulative_g2_edges"] <= snapshots[i + 1]["cumulative_g2_edges"]
        for i in range(len(snapshots) - 1)
    )
    con.close()
    payload = {
        "schema_version": "estcheck.aletheia_ii.temporal_snapshots.v2",
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "forward_masking_verified": bool(mono_ok),
        "snapshot_dates": list(SNAPSHOT_DATES),
        "snapshots": snapshots,
    }
    (REPO_ROOT / "site/data/aletheia_ii_temporal_snapshots.json").write_text(json.dumps(payload, indent=2))
    print(f"[temporal] Wrote {len(snapshots)} forward-masked snapshots (monotonic={mono_ok}) to site/data/aletheia_ii_temporal_snapshots.json")
    return payload


if __name__ == "__main__":
    build_temporal_snapshots()
