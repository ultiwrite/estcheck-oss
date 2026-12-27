# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Resumable 4-Channel Public Acquisition API for Project ANANKE (v0.14.0).

Uses strictly public, bot-check-free, CC/open endpoints ($0.00 spend):
  - NCBI E-utilities (<= 2.5 req/s)
  - Official NCBI PMC Open Data AWS S3 bucket (pmc-oa-opendata.s3.amazonaws.com)
  - Crossref public REST API (update-to / updated-by linkage)

No hardcoded workstation paths; configure directories via arguments or env vars
(`ESTCHECK_ANANKE_DATA_DIR`).
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

PMC_S3_BASE = "https://pmc-oa-opendata.s3.amazonaws.com"
EUTILS_BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
CROSSREF_BASE = "https://api.crossref.org/works"
USER_AGENT = "EstCheck-ANANKE/0.14.0 (+https://estcheck.com; Apache-2.0)"


def default_data_dir() -> Path:
    return Path(os.environ.get("ESTCHECK_ANANKE_DATA_DIR", "ananke_data"))


def _http_get(url: str, timeout: float = 18.0, max_bytes: int = 8_000_000) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError(f"Response exceeded {max_bytes} bytes: {url}")
    return data


def list_pmc_s3_objects(pmcid: str, timeout: float = 12.0) -> list[dict[str, Any]]:
    pmc = pmcid.strip().upper()
    if not pmc.startswith("PMC"):
        pmc = f"PMC{pmc}"
    url = f"{PMC_S3_BASE}/?list-type=2&prefix={urllib.parse.quote(pmc)}"
    raw = _http_get(url, timeout=timeout, max_bytes=1_500_000)
    root = ET.fromstring(raw)
    ns = {"s3": "http://s3.amazonaws.com/doc/2006-03-01/"}
    out: list[dict[str, Any]] = []
    for c in root.findall("s3:Contents", ns):
        key = c.findtext("s3:Key", "", ns)
        size = int(c.findtext("s3:Size", "0", ns) or "0")
        if key:
            out.append({
                "key": key,
                "size": size,
                "url": f"{PMC_S3_BASE}/{urllib.parse.quote(key)}",
                "filename": key.rsplit("/", 1)[-1],
            })
    return out


def fetch_crossref_update_links(doi: str, timeout: float = 12.0) -> dict[str, Any]:
    """Retrieve Crossref update-to / updated-by metadata for natural-experiment pairing."""
    clean = (doi or "").strip().lower()
    if not clean.startswith("10."):
        return {"checked": False, "doi": clean}
    url = f"{CROSSREF_BASE}/{urllib.parse.quote(clean, safe='')}?mailto=research@estcheck.com"
    try:
        data = json.loads(_http_get(url, timeout=timeout).decode("utf-8", errors="replace"))
        msg = data.get("message", {}) or {}
        return {
            "checked": True,
            "doi": clean,
            "title": (msg.get("title") or [""])[0][:180],
            "issued_year": ((msg.get("issued") or {}).get("date-parts") or [[None]])[0][0],
            "update_to": msg.get("update-to") or [],
            "updated_by": msg.get("updated-by") or [],
            "relation": msg.get("relation") or {},
        }
    except Exception as exc:
        return {"checked": False, "doi": clean, "error": str(exc)[:100]}


def search_pmc_oa_meta_analyses(year: int, *, retmax: int = 5000, timeout: float = 25.0) -> dict[str, Any]:
    term = f'("meta-analysis"[Title] OR "systematic review and meta-analysis"[Title]) AND "open access"[filter] AND {int(year)}[pdat]'
    q = urllib.parse.urlencode({"db": "pmc", "term": term, "retmax": str(min(retmax, 9999)), "retmode": "json"})
    data = json.loads(_http_get(f"{EUTILS_BASE}/esearch.fcgi?{q}", timeout=timeout).decode("utf-8", errors="replace"))
    es = data.get("esearchresult", {})
    ids = [f"PMC{x}" if not str(x).upper().startswith("PMC") else str(x).upper() for x in es.get("idlist", [])]
    return {"year": int(year), "total_available": int(es.get("count", 0) or 0), "pmcids": ids}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()
