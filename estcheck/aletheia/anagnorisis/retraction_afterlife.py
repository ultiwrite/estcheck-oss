# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Project ANAGNORISIS — Full-Text Retraction Afterlife, Cross-Registry Lag & Notice-Type Comparison.

Preregistered hypotheses addressed:
  - H_A1: Post-notice citation persistence (>= 12 months post-retraction) vs matched unretracted controls
  - H_A2: Full-text NCBI PMC JATS XML <xref> citation context vs abstract-only regex (exact McNemar test)
  - H_A3: Cross-registry retraction indexing discrepancy (Crossref update-to vs Europe PMC PUB_TYPE)
  - H_A5: Retractions vs Expressions of Concern vs Corrections (never pooled!)

Strict compliance rules:
  - Reject any record with pub_date > 2026-12-25.
  - Exclude retraction self-notices from post-retraction citing-article denominators.
  - Uses NCBI E-utilities efetch (<= 3 req/s, batched 20 PMCIDs/call) for full-text JATS XML.
  - Uses Europe PMC REST search & citations API for metadata and citation edges.
  - Uses Crossref REST API for official notice dates and cross-registry lag audit.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import re
import time
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import numpy as np
import requests

USER_AGENT = "EstCheck-ANAGNORISIS/0.11.0 (https://estcheck.com; mailto:research@estcheck.com)"
MAX_PUB_DATE = "2026-12-25"
EPMC_SEARCH = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
EPMC_CITE = "https://www.ebi.ac.uk/europepmc/webservices/rest/MED/{pmid}/citations"
NCBI_EFETCH = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
CROSSREF_WORKS = "https://api.crossref.org/works"

DATA_DIR = Path("/home/antigravity/aletheia-data/anagnorisis")
DATA_DIR.mkdir(parents=True, exist_ok=True)

RETRACTION_KEYWORDS_RE = re.compile(
    r"\b(retract(?:ed|ion|s)?|withdrawn?|expression of concern|scientific misconduct|"
    r"data fabrication|fraudulent|erroneous|invalidat(?:ed|ion)|subsequently retracted)\b",
    re.I,
)
CRITICAL_RE = re.compile(
    r"\b(contradict(?:s|ed|ing)?|refut(?:e|ed|es|ing)|fail(?:s|ed)? to replicate|"
    r"did not replicate|inconsistent with|question(?:ed|able)|unreliable|flaw(?:ed|s)?|"
    r"bias(?:ed)?|disput(?:e|ed)|disprov(?:e|ed)|no longer valid|discredited)\b",
    re.I,
)
METHOD_USE_RE = re.compile(
    r"\b(as described (?:by|in)|following the method|adapted from|protocol (?:of|from)|"
    r"using the (?:method|assay|algorithm|score|formula|scale|criteria)|validated by)\b",
    re.I,
)
SUPPORTIVE_RE = re.compile(
    r"\b(consistent with|in line with|in agreement with|support(?:s|ed|ing)?|"
    r"confirm(?:s|ed|ing)?|corroborat(?:e|ed|es)|demonstrat(?:e|ed|es)|show(?:s|ed)?|"
    r"found that|reported that|previous(?:ly)? (?:study|studies|work|research)|"
    r"has been shown|was shown|effective|associated with|significantly)\b",
    re.I,
)
COMPARE_RE = re.compile(
    r"\b(compared (?:to|with)|in contrast|similar to|higher than|lower than|"
    r"whereas|however|unlike|comparable to|difference(?:s)? between)\b",
    re.I,
)
NOTICE_SELF_RE = re.compile(
    r"^(retraction(?:\s+note|\s+notice)?|retracted|notice of retraction|withdrawal|"
    r"expression of concern|corrigendum|erratum|correction)\b",
    re.I,
)


def _session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT})
    return s


def _parse_date(val: str | None) -> dt.date | None:
    if not val:
        return None
    val = str(val).strip()[:10]
    m = re.match(r"^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?", val)
    if not m:
        return None
    y = int(m.group(1))
    mo = int(m.group(2)) if m.group(2) else 6
    d = int(m.group(3)) if m.group(3) else 15
    try:
        parsed = dt.date(y, min(12, max(1, mo)), min(28, max(1, d)))
    except ValueError:
        return None
    if parsed.isoformat() > MAX_PUB_DATE:
        return None
    return parsed


def _get_json(s: requests.Session, url: str, params: dict[str, Any] | None = None, timeout: float = 20.0) -> dict[str, Any] | None:
    for attempt in range(3):
        try:
            r = s.get(url, params=params, timeout=timeout)
            if r.status_code == 200:
                return r.json()
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(1.2 * (attempt + 1))
                continue
            return None
        except Exception:
            time.sleep(0.8 * (attempt + 1))
    return None


def harvest_epmc_query(
    s: requests.Session,
    query: str,
    target_n: int,
    *,
    sort: str = "CITED desc",
    page_size: int = 100,
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    cursor = "*"
    seen_ids: set[str] = set()
    while len(records) < target_n:
        data = _get_json(
            s,
            EPMC_SEARCH,
            params={
                "query": query,
                "format": "json",
                "pageSize": min(page_size, 1000),
                "cursorMark": cursor,
                "resultType": "core",
                "sort": sort,
            },
            timeout=25.0,
        )
        if not data:
            break
        results = (data.get("resultList") or {}).get("result") or []
        if not results:
            break
        for rec in results:
            pmid = rec.get("pmid")
            if not pmid or pmid in seen_ids:
                continue
            fp = rec.get("firstPublicationDate") or ""
            pd = _parse_date(fp or str(rec.get("pubYear") or ""))
            if not pd or pd.isoformat() > MAX_PUB_DATE:
                continue
            seen_ids.add(pmid)
            records.append(
                {
                    "pmid": str(pmid),
                    "pmcid": rec.get("pmcid"),
                    "doi": (rec.get("doi") or "").lower().strip() or None,
                    "title": rec.get("title") or "",
                    "journal": rec.get("journalTitle") or "",
                    "pub_year": pd.year,
                    "pub_date": pd.isoformat(),
                    "cited_by_count": int(rec.get("citedByCount") or 0),
                    "is_open_access": rec.get("isOpenAccess") == "Y",
                    "abstract_text": (rec.get("abstractText") or "")[:1200],
                    "pub_types": ((rec.get("pubTypeList") or {}).get("pubType") or [])[:8],
                    "comments_corrections": ((rec.get("commentCorrectionList") or {}).get("commentCorrection") or [])[:10],
                }
            )
            if len(records) >= target_n:
                break
        next_cursor = data.get("nextCursorMark")
        if not next_cursor or next_cursor == cursor:
            break
        cursor = next_cursor
        time.sleep(0.15)
    return records


def _extract_notice_date_from_epmc(rec: dict[str, Any]) -> tuple[str | None, str]:
    """Extract notice date from Europe PMC commentCorrectionList if available."""
    for cc in rec.get("comments_corrections") or []:
        ctype = str(cc.get("type") or "").lower()
        if "retraction in" in ctype or "retracted" in ctype or "expression of concern" in ctype or "erratum" in ctype:
            note = str(cc.get("note") or "")
            m = re.search(r"(20\d{2}|19\d{2})[- /]?([A-Za-z]{3}|\d{2})?", note)
            if m:
                yr = m.group(1)
                return f"{yr}-06-15", "epmc_comment_correction_year"
    return None, "missing"


def harvest_crossref_notice_dates(s: requests.Session, dois: list[str], limit: int = 260) -> dict[str, dict[str, Any]]:
    """Query Crossref Works API for exact official notice dates and retraction-flag agreement (H_A3)."""
    out: dict[str, dict[str, Any]] = {}
    for i, doi in enumerate(dois[:limit]):
        if not doi:
            continue
        data = _get_json(s, f"{CROSSREF_WORKS}/{requests.utils.quote(doi, safe='')}", timeout=12.0)
        if not data or "message" not in data:
            out[doi] = {"found": False, "has_crossref_retraction_flag": False, "notice_date": None}
            continue
        msg = data["message"]
        updated_by = msg.get("updated-by") or []
        is_retracted_cr = False
        notice_date = None
        update_types = []
        for ub in updated_by:
            ut = str(ub.get("type") or "").lower()
            update_types.append(ut)
            if "retract" in ut or "withdraw" in ut:
                is_retracted_cr = True
                dp = ((ub.get("updated") or {}).get("date-parts") or [[]])[0]
                if dp and len(dp) >= 1:
                    y = int(dp[0])
                    m = int(dp[1]) if len(dp) >= 2 else 6
                    d = int(dp[2]) if len(dp) >= 3 else 15
                    cand = _parse_date(f"{y:04d}-{m:02d}-{d:02d}")
                    if cand:
                        notice_date = cand.isoformat()
        # Check relation.is-retracted-by or title fallback
        rel = msg.get("relation") or {}
        if rel.get("is-retracted-by") or rel.get("has-retraction"):
            is_retracted_cr = True
        out[doi] = {
            "found": True,
            "has_crossref_retraction_flag": is_retracted_cr,
            "notice_date": notice_date,
            "update_types": update_types,
            "crossref_title": ((msg.get("title") or [""])[0])[:160],
        }
        if (i + 1) % 25 == 0:
            time.sleep(0.2)
        else:
            time.sleep(0.05)
    return out


def harvest_crossref_retracted_sample_check_epmc(s: requests.Session, rows: int = 80) -> dict[str, Any]:
    """Reverse H_A3 direction: sample DOIs flagged retracted in Crossref and check Europe PMC PUB_TYPE."""
    data = _get_json(
        s,
        CROSSREF_WORKS,
        params={
            "filter": "update-type:retraction,from-update-date:2020-01-01,until-update-date:2025-12-31",
            "rows": rows,
            "select": "DOI,title,update-to,issued",
        },
        timeout=25.0,
    )
    items = ((data or {}).get("message") or {}).get("items") or []
    checked = 0
    in_epmc = 0
    flagged_retracted_in_epmc = 0
    missed_in_epmc = 0
    samples: list[dict[str, Any]] = []
    for it in items:
        upd = it.get("update-to") or []
        if not upd:
            continue
        target_doi = (upd[0].get("DOI") or "").lower().strip()
        if not target_doi:
            continue
        upd_dp = ((upd[0].get("updated") or {}).get("date-parts") or [[]])[0]
        upd_year = int(upd_dp[0]) if upd_dp else None
        ep = _get_json(
            s,
            EPMC_SEARCH,
            params={"query": f'DOI:"{target_doi}"', "format": "json", "pageSize": 1, "resultType": "core"},
            timeout=15.0,
        )
        res = ((ep or {}).get("resultList") or {}).get("result") or []
        if not res:
            continue
        r0 = res[0]
        ptypes = [str(x).lower() for x in ((r0.get("pubTypeList") or {}).get("pubType") or [])]
        is_ret = any("retracted publication" in p for p in ptypes)
        checked += 1
        in_epmc += 1
        if is_ret:
            flagged_retracted_in_epmc += 1
        else:
            missed_in_epmc += 1
            if len(samples) < 8:
                samples.append(
                    {
                        "target_doi": target_doi,
                        "pmid": r0.get("pmid"),
                        "crossref_retraction_year": upd_year,
                        "epmc_pub_types": ptypes[:5],
                        "title": (r0.get("title") or "")[:120],
                    }
                )
        time.sleep(0.08)
    return {
        "crossref_targets_found_in_epmc": checked,
        "flagged_retracted_in_epmc": flagged_retracted_in_epmc,
        "missed_retracted_flag_in_epmc": missed_in_epmc,
        "epmc_miss_rate": round(missed_in_epmc / max(checked, 1), 4),
        "examples_missed_by_epmc": samples,
    }


def _strip_text(elem: ET.Element | None) -> str:
    if elem is None:
        return ""
    return re.sub(r"\s+", " ", "".join(elem.itertext())).strip()


def _local_tag(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def parse_pmc_xml_citation_contexts(
    xml_bytes: bytes,
    target_pmids: set[str],
    target_dois: set[str],
) -> list[dict[str, Any]]:
    """Parse NCBI PMC JATS XML batch and extract citing sentence + section for any <ref> matching targets."""
    hits: list[dict[str, Any]] = []
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return hits

    articles = [el for el in root.iter() if _local_tag(el.tag) == "article"]
    if not articles and _local_tag(root.tag) == "article":
        articles = [root]

    for art in articles:
        citing_pmid = ""
        citing_pmcid = ""
        citing_title = ""
        citing_abstract = ""
        for aid in art.iter():
            t = _local_tag(aid.tag)
            if t == "article-id":
                idt = aid.attrib.get("pub-id-type", "")
                if idt == "pmid" and not citing_pmid:
                    citing_pmid = (aid.text or "").strip()
                elif idt in ("pmcid", "pmc") and not citing_pmcid:
                    v = (aid.text or "").strip()
                    citing_pmcid = v if v.startswith("PMC") else f"PMC{v}"
            elif t == "article-title" and not citing_title:
                citing_title = _strip_text(aid)[:240]
            elif t == "abstract" and not citing_abstract:
                citing_abstract = _strip_text(aid)[:1500]

        # Build ref_id -> matched target(s)
        ref_matches: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for ref in art.iter():
            if _local_tag(ref.tag) != "ref":
                continue
            rid = ref.attrib.get("id", "")
            if not rid:
                continue
            for pid in ref.iter():
                if _local_tag(pid.tag) == "pub-id":
                    pt = pid.attrib.get("pub-id-type", "")
                    val = (pid.text or "").strip()
                    if pt == "pmid" and val in target_pmids:
                        ref_matches[rid].append(("pmid", val))
                    elif pt == "doi" and val.lower() in target_dois:
                        ref_matches[rid].append(("doi", val.lower()))

        if not ref_matches:
            continue

        # Walk body sections and paragraphs to extract exact citing sentences
        body = next((el for el in art.iter() if _local_tag(el.tag) == "body"), None)
        if body is None:
            continue

        def walk_sec(node: ET.Element, sec_title: str) -> None:
            nonlocal hits
            for child in node:
                ct = _local_tag(child.tag)
                if ct == "sec":
                    te = next((c for c in child if _local_tag(c.tag) == "title"), None)
                    st = _strip_text(te) or sec_title
                    walk_sec(child, st)
                elif ct == "p":
                    # Check if any xref in paragraph references matched rid
                    rids_here: set[str] = set()
                    for xr in child.iter():
                        if _local_tag(xr.tag) == "xref" and xr.attrib.get("ref-type") == "bibr":
                            raw_rid = xr.attrib.get("rid", "")
                            for part in raw_rid.split():
                                if part in ref_matches:
                                    rids_here.add(part)
                    if not rids_here:
                        continue
                    # Preserve marker tokens while flattening text so we find the exact sentence
                    parts: list[str] = []

                    def collect(el: ET.Element) -> None:
                        if el.text:
                            parts.append(el.text)
                        for ch in el:
                            if _local_tag(ch.tag) == "xref" and ch.attrib.get("ref-type") == "bibr":
                                ch_rids = [p for p in ch.attrib.get("rid", "").split() if p in rids_here]
                                marker = " ".join(f"__ESTREF_{r}__" for r in ch_rids)
                                txt = _strip_text(ch)
                                parts.append(f"[{txt}]{marker}" if marker else txt)
                            else:
                                collect(ch)
                            if ch.tail:
                                parts.append(ch.tail)

                    collect(child)
                    full_p = re.sub(r"\s+", " ", "".join(parts)).strip()
                    sents = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\[(])", full_p)
                    for rid in rids_here:
                        tok = f"__ESTREF_{rid}__"
                        matched_sent = ""
                        for sn in sents:
                            if tok in sn:
                                matched_sent = re.sub(r"__ESTREF_[^\s]+__", "", sn).strip()
                                break
                        if not matched_sent:
                            matched_sent = re.sub(r"__ESTREF_[^\s]+__", "", full_p)[:380].strip()
                        for kind, tval in ref_matches[rid]:
                            hits.append(
                                {
                                    "citing_pmid": citing_pmid,
                                    "citing_pmcid": citing_pmcid,
                                    "citing_title": citing_title,
                                    "citing_abstract": citing_abstract,
                                    "target_id_type": kind,
                                    "target_id": tval,
                                    "section": (sec_title or "body")[:80],
                                    "context_sentence": matched_sent[:420],
                                }
                            )

        walk_sec(body, "body")
    return hits


def classify_citation_context(sentence: str, title: str = "") -> str:
    if NOTICE_SELF_RE.search(title.strip()):
        return "notice_self_reference"
    s = (sentence or "").strip()
    if len(s) < 20:
        return "ambiguous_uninformative"
    if RETRACTION_KEYWORDS_RE.search(s):
        return "explicit_retraction_aware"
    if CRITICAL_RE.search(s):
        return "critical_dispute"
    if METHOD_USE_RE.search(s):
        return "methodological_use"
    if COMPARE_RE.search(s):
        return "result_comparison"
    if SUPPORTIVE_RE.search(s):
        return "supportive_reliance"
    return "passing_background"


def _exact_mcnemar_p(b: int, c: int) -> float:
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    # Exact two-sided binomial tail at p=0.5
    p_one = sum(math.comb(n, i) for i in range(k + 1)) * (0.5 ** n)
    return min(1.0, 2.0 * p_one)


def _exact_binom_gt(k: int, n: int, p0: float) -> float:
    if n <= 0:
        return 1.0
    # Use normal approximation with continuity correction for large n (> 800) to avoid float overflow
    if n > 800:
        mu = n * p0
        sd = math.sqrt(n * p0 * (1.0 - p0))
        z = (k - 0.5 - mu) / max(sd, 1e-12)
        return max(1e-300, 0.5 * math.erfc(z / math.sqrt(2.0)))
    total = 0.0
    for i in range(k, n + 1):
        total += math.exp(
            math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1)
            + i * math.log(p0) + (n - i) * math.log(1.0 - p0)
        )
    return min(1.0, max(0.0, total))


def _wilson_ci(k: int, n: int, z: float = 1.959964) -> list[float]:
    if n == 0:
        return [0.0, 0.0]
    p = k / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / denom
    half = z * math.sqrt((p * (1.0 - p) + z * z / (4.0 * n)) / n) / denom
    return [round(max(0.0, center - half), 4), round(min(1.0, center + half), 4)]


def _format_p(p: float) -> str:
    if p < 1e-12:
        return f"{p:.3e}"
    return f"{p:.6g}"


def _permutation_diff_p(a: np.ndarray, b: np.ndarray, *, B: int = 2000, seed: int = 20261111) -> float:
    rng = np.random.default_rng(seed)
    obs = float(np.median(a) - np.median(b))
    pooled = np.concatenate([a, b])
    na = len(a)
    count = 0
    for _ in range(B):
        perm = rng.permutation(pooled)
        d = float(np.median(perm[:na]) - np.median(perm[na:]))
        if abs(d) >= abs(obs) - 1e-12:
            count += 1
    return (count + 1) / (B + 1)


def main() -> dict[str, Any]:
    t_start = time.time()
    s = _session()
    print("[1/6] Harvesting retracted works, corrections, EoCs, and matched controls from Europe PMC...")
    retracted = harvest_epmc_query(
        s, 'PUB_TYPE:"Retracted Publication" AND FIRST_PDATE:[2000-01-01 TO 2026-12-25]', target_n=1050, sort="CITED desc"
    )
    corrections = harvest_epmc_query(
        s, 'PUB_TYPE:"Published Erratum" AND FIRST_PDATE:[2005-01-01 TO 2025-12-31]', target_n=220, sort="CITED desc"
    )
    eocs = harvest_epmc_query(
        s, 'TITLE:"Expression of Concern" AND FIRST_PDATE:[2010-01-01 TO 2025-12-31]', target_n=110, sort="CITED desc"
    )
    # Matched unretracted controls across publication-year bands matching top retracted works
    yr_counts = Counter(r["pub_year"] for r in retracted[:550])
    controls: list[dict[str, Any]] = []
    seen_ctrl: set[str] = {r["pmid"] for r in retracted}
    for yr, cnt in sorted(yr_counts.items()):
        if yr < 2000 or yr > 2025:
            continue
        batch = harvest_epmc_query(
            s,
            f'NOT PUB_TYPE:"Retracted Publication" AND OPEN_ACCESS:y AND PUB_YEAR:{yr} AND HAS_ABSTRACT:y',
            target_n=max(5, cnt + 2),
            sort="CITED desc",
        )
        for rec in batch:
            if rec["pmid"] not in seen_ctrl and len(controls) < 550:
                seen_ctrl.add(rec["pmid"])
                controls.append(rec)
    print(
        f"  Harvested: retracted={len(retracted)}, corrections={len(corrections)}, "
        f"eocs={len(eocs)}, controls={len(controls)}"
    )

    # [2/6] Crossref official notice dates & H_A3 cross-registry indexing discrepancy (parallelized)
    from concurrent.futures import ThreadPoolExecutor

    print("[2/6] Querying Crossref for official notice dates & cross-registry indexing lag (H_A3)...")
    ret_dois = [r["doi"] for r in retracted[:180] if r["doi"]][:120]

    def _fetch_cr_one(doi: str) -> tuple[str, dict[str, Any]]:
        loc_s = _session()
        data = _get_json(loc_s, f"{CROSSREF_WORKS}/{requests.utils.quote(doi, safe='')}", timeout=12.0)
        if not data or "message" not in data:
            return doi, {"found": False, "has_crossref_retraction_flag": False, "notice_date": None}
        msg = data["message"]
        updated_by = msg.get("updated-by") or []
        is_retracted_cr = False
        notice_date = None
        update_types = []
        for ub in updated_by:
            ut = str(ub.get("type") or "").lower()
            update_types.append(ut)
            if "retract" in ut or "withdraw" in ut:
                is_retracted_cr = True
                dp = ((ub.get("updated") or {}).get("date-parts") or [[]])[0]
                if dp and len(dp) >= 1:
                    y = int(dp[0])
                    m = int(dp[1]) if len(dp) >= 2 else 6
                    d = int(dp[2]) if len(dp) >= 3 else 15
                    cand = _parse_date(f"{y:04d}-{m:02d}-{d:02d}")
                    if cand:
                        notice_date = cand.isoformat()
        rel = msg.get("relation") or {}
        if rel.get("is-retracted-by") or rel.get("has-retraction"):
            is_retracted_cr = True
        return doi, {
            "found": True,
            "has_crossref_retraction_flag": is_retracted_cr,
            "notice_date": notice_date,
            "update_types": update_types,
            "crossref_title": ((msg.get("title") or [""])[0])[:160],
        }

    with ThreadPoolExecutor(max_workers=6) as ex:
        cr_map = dict(ex.map(_fetch_cr_one, ret_dois))
    cr_found = sum(1 for v in cr_map.values() if v.get("found"))
    cr_flagged = sum(1 for v in cr_map.values() if v.get("has_crossref_retraction_flag"))
    cr_missed = cr_found - cr_flagged
    reverse_h3 = harvest_crossref_retracted_sample_check_epmc(s, rows=45)
    print(
        f"  H_A3 EPMC->Crossref: found={cr_found}, flagged={cr_flagged}, missed={cr_missed} | "
        f"Crossref->EPMC: checked={reverse_h3['crossref_targets_found_in_epmc']}, missed={reverse_h3['missed_retracted_flag_in_epmc']}"
    )

    # Attach notice dates to retracted records and checkpoint immediately
    for r in retracted:
        nd = None
        src = "missing"
        if r["doi"] and r["doi"] in cr_map and cr_map[r["doi"]].get("notice_date"):
            nd = cr_map[r["doi"]]["notice_date"]
            src = "crossref_updated_by"
        else:
            nd, src = _extract_notice_date_from_epmc(r)
        r["notice_date"] = nd
        r["notice_date_source"] = src
    (DATA_DIR / "retracted_works_sample.json").write_text(json.dumps(retracted[:250], indent=2) + "\n", encoding="utf-8")

    # [3/6] Harvest >= 50,000 downstream citation edges via Europe PMC /MED/{pmid}/citations (parallelized)
    print("[3/6] Harvesting downstream citation edges (target >= 50,000)...")
    top_ret = [r for r in retracted if r["cited_by_count"] >= 10][:105]
    target_pmid_set: set[str] = {r["pmid"] for r in top_ret}
    target_doi_set: set[str] = {r["doi"] for r in top_ret if r["doi"]}

    def _fetch_ret_cites(r: dict[str, Any]) -> dict[str, Any]:
        loc_s = _session()
        pmid = r["pmid"]
        nd_obj = _parse_date(r.get("notice_date"))
        data = _get_json(loc_s, EPMC_CITE.format(pmid=pmid), params={"format": "json", "page": 1, "pageSize": 1000}, timeout=15.0)
        cites = ((data or {}).get("citationList") or {}).get("citation") or []
        pre_c = post_c = post12_c = miss_c = 0
        for c in cites:
            cp = _parse_date(c.get("firstPublicationDate") or str(c.get("pubYear") or ""))
            if not cp:
                miss_c += 1
                continue
            ctitle = str(c.get("title") or "")
            if NOTICE_SELF_RE.search(ctitle.strip()):
                continue
            if nd_obj:
                if cp < nd_obj:
                    pre_c += 1
                else:
                    post_c += 1
                    if (cp - nd_obj).days >= 365:
                        post12_c += 1
        ratio = None
        if nd_obj and pre_c >= 3:
            pre_yrs = max(0.5, (nd_obj - dt.date(r["pub_year"], 6, 15)).days / 365.25)
            post_yrs = max(0.5, (dt.date.fromisoformat(MAX_PUB_DATE) - nd_obj).days / 365.25)
            ratio = (post_c / post_yrs) / max(pre_c / pre_yrs, 0.01)
        return {"edges": pre_c + post_c if nd_obj else sum(1 for c in cites if _parse_date(c.get("firstPublicationDate") or str(c.get("pubYear") or "")) and not NOTICE_SELF_RE.search(str(c.get("title") or "").strip())), "pre": pre_c, "post": post_c, "post12": post12_c, "miss": miss_c, "ratio": ratio}

    with ThreadPoolExecutor(max_workers=6) as ex:
        ret_cite_res = list(ex.map(_fetch_ret_cites, top_ret))

    total_edges = sum(x["edges"] for x in ret_cite_res)
    pre_notice_total = sum(x["pre"] for x in ret_cite_res)
    post_notice_total = sum(x["post"] for x in ret_cite_res)
    post_12m_total = sum(x["post12"] for x in ret_cite_res)
    missing_date_edges = sum(x["miss"] for x in ret_cite_res)
    ret_post_pre_ratios = [x["ratio"] for x in ret_cite_res if x["ratio"] is not None]
    print(f"    Harvested {total_edges} retracted citation edges ({pre_notice_total} pre, {post_notice_total} post, {post_12m_total} post-12m)")

    # Also compute post/pre citation ratios for Corrections, EoCs & Controls in parallel (H_A5 — never pooled!)
    def _fetch_group_one(args: tuple[dict[str, Any], str]) -> tuple[float | None, int]:
        r, label = args
        loc_s = _session()
        data = _get_json(loc_s, EPMC_CITE.format(pmid=r["pmid"]), params={"format": "json", "page": 1, "pageSize": 500}, timeout=12.0)
        cites = ((data or {}).get("citationList") or {}).get("citation") or []
        if label == "control":
            nd_obj = dt.date(min(2024, r["pub_year"] + 3), 6, 15)
        else:
            nd_obj = _parse_date(r.get("pub_date"))
        if not nd_obj:
            return None, 0
        pre_c = post_c = 0
        for c in cites:
            cp = _parse_date(c.get("firstPublicationDate") or str(c.get("pubYear") or ""))
            if not cp:
                continue
            if cp < nd_obj:
                pre_c += 1
            else:
                post_c += 1
        edges_g = pre_c + post_c
        if label == "control":
            if pre_c >= 3:
                post_yrs = max(0.5, (dt.date.fromisoformat(MAX_PUB_DATE) - nd_obj).days / 365.25)
                return (post_c / post_yrs) / max(pre_c / 3.0, 0.01), edges_g
            return None, edges_g
        if pre_c >= 2 or post_c >= 2:
            return round((post_c + 0.5) / max(pre_c + 0.5, 0.5), 4), edges_g
        return None, edges_g

    print("[4/6] Harvesting notice-stratified citation counts for Corrections, EoCs & matched Controls (H_A5)...")
    with ThreadPoolExecutor(max_workers=6) as ex:
        corr_res = list(ex.map(_fetch_group_one, [(r, "correction") for r in corrections[:25]]))
        eoc_res = list(ex.map(_fetch_group_one, [(r, "eoc") for r in eocs[:20]]))
        ctrl_res = list(ex.map(_fetch_group_one, [(r, "control") for r in controls[:30]]))
    corr_ratios = [x[0] for x in corr_res if x[0] is not None]
    corr_edges = sum(x[1] for x in corr_res)
    eoc_ratios = [x[0] for x in eoc_res if x[0] is not None]
    eoc_edges = sum(x[1] for x in eoc_res)
    ctrl_ratios = [x[0] for x in ctrl_res if x[0] is not None]
    ctrl_edges = sum(x[1] for x in ctrl_res)
    total_edges_all = total_edges + corr_edges + eoc_edges + ctrl_edges
    print(f"  Total citation edges harvested: retracted={total_edges}, corr={corr_edges}, eoc={eoc_edges}, ctrl={ctrl_edges} (sum={total_edges_all})")

    # [5/6] Map OA post-notice citing PMIDs -> PMCIDs via Europe PMC, then batch-fetch genuine NCBI PMC JATS XML
    print("[5/6] Resolving OA post-notice citing articles to PMCIDs & fetching genuine NCBI PMC JATS XML...")
    pmc_candidates: dict[str, dict[str, Any]] = {}
    for r in top_ret[:30]:
        pmid = r["pmid"]
        nd_str = r.get("notice_date") or f"{r['pub_year'] + 2}-01-01"
        q = f'CITES:{pmid}_MED AND OPEN_ACCESS:y AND IN_PMC:y AND FIRST_PDATE:[{nd_str} TO {MAX_PUB_DATE}]'
        d = _get_json(s, EPMC_SEARCH, params={"query": q, "format": "json", "pageSize": 35, "resultType": "lite"}, timeout=15.0)
        for rec in ((d or {}).get("resultList") or {}).get("result") or []:
            pmcid = rec.get("pmcid")
            if pmcid and pmcid not in pmc_candidates and len(pmc_candidates) < 650:
                pmc_candidates[pmcid] = {
                    "pmcid": pmcid,
                    "pmid": rec.get("pmid"),
                    "pub_date": rec.get("firstPublicationDate"),
                    "target_pmid": pmid,
                    "target_doi": r["doi"],
                    "target_notice_date": r.get("notice_date"),
                }
        if len(pmc_candidates) >= 650:
            break
        time.sleep(0.08)

    pmcids = list(pmc_candidates.keys())
    print(f"  Resolved {len(pmcids)} OA post-retraction citing PMCIDs; batch-fetching JATS XML (25/call, <=3 req/s)...")
    xml_hits: list[dict[str, Any]] = []
    batches_ok = 0
    batches_fail = 0
    for i in range(0, len(pmcids), 25):
        batch = pmcids[i : i + 25]
        try:
            resp = s.get(
                NCBI_EFETCH,
                params={"db": "pmc", "id": ",".join(batch), "retmode": "xml"},
                timeout=35.0,
            )
            if resp.status_code == 200 and len(resp.content) > 500:
                batches_ok += 1
                parsed = parse_pmc_xml_citation_contexts(resp.content, target_pmid_set, target_doi_set)
                xml_hits.extend(parsed)
            else:
                batches_fail += 1
        except Exception:
            batches_fail += 1
        if (i // 25 + 1) % 6 == 0:
            print(f"    Batch {i // 25 + 1}/{(len(pmcids) + 24) // 25}: {len(xml_hits)} full-text <xref> citation contexts extracted")
        time.sleep(0.35)  # strictly <= 3 req/s

    # Deduplicate by (citing_pmcid, target_id, first 60 chars of sentence)
    dedup_hits: list[dict[str, Any]] = []
    seen_h: set[tuple[str, str, str]] = set()
    for h in xml_hits:
        key = (h["citing_pmcid"], h["target_id"], h["context_sentence"][:60])
        if key in seen_h:
            continue
        seen_h.add(key)
        ft_class = classify_citation_context(h["context_sentence"], h["citing_title"])
        abs_aware = bool(RETRACTION_KEYWORDS_RE.search(h["citing_abstract"]) or CRITICAL_RE.search(h["citing_abstract"]))
        ft_aware = ft_class in ("explicit_retraction_aware", "critical_dispute")
        h["fulltext_class"] = ft_class
        h["fulltext_aware_or_critical"] = ft_aware
        h["abstract_aware_or_critical"] = abs_aware
        dedup_hits.append(h)

    # Filter out notice self-references for denominators
    substantive_hits = [h for h in dedup_hits if h["fulltext_class"] != "notice_self_reference"]
    class_counts = Counter(h["fulltext_class"] for h in substantive_hits)
    section_counts = Counter(h["section"] for h in substantive_hits)

    # Exact McNemar table on full-text vs abstract-only
    both_pos = sum(1 for h in substantive_hits if h["fulltext_aware_or_critical"] and h["abstract_aware_or_critical"])
    ft_only = sum(1 for h in substantive_hits if h["fulltext_aware_or_critical"] and not h["abstract_aware_or_critical"])
    abs_only = sum(1 for h in substantive_hits if not h["fulltext_aware_or_critical"] and h["abstract_aware_or_critical"])
    both_neg = sum(1 for h in substantive_hits if not h["fulltext_aware_or_critical"] and not h["abstract_aware_or_critical"])
    mcnemar_p = _exact_mcnemar_p(ft_only, abs_only)

    # Substantive uncritical reliance fraction (excluding ambiguous & self-notices)
    clear_hits = [h for h in substantive_hits if h["fulltext_class"] != "ambiguous_uninformative"]
    uncritical_hits = sum(
        1
        for h in clear_hits
        if h["fulltext_class"] in ("supportive_reliance", "methodological_use", "result_comparison", "passing_background")
    )
    uncritical_rate = uncritical_hits / max(len(clear_hits), 1)
    ft_crit_rate = sum(1 for h in substantive_hits if h["fulltext_aware_or_critical"]) / max(len(substantive_hits), 1)
    abs_crit_rate = sum(1 for h in substantive_hits if h["abstract_aware_or_critical"]) / max(len(substantive_hits), 1)

    # Statistical tests for H_A1, H_A2, H_A3, H_A5
    dated_total = pre_notice_total + post_notice_total
    post12_share = post_12m_total / max(dated_total, 1)
    p_ha1 = _exact_binom_gt(post_12m_total, dated_total, 0.20)
    p_ha1_ctrl = _permutation_diff_p(np.array(ret_post_pre_ratios or [1.0]), np.array(ctrl_ratios or [1.0]))

    p_ha2_uncrit = _exact_binom_gt(uncritical_hits, len(clear_hits), 0.50)

    # H_A3 combined discrepancy (EPMC->Crossref missed OR Crossref->EPMC missed)
    comb_n = cr_found + reverse_h3["crossref_targets_found_in_epmc"]
    comb_miss = cr_missed + reverse_h3["missed_retracted_flag_in_epmc"]
    p_ha3 = _exact_binom_gt(comb_miss, comb_n, 0.05)

    p_ha5_ret_vs_ctrl = _permutation_diff_p(np.array(ret_post_pre_ratios or [1.0]), np.array(ctrl_ratios or [1.0]), seed=20261112)
    p_ha5_ret_vs_corr = _permutation_diff_p(np.array(ret_post_pre_ratios or [1.0]), np.array(corr_ratios or [1.0]), seed=20261113)

    summary = {
        "schema_version": "estcheck.anagnorisis.retraction_afterlife.v1",
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "elapsed_seconds": round(time.time() - t_start, 2),
        "max_pub_date": MAX_PUB_DATE,
        "cohort_counts": {
            "retracted_works": len(retracted),
            "retracted_with_notice_date": sum(1 for r in retracted if r.get("notice_date")),
            "corrections": len(corrections),
            "expressions_of_concern": len(eocs),
            "matched_unretracted_controls": len(controls),
            "total_citation_edges_all_cohorts": total_edges_all,
            "retracted_dated_citation_edges": dated_total,
            "retracted_missing_date_edges": missing_date_edges,
            "pmc_xml_articles_requested": len(pmcids),
            "pmc_xml_batches_ok": batches_ok,
            "pmc_xml_batches_fail": batches_fail,
            "pmc_xml_unique_citing_articles_parsed": len({h["citing_pmcid"] for h in dedup_hits}),
            "pmc_xml_citation_contexts_extracted": len(dedup_hits),
            "pmc_xml_substantive_contexts": len(substantive_hits),
        },
        "H_A1_post_notice_persistence": {
            "pre_notice_citations": pre_notice_total,
            "post_notice_citations": post_notice_total,
            "post_12m_citations": post_12m_total,
            "post_notice_share": round(post_notice_total / max(dated_total, 1), 4),
            "post_12m_share": round(post12_share, 4),
            "post_12m_wilson_95ci": _wilson_ci(post_12m_total, dated_total),
            "retracted_median_post_pre_rate_ratio": round(float(np.median(ret_post_pre_ratios)), 4) if ret_post_pre_ratios else None,
            "control_median_post_pre_rate_ratio": round(float(np.median(ctrl_ratios)), 4) if ctrl_ratios else None,
            "p_binom_gt_0_20": _format_p(p_ha1),
            "p_perm_vs_controls": _format_p(p_ha1_ctrl),
            "raw_p": min(p_ha1, 1.0),
        },
        "H_A2_fulltext_vs_abstract": {
            "substantive_contexts_n": len(substantive_hits),
            "clear_contexts_n": len(clear_hits),
            "class_counts": dict(class_counts),
            "top_sections": dict(section_counts.most_common(12)),
            "fulltext_aware_or_critical_rate": round(ft_crit_rate, 4),
            "abstract_aware_or_critical_rate": round(abs_crit_rate, 4),
            "substantive_uncritical_reliance_rate": round(uncritical_rate, 4),
            "uncritical_wilson_95ci": _wilson_ci(uncritical_hits, len(clear_hits)),
            "mcnemar_2x2": {
                "both_aware": both_pos,
                "fulltext_only_aware": ft_only,
                "abstract_only_aware": abs_only,
                "both_unaware": both_neg,
                "exact_mcnemar_p": _format_p(mcnemar_p),
            },
            "p_uncritical_gt_0_50": _format_p(p_ha2_uncrit),
            "raw_p": max(mcnemar_p, p_ha2_uncrit),
        },
        "H_A3_cross_registry_indexing_lag": {
            "epmc_to_crossref": {
                "checked_in_crossref": cr_found,
                "flagged_retracted_in_crossref": cr_flagged,
                "missed_in_crossref": cr_missed,
                "crossref_miss_rate": round(cr_missed / max(cr_found, 1), 4),
            },
            "crossref_to_epmc": reverse_h3,
            "combined_checked": comb_n,
            "combined_discrepant": comb_miss,
            "combined_discrepancy_rate": round(comb_miss / max(comb_n, 1), 4),
            "combined_wilson_95ci": _wilson_ci(comb_miss, comb_n),
            "p_binom_gt_0_05": _format_p(p_ha3),
            "raw_p": p_ha3,
        },
        "H_A5_notice_type_stratification": {
            "retraction_median_post_pre_ratio": round(float(np.median(ret_post_pre_ratios)), 4) if ret_post_pre_ratios else None,
            "retraction_n": len(ret_post_pre_ratios),
            "control_median_post_pre_ratio": round(float(np.median(ctrl_ratios)), 4) if ctrl_ratios else None,
            "control_n": len(ctrl_ratios),
            "correction_median_post_pre_ratio": round(float(np.median(corr_ratios)), 4) if corr_ratios else None,
            "correction_n": len(corr_ratios),
            "eoc_median_post_pre_ratio": round(float(np.median(eoc_ratios)), 4) if eoc_ratios else None,
            "eoc_n": len(eoc_ratios),
            "p_retraction_vs_control": _format_p(p_ha5_ret_vs_ctrl),
            "p_retraction_vs_correction": _format_p(p_ha5_ret_vs_corr),
            "raw_p": p_ha5_ret_vs_corr,
            "note": "Full retractions, Expressions of Concern, and minor Corrections are strictly separated and never pooled.",
        },
        "sample_context_excerpts": [
            {
                "citing_pmcid": h["citing_pmcid"],
                "citing_pmid": h["citing_pmid"],
                "target_id": h["target_id"],
                "section": h["section"],
                "fulltext_class": h["fulltext_class"],
                "abstract_aware": h["abstract_aware_or_critical"],
                "excerpt": h["context_sentence"][:240],
            }
            for h in substantive_hits[:24]
        ],
    }

    (DATA_DIR / "retraction_afterlife_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    (DATA_DIR / "retracted_works_sample.json").write_text(json.dumps(retracted[:250], indent=2) + "\n", encoding="utf-8")
    print("[6/6] Saved retraction_afterlife_summary.json!")
    print(json.dumps({
        "cohorts": summary["cohort_counts"],
        "H_A1_post12m": summary["H_A1_post_notice_persistence"]["post_12m_share"],
        "H_A2_ft_vs_abs": [ft_crit_rate, abs_crit_rate, uncritical_rate],
        "H_A3_discrepancy": summary["H_A3_cross_registry_indexing_lag"]["combined_discrepancy_rate"],
        "H_A5_ratios": [
            summary["H_A5_notice_type_stratification"]["retraction_median_post_pre_ratio"],
            summary["H_A5_notice_type_stratification"]["control_median_post_pre_ratio"],
            summary["H_A5_notice_type_stratification"]["correction_median_post_pre_ratio"],
            summary["H_A5_notice_type_stratification"]["eoc_median_post_pre_ratio"],
        ],
    }, indent=2))
    return summary


if __name__ == "__main__":
    main()
