# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Lane G — Temporal Correction & Retraction Propagation Tracker.

Tracks the full lifecycle of a scientific evidence item:
  publication -> citations -> correction/EoC/retraction notice ->
  updated analysis -> subsequent synthesis -> downstream acknowledgment

Strictly separates bare citation from substantive reliance and from
post-notice explicit updates/corrections.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from typing import Any


def _parse_iso_date(raw: str | None) -> dt.date | None:
    if not raw:
        return None
    s = str(raw).strip()[:10]
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y"):
        try:
            d = dt.datetime.strptime(s[: len(fmt.replace("%Y", "2020").replace("%m", "01").replace("%d", "01"))], fmt).date()
            return d
        except ValueError:
            continue
    return None


def classify_temporal_exposure(
    notice_date: str | None,
    citing_date: str | None,
    *,
    post_grace_months: int = 12,
) -> dict[str, Any]:
    """Classify citing publication relative to correction/retraction notice date."""
    nd = _parse_iso_date(notice_date)
    cd = _parse_iso_date(citing_date)
    if nd is None or cd is None:
        return {"window": "unknown_timing", "lag_days": None, "eligible_post_12m": False}
    lag_days = (cd - nd).days
    if lag_days < 0:
        return {"window": "pre_notice", "lag_days": lag_days, "eligible_post_12m": False}
    if lag_days < post_grace_months * 30.4375:
        return {"window": "grace_period_0_12m", "lag_days": lag_days, "eligible_post_12m": False}
    return {"window": "post_12m_exposed", "lag_days": lag_days, "eligible_post_12m": True}


def apply_published_correction(
    synthesis: dict[str, Any],
    *,
    target_doi: str,
    notice_type: str,  # "retraction" | "correction" | "expression_of_concern"
    notice_date: str,
    notice_doi: str = "",
    replacement_yi: float | None = None,
    replacement_vi: float | None = None,
    rationale: str = "",
) -> dict[str, Any]:
    """Apply an immutable, provenance-stamped correction record to a synthesis payload.

    Does NOT mutate the input dict; returns a new corrected copy with chained hash.
    """
    out = json.loads(json.dumps(synthesis))
    nd_norm = target_doi.strip().lower()
    matched = 0
    for s in out.get("studies", []):
        sdoi = (s.get("doi") or "").strip().lower()
        if sdoi and sdoi == nd_norm:
            matched += 1
            s["prior_retraction_status"] = s.get("retraction_status", "active")
            s["retraction_status"] = notice_type
            s["notice_date"] = notice_date
            s["notice_doi"] = notice_doi
            if replacement_yi is not None and replacement_vi is not None and replacement_vi > 0:
                s["prior_yi"] = s.get("yi")
                s["prior_vi"] = s.get("vi")
                s["yi"] = float(replacement_yi)
                s["vi"] = float(replacement_vi)
    event = {
        "target_doi": nd_norm,
        "notice_type": notice_type,
        "notice_date": notice_date,
        "notice_doi": notice_doi,
        "matched_studies": matched,
        "replacement_applied": replacement_yi is not None and replacement_vi is not None,
        "rationale": rationale,
    }
    digest = hashlib.sha256(json.dumps(event, sort_keys=True).encode("utf-8")).hexdigest()
    event["event_sha256"] = digest
    out.setdefault("correction_history", []).append(event)
    return out


def trace_correction_propagation(
    notice_doi: str,
    notice_date: str | None,
    notice_type: str,
    downstream_records: list[dict[str, Any]],
) -> dict[str, Any]:
    """Trace whether downstream citing works acknowledge or incorporate a correction notice.

    Distinguishes:
      - bare_citation (no notice mention, not verified as substantive reliance)
      - explicit_acknowledgment (mentions retraction/correction/update in text or metadata)
      - updated_synthesis (downstream Crossref update/correction/erratum filed post-notice)
    """
    events: list[dict[str, Any]] = []
    counts = {
        "pre_notice": 0,
        "grace_period_0_12m": 0,
        "post_12m_exposed": 0,
        "unknown_timing": 0,
        "post_12m_explicit_update": 0,
        "post_12m_acknowledged": 0,
        "post_12m_unacknowledged": 0,
    }
    for rec in downstream_records:
        exp = classify_temporal_exposure(notice_date, rec.get("pub_date") or str(rec.get("pub_year") or ""))
        counts[exp["window"]] += 1
        has_update = bool(rec.get("has_crossref_update") or rec.get("is_updated_synthesis"))
        ack = bool(rec.get("mentions_notice") or rec.get("retraction_aware"))
        if has_update:
            status = "updated_synthesis"
        elif ack:
            status = "explicit_acknowledgment"
        else:
            status = "bare_citation_unacknowledged"
        if exp["eligible_post_12m"]:
            if has_update:
                counts["post_12m_explicit_update"] += 1
            elif ack:
                counts["post_12m_acknowledged"] += 1
            else:
                counts["post_12m_unacknowledged"] += 1
        events.append(
            {
                "downstream_id": rec.get("id") or rec.get("doi") or rec.get("pmcid"),
                "pub_date": rec.get("pub_date") or rec.get("pub_year"),
                "exposure_window": exp["window"],
                "lag_days": exp["lag_days"],
                "eligible_post_12m": exp["eligible_post_12m"],
                "propagation_status": status,
            }
        )

    elig = counts["post_12m_exposed"]
    prop_num = counts["post_12m_explicit_update"] + counts["post_12m_acknowledged"]
    return {
        "notice_doi": notice_doi,
        "notice_date": notice_date,
        "notice_type": notice_type,
        "total_downstream": len(downstream_records),
        "counts": counts,
        "post_12m_propagation_rate": (prop_num / elig) if elig > 0 else None,
        "post_12m_update_rate": (counts["post_12m_explicit_update"] / elig) if elig > 0 else None,
        "events": events,
    }
