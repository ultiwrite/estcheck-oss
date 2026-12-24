#!/usr/bin/env python3
"""Field-level extraction measurement against the retained live corpus.

The 15-case fixture benchmark scored 1.000/1.000 while the live corpus preserved
zero conditions. A benchmark that does not predict live behaviour is not a
measurement, so this script measures the real documents instead, per field and
per document type, and prints the categories that are weak.

Nothing third-party is printed and nothing is written to the repository: the
output is aggregate counts only.

The split below is a *measurement* split. The extraction rules were revised
before it existed, so `holdout` is not a pristine held-out set and the report
says so rather than implying an independence it does not have.
"""
import argparse
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from estcheck import propositions, structure  # noqa: E402
from estcheck.observation import normalize_text  # noqa: E402


def documents(db_path):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT o.id, o.domain, o.source, o.observed_at, c.body, c.body_format"
        " FROM observations o JOIN content_objects c ON c.observation_id = o.id"
        " WHERE c.body IS NOT NULL AND o.source LIKE 'surface:%'").fetchall()
    conn.close()
    return rows


FIELDS = ("numeric_value", "currency", "unit", "plan", "conditions", "exceptions",
          "geography", "temporal_applicability", "evidence_attribution", "composite_evidence",
          "contradiction")


MECHANISMS = ("retention_truncation", "retained_excerpt_was_page_code", "code_or_config_only",
              "markup_residue", "usable_prose_no_proposition", "proposition_extracted",
              "no_retained_body")


def classify_mechanism(body, rendered, proposition_count, body_format):
    """Name the failure mechanism, so one aggregate score cannot hide seven causes."""
    if not body:
        return "no_retained_body"
    text = (rendered or "").strip()
    if len(text) < 200:
        raw_lines = [line for line in str(body).splitlines() if line.strip()]
        raw_code = sum(1 for line in raw_lines if structure.looks_like_code(line))
        if raw_code and not body_format:
            return "retained_excerpt_was_page_code"
        return "retention_truncation"
    code_lines = sum(1 for line in text.splitlines() if structure.looks_like_code(line))
    lines = [line for line in text.splitlines() if line.strip()]
    if lines and code_lines / len(lines) > 0.4:
        return "code_or_config_only"
    if text[:200].lstrip().startswith(("<", "link", "script", "meta")):
        return "markup_residue"
    if proposition_count:
        return "proposition_extracted"
    return "usable_prose_no_proposition"


def bucket(observation_id):
    return "dev" if (sum(observation_id.encode()) % 2 == 0) else "holdout"


def measure(rows, which):
    totals = Counter()
    by_surface = defaultdict(Counter)
    for row in rows:
        if which != "all" and bucket(row["id"]) != which:
            continue
        surface = row["source"].split(":", 1)[-1]
        body = row["body"] or ""
        rendered = structure.render(body)
        lines = [line for line in rendered.splitlines() if line]
        code_lines = sum(1 for line in lines if structure.looks_like_code(line))
        found = propositions.extract(body, domain=row["domain"], surface_type=surface,
                                     retrieved_at=row["observed_at"])
        totals["documents"] += 1
        by_surface[surface]["documents"] += 1
        mechanism = classify_mechanism(body, rendered, len(found), row["body_format"])
        totals["mechanism:" + mechanism] += 1
        by_surface[surface]["mechanism:" + mechanism] += 1
        totals["rendered_chars"] += len(rendered)
        totals["prose_lines"] += len(lines)
        totals["code_lines"] += code_lines
        totals["propositions"] += len(found)
        if found:
            totals["documents_with_a_proposition"] += 1
        else:
            totals["documents_without"] += 1
        by_surface[surface]["propositions"] += len(found)
        if found:
            by_surface[surface]["documents_with_a_proposition"] += 1
        for item in found:
            totals["predicates"] += 1
            by_surface[surface]["predicates"] += 1
            predicate = item["predicate"]
            totals[f"has_predicate:{predicate}"] += 1
            obj = item["object"] or {}
            if any(isinstance(value, (int, float)) for value in obj.values()):
                totals["field:numeric_value"] += 1
            if obj.get("currency"):
                totals["field:currency"] += 1
            if obj.get("period") or obj.get("days") or obj.get("notice_days"):
                totals["field:unit"] += 1
            if obj.get("plan"):
                totals["field:plan"] += 1
            if item["conditions"]:
                totals["field:conditions"] += 1
                by_surface[surface]["with_conditions"] += 1
            if item["exceptions"]:
                totals["field:exceptions"] += 1
            if item["geography"]:
                totals["field:geography"] += 1
            temporal = item["temporal"] or {}
            if temporal.get("applicable_from") or temporal.get("applicable_to"):
                totals["field:temporal_applicability"] += 1
            if item["evidence_refs"]:
                totals["field:evidence_attribution"] += 1
            if len(item["evidence_refs"]) > 1:
                totals["field:composite_evidence"] += 1
            if item["evidentiary_status"] == propositions.STATUS_CONTRADICTED:
                totals["field:contradiction"] += 1
    return totals, by_surface


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", default=str(Path(__file__).resolve().parent.parent
                                            / ".estcheck-data" / "ledger.db"))
    parser.add_argument("--split", choices=("all", "dev", "holdout"), default="all")
    parser.add_argument("--out")
    args = parser.parse_args()

    rows = documents(args.db)
    totals, by_surface = measure(rows, args.split)
    documents_measured = totals["documents"] or 1
    propositions_measured = totals["propositions"] or 1
    report = {
        "measured_at": __import__("time").strftime("%Y-%m-%dT%H:%M:%SZ",
                                                   __import__("time").gmtime()),
        "split": args.split,
        "split_note": ("a measurement split, not a pristine held-out set: extraction rules were "
                       "revised before the split existed"),
        "documents": totals["documents"],
        "documents_with_a_proposition": totals["documents_with_a_proposition"],
        "documents_without_a_proposition": totals["documents_without"],
        "document_yield_rate": round(totals["documents_with_a_proposition"]
                                     / documents_measured, 4),
        "propositions": totals["propositions"],
        "per_document": {
            "propositions": round(totals["propositions"] / documents_measured, 3),
            "rendered_chars": round(totals["rendered_chars"] / documents_measured, 1),
            "code_lines_per_document": round(totals["code_lines"] / documents_measured, 2),
            "prose_lines_per_document": round(totals["prose_lines"] / documents_measured, 2),
        },
        "field_completeness": {
            field.split(":", 1)[1]: {"count": totals[field],
                                     "rate": round(totals[field] / propositions_measured, 4)}
            for field in sorted(set(list(totals) + ["field:" + name for name in FIELDS]))
            if field.startswith("field:")},
        "predicate_counts": {key.split(":", 1)[1]: totals[key]
                             for key in sorted(totals)
                             if key.startswith("has_predicate:")},
        "failure_mechanisms": {name: totals["mechanism:" + name] for name in MECHANISMS},
        "by_surface": {surface: dict(counts) for surface, counts in sorted(by_surface.items())},
        "limitations": [
            "retained bodies are bounded excerpts, so a document that yields nothing may simply "
            "have had its commercial content beyond the retained window",
            "a proposition count is not an accuracy measure; precision on live documents is not "
            "established by this script",
        ],
    }
    text = json.dumps(report, indent=2, sort_keys=False)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
