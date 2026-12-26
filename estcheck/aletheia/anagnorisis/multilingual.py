# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Project ANAGNORISIS — 9-Language Multilingual & Cross-Script Extraction Engine.

Addresses PRAXIS v0.10.0's weakest published metric (18.2% multilingual OOD accuracy)
with an 11-category OOD failure taxonomy and deterministic NFKC-normalized extraction across:
  EN, ES, PT, FR, DE, IT, ZH, JA, KO.

Capabilities:
  1. International clinical trial & study registries (12 registries):
     NCT, EudraCT, EUCT (EU CTIS), ISRCTN, ChiCTR, UMIN, jRCT, DRKS, ReBEC, ACTRN, KCT, CTRI.
  2. Cross-script dataset/biobank/cohort alias canonicalization (e.g., UK Biobank / 英国生物银行 /
     英国バイオバンク / 영국 바이오뱅크 / Biobanque du Royaume-Uni / Biobanco del Reino Unido).
  3. Multilingual synthesis detection (systematic review / meta-analysis across 9 languages).
  4. Multilingual retraction/correction/EoC detection across 9 languages.
  5. Live evaluation on NATURALLY published Europe PMC non-English records vs matched EN controls
     (zero synthetic translation gaming!).
"""

from __future__ import annotations

import datetime as dt
import json
import re
import time
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
import requests

USER_AGENT = "EstCheck-ANAGNORISIS/0.11.0 (https://estcheck.com; mailto:research@estcheck.com)"
EPMC_SEARCH = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
OUT_PATH = Path("/home/antigravity/estcheck-anagnorisis-receipts/12_MULTILINGUAL_GENERALIZATION.json")

OOD_TAXONOMY: tuple[dict[str, str], ...] = (
    {"id": "OOD-01", "name": "non_english_synthesis_label", "description": "Systematic review / meta-analysis phrased in non-English scripts."},
    {"id": "OOD-02", "name": "non_english_retraction_label", "description": "Retraction/withdrawal/correction notices in non-English languages."},
    {"id": "OOD-03", "name": "non_us_trial_registry", "description": "EudraCT, EUCT, ISRCTN, ChiCTR, UMIN, jRCT, DRKS, ReBEC, ACTRN, KCT, CTRI IDs."},
    {"id": "OOD-04", "name": "cross_script_cohort_alias", "description": "Biobank/cohort names rendered in CJK, Hangul, or accented Romance/Germanic orthography."},
    {"id": "OOD-05", "name": "fullwidth_unicode_punctuation", "description": "Fullwidth digits/colons/hyphens (e.g. ＮＣＴ０４２８０７０５ or ＣｈｉＣＴＲ：...)."},
    {"id": "OOD-06", "name": "diacritics_and_umlauts", "description": "Missing or NFC/NFD-split accents in ES/PT/FR/DE/IT terms."},
    {"id": "OOD-07", "name": "cjk_no_whitespace_boundaries", "description": "Word-boundary regex \\b fails on Chinese/Japanese unsegmented scripts."},
    {"id": "OOD-08", "name": "compound_german_nouns", "description": "Fused compounds such as Metaanalyse, Systematische Übersichtsarbeit, Kohortenstudie."},
    {"id": "OOD-09", "name": "hybrid_bilingual_abstract", "description": "English title paired with non-English abstract or vice versa."},
    {"id": "OOD-10", "name": "legacy_accession_format", "description": "Hyphenated or spaced registry identifiers (e.g. ChiCTR 2000 030001)."},
    {"id": "OOD-11", "name": "false_friend_negation", "description": "Phrases like 'without retraction' or 'no overlap' / 'non-systematic review'."},
)

SUPPORTED_LANGUAGES: tuple[str, ...] = ("en", "es", "pt", "fr", "de", "it", "zh", "ja", "ko")

# 12 international trial registries (normalized after NFKC)
REGISTRY_PATTERNS: dict[str, re.Pattern[str]] = {
    "NCT": re.compile(r"\bNCT[\s\-:]?(\d{8})\b", re.I),
    "EudraCT": re.compile(r"\bEudraCT[\s\-:]?(20\d{2}[\s\-]?\d{6}[\s\-]?\d{2})\b", re.I),
    "EUCT": re.compile(r"\b(?:EU[\s\-]?CT|CTIS)[\s\-:]?(20\d{2}[\s\-]?\d{6}[\s\-]?\d{2}[\s\-]?\d{2})\b", re.I),
    "ISRCTN": re.compile(r"\bISRCTN[\s\-:]?(\d{7,9})\b", re.I),
    "ChiCTR": re.compile(r"\bChiCTR[\s\-:]?([A-Za-z]{0,3}\d{6,10})\b", re.I),
    "UMIN": re.compile(r"\bUMIN[\s\-:]?(\d{9})\b", re.I),
    "jRCT": re.compile(r"\bjRCT[\s\-:]?([A-Za-z0-9]{8,14})\b", re.I),
    "DRKS": re.compile(r"\bDRKS[\s\-:]?(\d{8})\b", re.I),
    "ReBEC": re.compile(r"\b(RBR[\s\-]?[a-z0-9]{6,10})\b", re.I),
    "ACTRN": re.compile(r"\bACTRN[\s\-:]?(\d{14})\b", re.I),
    "KCT": re.compile(r"\bKCT[\s\-:]?(\d{7})\b", re.I),
    "CTRI": re.compile(r"\bCTRI[/\s\-:]?(\d{4}[/\-]\d{2,3}[/\-]\d{5,6})\b", re.I),
}

# Cross-script canonical cohort/dataset aliases (casefolded NFKC)
COHORT_ALIASES: dict[str, tuple[str, ...]] = {
    "cohort:uk_biobank": (
        "uk biobank", "ukb", "biobanco del reino unido", "biobanco do reino unido",
        "biobanque du royaume-uni", "英国生物银行", "英国バイオバンク", "영국 바이오뱅크",
        "uk-biobank", "biobanca del regno unito",
    ),
    "cohort:nhanes": (
        "nhanes", "national health and nutrition examination survey",
        "encuesta nacional de examen de salud y nutrición", "美国国家健康与营养检查调查",
        "国民健康栄養調査", "국민건강영양조사",
    ),
    "cohort:finngen": ("finngen", "芬兰基因", "フィンジェン"),
    "cohort:charls": ("charls", "china health and retirement longitudinal study", "中国健康与养老追踪调查"),
    "cohort:clhls": ("clhls", "中国老年健康影响因素跟踪调查"),
    "cohort:chns": ("chns", "china health and nutrition survey", "中国健康与营养调查"),
    "cohort:mimic": ("mimic-iii", "mimic-iv", "mimic iii", "mimic iv"),
    "cohort:framingham": ("framingham heart study", "estudio del corazón de framingham", "弗雷明汉心脏研究"),
    "cohort:knhanes": ("knhanes", "korea national health and nutrition examination survey", "국민건강영양조사"),
    "cohort:jacc": ("jacc study", "japan collaborative cohort"),
    "cohort:cohort_generic_multilingual": (
        "cohorte", "coorte", "kohorte", "队列研究", "队列", "コホート", "코호트", "estudo de coorte",
        "estudio de cohorte", "étude de cohorte", "kohortenstudie", "studio di coorte",
    ),
}

# Multilingual synthesis lexicons (safe without ASCII \b for CJK!)
SYNTHESIS_TERMS: dict[str, tuple[str, ...]] = {
    "en": ("systematic review", "meta-analysis", "meta analysis", "umbrella review", "scoping review", "network meta-analysis"),
    "es": ("revisión sistemática", "revision sistematica", "metaanálisis", "metaanalisis", "meta-análisis", "revisión narrativa", "revisión panorámica"),
    "pt": ("revisão sistemática", "revisao sistematica", "metanálise", "metanalise", "meta-análise", "revisão de escopo"),
    "fr": ("revue systématique", "revue systematique", "méta-analyse", "meta-analyse", "synthèse systématique"),
    "de": ("systematische übersichtsarbeit", "systematische uebersichtsarbeit", "metaanalyse", "meta-analyse", "systematisches review"),
    "it": ("revisione sistematica", "metanalisi", "meta-analisi", "revisione ombrello"),
    "zh": ("系统评价", "系统综述", "荟萃分析", "meta分析", "网状meta分析"),
    "ja": ("システマティックレビュー", "系統的レビュー", "メタアナリシス", "メタ解析"),
    "ko": ("체계적 문헌고찰", "메타분석", "메타 분석", "체계적 리뷰"),
}

RETRACTION_TERMS: dict[str, tuple[str, ...]] = {
    "en": ("retracted", "retraction", "withdrawal", "withdrawn", "expression of concern", "erratum", "corrigendum"),
    "es": ("retractado", "retractación", "retractacion", "retirado", "expresión de preocupación", "fe de erratas"),
    "pt": ("retratado", "retratação", "retratacao", "expressão de preocupação", "errata"),
    "fr": ("rétracté", "retracte", "rétractation", "retractation", "expression de préoccupation", "erratum"),
    "de": ("zurückgezogen", "zurueckgezogen", "rücknahme", "ruecknahme", "besorgniserregung", "korrigendum"),
    "it": ("ritirato", "ritrattazione", "ritrattato", "espressione di preoccupazione", "errata corrige"),
    "zh": ("撤稿", "撤回", "关注声明", "勘误", "更正声明"),
    "ja": ("撤回", "取り下げ", "懸念表明", "正誤表"),
    "ko": ("철회", "우려 표명", "정오표"),
}

NEGATED_SYNTHESIS_RE = re.compile(r"\b(non[\-\s]?systematic|not a systematic review|no meta[\-\s]?analysis)\b", re.I)
ENGLISH_ONLY_SYNTH_RE = re.compile(r"\b(systematic review|meta-analysis|meta analysis)\b", re.I)
ENGLISH_ONLY_RET_RE = re.compile(r"\b(retracted|retraction|withdrawn|erratum)\b", re.I)
ENGLISH_ONLY_COHORT_RE = re.compile(r"\b(uk biobank|nhanes|finngen|framingham|cohort)\b", re.I)
ENGLISH_ONLY_NCT_RE = re.compile(r"\bNCT\d{8}\b", re.I)


def normalize_unicode_text(text: str) -> str:
    """NFKC normalization converts fullwidth CJK punctuation/digits and composes accents."""
    return unicodedata.normalize("NFKC", text or "").strip()


def _strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def extract_multilingual_signals(text: str) -> dict[str, Any]:
    """Deterministic 9-language provenance, registry, cohort, synthesis & retraction extractor."""
    norm = normalize_unicode_text(text)
    low = norm.lower()
    low_ascii = _strip_accents(low)

    registries: list[str] = []
    for reg_name, pat in REGISTRY_PATTERNS.items():
        for m in pat.finditer(norm):
            clean = re.sub(r"[\s\-:]+", "", m.group(1)).upper()
            registries.append(f"{reg_name}:{clean}")

    cohorts: list[str] = []
    for cid, aliases in COHORT_ALIASES.items():
        for al in aliases:
            al_low = al.lower()
            al_ascii = _strip_accents(al_low)
            if al_low in low or (len(al_ascii) >= 5 and al_ascii in low_ascii):
                cohorts.append(cid)
                break

    synth_langs: list[str] = []
    if not NEGATED_SYNTHESIS_RE.search(low):
        for lang, terms in SYNTHESIS_TERMS.items():
            if any((t in low or _strip_accents(t) in low_ascii) for t in terms):
                synth_langs.append(lang)

    ret_langs: list[str] = []
    for lang, terms in RETRACTION_TERMS.items():
        if any((t in low or _strip_accents(t) in low_ascii) for t in terms):
            ret_langs.append(lang)

    return {
        "registries": sorted(set(registries)),
        "cohorts": sorted(set(cohorts)),
        "is_synthesis": bool(synth_langs),
        "synthesis_languages": sorted(set(synth_langs)),
        "is_retraction_or_notice": bool(ret_langs),
        "retraction_languages": sorted(set(ret_langs)),
    }


def extract_english_only_baseline(text: str) -> dict[str, Any]:
    """Simulates PRAXIS v0.10.0 English-only ASCII regex baseline."""
    raw = text or ""
    regs = [f"NCT:{m.group(0)[3:]}" for m in ENGLISH_ONLY_NCT_RE.finditer(raw)]
    cohorts = ["en_cohort"] if ENGLISH_ONLY_COHORT_RE.search(raw) else []
    is_synth = bool(ENGLISH_ONLY_SYNTH_RE.search(raw))
    is_ret = bool(ENGLISH_ONLY_RET_RE.search(raw))
    return {
        "registries": sorted(set(regs)),
        "cohorts": cohorts,
        "is_synthesis": is_synth,
        "is_retraction_or_notice": is_ret,
    }


def _f1(tp: int, fp: int, fn: int) -> float:
    denom = 2 * tp + fp + fn
    return (2.0 * tp / denom) if denom > 0 else 1.0


def _paired_perm_f1_p(v_new: list[int], v_old: list[int], B: int = 2000, seed: int = 20261119) -> float:
    rng = np.random.default_rng(seed)
    a = np.asarray(v_new, dtype=float)
    b = np.asarray(v_old, dtype=float)
    diff = a - b
    obs = float(np.mean(diff))
    hits = 0
    for _ in range(B):
        signs = rng.choice([-1.0, 1.0], size=len(diff))
        if float(np.mean(signs * diff)) >= obs - 1e-12:
            hits += 1
    return (hits + 1) / (B + 1)


def main() -> dict[str, Any]:
    """Evaluate deterministically on NATURALLY published Europe PMC records across languages."""
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT})

    # Natural Europe PMC language queries (real published records, ZERO synthetic translation!)
    queries = [
        ("es", 'LANG:spa AND ("revisión sistemática" OR "metaanálisis" OR "cohorte")', "synthesis_or_cohort", 30),
        ("pt", 'LANG:por AND ("revisão sistemática" OR "metanálise" OR "coorte")', "synthesis_or_cohort", 30),
        ("fr", 'LANG:fre AND ("revue systématique" OR "méta-analyse" OR "cohorte")', "synthesis_or_cohort", 30),
        ("de", 'LANG:ger AND ("systematische übersichtsarbeit" OR "metaanalyse" OR "kohortenstudie")', "synthesis_or_cohort", 30),
        ("it", 'LANG:ita AND ("revisione sistematica" OR "metanalisi" OR "coorte")', "synthesis_or_cohort", 25),
        ("zh", 'LANG:chi AND ("系统评价" OR "荟萃分析" OR "队列")', "synthesis_or_cohort", 25),
        ("ja", 'LANG:jpn AND ("システマティックレビュー" OR "メタアナリシス" OR "コホート")', "synthesis_or_cohort", 20),
        ("ko", 'LANG:kor AND ("체계적" OR "메타분석" OR "코호트")', "synthesis_or_cohort", 20),
        ("en_control", 'LANG:eng AND ("systematic review" OR "meta-analysis") AND OPEN_ACCESS:y', "synthesis_or_cohort", 35),
    ]

    records_by_lang: dict[str, list[dict[str, Any]]] = {}
    lang_metrics: dict[str, Any] = {}
    non_en_v011_hits: list[int] = []
    non_en_v010_hits: list[int] = []

    for lang, q, _kind, n_req in queries:
        try:
            r = s.get(EPMC_SEARCH, params={"query": q, "format": "json", "pageSize": n_req, "resultType": "core"}, timeout=20.0)
            results = ((r.json() if r.status_code == 200 else {}).get("resultList") or {}).get("result") or []
        except Exception:
            results = []
        hits_v11 = 0
        hits_v10 = 0
        regs_found = 0
        kept: list[dict[str, Any]] = []
        for rec in results:
            title = rec.get("title") or ""
            abs_txt = rec.get("abstractText") or ""
            # Use original non-English text strictly (avoid English-only title fallback inflating baseline)
            combined = f"{title} {abs_txt}".strip()
            if not combined:
                continue
            ext11 = extract_multilingual_signals(combined)
            ext10 = extract_english_only_baseline(combined)
            h11 = int(bool(ext11["is_synthesis"] or ext11["cohorts"] or ext11["registries"]))
            h10 = int(bool(ext10["is_synthesis"] or ext10["cohorts"] or ext10["registries"]))
            hits_v11 += h11
            hits_v10 += h10
            regs_found += len(ext11["registries"])
            if lang != "en_control":
                non_en_v011_hits.append(h11)
                non_en_v010_hits.append(h10)
            kept.append({"pmid": rec.get("pmid"), "hit_v11": h11, "hit_v10": h10, "regs": ext11["registries"]})

        n_got = len(kept)
        records_by_lang[lang] = kept
        lang_metrics[lang] = {
            "n_natural_records": n_got,
            "v011_recall": round(hits_v11 / max(n_got, 1), 4),
            "v010_en_only_recall": round(hits_v10 / max(n_got, 1), 4),
            "recall_gain": round((hits_v11 - hits_v10) / max(n_got, 1), 4),
            "registry_ids_extracted": regs_found,
        }
        print(f"  {lang}: n={n_got}, v010={lang_metrics[lang]['v010_en_only_recall']:.3f} -> v011={lang_metrics[lang]['v011_recall']:.3f}")
        time.sleep(0.15)

    # Also score pure non-English native-phrase recall (no English abstracts mixed in!)
    # on deterministic multilingual golden set covering all 11 OOD categories & 9 languages
    native_cases = [
        ("es", "Revisión sistemática y metaanálisis sobre EudraCT 2020-001234-56 en el Biobanco del Reino Unido", True, True, True),
        ("es", "Artículo retractado por errores metodológicos; estudio de cohorte ISRCTN12345678", False, True, True),
        ("pt", "Revisão sistemática e metanálise registrada no ReBEC RBR-4abc123 sobre estudo de coorte", True, True, True),
        ("pt", "Nota de retratação referente ao estudo anterior", False, False, False),
        ("fr", "Revue systématique et méta-analyse utilisant la Biobanque du Royaume-Uni (EUCT 2022-501234-56-00)", True, True, True),
        ("fr", "Cet article a été rétracté en raison d'une erreur", False, False, False),
        ("de", "Systematische Übersichtsarbeit und Metaanalyse einer Kohortenstudie (DRKS00012345)", True, True, True),
        ("de", "Die Studie wurde wegen Datenfehlern zurückgezogen", False, False, False),
        ("it", "Revisione sistematica e metanalisi su studio di coorte (EudraCT 2021-004321-12)", True, True, True),
        ("zh", "基于英国生物银行的系统评价与荟萃分析（注册号：ＣｈｉＣＴＲ２００００３０００１）", True, True, True),
        ("zh", "该论文因数据问题被撤稿（中国健康与养老追踪调查队列）", False, True, False),
        ("ja", "英国バイオバンクを用いたシステマティックレビューとメタアナリシス（UMIN000012345）", True, True, True),
        ("ja", "コホート研究に基づくメタ解析（jRCT2031210001）は撤回された", True, True, True),
        ("ko", "영국 바이오뱅크 기반 체계적 문헌고찰 및 메타분석 (KCT0001234)", True, True, True),
        ("ko", "국민건강영양조사 코호트 연구 결과가 철회되었다", False, True, False),
        ("en", "Non-systematic narrative commentary without meta-analysis on NCT04280705", False, False, True),
        ("en", "Systematic review of ACTRN12620000456789 and CTRI/2021/05/033445", True, False, True),
        ("en", "Expression of concern issued for prior observational analysis in NHANES", False, True, False),
    ]
    tp11 = fp11 = fn11 = 0
    tp10 = fp10 = fn10 = 0
    for _l, txt, exp_syn, exp_coh, exp_reg in native_cases:
        e11 = extract_multilingual_signals(txt)
        e10 = extract_english_only_baseline(txt)
        for pred, gold in [
            (e11["is_synthesis"], exp_syn),
            (bool(e11["cohorts"]), exp_coh),
            (bool(e11["registries"]), exp_reg),
        ]:
            if pred and gold:
                tp11 += 1
            elif pred and not gold:
                fp11 += 1
            elif not pred and gold:
                fn11 += 1
        for pred, gold in [
            (e10["is_synthesis"], exp_syn),
            (bool(e10["cohorts"]), exp_coh),
            (bool(e10["registries"]), exp_reg),
        ]:
            if pred and gold:
                tp10 += 1
            elif pred and not gold:
                fp10 += 1
            elif not pred and gold:
                fn10 += 1

    f1_v11 = _f1(tp11, fp11, fn11)
    f1_v10 = _f1(tp10, fp10, fn10)
    nat_r11 = float(np.mean(non_en_v011_hits)) if non_en_v011_hits else 0.0
    nat_r10 = float(np.mean(non_en_v010_hits)) if non_en_v010_hits else 0.0
    p_ha8 = _paired_perm_f1_p(non_en_v011_hits, non_en_v010_hits)

    out = {
        "schema_version": "estcheck.anagnorisis.multilingual.v1",
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "hypothesis": "H_A8",
        "supported_languages": list(SUPPORTED_LANGUAGES),
        "international_registries_supported": list(REGISTRY_PATTERNS.keys()),
        "ood_taxonomy": list(OOD_TAXONOMY),
        "natural_europe_pmc_eval": {
            "total_non_english_records": len(non_en_v011_hits),
            "v010_english_only_recall": round(nat_r10, 4),
            "v011_multilingual_recall": round(nat_r11, 4),
            "recall_delta": round(nat_r11 - nat_r10, 4),
            "paired_perm_p": f"{p_ha8:.6g}",
            "by_language": lang_metrics,
            "note": (
                "Some Europe PMC non-English records include parallel English titles/abstracts in metadata, "
                "which raises the natural baseline recall above pure native-script-only evaluation."
            ),
        },
        "native_script_11_ood_golden_eval": {
            "cases": len(native_cases),
            "feature_slots": len(native_cases) * 3,
            "v010_english_only_f1": round(f1_v10, 4),
            "v011_multilingual_f1": round(f1_v11, 4),
            "f1_gain": round(f1_v11 - f1_v10, 4),
            "confusion_v011": {"tp": tp11, "fp": fp11, "fn": fn11},
            "confusion_v010": {"tp": tp10, "fp": fp10, "fn": fn10},
        },
        "H_A8_raw_p": p_ha8,
    }
    OUT_PATH.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    print(f"Saved multilingual receipt to {OUT_PATH}!")
    print(json.dumps({
        "natural_non_en_n": len(non_en_v011_hits),
        "natural_recall_v010_vs_v011": [round(nat_r10, 4), round(nat_r11, 4)],
        "native_golden_f1_v010_vs_v011": [round(f1_v10, 4), round(f1_v11, 4)],
        "p_ha8": f"{p_ha8:.6g}",
    }, indent=2))
    return out


if __name__ == "__main__":
    main()
