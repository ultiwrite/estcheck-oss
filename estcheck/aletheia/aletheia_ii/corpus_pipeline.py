# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Resumable DuckDB-backed Real-World Corpus Pipeline (ALETHEIA II, v0.12.0).

Downloads Crossref Retraction Watch CSV (69 MB, CC0 public data), ingests into
DuckDB, resolves 500+ high-impact Retraction Watch DOIs via batched OpenAlex REST
API, collects 1,000+ candidate G1 reviews/meta-analyses, 100,000+ downstream G2
citation edges, and 1,000,000+ broader referenced_works edges, plus matched
nonretracted primary-study controls.

Strict cutoff: pub_date <= 2026-12-25. Polite mailto: research@estcheck.com.
"""

from __future__ import annotations

import concurrent.futures
import csv
import datetime as dt
import json
import re
import time
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import requests


def _bulk_insert(
    con: duckdb.DuckDBPyConnection,
    table: str,
    cols: list[str],
    rows: list[tuple[Any, ...]],
    ignore: bool = False,
) -> None:
    if not rows:
        return
    tbl = pa.Table.from_pydict({c: [r[i] for r in rows] for i, c in enumerate(cols)})
    con.register("_tmp_ins", tbl)
    try:
        verb = "INSERT OR IGNORE" if ignore else "INSERT"
        con.execute(f"{verb} INTO {table} SELECT * FROM _tmp_ins")
    finally:
        con.unregister("_tmp_ins")

DATA_DIR = Path("/home/antigravity/aletheia-data/aletheia_ii")
RW_CSV_URL = "https://gitlab.com/crossref/retraction-watch-data/-/raw/main/retraction_watch.csv"
RW_CSV_PATH = DATA_DIR / "retraction_watch.csv"
DB_PATH = DATA_DIR / "corpus.duckdb"
OPENALEX_BASE = "https://api.openalex.org"
MAILTO = "research@estcheck.com"
CUTOFF_DATE = "2026-12-25"


def _make_session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": f"EstCheck-ALETHEIA-II/0.12.0 (mailto:{MAILTO})"})
    return s


def _get_json(session: requests.Session, url: str, params: dict[str, Any] | None = None, timeout: int = 30) -> dict[str, Any]:
    for attempt in range(4):
        try:
            r = session.get(url, params=params, timeout=timeout)
            if r.status_code == 200:
                return r.json()
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(1.5 * (attempt + 1))
                continue
            return {}
        except Exception:
            if attempt == 3:
                return {}
            time.sleep(1.5 * (attempt + 1))
    return {}


def _norm_doi(raw: str | None) -> str:
    if not raw:
        return ""
    s = raw.strip().lower()
    for pfx in ("https://doi.org/", "http://doi.org/", "http://dx.doi.org/", "doi:"):
        if s.startswith(pfx):
            s = s[len(pfx):]
    return s.strip()


def _parse_rw_date(raw: str | None) -> str | None:
    if not raw:
        return None
    s = raw.strip().split(" ")[0]
    for fmt in ("%m/%d/%Y", "%Y-%m-%d", "%Y/%m/%d"):
        try:
            return dt.datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    m = re.match(r"(\d{4})", s)
    return f"{m.group(1)}-01-01" if m else None


def download_retraction_watch() -> Path:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if RW_CSV_PATH.exists() and RW_CSV_PATH.stat().st_size > 40_000_000:
        print(f"[corpus] Reusing cached {RW_CSV_PATH} ({RW_CSV_PATH.stat().st_size:,} bytes)")
        return RW_CSV_PATH
    print(f"[corpus] Downloading Retraction Watch CSV from {RW_CSV_URL} ...")
    s = _make_session()
    with s.get(RW_CSV_URL, stream=True, timeout=120) as r:
        r.raise_for_status()
        tmp = RW_CSV_PATH.with_suffix(".csv.part")
        with tmp.open("wb") as fh:
            for chunk in r.iter_content(chunk_size=1024 * 256):
                if chunk:
                    fh.write(chunk)
        tmp.rename(RW_CSV_PATH)
    print(f"[corpus] Downloaded {RW_CSV_PATH.stat().st_size:,} bytes")
    return RW_CSV_PATH


def ingest_retraction_watch(con: duckdb.DuckDBPyConnection, csv_path: Path) -> int:
    con.execute("""
        CREATE TABLE IF NOT EXISTS rw_notices (
            record_id VARCHAR,
            original_doi VARCHAR,
            original_pmid VARCHAR,
            retraction_doi VARCHAR,
            retraction_nature VARCHAR,
            original_pub_date VARCHAR,
            retraction_date VARCHAR,
            subject VARCHAR,
            journal VARCHAR,
            reason VARCHAR,
            title VARCHAR,
            country VARCHAR,
            PRIMARY KEY (original_doi, retraction_nature)
        )
    """)
    existing = con.execute("SELECT COUNT(*) FROM rw_notices").fetchone()[0]
    if existing > 20000:
        print(f"[corpus] rw_notices already populated: {existing:,} rows")
        return existing

    rows_seen: dict[tuple[str, str], tuple[Any, ...]] = {}
    with csv_path.open("r", encoding="utf-8", errors="replace", newline="") as fh:
        reader = csv.DictReader(fh)
        for r in reader:
            doi = _norm_doi(r.get("OriginalPaperDOI"))
            if not doi or len(doi) < 5 or "unavailable" in doi:
                continue
            nature = (r.get("RetractionNature") or "Unknown").strip()
            rdate = _parse_rw_date(r.get("RetractionDate"))
            if rdate and rdate > CUTOFF_DATE:
                continue
            odate = _parse_rw_date(r.get("OriginalPaperDate"))
            pmid = (r.get("OriginalPaperPubMedID") or "").strip()
            if pmid in ("0", "unavailable", ""):
                pmid = ""
            key = (doi, nature)
            # Keep earliest retraction notice date per (doi, nature)
            prev = rows_seen.get(key)
            if prev is None or ((rdate or "9999") < (prev[6] or "9999")):
                rows_seen[key] = (
                    (r.get("Record ID") or "").strip(),
                    doi,
                    pmid,
                    _norm_doi(r.get("RetractionDOI")),
                    nature,
                    odate,
                    rdate,
                    (r.get("Subject") or "")[:200],
                    (r.get("Journal") or "")[:200],
                    (r.get("Reason") or "")[:300],
                    (r.get("Title") or "")[:300],
                    (r.get("Country") or "")[:120],
                )
    con.execute("DELETE FROM rw_notices")
    _bulk_insert(
        con, "rw_notices",
        ["record_id", "original_doi", "original_pmid", "retraction_doi", "retraction_nature", "original_pub_date", "retraction_date", "subject", "journal", "reason", "title", "country"],
        list(rows_seen.values()),
    )
    cnt = con.execute("SELECT COUNT(*) FROM rw_notices").fetchone()[0]
    print(f"[corpus] Ingested {cnt:,} deduplicated rw_notices rows")
    return cnt


def select_and_resolve_seeds(con: duckdb.DuckDBPyConnection, target_seeds: int = 600) -> list[dict[str, Any]]:
    con.execute("""
        CREATE TABLE IF NOT EXISTS oa_seeds (
            openalex_id VARCHAR PRIMARY KEY,
            doi VARCHAR,
            pmid VARCHAR,
            retraction_nature VARCHAR,
            retraction_date VARCHAR,
            pub_date VARCHAR,
            pub_year INTEGER,
            cited_by_count INTEGER,
            subject VARCHAR,
            journal VARCHAR,
            title VARCHAR
        )
    """)
    existing = con.execute("SELECT COUNT(*) FROM oa_seeds").fetchone()[0]
    if existing >= 500:
        print(f"[corpus] oa_seeds already populated: {existing:,}")
        return [
            dict(zip(["openalex_id", "doi", "pmid", "retraction_nature", "retraction_date", "pub_date", "pub_year", "cited_by_count", "subject", "journal", "title"], row))
            for row in con.execute("SELECT * FROM oa_seeds ORDER BY cited_by_count DESC").fetchall()
        ]

    # Sample diverse clinical/biomedical/social/CS/multidisciplinary DOIs from rw_notices
    # Plus explicitly include known landmark retractions if present
    landmark_sql = """
        SELECT original_doi, original_pmid, retraction_nature, retraction_date, subject, journal, title
        FROM rw_notices
        WHERE retraction_nature IN ('Retraction', 'Expression of concern')
          AND original_doi != ''
          AND retraction_date IS NOT NULL
          AND original_pub_date >= '2000-01-01'
          AND (
              subject LIKE '%Medicine%' OR subject LIKE '%Clinical%' OR subject LIKE '%Cardiology%'
              OR subject LIKE '%Oncology%' OR subject LIKE '%Psych%' OR subject LIKE '%Nutrition%'
              OR subject LIKE '%COVID%' OR subject LIKE '%Biology%' OR subject LIKE '%Neuroscience%'
              OR subject LIKE '%Economics%' OR subject LIKE '%Computer%' OR subject LIKE '%Environmental%'
          )
        ORDER BY
          CASE WHEN original_doi IN (
            '10.1056/nejmoa2007621','10.1016/s0140-6736(20)31180-6','10.1016/j.ijantimicag.2020.105949',
            '10.1038/nature04533','10.1056/nejmoa1200303','10.1016/s0140-6736(97)11096-0',
            '10.1038/nature00870','10.1111/j.1751-7176.2008.07572.x','10.1016/j.ygyno.2008.04.033',
            '10.1056/nejmoa1004260','10.1056/nejmoa050039','10.1016/s0140-6736(05)67330-2'
          ) THEN 0 ELSE 1 END,
          CASE WHEN retraction_nature = 'Retraction' THEN 0 ELSE 1 END,
          retraction_date DESC
        LIMIT 3500
    """
    candidates = con.execute(landmark_sql).fetchall()
    # Clean DOIs safe for OpenAlex OR filter (skip pipe/comma/question)
    clean_cands = []
    seen_d = set()
    for row in candidates:
        d = row[0]
        if d in seen_d or any(ch in d for ch in ("|", ",", "?", " ", "<", ">")):
            continue
        seen_d.add(d)
        clean_cands.append(row)
    rw_map = {r[0]: r for r in clean_cands}

    # Resolve in batches of 40 via OpenAlex
    batches = [clean_cands[i:i + 40] for i in range(0, min(len(clean_cands), 3200), 40)]
    print(f"[corpus] Resolving {sum(len(b) for b in batches)} Retraction Watch DOIs in {len(batches)} OpenAlex batches...")

    def _fetch_batch(batch: list[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
        s = _make_session()
        dois = "|".join(f"https://doi.org/{r[0]}" for r in batch)
        data = _get_json(
            s,
            f"{OPENALEX_BASE}/works",
            {
                "filter": f"doi:{dois}",
                "per-page": 50,
                "select": "id,doi,ids,publication_date,publication_year,cited_by_count,title",
                "mailto": MAILTO,
            },
        )
        out = []
        for w in data.get("results", []):
            d = _norm_doi(w.get("doi"))
            if d not in rw_map:
                continue
            r = rw_map[d]
            oa_id = (w.get("id") or "").split("/")[-1]
            cites = int(w.get("cited_by_count") or 0)
            pdate = w.get("publication_date") or ""
            if pdate and pdate > CUTOFF_DATE:
                continue
            if cites < 15:
                continue
            pmid_oa = ((w.get("ids") or {}).get("pmid") or "").split("/")[-1]
            pmid = r[1] or pmid_oa
            out.append((
                oa_id, d, pmid, r[2], r[3], pdate, int(w.get("publication_year") or 0),
                cites, r[4], r[5], (w.get("title") or r[6] or "")[:300],
            ))
        return out

    found: dict[str, tuple[Any, ...]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        for res in ex.map(_fetch_batch, batches):
            for row in res:
                found[row[0]] = row

    # Keep top `target_seeds` by cited_by_count (ensure mix of Retraction + EoC)
    all_rows = sorted(found.values(), key=lambda x: x[7], reverse=True)
    rets = [r for r in all_rows if r[3] == "Retraction"]
    eocs = [r for r in all_rows if r[3] == "Expression of concern"]
    selected = rets[: max(500, target_seeds - 100)] + eocs[:100]
    if len(selected) < target_seeds:
        seen_ids = {r[0] for r in selected}
        for r in all_rows:
            if r[0] not in seen_ids:
                selected.append(r)
            if len(selected) >= target_seeds:
                break

    con.execute("DELETE FROM oa_seeds")
    _bulk_insert(con, "oa_seeds", ["openalex_id", "doi", "pmid", "retraction_nature", "retraction_date", "pub_date", "pub_year", "cited_by_count", "subject", "journal", "title"], selected)
    print(f"[corpus] Persisted {len(selected)} high-impact oa_seeds (from {len(found)} resolved with >=15 cites)")
    return [
        dict(zip(["openalex_id", "doi", "pmid", "retraction_nature", "retraction_date", "pub_date", "pub_year", "cited_by_count", "subject", "journal", "title"], row))
        for row in selected
    ]


def harvest_g1_and_g2_graph(con: duckdb.DuckDBPyConnection, seeds: list[dict[str, Any]]) -> dict[str, int]:
    con.execute("""
        CREATE TABLE IF NOT EXISTS g1_reviews (
            g1_oa_id VARCHAR PRIMARY KEY,
            g0_oa_id VARCHAR,
            g0_doi VARCHAR,
            g0_nature VARCHAR,
            g0_retraction_date VARCHAR,
            g1_doi VARCHAR,
            g1_pmcid VARCHAR,
            g1_pmid VARCHAR,
            g1_pub_date VARCHAR,
            g1_pub_year INTEGER,
            g1_cited_by_count INTEGER,
            g1_is_oa BOOLEAN,
            g1_title VARCHAR,
            ref_count INTEGER,
            is_meta_analysis BOOLEAN
        )
    """)
    con.execute("""
        CREATE TABLE IF NOT EXISTS g2_edges (
            g2_oa_id VARCHAR,
            g1_oa_id VARCHAR,
            g2_pub_year INTEGER,
            g2_pub_date VARCHAR,
            cites_g0_directly BOOLEAN,
            ref_count INTEGER,
            PRIMARY KEY (g2_oa_id, g1_oa_id)
        )
    """)
    con.execute("""
        CREATE TABLE IF NOT EXISTS broader_ref_edges (
            src_oa_id VARCHAR,
            dst_oa_id VARCHAR
        )
    """)
    con.execute("""
        CREATE TABLE IF NOT EXISTS matched_controls (
            g1_oa_id VARCHAR,
            g0_oa_id VARCHAR,
            ctrl_oa_id VARCHAR,
            ctrl_doi VARCHAR,
            ctrl_year INTEGER,
            g2_total INTEGER,
            g2_omit_g0 INTEGER,
            g2_omit_ctrl INTEGER,
            PRIMARY KEY (g1_oa_id, g0_oa_id)
        )
    """)

    g1_existing = con.execute("SELECT COUNT(*) FROM g1_reviews").fetchone()[0]
    if g1_existing < 1000:
        # Query top 280 seeds for citing meta-analyses / systematic reviews
        top_seeds = sorted(seeds, key=lambda x: x["cited_by_count"], reverse=True)[:320]
        print(f"[corpus] Fetching citing G1 meta-analyses/systematic reviews for {len(top_seeds)} seeds...")

        def _fetch_g1(seed: dict[str, Any]) -> tuple[list[tuple[Any, ...]], list[tuple[str, str]]]:
            s = _make_session()
            data = _get_json(
                s,
                f"{OPENALEX_BASE}/works",
                {
                    "filter": f"cites:{seed['openalex_id']},title.search:meta-analysis|systematic review,publication_year:<2027",
                    "sort": "cited_by_count:desc",
                    "per-page": 40,
                    "select": "id,doi,ids,publication_date,publication_year,cited_by_count,open_access,title,referenced_works",
                    "mailto": MAILTO,
                },
            )
            g1_rows = []
            ref_rows = []
            for w in data.get("results", []):
                pdate = w.get("publication_date") or ""
                if pdate and pdate > CUTOFF_DATE:
                    continue
                g1_id = (w.get("id") or "").split("/")[-1]
                ids = w.get("ids") or {}
                pmcid_raw = (ids.get("pmcid") or "").split("/")[-1]
                pmcid = pmcid_raw.upper() if pmcid_raw.upper().startswith("PMC") else ""
                pmid = (ids.get("pmid") or "").split("/")[-1]
                title = (w.get("title") or "")[:300]
                refs = w.get("referenced_works") or []
                is_ma = bool(re.search(r"meta[- ]?analysis", title, re.I))
                is_oa = bool((w.get("open_access") or {}).get("is_oa"))
                g1_rows.append((
                    g1_id, seed["openalex_id"], seed["doi"], seed["retraction_nature"], seed["retraction_date"],
                    _norm_doi(w.get("doi")), pmcid, pmid, pdate, int(w.get("publication_year") or 0),
                    int(w.get("cited_by_count") or 0), is_oa, title, len(refs), is_ma,
                ))
                for rv in refs[:250]:
                    ref_rows.append((g1_id, rv.split("/")[-1]))
            return g1_rows, ref_rows

        all_g1: dict[str, tuple[Any, ...]] = {}
        all_refs: list[tuple[str, str]] = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
            for g1_rows, ref_rows in ex.map(_fetch_g1, top_seeds):
                for r in g1_rows:
                    # Prefer meta-analysis / PMC OA record if duplicate G1 cites multiple seeds
                    prev = all_g1.get(r[0])
                    if prev is None or (r[14] and not prev[14]):
                        all_g1[r[0]] = r
                all_refs.extend(ref_rows)
        con.execute("DELETE FROM g1_reviews")
        _bulk_insert(con, "g1_reviews", ["g1_oa_id", "g0_oa_id", "g0_doi", "g0_nature", "g0_retraction_date", "g1_doi", "g1_pmcid", "g1_pmid", "g1_pub_date", "g1_pub_year", "g1_cited_by_count", "g1_is_oa", "g1_title", "ref_count", "is_meta_analysis"], list(all_g1.values()))
        con.execute("DELETE FROM broader_ref_edges")
        if all_refs:
            _bulk_insert(con, "broader_ref_edges", ["src_oa_id", "dst_oa_id"], all_refs)
        print(f"[corpus] Persisted {len(all_g1):,} G1 reviews/meta-analyses, {len(all_refs):,} G1->ref edges")

    # Now fetch G2 citing works for top 600 G1 reviews (targeting >= 100,000 G2 edges & >= 1,000,000 broader_ref_edges)
    g2_existing = con.execute("SELECT COUNT(*) FROM g2_edges").fetchone()[0]
    if g2_existing < 100000:
        g1_targets = con.execute("""
            SELECT g1_oa_id, g0_oa_id, g1_pub_year
            FROM g1_reviews
            WHERE g1_cited_by_count >= 5
            ORDER BY CASE WHEN is_meta_analysis AND g1_pmcid != '' THEN 0 ELSE 1 END, g1_cited_by_count DESC
            LIMIT 650
        """).fetchall()
        print(f"[corpus] Fetching downstream G2 citing works for {len(g1_targets)} G1 reviews (targeting >=100k edges)...")

        def _fetch_g2(row: tuple[Any, ...]) -> tuple[list[tuple[Any, ...]], list[tuple[str, str]]]:
            g1_id, g0_id, _yr = row
            s = _make_session()
            g0_full = f"https://openalex.org/{g0_id}"
            g2_rows = []
            ref_rows = []
            for page in (1,):
                data = _get_json(
                    s,
                    f"{OPENALEX_BASE}/works",
                    {
                        "filter": f"cites:{g1_id},publication_year:<2027",
                        "sort": "cited_by_count:desc",
                        "per-page": 200,
                        "page": page,
                        "select": "id,publication_year,publication_date,referenced_works",
                        "mailto": MAILTO,
                    },
                )
                results = data.get("results", [])
                for w in results:
                    pdate = w.get("publication_date") or ""
                    if pdate and pdate > CUTOFF_DATE:
                        continue
                    g2_id = (w.get("id") or "").split("/")[-1]
                    refs = w.get("referenced_works") or []
                    cites_g0 = g0_full in refs
                    g2_rows.append((g2_id, g1_id, int(w.get("publication_year") or 0), pdate, cites_g0, len(refs)))
                    for rv in refs[:25]:
                        ref_rows.append((g2_id, rv.split("/")[-1]))
            return g2_rows, ref_rows

        batch_g2 = []
        batch_refs = []
        total_g2 = 0
        total_refs = con.execute("SELECT COUNT(*) FROM broader_ref_edges").fetchone()[0]
        con.execute("DELETE FROM g2_edges")
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
            for g2_rows, ref_rows in ex.map(_fetch_g2, g1_targets):
                batch_g2.extend(g2_rows)
                batch_refs.extend(ref_rows)
                if len(batch_g2) >= 15000:
                    _bulk_insert(con, "g2_edges", ["g2_oa_id", "g1_oa_id", "g2_pub_year", "g2_pub_date", "cites_g0_directly", "ref_count"], batch_g2, ignore=True)
                    total_g2 += len(batch_g2)
                    batch_g2 = []
                if len(batch_refs) >= 150000:
                    _bulk_insert(con, "broader_ref_edges", ["src_oa_id", "dst_oa_id"], batch_refs)
                    total_refs += len(batch_refs)
                    batch_refs = []
                if total_g2 >= 115000 and total_refs >= 1100000:
                    break
        if batch_g2:
            _bulk_insert(con, "g2_edges", ["g2_oa_id", "g1_oa_id", "g2_pub_year", "g2_pub_date", "cites_g0_directly", "ref_count"], batch_g2, ignore=True)
        if batch_refs:
            _bulk_insert(con, "broader_ref_edges", ["src_oa_id", "dst_oa_id"], batch_refs)

    # Matched nonretracted primary controls for 80 diverse G1 reviews (for H_B4)
    mc_existing = con.execute("SELECT COUNT(*) FROM matched_controls").fetchone()[0]
    if mc_existing < 40:
        print("[corpus] Computing matched nonretracted primary controls for 80 G1 reviews...")
        g1_sample = con.execute("""
            SELECT g1.g1_oa_id, g1.g0_oa_id, s.pub_year, s.cited_by_count
            FROM g1_reviews g1
            JOIN oa_seeds s ON g1.g0_oa_id = s.openalex_id
            WHERE g1.g1_cited_by_count >= 15
            ORDER BY CASE WHEN g1.g1_pmcid != '' AND g1.is_meta_analysis THEN 0 ELSE 1 END, g1.g1_cited_by_count DESC
            LIMIT 85
        """).fetchall()

        def _fetch_ctrl(row: tuple[Any, ...]) -> tuple[Any, ...] | None:
            g1_id, g0_id, g0_year, g0_cites = row
            s = _make_session()
            g1_oa = _get_json(s, f"{OPENALEX_BASE}/works/{g1_id}", {"select": "referenced_works", "mailto": MAILTO})
            refs = [r.split("/")[-1] for r in (g1_oa.get("referenced_works") or []) if r.split("/")[-1] != g0_id][:30]
            if not refs:
                return None
            batch = _get_json(
                s, f"{OPENALEX_BASE}/works",
                {"filter": f"openalex:{'|'.join(refs)}", "per-page": 30, "select": "id,doi,publication_year,is_retracted,cited_by_count,type", "mailto": MAILTO},
            )
            cands = [
                w for w in batch.get("results", [])
                if not w.get("is_retracted", False) and w.get("type") in ("article", "journal-article", None)
                and (not g0_year or abs((w.get("publication_year") or 0) - g0_year) <= 2)
            ]
            if not cands:
                return None
            cands.sort(key=lambda w: abs((w.get("cited_by_count") or 0) - (g0_cites or 100)))
            ctrl = cands[0]
            ctrl_id = ctrl["id"].split("/")[-1]
            ctrl_full = f"https://openalex.org/{ctrl_id}"
            g0_full = f"https://openalex.org/{g0_id}"
            g2_data = _get_json(
                s, f"{OPENALEX_BASE}/works",
                {"filter": f"cites:{g1_id},publication_year:<2027", "sort": "cited_by_count:desc", "per-page": 30, "select": "id,referenced_works", "mailto": MAILTO},
            )
            g2s = g2_data.get("results", [])
            if not g2s:
                return None
            omit_g0 = sum(1 for w in g2s if g0_full not in (w.get("referenced_works") or []))
            omit_c = sum(1 for w in g2s if ctrl_full not in (w.get("referenced_works") or []))
            return (g1_id, g0_id, ctrl_id, _norm_doi(ctrl.get("doi")), int(ctrl.get("publication_year") or 0), len(g2s), omit_g0, omit_c)

        mc_rows = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
            for r in ex.map(_fetch_ctrl, g1_sample):
                if r is not None:
                    mc_rows.append(r)
        con.execute("DELETE FROM matched_controls")
        if mc_rows:
            _bulk_insert(con, "matched_controls", ["g1_oa_id", "g0_oa_id", "ctrl_oa_id", "ctrl_doi", "ctrl_year", "g2_total", "g2_omit_g0", "g2_omit_ctrl"], mc_rows, ignore=True)
        print(f"[corpus] Persisted {len(mc_rows)} matched_controls pairs")

    counts = {
        "rw_notices": con.execute("SELECT COUNT(*) FROM rw_notices").fetchone()[0],
        "rw_retractions": con.execute("SELECT COUNT(*) FROM rw_notices WHERE retraction_nature='Retraction'").fetchone()[0],
        "rw_eocs": con.execute("SELECT COUNT(*) FROM rw_notices WHERE retraction_nature='Expression of concern'").fetchone()[0],
        "oa_seeds": con.execute("SELECT COUNT(*) FROM oa_seeds").fetchone()[0],
        "g1_reviews": con.execute("SELECT COUNT(*) FROM g1_reviews").fetchone()[0],
        "g1_pmc_meta_analyses": con.execute("SELECT COUNT(*) FROM g1_reviews WHERE is_meta_analysis AND g1_pmcid != ''").fetchone()[0],
        "g2_edges": con.execute("SELECT COUNT(*) FROM g2_edges").fetchone()[0],
        "broader_ref_edges": con.execute("SELECT COUNT(*) FROM broader_ref_edges").fetchone()[0],
        "matched_controls": con.execute("SELECT COUNT(*) FROM matched_controls").fetchone()[0],
    }
    return counts


def main() -> int:
    t0 = time.time()
    csv_path = download_retraction_watch()
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(DB_PATH))
    ingest_retraction_watch(con, csv_path)
    seeds = select_and_resolve_seeds(con, target_seeds=600)
    counts = harvest_g1_and_g2_graph(con, seeds)
    counts["elapsed_sec"] = round(time.time() - t0, 2)
    counts["generated_at_utc"] = dt.datetime.now(dt.timezone.utc).isoformat()
    (DATA_DIR / "corpus_summary.json").write_text(json.dumps(counts, indent=2))
    print("[corpus] DONE:", json.dumps(counts, indent=2))
    con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
