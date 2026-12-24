# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""State-tracked, reversible researcher and institutional entity resolution.

Explicitly maintains five identity states:
  CONFIRMED  — persistent identifier exact match (ORCID / ROR / verified registry ID)
  PROBABLE   — strong multi-signal agreement (name + affiliation + coauthors/field/era)
  POSSIBLE   — partial overlap; used only for candidate generation, never collapsed silently
  UNRESOLVED — ambiguous name collision or missing evidence; preserved explicitly
  REJECTED   — verified distinct entities despite surface similarity

All merges are logged in `entity_resolution_merges` with evidence features and can be
reverted cleanly via `revert_merge`.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from estcheck.aletheia import IDENTITY_STATES


def normalize_name(text: str | None) -> str:
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFKD", text)
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    cleaned = re.sub(r"[^a-z0-9\s]", " ", ascii_only.lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def normalize_orcid(orcid: str | None) -> str | None:
    if not orcid:
        return None
    m = re.search(r"(\d{4}-\d{4}-\d{4}-\d{3}[\dX])", orcid.upper())
    return m.group(1) if m else None


def normalize_ror(ror: str | None) -> str | None:
    if not ror:
        return None
    m = re.search(r"(0[0-9a-z]{6}\d{2})", ror.lower())
    return f"https://ror.org/{m.group(1)}" if m else None


def _name_tokens(norm_name: str) -> tuple[str, str, list[str]]:
    parts = [p for p in norm_name.split() if p]
    if not parts:
        return "", "", []
    if len(parts) == 1:
        return parts[0], "", parts
    return parts[-1], parts[0][0], parts


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    union = a | b
    return len(a & b) / len(union) if union else 0.0


@dataclass
class ResearcherRecord:
    record_id: str
    display_name: str
    orcid: str | None = None
    openalex_id: str | None = None
    affiliations: set[str] = field(default_factory=set)
    coauthors: set[str] = field(default_factory=set)
    fields: set[str] = field(default_factory=set)
    pub_years: set[int] = field(default_factory=set)


@dataclass
class InstitutionRecord:
    record_id: str
    display_name: str
    ror_id: str | None = None
    openalex_id: str | None = None
    country_code: str | None = None
    aliases: set[str] = field(default_factory=set)
    acronyms: set[str] = field(default_factory=set)
    parent_rors: set[str] = field(default_factory=set)


@dataclass
class ResolutionDecision:
    entity_type: str
    source_id: str
    target_id: str
    state: str
    confidence: float
    features: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "entity_type": self.entity_type,
            "source_id": self.source_id,
            "target_id": self.target_id,
            "state": self.state,
            "confidence": round(self.confidence, 4),
            "features": self.features,
        }


def resolve_researcher_pair(a: ResearcherRecord, b: ResearcherRecord) -> ResolutionDecision:
    """Evaluate whether two researcher records refer to the same individual."""
    orcid_a = normalize_orcid(a.orcid)
    orcid_b = normalize_orcid(b.orcid)
    features: dict[str, Any] = {
        "orcid_a": orcid_a,
        "orcid_b": orcid_b,
        "openalex_match": bool(a.openalex_id and b.openalex_id and a.openalex_id == b.openalex_id),
    }

    # Rule 1: Conflicting valid ORCIDs -> REJECTED immediately (protects against homonym merges)
    if orcid_a and orcid_b and orcid_a != orcid_b:
        features["reason"] = "conflicting_verified_orcids"
        return ResolutionDecision("researcher", a.record_id, b.record_id, "REJECTED", 0.01, features)

    # Rule 2: Matching valid ORCID -> CONFIRMED
    if orcid_a and orcid_b and orcid_a == orcid_b:
        features["reason"] = "exact_orcid_match"
        return ResolutionDecision("researcher", a.record_id, b.record_id, "CONFIRMED", 0.99, features)

    # Rule 3: Matching OpenAlex ID without conflicting ORCID -> CONFIRMED (high confidence)
    if a.openalex_id and b.openalex_id and a.openalex_id == b.openalex_id:
        features["reason"] = "exact_openalex_author_id"
        return ResolutionDecision("researcher", a.record_id, b.record_id, "CONFIRMED", 0.96, features)

    # Rule 4: Multi-signal structural comparison
    na = normalize_name(a.display_name)
    nb = normalize_name(b.display_name)
    last_a, init_a, toks_a = _name_tokens(na)
    last_b, init_b, toks_b = _name_tokens(nb)
    same_last = bool(last_a and last_a == last_b)
    same_first_init = bool(init_a and init_a == init_b)
    exact_name = bool(na and na == nb)
    given_conflict = (
        len(toks_a) >= 2
        and len(toks_b) >= 2
        and len(toks_a[0]) > 1
        and len(toks_b[0]) > 1
        and toks_a[0] != toks_b[0]
    )

    aff_overlap = _jaccard(
        {normalize_name(x) for x in a.affiliations if x},
        {normalize_name(x) for x in b.affiliations if x},
    )
    coauth_overlap = _jaccard(a.coauthors, b.coauthors)
    field_overlap = _jaccard(a.fields, b.fields)

    year_gap: int | None = None
    if a.pub_years and b.pub_years:
        if max(a.pub_years) < min(b.pub_years):
            year_gap = min(b.pub_years) - max(a.pub_years)
        elif max(b.pub_years) < min(a.pub_years):
            year_gap = min(a.pub_years) - max(b.pub_years)
        else:
            year_gap = 0

    features.update(
        {
            "exact_name": exact_name,
            "same_last": same_last,
            "same_first_init": same_first_init,
            "given_conflict": given_conflict,
            "aff_overlap": round(aff_overlap, 4),
            "coauth_overlap": round(coauth_overlap, 4),
            "field_overlap": round(field_overlap, 4),
            "year_gap": year_gap,
        }
    )

    if not same_last or given_conflict or (year_gap is not None and year_gap > 45):
        features["reason"] = "incompatible_name_or_chronology"
        return ResolutionDecision("researcher", a.record_id, b.record_id, "REJECTED", 0.05, features)

    score = 0.0
    if exact_name:
        score += 0.35
    elif same_last and same_first_init:
        score += 0.20
    score += 0.30 * min(1.0, coauth_overlap * 4.0)
    score += 0.25 * min(1.0, aff_overlap * 2.5)
    score += 0.12 * field_overlap
    if year_gap is not None and year_gap <= 5:
        score += 0.08
    elif year_gap is not None and year_gap > 20:
        score -= 0.15
    score = max(0.0, min(0.95, score))

    if score >= 0.78 and (coauth_overlap > 0 or aff_overlap > 0):
        state = "PROBABLE"
    elif score >= 0.50 and (coauth_overlap > 0 or aff_overlap > 0 or (exact_name and field_overlap > 0.5)):
        state = "POSSIBLE"
    elif exact_name and field_overlap == 0 and aff_overlap == 0 and coauth_overlap == 0:
        # Classic homonym risk — never silently collapse
        state = "UNRESOLVED"
    else:
        state = "REJECTED" if score < 0.30 else "UNRESOLVED"

    assert state in IDENTITY_STATES
    return ResolutionDecision("researcher", a.record_id, b.record_id, state, score, features)


def resolve_institution_pair(a: InstitutionRecord, b: InstitutionRecord) -> ResolutionDecision:
    """Evaluate institutional identity accounting for ROR, aliases, acronyms, and country."""
    ror_a = normalize_ror(a.ror_id)
    ror_b = normalize_ror(b.ror_id)
    features: dict[str, Any] = {
        "ror_a": ror_a,
        "ror_b": ror_b,
        "country_a": a.country_code,
        "country_b": b.country_code,
    }

    if ror_a and ror_b and ror_a == ror_b:
        features["reason"] = "exact_ror_match"
        return ResolutionDecision("institution", a.record_id, b.record_id, "CONFIRMED", 0.99, features)

    if ror_a and ror_b and ror_a != ror_b:
        if ror_a in b.parent_rors or ror_b in a.parent_rors:
            features["reason"] = "distinct_ror_parent_child_hierarchy"
            return ResolutionDecision("institution", a.record_id, b.record_id, "POSSIBLE", 0.55, features)
        features["reason"] = "conflicting_ror_ids"
        return ResolutionDecision("institution", a.record_id, b.record_id, "REJECTED", 0.02, features)

    names_a = {normalize_name(a.display_name)} | {normalize_name(x) for x in a.aliases}
    names_b = {normalize_name(b.display_name)} | {normalize_name(x) for x in b.aliases}
    names_a.discard("")
    names_b.discard("")
    name_exact = bool(names_a & names_b)
    acr_match = bool(
        {x.upper() for x in a.acronyms if len(x) >= 3}
        & {x.upper() for x in b.acronyms if len(x) >= 3}
    )
    same_country = bool(a.country_code and b.country_code and a.country_code.upper() == b.country_code.upper())
    country_conflict = bool(a.country_code and b.country_code and a.country_code.upper() != b.country_code.upper())

    tok_a = set(normalize_name(a.display_name).split()) - {"university", "of", "the", "institute", "for", "and", "in"}
    tok_b = set(normalize_name(b.display_name).split()) - {"university", "of", "the", "institute", "for", "and", "in"}
    tok_jac = _jaccard(tok_a, tok_b)

    features.update(
        {
            "name_exact_or_alias": name_exact,
            "acronym_match": acr_match,
            "same_country": same_country,
            "country_conflict": country_conflict,
            "distinctive_token_jaccard": round(tok_jac, 4),
        }
    )

    if country_conflict and not name_exact:
        return ResolutionDecision("institution", a.record_id, b.record_id, "REJECTED", 0.05, features)
    if name_exact and not country_conflict:
        return ResolutionDecision("institution", a.record_id, b.record_id, "PROBABLE", 0.90 if same_country else 0.80, features)
    if (acr_match and same_country and tok_jac >= 0.4) or (same_country and tok_jac >= 0.75):
        return ResolutionDecision("institution", a.record_id, b.record_id, "PROBABLE", 0.82, features)
    if tok_jac >= 0.45 and not country_conflict:
        return ResolutionDecision("institution", a.record_id, b.record_id, "POSSIBLE", 0.55, features)
    return ResolutionDecision("institution", a.record_id, b.record_id, "REJECTED" if tok_jac < 0.2 else "UNRESOLVED", tok_jac * 0.5, features)


def record_reversible_merge(
    store,
    decision: ResolutionDecision,
    *,
    allow_states: tuple[str, ...] = ("CONFIRMED", "PROBABLE"),
) -> str | None:
    """Record a reversible merge in DuckDB; refuses to merge uncertain states silently."""
    if decision.state not in allow_states:
        return None
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    raw_id = f"{decision.entity_type}:{decision.source_id}->{decision.target_id}:{decision.state}"
    merge_id = "mrg_" + hashlib.sha256(raw_id.encode("utf-8")).hexdigest()[:16]
    store.con.execute(
        """
        INSERT OR REPLACE INTO entity_resolution_merges
        (merge_id, entity_type, source_id, canonical_id, state, confidence,
         evidence_features_json, reversible, reverted_at, decided_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, TRUE, NULL, ?)
        """,
        [
            merge_id,
            decision.entity_type,
            decision.source_id,
            decision.target_id,
            decision.state,
            float(decision.confidence),
            json.dumps(decision.features, sort_keys=True),
            now,
        ],
    )
    return merge_id


def revert_merge(store, merge_id: str) -> bool:
    """Mark an entity merge reverted, restoring pre-merge entity separation."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    row = store.con.execute(
        "SELECT merge_id, reversible, reverted_at FROM entity_resolution_merges WHERE merge_id = ?",
        [merge_id],
    ).fetchone()
    if not row or not row[1] or row[2] is not None:
        return False
    store.con.execute(
        "UPDATE entity_resolution_merges SET reverted_at = ? WHERE merge_id = ?",
        [now, merge_id],
    )
    return True


def validate_entity_resolution(
    researcher_pairs: list[tuple[ResearcherRecord, ResearcherRecord, bool]],
    institution_pairs: list[tuple[InstitutionRecord, InstitutionRecord, bool]],
) -> dict[str, Any]:
    """Evaluate precision, recall, F1, false-merge rate, and abstention on labeled pairs.

    Positive merge decisions are strictly `CONFIRMED` or `PROBABLE`. `POSSIBLE` and
    `UNRESOLVED` are tracked as explicit abstentions (not silently merged).
    """

    def _eval(pairs, fn):
        tp = fp = tn = fn_cnt = abstained_pos = abstained_neg = 0
        state_hist: dict[str, int] = {s: 0 for s in IDENTITY_STATES}
        samples = []
        for left, right, is_same in pairs:
            dec = fn(left, right)
            state_hist[dec.state] += 1
            merged = dec.state in ("CONFIRMED", "PROBABLE")
            abstained = dec.state in ("POSSIBLE", "UNRESOLVED")
            if abstained:
                if is_same:
                    abstained_pos += 1
                else:
                    abstained_neg += 1
            elif merged:
                if is_same:
                    tp += 1
                else:
                    fp += 1
            else:
                if is_same:
                    fn_cnt += 1
                else:
                    tn += 1
            if len(samples) < 10:
                samples.append({**dec.to_dict(), "ground_truth_same": is_same})
        precision = tp / (tp + fp) if (tp + fp) else 1.0
        recall_strict = tp / (tp + fn_cnt + abstained_pos) if (tp + fn_cnt + abstained_pos) else 1.0
        recall_decided = tp / (tp + fn_cnt) if (tp + fn_cnt) else 1.0
        f1 = 2 * precision * recall_strict / (precision + recall_strict) if (precision + recall_strict) else 0.0
        false_merge_rate = fp / max(1, fp + tn + abstained_neg)
        return {
            "total_pairs": len(pairs),
            "tp": tp,
            "fp": fp,
            "tn": tn,
            "fn": fn_cnt,
            "abstained_positive": abstained_pos,
            "abstained_negative": abstained_neg,
            "precision": round(precision, 4),
            "recall_strict": round(recall_strict, 4),
            "recall_on_decided": round(recall_decided, 4),
            "f1_strict": round(f1, 4),
            "false_merge_rate": round(false_merge_rate, 4),
            "state_distribution": state_hist,
            "example_decisions": samples,
        }

    return {
        "format": "estcheck.aletheia.entity-resolution-validation.v1",
        "evaluated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "merge_policy": "Only CONFIRMED and PROBABLE states merge automatically; POSSIBLE and UNRESOLVED abstain cleanly.",
        "researcher_resolution": _eval(researcher_pairs, resolve_researcher_pair),
        "institution_resolution": _eval(institution_pairs, resolve_institution_pair),
    }
