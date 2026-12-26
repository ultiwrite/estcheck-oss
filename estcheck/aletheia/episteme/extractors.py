# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Live and offline-reproducible evidence-origin, meta-analysis, AI-benchmark, and retraction-context extractors.

All remote fetches use polite User-Agent headers, zero paid APIs, and local
deterministic disk caching so runs are idempotent, resumable, and reproducible.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import requests

from estcheck.aletheia.episteme.graph import DependencyEdge, EvidenceDependencyGraph

DEFAULT_USER_AGENT = "EstCheck-Aletheia-Episteme/0.6.0 (https://estcheck.com; Apache-2.0; mailto:research@estcheck.com)"

# ---------------------------------------------------------------------------
# Curated Cohort, Dataset, IV-Source, and Software-Pipeline Ontologies
# ---------------------------------------------------------------------------

COHORT_AND_DATASET_PATTERNS: list[tuple[str, str, str, re.Pattern[str]]] = [
    # (origin_id, origin_type, canonical_name, compiled_regex)
    ("cohort:uk_biobank", "cohort", "UK Biobank", re.compile(r"\bUK\s*Biobank\b|\bUKB\b(?=\s+(?:cohort|participants|data|GWAS|biobank|study|samples))", re.I)),
    ("cohort:finngen", "cohort", "FinnGen", re.compile(r"\bFinnGen\b", re.I)),
    ("iv:ieu_opengwas", "iv_source", "IEU OpenGWAS Project", re.compile(r"\b(?:IEU\s+Open\s*GWAS|MRC\s+IEU|gwas\.mrcieu\.ac\.uk|ieu-[ab]-\d+)\b", re.I)),
    ("iv:gwas_catalog", "iv_source", "NHGRI-EBI GWAS Catalog", re.compile(r"\b(?:GWAS\s+Catalog|ebi\.ac\.uk/gwas)\b", re.I)),
    ("cohort:nhanes", "cohort", "NHANES (National Health and Nutrition Examination Survey)", re.compile(r"\b(?:NHANES|National\s+Health\s+and\s+Nutrition\s+Examination\s+Survey)\b", re.I)),
    ("cohort:tcga", "public_dataset", "The Cancer Genome Atlas (TCGA)", re.compile(r"\b(?:TCGA|The\s+Cancer\s+Genome\s+Atlas)\b", re.I)),
    ("cohort:gtex", "public_dataset", "GTEx (Genotype-Tissue Expression)", re.compile(r"\b(?:GTEx|Genotype-Tissue\s+Expression)\b", re.I)),
    ("cohort:mimic_iv", "cohort", "MIMIC-IV Critical Care Database", re.compile(r"\bMIMIC[\s-]*IV\b", re.I)),
    ("cohort:mimic_iii", "cohort", "MIMIC-III Critical Care Database", re.compile(r"\bMIMIC[\s-]*(?:III|3)\b", re.I)),
    ("cohort:eicu", "cohort", "eICU Collaborative Research Database", re.compile(r"\beICU(?:-CRD)?\b", re.I)),
    ("cohort:seer", "public_dataset", "SEER (Surveillance, Epidemiology, and End Results)", re.compile(r"\bSEER\b(?=\s+(?:database|registry|program|cohort|data|cancer|patients))|\bSurveillance,\s+Epidemiology,\s+and\s+End\s+Results\b", re.I)),
    ("cohort:charls", "cohort", "CHARLS (China Health and Retirement Longitudinal Study)", re.compile(r"\b(?:CHARLS|China\s+Health\s+and\s+Retirement\s+Longitudinal\s+Study)\b", re.I)),
    ("cohort:clhls", "cohort", "CLHLS (Chinese Longitudinal Healthy Longevity Survey)", re.compile(r"\b(?:CLHLS|Chinese\s+Longitudinal\s+Healthy\s+Longevity\s+Survey)\b", re.I)),
    ("cohort:hrs", "cohort", "HRS (Health and Retirement Study)", re.compile(r"\bHealth\s+and\s+Retirement\s+Study\b", re.I)),
    ("cohort:elsa", "cohort", "ELSA (English Longitudinal Study of Ageing)", re.compile(r"\bEnglish\s+Longitudinal\s+Study\s+of\s+Ageing\b", re.I)),
    ("cohort:share", "cohort", "SHARE (Survey of Health, Ageing and Retirement in Europe)", re.compile(r"\bSurvey\s+of\s+Health,\s+Ageing\s+and\s+Retirement\s+in\s+Europe\b", re.I)),
    ("cohort:biobank_japan", "cohort", "BioBank Japan (BBJ)", re.compile(r"\b(?:BioBank\s+Japan|BBJ\s+cohort)\b", re.I)),
    ("cohort:mvp", "cohort", "Million Veteran Program (MVP)", re.compile(r"\bMillion\s+Veteran\s+Program\b", re.I)),
    ("cohort:all_of_us", "cohort", "All of Us Research Program", re.compile(r"\bAll\s+of\s+Us\s+(?:Research\s+Program|cohort|database)\b", re.I)),
    ("cohort:framingham", "cohort", "Framingham Heart Study", re.compile(r"\bFramingham\s+(?:Heart|Offspring)\s+Study\b", re.I)),
    ("cohort:aric", "cohort", "ARIC (Atherosclerosis Risk in Communities)", re.compile(r"\bAtherosclerosis\s+Risk\s+in\s+Communities\b|\bARIC\s+(?:cohort|study)\b", re.I)),
    ("cohort:mesa", "cohort", "MESA (Multi-Ethnic Study of Atherosclerosis)", re.compile(r"\bMulti-Ethnic\s+Study\s+of\s+Atherosclerosis\b", re.I)),
    ("cohort:rotterdam", "cohort", "Rotterdam Study", re.compile(r"\bRotterdam\s+Study\b", re.I)),
    ("cohort:whi", "cohort", "Women's Health Initiative (WHI)", re.compile(r"\bWomen['’]s\s+Health\s+Initiative\b", re.I)),
    ("cohort:nhs", "cohort", "Nurses' Health Study", re.compile(r"\bNurses['’]\s+Health\s+Study\b", re.I)),
    ("cohort:epic", "cohort", "EPIC (European Prospective Investigation into Cancer)", re.compile(r"\bEuropean\s+Prospective\s+Investigation\s+into\s+Cancer\b", re.I)),
    ("cohort:alspac", "cohort", "ALSPAC (Avon Longitudinal Study)", re.compile(r"\b(?:ALSPAC|Avon\s+Longitudinal\s+Study)\b", re.I)),
    ("cohort:abcd", "cohort", "ABCD Study", re.compile(r"\bAdolescent\s+Brain\s+Cognitive\s+Development\b|\bABCD\s+(?:Study|cohort)\b", re.I)),
    ("cohort:knhanes", "cohort", "KNHANES (Korea NHANES)", re.compile(r"\b(?:KNHANES|Korea\s+National\s+Health\s+and\s+Nutrition\s+Examination\s+Survey)\b", re.I)),
    ("cohort:ckb", "cohort", "China Kadoorie Biobank", re.compile(r"\bChina\s+Kadoorie\s+Biobank\b", re.I)),
    ("cohort:gbd", "public_dataset", "Global Burden of Disease (GBD)", re.compile(r"\bGlobal\s+Burden\s+of\s+Disease\b", re.I)),
    ("cohort:diagram", "iv_source", "DIAGRAM Consortium GWAS", re.compile(r"\bDIAGRAM\s+(?:consortium|GWAS)\b", re.I)),
    ("cohort:cardiogram", "iv_source", "CARDIoGRAMplusC4D Consortium", re.compile(r"\bCARDIoGRAM(?:plusC4D)?\b", re.I)),
    ("cohort:giant", "iv_source", "GIANT Consortium GWAS", re.compile(r"\bGIANT\s+(?:consortium|GWAS)\b", re.I)),
    ("cohort:pgc", "iv_source", "Psychiatric Genomics Consortium (PGC)", re.compile(r"\bPsychiatric\s+Genomics\s+Consortium\b", re.I)),
    ("cohort:mibiogen", "iv_source", "MiBioGen Consortium", re.compile(r"\bMiBioGen\b", re.I)),
    ("cohort:eqtlgen", "iv_source", "eQTLGen Consortium", re.compile(r"\beQTLGen\b", re.I)),
    ("cohort:decode", "cohort", "deCODE Genetics", re.compile(r"\bdeCODE\s+(?:genetics|cohort|study|proteomics)\b", re.I)),
    ("cohort:geo", "public_dataset", "NCBI Gene Expression Omnibus (GEO)", re.compile(r"\bGene\s+Expression\s+Omnibus\b|\bGEO\s+database\b", re.I)),
    ("cohort:icgc", "public_dataset", "ICGC (International Cancer Genome Consortium)", re.compile(r"\bInternational\s+Cancer\s+Genome\s+Consortium\b|\bICGC\s+(?:database|cohort)\b", re.I)),
    ("cohort:cbioportal", "public_dataset", "cBioPortal", re.compile(r"\bcBioPortal\b", re.I)),
    ("cohort:cptac", "public_dataset", "CPTAC", re.compile(r"\bCPTAC\b", re.I)),
    ("cohort:physionet", "public_dataset", "PhysioNet", re.compile(r"\bPhysioNet\b", re.I)),
    ("cohort:biolincc", "public_dataset", "NHLBI BioLINCC", re.compile(r"\bBioLINCC\b", re.I)),
]

SOFTWARE_PIPELINE_PATTERNS: list[tuple[str, str, re.Pattern[str]]] = [
    ("pipe:twosamplemr", "TwoSampleMR (R)", re.compile(r"\bTwoSampleMR\b", re.I)),
    ("pipe:mr_presso", "MR-PRESSO", re.compile(r"\bMR[\s-]*PRESSO\b", re.I)),
    ("pipe:mendelianrandomization_r", "MendelianRandomization (R)", re.compile(r"\bMendelianRandomization\s+package\b", re.I)),
    ("pipe:plink", "PLINK", re.compile(r"\bPLINK(?:\s*2(?:\.\d+)?)?\b")),
    ("pipe:deseq2", "DESeq2", re.compile(r"\bDESeq2\b")),
    ("pipe:limma", "limma (Bioconductor)", re.compile(r"\blimma\b")),
    ("pipe:seurat", "Seurat", re.compile(r"\bSeurat\b")),
    ("pipe:cibersort", "CIBERSORT", re.compile(r"\bCIBERSORTx?\b", re.I)),
    ("pipe:gepia", "GEPIA / GEPIA2", re.compile(r"\bGEPIA2?\b")),
    ("pipe:timer", "TIMER / TIMER2.0", re.compile(r"\bTIMER\s*2\.0\b|\bTIMER\s+database\b")),
    ("pipe:r_stats", "R Statistical Environment", re.compile(r"\bR\s+(?:software|version\s+[34]\.\d+|package|studio)\b|\bRStudio\b", re.I)),
    ("pipe:spss", "IBM SPSS", re.compile(r"\bSPSS\b")),
    ("pipe:stata", "Stata", re.compile(r"\bStata(?:\s+\d+)?\b")),
    ("pipe:sas", "SAS", re.compile(r"\bSAS\s+(?:software|version|9\.\d|Enterprise|Institute)\b", re.I)),
    ("pipe:python_ml", "Python / scikit-learn", re.compile(r"\bscikit[\s-]*learn\b|\bsklearn\b|\bXGBoost\b|\bLightGBM\b", re.I)),
    ("pipe:pytorch", "PyTorch", re.compile(r"\bPyTorch\b", re.I)),
    ("pipe:tensorflow", "TensorFlow / Keras", re.compile(r"\b(?:TensorFlow|Keras)\b", re.I)),
    ("pipe:revman", "Review Manager (RevMan)", re.compile(r"\b(?:RevMan|Review\s+Manager)\b", re.I)),
    ("pipe:metafor", "metafor / meta (R)", re.compile(r"\bmetafor\b|\bR\s+package\s+['\"`]?meta['\"`]?\b", re.I)),
]

ACCESSION_REGEXES: list[tuple[str, re.Pattern[str]]] = [
    ("NCBI_GEO", re.compile(r"\bGSE\d{4,7}\b")),
    ("NCBI_BIOPROJECT", re.compile(r"\bPRJNA\d{5,8}\b")),
    ("ClinicalTrials.gov", re.compile(r"\bNCT\d{8}\b")),
    ("dbGaP", re.compile(r"\bphs\d{6}(?:\.v\d+)?\b")),
    ("EGA", re.compile(r"\bEGAS\d{11}\b")),
    ("IEU_OpenGWAS", re.compile(r"\b(?:ieu-[ab]-\d+|ukb-[abde]-\d+|finn-b-[A-Z0-9_]+|ebi-a-GCST\d+)\b")),
    ("GWAS_Catalog", re.compile(r"\bGCST\d{6,9}\b")),
    ("Zenodo", re.compile(r"\b10\.5281/zenodo\.\d+\b")),
]

# AI Benchmarks, Model Families & Harnesses (Campaign J)
AI_BENCHMARK_PATTERNS: list[tuple[str, str, re.Pattern[str]]] = [
    ("bench:mmlu", "MMLU", re.compile(r"\bMMLU(?:[\s-]Pro)?\b")),
    ("bench:gsm8k", "GSM8K", re.compile(r"\bGSM[\s-]?8K\b", re.I)),
    ("bench:math", "MATH (Hendrycks)", re.compile(r"\bMATH(?:[\s-]500)?\b(?=\s+(?:benchmark|dataset|problems|tasks|accuracy|score)|[,;)\s]+(?:GSM|MMLU|AIME|GPQA|ARC))|\bAIME\s*202[45]\b")),
    ("bench:humaneval", "HumanEval", re.compile(r"\bHumanEval\+?\b", re.I)),
    ("bench:mbpp", "MBPP", re.compile(r"\bMBPP\+?\b")),
    ("bench:swe_bench", "SWE-bench", re.compile(r"\bSWE[\s-]bench(?:\s+(?:Verified|Lite|Multimodal))?\b", re.I)),
    ("bench:gpqa", "GPQA", re.compile(r"\bGPQA(?:\s+Diamond)?\b", re.I)),
    ("bench:arc", "ARC (AI2 Reasoning Challenge)", re.compile(r"\bARC[\s-](?:Challenge|Easy|C|E|AGI)\b")),
    ("bench:hellaswag", "HellaSwag", re.compile(r"\bHellaSwag\b", re.I)),
    ("bench:truthfulqa", "TruthfulQA", re.compile(r"\bTruthfulQA\b", re.I)),
    ("bench:bigbench", "BIG-Bench / BBH", re.compile(r"\b(?:BIG[\s-]Bench(?:\s+Hard)?|BBH)\b", re.I)),
    ("bench:mt_bench", "MT-Bench / AlpacaEval", re.compile(r"\b(?:MT[\s-]Bench|AlpacaEval|Arena[\s-]Hard)\b", re.I)),
    ("bench:livecodebench", "LiveCodeBench", re.compile(r"\bLiveCodeBench\b", re.I)),
    ("bench:imagenet", "ImageNet", re.compile(r"\bImageNet(?:[\s-](?:1K|21K|22K|V2|R|A|C|Sketch))?\b", re.I)),
    ("bench:coco", "MS COCO", re.compile(r"\b(?:MS[\s-])?COCO(?:\s*201[47])?\b")),
    ("bench:cifar", "CIFAR-10 / CIFAR-100", re.compile(r"\bCIFAR[\s-]?(?:10|100)\b", re.I)),
    ("bench:ade20k", "ADE20K", re.compile(r"\bADE20K\b", re.I)),
    ("bench:cityscapes", "Cityscapes", re.compile(r"\bCityscapes\b", re.I)),
    ("bench:chexpert", "CheXpert", re.compile(r"\bCheXpert\b", re.I)),
    ("bench:mimic_cxr", "MIMIC-CXR", re.compile(r"\bMIMIC[\s-]CXR\b", re.I)),
    ("bench:chestxray14", "NIH ChestX-ray14", re.compile(r"\bChestX[\s-]?ray[\s-]?(?:8|14)\b", re.I)),
    ("bench:isic", "ISIC Skin Lesion", re.compile(r"\bISIC[\s-]?(?:201[6-9]|202[0-4])\b")),
    ("bench:brats", "BraTS", re.compile(r"\bBraTS(?:\s*20\d\d)?\b")),
    ("bench:medqa", "MedQA / USMLE", re.compile(r"\b(?:MedQA|PubMedQA|MedMCQA)\b", re.I)),
    ("bench:squad", "SQuAD", re.compile(r"\bSQuAD(?:\s*[12]\.0)?\b")),
    ("bench:glue", "GLUE / SuperGLUE", re.compile(r"\b(?:Super)?GLUE\b")),
    ("bench:msmarco", "MS MARCO / BEIR", re.compile(r"\b(?:MS[\s-]MARCO|BEIR)\b", re.I)),
    ("bench:vqa", "VQA / MMMU / DocVQA", re.compile(r"\b(?:VQAv2|MMMU|DocVQA|ChartQA|MathVista|TextVQA)\b")),
]

AI_MODEL_FAMILY_PATTERNS: list[tuple[str, str, re.Pattern[str]]] = [
    ("model:gpt4", "OpenAI GPT-4 / o1 / o3", re.compile(r"\b(?:GPT[\s-]?4[ov]?|GPT[\s-]?3\.5|o1[\s-](?:mini|preview)|o3[\s-]mini)\b", re.I)),
    ("model:llama", "Meta Llama family", re.compile(r"\bLlama[\s-]?(?:2|3(?:\.[123])?)\b", re.I)),
    ("model:qwen", "Alibaba Qwen family", re.compile(r"\bQwen[\s-]?(?:1\.5|2(?:\.5)?|3)\b", re.I)),
    ("model:claude", "Anthropic Claude family", re.compile(r"\bClaude[\s-]?(?:2|3(?:\.[57])?)\b", re.I)),
    ("model:gemini", "Google Gemini / Gemma family", re.compile(r"\b(?:Gemini[\s-]?(?:1\.5|2\.0|Pro|Ultra)|Gemma[\s-]?[23]?)\b", re.I)),
    ("model:deepseek", "DeepSeek family", re.compile(r"\bDeepSeek[\s-]?(?:R1|V[23]|Coder|Math)?\b", re.I)),
    ("model:mistral", "Mistral / Mixtral family", re.compile(r"\b(?:Mistral|Mixtral)\b", re.I)),
    ("model:bert", "BERT / RoBERTa / DeBERTa", re.compile(r"\b(?:BERT|RoBERTa|DeBERTa|BioBERT|PubMedBERT)\b")),
    ("model:vit_clip", "ViT / CLIP / DINOv2", re.compile(r"\b(?:ViT|CLIP|DINOv2|Swin|SigLIP)\b")),
    ("model:resnet", "ResNet / DenseNet / EfficientNet", re.compile(r"\b(?:ResNet|DenseNet|EfficientNet|ConvNeXt|U-Net)\b")),
]

AI_HARNESS_PATTERNS: list[tuple[str, str, re.Pattern[str]]] = [
    ("harness:lm_eval", "EleutherAI lm-evaluation-harness", re.compile(r"\blm[\s-]?eval(?:uation)?[\s-]?harness\b", re.I)),
    ("harness:helm", "Stanford HELM", re.compile(r"\bHELM\s+(?:benchmark|framework|evaluation)\b", re.I)),
    ("harness:llm_judge", "LLM-as-a-Judge (GPT-4 Judge)", re.compile(r"\bLLM[\s-]as[\s-]a[\s-]judge\b|\bGPT[\s-]?4\s+(?:as\s+a\s+)?judge\b", re.I)),
    ("harness:vllm", "vLLM", re.compile(r"\bvLLM\b")),
    ("harness:hf_transformers", "HuggingFace Transformers", re.compile(r"\bHugging\s*Face\b|\bTransformers\s+library\b", re.I)),
]


class EpistemeCache:
    """Deterministic disk cache for resumable, idempotent public API queries."""

    def __init__(self, cache_dir: str | Path, min_interval_s: float = 0.25) -> None:
        self.root = Path(cache_dir)
        self.root.mkdir(parents=True, exist_ok=True)
        self.min_interval_s = min_interval_s
        self._last_req = 0.0
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": DEFAULT_USER_AGENT})
        self.stats = {"cache_hits": 0, "network_fetches": 0, "errors": 0}

    def _key_path(self, namespace: str, key: str, ext: str) -> Path:
        ns_dir = self.root / namespace
        ns_dir.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]
        return ns_dir / f"{digest}.{ext}"

    def get_text(self, namespace: str, url: str, *, ext: str = "txt", timeout: int = 30) -> str | None:
        fp = self._key_path(namespace, url, ext)
        if fp.is_file():
            self.stats["cache_hits"] += 1
            return fp.read_text(encoding="utf-8", errors="replace")
        elapsed = time.time() - self._last_req
        if elapsed < self.min_interval_s:
            time.sleep(self.min_interval_s - elapsed)
        try:
            resp = self.session.get(url, timeout=timeout)
            self._last_req = time.time()
            if resp.status_code == 429:
                time.sleep(1.5)
                resp = self.session.get(url, timeout=timeout)
                self._last_req = time.time()
            if resp.status_code != 200:
                self.stats["errors"] += 1
                return None
            self.stats["network_fetches"] += 1
            fp.write_text(resp.text, encoding="utf-8")
            return resp.text
        except Exception:
            self.stats["errors"] += 1
            return None

    def get_json(self, namespace: str, url: str, *, timeout: int = 30) -> Any | None:
        txt = self.get_text(namespace, url, ext="json", timeout=timeout)
        if not txt:
            return None
        try:
            return json.loads(txt)
        except ValueError:
            return None


# ---------------------------------------------------------------------------
# JATS XML Parsing Helpers (NCBI PMC Open Access)
# ---------------------------------------------------------------------------

def _elem_text(elem: ET.Element | None) -> str:
    if elem is None:
        return ""
    return re.sub(r"\s+", " ", " ".join(elem.itertext())).strip()


def _is_primary_methods_section(sec_title: str, sec_type: str) -> bool:
    comb = f"{sec_title} {sec_type}".lower()
    return any(
        kw in comb
        for kw in (
            "method", "material", "data", "cohort", "study population",
            "participant", "source", "availability", "statistical", "design",
            "database", "genetic", "gwas", "sample", "subject",
        )
    )


def parse_jats_article_metadata(root: ET.Element) -> dict[str, Any]:
    """Extract PMCID, DOI, PMID, title, journal, pub_year, and institutions from JATS XML."""
    article_meta = root.find(".//article-meta")
    pmcid = None
    doi = None
    pmid = None
    if article_meta is not None:
        for aid in article_meta.findall("article-id"):
            t = (aid.attrib.get("pub-id-type") or "").lower()
            v = (aid.text or "").strip()
            if t == "pmc":
                pmcid = v if v.upper().startswith("PMC") else f"PMC{v}"
            elif t == "doi":
                doi = v.lower()
            elif t == "pmid":
                pmid = v

    title_el = root.find(".//article-meta/title-group/article-title")
    title = _elem_text(title_el)
    journal_el = root.find(".//journal-meta//journal-title")
    journal = _elem_text(journal_el)

    pub_year = None
    pub_date_iso = None
    if article_meta is not None:
        prio_order = {"epub": 0, "ppub": 1, "ecorrected": 2, "collection": 3}
        candidates: list[tuple[int, int, int, int]] = []
        for pdate in article_meta.findall("pub-date"):
            yr_el = pdate.find("year")
            if yr_el is not None and (yr_el.text or "").strip().isdigit():
                yr = int(yr_el.text.strip())
                if 1900 <= yr <= 2030:
                    mo_el = pdate.find("month")
                    dy_el = pdate.find("day")
                    mo = int(mo_el.text.strip()) if (mo_el is not None and (mo_el.text or "").strip().isdigit()) else 12
                    dy = int(dy_el.text.strip()) if (dy_el is not None and (dy_el.text or "").strip().isdigit()) else 28
                    mo = max(1, min(12, mo))
                    dy = max(1, min(31, dy))
                    ptype = (pdate.attrib.get("pub-type") or pdate.attrib.get("date-type") or "").lower()
                    candidates.append((prio_order.get(ptype, 5), yr, mo, dy))
        if candidates:
            candidates.sort()
            _, yr, mo, dy = candidates[0]
            pub_year = yr
            pub_date_iso = f"{yr:04d}-{mo:02d}-{dy:02d}"

    affiliations = []
    for aff in root.findall(".//article-meta//aff"):
        txt = _elem_text(aff)
        if txt:
            affiliations.append(txt[:200])

    return {
        "pmcid": pmcid,
        "doi": doi,
        "pmid": pmid,
        "title": title,
        "journal": journal,
        "pub_year": pub_year,
        "pub_date_iso": pub_date_iso,
        "affiliations": affiliations[:8],
    }


def extract_evidence_origins_from_jats(xml_text: str, *, pub_id_override: str | None = None) -> dict[str, Any]:
    """Extract CONFIRMED vs INFERRED evidence origins, repository accessions, and software pipelines from JATS XML."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return {"ok": False, "error": "xml_parse_error"}

    meta = parse_jats_article_metadata(root)
    pub_id = pub_id_override or meta.get("pmcid") or meta.get("doi") or "unknown"

    # Collect section-labeled text chunks
    sections: list[tuple[str, bool, str]] = []
    abstract_el = root.find(".//article-meta/abstract")
    if abstract_el is not None:
        sections.append(("Abstract", False, _elem_text(abstract_el)))

    body = root.find(".//body")
    if body is not None:
        top_secs = body.findall("sec")
        if top_secs:
            for sec in top_secs:
                stitle = _elem_text(sec.find("title")) or "Body"
                stype = sec.attrib.get("sec-type", "")
                sections.append((stitle, _is_primary_methods_section(stitle, stype), _elem_text(sec)))
        else:
            sections.append(("Body", True, _elem_text(body)))

    # Data availability / notes / back matter
    for notes in root.findall(".//back//notes") + root.findall(".//back//sec") + root.findall(".//article-meta//custom-meta"):
        ntitle = _elem_text(notes.find("title")) or notes.attrib.get("notes-type", "Data Availability")
        ntext = _elem_text(notes)
        if ntext and any(k in (ntitle + " " + ntext[:120]).lower() for k in ("data", "availab", "code", "deposit", "accession", "fund")):
            sections.append((ntitle or "Data Availability", True, ntext))

    origin_hits: dict[str, dict[str, Any]] = {}
    pipeline_hits: dict[str, dict[str, Any]] = {}
    accession_hits: dict[str, dict[str, Any]] = {}

    for sec_name, is_methods, text in sections:
        if not text:
            continue
        for oid, otype, cname, pat in COHORT_AND_DATASET_PATTERNS:
            m = pat.search(text)
            if not m:
                continue
            start = max(0, m.start() - 60)
            end = min(len(text), m.end() + 100)
            excerpt = text[start:end].strip()
            state = "CONFIRMED" if is_methods else "INFERRED"
            conf = 0.92 if is_methods else 0.72
            prev = origin_hits.get(oid)
            if prev is None or (prev["dependency_state"] != "CONFIRMED" and state == "CONFIRMED"):
                origin_hits[oid] = {
                    "origin_id": oid,
                    "origin_type": otype,
                    "canonical_name": cname,
                    "dependency_state": state,
                    "confidence": conf,
                    "section": sec_name[:80],
                    "excerpt": excerpt[:220],
                }

        for pid_sw, cname_sw, pat_sw in SOFTWARE_PIPELINE_PATTERNS:
            m = pat_sw.search(text)
            if not m:
                continue
            state = "CONFIRMED" if is_methods else "INFERRED"
            conf = 0.90 if is_methods else 0.70
            prev = pipeline_hits.get(pid_sw)
            if prev is None or (prev["dependency_state"] != "CONFIRMED" and state == "CONFIRMED"):
                pipeline_hits[pid_sw] = {
                    "origin_id": pid_sw,
                    "origin_type": "software_pipeline",
                    "canonical_name": cname_sw,
                    "dependency_state": state,
                    "confidence": conf,
                    "section": sec_name[:80],
                }

        for repo, pat_acc in ACCESSION_REGEXES:
            for m in pat_acc.finditer(text):
                acc = m.group(0)
                aid = f"accession:{repo.lower()}:{acc}"
                if aid not in accession_hits:
                    accession_hits[aid] = {
                        "origin_id": aid,
                        "origin_type": "repository_accession",
                        "canonical_name": f"{repo}:{acc}",
                        "repository": repo,
                        "accession": acc,
                        "dependency_state": "CONFIRMED",
                        "confidence": 0.97,
                        "section": sec_name[:80],
                    }

    return {
        "ok": True,
        "pub_id": pub_id,
        "metadata": meta,
        "origins": list(origin_hits.values()),
        "accessions": list(accession_hits.values()),
        "pipelines": list(pipeline_hits.values()),
        "has_methods_section": any(im for _, im, _ in sections),
    }


def extract_meta_analysis_primary_studies_from_jats(xml_text: str, *, review_id_override: str | None = None) -> dict[str, Any]:
    """Campaign I Extractor: parse a systematic review / meta-analysis JATS XML to extract primary-study references.

    Prioritizes references explicitly cited inside <table-wrap> (Characteristics of Included Studies)
    as `CONFIRMED` included primary studies; falls back to Results/Forest-plot xrefs (`CONFIRMED`)
    or full `<ref-list>` (`INFERRED` if no included-studies table is marked up in XML).
    """
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return {"ok": False, "error": "xml_parse_error"}

    meta = parse_jats_article_metadata(root)
    review_id = review_id_override or meta.get("pmcid") or meta.get("doi") or "unknown"

    # Build rid -> canonical study key map from <ref-list>
    rid_to_study: dict[str, dict[str, Any]] = {}
    for ref in root.findall(".//ref-list//ref"):
        rid = ref.attrib.get("id")
        if not rid:
            continue
        doi = None
        pmid = None
        for pid in ref.findall(".//pub-id"):
            t = (pid.attrib.get("pub-id-type") or "").lower()
            val = (pid.text or "").strip().lower()
            if t == "doi" and val:
                doi = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", val).rstrip(".")
            elif t == "pmid" and val:
                pmid = val

        yr_el = ref.find(".//year")
        yr = (yr_el.text or "").strip()[:4] if yr_el is not None else ""
        surname_el = ref.find(".//surname")
        surname = (surname_el.text or "").strip().lower() if surname_el is not None else ""
        title_el = ref.find(".//article-title")
        atitle = _elem_text(title_el)

        if doi:
            canon_id = f"doi:{doi}"
            id_type = "doi"
        elif pmid:
            canon_id = f"pmid:{pmid}"
            id_type = "pmid"
        elif surname and yr and atitle:
            slug = re.sub(r"[^a-z0-9]+", "", atitle.lower())[:36]
            canon_id = f"bib:{surname}:{yr}:{slug}"
            id_type = "author_year_title"
        else:
            continue

        rid_to_study[rid] = {
            "study_id": canon_id,
            "id_type": id_type,
            "doi": doi,
            "pmid": pmid,
            "year": int(yr) if yr.isdigit() else None,
            "first_author": surname,
            "title": atitle[:140],
        }

    # Find references cited inside <table-wrap> (typically Table 1: Characteristics of included studies)
    table_rids: set[str] = set()
    for tw in root.findall(".//table-wrap"):
        cap = _elem_text(tw.find("caption")).lower()
        # Exclude PRISMA checklist tables if possible, keep included-study tables
        if "prisma" in cap or "search strategy" in cap:
            continue
        rids_in_table = {
            xr.attrib.get("rid")
            for xr in tw.findall(".//xref[@ref-type='bibr']")
            if xr.attrib.get("rid") in rid_to_study
        }
        if len(rids_in_table) >= 3:
            table_rids.update(rids_in_table)

    # Also check Results section xrefs as secondary signal if table_rids is small
    results_rids: set[str] = set()
    for sec in root.findall(".//body//sec"):
        stitle = _elem_text(sec.find("title")).lower()
        if "result" in stitle or "characteristic" in stitle or "included stud" in stitle:
            for xr in sec.findall(".//xref[@ref-type='bibr']"):
                rid = xr.attrib.get("rid")
                if rid in rid_to_study:
                    results_rids.add(rid)

    if len(table_rids) >= 4:
        selected_rids = table_rids
        extraction_mode = "table_wrap_included_studies"
        state = "CONFIRMED"
    elif len(results_rids) >= 4:
        selected_rids = results_rids
        extraction_mode = "results_section_bibr_xrefs"
        state = "INFERRED"
    else:
        selected_rids = set(rid_to_study.keys())
        extraction_mode = "full_reflist_fallback"
        state = "INFERRED"

    studies = [rid_to_study[r] for r in sorted(selected_rids) if r in rid_to_study]
    unique_studies = {s["study_id"]: s for s in studies}
    return {
        "ok": True,
        "review_id": review_id,
        "metadata": meta,
        "extraction_mode": extraction_mode,
        "dependency_state": state,
        "total_reflist_size": len(rid_to_study),
        "selected_primary_study_count": len(unique_studies),
        "primary_studies": list(unique_studies.values()),
    }


# ---------------------------------------------------------------------------
# Campaign L: 6-Class Retraction/Integrity Citation-Context Classifier
# ---------------------------------------------------------------------------

RETRACT_ACK_RE = re.compile(
    r"\b(?:retract(?:ed|ion|ions)?|withdraw(?:n|al)|errat(?:um|a)|corrigend(?:um|a)|"
    r"expression\s+of\s+concern|invalidated|fabricated|falsified|scientific\s+misconduct|"
    r"paper\s+mill|data\s+manipulation|removed\s+from\s+the\s+literature|subsequently\s+retracted)\b",
    re.I,
)
CRITICAL_RE = re.compile(
    r"\b(?:fail(?:ed|s|ing)?\s+to\s+replicate|failed\s+replications?|replication\s+attempts?\s+failed|"
    r"unable\s+to\s+replicate|cannot\s+be\s+replicated|non-?replicab(?:le|ility)|"
    r"cast\s+into\s+doubt|contradict(?:s|ed|ing)?|inconsistent\s+with|flawed|disputed|refute[ds]?|"
    r"debunked|unreliable|erroneous|underpowered|discrepan(?:cy|cies|t)|"
    r"serious\s+limitations?|methodological\s+(?:flaw|error|concern)|questioned\s+the\s+validity|"
    r"contrary\s+to|artifact(?:ual)?|spurious)\b",
    re.I,
)
HIST_METH_RE = re.compile(
    r"\b(?:originally\s+(?:proposed|described|introduced|developed)|as\s+(?:previously\s+)?described\s+(?:by|in)|"
    r"protocol\s+(?:of|described)|following\s+the\s+method|historically|pioneered\s+by|"
    r"review(?:ed)?\s+(?:by|in)|for\s+a\s+review\s+see|adapted\s+from|according\s+to\s+the\s+method)\b",
    re.I,
)
RELIANCE_RE = re.compile(
    r"\b(?:consistent\s+with|in\s+agreement\s+with|in\s+line\s+with|confirm(?:s|ed|ing)|"
    r"corroborat(?:es|ed|ing)|demonstrat(?:es|ed)\s+that|show(?:s|ed|n)\s+that|found\s+that|"
    r"report(?:s|ed)\s+that|indicat(?:es|ed)\s+that|suggest(?:s|ed)\s+that|support(?:s|ed|ing)|"
    r"evidence\s+(?:that|from|shows)|similar\s+to\s+previous|beneficial\s+effect|significantly\s+(?:reduced|increased|improved|associated))\b",
    re.I,
)


def classify_retraction_citation_context(
    sentence: str,
    *,
    citing_year: int | None,
    notice_year: int | None,
    section_name: str = "",
) -> dict[str, Any]:
    """Classify a single citation context to a retracted/corrected paper into Campaign L's 6 classes."""
    sent = re.sub(r"\s+", " ", (sentence or "")).strip()
    cues: list[str] = []

    if citing_year is not None and notice_year is not None and citing_year < notice_year:
        return {
            "context_class": "pre_disclosure",
            "confidence": 0.98,
            "trigger_cues": [f"citing_year({citing_year})<notice_year({notice_year})"],
        }

    m_ack = RETRACT_ACK_RE.search(sent)
    if m_ack:
        cues.append(f"ack:{m_ack.group(0).lower()}")
        return {"context_class": "acknowledges_retraction", "confidence": 0.95, "trigger_cues": cues}

    m_crit = CRITICAL_RE.search(sent)
    if m_crit:
        cues.append(f"critical:{m_crit.group(0).lower()}")
        return {"context_class": "critical_citation", "confidence": 0.86, "trigger_cues": cues}

    sec_lo = (section_name or "").lower()
    m_hm = HIST_METH_RE.search(sent)
    if m_hm or ("method" in sec_lo and not RELIANCE_RE.search(sent)):
        if m_hm:
            cues.append(f"hist_meth:{m_hm.group(0).lower()}")
        else:
            cues.append("section:methods_neutral")
        return {"context_class": "historical_or_methodological", "confidence": 0.80, "trigger_cues": cues}

    m_rel = RELIANCE_RE.search(sent)
    if m_rel:
        cues.append(f"reliance:{m_rel.group(0).lower()}")
        return {"context_class": "uncritical_reliance", "confidence": 0.84, "trigger_cues": cues}

    # Only fall back to low-confidence reliance if an explicit known narrative section is present
    # (never match empty section_name via "" fallback; unclassified sentences stay ambiguous).
    if sec_lo and len(sent) >= 55 and any(k in sec_lo for k in ("discuss", "result", "intro", "background")):
        alpha_tokens = re.findall(r"[A-Za-z]{3,}", sent)
        if len(alpha_tokens) >= 8:
            return {
                "context_class": "ambiguous",
                "confidence": 0.58,
                "trigger_cues": ["post_disclosure_declarative_no_explicit_reliance_cue"],
            }

    return {"context_class": "ambiguous", "confidence": 0.55, "trigger_cues": ["insufficient_lexical_cue"]}


def extract_retraction_citing_contexts_from_jats(
    xml_text: str,
    *,
    target_doi: str,
    target_pmid: str | None = None,
    notice_year: int | None = None,
) -> list[dict[str, Any]]:
    """Locate `<xref ref-type="bibr">` mentions of `target_doi`/`target_pmid` inside a citing JATS XML article."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []

    # Exclude retraction notices, errata, corrigenda, and withdrawal notices themselves so we
    # measure genuine subsequent scientific citations rather than publisher retraction notices.
    art_type = (root.attrib.get("article-type") or "").lower()
    if any(k in art_type for k in ("retraction", "correction", "erratum", "corrigendum", "withdrawal")):
        return []

    meta = parse_jats_article_metadata(root)
    title_lo = (meta.get("title") or "").strip().lower()
    if re.match(r"^(?:retract(?:ed|ion)|erratum|corrigendum|expression of concern|withdrawal)\b", title_lo):
        return []
    norm_doi = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", (target_doi or "").strip().lower()).rstrip(".")
    matched_rids: set[str] = set()
    for ref in root.findall(".//ref-list//ref"):
        rid = ref.attrib.get("id")
        if not rid:
            continue
        ref_txt = _elem_text(ref).lower()
        for pid in ref.findall(".//pub-id"):
            t = (pid.attrib.get("pub-id-type") or "").lower()
            v = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", (pid.text or "").strip().lower()).rstrip(".")
            if t == "doi" and norm_doi and v == norm_doi:
                matched_rids.add(rid)
            elif t == "pmid" and target_pmid and v == str(target_pmid).strip().lower():
                matched_rids.add(rid)
        if norm_doi and norm_doi in ref_txt:
            matched_rids.add(rid)

    if not matched_rids:
        return []

    # Build parent map to find section titles cleanly
    parent_map = {child: parent for parent in root.iter() for child in parent}

    def _section_for(el: ET.Element) -> str:
        cur = el
        while cur in parent_map:
            cur = parent_map[cur]
            if cur.tag == "sec":
                t = _elem_text(cur.find("title"))
                if t:
                    return t
            if cur.tag == "abstract":
                return "Abstract"
        return "Body"

    contexts: list[dict[str, Any]] = []
    seen_snippets: set[str] = set()
    for p_el in root.findall(".//body//p") + root.findall(".//abstract//p"):
        xrs = [xr for xr in p_el.findall(".//xref[@ref-type='bibr']") if xr.attrib.get("rid") in matched_rids]
        if not xrs:
            continue
        para_txt = _elem_text(p_el)
        if not para_txt:
            continue
        sec_name = _section_for(p_el)
        # Extract the sentence containing the citation marker text (or whole paragraph up to 420 chars)
        marker = (xrs[0].text or "").strip()
        sents = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\[(])", para_txt)
        chosen = para_txt[:420]
        if marker:
            for s in sents:
                if marker in s:
                    chosen = s[:420]
                    break
        if chosen in seen_snippets:
            continue
        seen_snippets.add(chosen)
        cls = classify_retraction_citation_context(
            chosen,
            citing_year=meta.get("pub_year"),
            notice_year=notice_year,
            section_name=sec_name,
        )
        contexts.append(
            {
                "citing_pmcid": meta.get("pmcid"),
                "citing_doi": meta.get("doi"),
                "citing_year": meta.get("pub_year"),
                "citing_journal": meta.get("journal"),
                "target_doi": norm_doi,
                "notice_year": notice_year,
                "section": sec_name[:80],
                "sentence_excerpt": chosen[:280],
                **cls,
            }
        )
    return contexts


# ---------------------------------------------------------------------------
# Live Public API Clients (NCBI E-Utilities PMC OA, arXiv Atom API)
# ---------------------------------------------------------------------------

def search_pmc_open_access(
    cache: EpistemeCache,
    query: str,
    *,
    retmax: int = 80,
    sort: str = "relevance",
) -> list[str]:
    """Search NCBI PMC strictly restricted to the Open Access subset (`open access[filter]`)."""
    full_q = f"({query}) AND open access[filter]"
    url = (
        "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?"
        + urllib.parse.urlencode(
            {"db": "pmc", "term": full_q, "retmax": str(retmax), "retmode": "json", "sort": sort}
        )
    )
    data = cache.get_json("pmc_esearch", url)
    if not data:
        return []
    ids = data.get("esearchresult", {}).get("idlist", [])
    return [f"PMC{i}" if not str(i).upper().startswith("PMC") else str(i) for i in ids]


def fetch_pmc_jats_xml(cache: EpistemeCache, pmcid: str) -> str | None:
    """Fetch full-text JATS XML for an Open Access PMCID via NCBI EFetch (disk-cached)."""
    num = re.sub(r"^PMC", "", str(pmcid).upper())
    url = f"https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?db=pmc&id={num}&retmode=xml"
    return cache.get_text("pmc_jats", url, ext="xml", timeout=35)


def search_arxiv_ai_papers(
    cache: EpistemeCache,
    search_query: str,
    *,
    max_results: int = 120,
    start: int = 0,
) -> list[dict[str, Any]]:
    """Query public arXiv Atom API (CC0 metadata) and extract AI benchmarks, model families, and harnesses."""
    url = (
        "https://export.arxiv.org/api/query?"
        + urllib.parse.urlencode(
            {
                "search_query": search_query,
                "start": str(start),
                "max_results": str(max_results),
                "sortBy": "submittedDate",
                "sortOrder": "descending",
            }
        )
    )
    xml_text = cache.get_text("arxiv_atom", url, ext="xml", timeout=35)
    if not xml_text:
        return []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    ns = {"a": "http://www.w3.org/2005/Atom"}
    out: list[dict[str, Any]] = []
    for entry in root.findall("a:entry", ns):
        aid_raw = _elem_text(entry.find("a:id", ns))
        arxiv_id = aid_raw.rsplit("/", 1)[-1] if "/" in aid_raw else aid_raw
        title = _elem_text(entry.find("a:title", ns))
        summary = _elem_text(entry.find("a:summary", ns))
        pub = _elem_text(entry.find("a:published", ns))
        pub_year = int(pub[:4]) if len(pub) >= 4 and pub[:4].isdigit() else None
        cats = [c.attrib.get("term", "") for c in entry.findall("a:category", ns)]
        authors = [_elem_text(au.find("a:name", ns)) for au in entry.findall("a:author", ns)]
        text = f"{title}. {summary}"
        benchmarks = [
            {"origin_id": oid, "canonical_name": cname}
            for oid, cname, pat in AI_BENCHMARK_PATTERNS
            if pat.search(text)
        ]
        models = [
            {"origin_id": oid, "canonical_name": cname}
            for oid, cname, pat in AI_MODEL_FAMILY_PATTERNS
            if pat.search(text)
        ]
        harnesses = [
            {"origin_id": oid, "canonical_name": cname}
            for oid, cname, pat in AI_HARNESS_PATTERNS
            if pat.search(text)
        ]
        out.append(
            {
                "arxiv_id": arxiv_id,
                "title": title,
                "summary": summary,
                "pub_year": pub_year,
                "published": pub,
                "categories": cats,
                "author_count": len(authors),
                "benchmarks": benchmarks,
                "model_families": models,
                "eval_harnesses": harnesses,
            }
        )
    return out


def populate_graph_from_jats_extractions(
    extractions: list[dict[str, Any]],
    *,
    as_of_year: int | None = None,
    provenance_source: str = "ncbi_pmc_oa_jats_xml",
) -> EvidenceDependencyGraph:
    """Build a typed EvidenceDependencyGraph from parsed JATS XML extraction records."""
    g = EvidenceDependencyGraph(as_of_year=as_of_year)
    for rec in extractions:
        if not rec.get("ok"):
            continue
        pub_id = rec["pub_id"]
        meta = rec.get("metadata") or {}
        yr = meta.get("pub_year")
        g.add_publication(pub_id, pub_year=yr, doi=meta.get("doi"), title=meta.get("title"), journal=meta.get("journal"))

        for o in rec.get("origins", []):
            g.add_origin(
                o["origin_id"],
                o["origin_type"],
                o["canonical_name"],
                first_seen_year=yr,
                provenance_source=provenance_source,
            )
            etype = "SHARED_IV_SOURCE" if o["origin_type"] == "iv_source" else (
                "SHARED_COHORT" if o["origin_type"] == "cohort" else "SHARED_PUBLIC_DATASET"
            )
            g.add_edge(
                DependencyEdge(
                    src_id=pub_id,
                    dst_id=o["origin_id"],
                    edge_type=etype,
                    dependency_state=o["dependency_state"],
                    extraction_method="jats_section_pattern_v1",
                    source_provenance=provenance_source,
                    temporal_year=yr,
                    confidence=float(o["confidence"]),
                    evidence_excerpt=o.get("excerpt", ""),
                    metadata={"section": o.get("section")},
                )
            )

        for acc in rec.get("accessions", []):
            g.add_origin(
                acc["origin_id"],
                "repository_accession",
                acc["canonical_name"],
                repository=acc.get("repository"),
                first_seen_year=yr,
                provenance_source=provenance_source,
            )
            g.add_edge(
                DependencyEdge(
                    src_id=pub_id,
                    dst_id=acc["origin_id"],
                    edge_type="SHARED_PUBLIC_DATASET",
                    dependency_state="CONFIRMED",
                    extraction_method="jats_accession_regex_v1",
                    source_provenance=provenance_source,
                    temporal_year=yr,
                    confidence=float(acc["confidence"]),
                    evidence_excerpt=f"{acc['canonical_name']} in {acc.get('section')}",
                )
            )

        for pipe in rec.get("pipelines", []):
            g.add_origin(
                pipe["origin_id"],
                "software_pipeline",
                pipe["canonical_name"],
                first_seen_year=yr,
                provenance_source=provenance_source,
            )
            g.add_edge(
                DependencyEdge(
                    src_id=pub_id,
                    dst_id=pipe["origin_id"],
                    edge_type="SHARED_SOFTWARE_PIPELINE",
                    dependency_state=pipe["dependency_state"],
                    extraction_method="jats_software_pattern_v1",
                    source_provenance=provenance_source,
                    temporal_year=yr,
                    confidence=float(pipe["confidence"]),
                    metadata={"section": pipe.get("section")},
                )
            )
    return g
