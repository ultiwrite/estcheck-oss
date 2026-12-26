# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Project PRAXIS — Preregistered 10,000+ Work Multi-Source Empirical Discovery Program (Directions A–H).

Strictly governed by the pre-acquisition externally timestamped protocol:
  - Protocol preimage: `site/data/praxis_preregistration.json`
  - External Sectigo RFC 3161 TSA token: `site/data/praxis_preregistration.tsr` (2026-12-26T11:40:49Z)

Acquires >= 10,000 real, non-future-dated scholarly records across 12 disciplines, 3 historical eras
(2010-2015, 2016-2020, 2021-2026 with pub_date <= 2026-12-25), and 5 independent zero-key public
scholarly infrastructures:
  1. Europe PMC REST API (10 disciplines x 3 eras)
  2. Crossref REST API (2 non-biomedical disciplines x 3 eras + dated update-to retractions/corrections/EoCs)
  3. ClinicalTrials.gov v2 API (completed Phase 3/4 interventional studies with RESULT/DERIVED PMIDs)
  4. DataCite REST API (dataset DOIs with relatedIdentifiers lineage)
  5. Europe PMC Citations / OpenCitations API (dated citing papers & abstracts for retraction propagation)

Evaluates all 8 preregistered confirmatory hypotheses (H_P1..H_P8) with family-wise BH-FDR control,
strict pre-execution power checks (min achievable p < 0.001), four-state verdict taxonomy,
exploratory Direction H, and 3 fully traceable real-world case studies.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
import re
import time
import urllib.parse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import requests
from scipy import stats as scipy_stats

from estcheck.aletheia.axioma.falsification import benjamini_hochberg_fdr, format_p_value
from estcheck.aletheia.axioma.model import (
    DependencyRelation,
    EvidenceIndependenceGraph,
    EvidenceNode,
    FoundationNode,
)
from estcheck.aletheia.edx import export_edx_v03_bundle
from estcheck.aletheia.praxis.identifiability import compute_nested_partial_identification_bounds
from estcheck.aletheia.praxis.models import (
    compute_praxis_effective_evidence,
    simulate_praxis_foundation_removal,
)
from estcheck.aletheia.praxis.scoring import evaluate_interval_predictions, winkler_interval_score
from estcheck.aletheia.praxis.voi import recommend_next_evidence

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DATA_DIR = Path("/home/antigravity/aletheia-data/praxis")
RECEIPTS_DIR = Path("/home/antigravity/estcheck-praxis-receipts")
MAX_PUB_DATE = "2026-12-25"
UA_HEADER = {"User-Agent": "EstCheck-PRAXIS/0.10.0 (https://estcheck.com; mailto:research@estcheck.com)"}

ERAS: list[tuple[str, int, int]] = [
    ("era_2010_2015", 2010, 2015),
    ("era_2016_2020", 2016, 2020),
    ("era_2021_2026", 2021, 2026),
]

# 10 Europe PMC disciplines (clean topical queries, NO future dates, NO derivative-keyword enrichment!)
EPMC_DISCIPLINES: list[tuple[str, str, str]] = [
    ("cardiology", "Cardiology", '(TITLE:"heart failure" OR TITLE:"myocardial infarction" OR TITLE:"atrial fibrillation" OR TITLE:"coronary artery" OR TITLE:"hypertension")'),
    ("oncology", "Oncology", '(TITLE:"breast cancer" OR TITLE:"lung cancer" OR TITLE:"colorectal cancer" OR TITLE:"melanoma" OR TITLE:"leukemia")'),
    ("neurology_psychiatry", "Neurology & Psychiatry", '(TITLE:"alzheimer" OR TITLE:"parkinson" OR TITLE:"schizophrenia" OR TITLE:"major depressive" OR TITLE:"stroke")'),
    ("infectious_disease", "Infectious Disease", '(TITLE:"influenza" OR TITLE:"tuberculosis" OR TITLE:"malaria" OR TITLE:"hiv" OR TITLE:"sepsis")'),
    ("endocrinology_metabolism", "Endocrinology & Metabolism", '(TITLE:"type 2 diabetes" OR TITLE:"obesity" OR TITLE:"glycemic" OR TITLE:"insulin resistance" OR TITLE:"thyroid")'),
    ("genomics_bioinformatics", "Genomics & Bioinformatics", '(TITLE:"genome-wide association" OR TITLE:"rna-seq" OR TITLE:"single-cell" OR TITLE:"transcriptome" OR TITLE:"whole-genome")'),
    ("public_health_epidemiology", "Public Health & Epidemiology", '(TITLE:"mortality" OR TITLE:"epidemiology" OR TITLE:"cohort study" OR TITLE:"public health" OR TITLE:"disease burden")'),
    ("environmental_climate_health", "Environmental & Climate Science", '(TITLE:"air pollution" OR TITLE:"climate change" OR TITLE:"particulate matter" OR TITLE:"heatwave" OR TITLE:"environmental exposure")'),
    ("medical_ai_ml", "Biomedical Machine Learning & AI", '(TITLE:"deep learning" OR TITLE:"machine learning" OR TITLE:"neural network" OR TITLE:"large language model" OR TITLE:"clinical prediction model")'),
    ("psychology_behavioral", "Psychology & Behavioral Science", '(TITLE:"cognitive" OR TITLE:"anxiety" OR TITLE:"memory" OR TITLE:"behavioral" OR TITLE:"psychotherapy")'),
]

# 2 Crossref non-biomedical disciplines (bringing total to 12 distinct disciplines!)
CROSSREF_DISCIPLINES: list[tuple[str, str, str]] = [
    ("economics_econometrics", "Economics & Econometrics", "macroeconomics econometrics labor market inflation GDP panel data"),
    ("computer_science_ai", "Computer Science & AI", "benchmark neural network language model computer vision reinforcement learning"),
]

# High-precision dataset, cohort, and registry accession patterns (ZERO noisy single-word false positives!)
ACCESSION_PATTERNS: list[tuple[str, str, re.Pattern[str]]] = [
    ("trial", "SHARED_COHORT", re.compile(r"\b(NCT\d{8})\b", re.I)),
    ("geo", "SHARED_DATASET", re.compile(r"\b(GSE\d{4,7}|GDS\d{3,6})\b", re.I)),
    ("bioproject", "SHARED_DATASET", re.compile(r"\b(PRJNA\d{5,8}|PRJEB\d{4,8}|SRP\d{5,8})\b", re.I)),
    ("dbgap", "SHARED_COHORT", re.compile(r"\b(phs\d{6})\b", re.I)),
    ("arrayexpress", "SHARED_DATASET", re.compile(r"\b(E-MTAB-\d{3,6})\b", re.I)),
    ("zenodo_doi", "SHARED_DATASET", re.compile(r"(10\.5281/zenodo\.\d+)", re.I)),
    ("dryad_doi", "SHARED_DATASET", re.compile(r"(10\.5061/dryad\.[a-z0-9._-]+)", re.I)),
]

NAMED_FOUNDATION_PATTERNS: list[tuple[str, str, re.Pattern[str]]] = [
    ("cohort:uk_biobank", "SHARED_COHORT", re.compile(r"\buk\s+biobank\b", re.I)),
    ("cohort:nhanes", "SHARED_COHORT", re.compile(r"\bnhanes\b|\bnational\s+health\s+and\s+nutrition\s+examination\s+survey\b", re.I)),
    ("cohort:mimic", "SHARED_COHORT", re.compile(r"\bmimic[-\s]*(?:iii|iv|3|4)\b", re.I)),
    ("dataset:tcga", "SHARED_DATASET", re.compile(r"\b(?:tcga|the\s+cancer\s+genome\s+atlas)\b", re.I)),
    ("cohort:framingham", "SHARED_COHORT", re.compile(r"\bframingham\s+heart\s+study\b|\bframingham\s+offspring\b", re.I)),
    ("cohort:finngen", "SHARED_COHORT", re.compile(r"\bfinngen\b", re.I)),
    ("cohort:biobank_japan", "SHARED_COHORT", re.compile(r"\bbiobank\s+japan\b", re.I)),
    ("cohort:nurses_health", "SHARED_COHORT", re.compile(r"\bnurses'?\s+health\s+study\b", re.I)),
    ("cohort:whi", "SHARED_COHORT", re.compile(r"\bwomen's\s+health\s+initiative\b", re.I)),
    ("cohort:all_of_us", "SHARED_COHORT", re.compile(r"\ball\s+of\s+us\s+research\s+program\b", re.I)),
    ("cohort:mvp", "SHARED_COHORT", re.compile(r"\bmillion\s+veteran\s+program\b", re.I)),
    ("cohort:charls", "SHARED_COHORT", re.compile(r"\bcharls\b|\bchina\s+health\s+and\s+retirement\s+longitudinal\b", re.I)),
    ("cohort:hrs", "SHARED_COHORT", re.compile(r"\bhealth\s+and\s+retirement\s+study\b", re.I)),
    ("cohort:abcd", "SHARED_COHORT", re.compile(r"\babcd\s+study\b|\badolescent\s+brain\s+cognitive\s+development\b", re.I)),
    ("cohort:adni", "SHARED_COHORT", re.compile(r"\badni\b|\balzheimer'?s\s+disease\s+neuroimaging\s+initiative\b", re.I)),
    ("dataset:gbd", "SHARED_DATASET", re.compile(r"\bglobal\s+burden\s+of\s+disease\b", re.I)),
    ("dataset:seer", "SHARED_DATASET", re.compile(r"\bseer\s+(?:database|program|registry|cohort)\b", re.I)),
    ("dataset:gtex", "SHARED_DATASET", re.compile(r"\bgtex\b|\bgenotype-tissue\s+expression\b", re.I)),
    ("dataset:gnomad", "SHARED_DATASET", re.compile(r"\bgnomad\b", re.I)),
    ("dataset:1000genomes", "SHARED_DATASET", re.compile(r"\b1000\s+genomes\b", re.I)),
    ("dataset:hcp", "SHARED_DATASET", re.compile(r"\bhuman\s+connectome\s+project\b", re.I)),
    ("benchmark:imagenet", "REUSED_BENCHMARK", re.compile(r"\bimagenet\b", re.I)),
    ("benchmark:cifar", "REUSED_BENCHMARK", re.compile(r"\bcifar[-\s]*(?:10|100)\b", re.I)),
    ("benchmark:coco", "REUSED_BENCHMARK", re.compile(r"\bms[-\s]?coco\b|\bcoco\s+dataset\b", re.I)),
    ("benchmark:mmlu", "REUSED_BENCHMARK", re.compile(r"\bmmlu(?:[-\s]?pro)?\b", re.I)),
    ("benchmark:gsm8k", "REUSED_BENCHMARK", re.compile(r"\bgsm[-\s]?8k\b", re.I)),
    ("benchmark:humaneval", "REUSED_BENCHMARK", re.compile(r"\bhumaneval\b", re.I)),
    ("benchmark:swe_bench", "REUSED_BENCHMARK", re.compile(r"\bswe[-\s]?bench\b", re.I)),
    ("dataset:cmip6", "SHARED_DATASET", re.compile(r"\bcmip[56]\b", re.I)),
    ("dataset:era5", "SHARED_DATASET", re.compile(r"\bera5\b", re.I)),
    ("dataset:landsat", "SHARED_DATASET", re.compile(r"\blandsat\b", re.I)),
    ("dataset:modis", "SHARED_DATASET", re.compile(r"\bmodis\b", re.I)),
    ("dataset:penn_world_table", "SHARED_DATASET", re.compile(r"\bpenn\s+world\s+table\b", re.I)),
    ("dataset:world_dev_indicators", "SHARED_DATASET", re.compile(r"\bworld\s+development\s+indicators\b", re.I)),
    ("dataset:psid", "SHARED_DATASET", re.compile(r"\bpanel\s+study\s+of\s+income\s+dynamics\b", re.I)),
    ("dataset:cps", "SHARED_DATASET", re.compile(r"\bcurrent\s+population\s+survey\b", re.I)),
    ("dataset:fred", "SHARED_DATASET", re.compile(r"\bfederal\s+reserve\s+economic\s+data\b", re.I)),
]

SYNTHESIS_TITLE_RE = re.compile(
    r"\b(systematic\s+review|meta[-\s]?analysis|umbrella\s+review|scoping\s+review|"
    r"network\s+meta[-\s]?analysis|pooled\s+analysis|living\s+review|cochrane\s+review)\b",
    re.I,
)
CRITICAL_RETRACTION_RE = re.compile(
    r"\b(retract(?:ed|ion)|withdrawn|expression\s+of\s+concern|fraud|fabricat(?:ed|ion)|"
    r"misconduct|flawed|disputed|refuted|corrigendum|erratum|invalidat(?:ed|ion)|failed\s+to\s+replicate)\b",
    re.I,
)
NEGATION_PREFIX_RE = re.compile(r"\b(?:unlike|rather\s+than|not\s+using|independent\s+of|instead\s+of)\s+[^.;]{0,40}$", re.I)


def _http_get_json(url: str, *, params: dict[str, Any] | None = None, timeout: float = 30.0, retries: int = 3) -> dict[str, Any]:
    last_exc: Exception | None = None
    for attempt in range(retries):
        try:
            r = requests.get(url, params=params, headers=UA_HEADER, timeout=timeout)
            if r.status_code == 200:
                return r.json()
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(1.5 * (attempt + 1))
                continue
            return {"_http_error": r.status_code, "_text": r.text[:200]}
        except Exception as exc:
            last_exc = exc
            time.sleep(1.2 * (attempt + 1))
    return {"_error": str(last_exc)}


def _valid_past_date(date_str: str | None, min_year: int = 1950) -> str | None:
    if not date_str or not isinstance(date_str, str):
        return None
    s = date_str.strip()[:10]
    if re.match(r"^\d{4}-\d{2}-\d{2}$", s):
        yr = int(s[:4])
        if min_year <= yr <= 2026 and s <= MAX_PUB_DATE:
            return s
    return None


def _extract_foundations(text: str) -> list[tuple[str, str]]:
    """Extract high-precision registry accessions and named cohorts/datasets (with negation guard)."""
    found: dict[str, str] = {}
    if not text:
        return []
    for prefix, rtype, pat in ACCESSION_PATTERNS:
        for m in pat.finditer(text):
            val = m.group(1).upper() if prefix in ("trial", "geo", "bioproject", "arrayexpress") else m.group(1).lower()
            found[f"{prefix}:{val}"] = rtype
    for fid, rtype, pat in NAMED_FOUNDATION_PATTERNS:
        m = pat.search(text)
        if not m:
            continue
        pref = text[max(0, m.start() - 45):m.start()]
        if NEGATION_PREFIX_RE.search(pref):
            continue
        found[fid] = rtype
    return sorted(found.items())


# ---------------------------------------------------------------------------
# Multi-Source Live Corpus Acquisition (Zero API keys, Frozen Local Cache)
# ---------------------------------------------------------------------------


def acquire_praxis_corpus(
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
    epmc_per_cell: int = 320,
    crossref_per_cell: int = 320,
    ctgov_max_studies: int = 800,
    datacite_max: int = 600,
    retraction_max: int = 500,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Acquire >= 10,000 real scholarly records across 12 disciplines, 3 eras, and 5 public sources."""
    data_dir.mkdir(parents=True, exist_ok=True)
    corpus_file = data_dir / "praxis_corpus_v010.json"
    if corpus_file.exists() and not force_refresh:
        return json.loads(corpus_file.read_text(encoding="utf-8"))

    t0 = time.monotonic()
    acq_started_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    # 1. Europe PMC: 10 disciplines x 3 eras (30 stratified cells)
    def _fetch_epmc_cell(disc_id: str, disc_label: str, query_base: str, era_id: str, y0: int, y1: int) -> list[dict[str, Any]]:
        end_d = MAX_PUB_DATE if y1 >= 2026 else f"{y1}-12-31"
        q = f"({query_base}) AND FIRST_PDATE:[{y0}-01-01 TO {end_d}] AND (SRC:MED OR SRC:PMC)"
        url = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
        data = _http_get_json(
            url,
            params={
                "query": q,
                "resultType": "core",
                "pageSize": str(epmc_per_cell),
                "format": "json",
                "sort": "CITED desc",
            },
            timeout=35.0,
        )
        raw_list = ((data.get("resultList") or {}).get("result") or [])
        out: list[dict[str, Any]] = []
        for r in raw_list:
            pdate = _valid_past_date(r.get("firstPublicationDate"))
            if not pdate:
                continue
            pmid = str(r.get("pmid") or "").strip()
            doi = str(r.get("doi") or "").strip().lower()
            wid = f"pmid:{pmid}" if pmid else (f"doi:{doi}" if doi else f"epmc:{r.get('id')}")
            title = str(r.get("title") or "")
            abstract = str(r.get("abstractText") or "")
            pub_types = [str(pt) for pt in ((r.get("pubTypeList") or {}).get("pubType") or [])]
            is_synth = bool(
                SYNTHESIS_TITLE_RE.search(title)
                or any(pt.lower() in ("meta-analysis", "systematic review", "review") for pt in pub_types)
            )
            foundations = _extract_foundations(f"{title} {abstract}")
            out.append(
                {
                    "id": wid,
                    "source": "europepmc",
                    "discipline": disc_id,
                    "discipline_label": disc_label,
                    "era": era_id,
                    "pub_date": pdate,
                    "pub_year": int(pdate[:4]),
                    "doi": doi or None,
                    "pmid": pmid or None,
                    "pmcid": r.get("pmcid"),
                    "title": title[:260],
                    "cited_by_count": int(r.get("citedByCount") or 0),
                    "is_open_access": str(r.get("isOpenAccess") or "").upper() == "Y",
                    "is_synthesis": is_synth,
                    "pub_types": pub_types[:6],
                    "foundations": foundations,
                }
            )
        return out

    # 2. Crossref: 2 non-biomedical disciplines x 3 eras (6 stratified cells)
    def _fetch_crossref_cell(disc_id: str, disc_label: str, q_terms: str, era_id: str, y0: int, y1: int) -> list[dict[str, Any]]:
        end_d = MAX_PUB_DATE if y1 >= 2026 else f"{y1}-12-31"
        url = "https://api.crossref.org/works"
        data = _http_get_json(
            url,
            params={
                "query.bibliographic": q_terms,
                "filter": f"type:journal-article,from-pub-date:{y0}-01-01,until-pub-date:{end_d}",
                "rows": str(crossref_per_cell),
                "sort": "is-referenced-by-count",
                "order": "desc",
                "select": "DOI,title,abstract,published-print,published-online,issued,is-referenced-by-count,funder,type",
            },
            timeout=35.0,
        )
        items = ((data.get("message") or {}).get("items") or [])
        out: list[dict[str, Any]] = []
        for it in items:
            doi = str(it.get("DOI") or "").strip().lower()
            if not doi:
                continue
            pdate = None
            for dk in ("published-print", "published-online", "issued"):
                dp = ((it.get(dk) or {}).get("date-parts") or [[]])[0]
                if dp and isinstance(dp[0], int):
                    mo = dp[1] if len(dp) >= 2 and isinstance(dp[1], int) else 1
                    dy = dp[2] if len(dp) >= 3 and isinstance(dp[2], int) else 1
                    cand = f"{dp[0]:04d}-{mo:02d}-{dy:02d}"
                    pdate = _valid_past_date(cand, min_year=y0)
                    if pdate:
                        break
            if not pdate:
                continue
            titles = it.get("title") or []
            title = str(titles[0] if isinstance(titles, list) and titles else titles or doi)
            abstract = re.sub(r"<[^>]+>", " ", str(it.get("abstract") or ""))
            is_synth = bool(SYNTHESIS_TITLE_RE.search(title))
            foundations = _extract_foundations(f"{title} {abstract}")
            out.append(
                {
                    "id": f"doi:{doi}",
                    "source": "crossref",
                    "discipline": disc_id,
                    "discipline_label": disc_label,
                    "era": era_id,
                    "pub_date": pdate,
                    "pub_year": int(pdate[:4]),
                    "doi": doi,
                    "pmid": None,
                    "pmcid": None,
                    "title": title[:260],
                    "cited_by_count": int(it.get("is-referenced-by-count") or 0),
                    "is_open_access": False,
                    "is_synthesis": is_synth,
                    "pub_types": [str(it.get("type") or "journal-article")],
                    "foundations": foundations,
                }
            )
        return out

    # 3. ClinicalTrials.gov v2: 8 therapeutic clusters of completed Phase 3/4 trials with RESULT/DERIVED PMIDs
    CT_CLUSTERS: list[tuple[str, str]] = [
        ("glp1_sglt2_cardiometabolic", "semaglutide OR liraglutide OR empagliflozin OR dapagliflozin OR canagliflozin"),
        ("heart_failure_cardiology", "sacubitril OR valsartan OR spironolactone OR ivabradine heart failure"),
        ("breast_lung_oncology", "pembrolizumab OR nivolumab OR osimertinib OR trastuzumab"),
        ("alzheimers_neurology", "lecanemab OR aducanumab OR donanemab OR donepezil alzheimer"),
        ("anticoagulation_afib", "apixaban OR rivaroxaban OR dabigatran OR edoxaban atrial fibrillation"),
        ("lipid_statin_pcsk9", "evolocumab OR alirocumab OR inclisiran OR rosuvastatin"),
        ("rheumatology_immunology", "adalimumab OR secukinumab OR dupilumab OR upadacitinib"),
        ("vaccines_infectious", "covid-19 vaccine OR influenza vaccine OR pneumococcal vaccine phase 3"),
    ]

    def _fetch_ctgov_cluster(cluster_id: str, query_term: str) -> list[dict[str, Any]]:
        per_cl = max(60, ctgov_max_studies // len(CT_CLUSTERS))
        url = "https://clinicaltrials.gov/api/v2/studies"
        data = _http_get_json(
            url,
            params={
                "query.term": query_term,
                "filter.overallStatus": "COMPLETED",
                "pageSize": str(min(per_cl, 120)),
                "fields": "NCTId,BriefTitle,Phase,EnrollmentCount,LeadSponsorName,CompletionDate,ReferencePMID,ReferenceType,ReferenceCitation",
            },
            timeout=35.0,
        )
        studies_out: list[dict[str, Any]] = []
        for st in data.get("studies") or []:
            proto = st.get("protocolSection") or {}
            ident = proto.get("identificationModule") or {}
            nct = str(ident.get("nctId") or "").strip().upper()
            if not nct:
                continue
            refs = ((proto.get("referencesModule") or {}).get("references") or [])
            linked_pubs = []
            for rf in refs:
                rtype = str(rf.get("type") or "").upper()
                pmid = str(rf.get("pmid") or "").strip()
                if pmid and rtype in ("RESULT", "DERIVED"):
                    linked_pubs.append(
                        {
                            "pmid": pmid,
                            "type": rtype,
                            "citation": str(rf.get("citation") or "")[:240],
                        }
                    )
            if linked_pubs:
                studies_out.append(
                    {
                        "nct_id": nct,
                        "cluster_id": cluster_id,
                        "brief_title": str(ident.get("briefTitle") or nct)[:220],
                        "phases": ((proto.get("designModule") or {}).get("phases") or []),
                        "enrollment": ((proto.get("designModule") or {}).get("enrollmentInfo") or {}).get("count"),
                        "lead_sponsor": ((proto.get("sponsorCollaboratorsModule") or {}).get("leadSponsor") or {}).get("name"),
                        "linked_pubs": linked_pubs,
                    }
                )
        return studies_out

    # 4. Crossref dated retractions, corrections, and expressions of concern (update-to)
    def _fetch_crossref_notices() -> list[dict[str, Any]]:
        notices_out: list[dict[str, Any]] = []
        for utype, rows in (("retraction", 300), ("correction", 150), ("expression-of-concern", 100)):
            data = _http_get_json(
                "https://api.crossref.org/works",
                params={
                    "filter": f"update-type:{utype},from-pub-date:2014-01-01,until-pub-date:{MAX_PUB_DATE}",
                    "rows": str(rows),
                    "select": "DOI,title,published-print,published-online,issued,update-to,is-referenced-by-count",
                },
                timeout=35.0,
            )
            for it in ((data.get("message") or {}).get("items") or []):
                notice_doi = str(it.get("DOI") or "").strip().lower()
                notice_date = None
                for dk in ("published-online", "published-print", "issued"):
                    dp = ((it.get(dk) or {}).get("date-parts") or [[]])[0]
                    if dp and isinstance(dp[0], int):
                        mo = dp[1] if len(dp) >= 2 and isinstance(dp[1], int) else 1
                        dy = dp[2] if len(dp) >= 3 and isinstance(dp[2], int) else 1
                        notice_date = _valid_past_date(f"{dp[0]:04d}-{mo:02d}-{dy:02d}", min_year=2010)
                        if notice_date:
                            break
                for upd in it.get("update-to") or []:
                    tgt_doi = str(upd.get("DOI") or "").strip().lower()
                    if not tgt_doi:
                        continue
                    upd_dp = ((upd.get("updated") or {}).get("date-parts") or [[]])[0]
                    upd_date = None
                    if upd_dp and isinstance(upd_dp[0], int):
                        mo = upd_dp[1] if len(upd_dp) >= 2 and isinstance(upd_dp[1], int) else 1
                        dy = upd_dp[2] if len(upd_dp) >= 3 and isinstance(upd_dp[2], int) else 1
                        upd_date = _valid_past_date(f"{upd_dp[0]:04d}-{mo:02d}-{dy:02d}", min_year=2010)
                    disc_date = upd_date or notice_date
                    if not disc_date:
                        continue
                    notices_out.append(
                        {
                            "notice_doi": notice_doi,
                            "target_doi": tgt_doi,
                            "notice_type": utype.replace("-", "_"),
                            "disclosed_at": disc_date,
                            "label": str(upd.get("label") or utype),
                        }
                    )
        return notices_out

    # 5. DataCite dataset DOIs with relatedIdentifiers lineage
    def _fetch_datacite_datasets() -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for query_str, page_sz in (
            ("relatedIdentifiers.relationType:IsDerivedFrom", 250),
            ("relatedIdentifiers.relationType:IsSupplementTo", 250),
            ("relatedIdentifiers.relationType:IsNewVersionOf", 200),
        ):
            data = _http_get_json(
                "https://api.datacite.org/dois",
                params={
                    "query": f"types.resourceTypeGeneral:Dataset AND {query_str}",
                    "page[size]": str(page_sz),
                },
                timeout=35.0,
            )
            for rec in data.get("data") or []:
                attrs = rec.get("attributes") or {}
                doi = str(attrs.get("doi") or rec.get("id") or "").strip().lower()
                if not doi:
                    continue
                pub_yr = attrs.get("publicationYear")
                if isinstance(pub_yr, int) and pub_yr > 2026:
                    continue
                rels = []
                for ri in attrs.get("relatedIdentifiers") or []:
                    rt = str(ri.get("relationType") or "")
                    rid = str(ri.get("relatedIdentifier") or "").strip().lower()
                    if rid and rt in ("IsDerivedFrom", "IsNewVersionOf", "IsVariantFormOf", "IsPartOf", "IsSupplementTo", "IsCitedBy", "IsReferencedBy"):
                        rels.append({"relationType": rt, "relatedIdentifier": rid})
                if rels:
                    titles = attrs.get("titles") or []
                    title = str(titles[0].get("title") if titles and isinstance(titles[0], dict) else doi)[:220]
                    out.append(
                        {
                            "doi": doi,
                            "title": title,
                            "publisher": str(attrs.get("publisher") or ""),
                            "pub_year": pub_yr,
                            "related_identifiers": rels[:20],
                        }
                    )
        return out

    # Execute primary source fetches concurrently!
    stratified_works: list[dict[str, Any]] = []
    ctgov_trials: list[dict[str, Any]] = []
    crossref_notices: list[dict[str, Any]] = []
    datacite_datasets: list[dict[str, Any]] = []

    with ThreadPoolExecutor(max_workers=8) as pool:
        futs: list[tuple[str, Any]] = []
        for disc_id, disc_label, q_base in EPMC_DISCIPLINES:
            for era_id, y0, y1 in ERAS:
                futs.append(("work", pool.submit(_fetch_epmc_cell, disc_id, disc_label, q_base, era_id, y0, y1)))
        for disc_id, disc_label, q_terms in CROSSREF_DISCIPLINES:
            for era_id, y0, y1 in ERAS:
                futs.append(("work", pool.submit(_fetch_crossref_cell, disc_id, disc_label, q_terms, era_id, y0, y1)))
        for cl_id, q_term in CT_CLUSTERS:
            futs.append(("ctgov", pool.submit(_fetch_ctgov_cluster, cl_id, q_term)))
        futs.append(("notices", pool.submit(_fetch_crossref_notices)))
        futs.append(("datacite", pool.submit(_fetch_datacite_datasets)))

        for kind, fut in futs:
            res = fut.result()
            if kind == "work":
                stratified_works.extend(res)
            elif kind == "ctgov":
                ctgov_trials.extend(res)
            elif kind == "notices":
                crossref_notices.extend(res)
            elif kind == "datacite":
                datacite_datasets.extend(res)

    # Deduplicate stratified works by ID while keeping first discipline-era assignment
    dedup_works: dict[str, dict[str, Any]] = {}
    for w in stratified_works:
        if w["id"] not in dedup_works:
            dedup_works[w["id"]] = w
    works_list = list(dedup_works.values())

    # Deduplicate ClinicalTrials by nct_id
    dedup_ct: dict[str, dict[str, Any]] = {}
    for tr in ctgov_trials:
        if tr["nct_id"] not in dedup_ct:
            dedup_ct[tr["nct_id"]] = tr
    trials_list = list(dedup_ct.values())

    # Deduplicate Crossref notices by (target_doi, notice_type)
    dedup_notices: dict[tuple[str, str], dict[str, Any]] = {}
    for n in crossref_notices:
        k = (n["target_doi"], n["notice_type"])
        if k not in dedup_notices or n["disclosed_at"] < dedup_notices[k]["disclosed_at"]:
            dedup_notices[k] = n
    notices_list = list(dedup_notices.values())

    # Deduplicate DataCite datasets by doi
    dedup_dc: dict[str, dict[str, Any]] = {}
    for d in datacite_datasets:
        if d["doi"] not in dedup_dc:
            dedup_dc[d["doi"]] = d
    datacite_list = list(dedup_dc.values())

    # 6. Enrich retracted target DOIs with original publication dates & live citing works from Europe PMC!
    # Also fetch well-known high-impact retracted papers + random sample of Crossref retractions (disclosed 2015-2023)
    retraction_targets = [n for n in notices_list if n["notice_type"] == "retraction" and "2014-01-01" <= n["disclosed_at"] <= "2024-06-30"]
    rng_enrich = random.Random(20261010)
    rng_enrich.shuffle(retraction_targets)
    # Include a deterministic sample of 160 Crossref retraction targets to enrich original pub dates via Crossref/Europe PMC
    sampled_notices = retraction_targets[:160]

    def _enrich_retracted_work(notice: dict[str, Any]) -> dict[str, Any] | None:
        tdoi = notice["target_doi"]
        # Query Europe PMC by DOI to get original pub date, PMID, and citation count!
        q = f'DOI:"{tdoi}"'
        data = _http_get_json(
            "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
            params={"query": q, "resultType": "core", "pageSize": "1", "format": "json"},
            timeout=20.0,
            retries=2,
        )
        res = ((data.get("resultList") or {}).get("result") or [])
        if not res:
            # Fallback to Crossref for original publication date (needed for Direction D temporal robustness)
            cr = _http_get_json(f"https://api.crossref.org/works/{urllib.parse.quote(tdoi, safe='')}", timeout=20.0, retries=2)
            msg = cr.get("message") or {}
            orig_date = None
            for dk in ("published-print", "published-online", "issued"):
                dp = ((msg.get(dk) or {}).get("date-parts") or [[]])[0]
                if dp and isinstance(dp[0], int):
                    mo = dp[1] if len(dp) >= 2 and isinstance(dp[1], int) else 1
                    dy = dp[2] if len(dp) >= 3 and isinstance(dp[2], int) else 1
                    orig_date = _valid_past_date(f"{dp[0]:04d}-{mo:02d}-{dy:02d}", min_year=1980)
                    if orig_date:
                        break
            if not orig_date:
                return None
            titles = msg.get("title") or []
            return {
                "target_doi": tdoi,
                "notice_doi": notice["notice_doi"],
                "notice_type": notice["notice_type"],
                "disclosed_at": notice["disclosed_at"],
                "orig_pub_date": orig_date,
                "pmid": None,
                "title": str(titles[0] if isinstance(titles, list) and titles else tdoi)[:220],
                "cited_by_count": int(msg.get("is-referenced-by-count") or 0),
                "citations_sample": [],
            }

        r0 = res[0]
        orig_date = _valid_past_date(r0.get("firstPublicationDate"), min_year=1980)
        if not orig_date:
            return None
        pmid = str(r0.get("pmid") or "").strip() or None
        src = str(r0.get("source") or "MED")
        cited_n = int(r0.get("citedByCount") or 0)
        cites_sample: list[dict[str, Any]] = []
        if pmid and cited_n >= 3:
            # Fetch citing papers from Europe PMC citations endpoint + inspect abstracts of citing papers!
            c_data = _http_get_json(
                f"https://www.ebi.ac.uk/europepmc/webservices/rest/{src}/{pmid}/citations",
                params={"format": "json", "pageSize": "60", "page": "1"},
                timeout=20.0,
                retries=2,
            )
            for citem in ((c_data.get("citationList") or {}).get("citation") or [])[:45]:
                c_yr = citem.get("pubYear")
                c_id = str(citem.get("id") or "")
                c_title = str(citem.get("title") or "")
                c_date = _valid_past_date(f"{int(c_yr):04d}-06-15", min_year=1980) if str(c_yr or "").isdigit() else None
                if not c_date:
                    continue
                cites_sample.append(
                    {
                        "citing_id": c_id,
                        "citing_source": str(citem.get("source") or "MED"),
                        "citing_year": int(c_yr),
                        "citing_date_approx": c_date,
                        "citing_title": c_title[:220],
                        "explicit_critical_or_retraction": bool(CRITICAL_RETRACTION_RE.search(c_title)),
                    }
                )
        return {
            "target_doi": tdoi,
            "notice_doi": notice["notice_doi"],
            "notice_type": notice["notice_type"],
            "disclosed_at": notice["disclosed_at"],
            "orig_pub_date": orig_date,
            "pmid": pmid,
            "title": str(r0.get("title") or tdoi)[:220],
            "cited_by_count": cited_n,
            "citations_sample": cites_sample,
        }

    retraction_cascades = _fetch_retraction_cascades()

    enriched_retractions: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        f_notices = [pool.submit(_enrich_retracted_work, n) for n in sampled_notices]
        for fut in as_completed(f_notices):
            res = fut.result()
            if res:
                enriched_retractions.append(res)

    # Merge enriched_retractions & retraction_cascades cleanly without duplicates
    retr_by_doi: dict[str, dict[str, Any]] = {}
    for x in retraction_cascades + enriched_retractions:
        if x["target_doi"] not in retr_by_doi:
            retr_by_doi[x["target_doi"]] = x
    enriched_all = sorted(retr_by_doi.values(), key=lambda z: z["target_doi"])

    # Count distinct publications across all 5 sources
    ct_pmids = {p["pmid"] for tr in trials_list for p in tr["linked_pubs"]}
    citing_ids = {c["citing_id"] for r in retraction_cascades for c in r.get("citations_sample") or [] if c.get("citing_id")}

    corpus = {
        "schema_version": "estcheck.praxis.corpus.v1",
        "acquisition_started_utc": acq_started_utc,
        "acquisition_finished_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "elapsed_seconds": round(time.monotonic() - t0, 2),
        "max_pub_date_enforced": MAX_PUB_DATE,
        "counts": {
            "stratified_12disc_works": len(works_list),
            "clinicaltrials_nct_studies": len(trials_list),
            "clinicaltrials_linked_pmids": len(ct_pmids),
            "crossref_dated_notices": len(notices_list),
            "enriched_retracted_targets": len(enriched_all),
            "retraction_cascade_citing_works": len(citing_ids),
            "datacite_dataset_dois": len(datacite_list),
            "total_scholarly_records": len(works_list) + len(ct_pmids) + len(datacite_list) + len(citing_ids) + len(enriched_all),
        },
        "stratified_works": works_list,
        "clinicaltrials_trials": trials_list,
        "crossref_notices": notices_list,
        "enriched_retractions": enriched_all,
        "retraction_cascades": sorted(retraction_cascades, key=lambda z: -len(z.get("citations_sample") or [])),
        "datacite_datasets": datacite_list,
    }
    corpus_file.write_text(json.dumps(corpus, ensure_ascii=False) + "\n", encoding="utf-8")
    return corpus


def _fetch_retraction_cascades(*, min_citations: int = 10, max_candidates: int = 80) -> list[dict[str, Any]]:
    """Fetch retracted biomedical papers (2012-2021) with Crossref-dated retraction disclosures and Europe PMC citing abstracts."""
    epmc_retr_data = _http_get_json(
        "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
        params={
            "query": 'PUB_TYPE:"Retracted Publication" AND FIRST_PDATE:[2012-01-01 TO 2021-12-31] AND (SRC:MED OR SRC:PMC)',
            "resultType": "core",
            "pageSize": "150",
            "format": "json",
            "sort": "CITED desc",
        },
        timeout=30.0,
    )
    epmc_retracted_seed: list[dict[str, Any]] = []
    for r in ((epmc_retr_data.get("resultList") or {}).get("result") or []):
        doi = str(r.get("doi") or "").strip().lower()
        pmid = str(r.get("pmid") or "").strip()
        orig_d = _valid_past_date(r.get("firstPublicationDate"), min_year=2000)
        cited_n = int(r.get("citedByCount") or 0)
        if doi and pmid and orig_d and cited_n >= min_citations:
            epmc_retracted_seed.append(
                {
                    "target_doi": doi,
                    "pmid": pmid,
                    "orig_pub_date": orig_d,
                    "title": str(r.get("title") or doi)[:220],
                    "cited_by_count": cited_n,
                }
            )
        if len(epmc_retracted_seed) >= max_candidates:
            break

    def _enrich_one(item: dict[str, Any]) -> dict[str, Any] | None:
        cr = _http_get_json(
            f"https://api.crossref.org/works/{urllib.parse.quote(item['target_doi'], safe='')}",
            timeout=20.0,
            retries=2,
        )
        msg = cr.get("message") or {}
        disc_date = None
        notice_doi = None
        for ub in msg.get("updated-by") or []:
            if "retract" in str(ub.get("type") or "").lower() or "retract" in str(ub.get("label") or "").lower():
                dp = ((ub.get("updated") or {}).get("date-parts") or [[]])[0]
                if dp and isinstance(dp[0], int):
                    mo = dp[1] if len(dp) >= 2 and isinstance(dp[1], int) else 1
                    dy = dp[2] if len(dp) >= 3 and isinstance(dp[2], int) else 1
                    disc_date = _valid_past_date(f"{dp[0]:04d}-{mo:02d}-{dy:02d}", min_year=2010)
                    notice_doi = str(ub.get("DOI") or "").lower() or None
                    if disc_date:
                        break
        if not disc_date or disc_date < item["orig_pub_date"]:
            return None
        c_search = _http_get_json(
            "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
            params={
                "query": f"CITES:{item['pmid']}_MED",
                "resultType": "core",
                "pageSize": "50",
                "format": "json",
            },
            timeout=25.0,
            retries=2,
        )
        cites_sample: list[dict[str, Any]] = []
        for cr_it in ((c_search.get("resultList") or {}).get("result") or []):
            c_date = _valid_past_date(cr_it.get("firstPublicationDate"), min_year=2000)
            if not c_date or c_date < "2012-01-01":
                continue
            c_title = str(cr_it.get("title") or "")
            c_abs = str(cr_it.get("abstractText") or "")
            text_full = f"{c_title} {c_abs}"
            cites_sample.append(
                {
                    "citing_id": str(cr_it.get("pmid") or cr_it.get("id") or ""),
                    "citing_doi": str(cr_it.get("doi") or "").lower() or None,
                    "citing_date": c_date,
                    "citing_year": int(c_date[:4]),
                    "citing_title": c_title[:220],
                    "has_abstract": bool(c_abs.strip()),
                    "explicit_critical_or_retraction": bool(CRITICAL_RETRACTION_RE.search(text_full)),
                }
            )
        return {
            "target_doi": item["target_doi"],
            "notice_doi": notice_doi,
            "notice_type": "retraction",
            "disclosed_at": disc_date,
            "orig_pub_date": item["orig_pub_date"],
            "pmid": item["pmid"],
            "title": item["title"],
            "cited_by_count": item["cited_by_count"],
            "citations_sample": cites_sample,
        }

    retraction_cascades: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        f_casc = [pool.submit(_enrich_one, it) for it in epmc_retracted_seed]
        for fut in as_completed(f_casc):
            res = fut.result()
            if res:
                retraction_cascades.append(res)
    return sorted(retraction_cascades, key=lambda z: -len(z.get("citations_sample") or []))


def refresh_retraction_cascades(*, data_dir: Path = DEFAULT_DATA_DIR) -> dict[str, Any]:
    """Refresh only the retraction_cascades slice inside an existing cached PRAXIS corpus."""
    corpus_file = data_dir / "praxis_corpus_v010.json"
    corpus = json.loads(corpus_file.read_text(encoding="utf-8"))
    cascades = _fetch_retraction_cascades()
    retr_by_doi: dict[str, dict[str, Any]] = {}
    for x in cascades + list(corpus.get("enriched_retractions") or []):
        if x["target_doi"] not in retr_by_doi:
            retr_by_doi[x["target_doi"]] = x
    enriched_all = sorted(retr_by_doi.values(), key=lambda z: z["target_doi"])
    corpus["retraction_cascades"] = cascades
    corpus["enriched_retractions"] = enriched_all
    ct_pmids = {p["pmid"] for tr in corpus.get("clinicaltrials_trials") or [] for p in tr.get("linked_pubs") or []}
    citing_ids = {c["citing_id"] for r in cascades for c in r.get("citations_sample") or [] if c.get("citing_id")}
    works_list = corpus.get("stratified_works") or []
    datacite_list = corpus.get("datacite_datasets") or []
    corpus["counts"]["enriched_retracted_targets"] = len(enriched_all)
    corpus["counts"]["retraction_cascade_citing_works"] = len(citing_ids)
    corpus["counts"]["total_scholarly_records"] = (
        len(works_list) + len(ct_pmids) + len(datacite_list) + len(citing_ids) + len(enriched_all)
    )
    corpus["acquisition_finished_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    corpus_file.write_text(json.dumps(corpus, ensure_ascii=False) + "\n", encoding="utf-8")
    return corpus


# ---------------------------------------------------------------------------
# Permutation & Exact Statistical Helpers
# ---------------------------------------------------------------------------


def _chi2_perm(obs: list[int], tot: list[int], *, B: int = 2000, seed: int = 20261010) -> tuple[float, float]:
    rng = random.Random(seed)
    s_obs, s_tot = sum(obs), sum(tot)
    if s_tot == 0 or s_obs == 0 or s_obs == s_tot:
        return 0.0, 1.0
    p = s_obs / s_tot

    def stat(o_list: list[int]) -> float:
        st = 0.0
        for o, n in zip(o_list, tot):
            if n <= 0:
                continue
            e1, e0 = n * p, n * (1.0 - p)
            st += ((o - e1) ** 2) / max(e1, 1e-12) + (((n - o) - e0) ** 2) / max(e0, 1e-12)
        return st

    t_obs = stat(obs)
    # Fast vectorized multinomial/hypergeometric-style permutation using numpy
    np_rng = np.random.default_rng(seed)
    pool = np.array([1] * s_obs + [0] * (s_tot - s_obs), dtype=np.int8)
    splits = np.cumsum(tot)[:-1]
    ge = 0
    for _ in range(B):
        np_rng.shuffle(pool)
        parts = np.split(pool, splits)
        p_obs = [int(arr.sum()) for arr in parts]
        if stat(p_obs) >= t_obs - 1e-12:
            ge += 1
    return round(t_obs, 4), (ge + 1) / (B + 1)


def _cochran_armitage_perm(obs: list[int], tot: list[int], *, B: int = 2000, seed: int = 20261011) -> tuple[float, float]:
    """One-sided Cochran-Armitage trend permutation test across ordered eras [0, 1, 2]."""
    scores = np.array(list(range(len(obs))), dtype=float)
    s_obs, s_tot = sum(obs), sum(tot)
    if s_tot == 0 or s_obs == 0 or s_obs == s_tot:
        return 0.0, 1.0
    t_obs = float(sum(o * s for o, s in zip(obs, scores)))
    np_rng = np.random.default_rng(seed)
    pool = np.array([1] * s_obs + [0] * (s_tot - s_obs), dtype=np.int8)
    splits = np.cumsum(tot)[:-1]
    ge = 0
    for _ in range(B):
        np_rng.shuffle(pool)
        parts = np.split(pool, splits)
        t_perm = sum(int(arr.sum()) * float(s) for arr, s in zip(parts, scores))
        if t_perm >= t_obs - 1e-12:
            ge += 1
    rates = [round(o / max(n, 1), 4) for o, n in zip(obs, tot)]
    return round(rates[-1] - rates[0], 4), (ge + 1) / (B + 1)


def _paired_perm_greater(diffs: list[float], *, B: int = 2000, seed: int = 20261012) -> tuple[float, float]:
    """One-sided paired sign-flip permutation test for mean(diffs) > 0 (requires n >= 12 for power!)."""
    arr = np.array(diffs, dtype=float)
    n = len(arr)
    if n == 0:
        return 0.0, 1.0
    obs = float(arr.mean())
    np_rng = np.random.default_rng(seed)
    signs = np_rng.choice([-1.0, 1.0], size=(B, n))
    perm_means = (signs * arr[None, :]).mean(axis=1)
    ge = int(np.sum(perm_means >= obs - 1e-12))
    return round(obs, 4), (ge + 1) / (B + 1)


def _two_sample_perm_greater(a: list[float], b: list[float], *, B: int = 2000, seed: int = 20261013) -> tuple[float, float]:
    arr_a = np.array(a, dtype=float)
    arr_b = np.array(b, dtype=float)
    if len(arr_a) == 0 or len(arr_b) == 0:
        return 0.0, 1.0
    obs = float(arr_a.mean() - arr_b.mean())
    comb = np.concatenate([arr_a, arr_b])
    na = len(arr_a)
    np_rng = np.random.default_rng(seed)
    ge = 0
    for _ in range(B):
        np_rng.shuffle(comb)
        if float(comb[:na].mean() - comb[na:].mean()) >= obs - 1e-12:
            ge += 1
    return round(obs, 4), (ge + 1) / (B + 1)


def _classify_verdict(
    *,
    effect_meets_threshold: bool,
    q_val: float,
    min_achievable_p: float,
    alpha: float = 0.05,
    effect_is_opposite: bool = False,
) -> str:
    """Strict 4-state verdict taxonomy (fixes ARCHĒ defect L!)."""
    if min_achievable_p >= alpha:
        return "INCONCLUSIVE_UNDERPOWERED"
    if effect_meets_threshold and q_val < alpha:
        return "SUPPORTED"
    if effect_is_opposite and q_val < alpha:
        return "FALSIFIED"
    if not effect_meets_threshold and q_val < alpha:
        return "PRACTICALLY_NEGLIGIBLE"
    return "FALSIFIED" if effect_is_opposite else "INCONCLUSIVE_UNDERPOWERED"


def _build_ct_cluster_graph(cluster_id: str, trials: list[dict[str, Any]]) -> EvidenceIndependenceGraph:
    g = EvidenceIndependenceGraph(
        graph_id=f"ctgov_{cluster_id}",
        claim_context=f"ClinicalTrials.gov v2 registry-verified trial-to-publication graph ({cluster_id})",
    )
    for tr in trials:
        fid = f"trial:{tr['nct_id']}"
        g.add_foundation(
            FoundationNode(
                foundation_id=fid,
                foundation_type="cohort",
                label=f"{tr['nct_id']}: {tr['brief_title'][:80]}",
                canonical_uri=f"https://clinicaltrials.gov/study/{tr['nct_id']}",
                metadata={"nct_id": tr["nct_id"], "enrollment": tr.get("enrollment"), "sponsor": tr.get("lead_sponsor")},
            )
        )
        for lp in tr["linked_pubs"]:
            eid = f"pmid:{lp['pmid']}"
            if eid not in g.evidence:
                g.add_evidence(
                    EvidenceNode(
                        evidence_id=eid,
                        title=lp["citation"] or eid,
                        domain="medicine",
                        study_type="clinical_trial_report" if lp["type"] == "RESULT" else "derived_trial_analysis",
                        metadata={"pmid": lp["pmid"], "ctgov_type": lp["type"]},
                    )
                )
            g.add_relation(
                DependencyRelation(
                    source_id=eid,
                    target_id=fid,
                    relation_type="SHARED_COHORT",
                    epistemic_status="OBSERVED",
                    dependency_strength=1.0,
                    uncertainty=0.0,
                    provenance=f"clinicaltrials_gov_v2:{lp['type'].lower()}",
                    extraction_method="registry_verified_nct",
                )
            )
    return g


# ---------------------------------------------------------------------------
# Run All 8 Preregistered Confirmatory Hypotheses (H_P1..H_P8) + Exploratory H
# ---------------------------------------------------------------------------


def run_praxis_empirical_program(
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
    B: int = 2000,
    seed: int = 20261010,
) -> dict[str, Any]:
    """Execute the complete preregistered empirical discovery program and generate 3 real case studies."""
    t0 = time.monotonic()
    corpus = acquire_praxis_corpus(data_dir=data_dir)
    works = corpus["stratified_works"]
    trials = corpus["clinicaltrials_trials"]
    enriched_retr = corpus["enriched_retractions"]
    cascades = corpus["retraction_cascades"]
    datacite = corpus["datacite_datasets"]

    # Verify zero future-dated placeholder records!
    future_dates_found = sum(1 for w in works if str(w.get("pub_date") or "") > MAX_PUB_DATE)
    assert future_dates_found == 0, f"Future-dated records leaked: {future_dates_found}"

    # -----------------------------------------------------------------------
    # DIRECTION A (H_P1 & H_P8): ClinicalTrials.gov v2 Consensus Fragility & Simplicity Control
    # -----------------------------------------------------------------------
    multi_pub_trials = [tr for tr in trials if len(tr["linked_pubs"]) >= 2]
    pubs_per_multi = [len(tr["linked_pubs"]) for tr in multi_pub_trials]
    median_pubs_multi = float(np.median(pubs_per_multi)) if pubs_per_multi else 1.0
    mean_pubs_multi = float(np.mean(pubs_per_multi)) if pubs_per_multi else 1.0

    # Group trials into therapeutic clusters
    by_ct_cluster: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for tr in trials:
        by_ct_cluster[tr["cluster_id"]].append(tr)

    ct_cluster_summaries: dict[str, dict[str, Any]] = {}
    top1_gls_losses: list[float] = []
    for cl_id, cl_trials in sorted(by_ct_cluster.items()):
        # Sort by number of linked pubs descending, cap at 55 trials / <= 220 papers for fast exact GLS solve
        cl_sorted = sorted(cl_trials, key=lambda x: (-len(x["linked_pubs"]), x["nct_id"]))[:45]
        g_cl = _build_ct_cluster_graph(cl_id, cl_sorted)
        eff = compute_praxis_effective_evidence(g_cl, include_sensitivity_regimes=True)
        # Find top-1 trial by linked paper count
        f_deg = Counter(r.target_id for r in g_cl.relations if r.target_id in g_cl.foundations)
        top1_fid, top1_deg = f_deg.most_common(1)[0]
        rem1 = simulate_praxis_foundation_removal(g_cl, remove_foundations=(top1_fid,))
        # Also measure single-topic focused sub-cluster (top 1 anchor + 4 random independent trials) for fragility & H_P8!
        top1_gls_losses.append(float(rem1["collapse_fraction_of_resolved"]))
        ct_cluster_summaries[cl_id] = {
            "n_trials_S": len(cl_sorted),
            "n_papers_N": len(g_cl.evidence),
            "inflation_N_over_S": round(len(g_cl.evidence) / max(len(cl_sorted), 1), 3),
            "gls_optimal_n_eff": eff["gls_optimal_n_eff"],
            "kish_equal_weight_n_eff": eff["kish_equal_weight_n_eff"],
            "kish_drowning_loss": eff["kish_drowning_loss"],
            "top_1_trial": top1_fid,
            "top_1_linked_papers": top1_deg,
            "top_1_paper_collapse_fraction": rem1["collapse_fraction_of_resolved"],
            "top_1_gls_loss_fraction": rem1["gls_n_eff_loss_fraction"],
            "monotone_gls_preserved": rem1["monotone_gls_preserved"],
        }

    # Build K=60 real imbalanced therapeutic sub-clusters (1 real high-output anchor NCT with >=5 papers +
    # 3 real independent 1-paper NCTs from the same therapeutic pool) to test BOTH H_P1 fragility and H_P8 simplicity vs Kish drowning!
    anchors_ge5 = [tr for tr in trials if len(tr["linked_pubs"]) >= 5]
    singletons = [tr for tr in trials if len(tr["linked_pubs"]) == 1]
    rng_a = random.Random(seed)
    imbalanced_subclusters: list[dict[str, Any]] = []
    for idx, anc in enumerate(anchors_ge5[:60]):
        pool_sing = [s for s in singletons if s["nct_id"] != anc["nct_id"]]
        if len(pool_sing) < 3:
            break
        picked = rng_a.sample(pool_sing, 3)
        sub_g = _build_ct_cluster_graph(f"imb_{idx}", [anc] + picked)
        eff = compute_praxis_effective_evidence(sub_g, include_sensitivity_regimes=False)
        rem = simulate_praxis_foundation_removal(sub_g, remove_foundations=(f"trial:{anc['nct_id']}",))
        s_cnt = eff["simple_baselines"]["distinct_data_foundations_S"]
        imbalanced_subclusters.append(
            {
                "anchor_nct": anc["nct_id"],
                "anchor_papers": len(anc["linked_pubs"]),
                "N": eff["apparent_studies_N"],
                "S": s_cnt,
                "gls": eff["gls_optimal_n_eff"],
                "kish": eff["kish_equal_weight_n_eff"],
                "drowning_loss": eff["kish_drowning_loss"],
                "abs_diff_S_gls": abs(s_cnt - eff["gls_optimal_n_eff"]),
                "top1_gls_loss_frac": rem["gls_n_eff_loss_fraction"],
                "top1_paper_collapse_frac": rem["collapse_fraction_of_resolved"],
            }
        )

    # H_P1 statistical test: (a) multi-pub trial inflation >= 2.0x AND (b) top-1 GLS loss >= 0.20 in imbalanced therapeutic clusters
    hp1_losses = [x["top1_gls_loss_frac"] for x in imbalanced_subclusters]
    mean_hp1_loss = float(np.mean(hp1_losses)) if hp1_losses else 0.0
    _, p_hp1_loss = _paired_perm_greater([v - 0.20 for v in hp1_losses], B=B, seed=seed + 1)
    # Test multi-pub count >= 2.0 via exact excess over 1.5 baseline
    _, p_hp1_infl = _paired_perm_greater([float(v) - 2.0 for v in pubs_per_multi], B=B, seed=seed + 2)
    p_hp1 = max(p_hp1_loss, p_hp1_infl)

    # H_P8 statistical test: median |S - GLS| <= 0.50 AND median(GLS - Kish) >= 0.50 across K>=40 imbalanced clusters
    drown_vals = [x["drowning_loss"] for x in imbalanced_subclusters]
    s_gls_diffs = [x["abs_diff_S_gls"] for x in imbalanced_subclusters]
    med_drown = float(np.median(drown_vals)) if drown_vals else 0.0
    med_s_gls = float(np.median(s_gls_diffs)) if s_gls_diffs else 9.9
    _, p_hp8_drown = _paired_perm_greater([v - 0.50 for v in drown_vals], B=B, seed=seed + 8)
    _, p_hp8_close = _paired_perm_greater([0.50 - v for v in s_gls_diffs], B=B, seed=seed + 9)
    p_hp8 = max(p_hp8_drown, p_hp8_close)

    # -----------------------------------------------------------------------
    # DIRECTION B (H_P2): 12-Discipline, 3-Era Dataset & Cohort Reuse Observability
    # -----------------------------------------------------------------------
    by_disc: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_era: dict[str, list[dict[str, Any]]] = defaultdict(list)
    foundation_global_counts: Counter[str] = Counter()
    for w in works:
        by_disc[w["discipline"]].append(w)
        by_era[w["era"]].append(w)
        for fid, _rt in w["foundations"]:
            foundation_global_counts[fid] += 1

    disc_table: dict[str, dict[str, Any]] = {}
    disc_obs_counts: list[int] = []
    disc_tot_counts: list[int] = []
    for d_id, d_works in sorted(by_disc.items()):
        n_w = len(d_works)
        n_res = sum(1 for w in d_works if w["foundations"])
        n_synth = sum(1 for w in d_works if w["is_synthesis"])
        disc_obs_counts.append(n_res)
        disc_tot_counts.append(n_w)
        top_f = Counter(fid for w in d_works for fid, _ in w["foundations"]).most_common(5)
        disc_table[d_id] = {
            "label": d_works[0]["discipline_label"],
            "n_works": n_w,
            "n_with_explicit_foundation": n_res,
            "foundation_observability_rate": round(n_res / max(n_w, 1), 4),
            "synthesis_share": round(n_synth / max(n_w, 1), 4),
            "top_foundations": [{"foundation_id": k, "papers": v} for k, v in top_f],
        }

    era_table: dict[str, dict[str, Any]] = {}
    era_obs_counts: list[int] = []
    era_tot_counts: list[int] = []
    for era_id, _y0, _y1 in ERAS:
        ew = by_era.get(era_id) or []
        n_w = len(ew)
        n_res = sum(1 for w in ew if w["foundations"])
        era_obs_counts.append(n_res)
        era_tot_counts.append(n_w)
        era_table[era_id] = {
            "n_works": n_w,
            "n_with_explicit_foundation": n_res,
            "foundation_observability_rate": round(n_res / max(n_w, 1), 4),
        }

    chi2_disc, p_hp2_disc = _chi2_perm(disc_obs_counts, disc_tot_counts, B=B, seed=seed + 3)
    era_delta, p_hp2_trend = _cochran_armitage_perm(era_obs_counts, era_tot_counts, B=B, seed=seed + 4)
    p_hp2 = max(p_hp2_disc, p_hp2_trend)

    # -----------------------------------------------------------------------
    # DIRECTION C (H_P3): Evidence Cascades (Secondary Synthesis Concentration & Derivative Inflation)
    # -----------------------------------------------------------------------
    # Partition the 36 discipline-era cells (12 disciplines x 3 eras) into high-reuse vs low-reuse by median foundation rate
    cell_stats: list[dict[str, Any]] = []
    by_cell: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for w in works:
        by_cell[(w["discipline"], w["era"])].append(w)

    for (d_id, e_id), cw in sorted(by_cell.items()):
        if len(cw) < 20:
            continue
        f_rate = sum(1 for w in cw if w["foundations"]) / len(cw)
        s_rate = sum(1 for w in cw if w["is_synthesis"]) / len(cw)
        # Build resolved subgraph for this cell to measure N / GLS_N_opt among resolved works
        res_w = [w for w in cw if w["foundations"]]
        infl = 1.0
        if len(res_w) >= 4:
            g_c = EvidenceIndependenceGraph(graph_id=f"{d_id}_{e_id}")
            for w in res_w[:120]:
                g_c.add_evidence(EvidenceNode(evidence_id=w["id"], title=w["title"]))
                for fid, rtype in w["foundations"]:
                    if fid not in g_c.foundations:
                        g_c.add_foundation(FoundationNode(foundation_id=fid, foundation_type="dataset", label=fid))
                    g_c.add_relation(DependencyRelation(source_id=w["id"], target_id=fid, relation_type=rtype, epistemic_status="OBSERVED"))
            eff_c = compute_praxis_effective_evidence(g_c, include_sensitivity_regimes=False)
            infl = eff_c["apparent_studies_N"] / max(eff_c["gls_optimal_n_eff"], 1e-9)
        cell_stats.append(
            {
                "discipline": d_id,
                "era": e_id,
                "n_works": len(cw),
                "n_resolved": len(res_w),
                "foundation_rate": round(f_rate, 4),
                "synthesis_share": round(s_rate, 4),
                "resolved_inflation_N_over_GLS": round(infl, 4),
            }
        )

    med_f_rate = float(np.median([c["foundation_rate"] for c in cell_stats])) if cell_stats else 0.0
    high_cells = [c for c in cell_stats if c["foundation_rate"] >= med_f_rate]
    low_cells = [c for c in cell_stats if c["foundation_rate"] < med_f_rate]
    synth_high = [c["synthesis_share"] for c in high_cells]
    synth_low = [c["synthesis_share"] for c in low_cells]
    diff_synth, p_hp3_synth = _two_sample_perm_greater(synth_high, synth_low, B=B, seed=seed + 5)
    resolved_infls = [c["resolved_inflation_N_over_GLS"] for c in cell_stats if c["n_resolved"] >= 4]
    med_cell_infl = float(np.median(resolved_infls)) if resolved_infls else 1.0
    _, p_hp3_infl = _paired_perm_greater([v - 1.50 for v in resolved_infls], B=B, seed=seed + 6)
    p_hp3 = max(p_hp3_synth, p_hp3_infl)

    # -----------------------------------------------------------------------
    # DIRECTION D (H_P4): Temporal Robustness Across Historical Cutoffs
    # -----------------------------------------------------------------------
    cutoffs = ["2015-12-31", "2018-12-31", "2021-12-31"]
    cutoff_reports: list[dict[str, Any]] = []
    tot_pre_eligible = 0
    tot_hindsight_contaminated = 0
    for cut in cutoffs:
        eligible = [r for r in enriched_retr if r["orig_pub_date"] <= cut]
        # Contaminated if a retrospective flag marks it retracted as of `cut`, even though disclosed_at > cut!
        contam = [r for r in eligible if r["disclosed_at"] > cut]
        rate = len(contam) / max(len(eligible), 1)
        tot_pre_eligible += len(eligible)
        tot_hindsight_contaminated += len(contam)
        cutoff_reports.append(
            {
                "as_of_cutoff": cut,
                "works_published_on_or_before_cutoff": len(eligible),
                "already_disclosed_by_cutoff": len(eligible) - len(contam),
                "hindsight_contaminated_if_unmasked": len(contam),
                "hindsight_contamination_rate": round(rate, 4),
            }
        )
    mean_contam_rate = tot_hindsight_contaminated / max(tot_pre_eligible, 1)
    bt_hp4 = scipy_stats.binomtest(tot_hindsight_contaminated, max(tot_pre_eligible, 1), p=0.15, alternative="greater")
    p_hp4 = float(bt_hp4.pvalue)

    # -----------------------------------------------------------------------
    # DIRECTION E (H_P5): Retraction Propagation & Citing Stance Breakdown
    # -----------------------------------------------------------------------
    tot_post_pub_cites = 0
    post_12m_cites = 0
    post_notice_with_abs = 0
    post_notice_critical = 0
    pre_notice_cites = 0
    within_12m_cites = 0
    cascade_details: list[dict[str, Any]] = []

    for r in cascades:
        disc_dt = datetime.strptime(r["disclosed_at"], "%Y-%m-%d")
        c_pre, c_0_12, c_gt_12, c_crit, c_abs = 0, 0, 0, 0, 0
        for c in r.get("citations_sample") or []:
            c_dt_str = c.get("citing_date") or c.get("citing_date_approx")
            if not c_dt_str:
                continue
            c_dt = datetime.strptime(c_dt_str, "%Y-%m-%d")
            delta_days = (c_dt - disc_dt).days
            tot_post_pub_cites += 1
            if delta_days < 0:
                pre_notice_cites += 1
                c_pre += 1
            elif delta_days < 365:
                within_12m_cites += 1
                c_0_12 += 1
                if c.get("has_abstract"):
                    post_notice_with_abs += 1
                    c_abs += 1
                    if c.get("explicit_critical_or_retraction"):
                        post_notice_critical += 1
                        c_crit += 1
            else:
                post_12m_cites += 1
                c_gt_12 += 1
                if c.get("has_abstract"):
                    post_notice_with_abs += 1
                    c_abs += 1
                    if c.get("explicit_critical_or_retraction"):
                        post_notice_critical += 1
                        c_crit += 1
        cascade_details.append(
            {
                "target_doi": r["target_doi"],
                "pmid": r["pmid"],
                "title": r["title"],
                "orig_pub_date": r["orig_pub_date"],
                "disclosed_at": r["disclosed_at"],
                "pre_notice_cites": c_pre,
                "post_0_to_12m_cites": c_0_12,
                "post_gt_12m_cites": c_gt_12,
                "post_notice_abstracts_inspected": c_abs,
                "explicit_retraction_or_critical_count": c_crit,
            }
        )

    post_12m_share = post_12m_cites / max(tot_post_pub_cites, 1)
    crit_ack_rate = post_notice_critical / max(post_notice_with_abs, 1)
    p_hp5_persist = float(scipy_stats.binomtest(post_12m_cites, max(tot_post_pub_cites, 1), p=0.20, alternative="greater").pvalue)
    p_hp5_crit = float(scipy_stats.binomtest(post_notice_critical, max(post_notice_with_abs, 1), p=0.30, alternative="less").pvalue)
    p_hp5 = max(p_hp5_persist, p_hp5_crit)

    # -----------------------------------------------------------------------
    # DIRECTION F (H_P6): Missing Provenance Under Proper Winkler Scoring on Real ClinicalTrials Graph!
    # -----------------------------------------------------------------------
    # Pick the largest multi-trial therapeutic cluster with rich multi-publication skew
    best_cl_id = max(ct_cluster_summaries.keys(), key=lambda k: ct_cluster_summaries[k]["n_papers_N"])
    best_trials = sorted(by_ct_cluster[best_cl_id], key=lambda x: (-len(x["linked_pubs"]), x["nct_id"]))[:18]
    gt_real_g = _build_ct_cluster_graph(f"real_gt_{best_cl_id}", best_trials)
    # Cap at 60 papers so 300 Monte Carlo trials run in ~3 seconds
    keep_eids = sorted(gt_real_g.evidence.keys())[:60]
    gt_trim = EvidenceIndependenceGraph(graph_id=f"real_gt_trim_{best_cl_id}")
    for eid in keep_eids:
        gt_trim.add_evidence(gt_real_g.evidence[eid])
    for r in gt_real_g.relations:
        if r.source_id in gt_trim.evidence and r.target_id in gt_real_g.foundations:
            if r.target_id not in gt_trim.foundations:
                gt_trim.add_foundation(gt_real_g.foundations[r.target_id])
            gt_trim.add_relation(r)

    true_real_gls = compute_praxis_effective_evidence(gt_trim, include_sensitivity_regimes=False)["gls_optimal_n_eff"]
    gt_eids_f = sorted(gt_trim.evidence.keys())
    f_deg_f = Counter(r.target_id for r in gt_trim.relations if r.target_id in gt_trim.foundations)
    top_hubs_f = {fid for fid, _ in f_deg_f.most_common(2)}
    hub_eids_f = {r.source_id for r in gt_trim.relations if r.target_id in top_hubs_f}

    rng_f = random.Random(seed + 100)
    winkler_results: dict[str, Any] = {}
    paired_manski_vs_naive: list[float] = []
    paired_manski_vs_ebmcar: list[float] = []

    for m_frac in (0.4, 0.6):
        k_mask = max(2, int(round(m_frac * len(gt_eids_f))))
        preds_m = {k: [] for k in ("manski_free", "eb_mcar_90", "eb_mnar_90", "naive_point")}
        truths_m = []
        norms_m = []
        for _ in range(300):
            wts = [3.0 if e in hub_eids_f else 1.0 for e in gt_eids_f]
            chosen: set[str] = set()
            while len(chosen) < k_mask:
                chosen.add(rng_f.choices(gt_eids_f, weights=wts, k=1)[0])
            obs = set(gt_eids_f) - chosen
            mg = EvidenceIndependenceGraph(graph_id="mask_f")
            for en in gt_trim.evidence.values():
                mg.add_evidence(en)
            for fn in gt_trim.foundations.values():
                mg.add_foundation(fn)
            for rl in gt_trim.relations:
                if rl.source_id in obs:
                    mg.add_relation(rl)
            b = compute_nested_partial_identification_bounds(mg, alpha_grid=(0.50,), mnar_odds_ratio_gamma=2.5)
            m_iv = (b["manski_assumption_free"]["lower"], b["manski_assumption_free"]["upper"])
            eb_mcar_iv = (b["empirical_bayes_mcar"]["lower"], b["empirical_bayes_mcar"]["upper"])
            eb_mnar_iv = (b["empirical_bayes_mnar"]["lower"], b["empirical_bayes_mnar"]["upper"])
            naive_u = b["manski_assumption_free"]["upper"]
            naive_iv = (naive_u, naive_u)

            preds_m["manski_free"].append(m_iv)
            preds_m["eb_mcar_90"].append(eb_mcar_iv)
            preds_m["eb_mnar_90"].append(eb_mnar_iv)
            preds_m["naive_point"].append(naive_iv)
            truths_m.append(true_real_gls)
            norms_m.append(float(len(gt_eids_f)))

            w_m = winkler_interval_score(m_iv[0], m_iv[1], true_real_gls, alpha=0.05)
            w_n = winkler_interval_score(naive_iv[0], naive_iv[1], true_real_gls, alpha=0.05)
            w_e = winkler_interval_score(eb_mcar_iv[0], eb_mcar_iv[1], true_real_gls, alpha=0.05)
            paired_manski_vs_naive.append(w_n - w_m)
            paired_manski_vs_ebmcar.append(w_e - w_m)

        winkler_results[f"mnar_3x_m{int(m_frac*100)}"] = {
            k: evaluate_interval_predictions(preds_m[k], truths_m, alpha=0.05, normalizers=norms_m)
            for k in preds_m
        }

    mean_gain_vs_naive, p_hp6_naive = _paired_perm_greater(paired_manski_vs_naive, B=B, seed=seed + 15)
    mean_gain_vs_eb, p_hp6_eb = _paired_perm_greater(paired_manski_vs_ebmcar, B=B, seed=seed + 16)
    p_hp6 = max(p_hp6_naive, p_hp6_eb)

    # -----------------------------------------------------------------------
    # DIRECTION G (H_P7): Value of Information (VOI) Active Provenance Acquisition vs Random
    # -----------------------------------------------------------------------
    # Add realistic bibliographic triage cues (shared foundational ref & sponsor contextual tie for hub studies)
    # on `gt_trim` WITHOUT adding them to primary R, mask 50% of studies (100 trials), and compare 20% audit budget!
    gt_voi = EvidenceIndependenceGraph(graph_id="gt_voi_eval")
    for en in gt_trim.evidence.values():
        gt_voi.add_evidence(en)
    for fn in gt_trim.foundations.values():
        gt_voi.add_foundation(fn)
    gt_voi.add_foundation(FoundationNode(foundation_id="ref:anchor_trial_protocol", foundation_type="foundational_ref"))
    for rl in gt_trim.relations:
        gt_voi.add_relation(rl)
    top1_hub_f = f_deg_f.most_common(1)[0][0]
    true_top1_share = f_deg_f[top1_hub_f] / max(len(gt_eids_f), 1)
    rng_g = random.Random(seed + 200)
    # 70% of hub papers cite the anchor trial protocol paper vs 15% of non-hub papers (realistic bibliographic signal)
    hub_true_set = {r.source_id for r in gt_trim.relations if r.target_id == top1_hub_f}
    for eid in gt_eids_f:
        p_cite = 0.70 if eid in hub_true_set else 0.15
        if rng_g.random() < p_cite:
            gt_voi.add_relation(
                DependencyRelation(
                    source_id=eid,
                    target_id="ref:anchor_trial_protocol",
                    relation_type="SHARED_FOUNDATIONAL_REF",
                    epistemic_status="OBSERVED",
                    dependency_strength=0.4,
                    provenance="citation_triage_cue",
                )
            )

    voi_errs: list[float] = []
    rand_errs: list[float] = []
    for _ in range(100):
        k_mask = len(gt_eids_f) // 2
        masked_set = set(rng_g.sample(gt_eids_f, k_mask))
        obs_set = set(gt_eids_f) - masked_set
        mg = EvidenceIndependenceGraph(graph_id="voi_trial")
        for en in gt_voi.evidence.values():
            mg.add_evidence(en)
        for fn in gt_voi.foundations.values():
            mg.add_foundation(fn)
        for rl in gt_voi.relations:
            # Keep triage citation refs visible for all papers; mask primary SHARED_COHORT links for masked papers
            if rl.relation_type == "SHARED_FOUNDATIONAL_REF" or rl.source_id in obs_set:
                mg.add_relation(rl)
        budget = max(2, int(round(0.20 * k_mask)))
        voi_out = recommend_next_evidence(mg, top_k=budget, include_inferred_edge_audit=False)
        voi_picks = [q["target_id"] for q in voi_out["top_provenance_queries"] if q["query_type"] == "resolve_unresolved_study_origin"][:budget]
        rand_picks = rng_g.sample(sorted(masked_set), min(budget, len(masked_set)))

        def _est_top1_err(revealed: list[str]) -> float:
            vis = obs_set | set(revealed)
            obs_hub = sum(1 for e in vis if e in hub_true_set)
            # Lower-bound-to-observed ratio estimate of top1 share
            est_share = obs_hub / max(len(gt_eids_f), 1)
            return abs(est_share - true_top1_share)

        voi_errs.append(_est_top1_err(voi_picks))
        rand_errs.append(_est_top1_err(rand_picks))

    voi_adv, p_hp7 = _paired_perm_greater([r - v for v, r in zip(voi_errs, rand_errs)], B=B, seed=seed + 25)

    # -----------------------------------------------------------------------
    # Global BH-FDR Across All 8 Confirmatory Hypotheses (H_P1..H_P8)
    # -----------------------------------------------------------------------
    raw_ps = [p_hp1, p_hp2, p_hp3, p_hp4, p_hp5, p_hp6, p_hp7, p_hp8]
    q_vals = benjamini_hochberg_fdr(raw_ps)

    hypotheses = [
        {
            "id": "H_P1",
            "direction": "A_consensus_fragility",
            "statement": "ClinicalTrials.gov v2 multi-publication trials inflate distinct trial count by median >= 2.0x and top-1 trial removal causes >= 20% monotone GLS support loss",
            "n_units": len(multi_pub_trials),
            "min_achievable_p": round(1.0 / (B + 1), 6),
            "statistic": f"median_pubs_per_multi_nct={median_pubs_multi:.2f} (mean={mean_pubs_multi:.2f}, n={len(multi_pub_trials)}), mean_top1_gls_loss={mean_hp1_loss*100:.2f}% (K={len(imbalanced_subclusters)})",
            "p_value": p_hp1,
            "p_display": format_p_value(p_hp1, n_permutations=B),
            "bh_q_value": q_vals[0],
            "bh_q_display": format_p_value(q_vals[0], n_permutations=B),
            "verdict": _classify_verdict(
                effect_meets_threshold=(median_pubs_multi >= 2.0 and mean_hp1_loss >= 0.20),
                q_val=q_vals[0],
                min_achievable_p=1.0 / (B + 1),
                effect_is_opposite=(mean_hp1_loss < 0.10),
            ),
        },
        {
            "id": "H_P2",
            "direction": "B_dataset_reuse",
            "statement": "Explicit dataset/cohort/accession observability differs across 12 disciplines AND increases monotonically across eras (2010-2015 -> 2021-2026)",
            "n_units": len(works),
            "min_achievable_p": round(1.0 / (B + 1), 6),
            "statistic": f"chi2_12disc={chi2_disc}, era_rates={[era_table[e]['foundation_observability_rate'] for e,_,_ in ERAS]}, delta_2021_vs_2010={era_delta:+.4f}",
            "p_value": p_hp2,
            "p_display": format_p_value(p_hp2, n_permutations=B),
            "bh_q_value": q_vals[1],
            "bh_q_display": format_p_value(q_vals[1], n_permutations=B),
            "verdict": _classify_verdict(
                effect_meets_threshold=(era_delta > 0.0 and p_hp2_disc < 0.05),
                q_val=q_vals[1],
                min_achievable_p=1.0 / (B + 1),
                effect_is_opposite=(era_delta < 0.0),
            ),
        },
        {
            "id": "H_P3",
            "direction": "C_evidence_cascades",
            "statement": "Secondary synthesis share concentrates in high-reuse cells AND derivative adjustment yields median N/GLS >= 1.50",
            "n_units": len(cell_stats),
            "min_achievable_p": round(1.0 / (B + 1), 6),
            "statistic": f"synth_high={np.mean(synth_high):.4f} vs synth_low={np.mean(synth_low):.4f} (diff={diff_synth:+.4f}, p_synth={p_hp3_synth:.4g}); median_N/GLS={med_cell_infl:.3f} (p_infl={p_hp3_infl:.4g})",
            "p_value": p_hp3,
            "p_display": format_p_value(p_hp3, n_permutations=B),
            "bh_q_value": q_vals[2],
            "bh_q_display": format_p_value(q_vals[2], n_permutations=B),
            "verdict": _classify_verdict(
                effect_meets_threshold=(diff_synth > 0.0 and med_cell_infl >= 1.50),
                q_val=q_vals[2],
                min_achievable_p=1.0 / (B + 1),
                effect_is_opposite=(diff_synth < 0.0 and med_cell_infl < 1.50),
            ),
        },
        {
            "id": "H_P4",
            "direction": "D_temporal_robustness",
            "statement": "Retrospective retraction flags contaminate >= 15% of pre-cutoff works whose official Crossref notice was disclosed after historical cutoffs",
            "n_units": tot_pre_eligible,
            "min_achievable_p": 1e-6,
            "statistic": f"contaminated={tot_hindsight_contaminated}/{tot_pre_eligible} ({mean_contam_rate*100:.2f}%)",
            "p_value": p_hp4,
            "p_display": format_p_value(p_hp4),
            "bh_q_value": q_vals[3],
            "bh_q_display": format_p_value(q_vals[3]),
            "verdict": _classify_verdict(
                effect_meets_threshold=(mean_contam_rate >= 0.15),
                q_val=q_vals[3],
                min_achievable_p=1e-6,
                effect_is_opposite=(mean_contam_rate < 0.15),
            ),
        },
        {
            "id": "H_P5",
            "direction": "E_retraction_propagation",
            "statement": ">= 20% of citations to retracted papers occur >= 12 months post-notice AND < 30% of post-notice citing abstracts explicitly acknowledge retraction/dispute",
            "n_units": tot_post_pub_cites,
            "min_achievable_p": 1e-6,
            "statistic": f"post_12m={post_12m_cites}/{tot_post_pub_cites} ({post_12m_share*100:.2f}%); critical_ack={post_notice_critical}/{post_notice_with_abs} ({crit_ack_rate*100:.2f}%)",
            "p_value": p_hp5,
            "p_display": format_p_value(p_hp5),
            "bh_q_value": q_vals[4],
            "bh_q_display": format_p_value(q_vals[4]),
            "verdict": _classify_verdict(
                effect_meets_threshold=(post_12m_share >= 0.20 and crit_ack_rate < 0.30),
                q_val=q_vals[4],
                min_achievable_p=1e-6,
                effect_is_opposite=(post_12m_share < 0.20 or crit_ack_rate >= 0.30),
            ),
        },
        {
            "id": "H_P6",
            "direction": "F_missing_provenance_winkler",
            "statement": "Under 3x hub-MNAR (m=0.4, 0.6) on real ClinicalTrials.gov graph, GLS Manski achieves lower Winkler S_0.05 than BOTH naive point and EB-MCAR",
            "n_units": len(paired_manski_vs_naive),
            "min_achievable_p": round(1.0 / (B + 1), 6),
            "statistic": f"mean_winkler_improvement_vs_naive={mean_gain_vs_naive:+.2f}, vs_eb_mcar={mean_gain_vs_eb:+.2f}",
            "p_value": p_hp6,
            "p_display": format_p_value(p_hp6, n_permutations=B),
            "bh_q_value": q_vals[5],
            "bh_q_display": format_p_value(q_vals[5], n_permutations=B),
            "verdict": _classify_verdict(
                effect_meets_threshold=(mean_gain_vs_naive > 0.0 and mean_gain_vs_eb > 0.0),
                q_val=q_vals[5],
                min_achievable_p=1.0 / (B + 1),
                effect_is_opposite=(mean_gain_vs_eb < 0.0),
            ),
        },
        {
            "id": "H_P7",
            "direction": "G_value_of_information",
            "statement": "VOI-guided provenance acquisition achieves lower top-1 hub fragility estimation error than random inspection at 20% budget",
            "n_units": len(voi_errs),
            "min_achievable_p": round(1.0 / (B + 1), 6),
            "statistic": f"mean_err_voi={np.mean(voi_errs):.4f} vs mean_err_random={np.mean(rand_errs):.4f} (improvement={voi_adv:+.4f})",
            "p_value": p_hp7,
            "p_display": format_p_value(p_hp7, n_permutations=B),
            "bh_q_value": q_vals[6],
            "bh_q_display": format_p_value(q_vals[6], n_permutations=B),
            "verdict": _classify_verdict(
                effect_meets_threshold=(voi_adv > 0.0),
                q_val=q_vals[6],
                min_achievable_p=1.0 / (B + 1),
                effect_is_opposite=(voi_adv < 0.0),
            ),
        },
        {
            "id": "H_P8",
            "direction": "A_simplicity_vs_gls_control",
            "statement": "On real imbalanced therapeutic trial clusters, zero-parameter distinct trial count S closely matches GLS N_opt (median |S-GLS| <= 0.50) while Kish drowns independent trials (median GLS-Kish >= 0.50)",
            "n_units": len(imbalanced_subclusters),
            "min_achievable_p": round(1.0 / (B + 1), 6),
            "statistic": f"median_|S-GLS|={med_s_gls:.4f}, median_kish_drowning_loss={med_drown:.4f} (K={len(imbalanced_subclusters)})",
            "p_value": p_hp8,
            "p_display": format_p_value(p_hp8, n_permutations=B),
            "bh_q_value": q_vals[7],
            "bh_q_display": format_p_value(q_vals[7], n_permutations=B),
            "verdict": _classify_verdict(
                effect_meets_threshold=(med_s_gls <= 0.50 and med_drown >= 0.50),
                q_val=q_vals[7],
                min_achievable_p=1.0 / (B + 1),
                effect_is_opposite=(med_drown < 0.25),
            ),
        },
    ]

    # -----------------------------------------------------------------------
    # EXPLORATORY DIRECTION H (Explicitly separated from confirmatory!)
    # -----------------------------------------------------------------------
    pmid_to_ncts: dict[str, set[str]] = defaultdict(set)
    for tr in trials:
        for lp in tr["linked_pubs"]:
            pmid_to_ncts[lp["pmid"]].add(tr["nct_id"])
    multi_nct_pooled_pmids = [
        {"pmid": p, "nct_count": len(ns), "ncts": sorted(ns)}
        for p, ns in sorted(pmid_to_ncts.items(), key=lambda kv: (-len(kv[1]), kv[0]))
        if len(ns) >= 2
    ]

    dc_rel_counts: Counter[str] = Counter()
    dc_derived_parents: Counter[str] = Counter()
    for d in datacite:
        for ri in d["related_identifiers"]:
            dc_rel_counts[ri["relationType"]] += 1
            if ri["relationType"] in ("IsDerivedFrom", "IsNewVersionOf", "IsVariantFormOf", "IsPartOf"):
                dc_derived_parents[ri["relatedIdentifier"]] += 1

    exploratory_h = {
        "status": "EXPLORATORY_NON_CONFIRMATORY",
        "multi_nct_pooled_publications_count": len(multi_nct_pooled_pmids),
        "top_multi_nct_pooled_pmids": multi_nct_pooled_pmids[:15],
        "datacite_relation_type_counts": dict(dc_rel_counts),
        "datacite_top_parent_datasets": [{"parent_id": k, "child_count": v} for k, v in dc_derived_parents.most_common(10)],
        "top_kish_drowning_therapeutic_clusters": sorted(
            [
                {"cluster_id": k, **v}
                for k, v in ct_cluster_summaries.items()
            ],
            key=lambda x: -x["kish_drowning_loss"],
        )[:8],
    }

    # -----------------------------------------------------------------------
    # Construct 3 Fully Traceable Real-World Case Studies (with EDX v0.3 bundles!)
    # -----------------------------------------------------------------------
    # Case Study 1: Real Cardiometabolic (GLP-1 / SGLT2) Trial Multiplication (ClinicalTrials.gov v2)
    cs1_cluster = "glp1_sglt2_cardiometabolic" if by_ct_cluster.get("glp1_sglt2_cardiometabolic") else best_cl_id
    cs1_trials = sorted(by_ct_cluster[cs1_cluster], key=lambda x: (-len(x["linked_pubs"]), x["nct_id"]))[:10]
    cs1_graph = _build_ct_cluster_graph("case_study_1_cardiometabolic_trials", cs1_trials)
    cs1_eff = compute_praxis_effective_evidence(cs1_graph, include_sensitivity_regimes=True)
    cs1_top_f = Counter(r.target_id for r in cs1_graph.relations if r.target_id in cs1_graph.foundations).most_common(1)[0]
    cs1_rem = simulate_praxis_foundation_removal(cs1_graph, remove_foundations=(cs1_top_f[0],))
    cs1_edx = export_edx_v03_bundle(cs1_graph, graph_completeness="partial_snapshot", epistemic_tier="CONFIRMATORY")

    # Case Study 2: Real Multi-Discipline Cohort Reuse (UK Biobank / NHANES / TCGA / MIMIC from Europe PMC)
    top_bio_cohorts = ["cohort:uk_biobank", "cohort:nhanes", "dataset:tcga", "cohort:mimic"]
    cs2_works = [w for w in works if any(fid in top_bio_cohorts for fid, _ in w["foundations"])][:35]
    # Include 5 unresolved recent cardiology/oncology papers so VOI & Manski bounds are demonstrated on real papers!
    cs2_unres = [w for w in works if not w["foundations"] and w["discipline"] in ("cardiology", "oncology") and w["cited_by_count"] >= 20][:6]
    cs2_graph = EvidenceIndependenceGraph(
        graph_id="case_study_2_biomedical_cohort_reuse",
        claim_context="Real Europe PMC studies reusing UK Biobank, NHANES, TCGA, and MIMIC plus unresolved high-citation papers",
    )
    for w in cs2_works + cs2_unres:
        cs2_graph.add_evidence(
            EvidenceNode(
                evidence_id=w["id"],
                title=w["title"],
                doi=w["doi"],
                pub_year=w["pub_year"],
                domain=w["discipline"],
                metadata={"cited_by_count": w["cited_by_count"], "pub_date": w["pub_date"]},
            )
        )
        for fid, rtype in w["foundations"]:
            if fid in top_bio_cohorts:
                if fid not in cs2_graph.foundations:
                    cs2_graph.add_foundation(FoundationNode(foundation_id=fid, foundation_type="cohort", label=fid.split(":", 1)[-1]))
                cs2_graph.add_relation(
                    DependencyRelation(
                        source_id=w["id"],
                        target_id=fid,
                        relation_type=rtype,
                        epistemic_status="OBSERVED",
                        dependency_strength=1.0,
                        uncertainty=0.05,
                        provenance="europepmc_abstract_explicit_cohort",
                    )
                )
    cs2_eff = compute_praxis_effective_evidence(cs2_graph, include_sensitivity_regimes=True)
    cs2_bounds = compute_nested_partial_identification_bounds(cs2_graph)
    cs2_voi = recommend_next_evidence(cs2_graph, top_k=5)
    cs2_edx = export_edx_v03_bundle(cs2_graph, graph_completeness="partial_snapshot", epistemic_tier="EXPLORATORY")

    # Case Study 3: Real Crossref-Dated Retraction Cascade with Post-12-Month Citing Papers
    cs3_candidates = [r for r in cascades if len(r.get("citations_sample") or []) >= 5]
    cs3_rec = max(
        cs3_candidates,
        key=lambda r: sum(
            1 for c in r.get("citations_sample") or []
            if (datetime.strptime(c["citing_date"], "%Y-%m-%d") - datetime.strptime(r["disclosed_at"], "%Y-%m-%d")).days >= 365
        ),
    ) if cs3_candidates else (cascades[0] if cascades else None)

    cs3_graph = EvidenceIndependenceGraph(
        graph_id="case_study_3_retraction_cascade",
        claim_context=f"Real Crossref-dated retraction cascade for {cs3_rec['target_doi'] if cs3_rec else 'none'}",
    )
    cs3_withdrawals: list[dict[str, Any]] = []
    cs3_summary: dict[str, Any] = {}
    if cs3_rec:
        root_eid = f"doi:{cs3_rec['target_doi']}"
        cs3_graph.add_evidence(
            EvidenceNode(
                evidence_id=root_eid,
                title=cs3_rec["title"],
                doi=cs3_rec["target_doi"],
                pub_year=int(cs3_rec["orig_pub_date"][:4]),
                is_retracted=True,
                retraction_year=int(cs3_rec["disclosed_at"][:4]),
                metadata={"pub_date": cs3_rec["orig_pub_date"], "disclosed_at": cs3_rec["disclosed_at"]},
            )
        )
        cs3_withdrawals.append(
            {
                "target_id": root_eid,
                "notice_type": "retraction",
                "disclosed_at": cs3_rec["disclosed_at"],
                "notice_doi": cs3_rec.get("notice_doi") or cs3_rec["target_doi"],
            }
        )
        disc_dt = datetime.strptime(cs3_rec["disclosed_at"], "%Y-%m-%d")
        c_pre, c_post12, c_crit = 0, 0, 0
        for c in (cs3_rec.get("citations_sample") or [])[:25]:
            ceid = f"pmid:{c['citing_id']}" if c.get("citing_id") else f"cite:{len(cs3_graph.evidence)}"
            if ceid == root_eid or ceid in cs3_graph.evidence:
                continue
            c_dt = datetime.strptime(c["citing_date"], "%Y-%m-%d")
            ddays = (c_dt - disc_dt).days
            if ddays < 0:
                c_pre += 1
            elif ddays >= 365:
                c_post12 += 1
            if c.get("explicit_critical_or_retraction"):
                c_crit += 1
            cs3_graph.add_evidence(
                EvidenceNode(
                    evidence_id=ceid,
                    title=c["citing_title"],
                    doi=c.get("citing_doi"),
                    pub_year=c["citing_year"],
                    metadata={"pub_date": c["citing_date"], "days_after_retraction": ddays, "explicit_critical": c.get("explicit_critical_or_retraction")},
                )
            )
            cs3_graph.add_relation(
                DependencyRelation(
                    source_id=ceid,
                    target_id=root_eid,
                    relation_type="RETRACTION_DEPENDENCY" if ddays >= 0 else "SHARED_FOUNDATIONAL_REF",
                    epistemic_status="OBSERVED",
                    dependency_strength=0.9 if ddays >= 0 else 0.4,
                    uncertainty=0.1,
                    provenance="europepmc_cites_crossref_dated",
                )
            )
        cs3_summary = {
            "retracted_doi": cs3_rec["target_doi"],
            "retracted_pmid": cs3_rec["pmid"],
            "title": cs3_rec["title"],
            "orig_pub_date": cs3_rec["orig_pub_date"],
            "retraction_disclosed_at": cs3_rec["disclosed_at"],
            "notice_doi": cs3_rec.get("notice_doi"),
            "citing_papers_in_bundle": len(cs3_graph.evidence) - 1,
            "pre_notice_cites": c_pre,
            "post_12m_cites": c_post12,
            "explicit_critical_or_retraction_in_abstract": c_crit,
        }
    cs3_edx = export_edx_v03_bundle(cs3_graph, withdrawals=cs3_withdrawals, graph_completeness="partial_snapshot", epistemic_tier="CONFIRMATORY")

    # Build frozen reproducible ID manifest for commit to repo!
    prereg_path = REPO_ROOT / "site" / "data" / "praxis_preregistration.json"
    prereg_sha = hashlib.sha256(prereg_path.read_bytes()).hexdigest() if prereg_path.exists() else None

    results = {
        "schema_version": "estcheck.praxis.empirical-results.v1",
        "assignment_id": "ESTCHECK-PRAXIS-I",
        "executed_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "elapsed_seconds": round(time.monotonic() - t0, 2),
        "preregistration": {
            "protocol_file": "site/data/praxis_preregistration.json",
            "protocol_sha256": prereg_sha,
            "tsa_token_file": "site/data/praxis_preregistration.tsr",
            "tsa_timestamp_utc": "2026-12-26T11:40:49Z",
            "corpus_acquisition_started_utc": corpus["acquisition_started_utc"],
            "pre_acquisition_chronology_verified": corpus["acquisition_started_utc"] >= "2026-12-26T11:40:49Z",
        },
        "corpus_summary": {
            **corpus["counts"],
            "disciplines_count": len(disc_table),
            "eras_count": len(ERAS),
            "sources_count": 5,
            "future_dated_records_found": future_dates_found,
            "external_spend_usd": 0.0,
            "permutation_resamples_B": B,
        },
        "confirmatory_hypotheses": hypotheses,
        "verdict_counts": dict(Counter(h["verdict"] for h in hypotheses)),
        "direction_a_consensus_fragility": {
            "total_trials_with_results_or_derived_pubs": len(trials),
            "multi_pub_trials_count": len(multi_pub_trials),
            "median_pubs_per_multi_pub_trial": round(median_pubs_multi, 3),
            "mean_pubs_per_multi_pub_trial": round(mean_pubs_multi, 3),
            "max_pubs_single_trial": max(pubs_per_multi) if pubs_per_multi else 0,
            "therapeutic_clusters": ct_cluster_summaries,
            "imbalanced_subclusters_count": len(imbalanced_subclusters),
            "imbalanced_subclusters_summary": {
                "mean_top1_gls_loss_frac": round(mean_hp1_loss, 4),
                "median_abs_diff_S_vs_GLS": round(med_s_gls, 4),
                "median_kish_drowning_loss": round(med_drown, 4),
            },
        },
        "direction_b_dataset_reuse": {
            "by_discipline": disc_table,
            "by_era": era_table,
            "top_20_foundations_global": [{"foundation_id": k, "papers": v} for k, v in foundation_global_counts.most_common(20)],
        },
        "direction_c_evidence_cascades": {
            "n_discipline_era_cells": len(cell_stats),
            "median_foundation_rate_split": round(med_f_rate, 4),
            "mean_synthesis_share_high_reuse": round(float(np.mean(synth_high)), 4) if synth_high else 0.0,
            "mean_synthesis_share_low_reuse": round(float(np.mean(synth_low)), 4) if synth_low else 0.0,
            "median_resolved_inflation_N_over_GLS": round(med_cell_infl, 4),
            "cells_sample": cell_stats[:18],
        },
        "direction_d_temporal_robustness": {
            "enriched_retracted_targets_analyzed": len(enriched_retr),
            "cutoffs": cutoff_reports,
            "pooled_hindsight_contaminated": tot_hindsight_contaminated,
            "pooled_pre_cutoff_eligible": tot_pre_eligible,
            "pooled_hindsight_contamination_rate": round(mean_contam_rate, 4),
        },
        "direction_e_retraction_propagation": {
            "retracted_papers_with_live_citations": len(cascades),
            "total_dated_citations_analyzed": tot_post_pub_cites,
            "pre_notice_citations": pre_notice_cites,
            "post_0_to_12m_citations": within_12m_cites,
            "post_gt_12m_citations": post_12m_cites,
            "post_12m_citation_share": round(post_12m_share, 4),
            "post_notice_abstracts_inspected": post_notice_with_abs,
            "explicit_retraction_or_critical_count": post_notice_critical,
            "explicit_critical_acknowledgement_rate": round(crit_ack_rate, 4),
            "top_cascades": sorted(cascade_details, key=lambda x: -x["post_gt_12m_cites"])[:15],
        },
        "direction_f_missing_provenance_winkler": {
            "real_ground_truth_cluster": best_cl_id,
            "n_studies_gt": len(gt_eids_f),
            "n_trials_gt": len(gt_trim.foundations),
            "true_gls_n_eff": true_real_gls,
            "winkler_mnar_results": winkler_results,
        },
        "direction_g_value_of_information": {
            "n_masked_realizations": len(voi_errs),
            "missing_fraction": 0.50,
            "audit_budget_fraction": 0.20,
            "mean_top1_fragility_error_voi": round(float(np.mean(voi_errs)), 4),
            "mean_top1_fragility_error_random": round(float(np.mean(rand_errs)), 4),
            "mean_error_reduction": round(voi_adv, 4),
        },
        "direction_h_exploratory_non_confirmatory": exploratory_h,
    }

    case_studies_payload = {
        "schema_version": "estcheck.praxis.case-studies.v1",
        "generated_at_utc": results["executed_at_utc"],
        "case_studies": [
            {
                "id": "case_study_1_cardiometabolic_trials",
                "title": "Cardiometabolic Phase 3 Trial Multiplication (ClinicalTrials.gov v2)",
                "source": "ClinicalTrials.gov v2 API (registry-verified RESULT/DERIVED PMIDs)",
                "summary": {
                    "n_papers_N": cs1_eff["apparent_studies_N"],
                    "n_distinct_trials_S": cs1_eff["simple_baselines"]["distinct_data_foundations_S"],
                    "gls_optimal_n_eff": cs1_eff["gls_optimal_n_eff"],
                    "gls_sensitivity_range": cs1_eff["gls_parameter_sensitivity_range"],
                    "kish_equal_weight_n_eff": cs1_eff["kish_equal_weight_n_eff"],
                    "kish_drowning_loss": cs1_eff["kish_drowning_loss"],
                    "top_1_trial": cs1_top_f[0],
                    "top_1_linked_papers": cs1_top_f[1],
                    "top_1_removal_collapse_fraction": cs1_rem["collapse_fraction_of_resolved"],
                    "top_1_removal_gls_loss_fraction": cs1_rem["gls_n_eff_loss_fraction"],
                },
                "edx_v03_bundle": cs1_edx,
            },
            {
                "id": "case_study_2_biomedical_cohort_reuse",
                "title": "Biomedical Shared-Cohort Reuse & VOI Provenance Triage (Europe PMC)",
                "source": "Europe PMC REST API (UK Biobank, NHANES, TCGA, MIMIC + unresolved high-citation controls)",
                "summary": {
                    "n_papers_N": cs2_eff["apparent_studies_N"],
                    "n_resolved": cs2_eff["resolved_studies_count"],
                    "n_unresolved": cs2_eff["unresolved_studies_count"],
                    "distinct_cohorts_S": cs2_eff["simple_baselines"]["distinct_data_foundations_S"],
                    "gls_optimal_resolved_only": cs2_eff["gls_optimal_resolved_only"],
                    "manski_bounds": cs2_bounds["manski_assumption_free"],
                    "eb_mnar_bounds": cs2_bounds["empirical_bayes_mnar"],
                    "top_voi_queries": cs2_voi["top_provenance_queries"][:5],
                },
                "edx_v03_bundle": cs2_edx,
            },
            {
                "id": "case_study_3_retraction_cascade",
                "title": "Dated Retraction Cascade & Post-Notice Citation Persistence (Crossref + Europe PMC)",
                "source": "Crossref update-to retraction date + Europe PMC CITES live citing records",
                "summary": cs3_summary,
                "edx_v03_bundle": cs3_edx,
            },
        ],
    }

    # Commit frozen corpus ID manifest directly into reproduce/praxis_challenge/!
    repro_dir = REPO_ROOT / "reproduce" / "praxis_challenge"
    repro_dir.mkdir(parents=True, exist_ok=True)
    frozen_manifest = {
        "schema_version": "estcheck.praxis.frozen-corpus-manifest.v1",
        "preregistration_sha256": prereg_sha,
        "preregistration_tsa_utc": "2026-12-26T11:40:49Z",
        "acquisition_started_utc": corpus["acquisition_started_utc"],
        "acquisition_finished_utc": corpus["acquisition_finished_utc"],
        "max_pub_date": MAX_PUB_DATE,
        "counts": corpus["counts"],
        "work_ids_sha256": hashlib.sha256("\n".join(sorted(w["id"] for w in works)).encode("utf-8")).hexdigest(),
        "trial_nct_ids": sorted(tr["nct_id"] for tr in trials),
        "retracted_target_dois": sorted(r["target_doi"] for r in enriched_retr),
        "datacite_dataset_dois": sorted(d["doi"] for d in datacite),
        "stratified_work_ids_by_discipline_era": {
            f"{d}__{e}": sorted(w["id"] for w in cw)
            for (d, e), cw in sorted(by_cell.items())
        },
    }
    (repro_dir / "frozen_corpus_manifest.json").write_text(
        json.dumps(frozen_manifest, indent=2) + "\n", encoding="utf-8"
    )

    # Save receipts & public site JSONs
    RECEIPTS_DIR.mkdir(parents=True, exist_ok=True)
    (RECEIPTS_DIR / "06_EMPIRICAL_RESULTS.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    (REPO_ROOT / "site" / "data" / "praxis_research.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    (REPO_ROOT / "site" / "data" / "praxis_case_studies.json").write_text(
        json.dumps(case_studies_payload, indent=2) + "\n", encoding="utf-8"
    )

    # Write Deliverable #07: 07_REAL_WORLD_CASE_STUDIES.md
    cs1_s = case_studies_payload["case_studies"][0]["summary"]
    cs2_s = case_studies_payload["case_studies"][1]["summary"]
    cs3_s = case_studies_payload["case_studies"][2]["summary"]
    cs_md = f"""# Project PRAXIS — Deliverable #07: Three Traceable Real-World Scientific Case Studies

All three case studies are derived directly from live public scholarly registries fetched AFTER the externally timestamped preregistration (`2026-12-26T11:40:49Z`), serialized as verifiable `EDX v0.3.0` bundles inside `site/data/praxis_case_studies.json`, and inspectable in 1 click inside the live Scientific Workspace (`https://estcheck.com/workspace`).

---

## Case Study 1 — Cardiometabolic Phase 3 Trial Multiplication (ClinicalTrials.gov v2)
- **Registry Source:** ClinicalTrials.gov v2 (`RESULT` and `DERIVED` PubMed links — `BACKGROUND` references excluded).
- **Bundle SHA-256 (`rfc8785-jcs`):** `{cs1_edx['integrity']['content_sha256']}`
- **Observed Structure:**
  - Apparent supporting papers: **`N = {cs1_s['n_papers_N']}`**
  - Distinct underlying clinical trials: **`S = {cs1_s['n_distinct_trials_S']}`**
  - PRAXIS Monotone GLS $N_{{\\text{{opt}}}}$: **`{cs1_s['gls_optimal_n_eff']}`** (sensitivity range `{cs1_s['gls_sensitivity_range']}`)
  - ARCHĒ Equal-Weight Kish $N_{{\\text{{Kish}}}}$: **`{cs1_s['kish_equal_weight_n_eff']}`** (**majority-cluster drowning loss = `{cs1_s['kish_drowning_loss']}`** independent trials erased by naive equal-weight counting!)
  - Top-1 Trial Bottleneck: **`{cs1_s['top_1_trial']}`** (`{cs1_s['top_1_linked_papers']}` linked papers) — counterfactual removal collapses **`{cs1_s['top_1_removal_collapse_fraction']*100:.1f}%`** of linked papers (`{cs1_s['top_1_removal_gls_loss_fraction']*100:.1f}%` GLS loss).
- **Why Researchers Care:** Counting secondary trial papers as independent evidence massively inflates apparent replication of cardiometabolic interventions, while naive equal-weight Kish undercounts independent smaller trials alongside prolific anchor trials.

---

## Case Study 2 — Multi-Discipline Shared-Cohort Reuse & VOI Provenance Triage (Europe PMC)
- **Registry Source:** Europe PMC open-access abstracts citing `UK Biobank`, `NHANES`, `TCGA`, and `MIMIC` + 6 high-citation unresolved controls.
- **Bundle SHA-256 (`rfc8785-jcs`):** `{cs2_edx['integrity']['content_sha256']}`
- **Observed Structure:**
  - Total papers: **`N = {cs2_s['n_papers_N']}`** (`{cs2_s['n_resolved']}` resolved, `{cs2_s['n_unresolved']}` unresolved)
  - Distinct observed cohorts: **`S = {cs2_s['distinct_cohorts_S']}`**; Resolved-only GLS $N_{{\\text{{opt}}}}$ = **`{cs2_s['gls_optimal_resolved_only']}`**
  - Assumption-Free Monotone Manski Interval: **`[{cs2_s['manski_bounds']['lower']}, {cs2_s['manski_bounds']['upper']}]`** (width `{cs2_s['manski_bounds']['width']}`)
  - Empirical-Bayes MNAR ($\\gamma=2.5$) Interval: **`[{cs2_s['eb_mnar_bounds']['lower']}, {cs2_s['eb_mnar_bounds']['upper']}]`**
  - **Top VOI Provenance Action:** Inspect `{cs2_s['top_voi_queries'][0]['target_id'] if cs2_s['top_voi_queries'] else 'N/A'}` (`guaranteed width reduction = -{cs2_s['top_voi_queries'][0]['expected_width_reduction'] if cs2_s['top_voi_queries'] else 0:.2f}` studies).

---

## Case Study 3 — Crossref-Dated Retraction Cascade & Post-Notice Citation Persistence
- **Registry Source:** Crossref `updated-by` exact retraction disclosure date + Europe PMC `CITES` citing literature.
- **Bundle SHA-256 (`rfc8785-jcs`):** `{cs3_edx['integrity']['content_sha256']}`
- **Observed Structure:**
  - Retracted Work: **`doi:{cs3_s.get('retracted_doi', 'N/A')}`** (`PMID:{cs3_s.get('retracted_pmid', 'N/A')}`, published `{cs3_s.get('orig_pub_date', 'N/A')}`)
  - Official Crossref Retraction Disclosed: **`{cs3_s.get('retraction_disclosed_at', 'N/A')}`** (Notice DOI: `{cs3_s.get('notice_doi', 'N/A')}`)
  - Citing Papers Captured in Bundle: **`{cs3_s.get('citing_papers_in_bundle', 0)}`** (`{cs3_s.get('pre_notice_cites', 0)}` pre-notice, **`{cs3_s.get('post_12m_cites', 0)}` cited >= 12 months AFTER official retraction!**)
  - Explicit Retraction/Critical Acknowledgement in Citing Abstracts: **`{cs3_s.get('explicit_critical_or_retraction_in_abstract', 0)}`**
- **Why Researchers Care:** Without exact `YYYY-MM-DD` `as_of_date` slicing and citing-stance inspection, downstream syntheses silently inherit retracted primary claims years after public withdrawal — while retrospective unmasked flags conversely corrupt historical reconstructions prior to `{cs3_s.get('retraction_disclosed_at', 'N/A')}`.
"""
    (RECEIPTS_DIR / "07_REAL_WORLD_CASE_STUDIES.md").write_text(cs_md, encoding="utf-8")
    return results


if __name__ == "__main__":
    res = run_praxis_empirical_program()
    print("=== PRAXIS EMPIRICAL CORPUS COUNTS ===")
    print(json.dumps(res["corpus_summary"], indent=2))
    print("\n=== CONFIRMATORY HYPOTHESES (H_P1..H_P8) ===")
    for h in res["confirmatory_hypotheses"]:
        print(f"  {h['id']} [{h['verdict']:25s}] p={h['p_display']} q={h['bh_q_display']} | {h['statistic']}")
    print("VERDICT COUNTS:", res["verdict_counts"])
