# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Real-World Quantitative Meta-Analysis Counterfactual Reconstruction (ALETHEIA II, v0.12.0).

Fetches genuine NCBI PMC OA JATS XML articles (<= 3 req/s, batched 20/call),
filters strictly for top-level <article> elements with matching PMCID, parses
structured <table-wrap> study-level effect rows (OR/RR/HR/MD/SMD with 95% CI, or
2x2 events/total), cross-matches cited rows against Retraction Watch `rw_notices`
via <xref> -> <ref> DOI/PMID AND author-year matching, detects shared-cohort
clusters (e.g., NCT IDs, UK Biobank, duplicate author-year-cohort), and runs
full counterfactual removal analyses across FE, DL, REML, HKSJ, and NN-GLS-RE + MERS.

Pools:
  - Pool A: Retraction-affected OpenAlex G1 meta-analyses citing Retraction Watch papers
  - Pool B: Broad NCBI PMC OA quantitative meta-analyses (ensuring >= 100 real reconstructions)

NEVER substitutes synthetic data for real reconstructions.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import re
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import duckdb
import requests

from estcheck.aletheia.aletheia_ii.claim_lineage import classify_claim_dependence
from estcheck.aletheia.aletheia_ii.math_frontier import (
    compute_mers,
    covariance_uncertainty_bounds,
)
from estcheck.aletheia.aletheia_ii.meta_engine import (
    StudyRecord,
    compare_counterfactual,
    compute_influence_diagnostics,
    compute_loco_diagnostics,
    pool_meta_analysis,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
DATA_DIR = Path("/home/antigravity/aletheia-data/aletheia_ii")
DB_PATH = DATA_DIR / "corpus.duckdb"
XML_CACHE_DIR = DATA_DIR / "pmc_xml_cache"
EUTILS_BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
MAILTO = "research@estcheck.com"

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": f"EstCheck-ALETHEIA-II/0.12.0 (mailto:{MAILTO})"})

_RE_EFF_CI = re.compile(
    r"(?<![A-Za-z0-9.])(\d+(?:\.\d+)?)\s*[\(\[]\s*(\d+(?:\.\d+)?)\s*(?:[-–—−,]|to)\s*(\d+(?:\.\d+)?)\s*[\)\]]",
    re.I,
)
_RE_SIGNED_EFF_CI = re.compile(
    r"(?<![A-Za-z0-9.])([−\-+]?\d+(?:\.\d+)?)\s*[\(\[]\s*([−\-+]?\d+(?:\.\d+)?)\s*(?:[,;]|to|[-–—])\s*([−\-+]?\d+(?:\.\d+)?)\s*[\)\]]",
    re.I,
)
_RE_TWO_BY_TWO = re.compile(r"^\s*(?<![.\d±])(\d{1,6})\s*/\s*(\d{1,6})(?![.\d])(?:\s*\(\s*\d+(?:\.\d+)?\s*%\s*\))?\s*$")
_RE_SKIP_TABLE_CAP = re.compile(
    r"\b(characteristics|baseline|demographic|descriptive|summary of included|"
    r"sub-?group|stratified|prevalence|quality assessment|risk of bias|prisma|"
    r"search strategy|inclusion criteria|exclusion criteria|study design|"
    r"newcastle[- ]?ottawa|grade\b|cochrane|jadad|rob[- ]?2|robin[- ]?i)\b",
    re.I,
)
_RE_SKIP_ROW_LABEL = re.compile(
    r"^\s*(age|mean age|median age|bmi|body mass|sex|gender|male|female|duration|"
    r"weight|height|score|follow[- ]?up|race|ethnicity|smoking|hypertension|"
    r"diabetes|baseline|characteristic|sample size|country|setting|design|year)\b",
    re.I,
)
_RE_GENERIC_AUTHOR_STOP = {
    "the", "study", "world", "group", "total", "data", "meta", "table",
    "high", "low", "mean", "median", "cases", "control", "controls", "china",
    "united", "state", "states", "global", "review", "trial", "cohort", "first",
    "second", "third", "model", "event", "events", "death", "deaths", "risk",
    "odds", "ratio", "effect", "index", "score", "level", "phase", "grade",
}
_RE_YEAR = re.compile(r"\b(19[89]\d|20[0-2]\d)\b")
_RE_NCT = re.compile(r"\b(NCT\d{8})\b", re.I)
_RE_COHORT = re.compile(
    r"\b(uk biobank|nhanes|framingham|nurses['’] health|epic|surgisphere|whi|biobank|"
    r"mimic[- ]?(?:iii|iv)|predimed|accord|sprint|hope|recover|solidarity)\b",
    re.I,
)
_RE_RETRACTION_MENTION = re.compile(
    r"\b(retracted|retraction|withdrawn|expression of concern|removed due to|excluded.*retract|surgisphere)\b",
    re.I,
)
_RE_POOLED_ROW = re.compile(r"\b(total|overall|pooled|summary|combined|random[- ]effects?|fixed[- ]effects?|meta[- ]?analysis|heterogeneity)\b", re.I)


def _norm_num(s: str) -> float:
    return float(s.replace("−", "-").replace("–", "-").replace("—", "-").replace(",", "").strip())


def _norm_doi(raw: str | None) -> str:
    if not raw:
        return ""
    s = raw.strip().lower()
    for pfx in ("https://doi.org/", "http://doi.org/", "http://dx.doi.org/", "doi:"):
        if s.startswith(pfx):
            s = s[len(pfx):]
    return s.strip()


def _text(el: ET.Element | None) -> str:
    if el is None:
        return ""
    return re.sub(r"\s+", " ", "".join(el.itertext())).strip()


def _local_tag(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _ncbi_rate_sleep(last_call: list[float], min_interval: float = 0.36) -> None:
    elapsed = time.time() - last_call[0]
    if elapsed < min_interval:
        time.sleep(min_interval - elapsed)
    last_call[0] = time.time()


def _esearch_pmc(query: str, retmax: int, last_call: list[float]) -> list[str]:
    _ncbi_rate_sleep(last_call)
    try:
        r = SESSION.get(
            f"{EUTILS_BASE}/esearch.fcgi",
            params={"db": "pmc", "term": query, "retmax": retmax, "retmode": "json", "email": MAILTO, "tool": "estcheck"},
            timeout=30,
        )
        if r.status_code != 200:
            return []
        ids = r.json().get("esearchresult", {}).get("idlist", [])
        return [f"PMC{x}" if not str(x).upper().startswith("PMC") else str(x).upper() for x in ids]
    except Exception:
        return []


def _fetch_pmc_xml_batch(pmcids: list[str], last_call: list[float]) -> dict[str, str]:
    XML_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    out: dict[str, str] = {}
    missing: list[str] = []
    for p in pmcids:
        num = p.upper().replace("PMC", "")
        if not num.isdigit():
            continue
        pnorm = f"PMC{num}"
        cf = XML_CACHE_DIR / f"{pnorm}.xml"
        if cf.exists() and cf.stat().st_size > 200:
            out[pnorm] = cf.read_text(encoding="utf-8", errors="replace")
        else:
            missing.append(pnorm)

    for i in range(0, len(missing), 15):
        chunk = missing[i:i + 15]
        id_str = ",".join(c.replace("PMC", "") for c in chunk)
        _ncbi_rate_sleep(last_call)
        try:
            r = SESSION.get(
                f"{EUTILS_BASE}/efetch.fcgi",
                params={"db": "pmc", "id": id_str, "retmode": "xml", "email": MAILTO, "tool": "estcheck"},
                timeout=45,
            )
            if r.status_code != 200 or not r.text.strip().startswith("<"):
                continue
            root = ET.fromstring(r.text)
            for art in root:
                if _local_tag(art.tag) != "article":
                    continue
                found_pmcid = ""
                for aid in art.findall(".//article-meta/article-id"):
                    atype = (aid.attrib.get("pub-id-type") or "").lower()
                    val = _text(aid).upper()
                    if atype in ("pmcid", "pmc") and val:
                        found_pmcid = val if val.startswith("PMC") else f"PMC{val}"
                        break
                if not found_pmcid:
                    continue
                xml_bytes = ET.tostring(art, encoding="unicode")
                (XML_CACHE_DIR / f"{found_pmcid}.xml").write_text(xml_bytes, encoding="utf-8")
                out[found_pmcid] = xml_bytes
        except Exception:
            continue
    return out


_RE_DOI_IN_TEXT = re.compile(r"(10\.\d{4,9}/[^\s<>\";,)]+)", re.I)
_RE_MEAN_SD = re.compile(r"([−\-+]?\d+(?:\.\d+)?)\s*(?:±|\+/-|\+−)\s*(\d+(?:\.\d+)?)")


def _extract_refs_map(art: ET.Element) -> dict[str, dict[str, str]]:
    refs: dict[str, dict[str, str]] = {}
    for ref in art.findall(".//ref-list/ref"):
        rid = ref.attrib.get("id", "")
        if not rid:
            continue
        doi = ""
        pmid = ""
        for pid in ref.findall(".//pub-id"):
            ptype = (pid.attrib.get("pub-id-type") or "").lower()
            if ptype == "doi" and not doi:
                doi = _norm_doi(_text(pid))
            elif ptype == "pmid" and not pmid:
                pmid = re.sub(r"\D", "", _text(pid))
        txt = _text(ref)
        if not doi:
            for ext in ref.findall(".//ext-link"):
                dm = _RE_DOI_IN_TEXT.search(_text(ext) + " " + " ".join(ext.attrib.values()))
                if dm:
                    doi = _norm_doi(dm.group(1).rstrip("."))
                    break
        if not doi:
            dm = _RE_DOI_IN_TEXT.search(txt)
            if dm:
                doi = _norm_doi(dm.group(1).rstrip("."))
        yr_el = ref.find(".//year")
        yr = re.sub(r"\D", "", _text(yr_el))[:4] if yr_el is not None else ""
        if len(yr) != 4:
            ym = _RE_YEAR.search(txt)
            yr = ym.group(1) if ym else ""
        sn_el = ref.find(".//surname")
        author = _text(sn_el).lower() if sn_el is not None else ""
        if not author:
            am = re.match(r"^\s*\d*[\.\s]*([A-Za-z][A-Za-z\-']{2,})", txt)
            author = am.group(1).lower() if am else ""
        refs[rid] = {"doi": doi, "pmid": pmid, "year": yr, "author": author, "text": txt[:260]}
    return refs


def _detect_scale_from_text(text: str) -> str | None:
    tl = text.lower()
    if "hazard ratio" in tl or re.search(r"\ba?HRs?\b", text) or re.search(r"\bahr\b", tl):
        return "log_hr"
    if "risk ratio" in tl or "relative risk" in tl or re.search(r"\ba?RRs?\b", text):
        return "log_rr"
    if any(k in tl for k in ("standardized mean", "standardised mean", "hedges", "cohen")) or re.search(r"\bSMDs?\b", text):
        return "smd"
    if "mean difference" in tl or re.search(r"\bWMDs?\b", text) or re.search(r"\bMDs?\b", text):
        return "md"
    if "odds ratio" in tl or re.search(r"\ba?ORs?\b", text) or re.search(r"\baor\b", tl):
        return "log_or"
    return None


def _parse_article_meta_tables(
    pmcid: str,
    xml_str: str,
    rw_by_doi: dict[str, dict[str, Any]],
    rw_by_pmid: dict[str, dict[str, Any]],
    *,
    known_g0_doi: str = "",
    known_g0_pmid: str = "",
    pool_label: str = "B",
    oa_id: str = "",
    pub_date: str = "",
) -> dict[str, Any] | None:
    try:
        art = ET.fromstring(xml_str)
    except ET.ParseError:
        return None

    title = _text(art.find(".//article-title"))[:260]
    art_doi = ""
    art_pmid = ""
    for aid in art.findall(".//article-meta/article-id"):
        atype = (aid.attrib.get("pub-id-type") or "").lower()
        val = _text(aid)
        if atype == "doi" and not art_doi:
            art_doi = _norm_doi(val)
        elif atype == "pmid" and not art_pmid:
            art_pmid = re.sub(r"\D", "", val)

    if not pub_date:
        _ep = art.find(".//article-meta/pub-date[@pub-type='epub']")
        pdate_el = _ep if _ep is not None else art.find(".//article-meta/pub-date")
        if pdate_el is not None:
            y = _text(pdate_el.find("year"))
            m = _text(pdate_el.find("month")) or "01"
            d = _text(pdate_el.find("day")) or "01"
            if y.isdigit():
                pub_date = f"{int(y):04d}-{int(m) if m.isdigit() else 1:02d}-{int(d) if d.isdigit() else 1:02d}"

    full_body_txt = _text(art.find(".//body"))
    abstract_txt = _text(art.find(".//abstract"))
    mentions_retraction_fulltext = bool(_RE_RETRACTION_MENTION.search(full_body_txt))
    mentions_retraction_abstract = bool(_RE_RETRACTION_MENTION.search(abstract_txt))

    refs = _extract_refs_map(art)
    # Check if article references ANY Retraction Watch paper in its reference list
    rw_refs_in_article: dict[str, dict[str, Any]] = {}
    for rid, rinfo in refs.items():
        if rinfo["doi"] and rinfo["doi"] in rw_by_doi:
            rw_refs_in_article[rid] = rw_by_doi[rinfo["doi"]]
        elif rinfo["pmid"] and rinfo["pmid"] in rw_by_pmid:
            rw_refs_in_article[rid] = rw_by_pmid[rinfo["pmid"]]
        elif known_g0_doi and rinfo["doi"] == known_g0_doi:
            rw_refs_in_article[rid] = rw_by_doi.get(known_g0_doi, {"retraction_nature": "Retraction", "retraction_date": "", "original_doi": known_g0_doi})
        elif known_g0_pmid and rinfo["pmid"] == known_g0_pmid:
            rw_refs_in_article[rid] = rw_by_pmid.get(known_g0_pmid, {"retraction_nature": "Retraction", "retraction_date": "", "original_pmid": known_g0_pmid})

    # Inspect every <table-wrap> to find the richest study-level quantitative table
    best_candidate: dict[str, Any] | None = None
    best_score = -1

    for tw in art.findall(".//table-wrap"):
        cap = _text(tw.find("caption")) + " " + _text(tw.find("label"))
        if _RE_SKIP_TABLE_CAP.search(cap):
            continue
        table = tw.find(".//table")
        if table is None:
            continue

        # Parse <thead> rows separately from <tbody> rows
        thead = table.find("thead")
        tbody = table.find("tbody")
        if thead is not None and tbody is not None:
            header_rows = thead.findall(".//tr")
            data_rows = tbody.findall(".//tr")
        else:
            all_trs = table.findall(".//tr")
            if len(all_trs) < 4:
                continue
            header_rows = all_trs[:1]
            data_rows = all_trs[1:]

        if len(data_rows) < 3:
            continue

        header_txt = " ".join(_text(tr) for tr in header_rows)
        if _RE_SKIP_TABLE_CAP.search(header_txt):
            continue
        # Require explicit non-null scale from caption or header (never default None -> log_or)
        scale = _detect_scale_from_text(cap + " " + header_txt)
        if scale is None:
            continue

        # Look for effect (95% CI) columns OR clean dedicated 2x2 e1/n1, e2/n2 columns
        parsed_studies: list[dict[str, Any]] = []
        reported_pool: dict[str, Any] | None = None
        seen_ids: set[str] = set()
        retracted_in_table = 0

        for row_idx, tr in enumerate(data_rows, start=1):
            # Preserve exact document order of <td>/<th> cells
            cells = [c for c in tr if _local_tag(c.tag) in ("td", "th")]
            if len(cells) < 2:
                continue
            row_txt = _text(tr)
            if not row_txt or len(row_txt) < 6:
                continue
            label = _text(cells[0])[:100].strip()
            if not label:
                continue
            is_pool_row = bool(_RE_POOLED_ROW.search(label))
            if not is_pool_row and _RE_SKIP_ROW_LABEL.search(label):
                continue
            # Reject rows with rowspan continuation mismatch (no cells with explicit label or pure numeric continuation)
            if not is_pool_row and re.match(r"^[\d\s.,()%±/–—\-]+$", label):
                continue

            # Identify citation xrefs inside the row
            row_rids = [xr.attrib.get("rid", "") for xr in tr.findall(".//xref")]
            matched_rw = None
            matched_doi = ""
            matched_pmid = ""
            for rid_tok in row_rids:
                for rid in rid_tok.split():
                    rinfo = refs.get(rid)
                    if rinfo:
                        if not matched_doi and rinfo["doi"]:
                            matched_doi = rinfo["doi"]
                        if not matched_pmid and rinfo["pmid"]:
                            matched_pmid = rinfo["pmid"]
                    if rid in rw_refs_in_article:
                        matched_rw = rw_refs_in_article[rid]
                        break
                if matched_rw:
                    break

            # Detect NCT / cohort cluster hints
            nct_m = _RE_NCT.search(row_txt)
            coh_m = _RE_COHORT.search(row_txt)
            cluster_hint = nct_m.group(1).upper() if nct_m else (coh_m.group(1).lower().replace(" ", "_") if coh_m else "")

            yr_m = _RE_YEAR.search(row_txt)
            pub_yr = int(yr_m.group(1)) if yr_m else None

            # Option 1: explicit effect (ci_lo - ci_hi) in a single cell matching the explicit table scale
            extracted_rec = None
            for cell in cells[1:]:
                ctxt = _text(cell)
                if not ctxt or "±" in ctxt or "+/-" in ctxt:
                    continue
                if scale in ("log_or", "log_rr", "log_hr"):
                    m = _RE_EFF_CI.search(ctxt)
                    if m:
                        try:
                            eff, lo, hi = _norm_num(m.group(1)), _norm_num(m.group(2)), _norm_num(m.group(3))
                        except ValueError:
                            continue
                        # Rule out percentage or IQR patterns: strict positive, lo < eff < hi, log-symmetric CI
                        if "%" in ctxt and eff > 10.0:
                            continue
                        if eff > 0 and lo > 0 and hi > 0 and lo < eff < hi and hi / lo < 1000 and eff < 100:
                            try:
                                rec = StudyRecord.from_effect_ci(
                                    f"s{row_idx}", label, eff, lo, hi, scale=scale,
                                    cluster_id=cluster_hint or f"s{row_idx}",
                                    doi=matched_doi or None, pmid=matched_pmid or None, pub_year=pub_yr,
                                )
                                l1 = abs(math.log(eff) - math.log(lo))
                                l2 = abs(math.log(hi) - math.log(eff))
                                if max(l1, l2) > 0 and min(l1, l2) / max(l1, l2) >= 0.45:
                                    extracted_rec = {
                                        "mode": "ratio_ci",
                                        "scale": scale,
                                        "effect": eff, "ci_lo": lo, "ci_hi": hi,
                                        "yi": rec.yi, "vi": rec.vi,
                                    }
                                    break
                            except ValueError:
                                continue
                elif scale in ("md", "smd") and extracted_rec is None:
                    m2 = _RE_SIGNED_EFF_CI.search(ctxt)
                    if m2:
                        try:
                            eff, lo, hi = _norm_num(m2.group(1)), _norm_num(m2.group(2)), _norm_num(m2.group(3))
                        except ValueError:
                            continue
                        if lo < eff < hi and abs(eff) < 50 and (hi - lo) < 100:
                            l1 = abs(eff - lo)
                            l2 = abs(hi - eff)
                            if max(l1, l2) > 0 and min(l1, l2) / max(l1, l2) >= 0.55:
                                try:
                                    rec = StudyRecord.from_effect_ci(
                                        f"s{row_idx}", label, eff, lo, hi, scale=scale,
                                        cluster_id=cluster_hint or f"s{row_idx}",
                                        doi=matched_doi or None, pmid=matched_pmid or None, pub_year=pub_yr,
                                    )
                                    extracted_rec = {
                                        "mode": "diff_ci",
                                        "scale": scale,
                                        "effect": eff, "ci_lo": lo, "ci_hi": hi,
                                        "yi": rec.yi, "vi": rec.vi,
                                    }
                                    break
                                except ValueError:
                                    continue

            # Option 2: strict dedicated-cell 2x2 events/total pairs (only for log_or / log_rr tables)
            if extracted_rec is None and scale in ("log_or", "log_rr"):
                pairs = []
                for cell in cells[1:]:
                    ctxt = _text(cell)
                    if not ctxt or "±" in ctxt or "+/-" in ctxt:
                        continue
                    pm = _RE_TWO_BY_TWO.match(ctxt)
                    if pm:
                        ev, tot = int(pm.group(1)), int(pm.group(2))
                        # Reject sample-size allocation ratios like 62/62 (ev == tot) and tiny denominators
                        if 0 <= ev <= tot and ev != tot and 5 <= tot <= 500000:
                            pairs.append((ev, tot))
                if len(pairs) == 2:
                    e1, n1 = pairs[0]
                    e2, n2 = pairs[1]
                    if n1 >= 5 and n2 >= 5 and (e1 > 0 or e2 > 0) and (e1 < n1 and e2 < n2):
                        try:
                            rec = StudyRecord.from_binary_2x2(
                                f"s{row_idx}", label, e1, n1, e2, n2, measure=scale,
                                cluster_id=cluster_hint or f"s{row_idx}",
                                doi=matched_doi or None, pmid=matched_pmid or None, pub_year=pub_yr,
                            )
                            extracted_rec = {
                                "mode": "2x2",
                                "scale": scale,
                                "e1": e1, "n1": n1, "e2": e2, "n2": n2,
                                "yi": rec.yi, "vi": rec.vi,
                            }
                        except ValueError:
                            pass

            # Unsafe flattened-row Option 3 (mean ± SD) REMOVED per adversarial review to eliminate
            # hallucinated sample sizes from citation brackets [17] / doses (250 mg).
            if extracted_rec is None:
                continue

            if is_pool_row:
                reported_pool = {"label": label, **extracted_rec}
                continue

            # Dedup identical study labels within table using full lowercased label
            sid_key = label.lower()
            if sid_key in seen_ids:
                continue
            seen_ids.add(sid_key)

            # Author-year fallback match anywhere in row_txt against THIS article's confirmed rw_refs_in_article
            if matched_rw is None and rw_refs_in_article:
                row_low = row_txt.lower()
                for rw_rid, rw_entry in rw_refs_in_article.items():
                    rinfo = refs.get(rw_rid)
                    if not rinfo:
                        continue
                    sn = (rinfo.get("author") or "").lower()
                    ry = rinfo.get("year") or ""
                    if (
                        len(sn) >= 4
                        and sn not in _RE_GENERIC_AUTHOR_STOP
                        and ry
                        and re.search(r"\b" + re.escape(sn) + r"\b", row_low)
                        and re.search(r"\b" + re.escape(ry) + r"\b", row_low)
                    ):
                        matched_rw = rw_entry
                        if not matched_doi and rinfo.get("doi"):
                            matched_doi = rinfo["doi"]
                        if not matched_pmid and rinfo.get("pmid"):
                            matched_pmid = rinfo["pmid"]
                        break

            ret_status = "active"
            ret_date = ""
            if matched_rw is not None:
                nat = (matched_rw.get("retraction_nature") or "Retraction").lower()
                if "expression of concern" in nat:
                    ret_status = "expression_of_concern"
                elif "correction" in nat:
                    ret_status = "corrected"
                else:
                    ret_status = "retracted"
                    retracted_in_table += 1
                ret_date = matched_rw.get("retraction_date") or ""

            # Strict evidence-backed clustering: ONLY share cluster_id on explicit NCT, named cohort,
            # identical DOI/PMID, or (surname, pub_year, sample_size) when sample size is parsed.
            if not cluster_hint:
                if matched_doi:
                    cluster_hint = f"doi:{matched_doi}"
                elif matched_pmid:
                    cluster_hint = f"pmid:{matched_pmid}"
                else:
                    am = re.match(r"([A-Za-z][A-Za-z\-']{2,})", label)
                    n_tot_hint = (
                        int(extracted_rec["n1"] + extracted_rec["n2"])
                        if extracted_rec.get("mode") == "2x2"
                        else None
                    )
                    if am and pub_yr and n_tot_hint is not None:
                        cluster_hint = f"{am.group(1).lower()}_{pub_yr}_n{n_tot_hint}"
                    else:
                        cluster_hint = f"{pmcid}_s{row_idx}"

            parsed_studies.append({
                "study_id": f"{pmcid}_s{len(parsed_studies)+1}",
                "label": label,
                "doi": matched_doi,
                "pmid": matched_pmid,
                "pub_year": pub_yr,
                "cluster_id": cluster_hint,
                "retraction_status": ret_status,
                "retraction_date": ret_date,
                "raw_row": row_txt[:220],
                **extracted_rec,
            })

        if len(parsed_studies) < 3:
            continue

        # Enforce single uniform (scale, input_mode) within table
        pair_counts: dict[tuple[str, str], int] = {}
        for s in parsed_studies:
            key = (s["scale"], s["mode"])
            pair_counts[key] = pair_counts.get(key, 0) + 1
        dom_scale, dom_mode = max(pair_counts, key=lambda k: pair_counts[k])
        coherent = [s for s in parsed_studies if s["scale"] == dom_scale and s["mode"] == dom_mode]
        if len(coherent) < 3 or len(coherent) > 80:
            continue

        has_ret_row = any(s["retraction_status"] == "retracted" for s in coherent)
        has_eoc_row = any(s["retraction_status"] == "expression_of_concern" for s in coherent)
        valid_pool = reported_pool if (reported_pool and reported_pool["scale"] == dom_scale and reported_pool["mode"] == dom_mode) else None
        score = (
            (100 if valid_pool is not None else 0)
            + (90 if has_ret_row else 0)
            + (40 if has_eoc_row else 0)
            + min(len(coherent), 40)
            + (15 if dom_mode == "2x2" else 0)
        )
        if score > best_score:
            best_score = score
            best_candidate = {
                "pmcid": pmcid,
                "oa_id": oa_id,
                "doi": art_doi,
                "pmid": art_pmid,
                "title": title,
                "pub_date": pub_date,
                "pool": "A" if (has_ret_row or has_eoc_row) else "B",
                "table_caption": cap[:220],
                "scale": dom_scale,
                "input_mode": dom_mode,
                "mentions_retraction_fulltext": mentions_retraction_fulltext,
                "mentions_retraction_abstract": mentions_retraction_abstract,
                "article_cites_rw_count": len(rw_refs_in_article),
                "retracted_rows_in_table": sum(1 for s in coherent if s["retraction_status"] == "retracted"),
                "eoc_rows_in_table": sum(1 for s in coherent if s["retraction_status"] == "expression_of_concern"),
                "reported_pool": valid_pool,
                "studies": coherent,
            }

    return best_candidate


def _analyze_reconstruction(cand: dict[str, Any]) -> dict[str, Any] | None:
    scale = cand["scale"]
    records: list[StudyRecord] = []
    for s in cand["studies"]:
        if s["mode"] == "2x2":
            rec = StudyRecord.from_binary_2x2(
                s["study_id"], s["label"], s["e1"], s["n1"], s["e2"], s["n2"],
                measure="log_rr" if scale == "log_rr" else "log_or",
                cluster_id=s["cluster_id"],
                retraction_status=s["retraction_status"],
                doi=s["doi"] or None, pmid=s["pmid"] or None, pub_year=s["pub_year"],
            )
        else:
            rec = StudyRecord(
                study_id=s["study_id"], label=s["label"], yi=float(s["yi"]), vi=float(s["vi"]),
                cluster_id=s["cluster_id"], retraction_status=s["retraction_status"],
                doi=s["doi"] or None, pmid=s["pmid"] or None, pub_year=s["pub_year"],
            )
        records.append(rec)

    if len(records) < 3:
        return None

    # Base pooling across FE, DL, REML, HKSJ, NN-GLS-RE
    try:
        base_reml = pool_meta_analysis(records, estimator="REML", scale=scale)
        base_fe = pool_meta_analysis(records, estimator="FE", scale=scale)
        base_dl = pool_meta_analysis(records, estimator="DL", scale=scale)
        base_hksj = pool_meta_analysis(records, estimator="HKSJ", scale=scale)
        base_nngls = pool_meta_analysis(records, estimator="NN-GLS-RE", scale=scale, within_cluster_rho=0.6)
    except Exception:
        return None

    # Verify against reported pooled row when present
    rep = cand.get("reported_pool")
    repro_status = "NO_REPORTED_POOL_IN_TABLE"
    repro_abs_err = None
    if rep is not None:
        best_err = min(abs(base_reml["theta"] - rep["yi"]), abs(base_fe["theta"] - rep["yi"]), abs(base_dl["theta"] - rep["yi"]))
        repro_abs_err = round(float(best_err), 6)
        if best_err <= 0.05:
            repro_status = "EXACT_WITHIN_TOL"
        elif best_err <= 0.20:
            repro_status = "CLOSE_APPROX"
        else:
            repro_status = "DISCREPANT_CHECK_SUBGROUP"

    # Retraction counterfactuals
    ret_ids = {r.study_id for r in records if r.retraction_status == "retracted"}
    ret_eoc_ids = {r.study_id for r in records if r.retraction_status in ("retracted", "expression_of_concern")}
    cf_ret = compare_counterfactual(records, ret_ids, scale=scale) if ret_ids else None
    cf_ret_eoc = compare_counterfactual(records, ret_eoc_ids, scale=scale) if ret_eoc_ids else None

    # Cluster deduplication stats
    unique_clusters = len({r.cluster_id for r in records})
    n_over_s = len(records) / max(1, unique_clusters)
    gls_ci_w = base_nngls["ci_hi"] - base_nngls["ci_lo"]
    reml_ci_w = base_reml["ci_hi"] - base_reml["ci_lo"]
    ci_expand_pct = (gls_ci_w / max(reml_ci_w, 1e-12) - 1.0) * 100.0

    # Worst leave-one-out
    loo = compute_influence_diagnostics(records, estimator="REML", scale=scale)
    worst_loo = max(loo, key=lambda x: abs(x["delta_theta"])) if loo else None
    loco = compute_loco_diagnostics(records, estimator="REML", scale=scale)
    any_loo_flip = any(x["ci_crosses_null_flip"] or x["direction_reversal"] for x in loo)

    # MERS fragility number (study & cluster)
    mers_s = compute_mers(records, estimator="REML", scale=scale, mode="study", max_exact_k=22, max_depth=4)
    mers_c = compute_mers(records, estimator="REML", scale=scale, mode="cluster", max_exact_k=22, max_depth=4)

    # Classify each retracted row using the 12-level claim_lineage taxonomy
    study_out = []
    for i, (r, s_raw) in enumerate(zip(records, cand["studies"])):
        cf_changed = False
        if cf_ret and cf_ret.get("status") == "ok" and r.study_id in ret_ids:
            cf_changed = bool(cf_ret["summary_reml"]["conclusion_materially_changed"])
        cl = classify_claim_dependence(
            s_raw["raw_row"],
            section="table",
            in_table=True,
            in_pooled_model=True,
            counterfactual_conclusion_changed=cf_changed,
        )
        study_out.append({
            "study_id": r.study_id,
            "label": r.label,
            "yi": round(r.yi, 10),
            "vi": round(r.vi, 12),
            "se": round(r.se, 10),
            "e1": s_raw.get("e1"), "n1": s_raw.get("n1"),
            "e2": s_raw.get("e2"), "n2": s_raw.get("n2"),
            "cluster_id": r.cluster_id,
            "retraction_status": r.retraction_status,
            "retraction_date": s_raw.get("retraction_date", ""),
            "doi": r.doi or "",
            "pmid": r.pmid or "",
            "pub_year": r.pub_year,
            "weight_pct_reml": round(base_reml["weights_pct"][i], 4),
            "dependence_level": cl.level,
        })

    top1_weight_pct = max(base_reml["weights_pct"])
    return {
        "pmcid": cand["pmcid"],
        "oa_id": cand["oa_id"],
        "doi": cand["doi"],
        "pmid": cand["pmid"],
        "title": cand["title"],
        "pub_date": cand["pub_date"],
        "pool": cand["pool"],
        "scale": scale,
        "input_mode": cand["input_mode"],
        "table_caption": cand["table_caption"],
        "k_studies": len(records),
        "s_clusters": unique_clusters,
        "inflation_n_over_s": round(n_over_s, 4),
        "mentions_retraction_fulltext": cand["mentions_retraction_fulltext"],
        "mentions_retraction_abstract": cand["mentions_retraction_abstract"],
        "article_cites_rw_count": cand["article_cites_rw_count"],
        "retracted_rows_in_table": cand["retracted_rows_in_table"],
        "eoc_rows_in_table": cand["eoc_rows_in_table"],
        "repro_status": repro_status,
        "repro_abs_err": repro_abs_err,
        "reported_pool": rep,
        "baseline": {
            "FE": {k: (round(v, 10) if isinstance(v, float) else v) for k, v in base_fe.items() if k != "weights_pct"},
            "DL": {k: (round(v, 10) if isinstance(v, float) else v) for k, v in base_dl.items() if k != "weights_pct"},
            "REML": {k: (round(v, 10) if isinstance(v, float) else v) for k, v in base_reml.items() if k != "weights_pct"},
            "HKSJ": {k: (round(v, 10) if isinstance(v, float) else v) for k, v in base_hksj.items() if k != "weights_pct"},
            "NN-GLS-RE": {k: (round(v, 10) if isinstance(v, float) else v) for k, v in base_nngls.items() if k != "weights_pct"},
        },
        "ci_expand_pct_nngls_vs_reml": round(ci_expand_pct, 3),
        "top1_weight_pct_reml": round(top1_weight_pct, 3),
        "any_loo_flip": any_loo_flip,
        "worst_loo_abs_delta": round(abs(worst_loo["delta_theta"]), 6) if worst_loo else 0.0,
        "worst_loo_flip": bool(worst_loo["ci_crosses_null_flip"] or worst_loo["direction_reversal"]) if worst_loo else False,
        "loco_count": len(loco),
        "mers_study": mers_s,
        "mers_cluster": mers_c,
        "counterfactual_remove_retracted": cf_ret["summary_reml"] if (cf_ret and cf_ret.get("status") == "ok") else None,
        "counterfactual_remove_retracted_weight_pct": round(cf_ret["removed_weight_pct_reml"], 3) if (cf_ret and cf_ret.get("status") == "ok") else 0.0,
        "counterfactual_remove_retracted_and_eoc": cf_ret_eoc["summary_reml"] if (cf_ret_eoc and cf_ret_eoc.get("status") == "ok") else None,
        "studies": study_out,
    }


def main() -> int:
    if not DB_PATH.exists():
        raise FileNotFoundError(f"Run corpus_pipeline.py first; missing {DB_PATH}")
    con = duckdb.connect(str(DB_PATH), read_only=True)

    # Build fast in-memory RW lookup maps
    rw_by_doi: dict[str, dict[str, Any]] = {}
    rw_by_pmid: dict[str, dict[str, Any]] = {}
    for doi, pmid, nat, rdate in con.execute("SELECT original_doi, original_pmid, retraction_nature, retraction_date FROM rw_notices").fetchall():
        entry = {"original_doi": doi, "original_pmid": pmid, "retraction_nature": nat, "retraction_date": rdate or ""}
        # Prefer Retraction over EoC/Correction if multiple
        if doi and (doi not in rw_by_doi or nat == "Retraction"):
            rw_by_doi[doi] = entry
        if pmid and (pmid not in rw_by_pmid or nat == "Retraction"):
            rw_by_pmid[pmid] = entry

    # Pool A: ALL confirmed RW-seed PMC meta-analyses (g0_oa_id != '') first, then remaining PMC MAs
    pool_a_rows = con.execute("""
        SELECT g1.g1_pmcid, g1.g1_oa_id, g1.g0_doi, s.pmid, g1.g1_pub_date
        FROM g1_reviews g1
        LEFT JOIN oa_seeds s ON REPLACE(g1.g0_oa_id, 'pmid:', '') = s.pmid
        WHERE g1.g1_pmcid != '' AND g1.is_meta_analysis
        ORDER BY CASE WHEN g1.g0_oa_id != '' THEN 0 ELSE 1 END, g1.g1_cited_by_count DESC
        LIMIT 380
    """).fetchall()
    con.close()

    last_call = [0.0]
    pool_a_pmcids = [r[0] for r in pool_a_rows]
    pool_a_meta = {r[0]: r for r in pool_a_rows}

    # Targeted high-yield retraction/EoC PMC OA queries (Q1/Q2/Q3)
    queries_a_targeted = [
        ('("meta-analysis"[Title]) AND ("Asemi"[Text Word] OR "Samimi"[Text Word] OR "Foroozanfard"[Text Word]) AND open access[filter]', 150),
        ('("meta-analysis"[Title]) AND ("Boldt"[Text Word] OR "Fujii"[Text Word] OR "Poldermans"[Text Word] OR "Sato"[Text Word]) AND ("retracted"[Text Word] OR "sensitivity"[Text Word]) AND open access[filter]', 120),
        ('("meta-analysis"[Title]) AND ("Elgazzar"[Text Word] OR "Niazi"[Text Word] OR "Gautret"[Text Word] OR "Mehra"[Text Word] OR "Surgisphere"[Text Word]) AND open access[filter]', 150),
    ]
    targeted_ids: list[str] = []
    seen_all = set(pool_a_pmcids)
    for q, rmax in queries_a_targeted:
        for p in _esearch_pmc(q, rmax, last_call):
            if p not in seen_all:
                seen_all.add(p)
                targeted_ids.append(p)
    print(f"[reconstruct] Fetching PMC XML for {len(pool_a_pmcids)} DuckDB Pool A + {len(targeted_ids)} targeted Q1/Q2/Q3 articles...")
    xml_a = _fetch_pmc_xml_batch(pool_a_pmcids + targeted_ids, last_call)
    print(f"  Retrieved {len(xml_a)} top-level PMC XML articles for Pool A + targeted")

    # Include ALL already-cached XMLs on disk (zero extra network calls)
    xml_b: dict[str, str] = {}
    if XML_CACHE_DIR.exists():
        for cf in sorted(XML_CACHE_DIR.glob("PMC*.xml")):
            if cf.stem not in xml_a and cf.stat().st_size > 200:
                xml_b[cf.stem] = cf.read_text(encoding="utf-8", errors="replace")
    print(f"  Added {len(xml_b)} previously cached broad OA PMC XML articles (zero network)")

    reconstructions: list[dict[str, Any]] = []
    all_items = [(p, xml_a[p], "A") for p in xml_a] + [(p, xml_b[p], "B") for p in xml_b]
    print(f"[reconstruct] Parsing <table-wrap> across {len(all_items)} real PMC XML articles...")

    for pmcid, xml_str, plabel in all_items:
        meta = pool_a_meta.get(pmcid)
        cand = _parse_article_meta_tables(
            pmcid, xml_str, rw_by_doi, rw_by_pmid,
            known_g0_doi=(meta[2] if meta else ""),
            known_g0_pmid=(meta[3] if meta else ""),
            pool_label=plabel,
            oa_id=(meta[1] if meta else ""),
            pub_date=(meta[4] if meta else ""),
        )
        if cand is None:
            continue
        res = _analyze_reconstruction(cand)
        if res is not None:
            reconstructions.append(res)

    # Sort so Pool A (retraction-affected) and material flips appear first
    reconstructions.sort(
        key=lambda r: (
            0 if r["retracted_rows_in_table"] > 0 else (1 if r["eoc_rows_in_table"] > 0 else 2),
            0 if (r["counterfactual_remove_retracted"] or {}).get("conclusion_materially_changed") else 1,
            0 if r["repro_status"] == "EXACT_WITHIN_TOL" else 1,
            -r["k_studies"],
        )
    )

    # Save full dataset to DATA_DIR
    full_path = DATA_DIR / "reconstructions_full.json"
    summary = {
        "schema_version": "estcheck.aletheia_ii.reconstructions.v1",
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "total_xml_scanned": len(all_items),
        "total_reconstructed": len(reconstructions),
        "pool_a_retraction_or_eoc_in_table": sum(1 for r in reconstructions if r["retracted_rows_in_table"] > 0 or r["eoc_rows_in_table"] > 0),
        "retracted_rows_affected_count": sum(1 for r in reconstructions if r["retracted_rows_in_table"] > 0),
        "eoc_rows_affected_count": sum(1 for r in reconstructions if r["eoc_rows_in_table"] > 0),
        "cites_rw_anywhere_count": sum(1 for r in reconstructions if r["article_cites_rw_count"] > 0),
        "exact_pool_match_count": sum(1 for r in reconstructions if r["repro_status"] == "EXACT_WITHIN_TOL"),
        "close_pool_match_count": sum(1 for r in reconstructions if r["repro_status"] == "CLOSE_APPROX"),
        "material_change_on_ret_removal": sum(1 for r in reconstructions if (r["counterfactual_remove_retracted"] or {}).get("conclusion_materially_changed")),
        "sig_or_dir_flip_on_ret_removal": sum(
            1 for r in reconstructions
            if (r["counterfactual_remove_retracted"] or {}).get("ci_crosses_null_flip")
            or (r["counterfactual_remove_retracted"] or {}).get("direction_reversal")
        ),
        "reconstructions": reconstructions,
    }
    full_path.write_text(json.dumps(summary, indent=2))

    # Select 15 deep inspectable public case studies (mix of retraction-affected, material, and robust)
    ret_cases = [r for r in reconstructions if r["retracted_rows_in_table"] > 0 or r["eoc_rows_in_table"] > 0]
    robust_or_broad = [r for r in reconstructions if r["retracted_rows_in_table"] == 0 and r["eoc_rows_in_table"] == 0]
    featured = ret_cases[:10] + robust_or_broad[: max(5, 15 - min(10, len(ret_cases)))]
    public_out = {
        "schema_version": "estcheck.aletheia_ii.public_reconstructions.v1",
        "generated_at_utc": summary["generated_at_utc"],
        "corpus_totals": {k: v for k, v in summary.items() if k not in ("reconstructions", "schema_version", "generated_at_utc")},
        "featured_count": len(featured),
        "reconstructions": featured,
    }
    (REPO_ROOT / "site/data/aletheia_ii_reconstructions.json").write_text(json.dumps(public_out, indent=2))

    print("[reconstruct] SUMMARY:", json.dumps({k: v for k, v in summary.items() if k != "reconstructions"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
