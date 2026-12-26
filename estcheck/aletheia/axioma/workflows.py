# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Researcher-facing workflows for Project AXIOMA (Phase VIII).

Supports bounded, disk-cached, rate-limited zero-cost analysis of:
- A single DOI (`analyze_doi`)
- A set of papers (`analyze_papers`)
- A bibliography file in BibTeX, RIS, CSL-JSON, or plain-text ID format (`analyze_bibliography`)
- An Open Access systematic review (`analyze_systematic_review`)
- Comparing two evidence collections (`compare_collections_workflow`)
- Simulating removal/weakening of foundational evidence (`simulate_removal_workflow`)
- Exporting portable EDX v0.1 bundles with optional EstCheck Ed25519 ledger signing
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.parse
from pathlib import Path
from typing import Any

from estcheck.aletheia.axioma.model import (
    DependencyRelation,
    EvidenceIndependenceGraph,
    EvidenceNode,
    FoundationNode,
)
from estcheck.aletheia.edx import (
    export_edx_bundle,
    export_ro_crate_metadata,
    import_edx_bundle,
    validate_edx_bundle,
)

try:
    from estcheck.aletheia.axioma.assessment import (
        assess_evidence_independence,
        compare_evidence_collections,
        simulate_foundation_perturbation,
    )
    from estcheck.aletheia.axioma.audit import audit_all_instruments
except ImportError:  # pragma: no cover - minimal core install without [aletheia] extra
    def _missing_aletheia(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError(
            "This command requires optional scientific analytics extras: pip install 'estcheck[aletheia]'"
        )

    assess_evidence_independence = _missing_aletheia
    compare_evidence_collections = _missing_aletheia
    simulate_foundation_perturbation = _missing_aletheia
    audit_all_instruments = _missing_aletheia

from estcheck.aletheia.episteme.extractors import (
    EpistemeCache,
    extract_evidence_origins_from_jats,
    extract_meta_analysis_primary_studies_from_jats,
    fetch_pmc_jats_xml,
)

DOI_RE = re.compile(r"(10\.\d{4,9}/[^\s\"'<>}\],;]+)", re.I)
PMC_RE = re.compile(r"\b(PMC\d{5,9})\b", re.I)
ARXIV_RE = re.compile(r"\b(\d{4}\.\d{4,5}(?:v\d+)?)\b")

# Lightweight abstract/title keyword patterns for benchmark & cohort extraction when OA XML is unavailable
BENCHMARK_PATTERNS: list[tuple[str, str, re.Pattern[str]]] = [
    ("benchmark:swe_bench", "SWE-bench", re.compile(r"\bswe[\s\-]?bench\b", re.I)),
    ("benchmark:mmlu", "MMLU", re.compile(r"\bmmlu(?:\-pro)?\b", re.I)),
    ("benchmark:gsm8k", "GSM8K", re.compile(r"\bgsm[\s\-]?8k\b", re.I)),
    ("benchmark:humaneval", "HumanEval", re.compile(r"\bhuman[\s\-]?eval\b", re.I)),
    ("benchmark:mbpp", "MBPP", re.compile(r"\bmbpp\b", re.I)),
    ("benchmark:math", "MATH", re.compile(r"\bmath\s+benchmark\b|\bhendrycks\s+math\b", re.I)),
    ("benchmark:imagenet", "ImageNet", re.compile(r"\bimagenet\b", re.I)),
    ("benchmark:coco", "MS-COCO", re.compile(r"\b(?:ms[\s\-]?)?coco\b", re.I)),
    ("benchmark:cifar", "CIFAR-10/100", re.compile(r"\bcifar[\s\-]?(?:10|100)\b", re.I)),
    ("benchmark:medqa", "MedQA", re.compile(r"\bmedqa\b", re.I)),
    ("benchmark:gpqa", "GPQA", re.compile(r"\bgpqa\b", re.I)),
    ("benchmark:arc", "ARC", re.compile(r"\barc[\s\-](?:challenge|easy|agi)\b", re.I)),
    ("benchmark:hellaswag", "HellaSwag", re.compile(r"\bhellaswag\b", re.I)),
    ("benchmark:truthfulqa", "TruthfulQA", re.compile(r"\btruthfulqa\b", re.I)),
    ("cohort:uk_biobank", "UK Biobank", re.compile(r"\buk\s+biobank\b", re.I)),
    ("cohort:nhanes", "NHANES", re.compile(r"\bnhanes\b", re.I)),
    ("cohort:finngen", "FinnGen", re.compile(r"\bfinngen\b", re.I)),
    ("cohort:mimic", "MIMIC-III/IV", re.compile(r"\bmimic[\s\-]?(?:iii|iv|3|4)\b", re.I)),
    ("cohort:tcga", "TCGA", re.compile(r"\btcga\b|\bcancer\s+genome\s+atlas\b", re.I)),
    ("cohort:framingham", "Framingham Heart Study", re.compile(r"\bframingham\b", re.I)),
    ("cohort:gwas_catalog", "GWAS Catalog / OpenGWAS", re.compile(r"\bopengwas\b|\bgwas\s+catalog\b", re.I)),
]


def _default_cache(cache_dir: str | Path | None = None) -> EpistemeCache:
    base = Path(cache_dir) if cache_dir else (Path.home() / ".cache" / "estcheck" / "axioma")
    return EpistemeCache(base)


def _clean_doi(raw: str) -> str:
    s = raw.strip()
    for prefix in ("https://doi.org/", "http://doi.org/", "doi:", "DOI:"):
        if s.lower().startswith(prefix.lower()):
            s = s[len(prefix) :]
    return s.strip().rstrip(".,;)")


def parse_bibliography_file(path: str | Path) -> list[dict[str, Any]]:
    """Parse BibTeX (.bib), RIS (.ris), CSL-JSON (.json), or plain DOI/PMCID/arXiv list (.txt/.csv)."""
    p = Path(path)
    text = p.read_text(encoding="utf-8", errors="replace")
    suffix = p.suffix.lower()

    entries: list[dict[str, Any]] = []
    if suffix == ".json":
        obj = json.loads(text)
        items = obj if isinstance(obj, list) else obj.get("items", obj.get("evidence_items", []))
        for idx, it in enumerate(items, start=1):
            if isinstance(it, str):
                entries.append({"id": f"ref_{idx}", "doi": _clean_doi(it) if "10." in it else None, "raw": it})
                continue
            doi = it.get("DOI") or it.get("doi")
            title = it.get("title") or ""
            yr = None
            issued = it.get("issued")
            if isinstance(issued, dict) and issued.get("date-parts"):
                try:
                    yr = int(issued["date-parts"][0][0])
                except Exception:
                    yr = None
            elif it.get("pub_year") or it.get("year"):
                try:
                    yr = int(it.get("pub_year") or it.get("year"))
                except Exception:
                    yr = None
            entries.append(
                {
                    "id": str(it.get("id") or it.get("evidence_id") or f"ref_{idx}"),
                    "doi": _clean_doi(str(doi)) if doi else None,
                    "title": str(title),
                    "pub_year": yr,
                    "abstract": str(it.get("abstract") or ""),
                }
            )
        return entries

    if suffix == ".bib":
        # Lightweight stdlib BibTeX entry splitter
        raw_blocks = re.split(r"(?m)^@\w+\s*\{", text)[1:]
        for idx, blk in enumerate(raw_blocks, start=1):
            key = blk.split(",", 1)[0].strip() or f"bib_{idx}"
            m_doi = re.search(r"\bdoi\s*=\s*[\{\"]([^\}\"]+)", blk, re.I)
            m_title = re.search(r"\btitle\s*=\s*[\{\"]([^\}\"]+)", blk, re.I)
            m_year = re.search(r"\byear\s*=\s*[\{\"]?(\d{4})", blk, re.I)
            m_abs = re.search(r"\babstract\s*=\s*[\{\"]([^\}\"]+)", blk, re.I)
            m_eprint = re.search(r"\beprint\s*=\s*[\{\"]([^\}\"]+)", blk, re.I)
            entries.append(
                {
                    "id": key,
                    "doi": _clean_doi(m_doi.group(1)) if m_doi else None,
                    "arxiv_id": m_eprint.group(1).strip() if m_eprint else None,
                    "title": re.sub(r"\s+", " ", m_title.group(1)).strip() if m_title else "",
                    "pub_year": int(m_year.group(1)) if m_year else None,
                    "abstract": re.sub(r"\s+", " ", m_abs.group(1)).strip() if m_abs else "",
                }
            )
        return entries

    if suffix == ".ris":
        records = re.split(r"(?m)^ER\s*-", text)
        for idx, rec in enumerate(records, start=1):
            if not rec.strip():
                continue
            doi = None
            title = ""
            yr = None
            abstract = ""
            for line in rec.splitlines():
                if re.match(r"^DO\s*-", line):
                    doi = _clean_doi(line.split("-", 1)[1])
                elif re.match(r"^(?:TI|T1)\s*-", line) and not title:
                    title = line.split("-", 1)[1].strip()
                elif re.match(r"^(?:PY|Y1)\s*-", line) and yr is None:
                    my = re.search(r"(\d{4})", line)
                    if my:
                        yr = int(my.group(1))
                elif re.match(r"^AB\s*-", line):
                    abstract += " " + line.split("-", 1)[1].strip()
            if doi or title:
                entries.append({"id": f"ris_{idx}", "doi": doi, "title": title, "pub_year": yr, "abstract": abstract.strip()})
        return entries

    # Plain-text / CSV identifier list
    seen: set[str] = set()
    for idx, line in enumerate(text.splitlines(), start=1):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        m_doi = DOI_RE.search(s)
        m_pmc = PMC_RE.search(s)
        m_ax = ARXIV_RE.search(s)
        if m_doi:
            d = _clean_doi(m_doi.group(1))
            if d not in seen:
                seen.add(d)
                entries.append({"id": f"doi:{d}", "doi": d})
        elif m_pmc:
            pm = m_pmc.group(1).upper()
            if pm not in seen:
                seen.add(pm)
                entries.append({"id": pm, "pmcid": pm})
        elif m_ax:
            ax = m_ax.group(1)
            if ax not in seen:
                seen.add(ax)
                entries.append({"id": f"arxiv:{ax}", "arxiv_id": ax})
    return entries


def _reconstruct_openalex_abstract(inv_idx: dict[str, list[int]] | None) -> str:
    if not inv_idx or not isinstance(inv_idx, dict):
        return ""
    pos_map: dict[int, str] = {}
    for word, positions in inv_idx.items():
        for pos in positions:
            pos_map[int(pos)] = word
    return " ".join(pos_map[i] for i in sorted(pos_map))


def _fetch_work_metadata(
    entry: dict[str, Any],
    cache: EpistemeCache,
    *,
    offline_only: bool = False,
) -> dict[str, Any]:
    """Bounded, disk-cached public registry lookup (OpenAlex -> Crossref fallback -> optional PMC OA XML)."""
    doi = entry.get("doi")
    pmcid = entry.get("pmcid")
    rec: dict[str, Any] = {
        "evidence_id": entry.get("id") or (f"doi:{doi}" if doi else pmcid or "unknown"),
        "doi": doi,
        "pmcid": pmcid,
        "title": entry.get("title") or "",
        "pub_year": entry.get("pub_year"),
        "abstract": entry.get("abstract") or "",
        "is_retracted": False,
        "retraction_year": None,
        "is_corrected": False,
        "correction_year": None,
        "referenced_works": [],
        "funders": [],
        "authors": [],
        "institutions": [],
        "cohorts_observed": [],
        "cohorts_inferred": [],
        "pipelines": [],
        "source_provenance": "local_input",
    }

    if not offline_only and doi:
        oa_url = f"https://api.openalex.org/works/https://doi.org/{urllib.parse.quote(doi, safe='/')}"
        oa_doc = cache.get_json("openalex_work", oa_url, timeout=20)
        if isinstance(oa_doc, dict) and oa_doc.get("id"):
            rec["source_provenance"] = "openalex_api"
            rec["title"] = rec["title"] or str(oa_doc.get("title") or "")
            rec["pub_year"] = rec["pub_year"] or oa_doc.get("publication_year")
            rec["is_retracted"] = bool(oa_doc.get("is_retracted", False))
            rec["referenced_works"] = list(oa_doc.get("referenced_works") or [])[:40]
            if not rec["abstract"]:
                rec["abstract"] = _reconstruct_openalex_abstract(oa_doc.get("abstract_inverted_index"))
            for auth in (oa_doc.get("authorships") or [])[:15]:
                a = auth.get("author") or {}
                if a.get("id"):
                    rec["authors"].append(str(a["id"]))
                for inst in auth.get("institutions") or []:
                    if inst.get("ror") or inst.get("id"):
                        rec["institutions"].append(str(inst.get("ror") or inst.get("id")))
            for gr in (oa_doc.get("grants") or [])[:10]:
                if gr.get("funder"):
                    rec["funders"].append(str(gr["funder"]))
            ids = oa_doc.get("ids") or {}
            if not rec["pmcid"] and ids.get("pmcid"):
                m_pmc = PMC_RE.search(str(ids["pmcid"]))
                if m_pmc:
                    rec["pmcid"] = m_pmc.group(1).upper()

        # Crossref check (also serves as primary metadata fallback when OpenAlex returns 429)
        cr_url = f"https://api.crossref.org/works/{urllib.parse.quote(doi, safe='/')}"
        cr_doc = cache.get_json("crossref_work", cr_url, timeout=20)
        if isinstance(cr_doc, dict) and isinstance(cr_doc.get("message"), dict):
            msg = cr_doc["message"]
            if rec["source_provenance"] == "local_input":
                rec["source_provenance"] = "crossref_api"
            if not rec["title"] and msg.get("title"):
                rec["title"] = str(msg["title"][0])
            if not rec["pub_year"]:
                for dk in ("published-print", "published-online", "issued"):
                    try:
                        rec["pub_year"] = int(msg[dk]["date-parts"][0][0])
                        break
                    except Exception:
                        pass
            if not rec["abstract"] and msg.get("abstract"):
                rec["abstract"] = re.sub(r"<[^>]+>", " ", str(msg["abstract"])).strip()
            if not rec["funders"]:
                for fn in (msg.get("funder") or [])[:10]:
                    if fn.get("DOI") or fn.get("name"):
                        rec["funders"].append(str(fn.get("DOI") or fn.get("name")))
            for upd in msg.get("updated-by") or []:
                utype = str(upd.get("type") or "").lower()
                uyr = None
                try:
                    uyr = int(upd["updated"]["date-parts"][0][0])
                except Exception:
                    uyr = None
                if "retract" in utype:
                    rec["is_retracted"] = True
                    rec["retraction_year"] = uyr
                elif "correct" in utype or "errat" in utype or "corrig" in utype:
                    rec["is_corrected"] = True
                    rec["correction_year"] = uyr

        # Europe PMC fallback for abstract + PMCID when OpenAlex is rate-limited (HTTP 429)
        if not rec["abstract"] or not rec["pmcid"]:
            epmc_url = (
                "https://www.ebi.ac.uk/europepmc/webservices/rest/search?"
                + urllib.parse.urlencode({"query": f'DOI:"{doi}"', "resultType": "core", "pageSize": "1", "format": "json"})
            )
            epmc_doc = cache.get_json("europepmc_work", epmc_url, timeout=20)
            epmc_res = ((epmc_doc.get("resultList") or {}).get("result") or []) if isinstance(epmc_doc, dict) else []
            if epmc_res:
                r0 = epmc_res[0]
                if rec["source_provenance"] == "local_input":
                    rec["source_provenance"] = "europepmc_api"
                if not rec["title"] and r0.get("title"):
                    rec["title"] = str(r0["title"])
                if not rec["abstract"] and r0.get("abstractText"):
                    rec["abstract"] = str(r0["abstractText"])
                if not rec["pmcid"] and r0.get("pmcid"):
                    rec["pmcid"] = str(r0["pmcid"]).upper()
                if not rec["pub_year"] and str(r0.get("pubYear") or "").isdigit():
                    rec["pub_year"] = int(r0["pubYear"])

    # Optional OA JATS XML full-text cohort/pipeline extraction if PMCID is available
    if not offline_only and rec.get("pmcid"):
        xml_txt = fetch_pmc_jats_xml(cache, str(rec["pmcid"]))
        if xml_txt and "<article" in xml_txt:
            parsed = extract_evidence_origins_from_jats(xml_txt, pub_id_override=str(rec["pmcid"]))
            obs_ids = [o["origin_id"] for o in parsed.get("origins", [])] + [a["origin_id"] for a in parsed.get("accessions", [])]
            rec["cohorts_observed"] = sorted(set(obs_ids))
            rec["pipelines"] = sorted({p["origin_id"] for p in parsed.get("pipelines", [])})
            rec["source_provenance"] = "ncbi_pmc_oa_jats_xml"

    # Extract inferred benchmark/cohort mentions from title + abstract
    blob = f"{rec['title']} {rec['abstract']}"
    inferred_hits: list[tuple[str, str]] = []
    for fid, label, pat in BENCHMARK_PATTERNS:
        if pat.search(blob) and fid not in rec["cohorts_observed"]:
            inferred_hits.append((fid, label))
    rec["cohorts_inferred"] = inferred_hits
    return rec


def build_graph_from_records(
    records: list[dict[str, Any]],
    *,
    graph_id: str = "researcher_collection",
    claim_context: str = "",
) -> EvidenceIndependenceGraph:
    """Build a canonical AXIOMA EvidenceIndependenceGraph from normalized metadata records."""
    g = EvidenceIndependenceGraph(graph_id=graph_id, claim_context=claim_context)

    ref_counts: dict[str, int] = {}
    for rec in records:
        for ref in set(rec.get("referenced_works") or []):
            ref_counts[ref] = ref_counts.get(ref, 0) + 1
    # Only promote references shared by >=2 papers in the collection as shared foundational refs
    shared_refs = {ref for ref, cnt in ref_counts.items() if cnt >= 2}

    for rec in records:
        eid = str(rec["evidence_id"])
        g.add_evidence(
            EvidenceNode(
                evidence_id=eid,
                title=str(rec.get("title") or ""),
                doi=rec.get("doi"),
                pub_year=rec.get("pub_year"),
                is_retracted=bool(rec.get("is_retracted", False)),
                retraction_year=rec.get("retraction_year"),
                is_corrected=bool(rec.get("is_corrected", False)),
                correction_year=rec.get("correction_year"),
                metadata={"pmcid": rec.get("pmcid"), "provenance": rec.get("source_provenance")},
            )
        )
        for fid in rec.get("cohorts_observed") or []:
            ftype = "benchmark_suite" if fid.startswith("benchmark:") else "cohort"
            rel_t = "REUSED_BENCHMARK" if ftype == "benchmark_suite" else "SHARED_COHORT"
            if fid not in g.foundations:
                g.add_foundation(FoundationNode(foundation_id=fid, foundation_type=ftype, label=fid))
            g.add_relation(
                DependencyRelation(
                    source_id=eid,
                    target_id=fid,
                    relation_type=rel_t,
                    epistemic_status="OBSERVED",
                    dependency_strength=1.0,
                    uncertainty=0.0,
                    provenance=str(rec.get("source_provenance") or "jats_xml"),
                    valid_from=rec.get("pub_year"),
                )
            )
        for fid, label in rec.get("cohorts_inferred") or []:
            ftype = "benchmark_suite" if fid.startswith("benchmark:") else "cohort"
            rel_t = "REUSED_BENCHMARK" if ftype == "benchmark_suite" else "SHARED_COHORT"
            if fid not in g.foundations:
                g.add_foundation(FoundationNode(foundation_id=fid, foundation_type=ftype, label=label))
            g.add_relation(
                DependencyRelation(
                    source_id=eid,
                    target_id=fid,
                    relation_type=rel_t,
                    epistemic_status="INFERRED",
                    dependency_strength=0.80,
                    uncertainty=0.25,
                    provenance="title_abstract_lexical_match",
                    valid_from=rec.get("pub_year"),
                )
            )
        for pipe in rec.get("pipelines") or []:
            pfid = f"pipeline:{pipe}" if not str(pipe).startswith("pipeline:") else str(pipe)
            if pfid not in g.foundations:
                g.add_foundation(FoundationNode(foundation_id=pfid, foundation_type="software_pipeline", label=str(pipe)))
            g.add_relation(
                DependencyRelation(
                    source_id=eid,
                    target_id=pfid,
                    relation_type="SHARED_ANALYTICAL_PIPELINE",
                    epistemic_status="OBSERVED",
                    dependency_strength=0.90,
                    uncertainty=0.10,
                    provenance=str(rec.get("source_provenance") or "jats_xml"),
                    valid_from=rec.get("pub_year"),
                )
            )
        for ref in sorted(set(rec.get("referenced_works") or []) & shared_refs)[:15]:
            rfid = f"ref:{ref.rsplit('/', 1)[-1]}"
            if rfid not in g.foundations:
                g.add_foundation(FoundationNode(foundation_id=rfid, foundation_type="foundational_paper", label=rfid, canonical_uri=ref))
            g.add_relation(
                DependencyRelation(
                    source_id=eid,
                    target_id=rfid,
                    relation_type="SHARED_FOUNDATIONAL_REF",
                    epistemic_status="OBSERVED",
                    dependency_strength=0.60,
                    uncertainty=0.15,
                    provenance="openalex_referenced_works",
                    valid_from=rec.get("pub_year"),
                )
            )
        # Contextual non-sufficient ties tracked strictly separately
        for funder in set(rec.get("funders") or []):
            ffid = f"funder:{funder.rsplit('/', 1)[-1]}"
            if ffid not in g.foundations:
                g.add_foundation(FoundationNode(foundation_id=ffid, foundation_type="funder_program", label=ffid, canonical_uri=funder))
            g.add_relation(
                DependencyRelation(
                    source_id=eid,
                    target_id=ffid,
                    relation_type="SHARED_FUNDING",
                    epistemic_status="OBSERVED",
                    dependency_strength=1.0,
                    uncertainty=0.0,
                    provenance="openalex_grants",
                )
            )
        for inst in set(rec.get("institutions") or []):
            ifid = f"inst:{inst.rsplit('/', 1)[-1]}"
            if ifid not in g.foundations:
                g.add_foundation(FoundationNode(foundation_id=ifid, foundation_type="institution_lineage", label=ifid, canonical_uri=inst))
            g.add_relation(
                DependencyRelation(
                    source_id=eid,
                    target_id=ifid,
                    relation_type="SHARED_INSTITUTIONAL_LINEAGE",
                    epistemic_status="OBSERVED",
                    dependency_strength=1.0,
                    uncertainty=0.0,
                    provenance="openalex_authorships",
                )
            )
    return g


def analyze_doi(
    doi: str,
    *,
    cache_dir: str | Path | None = None,
    offline_only: bool = False,
) -> dict[str, Any]:
    """Analyze a single DOI for observed/inferred foundations, retraction/correction status, and EDX bundle."""
    clean = _clean_doi(doi)
    cache = _default_cache(cache_dir)
    rec = _fetch_work_metadata({"id": f"doi:{clean}", "doi": clean}, cache, offline_only=offline_only)
    g = build_graph_from_records([rec], graph_id=f"doi_{clean.replace('/', '_')}", claim_context=f"Single-DOI provenance audit for {clean}")
    assess = assess_evidence_independence(g, n_bootstrap=0, n_perturb=10)
    edx = export_edx_bundle(g, assessment=assess, epistemic_tier="EXPLORATORY")
    return {"record": rec, "assessment": assess, "edx_bundle": edx}


def analyze_papers(
    entries: list[dict[str, Any]],
    *,
    graph_id: str = "paper_collection",
    claim_context: str = "",
    cache_dir: str | Path | None = None,
    max_papers: int = 60,
    offline_only: bool = False,
) -> dict[str, Any]:
    """Analyze a bounded collection of papers (DOIs/BibTeX/RIS/CSL-JSON) with full 7-question AXIOMA assessment."""
    bounded = entries[:max_papers]
    cache = _default_cache(cache_dir)
    records = [_fetch_work_metadata(e, cache, offline_only=offline_only) for e in bounded]
    g = build_graph_from_records(records, graph_id=graph_id, claim_context=claim_context or f"Evidence independence assessment ({len(records)} works)")
    assess = assess_evidence_independence(g, n_bootstrap=200, n_perturb=30)
    edx = export_edx_bundle(g, assessment=assess, epistemic_tier="EXPLORATORY")
    return {
        "papers_processed": len(records),
        "truncated_from": len(entries) if len(entries) > max_papers else None,
        "assessment": assess,
        "edx_bundle": edx,
    }


def analyze_bibliography(
    bib_path: str | Path,
    *,
    cache_dir: str | Path | None = None,
    max_papers: int = 60,
    offline_only: bool = False,
) -> dict[str, Any]:
    p = Path(bib_path)
    entries = parse_bibliography_file(p)
    return analyze_papers(
        entries,
        graph_id=f"bib_{p.stem}",
        claim_context=f"Bibliography evidence-independence audit for {p.name}",
        cache_dir=cache_dir,
        max_papers=max_papers,
        offline_only=offline_only,
    )


def analyze_systematic_review(
    pmcid_or_doi: str,
    *,
    cache_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Extract primary studies from an Open Access systematic review (PMC JATS XML) & audit dependency structure."""
    cache = _default_cache(cache_dir)
    pmcid = None
    m_pmc = PMC_RE.search(pmcid_or_doi)
    if m_pmc:
        pmcid = m_pmc.group(1).upper()
    else:
        clean = _clean_doi(pmcid_or_doi)
        oa = cache.get_json("openalex_work", f"https://api.openalex.org/works/https://doi.org/{urllib.parse.quote(clean, safe='/')}", timeout=20)
        if isinstance(oa, dict):
            m2 = PMC_RE.search(str((oa.get("ids") or {}).get("pmcid") or ""))
            if m2:
                pmcid = m2.group(1).upper()
    if not pmcid:
        return {"ok": False, "error": f"Could not resolve Open Access PMCID for {pmcid_or_doi!r}"}

    xml_txt = fetch_pmc_jats_xml(cache, pmcid)
    if not xml_txt or "<article" in xml_txt and len(xml_txt) < 100 or "<article" not in xml_txt:
        return {"ok": False, "error": f"PMC Open Access JATS XML unavailable for {pmcid}"}

    parsed = extract_meta_analysis_primary_studies_from_jats(xml_txt, review_id_override=pmcid)
    primary_studies = parsed.get("primary_studies") or []
    primary_ids = [str(s["study_id"]) for s in primary_studies if s.get("study_id")]
    meta = parsed.get("metadata") or {}
    g = EvidenceIndependenceGraph(graph_id=f"review_{pmcid}", claim_context=f"Primary-study lineage for systematic review {pmcid}")
    g.add_evidence(EvidenceNode(evidence_id=pmcid, title=str(meta.get("title") or pmcid), pub_year=meta.get("pub_year"), study_type="systematic_review"))
    is_table = parsed.get("extraction_mode") == "table_wrap_included_studies"
    for sid in primary_ids:
        g.add_foundation(FoundationNode(foundation_id=sid, foundation_type="primary_study", label=sid))
        g.add_relation(
            DependencyRelation(
                source_id=pmcid,
                target_id=sid,
                relation_type="DERIVATIVE_EVIDENCE",
                epistemic_status="OBSERVED" if is_table else "INFERRED",
                dependency_strength=1.0,
                uncertainty=0.0 if is_table else 0.3,
                provenance=f"pmc_oa_jats:{pmcid}",
            )
        )
    edx = export_edx_bundle(g, epistemic_tier="EXPLORATORY")
    return {
        "ok": True,
        "pmcid": pmcid,
        "extraction_mode": parsed.get("extraction_mode"),
        "primary_studies_count": len(primary_ids),
        "primary_study_ids": primary_ids[:50],
        "edx_bundle": edx,
    }


def _load_graph_input(path: str | Path, *, offline_only: bool = True, cache_dir: str | Path | None = None) -> EvidenceIndependenceGraph:
    p = Path(path)
    if p.suffix.lower() == ".json":
        doc = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(doc, dict) and "edx_version" in doc:
            return import_edx_bundle(doc)
    res = analyze_bibliography(p, cache_dir=cache_dir, offline_only=offline_only)
    return import_edx_bundle(res["edx_bundle"])


def cli_dispatch(argv: list[str] | None = None) -> int:
    """Unified researcher CLI dispatcher supporting `estcheck analyze ...` and `estcheck edx ...`."""
    parser = argparse.ArgumentParser(
        prog="estcheck",
        description="EstCheck AXIOMA — Scientific evidence independence analysis and EDX v0.1 exchange CLI.",
    )
    sub = parser.add_subparsers(dest="group", required=True)

    # Group 1: estcheck analyze <subcommand>
    p_an = sub.add_parser("analyze", help="Analyze DOIs, papers, bibliographies, systematic reviews, or EDX bundles")
    an_sub = p_an.add_subparsers(dest="an_cmd", required=True)

    p_doi = an_sub.add_parser("doi", help="Audit provenance and foundations for a single DOI")
    p_doi.add_argument("doi")
    p_doi.add_argument("--offline", action="store_true")
    p_doi.add_argument("--cache-dir")
    p_doi.add_argument("--out-edx", help="Write portable EDX v0.1 bundle JSON")

    p_pap = an_sub.add_parser("papers", help="Analyze comma-separated DOIs/PMCIDs or an identifier file")
    p_pap.add_argument("source", help="File path or comma-separated list of DOIs/PMCIDs")
    p_pap.add_argument("--max-papers", type=int, default=60)
    p_pap.add_argument("--offline", action="store_true")
    p_pap.add_argument("--cache-dir")
    p_pap.add_argument("--out-edx", help="Write portable EDX v0.1 bundle JSON")

    p_bib = an_sub.add_parser("bib", help="Analyze a BibTeX (.bib), RIS (.ris), CSL-JSON (.json), or text DOI list")
    p_bib.add_argument("file")
    p_bib.add_argument("--max-papers", type=int, default=60)
    p_bib.add_argument("--offline", action="store_true")
    p_bib.add_argument("--cache-dir")
    p_bib.add_argument("--out-edx", help="Write portable EDX v0.1 bundle JSON")

    p_rev = an_sub.add_parser("review", help="Extract primary-study dependencies from an OA systematic review (PMCID or DOI)")
    p_rev.add_argument("identifier")
    p_rev.add_argument("--cache-dir")
    p_rev.add_argument("--out-edx", help="Write portable EDX v0.1 bundle JSON")

    p_cmp = an_sub.add_parser("compare", help="Compare two EDX bundles or bibliography files for shared foundations")
    p_cmp.add_argument("input_a")
    p_cmp.add_argument("input_b")
    p_cmp.add_argument("--online", action="store_true", help="Enable online Crossref/OpenAlex enrichment for bibliography files")
    p_cmp.add_argument("--cache-dir")

    p_sim = an_sub.add_parser("simulate", help="Simulate removal or partial weakening of foundational sources in an EDX bundle")
    p_sim.add_argument("edx_file")
    p_sim.add_argument("--remove", action="append", default=[], help="Foundation ID to remove (repeatable)")
    p_sim.add_argument("--weaken", action="append", default=[], help="Foundation weakening as foundation_id=factor (e.g. cohort:uk_biobank=0.5)")

    p_aud = an_sub.add_parser("audit-instruments", help="Run Phase II mathematical audit & pure-stdlib cross-checks")
    p_aud.add_argument("--out")

    # Group 2: estcheck edx <subcommand>
    p_edx = sub.add_parser("edx", help="Evidence Dependency Exchange (EDX v0.1, v0.2 & v0.3) validation, migration, and RO-Crate tools")
    edx_sub = p_edx.add_subparsers(dest="edx_cmd", required=True)

    p_ev = edx_sub.add_parser("validate", help="Validate an EDX v0.1/v0.2/v0.3 bundle against normative rules and RFC 8785 JCS SHA-256")
    p_ev.add_argument("edx_file")

    p_mig = edx_sub.add_parser("migrate", help="Deterministically migrate an EDX bundle to v0.2.0 or v0.3.0")
    p_mig.add_argument("edx_file")
    p_mig.add_argument("--completeness", default="partial_snapshot", choices=["complete", "partial_snapshot", "delta_patch"])
    p_mig.add_argument("--target-version", default="0.2.0", choices=["0.2.0", "0.3.0"], help="Target EDX version (0.2.0 or 0.3.0)")
    p_mig.add_argument("--out", help="Write migrated EDX JSON to path")

    p_grv = edx_sub.add_parser("from-groove", help="Convert a GROOVE/RevMan primary-study overlap matrix CSV to EDX v0.2.0")
    p_grv.add_argument("csv_file")
    p_grv.add_argument("--out", help="Write EDX v0.2.0 JSON to path")

    p_ro = edx_sub.add_parser("to-ro-crate", help="Export an RO-Crate 1.1 metadata descriptor for an EDX bundle")
    p_ro.add_argument("edx_file")
    p_ro.add_argument("--out", help="Write ro-crate-metadata.json to path")

    p_as = edx_sub.add_parser("assess", help="Run the canonical 7-question AXIOMA assessment over an EDX bundle")
    p_as.add_argument("edx_file")

    # Group 3: estcheck benchmark <subcommand>
    p_bm = sub.add_parser("benchmark", help="Run EDBench evidence-dependency reasoning benchmarks")
    bm_sub = p_bm.add_subparsers(dest="bm_cmd", required=True)
    p_bm_run = bm_sub.add_parser("run", help="Evaluate all reference baselines on EDBench dev or eval split")
    p_bm_run.add_argument("--split", default="eval", choices=["dev", "eval"])
    p_bm_run.add_argument("--bench-dir", default="benchmarks/edbench-v1")
    p_bm_run.add_argument("--out", help="Write evaluation report JSON to path")

    # Group 4: estcheck ancestry <subcommand>
    p_anc = sub.add_parser("ancestry", help="Resolve transitive AI benchmark and biomedical dataset root ancestors")
    anc_sub = p_anc.add_subparsers(dest="anc_cmd", required=True)
    p_anc_res = anc_sub.add_parser("resolve", help="Resolve one or more benchmark/cohort IDs to transitive root ancestors")
    p_anc_res.add_argument("origin_ids", nargs="+")

    args = parser.parse_args(argv)

    if args.group == "edx":
        if args.edx_cmd == "from-groove":
            from estcheck.sdk import import_groove_matrix_csv

            res = import_groove_matrix_csv(Path(args.csv_file))
            txt = json.dumps(res["edx_bundle"], indent=2) + "\n"
            if args.out:
                Path(args.out).write_text(txt, encoding="utf-8")
            print(json.dumps({"reviews_count": res["reviews_count"], "unique_primary_studies": res["unique_primary_studies"], "cca": res["cca"], "edx_sha256": res["edx_bundle"]["integrity"]["content_sha256"]}, indent=2))
            return 0
        if args.edx_cmd == "validate":
            from estcheck.aletheia.edx import validate_edx_bytes

            res = validate_edx_bytes(Path(args.edx_file).read_bytes())
            print(json.dumps(res, indent=2))
            return 0 if res["ok"] else 1
        doc = json.loads(Path(args.edx_file).read_text(encoding="utf-8"))
        if args.edx_cmd == "migrate":
            from estcheck.aletheia.edx import migrate_to_v03, migrate_v01_to_v02

            migrated = (
                migrate_to_v03(doc, graph_completeness=args.completeness)
                if args.target_version == "0.3.0"
                else migrate_v01_to_v02(doc, graph_completeness=args.completeness)
            )
            txt = json.dumps(migrated, indent=2, ensure_ascii=False) + "\n"
            if args.out:
                Path(args.out).write_text(txt, encoding="utf-8")
            print(txt)
            return 0
        if args.edx_cmd == "to-ro-crate":
            roc = export_ro_crate_metadata(doc, bundle_filename=Path(args.edx_file).name)
            txt = json.dumps(roc, indent=2) + "\n"
            if args.out:
                Path(args.out).write_text(txt, encoding="utf-8")
            print(txt)
            return 0
        if args.edx_cmd == "assess":
            g = import_edx_bundle(doc)
            res = assess_evidence_independence(g)
            print(json.dumps(res, indent=2))
            return 0

    if args.group == "benchmark" and args.bm_cmd == "run":
        bdir = Path(args.bench_dir)
        manifest_path = bdir / "manifest.json"
        is_v2 = False
        if manifest_path.exists():
            try:
                m_doc = json.loads(manifest_path.read_text(encoding="utf-8"))
                if str(m_doc.get("benchmark_version", "")).startswith("2."):
                    is_v2 = True
            except Exception:
                pass
        if is_v2 or "edbench-v2" in str(bdir):
            from estcheck.aletheia.arche.benchmark_v2 import evaluate_edbench_v2

            rep = evaluate_edbench_v2(split=args.split, bench_dir=bdir)
        else:
            from estcheck.aletheia.theorema.benchmark import evaluate_all_baselines

            rep = evaluate_all_baselines(args.bench_dir, split=args.split)
        txt = json.dumps(rep, indent=2) + "\n"
        if args.out:
            Path(args.out).write_text(txt, encoding="utf-8")
        print(txt)
        return 0

    if args.group == "ancestry" and args.anc_cmd == "resolve":
        from estcheck.aletheia.theorema.ancestry import resolve_root_ancestors

        resolved = {oid: resolve_root_ancestors(oid) for oid in args.origin_ids}
        print(json.dumps({"resolved_root_ancestors": resolved}, indent=2))
        return 0

    if args.group == "analyze":
        if args.an_cmd == "doi":
            res = analyze_doi(args.doi, cache_dir=args.cache_dir, offline_only=args.offline)
            if args.out_edx:
                Path(args.out_edx).write_text(json.dumps(res["edx_bundle"], indent=2) + "\n", encoding="utf-8")
            print(json.dumps(res["assessment"], indent=2))
            return 0
        if args.an_cmd == "papers":
            src = Path(args.source)
            if src.exists():
                entries = parse_bibliography_file(src)
            else:
                entries = [{"id": f"doi:{_clean_doi(x)}", "doi": _clean_doi(x)} for x in args.source.split(",") if x.strip()]
            res = analyze_papers(entries, max_papers=args.max_papers, cache_dir=args.cache_dir, offline_only=args.offline)
            if args.out_edx:
                Path(args.out_edx).write_text(json.dumps(res["edx_bundle"], indent=2) + "\n", encoding="utf-8")
            print(json.dumps(res["assessment"], indent=2))
            return 0
        if args.an_cmd == "bib":
            res = analyze_bibliography(args.file, max_papers=args.max_papers, cache_dir=args.cache_dir, offline_only=args.offline)
            if args.out_edx:
                Path(args.out_edx).write_text(json.dumps(res["edx_bundle"], indent=2) + "\n", encoding="utf-8")
            print(json.dumps(res["assessment"], indent=2))
            return 0
        if args.an_cmd == "review":
            res = analyze_systematic_review(args.identifier, cache_dir=args.cache_dir)
            if res.get("ok") and args.out_edx:
                Path(args.out_edx).write_text(json.dumps(res["edx_bundle"], indent=2) + "\n", encoding="utf-8")
            print(json.dumps({k: v for k, v in res.items() if k != "edx_bundle"}, indent=2))
            return 0 if res.get("ok") else 1
        if args.an_cmd == "compare":
            ga = _load_graph_input(args.input_a, offline_only=not args.online, cache_dir=args.cache_dir)
            gb = _load_graph_input(args.input_b, offline_only=not args.online, cache_dir=args.cache_dir)
            print(json.dumps(compare_evidence_collections(ga, gb), indent=2))
            return 0
        if args.an_cmd == "simulate":
            doc = json.loads(Path(args.edx_file).read_text(encoding="utf-8"))
            g = import_edx_bundle(doc)
            weaken: dict[str, float] = {}
            for item in args.weaken:
                fid, val = item.split("=", 1)
                weaken[fid.strip()] = float(val.strip())
            res = simulate_foundation_perturbation(g, remove_foundations=tuple(args.remove), weaken_foundations=weaken)
            print(json.dumps(res, indent=2))
            return 0
        if args.an_cmd == "audit-instruments":
            res = audit_all_instruments()
            txt = json.dumps(res, indent=2) + "\n"
            if args.out:
                Path(args.out).write_text(txt, encoding="utf-8")
            print(txt)
            return 0 if res["crosscheck"]["all_crosschecks_passed"] else 1

    return 2
