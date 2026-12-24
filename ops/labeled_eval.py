#!/usr/bin/env python3
"""Opportunity-conditioned evaluation against manually labelled retained documents.

Field presence is not recall. A document may contain no condition, so a rate of
"0% conditions" can mean perfect abstention rather than total failure. This script
reads the hand-labelled set in `fixtures/live_labeled_eval.json` and scores the
extractor against what the labelled document actually states:

- opportunity-conditioned recall: of the predicate families the document states,
  how many did the extractor find;
- precision on the labelled sample: how many extracted propositions the text
  supports;
- unsupported rate, association errors, and conditions captured where a condition
  was available.

It skips documents the local ledger does not have, and says how many it skipped,
so a different operator's corpus produces an honest partial result rather than a
misleading one.
"""
import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from estcheck import propositions, structure  # noqa: E402

FIXTURE = ROOT / "fixtures" / "live_labeled_eval.json"


def load_document(db_path, observation_id):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT o.id, o.domain, o.source, o.observed_at, c.body, c.body_format"
        " FROM observations o JOIN content_objects c ON c.observation_id = o.id"
        " WHERE o.id = ?", (observation_id,)).fetchone()
    representation = conn.execute(
        "SELECT body FROM body_representations WHERE observation_id = ?"
        " ORDER BY rowid DESC LIMIT 1", (observation_id,)).fetchone()
    conn.close()
    if row is None:
        return None
    body = row["body"] or ""
    if not row["body_format"] and representation is not None and representation["body"]:
        body = representation["body"]
    return {"id": row["id"], "domain": row["domain"],
            "surface": row["source"].split(":", 1)[-1], "observed_at": row["observed_at"],
            "body": body}


def qualifier_forms(proposed):
    """Which forms of applicability a document's propositions actually carry.

    A billing interval, a metered unit and a note-marker qualifier are all
    commercial applicability, but none of them is a free-text condition. Scoring
    them separately keeps "the extractor found the qualifier" distinct from "the
    extractor found a sentence-shaped condition".
    """
    forms = set()
    for item in proposed:
        for clause in item.get("conditions") or []:
            origin = clause.get("origin")
            forms.add({"note_marker": "note_marker", "footnote": "footnote"}.get(
                origin, "free_text_condition"))
        obj = item.get("object") or {}
        if obj.get("billing_mode"):
            forms.add("billing_mode")
        if obj.get("metered"):
            forms.add("metered_unit")
    return sorted(forms)


def evaluate(db_path, fixture_path=FIXTURE):
    labels = json.loads(Path(fixture_path).read_text(encoding="utf-8"))
    documents, skipped = [], []
    for entry in labels["documents"]:
        document = load_document(db_path, entry["observation_id"])
        if document is None:
            skipped.append(entry["observation_id"])
            continue
        found = propositions.extract(document["body"], domain=document["domain"],
                                     surface_type=document["surface"],
                                     retrieved_at=document["observed_at"])
        extracted = sorted({item["predicate"] for item in found})
        opportunities = [name for name, present in (entry.get("opportunity") or {}).items()
                         if present and name != "conditions"]
        found_opportunities = [name for name in opportunities if name in extracted]
        unsupported = [item for item in extracted if item not in
                       (entry.get("supported") or []) + opportunities]
        with_conditions = any(item["conditions"] for item in found)
        forms = qualifier_forms(found)
        documents.append({
            "observation_id": document["id"], "domain": document["domain"],
            "surface": document["surface"],
            "opportunities": opportunities,
            "found": found_opportunities,
            "extracted": extracted,
            "missing_opportunities": [name for name in opportunities
                                      if name not in found_opportunities],
            "unsupported": unsupported,
            "conditions_available": bool(entry.get("conditions_opportunity")),
            "conditions_captured": bool(with_conditions),
            "qualifiers_captured": forms,
            "qualifiers_found": bool(forms),
            "labelled_conditions_captured": entry.get("conditions_captured"),
            "labelled_condition_form": entry.get("condition_form"),
            "mechanism": entry.get("mechanism"),
        })

    opportunity_total = sum(len(document["opportunities"]) for document in documents)
    opportunity_found = sum(len(document["found"]) for document in documents)
    extracted_total = sum(len(document["extracted"]) for document in documents)
    unsupported_total = sum(len(document["unsupported"]) for document in documents)
    condition_opportunities = sum(1 for document in documents
                                  if document["conditions_available"])
    conditions_captured = sum(1 for document in documents
                              if document["conditions_available"]
                              and document["conditions_captured"])
    qualifiers_captured = sum(1 for document in documents
                              if document["conditions_available"]
                              and document["qualifiers_found"])
    return {
        "documents_labelled": len(labels["documents"]),
        "documents_evaluated": len(documents),
        "documents_skipped_absent_from_corpus": skipped,
        "opportunity_conditioned_recall": (
            round(opportunity_found / opportunity_total, 4) if opportunity_total else None),
        "precision_on_labelled_sample": (
            round((extracted_total - unsupported_total) / extracted_total, 4)
            if extracted_total else None),
        "unsupported_rate": (round(unsupported_total / extracted_total, 4)
                             if extracted_total else None),
        "condition_recall_where_a_condition_exists": (
            round(qualifiers_captured / condition_opportunities, 4)
            if condition_opportunities else None),
        "free_text_condition_recall": (
            round(conditions_captured / condition_opportunities, 4)
            if condition_opportunities else None),
        "association_errors": unsupported_total,
        "documents": documents,
        "limitations": labels["honesty"] + [
            "opportunity labels reflect one reader's judgement about what the document states",
            "a document absent from this corpus is skipped, not counted as a failure",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", default=str(ROOT / ".estcheck-data" / "ledger.db"))
    parser.add_argument("--fixture", default=str(FIXTURE))
    args = parser.parse_args()
    print(json.dumps(evaluate(args.db, args.fixture), indent=2))


if __name__ == "__main__":
    main()
