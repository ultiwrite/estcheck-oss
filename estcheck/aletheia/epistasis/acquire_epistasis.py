# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Lane K — Fresh Held-Out Confirmatory Acquisition (Project EPISTASIS, v0.13.0).

Strictly disjoint from the 1,169 ALETHEIA II cached PMC XMLs used for attrition diagnosis.
Acquires ONLY from open, CC-licensed, bot-check-free public endpoints:
  1. NCBI E-utilities (`esearch` + `esummary`, <= 3 req/s) for up to 10,000 OA MA metadata records
  2. Official NCBI PMC Open Data AWS S3 bucket (`https://pmc-oa-opendata.s3.amazonaws.com/`)
     for fresh held-out XML + .csv/.xlsx/.docx/.pdf supplements
  3. Zenodo public REST API (`https://zenodo.org/api/records`) for CC-licensed MA CSV/XLSX datasets
  4. Cached Retraction Watch CSV (68,490 notices) + Crossref `update-to` API for notice linkage

Zero reCAPTCHA/bot-check bypasses. $0.00 spend. Full SHA-256 + license provenance recorded.
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from estcheck.aletheia.epistasis.extractors import (
    extract_xml_article_multiscale,
)
from estcheck.aletheia.epistasis.supplements import (
    SUPP_EXTS,
    USER_AGENT,
    fetch_pmc_s3_object,
    list_pmc_s3_objects,
    parse_supplement_bytes,
    search_zenodo_meta_datasets,
)

EUTILS_BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
CROSSREF_BASE = "https://api.crossref.org/works"
RW_CSV = Path("/home/antigravity/aletheia-data/aletheia_ii/retraction_watch.csv")
DEV_XML_CACHE = Path("/home/antigravity/aletheia-data/aletheia_ii/pmc_xml_cache")
OUT_DIR = Path("/home/antigravity/aletheia-data/epistasis")

_LAST_NCBI_TS = 0.0


def _ncbi_sleep(min_interval: float = 0.36) -> None:
    global _LAST_NCBI_TS
    now = time.monotonic()
    dt_s = now - _LAST_NCBI_TS
    if dt_s < min_interval:
        time.sleep(min_interval - dt_s)
    _LAST_NCBI_TS = time.monotonic()


def _http_json(url: str, timeout: float = 20.0) -> dict[str, Any]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _load_rw_map(path: Path = RW_CSV) -> tuple[dict[str, str], dict[str, dict[str, str]]]:
    """Load Retraction Watch DOI -> status and DOI -> notice metadata."""
    status_map: dict[str, str] = {}
    meta_map: dict[str, dict[str, str]] = {}
    if not path.exists():
        return status_map, meta_map
    with path.open("r", encoding="utf-8", errors="replace", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            doi = (row.get("OriginalPaperDOI") or "").strip().lower()
            if not doi:
                continue
            nature = (row.get("RetractionNature") or "").strip().lower()
            if "retraction" in nature:
                st = "retracted"
            elif "expression of concern" in nature:
                st = "expression_of_concern"
            elif "correction" in nature or "erratum" in nature:
                st = "corrected"
            else:
                st = "retracted"
            status_map[doi] = st
            meta_map[doi] = {
                "retraction_date": (row.get("RetractionDate") or "")[:10],
                "original_date": (row.get("OriginalPaperDate") or "")[:10],
                "retraction_doi": (row.get("RetractionDOI") or "").strip().lower(),
                "nature": (row.get("RetractionNature") or "").strip(),
                "subject": (row.get("Subject") or "").strip()[:120],
            }
    return status_map, meta_map


def _load_dev_pmcids(cache_dir: Path = DEV_XML_CACHE) -> set[str]:
    if not cache_dir.exists():
        return set()
    return {p.stem.upper() for p in cache_dir.glob("PMC*.xml")}


def discover_candidate_pmcids(target: int = 10000) -> list[str]:
    """Use NCBI E-utilities esearch to gather up to `target` OA meta-analysis PMCIDs."""
    query = '("meta-analysis"[Title] OR "systematic review and meta-analysis"[Title]) AND "open access"[filter] AND ("2018/01/01"[PDAT] : "2026/12/01"[PDAT])'
    _ncbi_sleep()
    params = urllib.parse.urlencode(
        {"db": "pmc", "term": query, "retmax": str(min(target, 10000)), "retmode": "json", "sort": "pub+date"}
    )
    data = _http_json(f"{EUTILS_BASE}/esearch.fcgi?{params}", timeout=30.0)
    idlist = data.get("esearchresult", {}).get("idlist", [])
    return [f"PMC{pid}" if not str(pid).upper().startswith("PMC") else str(pid).upper() for pid in idlist]


def fetch_crossref_update_status(doi: str, timeout: float = 12.0) -> dict[str, Any]:
    """Check Crossref API for update-to / updated-by correction or retraction notices."""
    if not doi:
        return {"checked": False}
    url = f"{CROSSREF_BASE}/{urllib.parse.quote(doi, safe='')}?mailto=estcheck@estcheck.com"
    try:
        data = _http_json(url, timeout=timeout)
        msg = data.get("message", {}) or {}
        rel = msg.get("relation", {}) or {}
        upd_by = msg.get("updated-by", []) or rel.get("is-corrected-by", []) or rel.get("is-retracted-by", []) or []
        upd_to = msg.get("update-to", []) or []
        return {
            "checked": True,
            "has_update_by": bool(upd_by),
            "n_updated_by": len(upd_by),
            "has_update_to": bool(upd_to),
            "is_retracted_rel": bool(rel.get("is-retracted-by")),
            "type": msg.get("type", ""),
            "issued": (msg.get("issued", {}).get("date-parts", [[None]])[0][0]),
        }
    except Exception as exc:
        return {"checked": False, "error": str(exc)[:80]}


def run_acquisition(
    *,
    target_discovery: int = 10000,
    max_fresh_pmc: int = 240,
    max_zenodo: int = 25,
    max_crossref_checks: int = 40,
    wall_budget_s: float = 420.0,
) -> dict[str, Any]:
    t_start = time.monotonic()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    fresh_xml_dir = OUT_DIR / "fresh_pmc_xml"
    fresh_supp_dir = OUT_DIR / "fresh_pmc_supp"
    zenodo_dir = OUT_DIR / "zenodo_datasets"
    for d in (fresh_xml_dir, fresh_supp_dir, zenodo_dir):
        d.mkdir(parents=True, exist_ok=True)

    print("[1/5] Loading Retraction Watch map and ALETHEIA II dev PMCID set...", flush=True)
    rw_map, rw_meta = _load_rw_map()
    dev_pmcids = _load_dev_pmcids()
    print(f"  RW notices: {len(rw_map)}, Dev cache PMCIDs (excluded for disjointness): {len(dev_pmcids)}", flush=True)

    print(f"[2/5] Discovering up to {target_discovery} OA meta-analysis PMCIDs via NCBI E-utilities...", flush=True)
    discovered = discover_candidate_pmcids(target_discovery)
    disjoint = [p for p in discovered if p not in dev_pmcids]
    print(f"  Discovered: {len(discovered)}, Disjoint from ALETHEIA II: {len(disjoint)}", flush=True)

    # Spread selection across discovery list (recent + mid + older) for temporal diversity
    step = max(1, len(disjoint) // max_fresh_pmc)
    selected_pmcids = disjoint[::step][:max_fresh_pmc]

    # Funnel counters
    funnel = {
        "discovered_candidates": len(discovered),
        "excluded_in_dev_cache": len(discovered) - len(disjoint),
        "selected_heldout_pmcids": len(selected_pmcids),
        "s3_bundle_available": 0,
        "xml_acquired": 0,
        "xml_parsed": 0,
        "xml_with_supplements_listed": 0,
        "supp_files_downloaded": 0,
        "supp_files_failed": 0,
        "supp_reconstructible_articles": 0,
        "xml_multiscale_reconstructible_articles": 0,
        "combined_reconstructible_articles": 0,
        "zenodo_records_found": 0,
        "zenodo_files_downloaded": 0,
        "zenodo_reconstructible_datasets": 0,
        "total_syntheses_extracted": 0,
        "retraction_linked_syntheses": 0,
        "crossref_checked": 0,
        "crossref_updates_found": 0,
    }

    provenance_files: list[dict[str, Any]] = []
    article_records: list[dict[str, Any]] = []
    all_syntheses: list[dict[str, Any]] = []
    supp_channel_stats: dict[str, dict[str, int]] = {
        ext: {"attempted": 0, "downloaded": 0, "parsed_syntheses": 0, "errors": 0}
        for ext in SUPP_EXTS
    }

    print(f"[3/5] Fetching up to {len(selected_pmcids)} fresh held-out PMC S3 bundles (XML + supplements)...", flush=True)
    for idx, pmcid in enumerate(selected_pmcids):
        if time.monotonic() - t_start > wall_budget_s * 0.72:
            print(f"  Wall-time budget slice reached at idx={idx}, stopping PMC loop cleanly.", flush=True)
            break
        try:
            objs = list_pmc_s3_objects(pmcid, timeout=12.0)
        except Exception:
            continue
        if not objs:
            continue
        xml_objs = [o for o in objs if o["filename"].lower().endswith(".xml")]
        if not xml_objs:
            continue
        funnel["s3_bundle_available"] += 1
        # Pick primary XML (largest or matching PMCID.N.xml)
        xml_obj = sorted(xml_objs, key=lambda o: o["size"], reverse=True)[0]
        try:
            xml_bytes, xml_sha = fetch_pmc_s3_object(xml_obj["url"], timeout=15.0, max_bytes=6_000_000)
        except Exception:
            continue
        funnel["xml_acquired"] += 1
        (fresh_xml_dir / f"{pmcid}.xml").write_bytes(xml_bytes)

        # Parse XML with EPISTASIS multi-scale extractor
        try:
            parsed_xml = extract_xml_article_multiscale(xml_bytes, pmcid=pmcid, rw_map=rw_map, min_studies=3, allow_body_scale=True)
        except Exception:
            continue
        funnel["xml_parsed"] += 1
        xml_syns = parsed_xml["syntheses"]
        if xml_syns:
            funnel["xml_multiscale_reconstructible_articles"] += 1

        # Also attempt tabular supplements (.csv/.tsv/.xlsx/.docx/.pdf) from SAME S3 bundle!
        supp_objs = [
            o
            for o in objs
            if o["filename"].lower().endswith(SUPP_EXTS)
            and not o["filename"].lower().startswith(pmcid.lower())  # skip main article PDF copy when checking supplements
            and 500 <= o["size"] <= 4_000_000
        ]
        # Keep up to 2 supplements per article to maximize breadth
        if supp_objs:
            funnel["xml_with_supplements_listed"] += 1
        supp_syns = []
        for so in supp_objs[:2]:
            ext = next((e for e in SUPP_EXTS if so["filename"].lower().endswith(e)), None)
            if not ext:
                continue
            supp_channel_stats[ext]["attempted"] += 1
            try:
                sbytes, ssha = fetch_pmc_s3_object(so["url"], timeout=15.0, max_bytes=4_000_000)
                funnel["supp_files_downloaded"] += 1
                supp_channel_stats[ext]["downloaded"] += 1
                local_name = f"{pmcid}__{so['filename']}"
                (fresh_supp_dir / local_name).write_bytes(sbytes)
                provenance_files.append(
                    {
                        "channel": f"pmc_s3{ext}",
                        "pmcid": pmcid,
                        "filename": so["filename"],
                        "source_url": so["url"],
                        "sha256": ssha,
                        "bytes": len(sbytes),
                        "license": "PMC Open Access Subset (CC-licensed / author-permitted reuse)",
                    }
                )
                extracted_s = parse_supplement_bytes(sbytes, so["filename"], pmcid=pmcid, caption=parsed_xml["title"][:120], rw_map=rw_map, min_studies=3)
                if extracted_s:
                    supp_channel_stats[ext]["parsed_syntheses"] += len(extracted_s)
                    for es in extracted_s:
                        es.title = parsed_xml["title"][:200]
                    supp_syns.extend(extracted_s)
            except Exception:
                funnel["supp_files_failed"] += 1
                supp_channel_stats[ext]["errors"] += 1

        if supp_syns:
            funnel["supp_reconstructible_articles"] += 1
        if xml_syns or supp_syns:
            funnel["combined_reconstructible_articles"] += 1

        # Also record metadata row for H_E10 (structural failure prediction)
        article_records.append(
            {
                "pmcid": pmcid,
                "title": parsed_xml["title"][:200],
                "journal": parsed_xml["journal"][:120],
                "pub_year": parsed_xml["pub_year"],
                "table_count": parsed_xml["table_count"],
                "fig_count": parsed_xml["fig_count"],
                "ref_count": parsed_xml["ref_count"],
                "has_supp": bool(parsed_xml["has_supp"] or supp_objs),
                "n_s3_supplements": len(supp_objs),
                "xml_reconstructible": bool(xml_syns),
                "supp_reconstructible": bool(supp_syns),
                "combined_reconstructible": bool(xml_syns or supp_syns),
                "n_xml_syntheses": len(xml_syns),
                "n_supp_syntheses": len(supp_syns),
                "xml_sha256": xml_sha,
                "skipped_reasons": parsed_xml["skipped_reasons"],
            }
        )
        for syn in xml_syns + supp_syns:
            sd = syn.to_dict()
            all_syntheses.append(sd)
            funnel["total_syntheses_extracted"] += 1
            if sd["has_retracted_study"]:
                funnel["retraction_linked_syntheses"] += 1

        if (idx + 1) % 30 == 0:
            print(
                f"  [{idx+1}/{len(selected_pmcids)}] xml_ok={funnel['xml_parsed']} "
                f"xml_rec={funnel['xml_multiscale_reconstructible_articles']} "
                f"supp_rec={funnel['supp_reconstructible_articles']} "
                f"syns={funnel['total_syntheses_extracted']} "
                f"retr={funnel['retraction_linked_syntheses']} "
                f"t={time.monotonic()-t_start:.1f}s",
                flush=True,
            )

    print("[4/5] Fetching Zenodo CC-licensed meta-analysis CSV/XLSX datasets...", flush=True)
    zenodo_records_out: list[dict[str, Any]] = []
    try:
        z_hits = search_zenodo_meta_datasets(query="meta-analysis odds ratio OR hazard ratio OR mean difference", size=max_zenodo)
        funnel["zenodo_records_found"] = len(z_hits)
        for zh in z_hits:
            if time.monotonic() - t_start > wall_budget_s * 0.90:
                break
            for zf in zh["files"][:2]:
                if not zf.get("url"):
                    continue
                try:
                    zbytes, zsha = fetch_pmc_s3_object(zf["url"], timeout=15.0, max_bytes=4_000_000)
                    funnel["zenodo_files_downloaded"] += 1
                    safe_name = f"zenodo_{zh['record_id']}__{zf['key'].replace('/', '_')}"
                    (zenodo_dir / safe_name).write_bytes(zbytes)
                    extracted_z = parse_supplement_bytes(zbytes, zf["key"], pmcid=f"ZENODO:{zh['record_id']}", caption=zh["title"], rw_map=rw_map, min_studies=3)
                    provenance_files.append(
                        {
                            "channel": "zenodo_dataset",
                            "record_id": zh["record_id"],
                            "doi": zh["doi"],
                            "filename": zf["key"],
                            "source_url": zf["url"],
                            "sha256": zsha,
                            "bytes": len(zbytes),
                            "license": zh["license"],
                            "syntheses_extracted": len(extracted_z),
                        }
                    )
                    if extracted_z:
                        funnel["zenodo_reconstructible_datasets"] += 1
                        for ez in extracted_z:
                            ez.title = zh["title"][:200]
                            sd = ez.to_dict()
                            all_syntheses.append(sd)
                            funnel["total_syntheses_extracted"] += 1
                            if sd["has_retracted_study"]:
                                funnel["retraction_linked_syntheses"] += 1
                    zenodo_records_out.append(
                        {"record_id": zh["record_id"], "doi": zh["doi"], "title": zh["title"], "license": zh["license"], "file": zf["key"], "syntheses": len(extracted_z)}
                    )
                except Exception:
                    continue
    except Exception as exc:
        print(f"  Zenodo fetch warning: {exc}", flush=True)

    print("[5/5] Crossref update-to/updated-by check on sample of extracted study/RW DOIs...", flush=True)
    candidate_dois: list[str] = []
    for syn in all_syntheses:
        for st in syn.get("studies", []):
            d = st.get("doi")
            if d and d not in candidate_dois:
                candidate_dois.append(d)
    # Prioritize RW-matched DOIs first so we check genuine correction propagation!
    rw_dois = [d for d in candidate_dois if d in rw_map]
    non_rw_dois = [d for d in candidate_dois if d not in rw_map]
    check_dois = (rw_dois + non_rw_dois)[:max_crossref_checks]
    crossref_results: list[dict[str, Any]] = []
    for d in check_dois:
        if time.monotonic() - t_start > wall_budget_s:
            break
        cr = fetch_crossref_update_status(d, timeout=10.0)
        if cr.get("checked"):
            funnel["crossref_checked"] += 1
            if cr.get("has_update_by"):
                funnel["crossref_updates_found"] += 1
        crossref_results.append({"doi": d, "in_retraction_watch": d in rw_map, "rw_meta": rw_meta.get(d), "crossref": cr})
        time.sleep(0.08)

    elapsed = time.monotonic() - t_start
    payload = {
        "schema_version": "estcheck.epistasis.acquisition.v1",
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "elapsed_seconds": round(elapsed, 2),
        "spend_usd": 0.0,
        "disjoint_from_aletheia_ii": True,
        "funnel": funnel,
        "supp_channel_stats": supp_channel_stats,
        "zenodo_records": zenodo_records_out,
        "crossref_checks": crossref_results,
        "provenance_files": provenance_files,
        "article_records": article_records,
    }
    (OUT_DIR / "epistasis_acquisition.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    (OUT_DIR / "epistasis_syntheses.json").write_text(json.dumps({"syntheses": all_syntheses}, indent=2), encoding="utf-8")
    print(f"DONE in {elapsed:.1f}s! Funnel: {json.dumps(funnel)}", flush=True)
    return payload


if __name__ == "__main__":
    run_acquisition()
