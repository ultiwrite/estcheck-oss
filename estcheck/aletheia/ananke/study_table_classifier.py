# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Strict 6-class primary-study table classifier for Project ANANKE (v0.14.0).

Eliminates the v0.13.0 EPISTASIS extraction artifact in which outcome/risk-factor
summary tables, sensitivity-analysis rows, and column-alignment errors entered
primary-study clustering and inflated nominal N/S ratios.

Classes:
  1. genuine_primary_study_table
  2. outcome_or_risk_factor_summary
  3. sensitivity_or_model_summary
  4. subgroup_summary
  5. baseline_characteristics
  6. alignment_or_numeric_artifact
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any

TABLE_CLASSES = (
    "genuine_primary_study_table",
    "outcome_or_risk_factor_summary",
    "sensitivity_or_model_summary",
    "subgroup_summary",
    "baseline_characteristics",
    "alignment_or_numeric_artifact",
)

# Strong primary-study / trial / cohort row label patterns
AUTH_YEAR_RE = re.compile(
    r"^[A-Z\u00C0-\u024F][a-zA-Z\u00C0-\u024F\-'’]+(?:\s+(?:et\s+al\.?|and\s+[A-Z\u00C0-\u024F][a-zA-Z\u00C0-\u024F\-']+|[A-Z]{1,3}|&\s*[A-Z\u00C0-\u024F][a-zA-Z\u00C0-\u024F\-']+))?"
    r"[,;\s/\(]*(19[5-9]\d|20[0-2]\d)\b"
)
TRIAL_ID_RE = re.compile(
    r"\b(NCT\d{8}|ISRCTN\d{8}|ACTRN\d{14}|ChiCTR[A-Za-z0-9\-]+|EUCTR\d{4}-\d{6}-\d{2}|UMIN\d{9}|DRKS\d{8})\b",
    re.IGNORECASE,
)
YEAR_RE = re.compile(r"\b(19[5-9]\d|20[0-2]\d)\b")
COHORT_RE = re.compile(
    r"\b(UK\s+Biobank|CHARLS|NHANES|Framingham|WHI|NHS|HPFS|EPIC|ARIC|MESA|Rotterdam\s+Study|TOPMed|All\s+of\s+Us|Biobank\s+Japan|FinnGen|TLGS|Tehran\s+Lipid|ELSA|HRS|SHARE|KLoSA|PREDIMED)\b",
    re.IGNORECASE,
)

# Non-study row patterns that MUST be excluded from primary-study denominators
SENSITIVITY_ROW_RE = re.compile(
    r"\b("
    r"excluding|leave[- ]one[- ]out|without\s+|omitting|trim\s+and\s+fill|"
    r"primary\s+analysis|main\s+analysis|sensitivity\s*(?:analysis)?|"
    r"random[- ]effects|fixed[- ]effects|common[- ]effects|dersimonian|reml|"
    r"hartung[- ]knapp|hksj|paule[- ]mandel|working,?\s*[ρr]|model\s+\d|"
    r"adjusted\s+model|unadjusted|multivariable|crude\s+model|"
    r"overall|pooled|summary|combined|subtotal|total|meta[- ]regression"
    r")\b",
    re.IGNORECASE,
)
SUBGROUP_ROW_RE = re.compile(
    r"\b(subgroup|stratif|age\s*[<>≤≥]|male\s+only|female\s+only|bmi\s*[<>≤≥]|"
    r"stage\s+[IVX1-4]+|region|asia|europe|north\s+america|high\s+income|low\s+income|"
    r"high\s+quality|low\s+quality|moderate\s+risk|high\s+risk|low\s+risk|"
    r"follow[- ]up\s*[<>≤≥]|duration\s*[<>≤≥]|dose\s*[<>≤≥])\b",
    re.IGNORECASE,
)
BASELINE_CAPTION_RE = re.compile(
    r"\b(baseline\s+characteristics|demographic|patient\s+characteristics|"
    r"risk\s+of\s+bias|rob\s*2|robins[- ]i|newcastle[- ]ottawa|quadas|grade\s+assessment|"
    r"search\s+strategy|prisma|inclusion\s+criteria|exclusion\s+criteria)\b",
    re.IGNORECASE,
)
NUMERIC_LABEL_RE = re.compile(
    r"^\s*[\+\-−]?\d+(?:\s*[/–—\-]\s*\d+|\.\d+)?\s*(?:\(\s*\d+(?:\.\d+)?%?\s*\)|%|nm|mm|mg|kg|years?|yrs?|months?|weeks?|days?)?\s*$",
    re.IGNORECASE,
)
EST_CI_INSIDE_LABEL_RE = re.compile(r"\d+\.\d+\s*\(\s*\d+\.\d+\s*[–—\-;,to]+\s*\d+\.\d+\s*\)")


@dataclass(frozen=True)
class TableClassification:
    table_class: str
    is_genuine_primary_study_table: bool
    n_rows: int
    n_study_id_rows: int
    n_auth_year_rows: int
    n_trial_id_rows: int
    n_cohort_rows: int
    n_sensitivity_rows: int
    n_subgroup_rows: int
    n_numeric_or_aligned_rows: int
    study_id_fraction: float
    reasons: tuple[str, ...]
    valid_row_indices: tuple[int, ...]
    excluded_row_indices: tuple[int, ...]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


POOLED_SUBGROUP_CELL_RE = re.compile(
    r"\b(?:cohort\s+studies|case[–\- ]control\s+studies|cross[–\- ]sectional\s+studies|"
    r"randomized\s+controlled\s+trials?|adjusted\s+risk\s+factors?|crude\s+ors?|"
    r"observational\s+studies|studies\s*\(\s*\d+\s*\)|trials\s*\(\s*\d+\s*\))\b",
    re.IGNORECASE,
)
MULTI_STUDY_LIST_RE = re.compile(r"et\s+al\.?.*et\s+al\.?", re.IGNORECASE)
NON_STUDY_NAME_PREFIX_RE = re.compile(
    r"^(?:COVID|SARS|Updated|Overall|Pooled|Total|Subgroup|Meta|Model|Analysis|Adjusted|Unadjusted|Crude|Cohort|Case|Randomized)\b",
    re.IGNORECASE,
)
STUDY_SYNTAX_RE = re.compile(
    r"(?:et\s+al\.?|\d{4}|\[\s*\d+\s*\]|[A-Za-z]+[-–][A-Z0-9]{2,}|\b(?:NCT|ISRCTN|ACTRN|ChiCTR|EUCTR)\d)",
    re.IGNORECASE,
)


def is_verifiable_study_label(label: str, *, doi: str | None = None, pmid: str | None = None) -> tuple[bool, str]:
    """Return (is_study, signal_kind) for a single row label."""
    s = (label or "").strip()
    if not s or len(s) < 3:
        return False, "empty"
    if NUMERIC_LABEL_RE.match(s) or EST_CI_INSIDE_LABEL_RE.search(s):
        return False, "numeric_artifact"
    if POOLED_SUBGROUP_CELL_RE.search(s) or MULTI_STUDY_LIST_RE.search(s):
        return False, "pooled_subgroup_or_list"
    if SENSITIVITY_ROW_RE.search(s) and not TRIAL_ID_RE.search(s):
        # Allow genuine study labels that happen to append "(sensitivity)" only if auth+year starts cleanly
        if not AUTH_YEAR_RE.match(s):
            return False, "sensitivity_row"
    has_study_syntax = bool(
        AUTH_YEAR_RE.match(s)
        or TRIAL_ID_RE.search(s)
        or COHORT_RE.search(s)
        or STUDY_SYNTAX_RE.search(s)
    )
    if doi and doi.startswith("10.") and has_study_syntax:
        return True, "doi"
    if pmid and str(pmid).isdigit() and has_study_syntax:
        return True, "pmid"
    if TRIAL_ID_RE.search(s):
        return True, "trial_registry_id"
    if AUTH_YEAR_RE.match(s):
        return True, "author_year"
    if YEAR_RE.search(s) and re.match(r"^[A-Z\u00C0-\u024F][a-zA-Z\u00C0-\u024F\-']{1,}", s):
        if not SUBGROUP_ROW_RE.search(s) and not SENSITIVITY_ROW_RE.search(s) and not NON_STUDY_NAME_PREFIX_RE.match(s):
            return True, "name_year"
    if COHORT_RE.search(s) and not SENSITIVITY_ROW_RE.search(s):
        return True, "named_cohort"
    return False, "non_study_label"


def classify_table_rows(
    labels: list[str],
    *,
    caption: str = "",
    dois: list[str | None] | None = None,
    pmids: list[str | None] | None = None,
    min_study_fraction: float = 0.60,
    min_valid_rows: int = 3,
) -> TableClassification:
    """Classify a candidate synthesis table into one of 6 mutually exclusive classes."""
    n = len(labels)
    if n == 0:
        return TableClassification(
            table_class="alignment_or_numeric_artifact",
            is_genuine_primary_study_table=False,
            n_rows=0, n_study_id_rows=0, n_auth_year_rows=0, n_trial_id_rows=0,
            n_cohort_rows=0, n_sensitivity_rows=0, n_subgroup_rows=0,
            n_numeric_or_aligned_rows=0, study_id_fraction=0.0,
            reasons=("empty_table",), valid_row_indices=(), excluded_row_indices=(),
        )

    dois = dois if dois and len(dois) == n else [None] * n
    pmids = pmids if pmids and len(pmids) == n else [None] * n
    n_study = n_ay = n_tr = n_co = n_sens = n_sub = n_num = 0
    valid_idx: list[int] = []
    excl_idx: list[int] = []

    for i, raw in enumerate(labels):
        lab = (raw or "").strip()
        if NUMERIC_LABEL_RE.match(lab) or EST_CI_INSIDE_LABEL_RE.search(lab):
            n_num += 1
            excl_idx.append(i)
            continue
        is_st, kind = is_verifiable_study_label(lab, doi=dois[i], pmid=pmids[i])
        if SENSITIVITY_ROW_RE.search(lab) and not (kind in ("doi", "pmid", "trial_registry_id") or AUTH_YEAR_RE.match(lab)):
            n_sens += 1
            excl_idx.append(i)
            continue
        if is_st:
            n_study += 1
            valid_idx.append(i)
            if kind == "author_year":
                n_ay += 1
            elif kind == "trial_registry_id":
                n_tr += 1
            elif kind == "named_cohort":
                n_co += 1
        else:
            excl_idx.append(i)
            if SUBGROUP_ROW_RE.search(lab):
                n_sub += 1

    frac = n_study / float(n)
    reasons: list[str] = []

    if n_num >= max(1, int(0.30 * n)):
        cls_name = "alignment_or_numeric_artifact"
        reasons.append(f"numeric_or_ci_in_label_rows={n_num}/{n}")
    elif BASELINE_CAPTION_RE.search(caption or "") and n_study <= 1:
        cls_name = "baseline_characteristics"
        reasons.append("baseline_or_rob_caption_without_study_effects")
    elif n_sens >= max(2, int(0.35 * n)):
        cls_name = "sensitivity_or_model_summary"
        reasons.append(f"sensitivity_or_model_rows={n_sens}/{n}")
    elif frac >= min_study_fraction and len(valid_idx) >= min_valid_rows:
        cls_name = "genuine_primary_study_table"
        reasons.append(f"verifiable_study_ids={n_study}/{n} ({frac:.1%})")
    elif n_sub >= max(2, int(0.35 * n)):
        cls_name = "subgroup_summary"
        reasons.append(f"subgroup_rows={n_sub}/{n}")
    else:
        cls_name = "outcome_or_risk_factor_summary"
        reasons.append(f"insufficient_study_ids={n_study}/{n} ({frac:.1%} < {min_study_fraction:.0%})")

    return TableClassification(
        table_class=cls_name,
        is_genuine_primary_study_table=(cls_name == "genuine_primary_study_table"),
        n_rows=n,
        n_study_id_rows=n_study,
        n_auth_year_rows=n_ay,
        n_trial_id_rows=n_tr,
        n_cohort_rows=n_co,
        n_sensitivity_rows=n_sens,
        n_subgroup_rows=n_sub,
        n_numeric_or_aligned_rows=n_num,
        study_id_fraction=round(frac, 4),
        reasons=tuple(reasons),
        valid_row_indices=tuple(valid_idx),
        excluded_row_indices=tuple(excl_idx),
    )


def filter_genuine_study_rows(studies: list[Any], *, caption: str = "", min_study_fraction: float = 0.60, min_valid_rows: int = 3) -> tuple[list[Any], TableClassification]:
    """Filter a list of StudyDatum-like objects or dicts, returning kept rows and classification receipt."""
    labels = [s.get("label", "") if isinstance(s, dict) else getattr(s, "label", "") for s in studies]
    dois = [s.get("doi") if isinstance(s, dict) else getattr(s, "doi", None) for s in studies]
    pmids = [s.get("pmid") if isinstance(s, dict) else getattr(s, "pmid", None) for s in studies]
    tc = classify_table_rows(labels, caption=caption, dois=dois, pmids=pmids, min_study_fraction=min_study_fraction, min_valid_rows=min_valid_rows)
    if not tc.is_genuine_primary_study_table:
        return [], tc
    kept = [studies[i] for i in tc.valid_row_indices]
    return kept, tc
