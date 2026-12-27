# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Lane B — Supplementary evidence recovery (.csv, .tsv, .xlsx, .docx, .pdf).

Retrieves and parses publicly accessible, CC-licensed supplementary files from:
  - Official NCBI PMC Open Data AWS S3 bucket (`https://pmc-oa-opendata.s3.amazonaws.com/`)
  - Zenodo public records API (`https://zenodo.org/api/records`)

Zero bot-check/reCAPTCHA bypasses. Never accesses `pmc.ncbi.nlm.nih.gov/.../bin/...`.
Every extracted synthesis preserves SHA-256, license, source URL, and sheet/page/row provenance.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from typing import Any

from estcheck.aletheia.epistasis.extractors import (
    ExtractedSynthesis,
    extract_table_rows,
)

PMC_S3_BASE = "https://pmc-oa-opendata.s3.amazonaws.com"
ZENODO_API_BASE = "https://zenodo.org/api/records"
USER_AGENT = "EstCheck-EPISTASIS/0.13.0 (+https://estcheck.com; Apache-2.0)"

SUPP_EXTS = (".csv", ".tsv", ".xlsx", ".docx", ".pdf")


def _http_get(url: str, timeout: float = 20.0, max_bytes: int = 12_000_000) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError(f"Supplement exceeded {max_bytes} bytes: {url}")
    return data


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_csv_bytes(
    data: bytes,
    *,
    filename: str = "supplement.csv",
    pmcid: str = "",
    caption: str = "",
    rw_map: dict[str, str] | None = None,
    min_studies: int = 3,
    delimiter: str | None = None,
) -> list[ExtractedSynthesis]:
    """Parse CSV/TSV supplement bytes into scale-locked syntheses."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1", errors="replace")
    if not text.strip():
        return []
    if delimiter is None:
        delimiter = "\t" if filename.lower().endswith(".tsv") else ","
        # Sniff fallback
        sample = text[:4096]
        if sample.count("\t") > sample.count(",") * 2:
            delimiter = "\t"
        elif sample.count(";") > sample.count(",") * 2:
            delimiter = ";"
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    all_rows = [[c.strip() for c in r] for r in reader if any(c.strip() for c in r)]
    if len(all_rows) < min_studies + 1:
        return []
    # Find best header row in first 5 rows (skip title banners)
    hdr_idx = 0
    for i in range(min(5, len(all_rows))):
        if sum(1 for c in all_rows[i] if c) >= 3:
            hdr_idx = i
            break
    banner = " ".join(" ".join(r) for r in all_rows[:hdr_idx])
    cap = f"{caption} {banner} {filename}".strip()
    return extract_table_rows(
        all_rows[hdr_idx],
        all_rows[hdr_idx + 1 :],
        pmcid=pmcid or filename,
        table_id=filename,
        caption=cap,
        source_provenance="supplement_csv",
        rw_map=rw_map,
        min_studies=min_studies,
    )


def parse_xlsx_bytes(
    data: bytes,
    *,
    filename: str = "supplement.xlsx",
    pmcid: str = "",
    caption: str = "",
    rw_map: dict[str, str] | None = None,
    min_studies: int = 3,
    max_sheets: int = 12,
    max_rows: int = 1500,
) -> list[ExtractedSynthesis]:
    """Parse XLSX workbook supplement bytes via openpyxl (optional dependency)."""
    try:
        import openpyxl  # type: ignore[import-untyped]
    except ImportError as exc:
        raise RuntimeError("openpyxl is required to parse .xlsx supplements") from exc
    out: list[ExtractedSynthesis] = []
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        for sheet_name in wb.sheetnames[:max_sheets]:
            ws = wb[sheet_name]
            all_rows: list[list[str]] = []
            for r_i, row in enumerate(ws.iter_rows(values_only=True)):
                if r_i >= max_rows:
                    break
                strs = ["" if v is None else str(v).strip() for v in row]
                if any(strs):
                    all_rows.append(strs)
            if len(all_rows) < min_studies + 1:
                continue
            hdr_idx = 0
            for i in range(min(5, len(all_rows))):
                if sum(1 for c in all_rows[i] if c) >= 3:
                    hdr_idx = i
                    break
            banner = " ".join(" ".join(r) for r in all_rows[:hdr_idx])
            cap = f"{caption} {sheet_name} {banner} {filename}".strip()
            found = extract_table_rows(
                all_rows[hdr_idx],
                all_rows[hdr_idx + 1 :],
                pmcid=pmcid or filename,
                table_id=f"{filename}::{sheet_name}",
                caption=cap,
                source_provenance="supplement_xlsx",
                rw_map=rw_map,
                min_studies=min_studies,
            )
            out.extend(found)
    finally:
        wb.close()
    return out


def parse_docx_bytes(
    data: bytes,
    *,
    filename: str = "supplement.docx",
    pmcid: str = "",
    caption: str = "",
    rw_map: dict[str, str] | None = None,
    min_studies: int = 3,
) -> list[ExtractedSynthesis]:
    """Parse DOCX tables directly from word/document.xml using stdlib zipfile + ElementTree."""
    out: list[ExtractedSynthesis] = []
    w_ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        if "word/document.xml" not in zf.namelist():
            return []
        xml_bytes = zf.read("word/document.xml")
    root = ET.fromstring(xml_bytes)
    t_idx = 0
    # Track preceding paragraph text as table caption context
    last_para = ""
    for elem in root.iter():
        if elem.tag == f"{w_ns}p":
            txt = "".join(t.text or "" for t in elem.iter(f"{w_ns}t")).strip()
            if txt:
                last_para = txt[:240]
        elif elem.tag == f"{w_ns}tbl":
            t_idx += 1
            rows: list[list[str]] = []
            for tr in elem.findall(f"{w_ns}tr"):
                row_vals: list[str] = []
                for tc in tr.findall(f"{w_ns}tc"):
                    cell_txt = " ".join(
                        "".join(t.text or "" for t in p.iter(f"{w_ns}t")).strip()
                        for p in tc.findall(f"{w_ns}p")
                    ).strip()
                    row_vals.append(cell_txt)
                if any(row_vals):
                    rows.append(row_vals)
            if len(rows) < min_studies + 1:
                continue
            cap = f"{caption} {last_para} {filename}".strip()
            found = extract_table_rows(
                rows[0],
                rows[1:],
                pmcid=pmcid or filename,
                table_id=f"{filename}::tbl{t_idx}",
                caption=cap,
                source_provenance="supplement_docx",
                rw_map=rw_map,
                min_studies=min_studies,
            )
            out.extend(found)
    return out


_PDF_ROW_RE = re.compile(
    r"^\s*([A-Za-z][A-Za-z0-9\s\-.,'’/()]{1,42}?)\s+"
    r"([+\-−]?\d+(?:\.\d+)?)\s*"
    r"[\(\[]\s*([+\-−]?\d+(?:\.\d+)?)\s*(?:[,;]|to|–|—|-)\s*([+\-−]?\d+(?:\.\d+)?)\s*[\)\]]",
    re.IGNORECASE,
)


def parse_pdf_tables_bytes(
    data: bytes,
    *,
    filename: str = "supplement.pdf",
    pmcid: str = "",
    caption: str = "",
    rw_map: dict[str, str] | None = None,
    min_studies: int = 3,
    max_pages: int = 25,
) -> list[ExtractedSynthesis]:
    """Extract structured effect-CI study rows from text-layer PDF supplements via pypdf."""
    try:
        from pypdf import PdfReader  # type: ignore[import-untyped]
    except ImportError as exc:
        raise RuntimeError("pypdf is required to parse .pdf supplements") from exc
    reader = PdfReader(io.BytesIO(data))
    out: list[ExtractedSynthesis] = []
    for p_idx, page in enumerate(reader.pages[:max_pages]):
        try:
            txt = page.extract_text() or ""
        except Exception:
            continue
        if not txt.strip():
            continue
        lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
        rows: list[list[str]] = []
        hdr_hint = ""
        for ln in lines:
            if not hdr_hint and re.search(r"\b(odds\s+ratio|risk\s+ratio|hazard\s+ratio|mean\s+difference|hedges|smd|wmd|rd|or|rr|hr)\b", ln, re.IGNORECASE):
                hdr_hint = ln[:200]
            m = _PDF_ROW_RE.match(ln)
            if m:
                rows.append([m.group(1).strip(), f"{m.group(2)} ({m.group(3)}, {m.group(4)})"])
        if len(rows) >= min_studies:
            cap = f"{caption} {hdr_hint} {filename} p.{p_idx + 1}".strip()
            found = extract_table_rows(
                ["Study", f"Estimate 95% CI {hdr_hint}"],
                rows,
                pmcid=pmcid or filename,
                table_id=f"{filename}::p{p_idx + 1}",
                caption=cap,
                source_provenance="supplement_pdf",
                rw_map=rw_map,
                min_studies=min_studies,
            )
            out.extend(found)
    return out


def parse_supplement_bytes(
    data: bytes,
    filename: str,
    *,
    pmcid: str = "",
    caption: str = "",
    rw_map: dict[str, str] | None = None,
    min_studies: int = 3,
) -> list[ExtractedSynthesis]:
    low = filename.lower()
    if low.endswith(".csv") or low.endswith(".tsv"):
        return parse_csv_bytes(data, filename=filename, pmcid=pmcid, caption=caption, rw_map=rw_map, min_studies=min_studies)
    if low.endswith(".xlsx"):
        return parse_xlsx_bytes(data, filename=filename, pmcid=pmcid, caption=caption, rw_map=rw_map, min_studies=min_studies)
    if low.endswith(".docx"):
        return parse_docx_bytes(data, filename=filename, pmcid=pmcid, caption=caption, rw_map=rw_map, min_studies=min_studies)
    if low.endswith(".pdf"):
        return parse_pdf_tables_bytes(data, filename=filename, pmcid=pmcid, caption=caption, rw_map=rw_map, min_studies=min_studies)
    return []


def list_pmc_s3_objects(pmcid: str, *, timeout: float = 15.0) -> list[dict[str, Any]]:
    """List files in the official NCBI PMC Open Data S3 bucket for one PMCID."""
    pmcid_clean = pmcid.strip().upper()
    if not pmcid_clean.startswith("PMC"):
        pmcid_clean = f"PMC{pmcid_clean}"
    url = f"{PMC_S3_BASE}/?list-type=2&prefix={urllib.parse.quote(pmcid_clean)}"
    raw = _http_get(url, timeout=timeout, max_bytes=2_000_000)
    root = ET.fromstring(raw)
    ns = {"s3": "http://s3.amazonaws.com/doc/2006-03-01/"}
    objs: list[dict[str, Any]] = []
    for c in root.findall("s3:Contents", ns):
        key = c.findtext("s3:Key", "", ns)
        size = int(c.findtext("s3:Size", "0", ns) or "0")
        if key:
            objs.append(
                {
                    "key": key,
                    "size": size,
                    "url": f"{PMC_S3_BASE}/{urllib.parse.quote(key)}",
                    "filename": key.rsplit("/", 1)[-1],
                }
            )
    return objs


def fetch_pmc_s3_object(obj_url: str, *, timeout: float = 20.0, max_bytes: int = 8_000_000) -> tuple[bytes, str]:
    """Download one PMC S3 Open Data object and return (bytes, sha256)."""
    data = _http_get(obj_url, timeout=timeout, max_bytes=max_bytes)
    return data, _sha256_bytes(data)


def search_zenodo_meta_datasets(
    query: str = "meta-analysis csv",
    *,
    size: int = 25,
    timeout: float = 20.0,
) -> list[dict[str, Any]]:
    """Query Zenodo public REST API for CC-licensed meta-analysis CSV/XLSX datasets."""
    import json

    params = urllib.parse.urlencode({"q": query, "size": size, "type": "dataset", "access_right": "open"})
    url = f"{ZENODO_API_BASE}?{params}"
    raw = _http_get(url, timeout=timeout, max_bytes=4_000_000)
    payload = json.loads(raw.decode("utf-8"))
    results: list[dict[str, Any]] = []
    for hit in payload.get("hits", {}).get("hits", []):
        meta = hit.get("metadata", {}) or {}
        lic = (meta.get("license") or {}).get("id", "unknown")
        files = hit.get("files") or []
        tabular = [
            f
            for f in files
            if str(f.get("key", "")).lower().endswith((".csv", ".tsv", ".xlsx"))
            and int(f.get("size", 0) or 0) <= 5_000_000
        ]
        if not tabular:
            continue
        results.append(
            {
                "record_id": str(hit.get("id", "")),
                "doi": str(hit.get("doi", "")),
                "title": str(meta.get("title", ""))[:200],
                "publication_date": str(meta.get("publication_date", "")),
                "license": lic,
                "files": [
                    {
                        "key": f.get("key", ""),
                        "size": int(f.get("size", 0) or 0),
                        "url": (f.get("links") or {}).get("self", ""),
                        "checksum": f.get("checksum", ""),
                    }
                    for f in tabular[:4]
                ],
            }
        )
    return results
