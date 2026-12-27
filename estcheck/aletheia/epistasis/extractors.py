# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Lane A — Unified multi-scale JATS XML & tabular meta-analysis extractor.

Extends v0.12.0 strict XML extraction to preserve exact estimand scale and
provenance across:
  - Binary ratios: log_or, log_rr, log_hr (from est + CI, 2x2 counts, or log + SE)
  - Differences: rd, md, smd (from est + CI, continuous mean/SD/N, or est + SE)
  - Correlations: fisher_z (from r + N)
  - Proportions: logit_prop (from events + N, continuity correction only at 0 or N)
  - Incidence rates: log_rate (from events + person-time, continuity correction only at 0)
  - Generic explicitly reported log/linear estimates + SE

Strictly forbids manufacturing missing numerical inputs and refuses to pool
heterogeneous estimand scales.
"""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from typing import Any

from estcheck.aletheia.aletheia_ii.reconstruct_meta_analyses import (
    _extract_refs_map,
    _local_tag,
    _norm_doi,
    _norm_num,
    _text,
)

SUPPORTED_SCALES = frozenset(
    {
        "log_or",
        "log_rr",
        "log_hr",
        "rd",
        "md",
        "smd",
        "fisher_z",
        "logit_prop",
        "log_rate",
        "generic",
    }
)

RATIO_SCALES = frozenset({"log_or", "log_rr", "log_hr"})
LINEAR_SCALES = frozenset({"rd", "md", "smd", "generic"})

Z_TABLE = {
    0.90: 1.6448536269514722,
    0.95: 1.959963984540054,
    0.99: 2.5758293035489004,
}

# Patterns that strongly signal non-synthesis tables (Table 1 demographics, RoB, GRADE, search strings)
EXCLUDE_TABLE_PATTERNS = re.compile(
    r"\b("
    r"baseline\s+characteristics?|demographic|patient\s+characteristics?|"
    r"study\s+characteristics?|summary\s+of\s+included\s+studies|"
    r"risk\s+of\s+bias|newcastle[- ]ottawa|cochrane\s+rob|rob\s*2|robins[- ]i|"
    r"quadas[- ]?2|jadad|nos\s+score|quality\s+assessment|"
    r"prisma|search\s+strategy|database\s+search|pubmed\s+query|"
    r"exclusion\s+criteria|inclusion\s+criteria|abbreviations?|"
    r"grade\s+assessment|certainty\s+of\s+evidence|sof\s+table|"
    r"eligibility|protocol\s+amendment|funding\s+source|conflict\s+of\s+interest"
    r")\b",
    re.IGNORECASE,
)

POOLED_ROW_PATTERNS = re.compile(
    r"^("
    r"total|overall|pooled|summary|combined|all\s+studies|meta[- ]?analysis|"
    r"random[- ]?effects?|fixed[- ]?effects?|common[- ]?effects?|"
    r"subtotal|sub[- ]?total|grand\s+total|test\s+for\s+overall|heterogeneity|"
    r"i[\s²^2]*=|tau[\s²^2]*=|q\s*=|p\s*[<>=]"
    r")\b",
    re.IGNORECASE,
)

SCALE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("log_hr", re.compile(r"\b(hazard\s+ratios?|ahr|chr|hr)\b", re.IGNORECASE)),
    ("log_or", re.compile(r"\b(odds\s+ratios?|aor|dor|por|or)\b", re.IGNORECASE)),
    ("log_rr", re.compile(r"\b(risk\s+ratios?|relative\s+risks?|arr|irr|rr)\b", re.IGNORECASE)),
    ("smd", re.compile(r"\b(standardized\s+mean\s+differences?|hedges['’]?\s*g|cohen['’]?\s*d|smd)\b", re.IGNORECASE)),
    ("md", re.compile(r"\b(weighted\s+mean\s+differences?|mean\s+differences?|wmd|md)\b", re.IGNORECASE)),
    ("rd", re.compile(r"\b(risk\s+differences?|absolute\s+risk\s+reduction|rd)\b", re.IGNORECASE)),
    ("fisher_z", re.compile(r"\b(fisher['’]?\s*z|correlation\s+coefficients?|pearson['’]?\s*r|spearman)\b", re.IGNORECASE)),
    ("logit_prop", re.compile(r"\b(pooled\s+proportion|prevalence|seroprevalence|event\s+rate|proportion)\b", re.IGNORECASE)),
    ("log_rate", re.compile(r"\b(incidence\s+rate|person[- ]?years?|rate\s+per\s+1000?)\b", re.IGNORECASE)),
]

# Explicit log-scale headers (e.g., "log(OR)", "ln HR", "Log Risk Ratio")
LOG_SCALE_HEADER_RE = re.compile(
    r"\b(?:log|ln)\s*[\(\[]?\s*(or|rr|hr|irr|effect|es|theta)\s*[\)\]]?",
    re.IGNORECASE,
)

# Value patterns
EST_CI_RE = re.compile(
    r"^\s*([+\-−]?\d+(?:\.\d+)?)\s*"
    r"[\(\[]\s*([+\-−]?\d+(?:\.\d+)?)\s*(?:[,;]|to|–|—|-)\s*([+\-−]?\d+(?:\.\d+)?)\s*[\)\]]\s*$",
    re.IGNORECASE,
)
EST_SE_RE = re.compile(
    r"^\s*([+\-−]?\d+(?:\.\d+)?)\s*(?:±|\+/-|\(\s*se[:\s]*)\s*(\d+(?:\.\d+)?)\s*\)?\s*$",
    re.IGNORECASE,
)
FRAC_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)\s*$")
MEAN_SD_RE = re.compile(
    r"^\s*([+\-−]?\d+(?:\.\d+)?)\s*(?:±|\+/-|\()\s*(\d+(?:\.\d+)?)\s*\)?\s*$"
)
YEAR_RE = re.compile(r"\b(19[5-9]\d|20[0-2]\d)\b")
I2_RE = re.compile(r"\bI\s*(?:²|\^?2)\s*[:=]\s*(\d+(?:\.\d+)?)\s*%?", re.IGNORECASE)
CI_LEVEL_RE = re.compile(r"\b(90|95|99)\s*%\s*(?:ci|confidence)", re.IGNORECASE)
REF_NUM_RE = re.compile(r"\[(\d+)\]|\((\d+)\)")
DOI_INLINE_RE = re.compile(r"(10\.\d{4,9}/[^\s,;)\]]+)", re.IGNORECASE)


@dataclass
class StudyDatum:
    """Normalized extracted study row with strict provenance."""

    study_id: str
    label: str
    yi: float
    vi: float
    estimand_scale: str
    source_provenance: str = "xml_table_printed"
    scale_source: str = "header_explicit"
    value_origin: str = "printed"  # printed | geometric
    extraction_uncertainty_se: float = 0.0
    pmcid: str = ""
    table_id: str = ""
    row_idx: int = -1
    cell_text: str = ""
    subgroup: str = ""
    raw_est: float | None = None
    raw_lo: float | None = None
    raw_hi: float | None = None
    sample_size: float | None = None
    e1: float | None = None
    n1: float | None = None
    e2: float | None = None
    n2: float | None = None
    doi: str | None = None
    pmid: str | None = None
    pub_year: int | None = None
    cluster_id: str = ""
    retraction_status: str = "active"
    is_log_input: bool = False
    ci_level: float = 0.95

    @property
    def se(self) -> float:
        return math.sqrt(max(self.vi, 1e-18))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ExtractedSynthesis:
    """One extracted, scale-locked quantitative synthesis candidate."""

    synthesis_id: str
    pmcid: str
    title: str
    table_id: str
    caption: str
    estimand_scale: str
    scale_source: str
    source_provenance: str
    studies: list[StudyDatum] = field(default_factory=list)
    reported_pooled: dict[str, Any] | None = None
    reported_i2: float | None = None
    subgroup: str = ""
    warnings: list[str] = field(default_factory=list)
    extraction_method: str = "epistasis_multiscale_v1"

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["k"] = len(self.studies)
        d["has_retracted_study"] = any(s.retraction_status == "retracted" for s in self.studies)
        d["n_retracted_studies"] = sum(1 for s in self.studies if s.retraction_status == "retracted")
        return d


def _safe_float(raw: str | None) -> float | None:
    if raw is None:
        return None
    val = _norm_num(raw.replace("−", "-").replace("–", "-"))
    if val is None or not math.isfinite(val):
        return None
    return float(val)


def _detect_ci_level(text: str) -> float:
    m = CI_LEVEL_RE.search(text or "")
    if m:
        lvl = int(m.group(1)) / 100.0
        if lvl in Z_TABLE:
            return lvl
    return 0.95


def _z_for_level(ci_level: float) -> float:
    return Z_TABLE.get(ci_level, Z_TABLE[0.95])


def detect_estimand_scale(text: str, *, allow_ambiguous: bool = False) -> tuple[str | None, bool]:
    """Return (scale, is_log_explicit). Abstains (None, False) if multiple incompatible scales clash."""
    if not text:
        return None, False
    # Check explicit log header first (e.g., "log(OR)", "ln HR")
    ml = LOG_SCALE_HEADER_RE.search(text)
    if ml:
        tok = ml.group(1).lower()
        mapping = {"or": "log_or", "rr": "log_rr", "hr": "log_hr", "irr": "log_rr", "effect": "generic", "es": "generic", "theta": "generic"}
        return mapping.get(tok, "generic"), True

    hits: list[str] = []
    for scale, pat in SCALE_PATTERNS:
        if pat.search(text):
            # Avoid false "or" hit on English conjunction unless uppercase OR or "odds ratio"
            if scale == "log_or":
                if re.search(r"\bodds\s+ratios?\b|\baor\b|\bdor\b|\bpor\b|\bOR\b", text):
                    hits.append(scale)
            elif scale == "log_hr":
                if re.search(r"\bhazard\s+ratios?\b|\bahr\b|\bchr\b|\bHR\b", text):
                    hits.append(scale)
            elif scale == "log_rr":
                if re.search(r"\brisk\s+ratios?\b|\brelative\s+risks?\b|\barr\b|\birr\b|\bRR\b", text, re.IGNORECASE if "risk" in text.lower() or "irr" in text.lower() else 0):
                    if re.search(r"\brisk\s+ratios?\b|\brelative\s+risks?\b|\bIRR\b|\bRR\b|\baRR\b", text):
                        hits.append(scale)
            elif scale == "md":
                if re.search(r"\bmean\s+differences?\b|\bWMD\b|\bMD\b", text):
                    hits.append(scale)
            elif scale == "smd":
                if re.search(r"\bstandardized\s+mean\s+differences?\b|\bhedges['’]?\s*g\b|\bcohen['’]?\s*d\b|\bSMD\b", text, re.IGNORECASE):
                    hits.append(scale)
            elif scale == "rd":
                if re.search(r"\brisk\s+differences?\b|\babsolute\s+risk\s+reduction\b|\bRD\b", text):
                    hits.append(scale)
            else:
                hits.append(scale)

    # Deduplicate while preserving priority (smd beats md if "standardized mean difference" matched both)
    uniq = list(dict.fromkeys(hits))
    if "smd" in uniq and "md" in uniq:
        uniq.remove("md")
    if len(uniq) == 1:
        return uniq[0], False
    if len(uniq) > 1 and allow_ambiguous:
        return uniq[0], False
    return None, False


def _transform_est_ci(
    est: float,
    lo: float,
    hi: float,
    scale: str,
    *,
    is_log_input: bool = False,
    ci_level: float = 0.95,
) -> tuple[float, float] | None:
    """Transform (est, lo, hi) to (yi, vi) on the modeling scale. Returns None if invalid."""
    if not (math.isfinite(est) and math.isfinite(lo) and math.isfinite(hi)):
        return None
    if not (lo <= est <= hi) or hi <= lo:
        # Allow tiny rounding tolerance of 2% of CI width
        width = hi - lo
        if width <= 0 or est < lo - 0.02 * width or est > hi + 0.02 * width:
            return None
    z = _z_for_level(ci_level)
    if scale in RATIO_SCALES and not is_log_input:
        if est <= 0 or lo <= 0 or hi <= 0:
            return None
        yi = math.log(est)
        se = (math.log(hi) - math.log(lo)) / (2.0 * z)
        # Symmetry check on log scale: reject wildly inconsistent CI if est is far outside geometric center
        mid = 0.5 * (math.log(lo) + math.log(hi))
        if abs(yi - mid) > max(0.35, 0.55 * (math.log(hi) - math.log(lo))):
            return None
    elif scale == "fisher_z" and not is_log_input:
        if not (-1.0 < lo <= est <= hi < 1.0):
            return None
        yi = math.atanh(est)
        se = (math.atanh(hi) - math.atanh(lo)) / (2.0 * z)
    elif scale == "logit_prop" and not is_log_input:
        eps = 1e-6
        if not (0.0 <= lo <= est <= hi <= 1.0):
            # Might be percentage 0..100
            if 0.0 <= lo <= est <= hi <= 100.0 and hi > 1.0:
                est, lo, hi = est / 100.0, lo / 100.0, hi / 100.0
            else:
                return None
        e_c = min(max(est, eps), 1.0 - eps)
        l_c = min(max(lo, eps), 1.0 - eps)
        h_c = min(max(hi, eps), 1.0 - eps)
        yi = math.log(e_c / (1.0 - e_c))
        se = (math.log(h_c / (1.0 - h_c)) - math.log(l_c / (1.0 - l_c))) / (2.0 * z)
    else:
        yi = est
        se = (hi - lo) / (2.0 * z)
    if not (math.isfinite(yi) and math.isfinite(se) and se > 0):
        return None
    return yi, max(se * se, 1e-12)


def transform_correlation(r: float, n: float) -> tuple[float, float] | None:
    """Fisher's z transform for correlation coefficient r with sample size n > 3."""
    if not (math.isfinite(r) and math.isfinite(n)) or n <= 3 or abs(r) >= 1.0:
        return None
    return math.atanh(r), 1.0 / (n - 3.0)


def transform_proportion(events: float, n: float, cc: float = 0.5) -> tuple[float, float] | None:
    """Logit transform for single-arm proportion with continuity correction only at boundaries."""
    if not (math.isfinite(events) and math.isfinite(n)) or n <= 0 or events < 0 or events > n:
        return None
    eps = cc if (events == 0 or events == n) else 0.0
    a = events + eps
    b = (n - events) + eps
    yi = math.log(a / b)
    vi = 1.0 / a + 1.0 / b
    return (yi, vi) if math.isfinite(yi) and math.isfinite(vi) and vi > 0 else None


def transform_incidence_rate(events: float, person_time: float, cc: float = 0.5) -> tuple[float, float] | None:
    """Log incidence rate with continuity correction only when events == 0."""
    if not (math.isfinite(events) and math.isfinite(person_time)) or person_time <= 0 or events < 0:
        return None
    a = events + (cc if events == 0 else 0.0)
    yi = math.log(a / person_time)
    vi = 1.0 / a
    return (yi, vi) if math.isfinite(yi) and math.isfinite(vi) and vi > 0 else None


def transform_binary_2x2(
    e1: float, n1: float, e2: float, n2: float, scale: str = "log_or", cc: float = 0.5
) -> tuple[float, float] | None:
    if min(n1, n2) <= 0 or min(e1, e2) < 0 or e1 > n1 or e2 > n2:
        return None
    if scale in ("log_or", "log_rr"):
        zero_cell = (e1 == 0 or e1 == n1 or e2 == 0 or e2 == n2)
        c = cc if zero_cell else 0.0
        a, b = e1 + c, (n1 - e1) + c
        cc_e, d = e2 + c, (n2 - e2) + c
        n1_c, n2_c = n1 + 2.0 * c, n2 + 2.0 * c
        if scale == "log_or":
            yi = math.log((a * d) / (b * cc_e))
            vi = 1.0 / a + 1.0 / b + 1.0 / cc_e + 1.0 / d
        else:
            yi = math.log((a / n1_c) / (cc_e / n2_c))
            vi = 1.0 / a - 1.0 / n1_c + 1.0 / cc_e - 1.0 / n2_c
    elif scale == "rd":
        p1, p2 = e1 / n1, e2 / n2
        yi = p1 - p2
        vi = max((p1 * (1.0 - p1)) / n1 + (p2 * (1.0 - p2)) / n2, 1e-12)
    else:
        return None
    return (yi, vi) if math.isfinite(yi) and math.isfinite(vi) and vi > 0 else None


def transform_continuous(
    m1: float, sd1: float, n1: float, m2: float, sd2: float, n2: float, scale: str = "smd"
) -> tuple[float, float] | None:
    if min(n1, n2) < 2 or min(sd1, sd2) < 0:
        return None
    if scale == "md":
        yi = m1 - m2
        vi = (sd1 * sd1) / n1 + (sd2 * sd2) / n2
    elif scale == "smd":
        df = n1 + n2 - 2.0
        sp2 = ((n1 - 1.0) * sd1 * sd1 + (n2 - 1.0) * sd2 * sd2) / df
        if sp2 <= 0:
            return None
        d_cohen = (m1 - m2) / math.sqrt(sp2)
        j_corr = math.exp(
            math.lgamma(df / 2.0) - math.log(math.sqrt(df / 2.0)) - math.lgamma((df - 1.0) / 2.0)
        )
        yi = j_corr * d_cohen
        vi = (n1 + n2) / (n1 * n2) + (yi * yi) / (2.0 * (n1 + n2))
    else:
        return None
    return (yi, max(vi, 1e-12)) if math.isfinite(yi) and math.isfinite(vi) and vi > 0 else None


def enforce_scale_lock(studies: list[StudyDatum]) -> str:
    """Assert every study shares the same estimand_scale; raise ValueError otherwise."""
    scales = {s.estimand_scale for s in studies}
    if not scales:
        raise ValueError("Cannot pool empty study list")
    if len(scales) > 1:
        raise ValueError(f"Heterogeneous estimand scales refused without explicit conversion: {sorted(scales)}")
    return next(iter(scales))


def _canonical_cluster_id(label: str, doi: str | None, pub_year: int | None) -> str:
    if doi:
        return f"doi:{_norm_doi(doi)}"
    # Author surname + year normalization
    cleaned = re.sub(r"[^a-z0-9\s]", " ", (label or "").lower())
    toks = [t for t in cleaned.split() if len(t) > 1 and t not in {"et", "al", "the", "and", "study", "trial"}]
    author = toks[0] if toks else "unknown"
    yr = str(pub_year) if pub_year else ""
    return f"auth:{author}:{yr}" if yr else f"auth:{author}"


def _lookup_retraction(doi: str | None, rw_map: dict[str, str] | None) -> str:
    if not doi or not rw_map:
        return "active"
    nd = _norm_doi(doi)
    if nd in rw_map:
        return rw_map[nd]
    return "active"


def _build_ref_lookup(refs_raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize _extract_refs_map output into fast lookup by number, rid, and (author, year)."""
    by_num: dict[str, str] = {}
    by_rid: dict[str, str] = {}
    by_ay: dict[tuple[str, str], str] = {}
    for idx, (rid, val) in enumerate(refs_raw.items(), start=1):
        if isinstance(val, str):
            doi = _norm_doi(val)
            if doi:
                by_rid[rid] = doi
                by_num[str(idx)] = doi
                m_dig = re.search(r"(\d+)$", rid)
                if m_dig:
                    by_num.setdefault(m_dig.group(1), doi)
        elif isinstance(val, dict):
            doi = _norm_doi(val.get("doi") or "")
            if not doi:
                continue
            by_rid[rid] = doi
            by_num[str(idx)] = doi
            m_dig = re.search(r"(\d+)$", rid)
            if m_dig:
                by_num.setdefault(m_dig.group(1), doi)
            auth = (val.get("author") or "").strip().lower()
            yr = (val.get("year") or "").strip()
            if auth and yr:
                by_ay[(auth, yr)] = doi
    return {"by_num": by_num, "by_rid": by_rid, "by_ay": by_ay}


def _match_ref_doi(label: str, refs_map: dict[str, Any]) -> str | None:
    if not label:
        return None
    md = DOI_INLINE_RE.search(label)
    if md:
        return _norm_doi(md.group(1))
    if not refs_map:
        return None
    # Support both normalized lookup dict and raw _extract_refs_map dict
    lk = refs_map if "by_num" in refs_map else _build_ref_lookup(refs_map)
    for m in REF_NUM_RE.finditer(label):
        rnum = m.group(1) or m.group(2)
        if rnum in lk["by_num"]:
            return lk["by_num"][rnum]
    # Author + year fallback (e.g., "Smith 2019" or "Smith et al., 2019")
    ym = YEAR_RE.search(label)
    if ym:
        yr = ym.group(1)
        cleaned = re.sub(r"[^a-z\s]", " ", label.lower())
        toks = [t for t in cleaned.split() if len(t) >= 3 and t not in {"et", "al", "the", "and", "study", "trial"}]
        if toks and (toks[0], yr) in lk["by_ay"]:
            return lk["by_ay"][(toks[0], yr)]
    return None


def _is_section_header_row(row: list[str]) -> bool:
    non_empty = [c.strip() for c in row if c and c.strip()]
    if len(non_empty) == 1 and len(non_empty[0]) >= 3 and len(non_empty[0]) <= 120:
        if not EST_CI_RE.search(non_empty[0]) and not POOLED_ROW_PATTERNS.search(non_empty[0]):
            return True
    return False


def _extract_col_roles(headers: list[str]) -> dict[str, int]:
    roles: dict[str, int] = {}
    for idx, h_raw in enumerate(headers):
        h = re.sub(r"\s+", " ", (h_raw or "").strip().lower())
        if not h:
            continue
        if "study" in h or "author" in h or "trial" in h or "reference" in h or (idx == 0 and h in {"name", "id", "cohort", "first author"}):
            roles.setdefault("label", idx)
        elif re.search(r"\b(events?\s*[/]\s*(?:total|n)|n\s*/\s*n)\b", h):
            if "e1_n1" not in roles:
                roles["e1_n1"] = idx
            else:
                roles.setdefault("e2_n2", idx)
        elif re.search(r"\b(se|std\.?\s*err(?:or)?|standard\s+error)\b", h):
            roles.setdefault("se", idx)
        elif re.search(r"\b(lo|lower|lcl|ci\s*low|ll)\b", h) and "ci" in h or h in {"lower", "lcl", "ll", "95% ci lower", "ci lower"}:
            roles.setdefault("ci_lo", idx)
        elif re.search(r"\b(hi|upper|ucl|ci\s*high|ul)\b", h) and "ci" in h or h in {"upper", "ucl", "ul", "95% ci upper", "ci upper"}:
            roles.setdefault("ci_hi", idx)
        elif re.search(r"\b(95%?\s*ci|90%?\s*ci|99%?\s*ci|confidence\s+interval)\b", h):
            roles.setdefault("ci", idx)
        elif re.search(r"\b(?:log|ln)\s*[\(\[]?\s*(?:or|rr|hr|irr|es|effect|theta)\b", h):
            roles.setdefault("log_est", idx)
        elif re.search(r"\b(or|rr|hr|irr|smd|wmd|md|rd|es|effect(?:\s+size)?|estimate|beta|coef(?:ficient)?|hedges|odds\s+ratio|risk\s+ratio|hazard\s+ratio|mean\s+diff)\b", h):
            roles.setdefault("est", idx)
        elif re.search(r"\b(pearson|corr(?:elation)?|r)\b", h) and idx > 0 and h in {"r", "corr", "correlation", "pearson r"}:
            roles.setdefault("r", idx)
        elif re.search(r"\b(person[- ]?years?|py|person[- ]?time|follow[- ]?up\s+years?)\b", h):
            roles.setdefault("person_time", idx)
        elif re.search(r"\b(events?|cases|deaths|responders)\b", h):
            if "events" not in roles:
                roles["events"] = idx
            else:
                roles.setdefault("events2", idx)
        elif re.search(r"\b(mean\s*±\s*sd|mean\s*\(\s*sd\s*\))\b", h):
            if "msd1" not in roles:
                roles["msd1"] = idx
            else:
                roles.setdefault("msd2", idx)
        elif re.search(r"\b(total|sample\s+size|subjects|patients|participants|n)\b", h) and len(h) <= 24:
            if "n1" not in roles:
                roles["n1"] = idx
            else:
                roles.setdefault("n2", idx)
        elif re.search(r"\bdoi\b", h):
            roles.setdefault("doi", idx)
        elif re.search(r"\byear\b", h):
            roles.setdefault("year", idx)
    roles.setdefault("label", 0)
    return roles


def extract_table_rows(
    headers: list[str],
    rows: list[list[str]],
    *,
    pmcid: str = "",
    table_id: str = "",
    caption: str = "",
    body_context: str = "",
    source_provenance: str = "xml_table_printed",
    refs_map: dict[str, str] | None = None,
    rw_map: dict[str, str] | None = None,
    min_studies: int = 3,
    allow_body_scale: bool = True,
) -> list[ExtractedSynthesis]:
    """Extract one or more scale-locked syntheses from a generic 2D table."""
    if not headers or not rows:
        return []
    joined_headers = " | ".join(h for h in headers if h)
    # Exclude demographics/RoB/search tables early
    if EXCLUDE_TABLE_PATTERNS.search(f"{caption} {joined_headers}"):
        # Only override if table explicitly says forest/meta-analysis effect estimate
        if not re.search(r"\b(odds\s+ratio|risk\s+ratio|hazard\s+ratio|pooled\s+effect|mean\s+difference|hedges)\b", f"{caption} {joined_headers}", re.IGNORECASE):
            return []

    ci_level = _detect_ci_level(f"{caption} {joined_headers}")
    roles = _extract_col_roles(headers)

    # Determine scale strictly with explicit source tracking
    scale, is_log_hdr = detect_estimand_scale(joined_headers)
    scale_source = "header_explicit" if scale else ""
    if scale is None:
        scale, is_log_cap = detect_estimand_scale(caption)
        if scale:
            scale_source = "caption_explicit"
            is_log_hdr = is_log_hdr or is_log_cap
    if scale is None and allow_body_scale and body_context:
        scale, is_log_body = detect_estimand_scale(body_context)
        if scale:
            scale_source = "body_text_resolved"
            is_log_hdr = is_log_hdr or is_log_body
    if scale is None:
        # Allow pure explicit log_est + se tables as generic
        if "log_est" in roles and "se" in roles:
            scale, scale_source, is_log_hdr = "generic", "header_explicit", True
        elif "r" in roles and "n1" in roles:
            scale, scale_source = "fisher_z", "header_explicit"
        elif "events" in roles and "person_time" in roles:
            scale, scale_source = "log_rate", "header_explicit"
        elif "e1_n1" in roles and "e2_n2" in roles:
            scale, scale_source = "log_or", "default_binary_2x2"
        else:
            return []

    # Check if pooled I^2 is mentioned in caption
    i2_match = I2_RE.search(caption)
    global_i2 = float(i2_match.group(1)) if i2_match else None

    # Parse rows into subgroups (split only on genuine section headers)
    buckets: dict[str, list[StudyDatum]] = {}
    pooled_by_bucket: dict[str, dict[str, Any]] = {}
    current_subgroup = ""
    refs_map = refs_map or {}

    for r_idx, raw_row in enumerate(rows):
        if not any(c and c.strip() for c in raw_row):
            continue
        if _is_section_header_row(raw_row):
            cand = next(c.strip() for c in raw_row if c and c.strip())
            if len(cand) < 80:
                current_subgroup = cand
            continue

        def _cell(key: str) -> str:
            ci = roles.get(key)
            if ci is None or ci >= len(raw_row):
                return ""
            return (raw_row[ci] or "").strip()

        label = _cell("label")
        if not label or len(label) < 2:
            continue
        is_pooled = bool(POOLED_ROW_PATTERNS.search(label))
        if not is_pooled:
            # Skip repeated header rows
            if label.lower() in {"study", "author", "author (year)", "trial", "first author"}:
                continue

        # Attempt structured extraction in strict priority order (never manufacture missing values!)
        parsed_tuple: tuple[float, float, float | None, float | None, float | None, bool, str] | None = None
        extra_counts: dict[str, float | None] = {}

        # Case 1: explicit log_est + se
        if parsed_tuple is None and "log_est" in roles and "se" in roles:
            yv = _safe_float(_cell("log_est"))
            sev = _safe_float(_cell("se"))
            if yv is not None and sev is not None and sev > 0:
                parsed_tuple = (yv, sev * sev, yv, None, None, True, f"{_cell('log_est')} | SE={_cell('se')}")

        # Case 2: separate est, ci_lo, ci_hi columns
        if parsed_tuple is None and ("est" in roles or "log_est" in roles) and "ci_lo" in roles and "ci_hi" in roles:
            ekey = "log_est" if "log_est" in roles else "est"
            ev = _safe_float(_cell(ekey))
            lv = _safe_float(_cell("ci_lo"))
            hv = _safe_float(_cell("ci_hi"))
            if ev is not None and lv is not None and hv is not None:
                res = _transform_est_ci(ev, lv, hv, scale, is_log_input=(is_log_hdr or ekey == "log_est"), ci_level=ci_level)
                if res:
                    parsed_tuple = (res[0], res[1], ev, lv, hv, (is_log_hdr or ekey == "log_est"), f"{_cell(ekey)} [{_cell('ci_lo')}, {_cell('ci_hi')}]")

        # Case 3: combined "est (lo–hi)" in est or ci column
        if parsed_tuple is None:
            for ckey in ("est", "ci", "log_est"):
                if ckey not in roles:
                    continue
                ct = _cell(ckey)
                m = EST_CI_RE.match(ct)
                if m:
                    ev, lv, hv = _safe_float(m.group(1)), _safe_float(m.group(2)), _safe_float(m.group(3))
                    if ev is not None and lv is not None and hv is not None:
                        res = _transform_est_ci(ev, lv, hv, scale, is_log_input=(is_log_hdr or ckey == "log_est"), ci_level=ci_level)
                        if res:
                            parsed_tuple = (res[0], res[1], ev, lv, hv, (is_log_hdr or ckey == "log_est"), ct)
                            break

        # Case 4: est + separate ci column containing "(lo, hi)" or "lo–hi"
        if parsed_tuple is None and "est" in roles and "ci" in roles:
            ev = _safe_float(_cell("est"))
            ct = _cell("ci")
            mc = re.match(r"^\s*[\(\[]?\s*([+\-−]?\d+(?:\.\d+)?)\s*(?:[,;]|to|–|—|-)\s*([+\-−]?\d+(?:\.\d+)?)\s*[\)\]]?\s*$", ct, re.IGNORECASE)
            if ev is not None and mc:
                lv, hv = _safe_float(mc.group(1)), _safe_float(mc.group(2))
                if lv is not None and hv is not None:
                    res = _transform_est_ci(ev, lv, hv, scale, is_log_input=is_log_hdr, ci_level=ci_level)
                    if res:
                        parsed_tuple = (res[0], res[1], ev, lv, hv, is_log_hdr, f"{_cell('est')} {ct}")

        # Case 5: est + se column (or combined "est ± se")
        if parsed_tuple is None and "est" in roles and "se" in roles:
            ev = _safe_float(_cell("est"))
            sev = _safe_float(_cell("se"))
            if ev is not None and sev is not None and sev > 0:
                if scale in RATIO_SCALES and not is_log_hdr:
                    # Ambiguous whether SE is on linear or log scale unless labeled -> treat cautiously only if linear
                    pass
                else:
                    parsed_tuple = (ev, sev * sev, ev, None, None, is_log_hdr, f"{_cell('est')} | SE={_cell('se')}")
        if parsed_tuple is None and "est" in roles and scale in (LINEAR_SCALES | {"generic"}):
            ms = EST_SE_RE.match(_cell("est"))
            if ms:
                ev, sev = _safe_float(ms.group(1)), _safe_float(ms.group(2))
                if ev is not None and sev is not None and sev > 0:
                    parsed_tuple = (ev, sev * sev, ev, None, None, is_log_hdr, _cell("est"))

        # Case 6: binary 2x2 fractions "e1/n1", "e2/n2"
        if parsed_tuple is None and "e1_n1" in roles and "e2_n2" in roles and scale in ("log_or", "log_rr", "rd"):
            m1 = FRAC_RE.match(_cell("e1_n1"))
            m2 = FRAC_RE.match(_cell("e2_n2"))
            if m1 and m2:
                e1, n1 = _safe_float(m1.group(1)), _safe_float(m1.group(2))
                e2, n2 = _safe_float(m2.group(1)), _safe_float(m2.group(2))
                if None not in (e1, n1, e2, n2):
                    res = transform_binary_2x2(e1, n1, e2, n2, scale=scale)
                    if res:
                        parsed_tuple = (res[0], res[1], None, None, None, True, f"{_cell('e1_n1')} vs {_cell('e2_n2')}")
                        extra_counts = {"e1": e1, "n1": n1, "e2": e2, "n2": n2, "sample_size": n1 + n2}

        # Case 7: continuous mean±SD + n1, n2
        if parsed_tuple is None and "msd1" in roles and "msd2" in roles and "n1" in roles and "n2" in roles and scale in ("md", "smd"):
            mm1 = MEAN_SD_RE.match(_cell("msd1"))
            mm2 = MEAN_SD_RE.match(_cell("msd2"))
            n1v = _safe_float(_cell("n1"))
            n2v = _safe_float(_cell("n2"))
            if mm1 and mm2 and n1v is not None and n2v is not None:
                m1v, sd1v = _safe_float(mm1.group(1)), _safe_float(mm1.group(2))
                m2v, sd2v = _safe_float(mm2.group(1)), _safe_float(mm2.group(2))
                if None not in (m1v, sd1v, m2v, sd2v):
                    res = transform_continuous(m1v, sd1v, n1v, m2v, sd2v, n2v, scale=scale)
                    if res:
                        parsed_tuple = (res[0], res[1], None, None, None, False, f"{_cell('msd1')} vs {_cell('msd2')}")
                        extra_counts = {"n1": n1v, "n2": n2v, "sample_size": n1v + n2v}

        # Case 8: correlation r + n
        if parsed_tuple is None and "r" in roles and "n1" in roles and scale == "fisher_z":
            rv, nv = _safe_float(_cell("r")), _safe_float(_cell("n1"))
            if rv is not None and nv is not None:
                res = transform_correlation(rv, nv)
                if res:
                    parsed_tuple = (res[0], res[1], rv, None, None, False, f"r={_cell('r')}, n={_cell('n1')}")
                    extra_counts = {"sample_size": nv}

        # Case 9: single-arm proportion events / n
        if parsed_tuple is None and "events" in roles and "n1" in roles and scale == "logit_prop":
            ev, nv = _safe_float(_cell("events")), _safe_float(_cell("n1"))
            if ev is not None and nv is not None:
                res = transform_proportion(ev, nv)
                if res:
                    parsed_tuple = (res[0], res[1], ev / nv if nv > 0 else None, None, None, False, f"{_cell('events')}/{_cell('n1')}")
                    extra_counts = {"e1": ev, "n1": nv, "sample_size": nv}

        # Case 10: incidence rate events / person_time
        if parsed_tuple is None and "events" in roles and "person_time" in roles and scale == "log_rate":
            ev, ptv = _safe_float(_cell("events")), _safe_float(_cell("person_time"))
            if ev is not None and ptv is not None:
                res = transform_incidence_rate(ev, ptv)
                if res:
                    parsed_tuple = (res[0], res[1], ev / ptv if ptv > 0 else None, None, None, False, f"{_cell('events')}/{_cell('person_time')} PY")
                    extra_counts = {"e1": ev, "sample_size": ptv}

        # Fallback scan of non-label cells for combined "est (lo–hi)" when headers were unnamed
        if parsed_tuple is None and scale in (RATIO_SCALES | LINEAR_SCALES):
            for c_idx, cell_val in enumerate(raw_row):
                if c_idx == roles["label"]:
                    continue
                ct = (cell_val or "").strip()
                m = EST_CI_RE.match(ct)
                if m:
                    ev, lv, hv = _safe_float(m.group(1)), _safe_float(m.group(2)), _safe_float(m.group(3))
                    if ev is not None and lv is not None and hv is not None:
                        res = _transform_est_ci(ev, lv, hv, scale, is_log_input=is_log_hdr, ci_level=ci_level)
                        if res:
                            parsed_tuple = (res[0], res[1], ev, lv, hv, is_log_hdr, ct)
                            break

        if parsed_tuple is None:
            continue

        yi, vi, raw_est, raw_lo, raw_hi, is_log_val, cell_txt = parsed_tuple
        bkey = current_subgroup or "__main__"

        if is_pooled:
            pooled_by_bucket[bkey] = {
                "label": label,
                "yi": yi,
                "vi": vi,
                "se": math.sqrt(vi),
                "raw_est": raw_est,
                "raw_lo": raw_lo,
                "raw_hi": raw_hi,
                "reported_i2": global_i2,
                "cell_text": cell_txt,
            }
            continue

        ym = YEAR_RE.search(_cell("year") or label)
        pub_year = int(ym.group(1)) if ym else None
        doi_cell = _cell("doi")
        doi = _norm_doi(doi_cell) if doi_cell and "10." in doi_cell else _match_ref_doi(label, refs_map)
        retr_status = _lookup_retraction(doi, rw_map)
        cid = _canonical_cluster_id(label, doi, pub_year)

        datum = StudyDatum(
            study_id=f"{pmcid}:{table_id}:{r_idx}",
            label=label[:120],
            yi=yi,
            vi=vi,
            estimand_scale=scale,
            source_provenance=source_provenance,
            scale_source=scale_source,
            value_origin="printed",
            extraction_uncertainty_se=0.0,
            pmcid=pmcid,
            table_id=table_id,
            row_idx=r_idx,
            cell_text=cell_txt[:120],
            subgroup=current_subgroup,
            raw_est=raw_est,
            raw_lo=raw_lo,
            raw_hi=raw_hi,
            sample_size=extra_counts.get("sample_size"),
            e1=extra_counts.get("e1"),
            n1=extra_counts.get("n1"),
            e2=extra_counts.get("e2"),
            n2=extra_counts.get("n2"),
            doi=doi,
            pub_year=pub_year,
            cluster_id=cid,
            retraction_status=retr_status,
            is_log_input=is_log_val,
            ci_level=ci_level,
        )
        buckets.setdefault(bkey, []).append(datum)

    syntheses: list[ExtractedSynthesis] = []
    # If subgroups each have >= min_studies keep them separate; otherwise merge into __main__
    big_subgroups = {k: v for k, v in buckets.items() if len(v) >= min_studies}
    if len(big_subgroups) >= 2:
        final_buckets = big_subgroups
    else:
        merged: list[StudyDatum] = []
        for v in buckets.values():
            merged.extend(v)
        final_buckets = {"__main__": merged} if len(merged) >= min_studies else {}

    for bkey, studies in final_buckets.items():
        # Deduplicate identical row fingerprints inside a table
        seen_fp: set[tuple[str, float, float]] = set()
        deduped: list[StudyDatum] = []
        for s in studies:
            fp = (s.label.lower()[:40], round(s.yi, 5), round(s.vi, 5))
            if fp not in seen_fp:
                seen_fp.add(fp)
                deduped.append(s)
        if len(deduped) < min_studies:
            continue
        warnings: list[str] = []
        if scale_source == "body_text_resolved":
            warnings.append("scale_resolved_from_body_text_requires_spot_check")
        if scale_source == "default_binary_2x2":
            warnings.append("default_log_or_applied_to_2x2_counts")
        sg_label = "" if bkey == "__main__" else bkey
        syn_id = f"{pmcid}:{table_id}" + (f":{re.sub(r'[^a-z0-9]+', '_', sg_label.lower()).strip('_')[:24]}" if sg_label else "")
        syntheses.append(
            ExtractedSynthesis(
                synthesis_id=syn_id,
                pmcid=pmcid,
                title="",
                table_id=table_id,
                caption=caption[:300],
                estimand_scale=scale,
                scale_source=scale_source,
                source_provenance=source_provenance,
                studies=deduped,
                reported_pooled=pooled_by_bucket.get(bkey) or pooled_by_bucket.get("__main__"),
                reported_i2=global_i2,
                subgroup=sg_label,
                warnings=warnings,
            )
        )
    return syntheses


def _xml_table_to_grid(tbl_el: ET.Element) -> tuple[list[str], list[list[str]]]:
    """Parse JATS <table> into (headers, body_rows), expanding colspan cleanly."""
    headers: list[str] = []
    rows: list[list[str]] = []

    def _row_cells(tr: ET.Element) -> list[str]:
        out: list[str] = []
        for child in tr:
            if _local_tag(child.tag) not in {"th", "td"}:
                continue
            txt = re.sub(r"\s+", " ", _text(child)).strip()
            colspan = 1
            try:
                colspan = max(1, min(12, int(child.attrib.get("colspan", "1"))))
            except ValueError:
                colspan = 1
            out.append(txt)
            for _ in range(colspan - 1):
                out.append("")
        return out

    thead = None
    tbody = None
    for child in tbl_el:
        lt = _local_tag(child.tag)
        if lt == "thead":
            thead = child
        elif lt == "tbody":
            tbody = child
    if thead is not None:
        trs = [c for c in thead if _local_tag(c.tag) == "tr"]
        if trs:
            # Merge multi-row headers column-wise
            grid = [_row_cells(tr) for tr in trs]
            width = max((len(g) for g in grid), default=0)
            headers = []
            for ci in range(width):
                parts = [g[ci] for g in grid if ci < len(g) and g[ci]]
                headers.append(" ".join(dict.fromkeys(parts)))
    if tbody is not None:
        for tr in tbody:
            if _local_tag(tr.tag) == "tr":
                rows.append(_row_cells(tr))
    else:
        for tr in tbl_el:
            if _local_tag(tr.tag) == "tr":
                rc = _row_cells(tr)
                if not headers:
                    headers = rc
                else:
                    rows.append(rc)
    if not headers and rows:
        headers, rows = rows[0], rows[1:]
    return headers, rows


def extract_xml_article_multiscale(
    xml_bytes: bytes,
    *,
    pmcid: str = "",
    rw_map: dict[str, str] | None = None,
    min_studies: int = 3,
    allow_body_scale: bool = True,
) -> dict[str, Any]:
    """Parse one PMC OA JATS XML file into syntheses + full metadata & attrition info."""
    root = ET.fromstring(xml_bytes)
    title = ""
    abstract_parts: list[str] = []
    pub_year: int | None = None
    journal = ""
    has_supp = False
    supp_files: list[str] = []
    fig_count = 0
    table_count = 0
    ref_map = _extract_refs_map(root)

    # Map table id -> referencing paragraph text
    table_ref_contexts: dict[str, list[str]] = {}
    for el in root.iter():
        lt = _local_tag(el.tag)
        if lt == "article-title" and not title:
            title = re.sub(r"\s+", " ", _text(el)).strip()
        elif lt == "journal-title" and not journal:
            journal = re.sub(r"\s+", " ", _text(el)).strip()
        elif lt == "abstract":
            abstract_parts.append(re.sub(r"\s+", " ", _text(el)).strip())
        elif lt == "pub-date" and pub_year is None:
            for ch in el:
                if _local_tag(ch.tag) == "year":
                    yv = (ch.text or "").strip()
                    if yv.isdigit() and 1950 <= int(yv) <= 2030:
                        pub_year = int(yv)
        elif lt == "supplementary-material":
            has_supp = True
            for k, v in el.attrib.items():
                if k.endswith("href") and v:
                    supp_files.append(v)
        elif lt == "fig":
            fig_count += 1
        elif lt == "p":
            # Look for <xref ref-type="table" rid="...">
            rids = [
                ch.attrib.get("rid", "")
                for ch in el.iter()
                if _local_tag(ch.tag) == "xref" and ch.attrib.get("ref-type") == "table" and ch.attrib.get("rid")
            ]
            if rids:
                ptxt = re.sub(r"\s+", " ", _text(el)).strip()
                for rid in rids:
                    for single in rid.split():
                        table_ref_contexts.setdefault(single, []).append(ptxt)

    abstract_text = " ".join(abstract_parts)
    syntheses: list[ExtractedSynthesis] = []
    skipped_reasons: dict[str, int] = {}

    for tw in root.iter():
        if _local_tag(tw.tag) != "table-wrap":
            continue
        table_count += 1
        tid = tw.attrib.get("id", f"tbl_{table_count}")
        caption = ""
        for ch in tw:
            if _local_tag(ch.tag) == "caption":
                caption = re.sub(r"\s+", " ", _text(ch)).strip()
        tbl_el = next((ch for ch in tw.iter() if _local_tag(ch.tag) == "table"), None)
        if tbl_el is None:
            skipped_reasons["no_html_table_element"] = skipped_reasons.get("no_html_table_element", 0) + 1
            continue
        headers, rows = _xml_table_to_grid(tbl_el)
        if not rows:
            skipped_reasons["empty_table"] = skipped_reasons.get("empty_table", 0) + 1
            continue
        body_ctx = " ".join(table_ref_contexts.get(tid, [])) or abstract_text
        found = extract_table_rows(
            headers,
            rows,
            pmcid=pmcid,
            table_id=tid,
            caption=caption,
            body_context=body_ctx,
            source_provenance="xml_table_printed",
            refs_map=ref_map,
            rw_map=rw_map,
            min_studies=min_studies,
            allow_body_scale=allow_body_scale,
        )
        if found:
            for syn in found:
                syn.title = title[:200]
            syntheses.extend(found)
        else:
            if EXCLUDE_TABLE_PATTERNS.search(f"{caption} {' '.join(headers)}"):
                key = "excluded_table1_or_rob"
            else:
                sc, _ = detect_estimand_scale(f"{caption} {' '.join(headers)} {body_ctx}")
                key = "has_scale_but_unparseable_rows" if sc else "no_scale_detected"
            skipped_reasons[key] = skipped_reasons.get(key, 0) + 1

    return {
        "pmcid": pmcid,
        "title": title,
        "journal": journal,
        "pub_year": pub_year,
        "has_supp": has_supp,
        "supp_files": supp_files,
        "table_count": table_count,
        "fig_count": fig_count,
        "ref_count": len(ref_map),
        "syntheses": syntheses,
        "skipped_reasons": skipped_reasons,
    }
