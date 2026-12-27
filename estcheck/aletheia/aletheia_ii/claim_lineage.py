# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Claim-Level Evidence Lineage & 12-Level Dependence Classifier (ALETHEIA II, v0.12.0).

Explicitly distinguishes bibliographic proximity from substantive, quantitative,
and conclusion-changing dependence — zero paid LLM calls, deterministic and reproducible.

Also defines:
  - 14 typed evidence-lineage entities
  - 13 typed evidence-lineage relations
  - Backward-compatible EDX v0.3.0 extension bridge (`x_claim_lineage`)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal

ENTITY_TYPES: tuple[str, ...] = (
    "publication",
    "claim",
    "quantitative_estimate",
    "dataset",
    "clinical_trial",
    "cohort",
    "systematic_review",
    "meta_analysis",
    "clinical_guideline",
    "retraction_notice",
    "expression_of_concern",
    "correction_notice",
    "method_or_pipeline",
    "study_table_row",
)

RELATION_TYPES: tuple[str, ...] = (
    "cites_bibliographically",
    "acknowledges_historically",
    "mentions_as_background",
    "reuses_method",
    "reuses_dataset",
    "shares_cohort",
    "incorporates_quantitatively",
    "depends_on_claim",
    "changes_conclusion_if_removed",
    "changes_recommendation_if_removed",
    "rejects_or_criticizes",
    "cites_with_retraction_awareness",
    "has_unresolved_dependence",
)

DependenceLevel = Literal[
    "bibliographic_proximity",
    "historical_acknowledgement",
    "background_citation",
    "methodological_dependence",
    "dataset_reuse",
    "quantitative_evidence_incorporation",
    "substantive_claim_dependence",
    "conclusion_changing_dependence",
    "recommendation_changing_dependence",
    "explicit_rejection_or_criticism",
    "retraction_aware_citation",
    "unresolved_dependence",
]

# Ordered substantive intensity rank for aggregation (negative/null codes explicitly kept separate)
DEPENDENCE_LEVELS: tuple[DependenceLevel, ...] = (
    "bibliographic_proximity",
    "historical_acknowledgement",
    "background_citation",
    "methodological_dependence",
    "dataset_reuse",
    "quantitative_evidence_incorporation",
    "substantive_claim_dependence",
    "conclusion_changing_dependence",
    "recommendation_changing_dependence",
    "explicit_rejection_or_criticism",
    "retraction_aware_citation",
    "unresolved_dependence",
)

DEPENDENCE_RANK: dict[str, int] = {
    "unresolved_dependence": 0,
    "explicit_rejection_or_criticism": -1,
    "retraction_aware_citation": -2,
    "bibliographic_proximity": 1,
    "historical_acknowledgement": 2,
    "background_citation": 3,
    "methodological_dependence": 4,
    "dataset_reuse": 5,
    "substantive_claim_dependence": 6,
    "quantitative_evidence_incorporation": 7,
    "conclusion_changing_dependence": 8,
    "recommendation_changing_dependence": 9,
}

_RE_RETRACTION_AWARE = re.compile(
    r"\b(retracted|retraction|withdrawn|expression of concern|erratum|corrigendum|"
    r"data fabrication|surgisphere|fraud|notice of retraction|subsequently retracted|"
    r"no longer valid|discredited)\b",
    re.I,
)
_RE_CRITICAL = re.compile(
    r"\b(failed to replicate|could not replicate|contradicts|refutes|invalidated|"
    r"flawed|erroneous|biased|unreliable|spurious|confounded|disputes|inconsistent with|"
    r"critique|serious limitations|high risk of bias|excluded due to)\b",
    re.I,
)
_RE_QUANT_TABLE = re.compile(
    r"(?:\b(?:aOR|OR|RR|HR|aHR|MD|SMD|WMD|RD|IRR)\s*[=:]?\s*\d+\.\d+|\b95%?\s*CI\b|\bevents?\s*/\s*total\b)",
    re.I,
)
_RE_RECOMMENDATION = re.compile(
    r"\b(guideline|clinical recommendation|we recommend|standard of care|first-line|"
    r"should be prescribed|should not be used|policy recommendation|practice-changing)\b",
    re.I,
)
_RE_DATASET_REUSE = re.compile(
    r"\b(dataset from|data were obtained from|same cohort|uk biobank|nhanes|mimic|"
    r"secondary analysis of|reanalys(?:ed|is)|participant population|overlapping sample|"
    r"nct\d{8})\b",
    re.I,
)
_RE_METHOD_USE = re.compile(
    r"\b(as described by|following the method|protocol of|using the (?:method|algorithm|pipeline|scale|score) of|"
    r"adapted from|validated by|implemented using)\b",
    re.I,
)
_RE_SUBSTANTIVE_CLAIM = re.compile(
    r"\b(demonstrated that|showed that|found that|reported that|concluded that|"
    r"supports the hypothesis|consistent with our finding|reduced mortality|increased risk|"
    r"significant(?:ly)? (?:reduced|increased|associated|improved))\b",
    re.I,
)
_RE_HISTORICAL = re.compile(
    r"\b(seminal|pioneering|first described|historically|early study|classic(?:al)? paper|"
    r"previously proposed in \d{4}|originated)\b",
    re.I,
)


@dataclass(frozen=True)
class LineageClassification:
    """Result of deterministic 12-level claim-level dependence classification."""

    level: DependenceLevel
    rank: int
    is_substantive: bool
    is_quantitative: bool
    is_retraction_aware: bool
    is_critical: bool
    matched_cues: tuple[str, ...] = field(default_factory=tuple)
    confidence: float = 0.0
    rationale: str = ""


def classify_claim_dependence(
    excerpt: str,
    *,
    section: str = "",
    in_table: bool = False,
    in_pooled_model: bool = False,
    counterfactual_conclusion_changed: bool = False,
    has_guideline_recommendation: bool = False,
    has_citation_edge: bool = True,
) -> LineageClassification:
    """Deterministically classify a citation/evidence link into the 12-level taxonomy.

    Prioritizes structural evidence (counterfactual removal, pooled model, `<table-wrap>`)
    and explicit awareness/rejection signals over surface wording. Absence of retraction
    mention is NEVER treated as affirmative substantive endorsement.
    """
    text = (excerpt or "").strip()
    sec = (section or "").strip().lower()
    cues: list[str] = []

    if not text and not in_table and not in_pooled_model:
        if has_citation_edge:
            return LineageClassification(
                level="bibliographic_proximity",
                rank=DEPENDENCE_RANK["bibliographic_proximity"],
                is_substantive=False,
                is_quantitative=False,
                is_retraction_aware=False,
                is_critical=False,
                matched_cues=("citation_edge_only",),
                confidence=0.60,
                rationale="Citation edge exists without extracted prose or tabular context.",
            )
        return LineageClassification(
            level="unresolved_dependence",
            rank=DEPENDENCE_RANK["unresolved_dependence"],
            is_substantive=False,
            is_quantitative=False,
            is_retraction_aware=False,
            is_critical=False,
            matched_cues=("no_context",),
            confidence=0.30,
            rationale="Insufficient provenance context to assign a dependence relation.",
        )

    _neg_ret_re = re.compile(
        r"\b("
        r"no\s+(?:retraction|expression\s+of\s+concern|erratum|withdrawal)s?|"
        r"not\s+(?:been\s+)?(?:retracted|withdrawn)|"
        r"has\s+not\s+been\s+(?:retracted|withdrawn)|"
        r"never\s+(?:been\s+)?(?:retracted|withdrawn)|"
        r"un-?retracted|"
        r"no\s+evidence\s+of\s+(?:retraction|withdrawal|concern)|"
        r"neither\s+retracted\s+nor\s+withdrawn|"
        r"without\s+(?:any\s+)?(?:retraction|erratum|withdrawal)"
        r")\b",
        re.I,
    )
    _clauses = [seg.strip() for seg in re.split(r"(?<=[.!?;])\s+", text) if seg.strip()]
    is_aware = any(
        bool(_RE_RETRACTION_AWARE.search(seg)) and not bool(_neg_ret_re.search(seg))
        for seg in (_clauses or [text])
    )
    is_crit = bool(_RE_CRITICAL.search(text))

    # Highest structural priority: verified recommendation / conclusion change on removal
    if counterfactual_conclusion_changed and (has_guideline_recommendation or _RE_RECOMMENDATION.search(text)):
        cues.append("counterfactual_flip+recommendation")
        return LineageClassification(
            level="recommendation_changing_dependence",
            rank=DEPENDENCE_RANK["recommendation_changing_dependence"],
            is_substantive=True,
            is_quantitative=in_pooled_model or in_table,
            is_retraction_aware=is_aware,
            is_critical=is_crit,
            matched_cues=tuple(cues),
            confidence=0.92,
            rationale="Removing this study flips a pooled conclusion linked to recommendation text.",
        )

    if counterfactual_conclusion_changed:
        cues.append("counterfactual_conclusion_flip")
        return LineageClassification(
            level="conclusion_changing_dependence",
            rank=DEPENDENCE_RANK["conclusion_changing_dependence"],
            is_substantive=True,
            is_quantitative=True,
            is_retraction_aware=is_aware,
            is_critical=is_crit,
            matched_cues=tuple(cues),
            confidence=0.95,
            rationale="Verified counterfactual removal changes significance, direction, or material effect estimate.",
        )

    # Explicit quantitative incorporation inside pooled model or study characteristics table
    if in_pooled_model or (in_table and (_RE_QUANT_TABLE.search(text) or re.search(r"\d+\s*/\s*\d+|\d+\.\d+\s*\(\d+\.\d+", text))):
        cues.append("in_pooled_model" if in_pooled_model else "table_wrap_numeric_row")
        if is_aware:
            cues.append("retraction_aware_note")
        return LineageClassification(
            level="quantitative_evidence_incorporation",
            rank=DEPENDENCE_RANK["quantitative_evidence_incorporation"],
            is_substantive=True,
            is_quantitative=True,
            is_retraction_aware=is_aware,
            is_critical=is_crit,
            matched_cues=tuple(cues),
            confidence=0.90 if in_pooled_model else 0.85,
            rationale="Study supplies numeric row data inside a structured table or pooled meta-analysis.",
        )

    # Explicit retraction awareness (checked before generic background/substantive prose)
    if is_aware:
        cues.append("retraction_notice_lexicon")
        return LineageClassification(
            level="retraction_aware_citation",
            rank=DEPENDENCE_RANK["retraction_aware_citation"],
            is_substantive=False,
            is_quantitative=False,
            is_retraction_aware=True,
            is_critical=is_crit,
            matched_cues=tuple(cues),
            confidence=0.88,
            rationale="Citing text explicitly references retraction, withdrawal, EoC, or integrity concern.",
        )

    # Explicit rejection or methodological criticism
    if is_crit:
        cues.append("critical_dispute_lexicon")
        return LineageClassification(
            level="explicit_rejection_or_criticism",
            rank=DEPENDENCE_RANK["explicit_rejection_or_criticism"],
            is_substantive=False,
            is_quantitative=False,
            is_retraction_aware=False,
            is_critical=True,
            matched_cues=tuple(cues),
            confidence=0.80,
            rationale="Citing text disputes, refutes, or flags limitations in the referenced study.",
        )

    # Dataset/cohort reuse
    if _RE_DATASET_REUSE.search(text):
        cues.append("dataset_or_cohort_reuse")
        return LineageClassification(
            level="dataset_reuse",
            rank=DEPENDENCE_RANK["dataset_reuse"],
            is_substantive=True,
            is_quantitative=False,
            is_retraction_aware=False,
            is_critical=False,
            matched_cues=tuple(cues),
            confidence=0.82,
            rationale="Excerpt indicates shared cohort, trial registry ID, or secondary dataset reuse.",
        )

    # Methodological dependence
    if _RE_METHOD_USE.search(text) or ("method" in sec and len(text) > 25):
        cues.append("methodological_cue")
        return LineageClassification(
            level="methodological_dependence",
            rank=DEPENDENCE_RANK["methodological_dependence"],
            is_substantive=True,
            is_quantitative=False,
            is_retraction_aware=False,
            is_critical=False,
            matched_cues=tuple(cues),
            confidence=0.76,
            rationale="Excerpt indicates adoption or adaptation of a method, protocol, or instrument.",
        )

    # Substantive prose claim reliance
    if _RE_SUBSTANTIVE_CLAIM.search(text) or _RE_QUANT_TABLE.search(text):
        cues.append("substantive_claim_cue")
        return LineageClassification(
            level="substantive_claim_dependence",
            rank=DEPENDENCE_RANK["substantive_claim_dependence"],
            is_substantive=True,
            is_quantitative=bool(_RE_QUANT_TABLE.search(text)),
            is_retraction_aware=False,
            is_critical=False,
            matched_cues=tuple(cues),
            confidence=0.72,
            rationale="Excerpt invokes empirical findings or quantitative claims from the cited study.",
        )

    # Historical acknowledgement
    if _RE_HISTORICAL.search(text):
        cues.append("historical_lexicon")
        return LineageClassification(
            level="historical_acknowledgement",
            rank=DEPENDENCE_RANK["historical_acknowledgement"],
            is_substantive=False,
            is_quantitative=False,
            is_retraction_aware=False,
            is_critical=False,
            matched_cues=tuple(cues),
            confidence=0.70,
            rationale="Excerpt cites work primarily as historical context or precedent.",
        )

    # Background citation (default when prose exists without substantive reliance cues)
    if len(text) >= 15:
        cues.append("prose_no_reliance_cue")
        return LineageClassification(
            level="background_citation",
            rank=DEPENDENCE_RANK["background_citation"],
            is_substantive=False,
            is_quantitative=False,
            is_retraction_aware=False,
            is_critical=False,
            matched_cues=tuple(cues),
            confidence=0.68,
            rationale="Passing background mention; absence of retraction note is NOT treated as endorsement.",
        )

    return LineageClassification(
        level="bibliographic_proximity",
        rank=DEPENDENCE_RANK["bibliographic_proximity"],
        is_substantive=False,
        is_quantitative=False,
        is_retraction_aware=False,
        is_critical=False,
        matched_cues=("short_fragment",),
        confidence=0.55,
        rationale="Fragment too short to confirm claim-level reliance.",
    )


def attach_edx_v03_claim_lineage_extension(
    edx_doc: dict[str, Any],
    *,
    classifications: list[dict[str, Any]],
    counterfactual_summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Attach backward-compatible `x_claim_lineage` extension to an EDX v0.3.0 document.

    Preserves all normative EDX v0.3.0 fields unchanged; unknown-field-tolerant
    v0.3.0 validators accept `x_*` extension objects without breaking conformance.
    """
    out = dict(edx_doc)
    ext = dict(out.get("extensions") or {})
    ext["x_claim_lineage"] = {
        "schema_version": "estcheck.claim_lineage.v1",
        "taxonomy_size": len(DEPENDENCE_LEVELS),
        "entity_types": list(ENTITY_TYPES),
        "relation_types": list(RELATION_TYPES),
        "links": classifications,
        "counterfactual_summary": counterfactual_summary or {},
    }
    out["extensions"] = ext
    return out
