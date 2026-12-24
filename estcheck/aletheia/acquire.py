# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Metadata-first bibliographic acquisition and selective targeted evidence enrichment.

Supports zero-cost public open-data bulk snapshots and polite APIs:
  - OpenAlex CC0 Apache Parquet bulk snapshot (AWS Open Data S3 via DuckDB httpfs)
  - Crossref / Retraction Watch bulk CSV (GitLab)
  - ROR v2.17 CC0 institutional registry dump (Zenodo)
  - Crossref Works API (polite pool: references, editors, ORCIDs, funders, update-to)
  - OpenCitations Index v2 API (CC0 directed citations & references)
  - ORCID Public API v3.0 (dated historical employment & education affiliations)
  - NIH RePORTER API v2 & NSF Awards API (public domain grant records)
  - NCBI PubMed / PMC OA JATS XML (selective full-text evidence-origin extraction)
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import time
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

from estcheck.aletheia.entity_resolution import normalize_name, normalize_orcid, normalize_ror
from estcheck.aletheia.schema import AletheiaStore

USER_AGENT = "EstCheck-Aletheia/0.5.0 (https://estcheck.com; mailto:aletheia@estcheck.com)"
RETRACTION_WATCH_CSV_URL = "https://gitlab.com/crossref/retraction-watch-data/-/raw/main/retraction_watch.csv"
ROR_ZENODO_DUMP_URL = "https://zenodo.org/api/records/25205091/files/v2.17-2026-12-14-ror-data.zip/content"
OPENALEX_PARQUET_WORKS_MANIFEST = "https://openalex.s3.amazonaws.com/data/parquet/works/manifest.json"
OPENALEX_PARQUET_SOURCES_MANIFEST = "https://openalex.s3.amazonaws.com/data/parquet/sources/manifest.json"


def _session() -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = USER_AGENT
    return s


def normalize_doi(doi: str | None) -> str | None:
    if not doi:
        return None
    val = doi.strip()
    if not val or val.lower() in ("unavailable", "none", "null", "n/a", "0"):
        return None
    val = re.sub(r"^https?://(dx\.)?doi\.org/", "", val, flags=re.IGNORECASE)
    val = val.strip().lower()
    return val if val.startswith("10.") else None


def _parse_year(raw: str | None) -> int | None:
    if not raw:
        return None
    m = re.search(r"\b(1[89]\d{2}|20\d{2})\b", str(raw))
    return int(m.group(1)) if m else None


def classify_retraction_reason(reason_raw: str | None, notice_nature: str | None = None) -> tuple[str, bool, bool]:
    """Classify Retraction Watch controlled reasons without conflating honest errors and misconduct.

    Returns (reason_category, is_misconduct_indicator, is_honest_error_only).
    """
    txt = (reason_raw or "").lower()
    nature = (notice_nature or "").lower()

    if any(k in txt for k in ("paper mill", "fake peer review", "compromised peer review", "rogue editor", "peer review")):
        return "paper_mill_or_peer_review_manipulation", True, False
    if any(k in txt for k in ("citation", "manipulation of citation", "hoax", "forged authorship", "authorship", "fake affiliation")):
        return "citation_manipulation_or_authorship", True, False
    if any(k in txt for k in ("falsification", "fabrication", "manipulation of images", "manipulation of data", "manipulation of results", "misconduct")):
        return "data_or_image_misconduct", True, False
    if any(k in txt for k in ("plagiarism", "duplication", "salami slicing", "euphemisms for plagiarism")):
        return "plagiarism_or_duplication", True, False
    if any(k in txt for k in ("error in ", "error by ", "publisher", "unreliable results", "unreliable data", "contamination", "corrigendum")) and "misconduct" not in txt:
        honest_only = not any(k in txt for k in ("investigation", "concerns/issues about data", "ethical"))
        return ("honest_error_or_publisher_error" if honest_only else "methodological_or_data_reliability"), False, honest_only
    if "correction" in nature:
        return "honest_error_or_publisher_error", False, True
    if any(k in txt for k in ("investigation", "concerns/issues", "ethical", "irb")):
        return "misconduct_or_ethics_investigation", False, False
    return "administrative_or_unspecified", False, False


def _download_cached(url: str, cache_path: Path, timeout: int = 120) -> tuple[Path, str, bool]:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    if cache_path.exists() and cache_path.stat().st_size > 0:
        sha = hashlib.sha256(cache_path.read_bytes()).hexdigest()
        return cache_path, sha, True
    s = _session()
    with s.get(url, stream=True, timeout=timeout) as r:
        r.raise_for_status()
        h = hashlib.sha256()
        tmp = cache_path.with_suffix(cache_path.suffix + ".part")
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(chunk_size=1024 * 256):
                if chunk:
                    f.write(chunk)
                    h.update(chunk)
        tmp.replace(cache_path)
        return cache_path, h.hexdigest(), False


def _bulk_insert_table(
    con: Any,
    table_name: str,
    columns: list[str],
    rows: list[tuple[Any, ...]],
    *,
    or_replace: bool = False,
) -> None:
    """Fast zero-copy columnar load into DuckDB via PyArrow (fallback to executemany)."""
    if not rows:
        return
    try:
        import pyarrow as pa  # type: ignore

        cols_data = {col: [r[i] for r in rows] for i, col in enumerate(columns)}
        tbl = pa.table(cols_data)
        view_name = f"_aletheia_bulk_{table_name}"
        con.register(view_name, tbl)
        try:
            verb = "INSERT OR REPLACE INTO" if or_replace else "INSERT INTO"
            col_sql = ", ".join(columns)
            con.execute(f"{verb} {table_name} ({col_sql}) SELECT {col_sql} FROM {view_name}")
        finally:
            con.unregister(view_name)
    except ImportError:
        placeholders = ", ".join("?" for _ in columns)
        verb = "INSERT OR REPLACE INTO" if or_replace else "INSERT INTO"
        col_sql = ", ".join(columns)
        con.executemany(f"{verb} {table_name} ({col_sql}) VALUES ({placeholders})", rows)


def ingest_retraction_watch_csv(
    store: AletheiaStore,
    cache_dir: str | Path,
    *,
    url: str = RETRACTION_WATCH_CSV_URL,
) -> dict[str, Any]:
    """Download and ingest the full live Crossref / Retraction Watch CSV dataset."""
    t0 = time.time()
    cache_file = Path(cache_dir) / "retraction_watch.csv"
    path, sha, from_cache = _download_cached(url, cache_file, timeout=180)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    dedup_rows: dict[str, tuple[Any, ...]] = {}
    reason_counts: dict[str, int] = {}
    with open(path, "r", encoding="utf-8", errors="replace", newline="") as f:
        reader = csv.DictReader(f)
        for rec in reader:
            rid = (rec.get("Record ID") or "").strip()
            if not rid:
                continue
            orig_doi = normalize_doi(rec.get("OriginalPaperDOI"))
            ret_doi = normalize_doi(rec.get("RetractionDOI"))
            nature = (rec.get("RetractionNature") or "").strip()
            reason_raw = (rec.get("Reason") or "").strip()
            cat, is_misc, is_err = classify_retraction_reason(reason_raw, nature)
            orig_yr = _parse_year(rec.get("OriginalPaperDate"))
            ret_yr = _parse_year(rec.get("RetractionDate"))
            pub_id = f"doi:{orig_doi}" if orig_doi else f"rw_paper:{rid}"
            nid = f"rw:{rid}"
            dedup_rows[nid] = (
                nid,
                pub_id,
                orig_doi,
                ret_doi,
                nature,
                reason_raw,
                cat,
                orig_yr,
                ret_yr,
                (rec.get("RetractionDate") or "").strip(),
                (rec.get("Journal") or "").strip(),
                (rec.get("Publisher") or "").strip(),
                (rec.get("Country") or "").strip(),
                (rec.get("Subject") or "").strip(),
                (rec.get("Author") or "").strip(),
                (rec.get("Institution") or "").strip(),
                is_misc,
                is_err,
                "crossref_retraction_watch",
                now,
            )

    rows_batch = list(dedup_rows.values())
    for row in rows_batch:
        reason_counts[row[6]] = reason_counts.get(row[6], 0) + 1

    con = store.con
    con.execute("DELETE FROM integrity_notices WHERE provenance_source = 'crossref_retraction_watch'")
    _bulk_insert_table(
        con,
        "integrity_notices",
        [
            "notice_id", "pub_id", "original_doi", "retraction_doi", "notice_nature",
            "reason_raw", "reason_category", "original_year", "notice_year", "notice_date",
            "journal_name", "publisher_name", "country", "subject", "authors_raw",
            "institutions_raw", "is_misconduct_indicator", "is_honest_error_only",
            "provenance_source", "retrieved_at",
        ],
        rows_batch,
        or_replace=True,
    )
    store.record_snapshot(
        snapshot_id="crossref_retraction_watch_latest",
        source_id="crossref_retraction_watch",
        url=url,
        sha256=sha,
        record_count=len(rows_batch),
        license_spdx="LicenseRef-Crossref-RetractionWatch-Open",
        notes="Bulk CSV downloaded from Crossref GitLab; not mirrored in public git repo.",
    )
    return {
        "source": "crossref_retraction_watch",
        "records_loaded": len(rows_batch),
        "sha256": sha,
        "from_cache": from_cache,
        "reason_categories": reason_counts,
        "elapsed_s": round(time.time() - t0, 2),
    }


def ingest_ror_dump(
    store: AletheiaStore,
    cache_dir: str | Path,
    *,
    url: str = ROR_ZENODO_DUMP_URL,
) -> dict[str, Any]:
    """Download and ingest the CC0 ROR v2.17 institutional registry and hierarchy graph."""
    t0 = time.time()
    cache_file = Path(cache_dir) / "v2.17-ror-data.zip"
    path, sha, from_cache = _download_cached(url, cache_file, timeout=180)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    dedup_inst: dict[str, tuple[Any, ...]] = {}
    rel_rows: list[tuple[Any, ...]] = []

    with zipfile.ZipFile(path, "r") as zf:
        json_names = [n for n in zf.namelist() if n.endswith("_schema_v2.json") or n.endswith(".json")]
        v2_files = [n for n in json_names if "schema_v2" in n]
        target = v2_files[0] if v2_files else json_names[0]
        with zf.open(target) as jf:
            records = json.load(jf)

    for rec in records:
        ror_id = normalize_ror(rec.get("id"))
        if not ror_id:
            continue
        names = rec.get("names") or []
        canonical = ""
        aliases: list[str] = []
        acronyms: list[str] = []
        for nm in names:
            val = (nm.get("value") or "").strip()
            types = nm.get("types") or []
            if "ror_display" in types and not canonical:
                canonical = val
            elif "acronym" in types and val:
                acronyms.append(val)
            elif val:
                aliases.append(val)
        if not canonical and names:
            canonical = (names[0].get("value") or "").strip()

        locs = rec.get("locations") or []
        country = None
        city = None
        if locs:
            geo = locs[0].get("geonames_details") or {}
            country = geo.get("country_code")
            city = geo.get("name")
        types_list = rec.get("types") or []
        inst_type = types_list[0] if types_list else None
        status = rec.get("status") or "active"

        dedup_inst[ror_id] = (
            ror_id,
            ror_id,
            None,
            canonical,
            country,
            inst_type,
            city,
            status,
            json.dumps(aliases[:15]),
            json.dumps(acronyms[:10]),
            "CONFIRMED",
            "ror_v2_17",
            now,
        )
        for rel in rec.get("relationships") or []:
            dst_ror = normalize_ror(rel.get("id"))
            rtype = (rel.get("type") or "").lower()
            if dst_ror and rtype:
                rel_rows.append((ror_id, dst_ror, rtype, "explicit", "ror_v2_17"))

    inst_rows = list(dedup_inst.values())
    con = store.con
    con.execute("DELETE FROM institutions WHERE provenance_source = 'ror_v2_17'")
    con.execute("DELETE FROM edges_institution_rel WHERE provenance_source = 'ror_v2_17'")
    _bulk_insert_table(
        con,
        "institutions",
        [
            "institution_id", "ror_id", "openalex_id", "canonical_name", "country_code",
            "inst_type", "city", "status", "aliases_json", "acronyms_json",
            "identity_state", "provenance_source", "retrieved_at",
        ],
        inst_rows,
        or_replace=True,
    )
    _bulk_insert_table(
        con,
        "edges_institution_rel",
        ["src_institution_id", "dst_institution_id", "relation_type", "edge_basis", "provenance_source"],
        rel_rows,
        or_replace=False,
    )
    store.record_snapshot(
        snapshot_id="ror_v2_17_2026_12_14",
        source_id="ror_zenodo_dump",
        url=url,
        sha256=sha,
        record_count=len(inst_rows),
        license_spdx="CC0-1.0",
        notes=f"Loaded {len(inst_rows)} ROR institutions and {len(rel_rows)} lineage relationships.",
    )
    return {
        "source": "ror_v2_17",
        "institutions_loaded": len(inst_rows),
        "lineage_edges_loaded": len(rel_rows),
        "sha256": sha,
        "from_cache": from_cache,
        "elapsed_s": round(time.time() - t0, 2),
    }


def ingest_openalex_parquet_works(
    store: AletheiaStore,
    *,
    n_partitions: int = 4,
    partition_offset_from_end: int = 0,
    min_partition_records: int = 200000,
) -> dict[str, Any]:
    """Stream real CC0 OpenAlex Parquet partitions straight from AWS Open Data S3 into DuckDB.

    Uses DuckDB httpfs + Parquet column pruning so only required bibliographic, authorship,
    institutional, citation, venue, and funding fields are transferred over HTTPS.
    """
    t0 = time.time()
    s = _session()
    manifest = s.get(OPENALEX_PARQUET_WORKS_MANIFEST, timeout=45).json()
    snap_date = manifest.get("date", "unknown")
    candidates = [
        f for f in manifest.get("files", [])
        if f.get("url", "").endswith(".parquet")
        and int(f.get("meta", {}).get("record_count", 0)) >= min_partition_records
    ]
    if partition_offset_from_end > 0:
        selected = candidates[-(n_partitions + partition_offset_from_end):-partition_offset_from_end]
    else:
        selected = candidates[-n_partitions:]
    urls = [f["url"].replace("s3://openalex/", "https://openalex.s3.amazonaws.com/") for f in selected]

    con = store.con
    con.execute("INSTALL httpfs; LOAD httpfs;")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    url_list_sql = ", ".join(f"'{u}'" for u in urls)

    # 1. Stage minimal projected slice in a temp DuckDB table in a single streaming pass
    con.execute("DROP TABLE IF EXISTS _oa_stage")
    con.execute(
        f"""
        CREATE TEMP TABLE _oa_stage AS
        SELECT
            id AS openalex_id,
            CASE
                WHEN doi IS NOT NULL AND doi != ''
                THEN lower(regexp_replace(doi, '^https?://(dx\\.)?doi\\.org/', ''))
                ELSE NULL
            END AS norm_doi,
            coalesce(title, display_name) AS title,
            publication_year AS pub_year,
            CAST(publication_date AS VARCHAR) AS pub_date,
            type AS work_type,
            primary_location.source.id AS venue_id,
            primary_location.source.display_name AS venue_name,
            primary_location.source.issn_l AS venue_issn_l,
            primary_location.source.type AS venue_type,
            primary_location.source.host_organization AS publisher_id,
            primary_location.source.host_organization_name AS publisher_name,
            primary_location.source.is_oa AS venue_is_oa,
            primary_location.source.is_in_doaj AS venue_is_doaj,
            primary_topic.domain.display_name AS primary_domain,
            primary_topic.field.display_name AS primary_field,
            primary_topic.subfield.display_name AS primary_subfield,
            primary_topic.display_name AS primary_topic,
            coalesce(cited_by_count, 0) AS cited_by_count,
            coalesce(referenced_works_count, 0) AS referenced_works_count,
            fwci,
            coalesce(is_retracted, FALSE) AS is_retracted,
            coalesce(open_access.is_oa, FALSE) AS is_oa,
            authorships,
            referenced_works,
            awards,
            funders
        FROM read_parquet([{url_list_sql}])
        WHERE id IS NOT NULL AND coalesce(is_paratext, FALSE) = FALSE
        """
    )

    staged_count = int(con.execute("SELECT count(*) FROM _oa_stage").fetchone()[0])

    # 2. Load publications (canonical pub_id = openalex_id)
    con.execute(
        f"""
        INSERT OR REPLACE INTO publications
        (pub_id, doi, openalex_id, pmid, pmcid, title, pub_year, pub_date, work_type,
         venue_id, publisher_id, primary_domain, primary_field, primary_subfield, primary_topic,
         cited_by_count, referenced_works_count, fwci, is_retracted, is_oa, provenance_source, retrieved_at)
        SELECT
            openalex_id, norm_doi, openalex_id, NULL, NULL, title, pub_year, pub_date, work_type,
            venue_id, publisher_id, primary_domain, primary_field, primary_subfield, primary_topic,
            cited_by_count, referenced_works_count, fwci, is_retracted, is_oa,
            'openalex_parquet_{snap_date}', '{now}'
        FROM _oa_stage
        """
    )

    # 3. Load venues & publishers
    con.execute(
        """
        INSERT OR REPLACE INTO venues
        (venue_id, issn_l, openalex_id, display_name, venue_type, publisher_id, publisher_name,
         is_oa, is_in_doaj, apc_usd, first_year, last_year, provenance_source)
        SELECT
            venue_id,
            any_value(venue_issn_l),
            venue_id,
            any_value(venue_name),
            any_value(venue_type),
            any_value(publisher_id),
            any_value(publisher_name),
            bool_or(coalesce(venue_is_oa, FALSE)),
            bool_or(coalesce(venue_is_doaj, FALSE)),
            NULL,
            min(pub_year),
            max(pub_year),
            'openalex_parquet'
        FROM _oa_stage
        WHERE venue_id IS NOT NULL
        GROUP BY venue_id
        """
    )
    con.execute(
        """
        INSERT OR REPLACE INTO publishers (publisher_id, display_name, country_code, lineage_json, provenance_source)
        SELECT publisher_id, any_value(publisher_name), NULL, '[]', 'openalex_parquet'
        FROM _oa_stage
        WHERE publisher_id IS NOT NULL
        GROUP BY publisher_id
        """
    )

    # 4. Unnest authorships -> edges_authorship + researchers + institutions (non-ROR fallback) + edges_affiliation
    con.execute("DROP TABLE IF EXISTS _oa_auth_flat")
    con.execute(
        """
        CREATE TEMP TABLE _oa_auth_flat AS
        SELECT
            s.openalex_id AS pub_id,
            s.pub_year,
            s.primary_field,
            a.author.id AS researcher_id,
            a.author.display_name AS canonical_name,
            CASE
                WHEN a.author.orcid IS NOT NULL
                THEN regexp_extract(upper(a.author.orcid), '(\\d{4}-\\d{4}-\\d{4}-\\d{3}[\\dX])', 1)
                ELSE NULL
            END AS orcid,
            a.author_position,
            coalesce(a.is_corresponding, FALSE) AS is_corresponding,
            a.raw_author_name,
            CASE
                WHEN len(a.institutions) > 0 THEN coalesce(a.institutions[1].ror, a.institutions[1].id)
                ELSE NULL
            END AS institution_id,
            CASE WHEN len(a.institutions) > 0 THEN a.institutions[1].ror ELSE NULL END AS inst_ror,
            CASE WHEN len(a.institutions) > 0 THEN a.institutions[1].id ELSE NULL END AS inst_oa_id,
            CASE WHEN len(a.institutions) > 0 THEN a.institutions[1].display_name ELSE NULL END AS inst_name,
            CASE WHEN len(a.institutions) > 0 THEN a.institutions[1].country_code ELSE NULL END AS inst_country,
            CASE WHEN len(a.institutions) > 0 THEN a.institutions[1].type ELSE NULL END AS inst_type,
            CASE WHEN len(a.raw_affiliation_strings) > 0 THEN a.raw_affiliation_strings[1] ELSE NULL END AS raw_aff
        FROM _oa_stage s, UNNEST(s.authorships) AS t(a)
        WHERE a.author.id IS NOT NULL
          AND len(s.authorships) <= 40
        """
    )

    con.execute(
        """
        INSERT INTO edges_authorship
        (pub_id, researcher_id, author_position, is_corresponding, raw_author_name,
         institution_id, raw_affiliation, pub_year, edge_basis, provenance_source)
        SELECT
            pub_id, researcher_id, author_position, is_corresponding, raw_author_name,
            institution_id, raw_aff, pub_year, 'explicit', 'openalex_parquet'
        FROM _oa_auth_flat
        """
    )

    con.execute(
        f"""
        INSERT OR REPLACE INTO researchers
        (researcher_id, canonical_name, orcid, openalex_id, name_variants_json, identity_state,
         resolution_confidence, first_pub_year, last_pub_year, works_count, primary_field,
         provenance_source, retrieved_at)
        SELECT
            researcher_id,
            any_value(canonical_name),
            max(CASE WHEN orcid != '' THEN orcid ELSE NULL END),
            researcher_id,
            '[]',
            CASE WHEN max(CASE WHEN orcid != '' THEN orcid ELSE NULL END) IS NOT NULL THEN 'CONFIRMED' ELSE 'PROBABLE' END,
            CASE WHEN max(CASE WHEN orcid != '' THEN orcid ELSE NULL END) IS NOT NULL THEN 0.98 ELSE 0.84 END,
            min(pub_year),
            max(pub_year),
            count(DISTINCT pub_id),
            mode(primary_field),
            'openalex_parquet',
            '{now}'
        FROM _oa_auth_flat
        GROUP BY researcher_id
        """
    )

    con.execute(
        f"""
        INSERT OR IGNORE INTO institutions
        (institution_id, ror_id, openalex_id, canonical_name, country_code, inst_type, city,
         status, aliases_json, acronyms_json, identity_state, provenance_source, retrieved_at)
        SELECT
            institution_id,
            any_value(inst_ror),
            any_value(inst_oa_id),
            any_value(inst_name),
            any_value(inst_country),
            any_value(inst_type),
            NULL,
            'active',
            '[]',
            '[]',
            CASE WHEN any_value(inst_ror) IS NOT NULL THEN 'CONFIRMED' ELSE 'PROBABLE' END,
            'openalex_parquet',
            '{now}'
        FROM _oa_auth_flat
        WHERE institution_id IS NOT NULL
        GROUP BY institution_id
        """
    )

    con.execute(
        """
        INSERT INTO edges_affiliation
        (researcher_id, institution_id, start_year, end_year, relation_type, raw_affiliation,
         edge_basis, confidence, provenance_source)
        SELECT
            researcher_id,
            institution_id,
            min(pub_year),
            max(pub_year),
            'affiliated_with',
            any_value(raw_aff),
            'explicit',
            0.90,
            'openalex_parquet'
        FROM _oa_auth_flat
        WHERE institution_id IS NOT NULL
        GROUP BY researcher_id, institution_id
        """
    )

    # 5. Internal citation edges (keep only references whose target is in our publications table OR retain all refs for dense subgraphs)
    con.execute(
        """
        INSERT INTO edges_citation
        (citing_pub_id, cited_pub_id, citing_year, cited_year, citation_stance, edge_basis, provenance_source)
        SELECT
            s.openalex_id AS citing_pub_id,
            r.ref_id AS cited_pub_id,
            s.pub_year AS citing_year,
            p2.pub_year AS cited_year,
            'unclassified',
            'explicit',
            'openalex_parquet'
        FROM _oa_stage s, UNNEST(s.referenced_works) AS r(ref_id)
        JOIN publications p2 ON p2.pub_id = r.ref_id
        WHERE r.ref_id != s.openalex_id
        """
    )

    # 6. Funding awards & edges_funding
    con.execute(
        """
        INSERT OR IGNORE INTO funders (funder_id, ror_id, display_name, country_code, provenance_source)
        SELECT f.id, f.ror, any_value(f.display_name), NULL, 'openalex_parquet'
        FROM _oa_stage s, UNNEST(s.funders) AS t(f)
        WHERE f.id IS NOT NULL
        GROUP BY f.id, f.ror
        """
    )
    con.execute(
        """
        INSERT OR IGNORE INTO funding_awards (award_id, funder_id, funder_award_id, display_name, start_year, end_year, provenance_source)
        SELECT
            a.id,
            any_value(a.funder_id),
            any_value(a.funder_award_id),
            any_value(a.display_name),
            min(s.pub_year),
            max(s.pub_year),
            'openalex_parquet'
        FROM _oa_stage s, UNNEST(s.awards) AS t(a)
        WHERE a.id IS NOT NULL
        GROUP BY a.id
        """
    )
    con.execute(
        """
        INSERT INTO edges_funding (pub_id, award_id, funder_id, pub_year, edge_basis, provenance_source)
        SELECT s.openalex_id, a.id, a.funder_id, s.pub_year, 'explicit', 'openalex_parquet'
        FROM _oa_stage s, UNNEST(s.awards) AS t(a)
        WHERE a.id IS NOT NULL
        """
    )

    # 7. Link Retraction Watch integrity_notices to OpenAlex pub_ids by normalized DOI!
    con.execute(
        """
        UPDATE integrity_notices AS n
        SET pub_id = p.pub_id
        FROM publications AS p
        WHERE n.original_doi IS NOT NULL
          AND p.doi IS NOT NULL
          AND n.original_doi = p.doi
        """
    )
    con.execute(
        """
        UPDATE publications AS p
        SET is_retracted = TRUE
        FROM integrity_notices AS n
        WHERE n.pub_id = p.pub_id AND lower(n.notice_nature) LIKE '%retract%'
        """
    )

    con.execute("DROP TABLE IF EXISTS _oa_auth_flat")
    con.execute("DROP TABLE IF EXISTS _oa_stage")

    manifest_hash = hashlib.sha256(json.dumps(urls, sort_keys=True).encode()).hexdigest()
    store.record_snapshot(
        snapshot_id=f"openalex_parquet_{snap_date}_{n_partitions}parts",
        source_id="openalex_parquet_s3",
        url=OPENALEX_PARQUET_WORKS_MANIFEST,
        sha256=manifest_hash,
        record_count=staged_count,
        license_spdx="CC0-1.0",
        notes=f"Streamed {n_partitions} CC0 Parquet partitions directly via DuckDB httpfs.",
    )
    return {
        "source": "openalex_parquet_s3",
        "snapshot_date": snap_date,
        "partitions_ingested": len(urls),
        "partition_urls": urls,
        "works_staged": staged_count,
        "elapsed_s": round(time.time() - t0, 2),
    }


def enrich_dois_from_crossref(
    store: AletheiaStore,
    dois: list[str],
    *,
    max_dois: int = 80,
    sleep_s: float = 0.08,
) -> dict[str, Any]:
    """Targeted polite-pool Crossref Works API acquisition for deep network snowballs.

    Captures authors, ORCIDs, affiliations, explicit `editor` arrays (editorial roles!),
    `funder` awards, `reference` DOI citation edges, and `update-to` notices.
    """
    t0 = time.time()
    s = _session()
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    fetched = 0
    citation_edges_added = 0
    editorial_edges_added = 0
    funding_edges_added = 0
    errors = 0

    clean_dois: list[str] = []
    seen = set()
    for d in dois:
        nd = normalize_doi(d)
        if nd and nd not in seen:
            seen.add(nd)
            clean_dois.append(nd)
        if len(clean_dois) >= max_dois:
            break

    for doi in clean_dois:
        try:
            r = s.get(
                f"https://api.crossref.org/works/{doi}",
                params={"mailto": "aletheia@estcheck.com"},
                timeout=15,
            )
            if r.status_code != 200:
                errors += 1
                continue
            msg = r.json().get("message") or {}
            fetched += 1
            pub_id = f"doi:{doi}"
            # Check if an OpenAlex pub already exists for this DOI
            existing = store.con.execute(
                "SELECT pub_id FROM publications WHERE doi = ? LIMIT 1", [doi]
            ).fetchone()
            if existing:
                pub_id = existing[0]

            titles = msg.get("title") or []
            title = titles[0] if titles else ""
            pub_parts = (
                (msg.get("published-print") or {}).get("date-parts")
                or (msg.get("published-online") or {}).get("date-parts")
                or (msg.get("issued") or {}).get("date-parts")
                or [[None]]
            )
            pub_year = int(pub_parts[0][0]) if pub_parts and pub_parts[0] and pub_parts[0][0] else None
            container = (msg.get("container-title") or [""])[0]
            issn_list = msg.get("ISSN") or []
            issn_l = issn_list[0] if issn_list else None
            venue_id = f"issn:{issn_l}" if issn_l else (f"venue:{hashlib.sha256(container.lower().encode()).hexdigest()[:12]}" if container else None)
            publisher = msg.get("publisher") or ""
            publisher_id = f"pub:{hashlib.sha256(publisher.lower().encode()).hexdigest()[:12]}" if publisher else None

            if venue_id:
                store.con.execute(
                    """
                    INSERT OR IGNORE INTO venues
                    (venue_id, issn_l, openalex_id, display_name, venue_type, publisher_id, publisher_name,
                     is_oa, is_in_doaj, apc_usd, first_year, last_year, provenance_source)
                    VALUES (?, ?, NULL, ?, 'journal', ?, ?, FALSE, FALSE, NULL, ?, ?, 'crossref_api')
                    """,
                    [venue_id, issn_l, container, publisher_id, publisher, pub_year, pub_year],
                )
            if not existing:
                store.con.execute(
                    """
                    INSERT OR IGNORE INTO publications
                    (pub_id, doi, openalex_id, pmid, pmcid, title, pub_year, pub_date, work_type,
                     venue_id, publisher_id, primary_domain, primary_field, primary_subfield, primary_topic,
                     cited_by_count, referenced_works_count, fwci, is_retracted, is_oa, provenance_source, retrieved_at)
                    VALUES (?, ?, NULL, NULL, NULL, ?, ?, ?, ?, ?, ?, NULL, ?, NULL, NULL, ?, ?, NULL, FALSE, FALSE, 'crossref_api', ?)
                    """,
                    [
                        pub_id,
                        doi,
                        title,
                        pub_year,
                        str(pub_year) if pub_year else None,
                        msg.get("type") or "article",
                        venue_id,
                        publisher_id,
                        (msg.get("subject") or [None])[0],
                        int(msg.get("is-referenced-by-count") or 0),
                        int(msg.get("references-count") or 0),
                        now,
                    ],
                )

            # Authors
            for idx, auth in enumerate(msg.get("author") or []):
                given = (auth.get("given") or "").strip()
                family = (auth.get("family") or "").strip()
                full = f"{given} {family}".strip() or (auth.get("name") or "").strip()
                if not full:
                    continue
                orcid = normalize_orcid(auth.get("ORCID"))
                rid = f"orcid:{orcid}" if orcid else f"cr_auth:{hashlib.sha256(normalize_name(full).encode()).hexdigest()[:14]}"
                affs = auth.get("affiliation") or []
                raw_aff = (affs[0].get("name") or "").strip() if affs else None
                inst_id = f"aff:{hashlib.sha256(normalize_name(raw_aff).encode()).hexdigest()[:14]}" if raw_aff else None
                pos = "first" if idx == 0 else ("last" if idx == len(msg.get("author") or []) - 1 else "middle")
                store.con.execute(
                    """
                    INSERT OR IGNORE INTO researchers
                    (researcher_id, canonical_name, orcid, openalex_id, name_variants_json, identity_state,
                     resolution_confidence, first_pub_year, last_pub_year, works_count, primary_field,
                     provenance_source, retrieved_at)
                    VALUES (?, ?, ?, NULL, '[]', ?, ?, ?, ?, 1, NULL, 'crossref_api', ?)
                    """,
                    [rid, full, orcid, "CONFIRMED" if orcid else "POSSIBLE", 0.99 if orcid else 0.65, pub_year, pub_year, now],
                )
                if inst_id and raw_aff:
                    store.con.execute(
                        """
                        INSERT OR IGNORE INTO institutions
                        (institution_id, ror_id, openalex_id, canonical_name, country_code, inst_type, city,
                         status, aliases_json, acronyms_json, identity_state, provenance_source, retrieved_at)
                        VALUES (?, NULL, NULL, ?, NULL, NULL, NULL, 'active', '[]', '[]', 'POSSIBLE', 'crossref_api', ?)
                        """,
                        [inst_id, raw_aff, now],
                    )
                    store.con.execute(
                        """
                        INSERT INTO edges_affiliation
                        (researcher_id, institution_id, start_year, end_year, relation_type, raw_affiliation,
                         edge_basis, confidence, provenance_source)
                        VALUES (?, ?, ?, ?, 'affiliated_with', ?, 'explicit', 0.80, 'crossref_api')
                        """,
                        [rid, inst_id, pub_year, pub_year, raw_aff],
                    )
                store.con.execute(
                    """
                    INSERT INTO edges_authorship
                    (pub_id, researcher_id, author_position, is_corresponding, raw_author_name,
                     institution_id, raw_affiliation, pub_year, edge_basis, provenance_source)
                    VALUES (?, ?, ?, FALSE, ?, ?, ?, ?, 'explicit', 'crossref_api')
                    """,
                    [pub_id, rid, pos, full, inst_id, raw_aff, pub_year],
                )

            # Explicit Crossref editorial roles
            for ed in msg.get("editor") or []:
                given = (ed.get("given") or "").strip()
                family = (ed.get("family") or "").strip()
                full = f"{given} {family}".strip() or (ed.get("name") or "").strip()
                if not full or not venue_id:
                    continue
                orcid = normalize_orcid(ed.get("ORCID"))
                rid = f"orcid:{orcid}" if orcid else f"cr_auth:{hashlib.sha256(normalize_name(full).encode()).hexdigest()[:14]}"
                store.con.execute(
                    """
                    INSERT OR IGNORE INTO researchers
                    (researcher_id, canonical_name, orcid, openalex_id, name_variants_json, identity_state,
                     resolution_confidence, first_pub_year, last_pub_year, works_count, primary_field,
                     provenance_source, retrieved_at)
                    VALUES (?, ?, ?, NULL, '[]', ?, ?, ?, ?, 0, NULL, 'crossref_api', ?)
                    """,
                    [rid, full, orcid, "CONFIRMED" if orcid else "POSSIBLE", 0.99 if orcid else 0.65, pub_year, pub_year, now],
                )
                store.con.execute(
                    """
                    INSERT INTO edges_editorial
                    (researcher_id, venue_id, role_type, start_year, end_year, evidence_ref, edge_basis, provenance_source)
                    VALUES (?, ?, 'editor', ?, ?, ?, 'explicit', 'crossref_api')
                    """,
                    [rid, venue_id, pub_year, pub_year, f"crossref:doi:{doi}"],
                )
                editorial_edges_added += 1

            # References -> citation edges
            for ref in msg.get("reference") or []:
                rdoi = normalize_doi(ref.get("DOI"))
                if not rdoi:
                    continue
                target_row = store.con.execute(
                    "SELECT pub_id, pub_year FROM publications WHERE doi = ? LIMIT 1", [rdoi]
                ).fetchone()
                target_id = target_row[0] if target_row else f"doi:{rdoi}"
                target_yr = target_row[1] if target_row else _parse_year(ref.get("year"))
                store.con.execute(
                    """
                    INSERT INTO edges_citation
                    (citing_pub_id, cited_pub_id, citing_year, cited_year, citation_stance, edge_basis, provenance_source)
                    VALUES (?, ?, ?, ?, 'unclassified', 'explicit', 'crossref_api')
                    """,
                    [pub_id, target_id, pub_year, target_yr],
                )
                citation_edges_added += 1

            # Funders & awards
            for fund in msg.get("funder") or []:
                fname = (fund.get("name") or "").strip()
                fdoi = fund.get("DOI") or hashlib.sha256(fname.lower().encode()).hexdigest()[:12]
                fid = f"funder:{fdoi}"
                store.con.execute(
                    "INSERT OR IGNORE INTO funders (funder_id, ror_id, display_name, country_code, provenance_source) VALUES (?, NULL, ?, NULL, 'crossref_api')",
                    [fid, fname],
                )
                awards = fund.get("award") or ["unspecified"]
                for aw in awards[:10]:
                    aid = f"award:{fdoi}:{aw}"
                    store.con.execute(
                        "INSERT OR IGNORE INTO funding_awards (award_id, funder_id, funder_award_id, display_name, start_year, end_year, provenance_source) VALUES (?, ?, ?, ?, ?, ?, 'crossref_api')",
                        [aid, fid, str(aw), f"{fname} {aw}", pub_year, pub_year],
                    )
                    store.con.execute(
                        "INSERT INTO edges_funding (pub_id, award_id, funder_id, pub_year, edge_basis, provenance_source) VALUES (?, ?, ?, ?, 'explicit', 'crossref_api')",
                        [pub_id, aid, fid, pub_year],
                    )
                    funding_edges_added += 1

            # Clinical trial numbers / datasets -> shared artifacts
            for ct in msg.get("clinical-trial-number") or []:
                ctn = (ct.get("clinical-trial-number") or "").strip()
                if ctn:
                    art_id = f"trial:{ctn.upper()}"
                    store.con.execute(
                        "INSERT OR IGNORE INTO datasets_artifacts (artifact_id, artifact_type, doi_or_accession, title, repository, pub_year, provenance_source) VALUES (?, 'registered_study', ?, ?, ?, ?, 'crossref_api')",
                        [art_id, ctn.upper(), ctn.upper(), ct.get("registry") or "clinical_trial_registry", pub_year],
                    )
                    store.con.execute(
                        "INSERT INTO edges_artifact_share (pub_id, artifact_id, relation_type, pub_year, edge_basis, provenance_source) VALUES (?, ?, 'shares_study', ?, 'explicit', 'crossref_api')",
                        [pub_id, art_id, pub_year],
                    )

            time.sleep(sleep_s)
        except Exception:
            errors += 1

    return {
        "source": "crossref_works_api",
        "dois_requested": len(clean_dois),
        "works_fetched": fetched,
        "citation_edges_added": citation_edges_added,
        "editorial_edges_added": editorial_edges_added,
        "funding_edges_added": funding_edges_added,
        "errors": errors,
        "elapsed_s": round(time.time() - t0, 2),
    }


def enrich_orcid_affiliations(
    store: AletheiaStore,
    orcid_to_researcher_id: dict[str, str],
    *,
    max_orcids: int = 25,
    sleep_s: float = 0.12,
) -> dict[str, Any]:
    """Fetch dated public historical employment & education records from ORCID Public API v3.0."""
    t0 = time.time()
    s = _session()
    s.headers["Accept"] = "application/json"
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    fetched = 0
    aff_added = 0
    errors = 0

    for raw_orcid, rid in list(orcid_to_researcher_id.items())[:max_orcids]:
        orcid = normalize_orcid(raw_orcid)
        if not orcid:
            continue
        try:
            r = s.get(f"https://pub.orcid.org/v3.0/{orcid}/employments", timeout=15)
            if r.status_code != 200:
                errors += 1
                continue
            data = r.json()
            fetched += 1
            for group in data.get("affiliation-group") or []:
                for summary_wrap in group.get("summaries") or []:
                    emp = summary_wrap.get("employment-summary") or {}
                    org = emp.get("organization") or {}
                    org_name = (org.get("name") or "").strip()
                    if not org_name:
                        continue
                    dis = org.get("disambiguated-organization") or {}
                    dis_id = dis.get("disambiguated-organization-identifier")
                    dis_src = (dis.get("disambiguation-source") or "").upper()
                    ror_id = normalize_ror(dis_id) if dis_src == "ROR" else None
                    iid = ror_id or f"orcid_org:{hashlib.sha256(normalize_name(org_name).encode()).hexdigest()[:14]}"
                    sy = ((emp.get("start-date") or {}).get("year") or {}).get("value")
                    ey = ((emp.get("end-date") or {}).get("year") or {}).get("value")
                    sy_i = int(sy) if sy else None
                    ey_i = int(ey) if ey else None
                    rel_type = "previously_affiliated_with" if ey_i and ey_i < 2026 else "affiliated_with"
                    store.con.execute(
                        """
                        INSERT OR IGNORE INTO institutions
                        (institution_id, ror_id, openalex_id, canonical_name, country_code, inst_type, city,
                         status, aliases_json, acronyms_json, identity_state, provenance_source, retrieved_at)
                        VALUES (?, ?, NULL, ?, ?, NULL, ?, 'active', '[]', '[]', ?, 'orcid_public_api', ?)
                        """,
                        [
                            iid,
                            ror_id,
                            org_name,
                            (org.get("address") or {}).get("country"),
                            (org.get("address") or {}).get("city"),
                            "CONFIRMED" if ror_id else "PROBABLE",
                            now,
                        ],
                    )
                    store.con.execute(
                        """
                        INSERT INTO edges_affiliation
                        (researcher_id, institution_id, start_year, end_year, relation_type, raw_affiliation,
                         edge_basis, confidence, provenance_source)
                        VALUES (?, ?, ?, ?, ?, ?, 'explicit', 0.96, 'orcid_public_api')
                        """,
                        [rid, iid, sy_i, ey_i, rel_type, org_name],
                    )
                    aff_added += 1
            time.sleep(sleep_s)
        except Exception:
            errors += 1

    return {
        "source": "orcid_public_api",
        "orcids_fetched": fetched,
        "dated_affiliations_added": aff_added,
        "errors": errors,
        "elapsed_s": round(time.time() - t0, 2),
    }


_ACCESSION_PATTERNS: list[tuple[str, str, re.Pattern[str]]] = [
    ("clinical_trial", "ClinicalTrials.gov", re.compile(r"\b(NCT\d{8})\b")),
    ("geo_dataset", "NCBI GEO", re.compile(r"\b(GSE\d{4,7})\b")),
    ("bioproject", "NCBI BioProject", re.compile(r"\b(PRJNA\d{5,8}|PRJEB\d{5,8})\b")),
    ("sra_dataset", "NCBI SRA", re.compile(r"\b(SRP\d{5,8}|SRR\d{6,9})\b")),
    ("zenodo_dataset", "Zenodo", re.compile(r"(10\.5281/zenodo\.\d+)", re.IGNORECASE)),
    ("dryad_dataset", "Dryad", re.compile(r"(10\.5061/dryad\.[a-z0-9._-]+)", re.IGNORECASE)),
    ("osf_prereg", "OSF", re.compile(r"(10\.17605/OSF\.IO/[A-Z0-9]+)", re.IGNORECASE)),
    ("cohort", "Public Cohort", re.compile(r"\b(UK Biobank|NHANES|TCGA|ADNI|MIMIC-III|MIMIC-IV|Framingham Heart Study|SEER database|GISAID)\b", re.IGNORECASE)),
]


def inspect_pmc_oa_evidence_origins(
    pmcids: list[str],
    *,
    max_articles: int = 12,
    sleep_s: float = 0.35,
) -> list[dict[str, Any]]:
    """Selective OA JATS XML inspection via NCBI PMC E-utilities for Campaign G.

    Extracts ONLY factual provenance metadata (dataset accessions, cohort identifiers,
    clinical trial numbers, reference count, citation-stance keywords around primary
    evidence mentions) — never redistributes full copyrighted text.
    """
    s = _session()
    results: list[dict[str, Any]] = []
    for raw_id in pmcids[:max_articles]:
        pmcid = raw_id.upper() if raw_id.upper().startswith("PMC") else f"PMC{raw_id}"
        try:
            r = s.get(
                "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi",
                params={"db": "pmc", "id": pmcid, "retmode": "xml"},
                timeout=20,
            )
            if r.status_code != 200 or not r.text.strip().startswith("<"):
                continue
            root = ET.fromstring(r.text)
            t_el = root.find(".//article-title")
            title = " ".join("".join(t_el.itertext()).split()) if t_el is not None else ""
            doi_el = root.find(".//article-id[@pub-id-type='doi']")
            doi = normalize_doi(doi_el.text) if doi_el is not None else None
            year_el = root.find(".//pub-date/year")
            pub_year = int(year_el.text) if (year_el is not None and (year_el.text or "").isdigit()) else None
            lic_el = root.find(".//license")
            lic_href = lic_el.attrib.get("{http://www.w3.org/1999/xlink}href") if lic_el is not None else None

            full_text = " ".join("".join(root.itertext()).split())
            accessions: list[dict[str, str]] = []
            seen_acc = set()
            for atype, repo, pat in _ACCESSION_PATTERNS:
                for m in pat.finditer(full_text):
                    val = m.group(1).strip()
                    key = (atype, val.upper())
                    if key not in seen_acc:
                        seen_acc.add(key)
                        accessions.append({"type": atype, "repository": repo, "identifier": val})

            # Count reference DOIs and check explicit secondary-analysis / replication / critical-stance cues
            ref_dois: list[str] = []
            for ref in root.findall(".//ref-list//pub-id[@pub-id-type='doi']"):
                nd = normalize_doi(ref.text)
                if nd:
                    ref_dois.append(nd)

            low = full_text.lower()
            secondary_cues = sum(
                1 for kw in ("secondary analysis", "reanalysis", "re-analysis", "publicly available dataset", "obtained from", "downloaded from", "meta-analysis", "systematic review")
                if kw in low
            )
            critical_cues = sum(
                1 for kw in ("failed to replicate", "contradicts", "inconsistent with", "retracted", "discrepancy", "limitation of prior")
                if kw in low
            )
            study_origin_class = (
                "secondary_or_shared_dataset"
                if (len(accessions) > 0 and secondary_cues >= 2)
                else ("shared_accession_or_cohort_referenced" if accessions else "no_public_accession_detected")
            )
            results.append(
                {
                    "pmcid": pmcid,
                    "doi": doi,
                    "title": title[:220],
                    "pub_year": pub_year,
                    "oa_license_url": lic_href,
                    "accessions_and_cohorts": accessions[:20],
                    "reference_doi_count": len(ref_dois),
                    "reference_dois_sample": ref_dois[:25],
                    "secondary_analysis_cues": secondary_cues,
                    "critical_citation_cues": critical_cues,
                    "study_origin_classification": study_origin_class,
                    "retrieved_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                }
            )
            time.sleep(sleep_s)
        except Exception:
            continue
    return results
