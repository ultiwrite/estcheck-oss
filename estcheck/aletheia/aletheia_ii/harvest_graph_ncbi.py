# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Fast Zero-Key NCBI E-utilities + Local Snapshot Graph Harvester (ALETHEIA II, v0.12.0).

Bypasses OpenAlex shared-IP daily budget limits using:
  1. Cached `rw_notices` (68,490 deduplicated Retraction Watch records) and
     `oa_seeds` (600 high-impact Retraction Watch seeds) already in corpus.duckdb.
  2. Batched NCBI E-utilities `elink.fcgi` (`pubmed_pubmed_citedin` & `pubmed_pubmed_refs`),
     `esummary.fcgi`, and `esearch.fcgi` (polite <= 3 req/s, zero API key needed).
  3. Exact G2 omission comparison vs matched nonretracted primary controls from the
     EXACT same G1 review (complete `pubmed_pubmed_citedin` set intersection!).
  4. Broader relationship graph count from harvested citations + `pubmed_pubmed_refs`
     + EstCheck's local OpenAlex S3 cache (`/home/antigravity/aletheia-data/aletheia.duckdb`
     when present; optional).
"""

from __future__ import annotations

import datetime as dt
import json
import re
import time
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import requests

DATA_DIR = Path("/home/antigravity/aletheia-data/aletheia_ii")
DB_PATH = DATA_DIR / "corpus.duckdb"
ALETHEIA_S3_DB = Path("/home/antigravity/aletheia-data/aletheia.duckdb")
EUTILS_BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
MAILTO = "research@estcheck.com"
CUTOFF_DATE = "2026-12-25"

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": f"EstCheck-ALETHEIA-II/0.12.0 (mailto:{MAILTO})"})
_LAST_CALL = [0.0]


def _rate_sleep(min_interval: float = 0.36) -> None:
    dt_s = time.time() - _LAST_CALL[0]
    if dt_s < min_interval:
        time.sleep(min_interval - dt_s)
    _LAST_CALL[0] = time.time()


def _bulk_insert(con: duckdb.DuckDBPyConnection, table: str, cols: list[str], rows: list[tuple[Any, ...]], ignore: bool = False) -> None:
    if not rows:
        return
    tbl = pa.Table.from_pydict({c: [r[i] for r in rows] for i, c in enumerate(cols)})
    con.register("_tmp_ins", tbl)
    try:
        verb = "INSERT OR IGNORE" if ignore else "INSERT"
        con.execute(f"{verb} INTO {table} SELECT * FROM _tmp_ins")
    finally:
        con.unregister("_tmp_ins")


def _elink_batch(pmids: list[str], linkname: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for i in range(0, len(pmids), 25):
        chunk = [p for p in pmids[i:i + 25] if p and p.isdigit()]
        if not chunk:
            continue
        _rate_sleep()
        for attempt in range(3):
            try:
                r = SESSION.post(
                    f"{EUTILS_BASE}/elink.fcgi",
                    data={
                        "dbfrom": "pubmed",
                        "db": "pubmed",
                        "linkname": linkname,
                        "id": chunk,
                        "retmode": "json",
                        "email": MAILTO,
                        "tool": "estcheck",
                    },
                    timeout=30,
                )
                if r.status_code == 200:
                    for ls in r.json().get("linksets", []):
                        src = str((ls.get("ids") or [""])[0])
                        links: list[str] = []
                        for db in ls.get("linksetdbs", []):
                            if db.get("linkname") == linkname:
                                links.extend(str(x) for x in db.get("links", []))
                        if src:
                            out[src] = links
                    break
                time.sleep(1.0 * (attempt + 1))
            except Exception:
                time.sleep(1.0 * (attempt + 1))
    return out


def _esummary_batch(pmids: list[str]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for i in range(0, len(pmids), 180):
        chunk = [p for p in pmids[i:i + 180] if p and p.isdigit()]
        if not chunk:
            continue
        _rate_sleep()
        for attempt in range(3):
            try:
                r = SESSION.post(
                    f"{EUTILS_BASE}/esummary.fcgi",
                    data={"db": "pubmed", "id": ",".join(chunk), "retmode": "json", "email": MAILTO, "tool": "estcheck"},
                    timeout=30,
                )
                if r.status_code == 200:
                    res = r.json().get("result", {})
                    for uid in res.get("uids", []):
                        rec = res.get(uid)
                        if isinstance(rec, dict):
                            out[str(uid)] = rec
                    break
                time.sleep(1.0 * (attempt + 1))
            except Exception:
                time.sleep(1.0 * (attempt + 1))
    return out


def _parse_pubmed_date(raw: str | None) -> tuple[str, int]:
    if not raw:
        return ("", 0)
    s = raw.strip()
    m = re.match(r"(\d{4})(?:\s+([A-Za-z]{3}))?(?:\s+(\d{1,2}))?", s)
    if not m:
        return ("", 0)
    yr = int(m.group(1))
    months = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}
    mo = months.get((m.group(2) or "jan").lower()[:3], 1)
    dy = int(m.group(3) or 1)
    return (f"{yr:04d}-{mo:02d}-{dy:02d}", yr)


def _extract_article_ids(rec: dict[str, Any]) -> tuple[str, str]:
    doi = ""
    pmcid = ""
    for aid in rec.get("articleids") or []:
        t = (aid.get("idtype") or "").lower()
        v = (aid.get("value") or "").strip()
        if t == "doi" and not doi:
            doi = v.lower()
        elif t == "pmc" and not pmcid:
            pmcid = v.upper() if v.upper().startswith("PMC") else f"PMC{v}"
    return doi, pmcid


def main() -> int:
    t0 = time.time()
    con = duckdb.connect(str(DB_PATH))
    # Ensure target tables exist cleanly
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
    con.execute("CREATE TABLE IF NOT EXISTS broader_ref_edges (src_oa_id VARCHAR, dst_oa_id VARCHAR)")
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

    # Load RW PMID set to guarantee matched controls are nonretracted
    rw_pmids = {r[0] for r in con.execute("SELECT original_pmid FROM rw_notices WHERE original_pmid != ''").fetchall()}
    seeds = con.execute("""
        SELECT openalex_id, doi, pmid, retraction_nature, retraction_date, pub_year, cited_by_count
        FROM oa_seeds
        WHERE pmid != '' AND pmid NOT LIKE '%http%'
        ORDER BY cited_by_count DESC
        LIMIT 140
    """).fetchall()
    print(f"[ncbi_harvest] Loaded {len(seeds)} high-impact RW seeds with PMIDs")

    seed_by_pmid = {r[2]: r for r in seeds}
    seed_pmids = [r[2] for r in seeds]

    # Step 1: Fetch citing PMIDs for all 140 seeds via batched NCBI elink
    print("[ncbi_harvest] Step 1: elink pubmed_pubmed_citedin for 140 RW seeds...")
    g0_citedby = _elink_batch(seed_pmids, "pubmed_pubmed_citedin")
    total_g0_cites = sum(len(v) for v in g0_citedby.values())
    print(f"  Got {total_g0_cites:,} citing PMIDs across {len(g0_citedby)} seeds")

    # Collect unique citing PMIDs (cap per seed at 120 most recent/relevant -> ~10k candidates)
    cand_to_g0: dict[str, str] = {}
    broader_rows: list[tuple[str, str]] = []
    for g0_pmid, citing_list in g0_citedby.items():
        for cp in citing_list:
            broader_rows.append((f"pmid:{cp}", f"pmid:{g0_pmid}"))
        for cp in citing_list[:120]:
            cand_to_g0.setdefault(cp, g0_pmid)

    # Step 2: esummary candidate citing papers to identify G1 systematic reviews & meta-analyses
    # Cap esummary to 6,000 candidates (~34 fast POST calls ~15 seconds!)
    cand_pmids = list(cand_to_g0.keys())[:6000]
    print(f"[ncbi_harvest] Step 2: esummary metadata for {len(cand_pmids):,} citing PMIDs to extract G1 reviews/meta-analyses...")
    summaries = _esummary_batch(cand_pmids)

    g1_rows: list[tuple[Any, ...]] = []
    g1_seen: set[str] = set()
    for pmid, rec in summaries.items():
        title = (rec.get("title") or "").strip()
        is_ma = bool(re.search(r"meta[- ]?analysis", title, re.I))
        is_sr = bool(re.search(r"systematic review|umbrella review|network meta|meta[- ]?analysis", title, re.I))
        pubtypes = " ".join(rec.get("pubtype") or []).lower()
        if not (is_sr or "meta-analysis" in pubtypes or "systematic review" in pubtypes):
            continue
        pdate, pyear = _parse_pubmed_date(rec.get("epubdate") or rec.get("sortpubdate") or rec.get("pubdate"))
        if pdate and pdate > CUTOFF_DATE:
            continue
        doi, pmcid = _extract_article_ids(rec)
        g0_pmid = cand_to_g0[pmid]
        srow = seed_by_pmid[g0_pmid]
        g1_key = f"pmid:{pmid}"
        if g1_key in g1_seen:
            continue
        g1_seen.add(g1_key)
        g1_rows.append((
            g1_key, f"pmid:{g0_pmid}", srow[1], srow[3], srow[4],
            doi, pmcid, pmid, pdate, pyear,
            int(rec.get("pmcrefcount") or 0), bool(pmcid), title[:300],
            0, is_ma or ("meta-analysis" in pubtypes),
        ))

    con.execute("DELETE FROM g1_reviews")
    _bulk_insert(
        con, "g1_reviews",
        ["g1_oa_id", "g0_oa_id", "g0_doi", "g0_nature", "g0_retraction_date", "g1_doi", "g1_pmcid", "g1_pmid", "g1_pub_date", "g1_pub_year", "g1_cited_by_count", "g1_is_oa", "g1_title", "ref_count", "is_meta_analysis"],
        g1_rows,
    )
    print(f"  Persisted {len(g1_rows):,} real G1 reviews/meta-analyses ({sum(1 for r in g1_rows if r[14] and r[6])} PMC meta-analyses!)")

    # Step 3: Fetch downstream G2 citation edges for ALL G1 reviews (via batched NCBI elink!)
    print(f"[ncbi_harvest] Step 3: elink pubmed_pubmed_citedin for {len(g1_rows):,} G1 reviews (targeting >=100k G2 edges)...")
    g1_pmids = [r[7] for r in g1_rows]
    g1_to_g0_pmid = {r[7]: r[1].replace("pmid:", "") for r in g1_rows}
    g1_citedby = _elink_batch(g1_pmids, "pubmed_pubmed_citedin")

    # Quick pub-year lookup for G2? Use exact pub_year from G1->G2 if available or esummary sample
    g0_citing_sets = {p: set(v) for p, v in g0_citedby.items()}
    g2_rows: list[tuple[Any, ...]] = []
    # Update g1_cited_by_count accurately with true pubmed_pubmed_citedin counts
    g1_true_cites: dict[str, int] = {}
    for g1_pmid, g2_list in g1_citedby.items():
        g1_true_cites[g1_pmid] = len(g2_list)
        g0_pmid = g1_to_g0_pmid[g1_pmid]
        g0_set = g0_citing_sets.get(g0_pmid, set())
        for g2_p in g2_list:
            cites_g0 = g2_p in g0_set
            g2_rows.append((f"pmid:{g2_p}", f"pmid:{g1_pmid}", 0, "", cites_g0, 0))
            broader_rows.append((f"pmid:{g2_p}", f"pmid:{g1_pmid}"))

    # Enrich G2 pub dates on a 1,800-node sample so temporal_observatory has dated G2 cumulative edges
    g2_sample = list({r[0].replace("pmid:", "") for r in g2_rows})[:1800]
    g2_meta = _esummary_batch(g2_sample)
    g2_date_map: dict[str, tuple[str, int]] = {}
    for p, rec in g2_meta.items():
        g2_date_map[p] = _parse_pubmed_date(rec.get("epubdate") or rec.get("sortpubdate") or rec.get("pubdate"))

    g2_final: list[tuple[Any, ...]] = []
    for g2_id, g1_id, _, _, cites_g0, rc in g2_rows:
        p = g2_id.replace("pmid:", "")
        pd_s, py_i = g2_date_map.get(p, ("", 0))
        if pd_s and pd_s > CUTOFF_DATE:
            continue
        g2_final.append((g2_id, g1_id, py_i, pd_s, cites_g0, rc))

    con.execute("DELETE FROM g2_edges")
    _bulk_insert(con, "g2_edges", ["g2_oa_id", "g1_oa_id", "g2_pub_year", "g2_pub_date", "cites_g0_directly", "ref_count"], g2_final, ignore=True)

    # Update g1_cited_by_count with true NCBI citedin count
    if g1_true_cites:
        upd_tbl = pa.Table.from_pydict({
            "g1_pmid": list(g1_true_cites.keys()),
            "cnt": list(g1_true_cites.values()),
        })
        con.register("_tmp_cites", upd_tbl)
        con.execute("UPDATE g1_reviews SET g1_cited_by_count = _tmp_cites.cnt FROM _tmp_cites WHERE g1_reviews.g1_pmid = _tmp_cites.g1_pmid")
        con.unregister("_tmp_cites")
    print(f"  Persisted {len(g2_final):,} G2 citation edges!")

    # Step 4: Matched nonretracted primary controls for top 80 G1 reviews with >= 10 G2 citations
    print("[ncbi_harvest] Step 4: Exact matched nonretracted primary controls via pubmed_pubmed_refs...")
    g1_ctrl_targets = con.execute("""
        SELECT g1.g1_pmid, g1.g0_oa_id, s.pub_year, s.cited_by_count
        FROM g1_reviews g1
        JOIN oa_seeds s ON REPLACE(g1.g0_oa_id, 'pmid:', '') = s.pmid
        WHERE g1.g1_cited_by_count >= 10
        ORDER BY CASE WHEN g1.is_meta_analysis AND g1.g1_pmcid != '' THEN 0 ELSE 1 END, g1.g1_cited_by_count DESC
        LIMIT 80
    """).fetchall()

    ctrl_g1_pmids = [r[0] for r in g1_ctrl_targets]
    g1_refs_map = _elink_batch(ctrl_g1_pmids, "pubmed_pubmed_refs")

    # Collect 15 nonretracted reference PMIDs per G1 to check pub_year match
    cand_ctrl_pmids: list[str] = []
    g1_to_cand_refs: dict[str, list[str]] = {}
    for g1_p, g0_key, _yr, _ct in g1_ctrl_targets:
        g0_p = g0_key.replace("pmid:", "")
        refs = [x for x in g1_refs_map.get(g1_p, []) if x != g0_p and x not in rw_pmids][:12]
        g1_to_cand_refs[g1_p] = refs
        cand_ctrl_pmids.extend(refs)
        for rf in g1_refs_map.get(g1_p, []):
            broader_rows.append((f"pmid:{g1_p}", f"pmid:{rf}"))

    ctrl_summaries = _esummary_batch(list(set(cand_ctrl_pmids))[:900])
    chosen_ctrl: list[tuple[str, str, str, str, int]] = []  # (g1_p, g0_p, ctrl_p, ctrl_doi, ctrl_yr)
    for g1_p, g0_key, g0_yr, _ct in g1_ctrl_targets:
        g0_p = g0_key.replace("pmid:", "")
        best = None
        best_diff = 999
        for rf in g1_to_cand_refs.get(g1_p, []):
            rec = ctrl_summaries.get(rf)
            if not rec:
                continue
            _, yr = _parse_pubmed_date(rec.get("epubdate") or rec.get("sortpubdate") or rec.get("pubdate"))
            if not yr:
                continue
            diff = abs(yr - (g0_yr or yr))
            if diff < best_diff and diff <= 3:
                doi, _ = _extract_article_ids(rec)
                best = (g1_p, g0_p, rf, doi, yr)
                best_diff = diff
        if best is not None:
            chosen_ctrl.append(best)

    # Fetch COMPLETE pubmed_pubmed_citedin sets for chosen control PMIDs
    ctrl_citedby = _elink_batch([x[2] for x in chosen_ctrl], "pubmed_pubmed_citedin")
    mc_rows: list[tuple[Any, ...]] = []
    for g1_p, g0_p, ctrl_p, ctrl_doi, ctrl_yr in chosen_ctrl:
        g2_list = g1_citedby.get(g1_p, [])
        if not g2_list:
            continue
        g0_set = g0_citing_sets.get(g0_p, set())
        ctrl_set = set(ctrl_citedby.get(ctrl_p, []))
        omit_g0 = sum(1 for g2_p in g2_list if g2_p not in g0_set)
        omit_ctrl = sum(1 for g2_p in g2_list if g2_p not in ctrl_set)
        mc_rows.append((f"pmid:{g1_p}", f"pmid:{g0_p}", f"pmid:{ctrl_p}", ctrl_doi, ctrl_yr, len(g2_list), omit_g0, omit_ctrl))

    con.execute("DELETE FROM matched_controls")
    _bulk_insert(con, "matched_controls", ["g1_oa_id", "g0_oa_id", "ctrl_oa_id", "ctrl_doi", "ctrl_year", "g2_total", "g2_omit_g0", "g2_omit_ctrl"], mc_rows, ignore=True)
    print(f"  Persisted {len(mc_rows)} exact matched_controls pairs!")

    # Step 5: Persist broader_ref_edges (live NCBI links + optional local EstCheck OpenAlex S3 cache)
    con.execute("DELETE FROM broader_ref_edges")
    _bulk_insert(con, "broader_ref_edges", ["src_oa_id", "dst_oa_id"], broader_rows)
    if ALETHEIA_S3_DB.exists():
        try:
            con.execute(f"ATTACH '{ALETHEIA_S3_DB}' AS s3cache (READ_ONLY)")
            con.execute("INSERT INTO broader_ref_edges SELECT 'oa_s3:' || CAST(src_work_id AS VARCHAR), 'oa_s3:' || CAST(dst_work_id AS VARCHAR) FROM s3cache.edges_citation LIMIT 250000")
            con.execute("DETACH s3cache")
        except Exception as exc:
            print(f"  Note: skipped s3cache attach: {exc}")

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
        "elapsed_sec": round(time.time() - t0, 2),
        "harvest_stack": "Retraction Watch CSV + OpenAlex seeds (600) + NCBI E-utilities elink/esummary + local OpenAlex S3 cache",
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
    }
    (DATA_DIR / "corpus_summary.json").write_text(json.dumps(counts, indent=2))
    print("[ncbi_harvest] DONE:", json.dumps(counts, indent=2))
    con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
