# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""`estcheck review`: check a meta-analysis table for retracted and overlapping studies.

Reads the reviewer's own spreadsheet (CSV/TSV/JSON), looks up retraction notices, groups rows that
share a study, and pools the table before and after. Prints a Markdown report.

Rules this module keeps:
  - A row that cannot be read stops the run. Dropping it silently would change the pooled result.
  - A paper that could not be looked up is reported as not checked, never as clean.
  - The effect measure is never guessed from the numbers.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import re
import sys
import time
from pathlib import Path
from typing import Any, Callable

import numpy as np

from estcheck import __version__
from estcheck.aletheia import notices as nt
from estcheck.aletheia.aletheia_ii.meta_engine import StudyRecord, pool_meta_analysis
from estcheck.aletheia.ananke.empirical_dependence import fit_cr2_rve
from estcheck.aletheia.ananke.study_identity import build_identity_graph, normalize_doi, normalize_pmid

SCHEMA_VERSION = "estcheck.table_review.v1"
WORKING_RHO = 0.5
RHO_GRID = (0.0, 0.2, 0.4, 0.6, 0.8)

# measure -> (engine scale, name in the report, True when effects are ratios pooled on the log scale)
MEASURES: dict[str, tuple[str, str, bool]] = {
    "or": ("log_or", "odds ratio", True),
    "rr": ("log_rr", "risk ratio", True),
    "hr": ("log_hr", "hazard ratio", True),
    "rd": ("rd", "risk difference", False),
    "md": ("md", "mean difference", False),
    "smd": ("smd", "standardized mean difference", False),
    "generic": ("generic", "effect", False),
}

# Accepted headers after lower-casing and dropping everything but letters and digits.
# Includes the names used by R `metafor` (yi, vi, sei, ai, n1i, ...) and `meta` (event.e, mean.c, ...).
COLUMNS: dict[str, tuple[str, ...]] = {
    "label": ("label", "study", "studlab", "slab", "studyname", "trial", "name"),
    "author": ("author", "authors", "firstauthor"),
    "year": ("year", "pubyear", "publicationyear"),
    "doi": ("doi",),
    "pmid": ("pmid", "pubmedid"),
    "nct": ("nct", "nctid", "registration", "trialregistration", "registrationnumber"),
    "cohort": ("cohort", "dataset", "database"),
    "outcome": ("outcome",),
    "sample_size": ("n", "ntotal", "totaln", "samplesize"),
    "retraction_status": ("retractionstatus", "retraction", "retracted"),
    "yi": ("yi",),
    "vi": ("vi", "variance"),
    "sei": ("sei", "se", "stderr", "standarderror"),
    "effect": ("effect", "estimate", "es", "effectsize"),
    "ci_lo": ("cilo", "cilow", "cilower", "cilb", "lower", "lowerci", "lci", "ll", "cill", "lower95", "lowercl"),
    "ci_hi": ("cihi", "cihigh", "ciupper", "ciub", "upper", "upperci", "uci", "ul", "ciul", "upper95", "uppercl"),
    "e1": ("e1", "ai", "evente", "events1"),
    "b1": ("bi",),
    "n1": ("n1", "n1i", "ne", "total1"),
    "e2": ("e2", "ci", "eventc", "events2"),
    "b2": ("di",),
    "n2": ("n2", "n2i", "nc", "total2"),
    "m1": ("m1", "m1i", "meane", "mean1"),
    "sd1": ("sd1", "sd1i", "sde"),
    "m2": ("m2", "m2i", "meanc", "mean2"),
    "sd2": ("sd2", "sd2i", "sdc"),
}
NUMERIC = ("yi", "vi", "sei", "effect", "ci_lo", "ci_hi", "e1", "b1", "n1", "e2", "b2", "n2", "m1", "sd1", "m2", "sd2", "sample_size")
SUMMARY_ROW_RE = re.compile(
    r"^\s*(?:(?:sub|grand\s+)?totals?|overall|pooled|summary|combined|(?:random|fixed|common)[-\s]+effects?)\b"
    r"(?!\s*(?:trial|study|et\s+al))", re.I)
STATUS_WORDS = {
    "": None, "active": None, "none": None, "no": None, "false": None, "0": None,
    "retracted": nt.RETRACTED, "retraction": nt.RETRACTED, "withdrawn": nt.RETRACTED, "yes": nt.RETRACTED, "true": nt.RETRACTED, "1": nt.RETRACTED,
    "partially retracted": nt.PARTIAL, "partial retraction": nt.PARTIAL,
    "expression of concern": nt.CONCERN, "concern": nt.CONCERN, "eoc": nt.CONCERN,
    "corrected": nt.CORRECTED, "correction": nt.CORRECTED, "erratum": nt.CORRECTED, "reinstated": nt.REINSTATED,
}


class TableError(ValueError):
    """The table cannot be reviewed as given; `problems` lists every reason."""

    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


# ---------------------------------------------------------------- reading the table

def _norm_header(h: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(h or "").lower())


def _read_rows(path: Path) -> tuple[list[tuple[int, dict[str, Any]]], bytes]:
    """[(row number in the file, {header: value})], raw bytes."""
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")  # what Excel writes for plain "CSV" on Windows
    if path.suffix.lower() == ".json":
        doc = json.loads(text)
        rows = doc.get("studies") if isinstance(doc, dict) else doc
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise TableError(["JSON input must be a list of studies or an object with a `studies` list"])
        return list(enumerate(rows, start=1)), raw
    if path.suffix.lower() in (".xlsx", ".xls", ".ods"):
        raise TableError(["Spreadsheet files are not read directly: save the sheet as CSV first"])
    header = text.split("\n", 1)[0]
    delimiter = max(",;\t", key=header.count)
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    head = next(reader, None)
    if not head:
        raise TableError(["The file is empty"])
    out, problems = [], []
    for cells in reader:
        if not any(c.strip() for c in cells):
            continue
        if len(cells) > len(head) and any(c.strip() for c in cells[len(head):]):
            problems.append(f"Row {reader.line_num}: has {len(cells)} cells but the header has {len(head)}; quote any value that contains the separator")
            continue
        out.append((reader.line_num, dict(zip(head, cells))))
    if problems:
        raise TableError(problems)
    return out, raw


def _map_columns(headers: list[str]) -> tuple[dict[str, str], str | None, list[str]]:
    """(field -> header, measure named by a column header, unused headers)."""
    norm: dict[str, str] = {}
    problems = []
    for h in headers:
        n = _norm_header(h)
        if n and n in norm:
            problems.append(f"Two columns are both named `{h}`")
        norm.setdefault(n, h)
    mapped: dict[str, str] = {}
    for field, names in COLUMNS.items():
        hits = [norm[n] for n in names if n in norm]
        if field == "e2" and "ci" in norm and "ai" not in norm:
            hits = [h for h in hits if h != norm["ci"]]  # `ci` is a count only in metafor's ai/bi/ci/di layout
        if len(hits) > 1 and field in ("label", "cohort"):
            hits = hits[:1]
        if len(hits) > 1:
            problems.append(f"Columns {' and '.join(f'`{h}`' for h in hits)} both look like {field}; keep one")
        elif hits:
            mapped[field] = hits[0]
    named = [m for m in MEASURES if m in norm and m != "generic"]
    if "effect" not in mapped and len(named) == 1:
        mapped["effect"] = norm[named[0]]
    elif "effect" not in mapped and len(named) > 1:
        problems.append(f"Several effect columns found ({', '.join(norm[m] for m in named)}); keep the one to pool")
    if problems:
        raise TableError(problems)
    used = set(mapped.values())
    return mapped, (named[0] if len(named) == 1 else None), [h for h in headers if h and h not in used]


def _number(value: Any) -> float | None:
    """None for a blank cell; ValueError for anything that is not one finite number."""
    if value is None or (isinstance(value, str) and value.strip().lower() in ("", "na", "n/a", "nr", "-", "\u2013")):
        return None
    if isinstance(value, bool):
        raise ValueError
    s = str(value).strip().replace("\u2212", "-")
    if re.fullmatch(r"-?\d{1,3}(,\d{3})+", s):
        s = s.replace(",", "")
    x = float(s)
    if not math.isfinite(x) or "_" in s:
        raise ValueError
    return x


def _half_unit(value: Any) -> float:
    """Half of the last printed decimal place, i.e. how far rounding may have moved the value."""
    m = re.search(r"\.(\d+)\s*$", str(value))
    return 0.5 * 10 ** (-len(m.group(1)) if m else 0)


def _asymmetry_warning(raw: dict[str, Any], e: float, lo: float, hi: float, ratio: bool) -> str | None:
    """Warn when the estimate is far from the middle of its interval, allowing for rounding."""
    g = (lambda x: math.log(max(x, 1e-12))) if ratio else (lambda x: x)
    slack = 0.0
    for key, x, w in (("effect", e, 1.0), ("ci_lo", lo, 0.5), ("ci_hi", hi, 0.5)):
        h = _half_unit(raw[key])
        slack += w * max(g(x + h) - g(x), g(x) - g(x - h)) if (x - h > 0 or not ratio) else math.inf
    half = 0.5 * (g(hi) - g(lo))
    off = abs(g(e) - 0.5 * (g(lo) + g(hi)))
    if off <= slack + 0.10 * half:
        return None
    return "the estimate is not near the middle of its confidence interval; check for a typing error (exact intervals can also look like this)"


def _record(raw: dict[str, Any], v: dict[str, float | None], rid: str, label: str, measure: str) -> tuple[StudyRecord, str, list[str]]:
    """(record, input format used, warnings) or ValueError with a message for the reviewer."""
    scale, _name, ratio = MEASURES[measure]
    has = lambda *ks: all(v.get(k) is not None for k in ks)  # noqa: E731
    log_note = " on the log scale" if ratio else ""
    if has("yi") and (has("vi") or has("sei")):
        vi = v["vi"] if has("vi") else v["sei"] ** 2
        if vi <= 0 or (not has("vi") and v["sei"] <= 0):
            raise ValueError("the variance or standard error must be above zero")
        return StudyRecord(study_id=rid, label=label, yi=v["yi"], vi=vi), f"yi with {'vi' if has('vi') else 'sei'}{log_note}", []
    if has("effect", "ci_lo", "ci_hi"):
        e, lo, hi = v["effect"], v["ci_lo"], v["ci_hi"]
        if ratio and min(e, lo, hi) <= 0:
            raise ValueError(f"{MEASURES[measure][1]}s and their intervals must be above zero; if these are already logged, name the columns yi and sei")
        if not lo <= e <= hi or lo == hi:
            raise ValueError(f"the estimate {e:g} is not inside its interval {lo:g} to {hi:g}")
        warn = _asymmetry_warning(raw, e, lo, hi, ratio)
        return StudyRecord.from_effect_ci(rid, label, e, lo, hi, scale=scale), "estimate with 95% CI", [warn] if warn else []
    if has("effect", "sei") and not ratio:
        if v["sei"] <= 0:
            raise ValueError("the standard error must be above zero")
        return StudyRecord(study_id=rid, label=label, yi=v["effect"], vi=v["sei"] ** 2), "estimate with standard error", []
    if has("e1", "b1") and not has("n1"):
        v = {**v, "n1": v["e1"] + v["b1"]}
    if has("e2", "b2") and not has("n2"):
        v = {**v, "n2": v["e2"] + v["b2"]}
    has = lambda *ks: all(v.get(k) is not None for k in ks)  # noqa: E731
    if has("m1", "sd1", "n1", "m2", "sd2", "n2"):
        if measure not in ("md", "smd"):
            raise ValueError("means and standard deviations need --measure md or --measure smd")
        if v["sd1"] <= 0 or v["sd2"] <= 0 or v["n1"] < 2 or v["n2"] < 2:
            raise ValueError("each group needs at least 2 people and a standard deviation above zero")
        return StudyRecord.from_continuous(rid, label, v["m1"], v["sd1"], v["n1"], v["m2"], v["sd2"], v["n2"], measure=measure), "means and SDs", []
    if has("e1", "n1", "e2", "n2"):
        if measure not in ("or", "rr", "rd"):
            raise ValueError("event counts need --measure or, --measure rr or --measure rd")
        e1, n1, e2, n2 = v["e1"], v["n1"], v["e2"], v["n2"]
        if min(e1, e2) < 0 or e1 > n1 or e2 > n2 or min(n1, n2) <= 0:
            raise ValueError(f"event counts must lie between 0 and the group size ({e1:g}/{n1:g} and {e2:g}/{n2:g})")
        warn = []
        if ratio and (e1 in (0, n1) or e2 in (0, n2)):
            warn.append("a group has no events or only events, so 0.5 was added to each cell")
        return StudyRecord.from_binary_2x2(rid, label, e1, n1, e2, n2, measure=scale), "event counts", warn
    if has("effect", "sei"):
        raise ValueError("a ratio with a standard error is ambiguous; give a 95% CI, or the log ratio as yi with sei")
    raise ValueError("no usable numbers; give yi with vi or sei, an estimate with ci_lo and ci_hi, event counts, or means with SDs")


def load_table(path: str | Path, measure: str | None = None) -> dict[str, Any]:
    """Read and validate the reviewer's table. Raises TableError listing every problem found."""
    path = Path(path)
    rows, raw_bytes = _read_rows(path)
    if not rows:
        raise TableError(["The file has a header but no study rows"])
    headers = list(dict.fromkeys(h for _, r in rows for h in r))
    cols, named, unused = _map_columns(headers)
    if measure is not None and measure not in MEASURES:
        raise TableError([f"Unknown measure `{measure}`; choose from {', '.join(MEASURES)}"])
    if measure and named and measure != named:
        raise TableError([f"--measure {measure} does not match the column `{cols['effect']}`"])
    measure = measure or named
    if measure is None:
        if not ("yi" in cols and ("vi" in cols or "sei" in cols)):
            raise TableError(["Say what the numbers are with --measure (or, rr, hr, rd, md, smd or generic). Ratios are pooled on the log scale, so this changes the answer"])
        measure = "generic"
    if "label" not in cols and "author" not in cols:
        raise TableError([f"No study-name column found. Columns seen: {', '.join(headers)}. Name it `study` or `label`"])

    studies, records, problems, warnings, formats = [], [], [], [], {}
    for line, r in rows:
        raw = {f: r.get(h) for f, h in cols.items()}
        text = {f: str(raw.get(f) if raw.get(f) is not None else "").strip() for f in cols if f not in NUMERIC}
        label = text.get("label") or " ".join(x for x in (text.get("author"), text.get("year")) if x)
        where = f"Row {line}" + (f" ({label})" if label else "")
        if not label:
            problems.append(f"{where}: no study name")
            continue
        if SUMMARY_ROW_RE.match(label):
            problems.append(f"{where}: looks like a pooled or total line, not a study; remove it")
            continue
        values: dict[str, float | None] = {}
        bad = []
        for f in NUMERIC:
            if f in cols:
                try:
                    values[f] = _number(raw.get(f))
                except (ValueError, TypeError):
                    bad.append(f"`{cols[f]}` is not a number: {raw.get(f)!r}" + ("; use a decimal point" if re.fullmatch(r"\s*-?\d+,\d+\s*", str(raw.get(f))) else ""))
        status = re.sub(r"[_\-\s]+", " ", text.get("retraction_status", "").lower()).strip()
        if status not in STATUS_WORDS:
            bad.append(f"retraction status {text['retraction_status']!r} not understood; use retracted, expression of concern, corrected, reinstated or leave it blank")
        if bad:
            problems.append(f"{where}: {'; '.join(bad)}")
            continue
        rid = f"row{line}"
        try:
            rec, fmt, warn = _record(raw, values, rid, label, measure)
        except ValueError as exc:
            problems.append(f"{where}: {exc}")
            continue
        for w in warn:
            warnings.append(f"{where}: {w}")
        for f, norm in (("doi", normalize_doi), ("pmid", normalize_pmid)):
            if text.get(f) and norm(text[f]) is None:
                warnings.append(f"{where}: {f.upper()} {text[f]!r} was not recognized, so it was not used")
        formats[fmt] = formats.get(fmt, 0) + 1
        year = re.search(r"\b(?:19|20)\d\d\b", text.get("year", ""))
        studies.append({
            "study_id": rid, "row": line, "label": label,
            "doi": normalize_doi(text.get("doi")), "pmid": normalize_pmid(text.get("pmid")),
            "nct": text.get("nct") or None, "cohort": text.get("cohort") or None, "outcome": text.get("outcome") or None,
            "pub_year": int(year.group()) if year else None,
            "sample_size": values.get("sample_size") or rec.sample_size,
            "reported_status": STATUS_WORDS[status], "yi": rec.yi, "vi": rec.vi,
        })
        records.append(rec)
    if problems:
        raise TableError(problems)
    if len(records) < 2:
        raise TableError(["At least two studies are needed to pool"])
    return {
        "file": path.name, "sha256": hashlib.sha256(raw_bytes).hexdigest(), "measure": measure,
        "input_formats": formats, "unused_columns": unused, "warnings": warnings, "studies": studies, "records": records,
    }


# ---------------------------------------------------------------- notices

def check_notices(
    studies: list[dict[str, Any]],
    *,
    retractions_csv: str | Path | None = None,
    live: bool = False,
    crossref: Callable[[str], tuple[list[nt.Notice] | None, str | None]] = nt.crossref_notices,
    pause: float = 0.1,
) -> dict[str, Any]:
    """Attach `status`, `notices`, `checked_with` and `not_checked_reason` to every study."""
    dois = [s["doi"] for s in studies if s["doi"]]
    pmids = [s["pmid"] for s in studies if s["pmid"]]
    rw = nt.load_retraction_watch(retractions_csv, dois, pmids) if retractions_csv else None
    answers: dict[str, tuple[list[nt.Notice] | None, str | None]] = {}
    if live:
        failures = 0
        for d in dict.fromkeys(dois):
            if failures >= 3:
                answers[d] = (None, "lookup failed (Crossref not reachable)")
                continue
            answers[d] = crossref(d)
            failed = answers[d][0] is None and str(answers[d][1]).startswith("lookup failed")
            failures = failures + 1 if failed else 0
            time.sleep(pause)
    for s in studies:
        found: list[nt.Notice] = []
        checked: list[str] = []
        reason = None
        if rw and (s["doi"] or s["pmid"]):
            found += [n for n in dict.fromkeys(rw["by_doi"].get(s["doi"], []) + rw["by_pmid"].get(s["pmid"], []))]
            checked.append("retraction_watch_csv")
        if live and s["doi"]:
            hits, reason = answers[s["doi"]]
            if hits is not None:
                found += hits
                checked.append("crossref")
        status = nt.resolve_status(found) if checked else nt.NOT_CHECKED
        if s["reported_status"]:  # the reviewer's own column can raise the status, never lower it
            status = min(status, s["reported_status"], key=nt.SEVERITY.index)
        if not checked:
            reason = reason or ("no source given" if not (rw or live) else "no DOI or PMID" if rw else "no DOI")
        s.update(status=status, notices=[n.to_dict() for n in found], checked_with=checked, not_checked_reason=None if checked else reason)
    return {
        "requested": bool(rw or live),
        "retraction_watch": {k: rw[k] for k in ("file", "sha256", "records", "latest_notice_date")} if rw else None,
        "crossref_live": live,
        "checked": sum(1 for s in studies if s["checked_with"]),
    }


# ---------------------------------------------------------------- pooling

def _excludes_null(lo: float, hi: float) -> bool:
    return lo > 0.0 or hi < 0.0


def _fit(studies: list[dict[str, Any]], records: list[StudyRecord], measure: str) -> dict[str, Any]:
    """REML, REML with Hartung-Knapp, and CR2 cluster-robust results that share one tau^2."""
    k = len(records)
    if k == 0:
        return {"k": 0, "clusters": 0}
    if k == 1:
        r, half = records[0], 1.959963984540054 * records[0].se
        return {"k": 1, "clusters": 1, "single_study": {"theta": r.yi, "se": r.se, "ci_lo": r.yi - half, "ci_hi": r.yi + half}}
    ids = build_identity_graph(studies)["cluster_ids"]
    scale = MEASURES[measure][0]
    keep = ("theta", "se", "ci_lo", "ci_hi", "p_value")
    reml = pool_meta_analysis(records, estimator="REML", scale=scale)
    out: dict[str, Any] = {
        "k": k, "clusters": len(set(ids)), "tau2": reml["tau2"], "i2": reml["i2"],
        "reml": {x: reml[x] for x in keep},
        "hartung_knapp": {x: v for x, v in pool_meta_analysis(records, estimator="HKSJ", scale=scale).items() if x in (*keep, "df")},
        "prediction_interval": [reml["pi_lo"], reml["pi_hi"]] if k >= 3 else None,
    }
    if len(set(ids)) < k:
        yi, vi = np.array([r.yi for r in records]), np.array([r.vi for r in records])
        cr2 = fit_cr2_rve(yi, vi, ids, working_rho=WORKING_RHO, tau2=reml["tau2"])
        out["overlap_adjusted"] = {x: cr2[x] for x in (*keep, "estimable")} | {"df": cr2["df_satterthwaite"], "working_rho": WORKING_RHO}
        curve = [fit_cr2_rve(yi, vi, ids, working_rho=r, tau2=reml["tau2"]) for r in RHO_GRID]
        out["overlap_adjusted"]["same_conclusion_for_rho_0_to_0.8"] = len({c["significant_at_alpha"] for c in curve}) == 1
    return out


METHOD_TEXT = {"reml": "random effects", "hartung_knapp": "Hartung-Knapp interval", "overlap_adjusted": "adjusted for overlap"}


def _headline_method(*fits: dict[str, Any]) -> str | None:
    """One method for every fit given: overlap-adjusted if each has it, otherwise Hartung-Knapp.

    None when rows overlap but come from a single study, so no interval can be estimated.
    """
    adj = [f.get("overlap_adjusted") for f in fits]
    if any(a and not a["estimable"] for a in adj):
        return None
    return "overlap_adjusted" if all(adj) else "hartung_knapp"


def _compare(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """How the pooled result moves, always comparing the same method before and after."""
    out: dict[str, Any] = {"studies_left": after["k"]}
    if before["k"] < 2 or after["k"] < 2:
        return out
    a, b = before["reml"], after["reml"]
    out["reml_change"] = b["theta"] - a["theta"]
    out["direction_reversed"] = a["theta"] * b["theta"] < 0
    out["compared_with"] = _headline_method(before, after)
    out["interval_excludes_no_effect"] = {
        m: [_excludes_null(f[m]["ci_lo"], f[m]["ci_hi"]) for f in (before, after)]
        for m in METHOD_TEXT if all(f.get(m) and f[m]["ci_lo"] is not None for f in (before, after))
    }
    return out


def review(table: dict[str, Any], lookup: dict[str, Any]) -> dict[str, Any]:
    """Assemble the full JSON-serializable result."""
    studies, records, measure = table["studies"], table["records"], table["measure"]
    graph = build_identity_graph(studies)
    by_cluster: dict[str, list[int]] = {}
    for i, c in enumerate(graph["cluster_ids"]):
        by_cluster.setdefault(c, []).append(i)
    row_of = {s["study_id"]: s for s in studies}
    merge = ("CONFIRMED_SAME_STUDY", "CONFIRMED_OVERLAPPING", "PROBABLE_OVERLAP")
    groups = []
    for members in by_cluster.values():
        if len(members) < 2:
            continue
        ids = {studies[i]["study_id"] for i in members}
        reasons = dict.fromkeys(e["rationale"] for e in graph["non_distinct_edges"] if e["identity_class"] in merge and e["study_a"] in ids)
        certain = all(e["identity_class"] != "PROBABLE_OVERLAP" for e in graph["non_distinct_edges"] if e["study_a"] in ids and e["study_b"] in ids)
        groups.append({
            "rows": [{"row": studies[i]["row"], "label": studies[i]["label"]} for i in members],
            "reasons": list(reasons), "certainty": "confirmed" if certain else "probable",
            "contains_conflicting_ids": any(e["study_a"] in ids for e in graph["transitive_conflicts"]),
        })
    possible = [
        {"rows": [{"row": row_of[e[x]]["row"], "label": row_of[e[x]]["label"]} for x in ("study_a", "study_b")], "reason": e["rationale"]}
        for e in graph["non_distinct_edges"] if e["identity_class"] == "POSSIBLE_OVERLAP"
        and graph["cluster_assignments"][e["study_a"]] != graph["cluster_assignments"][e["study_b"]]
    ]

    def without(statuses: frozenset[str]) -> dict[str, Any]:
        kept = [i for i, s in enumerate(studies) if s["status"] not in statuses]
        return _fit([studies[i] for i in kept], [records[i] for i in kept], measure)

    fits = {"all_rows": _fit(studies, records, measure)}
    present = {s["status"] for s in studies}
    if nt.RETRACTED in present:
        fits["without_retracted"] = without(frozenset({nt.RETRACTED}))
    if present & (nt.FLAGGED - {nt.RETRACTED}):
        fits["without_any_flagged"] = without(nt.FLAGGED)
    counts = {s: sum(1 for x in studies if x["status"] == s) for s in nt.SEVERITY}
    return {
        "schema_version": SCHEMA_VERSION,
        "estcheck_version": __version__,
        "input": {k: table[k] for k in ("file", "sha256", "measure", "input_formats", "unused_columns")} | {"rows": len(studies)},
        "warnings": table["warnings"],
        "notice_lookup": lookup,
        "status_counts": {k: v for k, v in counts.items() if v},
        "overlap_groups": groups,
        "possible_overlaps": possible,
        "pooled": fits,
        "effect_of_removal": {name: _compare(fits["all_rows"], f) for name, f in fits.items() if name != "all_rows"},
        "studies": [{k: v for k, v in s.items()} for s in studies],
        "is_misconduct_determination": False,
    }


# ---------------------------------------------------------------- report

def _md(text: Any) -> str:
    """One line of plain text that cannot start Markdown or HTML markup inside the report."""
    return re.sub(r"([\\`*\[\]|]|<(?=[A-Za-z/!?]))", r"\\\1", " ".join(str(text).split()))


def _n(count: int, noun: str, plural: str | None = None) -> str:
    return f"{count} {noun if count == 1 else plural or noun + 's'}"


def _sig3(x: float) -> str:
    """Three significant digits, keeping trailing zeros (0.640, not 0.64)."""
    return f"{x:#.3g}".rstrip(".")


def _names(rows: list[dict[str, Any]], limit: int = 5) -> str:
    shown = ", ".join(_md(r["label"]) for r in rows[:limit])
    return shown + (f" and {len(rows) - limit} more" if len(rows) > limit else "")


STATUS_TEXT = {
    nt.RETRACTED: "retracted", nt.PARTIAL: "partially retracted", nt.CONCERN: "expression of concern",
    nt.OTHER: "another notice", nt.CORRECTED: "corrected", nt.REINSTATED: "retracted, then reinstated",
}
FLAG_VERB = {  # (one row, several rows)
    nt.RETRACTED: ("is retracted", "are retracted"),
    nt.PARTIAL: ("is partially retracted", "are partially retracted"),
    nt.CONCERN: ("has an expression of concern", "have an expression of concern"),
    nt.OTHER: ("has another kind of notice", "have another kind of notice"),
}
FIT_TEXT = {"all_rows": "All rows", "without_retracted": "Without retracted studies", "without_any_flagged": "Without retracted or questioned studies"}


def render_markdown(res: dict[str, Any]) -> str:
    """The reviewer-facing report. Every number in it is also in the JSON result."""
    measure = res["input"]["measure"]
    _scale, name, ratio = MEASURES[measure]
    show = (lambda x: _sig3(math.exp(x))) if ratio else _sig3
    est = lambda r: f"{show(r['theta'])} (95% CI {show(r['ci_lo'])} to {show(r['ci_hi'])})"  # noqa: E731
    studies, look, fits = res["studies"], res["notice_lookup"], res["pooled"]
    total = len(studies)
    by_status = {s: [x for x in studies if x["status"] == s] for s in nt.SEVERITY}
    unchecked = [s for s in studies if not s["checked_with"]]
    out = [f"# Evidence table review: `{res['input']['file'].replace('`', '')}`", ""]

    # Short answer
    out += ["## Short answer", ""]
    flagged = [(s, by_status[s]) for s in (nt.RETRACTED, nt.PARTIAL, nt.CONCERN, nt.OTHER) if by_status[s]]
    if flagged:
        out.append("- **Notices:** " + "; ".join(
            f"{len(rows)} of {total} rows {FLAG_VERB[s][len(rows) > 1]} ({_names(rows)})" for s, rows in flagged) + ".")
    elif look["requested"]:
        out.append(f"- **Notices:** no retraction or concern found for the {_n(look['checked'], 'row')} checked.")
    if not look["requested"]:
        out.append("- **Retractions were not looked up.** Add `--retractions FILE` (a Retraction Watch CSV) or `--live` (Crossref).")
    elif unchecked:
        out.append(f"- **Not checked:** {_n(len(unchecked), 'row')} could not be looked up, so their status is unknown ({_names(unchecked)}).")
    groups = res["overlap_groups"]
    if groups:
        n_in = sum(len(g["rows"]) for g in groups)
        out.append(f"- **Overlap:** {n_in} rows belong to {_n(len(groups), 'group')} that share a study, so {total} rows count as {_n(fits['all_rows']['clusters'], 'study', 'studies')}.")
    else:
        out.append("- **Overlap:** no shared studies found from the identifiers given.")
    method = _headline_method(fits["all_rows"])
    if method:
        out.append(f"- **Pooled {name}:** {est(fits['all_rows'][method])}, {METHOD_TEXT[method]}.")
    else:
        out.append(f"- **Pooled {name}:** all rows come from one study, so there is no pooled interval to report.")
    for key, cmp in res["effect_of_removal"].items():
        lead, after = f"- **{FIT_TEXT[key]}:** ", fits[key]
        method = cmp.get("compared_with")
        if after["k"] == 0:
            out.append(lead + "nothing is left to pool.")
        elif after["k"] == 1:
            out.append(lead + f"one study is left, {est(after['single_study'])}. There is no pooled result.")
        elif not method:
            out.append(lead + "the rows come from one study, so there is no pooled interval to compare.")
        else:
            was, now = cmp["interval_excludes_no_effect"][method]
            verdict = {
                (True, True): "still excludes", (False, False): "still includes",
                (True, False): "no longer excludes", (False, True): "now excludes",
            }[was, now]
            text = f"{est(fits['all_rows'][method])} becomes {est(after[method])}, {METHOD_TEXT[method]}. The interval {verdict} no effect."
            if cmp["direction_reversed"]:
                text += " The direction reverses."
            if len({tuple(v) for v in cmp["interval_excludes_no_effect"].values()}) > 1:
                text += " The methods in the table below do not all agree on this."
            out.append(lead + text)
    out.append("")

    # Notices
    noticed = [s for s in studies if s["status"] in STATUS_TEXT]
    if noticed:
        out += ["## Rows with a notice", "", "| Row | Study | Status | Notice date | Notice | Source |", "|---|---|---|---|---|---|"]
        for s in noticed:
            base = f"| {s['row']} | {_md(s['label'])} | {STATUS_TEXT[s['status']]} |"
            if not s["notices"]:
                out.append(f"{base} | | your table |")
            for n in s["notices"]:
                kind = "" if n["kind"] == s["status"] else f"{STATUS_TEXT.get(n['kind'], n['kind'])}: "
                out.append(f"{base} {n['date'] or 'unknown'} | {kind}{_md(n['notice_doi'] or '')} | {_md(n['source'].replace('_', ' '))} |")
        out.append("")
    if look["requested"] and unchecked:
        out += ["## Rows not checked", ""] + [f"- Row {s['row']}, {_md(s['label'])}: {_md(s['not_checked_reason'])}" for s in unchecked] + [""]

    # Overlap
    if groups:
        out += ["## Rows that share a study", ""]
        for g in groups:
            rows = "; ".join(f"row {r['row']} {_md(r['label'])}" for r in g["rows"])
            extra = " Some of these rows carry different identifiers, so check the group by hand." if g["contains_conflicting_ids"] else ""
            out.append(f"- **{g['certainty'].capitalize()}:** {rows}. {_md('; '.join(g['reasons']))}.{extra}")
        out.append("")
    if res["possible_overlaps"]:
        out += ["## Pairs to check by hand", "", "These were kept separate because the match is weak.", ""]
        for p in res["possible_overlaps"]:
            out.append(f"- Row {p['rows'][0]['row']} {_md(p['rows'][0]['label'])} and row {p['rows'][1]['row']} {_md(p['rows'][1]['label'])}: {_md(p['reason'])}")
        out.append("")

    # Pooled table
    out += [f"## Pooled {name}", "", "| Rows | Method | Studies (rows) | Estimate (95% CI) | p | I² |", "|---|---|---|---|---|---|"]
    for key, f in fits.items():
        size = f"{f['clusters']} ({f['k']})"
        if f["k"] < 2:
            only = f["single_study"] if f["k"] else None
            out.append(f"| {FIT_TEXT[key]} | not pooled | {size} | {est(only) if only else 'none left'} | | |")
            continue
        for method, text in (("reml", "Random effects (REML)"), ("hartung_knapp", "REML, Hartung-Knapp interval"), ("overlap_adjusted", "Overlap-adjusted (CR2)")):
            r = f.get(method)
            if not r:
                continue
            if r["ci_lo"] is None:
                out.append(f"| {FIT_TEXT[key]} | {text} | {size} | not estimable from one study | | |")
                continue
            p = "<0.001" if r["p_value"] < 0.001 else f"{r['p_value']:.3f}"
            out.append(f"| {FIT_TEXT[key]} | {text} | {size} | {show(r['theta'])} ({show(r['ci_lo'])} to {show(r['ci_hi'])}) | {p} | {f['i2']:.0f}% |")
    out.append("")
    notes = []
    for key, f in fits.items():
        adj = f.get("overlap_adjusted")
        if adj and adj["estimable"] and not adj["same_conclusion_for_rho_0_to_0.8"]:
            notes.append(f"{FIT_TEXT[key]}: the overlap-adjusted conclusion depends on how strongly overlapping rows are assumed to correlate (tried 0 to 0.8).")
        if adj and adj["estimable"] and adj["df"] < 4:
            notes.append(f"{FIT_TEXT[key]}: the overlap-adjusted interval rests on {adj['df']:.1f} degrees of freedom, which is too few to rely on.")
    out += [f"- {x}" for x in notes] + ([""] if notes else [])
    if res["warnings"]:
        out += ["## Check these cells", ""] + [f"- {_md(w)}" for w in res["warnings"]] + [""]

    # Provenance
    inp = res["input"]
    out += ["## How this was done", ""]
    out.append(f"- EstCheck {res['estcheck_version']}. Input SHA-256 `{inp['sha256']}`.")
    out.append("- Numbers read as: " + ", ".join(f"{_n(v, 'row')} from {k}" for k, v in inp["input_formats"].items()) + ".")
    if inp["unused_columns"]:
        out.append("- Columns not used: " + ", ".join(_md(c) for c in inp["unused_columns"]) + ".")
    rw = look["retraction_watch"]
    if rw:
        out.append(f"- Notices from `{rw['file'].replace('`', '')}` ({_n(rw['records'], 'record')}, latest notice {rw['latest_notice_date'] or 'unknown'}, SHA-256 `{rw['sha256']}`). A notice published later is not in it.")
    if look["crossref_live"]:
        out.append("- Notices looked up in the public Crossref API at run time.")
    out += [
        "- Overlap is found from DOI, PMID, trial registration, named cohort, and author with year and sample size. Two papers on the same patients that share none of these are not detected.",
        "- A notice, an overlap or a changed estimate is a reason to look again. It is not a finding of misconduct or a verdict on the claim.",
        "",
    ]
    return "\n".join(out)


def review_table(path: str | Path, *, measure: str | None = None, retractions_csv: str | Path | None = None, live: bool = False, **lookup: Any) -> dict[str, Any]:
    """Load, check and pool one table. See `render_markdown` for the readable report."""
    table = load_table(path, measure)
    return review(table, check_notices(table["studies"], retractions_csv=retractions_csv, live=live, **lookup))


def cli_dispatch(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        prog="estcheck review",
        description="Check a meta-analysis table for retracted and overlapping studies, and pool it before and after.",
    )
    ap.add_argument("table", help="CSV, TSV or JSON file with one row per study")
    ap.add_argument("--measure", choices=sorted(MEASURES), help="What the numbers are; not needed when a column is named OR, RR, HR, RD, MD or SMD")
    ap.add_argument("--retractions", metavar="CSV", help="Retraction Watch CSV to check DOIs and PMIDs against")
    ap.add_argument("--live", action="store_true", help="Look up each DOI in the public Crossref API (sends the DOIs to Crossref)")
    ap.add_argument("--out", metavar="FILE", help="Write the Markdown report here instead of printing it")
    ap.add_argument("--json", metavar="FILE", dest="json_out", help="Also write every number as JSON")
    args = ap.parse_args(argv[1:])
    try:
        res = review_table(args.table, measure=args.measure, retractions_csv=args.retractions, live=args.live)
    except TableError as exc:
        print(f"Cannot review {args.table}:", *(f"  - {p}" for p in exc.problems), sep="\n", file=sys.stderr)
        return 2
    except (OSError, ValueError) as exc:
        print(f"Cannot review {args.table}: {exc}", file=sys.stderr)
        return 2
    report = render_markdown(res)
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(res, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    if args.out:
        Path(args.out).write_text(report, encoding="utf-8")
        print(f"Report written to {args.out}")
    else:
        print(report)
    return 0
