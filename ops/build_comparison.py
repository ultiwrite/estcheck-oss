#!/usr/bin/env python3
"""Write a downloadable comparative snapshot from the canonical corpus.

The JSON is the product; the Markdown is the same product for a person; the
manifest binds both to a corpus head and gives a reader something to check the
files against. This is a snapshot asset, not a monitoring subscription, and it says
so in the file rather than only in a listing.
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from estcheck import comparison, config  # noqa: E402
from estcheck.ledger import Ledger  # noqa: E402


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _cell(value, fallback="not documented"):
    return value if value not in (None, "") else fallback


def _refund_row(row: dict) -> str:
    refund = row["refund"]
    evidence = next((e for e in row["evidence"] if e["predicate"] == "refund_window"), {})
    link = evidence.get("source_url")
    citation = f"[page]({link}) " if link else ""
    if refund["available"] is True:
        position, window = "offered", _cell(refund["window_days"])
    elif refund["available"] is False:
        position, window = "stated not available", "no refund to window"
    else:
        position = "stated, availability unclear"
        window = _cell(refund["window_days"], "unknown")
    notes = []
    if refund["negations_also_stated"]:
        notes.append("a denial is also stated elsewhere")
    if refund["statements"] > 1:
        notes.append(f"{refund['statements']} statements")
    return (f"| {row['domain']} | {position} | {window} | "
            f"{'yes' if refund['full_refund_stated'] else 'not stated'} | "
            f"{'; '.join(notes) or '-'} | "
            f"{evidence.get('observed_at', '')} "
            f"{citation}`{str(evidence.get('observation_id'))[:8]}` |")


def render_markdown(document: dict) -> str:
    counts = document["counts"]
    rates = document["unknown_rates"]
    window = document["observation_window"]
    lines = [
        "# Counterparty commercial conditions \u2014 comparative snapshot",
        "",
        f"Observations run from {window['first_observed']} to "
        f"{window['last_observed']} ({window['span_hours']} hours) across "
        f"{counts['counterparties_observed']} observed counterparties. This file was "
        f"written {document['generated_at']}, after the last observation.",
        "",
        "This is a **snapshot**, not a monitoring product. It states what each "
        "counterparty published on the surfaces EstCheck watched during that window. "
        "It does not state what is true today, and a counterparty that says nothing "
        "about a condition is silent, not refusing.",
        "",
        "## What is documented, and how often it is silent",
        "",
        "| condition | stated | unknown | share unknown | share counted over |",
        "|---|---:|---:|---:|---|",
    ]
    for name, label in (("refund_stated", "a refund position, either way"),
                        ("refund_window", "a refund window in days"),
                        ("renewal_terms", "automatic renewal"),
                        ("agent_capability", "a machine-callable interface (MCP)")):
        entry = rates[name]
        lines.append(f"| {label} | {entry['found']} of {entry['of']} | "
                     f"{entry['unknown']} | {entry['unknown_fraction']} | "
                     f"{entry['basis']} |")
    lines += [
        "",
        f"Of those {counts['counterparties_observed']} observed counterparties, "
        f"{counts['counterparties_silent_on_all_three']} said nothing on any of these "
        "three conditions and are therefore absent from the tables below. Their "
        "absence is not a negative answer.",
        "",
        f"{counts['with_refund_denied']} counterparties stated that refunds are "
        "**not** available. A stated denial is an answer, so they count as speaking "
        "rather than as unknown, and they are not counted as offering a refund "
        "either. The window question is not asked of them: a counterparty that "
        "offers no refund has no window to state.",
        "",
    ]
    if counts["with_refund_denial_beside_an_offer"]:
        lines += [f"{counts['with_refund_denial_beside_an_offer']} counterparties "
                  "stated a refund offer and a denial on different products or "
                  "surfaces. Both are recorded; the table shows the dated offer and "
                  "marks the row.", ""]
    lines += ["## Refund conditions", "",
              "| counterparty | refund position | window (days) | full refund | "
              "notes | evidence |", "|---|---|---|---|---|---|"]
    for row in document["counterparties"]:
        if row["refund"]:
            lines.append(_refund_row(row))
    lines += ["", "A blank window on an offered refund is not a zero-day window: the "
              "page did not state one, and this table does not guess. Each row links "
              "the page that was read, so the source can be checked rather than "
              "taken on trust.", "",
              "## Renewal conditions", "",
              "| counterparty | automatic renewal | evidence |", "|---|---|---|"]
    for row in document["counterparties"]:
        renewal = row["renewal"]
        if not renewal:
            continue
        evidence = next((e for e in row["evidence"]
                         if e["predicate"] == "subscription_renewal"), {})
        lines.append(f"| {row['domain']} | {_cell(renewal['auto_renew'])} | "
                     f"{evidence.get('observed_at', '')} |")
    lines += ["", "## Agent-reachable interfaces", "",
              "Counterparties that document a machine-callable interface (MCP) on an "
              "observed surface:", "",
              "| counterparty | component | evidence |", "|---|---|---|"]
    for row in document["counterparties"]:
        capability = row["capability"]
        if not capability:
            continue
        evidence = next((e for e in row["evidence"] if e["predicate"] == "mcp_capability"), {})
        lines.append(f"| {row['domain']} | "
                     f"{', '.join(str(c) for c in capability.get('components') or [])} | "
                     f"{evidence.get('observed_at', '')} |")
    lines += ["", "Documenting an interface is a first-party claim that one exists. It "
              "is not a check that the server responds, and a counterparty absent from "
              "this table has not been shown to lack one.", ""]
    lines += ["## What this does not establish", ""]
    lines += [f"- {item}" for item in document["does_not_establish"]]
    lines += ["", "## Verification", "",
              "`manifest.json` records the sha256 of every file and the ledger head "
              "these were built from. Every row cites an observation identity that "
              "resolves in the operator's ledger. Cryptographic integrity of the "
              "corpus is not a claim that a counterparty's statement is true.", ""]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Build a comparative snapshot asset.")
    parser.add_argument("--out", required=True)
    parser.add_argument("--domain", action="append", default=None,
                        help="restrict to these counterparties (repeatable)")
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    ledger = Ledger()
    try:
        document = comparison.compare(ledger, args.domain)
    finally:
        ledger.close()
    document["generated_at"] = config.utcnow()
    (out / "comparison.json").write_text(
        json.dumps(document, indent=1, sort_keys=True, ensure_ascii=False) + "\n")
    (out / "comparison.md").write_text(render_markdown(document))
    files = []
    for name in ("comparison.json", "comparison.md"):
        path = out / name
        files.append({"path": name, "sha256": sha256_file(path), "size": path.stat().st_size})
    manifest = {
        "format": "estcheck-comparison-manifest", "format_version": 1,
        "kind": comparison.SNAPSHOT,
        "ledger_id": document["ledger_id"], "corpus_head": document["corpus_head"],
        "generated_at": document["generated_at"],
        "observation_window": document["observation_window"],
        "counts": document["counts"],
        "files": files,
        "verification": ("recompute sha256 for each file and compare with this manifest; "
                         "corpus_head.head_hash is the last record the build could see, "
                         "and corpus_head.chain_head its position in the ledger"),
        "snapshot_not_monitoring": (
            "this asset describes an observation window and does not update; a "
            "monitoring product would be a different offer with different evidence"),
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n")
    print(json.dumps({"out": str(out),
                      "counterparties": document["counts"]["counterparties_in_table"],
                      "observed": document["counts"]["counterparties_observed"],
                      "files": len(files),
                      "corpus_head": document["corpus_head"]}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
