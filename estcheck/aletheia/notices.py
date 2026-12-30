# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Look up retraction, concern, correction and reinstatement notices for a set of papers.

Two sources:
  - a local copy of the Retraction Watch CSV (https://gitlab.com/crossref/retraction-watch-data)
  - the public Crossref REST API (`updated-by`), which also carries Retraction Watch records

A paper that could not be looked up is `not_checked`. It is never reported as clean.
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import urllib.parse
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

from estcheck import __version__
from estcheck.aletheia.ananke.study_identity import normalize_doi, normalize_pmid

CROSSREF_WORKS = "https://api.crossref.org/works/"
USER_AGENT = f"estcheck/{__version__} (+https://github.com/ultiwrite/estcheck-oss)"

RETRACTED = "retracted"
PARTIAL = "partially_retracted"
CONCERN = "expression_of_concern"
CORRECTED = "corrected"
REINSTATED = "reinstated"
OTHER = "other_notice"
NO_NOTICE = "no_notice_found"
NOT_CHECKED = "not_checked"

# Most serious first; used when several notices apply to one paper.
SEVERITY = (RETRACTED, PARTIAL, CONCERN, OTHER, CORRECTED, REINSTATED, NO_NOTICE, NOT_CHECKED)
FLAGGED = frozenset({RETRACTED, PARTIAL, CONCERN, OTHER})


@dataclass(frozen=True)
class Notice:
    kind: str
    date: str | None
    notice_doi: str | None
    source: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def notice_kind(raw: str | None) -> str:
    """Map a Retraction Watch `RetractionNature` or Crossref update `type` to one status."""
    t = " ".join(str(raw or "").lower().replace("_", " ").replace("-", " ").split())
    if "reinstate" in t:
        return REINSTATED
    if "partial" in t and "retract" in t:
        return PARTIAL
    if "retract" in t or "withdraw" in t or t == "removal":
        return RETRACTED
    if "concern" in t:
        return CONCERN
    if "correct" in t or "corrig" in t or "errat" in t:
        return CORRECTED
    return OTHER


def parse_notice_date(raw: str | None) -> str | None:
    """ISO date from the Retraction Watch format (`5/16/2019 0:00`) or an ISO string."""
    s = str(raw or "").strip().split(" ")[0]
    for fmt in ("%m/%d/%Y", "%Y-%m-%d", "%Y/%m/%d"):
        try:
            return dt.datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def resolve_status(notices: Iterable[Notice]) -> str:
    """Current status of a paper given every notice about it.

    A reinstatement cancels only retractions and concerns dated strictly before it. If either
    date is missing or they are equal, the paper stays flagged.
    """
    items = list(notices)
    if not items:
        return NO_NOTICE
    reinstated = max((n.date for n in items if n.kind == REINSTATED and n.date), default=None)
    live = [
        n for n in items
        if not (n.kind in (RETRACTED, PARTIAL, CONCERN) and reinstated and n.date and n.date < reinstated)
    ]
    return min((n.kind for n in live), key=SEVERITY.index)


def load_retraction_watch(path: str | Path, dois: Iterable[str], pmids: Iterable[str]) -> dict[str, Any]:
    """Read a Retraction Watch CSV and keep the notices for the wanted DOIs and PMIDs."""
    want_doi, want_pmid = set(dois), set(pmids)
    by_doi: dict[str, list[Notice]] = {}
    by_pmid: dict[str, list[Notice]] = {}
    raw = Path(path).read_bytes()
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig", errors="replace"), newline=""))
    missing = {"OriginalPaperDOI", "RetractionNature"} - set(reader.fieldnames or [])
    if missing:
        raise ValueError(f"{Path(path).name} is not a Retraction Watch CSV: missing column(s) {', '.join(sorted(missing))}")
    records, latest = 0, None
    for row in reader:
        records += 1
        date = parse_notice_date(row.get("RetractionDate"))
        if date and (latest is None or date > latest):
            latest = date
        doi = normalize_doi(row.get("OriginalPaperDOI"))
        pmid = normalize_pmid(row.get("OriginalPaperPubMedID"))
        if pmid and not pmid.strip("0"):
            pmid = None  # all zeros means "no PMID found"
        if doi not in want_doi and pmid not in want_pmid:
            continue
        n = Notice(notice_kind(row.get("RetractionNature")), date, normalize_doi(row.get("RetractionDOI")), "retraction_watch_csv")
        if doi in want_doi:
            by_doi.setdefault(doi, []).append(n)
        if pmid in want_pmid:
            by_pmid.setdefault(pmid, []).append(n)
    return {
        "by_doi": by_doi, "by_pmid": by_pmid,
        "file": Path(path).name, "sha256": hashlib.sha256(raw).hexdigest(), "records": records, "latest_notice_date": latest,
    }


def _http_get_json(url: str) -> tuple[int, Any]:
    import requests

    r = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=20)
    return r.status_code, (r.json() if r.status_code == 200 else None)


def crossref_notices(doi: str, *, get_json: Callable[[str], tuple[int, Any]] = _http_get_json) -> tuple[list[Notice] | None, str | None]:
    """(notices, None) when Crossref answered for this DOI, otherwise (None, reason)."""
    try:
        status, body = get_json(CROSSREF_WORKS + urllib.parse.quote(doi, safe=""))
    except Exception as exc:  # any transport or decoding failure means "not checked"
        return None, f"lookup failed ({type(exc).__name__})"
    if status == 404:
        return None, "DOI not registered with Crossref"
    message = body.get("message") if isinstance(body, dict) else None
    if status != 200 or not isinstance(message, dict):
        return None, f"lookup failed (HTTP {status})"
    out = []
    for u in message.get("updated-by") or []:
        parts = ((u.get("updated") or {}).get("date-parts") or [[]])[0]
        date = "-".join(f"{int(p):02d}" for p in parts) if len(parts) == 3 and all(parts) else None
        out.append(Notice(notice_kind(u.get("type")), date, normalize_doi(u.get("DOI")), f"crossref:{u.get('source') or 'publisher'}"))
    return out, None
