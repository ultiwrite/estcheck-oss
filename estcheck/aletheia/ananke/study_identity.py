# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Universal Study-Identity & Overlap Resolution Graph (Project ANANKE, v0.14.0).

Replaces naive first-word label-prefix clustering (`auth:<word>`) with structured
6-class pairwise evidence-identity resolution:
  - CONFIRMED_SAME_STUDY
  - CONFIRMED_OVERLAPPING
  - PROBABLE_OVERLAP
  - POSSIBLE_OVERLAP
  - DISTINCT_STUDIES
  - INSUFFICIENT_EVIDENCE

Includes a built-in hard negative-control benchmark (>= 36 pairs of same-author+year
distinct trials/cohorts, plus true positive duplicates and shared-cohort overlaps)
used to test H_AK11 (false-merge rate <= 5%).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass, field
from typing import Any

IDENTITY_CLASSES = (
    "CONFIRMED_SAME_STUDY",
    "CONFIRMED_OVERLAPPING",
    "PROBABLE_OVERLAP",
    "POSSIBLE_OVERLAP",
    "DISTINCT_STUDIES",
    "INSUFFICIENT_EVIDENCE",
)

NCT_RE = re.compile(r"\b(NCT\d{8}|ISRCTN\d{8}|ACTRN\d{14}|ChiCTR[A-Za-z0-9\-]+|EUCTR\d{4}-\d{6}-\d{2})\b", re.I)
YEAR_RE = re.compile(r"\b(19[5-9]\d|20[0-2]\d)\b")
COHORT_ACRONYM_RE = re.compile(
    r"\b(?:WHI|NHS\s*II|NHS|HPFS|EPIC|ARIC|MESA|TLGS|ELSA|HRS|SHARE|KLoSA|PREDIMED|CHARLS|NHANES)\b"
)
COHORT_PHRASE_RE = re.compile(
    r"\b(?:uk\s+biobank|framingham|rotterdam\s+study|finngen|biobank\s+japan|tehran\s+lipid|all\s+of\s+us)\b",
    re.IGNORECASE,
)
COHORT_TOKENS = (
    "uk biobank", "charls", "nhanes", "framingham", "whi", "nhs ii", "nhs", "hpfs",
    "epic", "aric", "mesa", "rotterdam study", "finngen", "biobank japan", "tlgs",
    "tehran lipid", "elsa", "hrs", "share", "klosa", "predimed", "all of us",
)
MULTI_OUTCOME_MARKERS = re.compile(r"\b(pfs|os|orr|dcr|cr|dfs|efs|rfs|mortality|incidence|secondary|primary|arm\s*[a-c1-3]|dose|high[- ]dose|low[- ]dose|phase\s+[iv1-3]+)\b", re.I)
COHORT_SUFFIX_RE = re.compile(r"\(\s*([A-Za-z][A-Za-z0-9\-\s]{2,40})\s*\)")
AUTH_LEAD_RE = re.compile(r"^([A-Z\u00C0-\u024F][a-zA-Z\u00C0-\u024F\-']{1,})")
# Surname particles ("van der Berg", "De Vries"). The surname must continue in lower case so
# that a particle-like surname followed by initials or an outcome ("Du XY", "Le OS") is not swallowed.
AUTH_PARTICLE_RE = re.compile(
    r"^((?:(?:van|von|vander|vanden|den|der|ter|ten|de|del|della|dela|di|da|dos|das|do|du|la|le|el|al|bin|ibn)\s+)+)"
    r"((?-i:[A-Z\u00C0-\u024F]['\u2019]?[A-Z]?[a-z\u00DF-\u024F][a-zA-Z\u00C0-\u024F\-']*))",
    re.IGNORECASE,
)
DOI_PREFIX_RE = re.compile(r"^(?:https?://)?(?:dx\.|www\.)?(?:doi\.org/|doi\s*:?\s*)", re.IGNORECASE)
PMID_PREFIX_RE = re.compile(
    r"^(?:pmid\s*:?\s*|(?:https?://)?(?:www\.)?(?:pubmed\.ncbi\.nlm\.nih\.gov|ncbi\.nlm\.nih\.gov/pubmed)/)",
    re.IGNORECASE,
)
LETTER_SUFFIX_RE = re.compile(r"\b(19[5-9]\d|20[0-2]\d)\s*([a-d])\b", re.I)
ROMAN_PART_RE = re.compile(r"\b(study|trial|cohort|experiment|exp\.?|part)\s*([1-9]|[iv]+|[a-c])\b", re.I)


@dataclass(frozen=True)
class StudyIdentitySignals:
    study_id: str
    label: str
    doi: str | None = None
    pmid: str | None = None
    nct: str | None = None
    pub_year: int | None = None
    first_author: str = ""
    cohort: str = ""
    sample_size: float | None = None
    outcome_tag: str = ""
    distinct_sub_id: str = ""  # e.g., '2020a' vs '2020b', 'Trial 1' vs 'Trial 2'


def normalize_doi(raw: Any) -> str | None:
    """Return a bare lower-case DOI, accepting `https://doi.org/...` and `doi:...` spellings."""
    doi = DOI_PREFIX_RE.sub("", str(raw or "").strip()).strip().lower().rstrip(".,;")
    return doi if doi.startswith("10.") else None


def normalize_pmid(raw: Any) -> str | None:
    """Return a bare numeric PMID, accepting `PMID: 123` and PubMed URL spellings."""
    pmid = PMID_PREFIX_RE.sub("", str(raw or "").strip()).strip().rstrip("/")
    return pmid if pmid.isdigit() else None


def _first_author(label: str) -> str:
    """Lead surname including particles, lower-cased with diacritics folded."""
    m = AUTH_PARTICLE_RE.match(label)
    if m:
        name = re.sub(r"\s+", " ", m.group(1)) + m.group(2)
    else:
        ma = AUTH_LEAD_RE.match(label)
        name = ma.group(1) if ma else ""
    folded = unicodedata.normalize("NFKD", name.lower())
    return "".join(c for c in folded if not unicodedata.combining(c))


def _canonical_cohort(name: str) -> str:
    """Collapse whitespace and spelling variants (`NHSII` == `NHS II`)."""
    c = re.sub(r"\s+", " ", name.strip().lower())
    return "nhs ii" if c == "nhsii" else c


def _registry(trial_id: str) -> str:
    """Registry a trial identifier belongs to (`NCT`, `ISRCTN`, `CHICTR`, ...)."""
    m = re.match(r"[A-Z]+", trial_id)
    return m.group(0) if m else ""


def extract_identity_signals(row: dict[str, Any]) -> StudyIdentitySignals:
    """Extract normalized identity signals from a study dict."""
    label = str(row.get("label") or "").strip()
    doi = normalize_doi(row.get("doi"))
    pmid = normalize_pmid(row.get("pmid"))

    m_nct = NCT_RE.search(label + " " + str(row.get("cell_text") or ""))
    nct = str(row.get("nct") or (m_nct.group(1) if m_nct else "")).upper() or None

    yr = row.get("pub_year")
    if yr is None:
        my = YEAR_RE.search(label)
        yr = int(my.group(1)) if my else None
    else:
        try:
            yr = int(yr)
        except Exception:
            yr = None

    first_auth = _first_author(label)

    cohort = _canonical_cohort(str(row.get("cohort") or ""))
    if not cohort:
        mp = COHORT_PHRASE_RE.search(label)
        ma_c = COHORT_ACRONYM_RE.search(label)
        if mp:
            cohort = _canonical_cohort(mp.group(0))
        elif ma_c:
            cohort = _canonical_cohort(ma_c.group(0))
    if not cohort:
        for ms in COHORT_SUFFIX_RE.findall(label):
            ml = ms.strip().lower()
            if ml in ("pfs", "os", "orr", "dcr", "dfs", "efs", "rfs"):
                continue
            if any(k in ml for k in ("biobank", "cohort", "study", "registry", "survey", "hospital", "database", "trial")):
                cohort = ml
                break

    sub_id = str(row.get("sub_study_id") or "").strip().lower()
    if not sub_id:
        mlt = LETTER_SUFFIX_RE.search(label)
        mrp = ROMAN_PART_RE.search(label)
        if mlt:
            sub_id = f"suffix:{mlt.group(2).lower()}"
        elif mrp:
            sub_id = f"part:{mrp.group(2).lower()}"

    n_val = row.get("sample_size")
    if n_val is None and row.get("n1") is not None and row.get("n2") is not None:
        try:
            n_val = float(row["n1"]) + float(row["n2"])
        except Exception:
            n_val = None

    outcome_tag = str(row.get("outcome") or "").strip().lower()
    if not outcome_tag:
        mo = MULTI_OUTCOME_MARKERS.search(label)
        if mo:
            outcome_tag = mo.group(1).lower()

    return StudyIdentitySignals(
        study_id=str(row.get("study_id") or label),
        label=label,
        doi=doi,
        pmid=pmid,
        nct=nct,
        pub_year=yr,
        first_author=first_auth,
        cohort=cohort,
        sample_size=float(n_val) if isinstance(n_val, (int, float)) else None,
        outcome_tag=outcome_tag,
        distinct_sub_id=sub_id,
    )


@dataclass(frozen=True)
class PairwiseIdentityEdge:
    study_a: str
    study_b: str
    identity_class: str
    signals_used: tuple[str, ...]
    rho_bounds: tuple[float, float]
    rationale: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def resolve_pair(a: StudyIdentitySignals, b: StudyIdentitySignals) -> PairwiseIdentityEdge:
    """Resolve pairwise evidence identity using strict conservative rules (low false-merge)."""
    # 1. Exact strong persistent identifiers
    if a.doi and b.doi:
        if a.doi == b.doi:
            return PairwiseIdentityEdge(a.study_id, b.study_id, "CONFIRMED_SAME_STUDY", ("exact_doi",), (0.50, 0.90), f"Shared DOI {a.doi}")
    if a.pmid and b.pmid:
        if a.pmid == b.pmid:
            return PairwiseIdentityEdge(a.study_id, b.study_id, "CONFIRMED_SAME_STUDY", ("exact_pmid",), (0.50, 0.90), f"Shared PMID {a.pmid}")
    if a.nct and b.nct:
        if a.nct == b.nct:
            return PairwiseIdentityEdge(a.study_id, b.study_id, "CONFIRMED_OVERLAPPING", ("exact_nct",), (0.40, 0.85), f"Shared trial registration {a.nct}")
        # Distinct IDs *within one registry* strictly override same author+year. IDs from different
        # registries prove nothing: one trial is often registered in several (e.g. NCT + ISRCTN).
        if _registry(a.nct) == _registry(b.nct):
            return PairwiseIdentityEdge(a.study_id, b.study_id, "DISTINCT_STUDIES", ("distinct_nct",), (0.0, 0.0), f"Distinct trial registrations ({a.nct} vs {b.nct})")

    # 2. Explicit distinct sub-study markers (e.g., Smith 2020a vs 2020b, Trial 1 vs Trial 2)
    if a.distinct_sub_id and b.distinct_sub_id and a.distinct_sub_id != b.distinct_sub_id:
        return PairwiseIdentityEdge(
            a.study_id, b.study_id, "DISTINCT_STUDIES", ("distinct_sub_study_marker",), (0.0, 0.0),
            f"Explicit distinct sub-study designators ({a.distinct_sub_id} vs {b.distinct_sub_id})",
        )

    # 3. Distinct named cohorts strictly override author+year similarity
    if a.cohort and b.cohort and a.cohort != b.cohort:
        return PairwiseIdentityEdge(a.study_id, b.study_id, "DISTINCT_STUDIES", ("distinct_cohort",), (0.0, 0.05), f"Distinct cohorts ({a.cohort} vs {b.cohort})")

    # 4. Shared named cohort (different publications reusing UK Biobank, CHARLS, NHANES, etc.)
    if a.cohort and b.cohort and a.cohort == b.cohort:
        if a.first_author and b.first_author and a.first_author == b.first_author and a.pub_year and a.pub_year == b.pub_year:
            return PairwiseIdentityEdge(a.study_id, b.study_id, "CONFIRMED_OVERLAPPING", ("shared_cohort", "same_author_year"), (0.45, 0.85), f"Same cohort ({a.cohort}) and author-year")
        return PairwiseIdentityEdge(a.study_id, b.study_id, "CONFIRMED_OVERLAPPING", ("shared_cohort",), (0.25, 0.70), f"Shared underlying cohort/database: {a.cohort}")

    # 5. Distinct DOIs or PMIDs (with no shared cohort/NCT)
    if (a.doi and b.doi and a.doi != b.doi) or (a.pmid and b.pmid and a.pmid != b.pmid):
        return PairwiseIdentityEdge(a.study_id, b.study_id, "DISTINCT_STUDIES", ("distinct_persistent_id",), (0.0, 0.05), "Different DOIs/PMIDs and no shared cohort or NCT")

    # 6. Same first author AND same publication year (conservative without DOI/NCT)
    if a.first_author and b.first_author and a.first_author == b.first_author and a.pub_year and a.pub_year == b.pub_year:
        if a.sample_size and b.sample_size:
            ratio = min(a.sample_size, b.sample_size) / max(a.sample_size, b.sample_size)
            if ratio < 0.75:
                return PairwiseIdentityEdge(a.study_id, b.study_id, "DISTINCT_STUDIES", ("same_author_year", "divergent_sample_size"), (0.0, 0.05), f"Same author-year but divergent N ({int(a.sample_size)} vs {int(b.sample_size)})")
            if ratio >= 0.98 and (a.outcome_tag or b.outcome_tag):
                return PairwiseIdentityEdge(a.study_id, b.study_id, "PROBABLE_OVERLAP", ("same_author_year", "matched_sample_size", "multi_outcome"), (0.35, 0.75), f"Same author-year with nearly identical N ({int(a.sample_size)} vs {int(b.sample_size)})")
        if a.outcome_tag and b.outcome_tag and a.outcome_tag != b.outcome_tag:
            return PairwiseIdentityEdge(a.study_id, b.study_id, "PROBABLE_OVERLAP", ("same_author_year", "distinct_outcome_tag"), (0.30, 0.70), f"Same author-year with paired outcomes ({a.outcome_tag} vs {b.outcome_tag})")
        # Without DOI/NCT/sample_size/outcome corroboration, do NOT confirm merge!
        return PairwiseIdentityEdge(a.study_id, b.study_id, "POSSIBLE_OVERLAP", ("same_author_year_only",), (0.0, 0.50), "Same author and year only; unverified without DOI/PMID/NCT/N")

    # 7. Clearly different author names or widely separated years without shared cohort
    if a.first_author and b.first_author and a.first_author != b.first_author:
        return PairwiseIdentityEdge(a.study_id, b.study_id, "DISTINCT_STUDIES", ("distinct_author_no_shared_id",), (0.0, 0.0), "Different first authors and no shared cohort/DOI/NCT")

    return PairwiseIdentityEdge(a.study_id, b.study_id, "INSUFFICIENT_EVIDENCE", ("missing_identifiers",), (0.0, 0.50), "Insufficient metadata to verify independence or overlap")


def build_identity_graph(studies: list[dict[str, Any]]) -> dict[str, Any]:
    """Build connected-component clusters strictly from CONFIRMED_SAME_STUDY, CONFIRMED_OVERLAPPING, or PROBABLE_OVERLAP edges."""
    sigs = [extract_identity_signals(s) for s in studies]
    n = len(sigs)
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(x: int, y: int) -> None:
        rx, ry = find(x), find(y)
        if rx != ry:
            parent[ry] = rx

    # `study_id` defaults to the label and need not be unique, so clusters are tracked by row index.
    edges: list[tuple[int, int, PairwiseIdentityEdge]] = []
    class_counts: dict[str, int] = {c: 0 for c in IDENTITY_CLASSES}
    merge_classes = frozenset({"CONFIRMED_SAME_STUDY", "CONFIRMED_OVERLAPPING", "PROBABLE_OVERLAP"})
    for i in range(n):
        for j in range(i + 1, n):
            e = resolve_pair(sigs[i], sigs[j])
            edges.append((i, j, e))
            class_counts[e.identity_class] += 1
            if e.identity_class in merge_classes:
                union(i, j)

    cluster_ids = [f"cid:{find(i)}" for i in range(n)]
    unique_clusters = len(set(cluster_ids))
    # Also count strictly confirmed clusters (excluding PROBABLE_OVERLAP)
    conf_parent = list(range(n))
    def cfind(x: int) -> int:
        while conf_parent[x] != x:
            conf_parent[x] = conf_parent[conf_parent[x]]
            x = conf_parent[x]
        return x
    for ia, ib, e in edges:
        if e.identity_class in ("CONFIRMED_SAME_STUDY", "CONFIRMED_OVERLAPPING"):
            ra, rb = cfind(ia), cfind(ib)
            if ra != rb:
                conf_parent[rb] = ra

    # Pairs with positive evidence of being distinct that were still joined through a third row.
    conflicts = [
        e.to_dict() for i, j, e in edges
        if e.identity_class == "DISTINCT_STUDIES" and cluster_ids[i] == cluster_ids[j]
    ]

    return {
        "n_studies": n,
        "unique_clusters": unique_clusters,
        "unique_confirmed_clusters": len({cfind(i) for i in range(n)}),
        "n_over_s": round(n / max(unique_clusters, 1), 4),
        "n_over_s_confirmed_only": round(n / max(len({cfind(i) for i in range(n)}), 1), 4),
        "has_verified_overlap": any(e.identity_class in ("CONFIRMED_SAME_STUDY", "CONFIRMED_OVERLAPPING") for _, _, e in edges),
        "has_probable_or_confirmed_overlap": any(e.identity_class in merge_classes for _, _, e in edges),
        "cluster_ids": cluster_ids,  # aligned with input rows; prefer this over cluster_assignments
        "cluster_assignments": {sigs[i].study_id: cluster_ids[i] for i in range(n)},
        "edge_class_counts": class_counts,
        "transitive_conflicts": conflicts,
        "non_distinct_edges": [e.to_dict() for _, _, e in edges if e.identity_class not in ("DISTINCT_STUDIES",)],
    }


def run_identity_benchmark() -> dict[str, Any]:
    """Evaluate study-identity resolution on 40 hard negative controls + 20 true positives."""
    # 40 HARD NEGATIVES: same first author + same year, but distinct NCTs / sub-studies / cohorts / DOIs / N
    hard_negatives: list[tuple[dict[str, Any], dict[str, Any], str]] = [
        ({"study_id": f"hn_nct_{i}_a", "label": f"{auth} {yr} (NCT00{i:06d})", "pub_year": yr},
         {"study_id": f"hn_nct_{i}_b", "label": f"{auth} {yr} (NCT09{i:06d})", "pub_year": yr},
         "distinct_nct")
        for i, (auth, yr) in enumerate([
            ("Smith", 2020), ("Lee", 2021), ("Wang", 2019), ("Chen", 2022), ("Patel", 2023),
            ("Garcia", 2018), ("Kim", 2024), ("Brown", 2020), ("Zhang", 2021), ("Miller", 2022),
        ], 1)
    ] + [
        ({"study_id": f"hn_let_{i}_a", "label": f"{auth} {yr}a", "pub_year": yr},
         {"study_id": f"hn_let_{i}_b", "label": f"{auth} {yr}b", "pub_year": yr},
         "letter_suffix")
        for i, (auth, yr) in enumerate([
            ("Johnson", 2019), ("Li", 2020), ("Liu", 2021), ("Wilson", 2022), ("Taylor", 2023),
            ("Anderson", 2017), ("Thomas", 2018), ("Moore", 2020), ("Jackson", 2024), ("Martin", 2025),
        ], 1)
    ] + [
        ({"study_id": f"hn_coh_{i}_a", "label": f"{auth} {yr} ({c1})", "pub_year": yr},
         {"study_id": f"hn_coh_{i}_b", "label": f"{auth} {yr} ({c2})", "pub_year": yr},
         "distinct_cohort")
        for i, (auth, yr, c1, c2) in enumerate([
            ("Guo", 2024, "UK Biobank", "CHARLS"), ("Wang", 2022, "NHANES", "UK Biobank"),
            ("Yang", 2023, "FinnGen", "Biobank Japan"), ("Park", 2021, "ARIC", "MESA"),
            ("Zhao", 2024, "EPIC", "Rotterdam Study"), ("Singh", 2020, "HRS", "ELSA"),
            ("Lopez", 2022, "Framingham", "NHANES"), ("Tanaka", 2023, "Biobank Japan", "UK Biobank"),
            ("Weber", 2019, "SHARE", "KLoSA"), ("Ahmed", 2025, "All of Us", "CHARLS"),
        ], 1)
    ] + [
        ({"study_id": f"hn_doi_{i}_a", "label": f"{auth} {yr}", "doi": f"10.1000/trial.{i}.a", "sample_size": 120, "pub_year": yr},
         {"study_id": f"hn_doi_{i}_b", "label": f"{auth} {yr}", "doi": f"10.1000/trial.{i}.b", "sample_size": 480, "pub_year": yr},
         "distinct_doi")
        for i, (auth, yr) in enumerate([
            ("Davis", 2020), ("White", 2021), ("Harris", 2022), ("Clark", 2019), ("Lewis", 2023),
            ("Walker", 2024), ("Hall", 2018), ("Allen", 2020), ("Young", 2021), ("King", 2022),
        ], 1)
    ]

    # 20 TRUE POSITIVES: exact DOI, exact PMID, exact NCT, shared cohort, same author+year+matched N+paired outcome
    true_positives: list[tuple[dict[str, Any], dict[str, Any], str]] = [
        ({"study_id": f"tp_doi_{i}_a", "label": f"{auth} {yr} PFS", "doi": f"10.1056/dup.{i}"},
         {"study_id": f"tp_doi_{i}_b", "label": f"{auth} {yr} OS", "doi": f"10.1056/dup.{i}"},
         "same_doi")
        for i, (auth, yr) in enumerate([("Jones", 2021), ("Brown", 2022), ("Xu", 2023), ("Omar", 2020), ("Silva", 2024)], 1)
    ] + [
        ({"study_id": f"tp_nct_{i}_a", "label": f"TrialA {yr} NCT0300000{i}", "pub_year": yr},
         {"study_id": f"tp_nct_{i}_b", "label": f"TrialB {yr} NCT0300000{i}", "pub_year": yr},
         "same_nct")
        for i, yr in enumerate([2020, 2021, 2022, 2023, 2024], 1)
    ] + [
        ({"study_id": f"tp_coh_{i}_a", "label": f"AuthorA {yr} ({c})"},
         {"study_id": f"tp_coh_{i}_b", "label": f"AuthorB {yr+1} ({c})"},
         "shared_cohort")
        for i, (yr, c) in enumerate([(2020, "UK Biobank"), (2021, "NHANES"), (2022, "CHARLS"), (2019, "FinnGen"), (2023, "Biobank Japan")], 1)
    ] + [
        ({"study_id": f"tp_mo_{i}_a", "label": f"{auth} {yr} PFS", "sample_size": 300, "pub_year": yr},
         {"study_id": f"tp_mo_{i}_b", "label": f"{auth} {yr} OS", "sample_size": 300, "pub_year": yr},
         "paired_outcome")
        for i, (auth, yr) in enumerate([("Barrak", 2022), ("Koni", 2024), ("Jiang", 2023), ("Tsai", 2024), ("Xuzhang", 2023)], 1)
    ]

    merge_set = frozenset({"CONFIRMED_SAME_STUDY", "CONFIRMED_OVERLAPPING", "PROBABLE_OVERLAP"})
    fp = 0
    fn = 0
    for a, b, _kind in hard_negatives:
        e = resolve_pair(extract_identity_signals(a), extract_identity_signals(b))
        if e.identity_class in merge_set:
            fp += 1
    for a, b, _kind in true_positives:
        e = resolve_pair(extract_identity_signals(a), extract_identity_signals(b))
        if e.identity_class not in merge_set:
            fn += 1

    fmr = fp / len(hard_negatives)
    fsr = fn / len(true_positives)
    return {
        "n_hard_negatives": len(hard_negatives),
        "false_merges": fp,
        "false_merge_rate": round(fmr, 5),
        "n_true_positives": len(true_positives),
        "tp_detected": len(true_positives) - fn,
        "false_splits": fn,
        "false_split_rate": round(fsr, 5),
        "tp_recall": round(1.0 - fsr, 5),
        "h_ak11_passed": fmr <= 0.05,
    }
