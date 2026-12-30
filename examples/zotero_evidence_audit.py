#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Audit a Zotero / BibTeX / RIS export for retraction status and dependency lineage."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from estcheck.aletheia.aletheia_ii.workflows import _check_doi_offline_or_live

DOI_RE = re.compile(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)\b")


def extract_dois(text: str) -> list[str]:
    seen: list[str] = []
    for m in DOI_RE.finditer(text):
        d = m.group(1).rstrip(".,;)}]").lower()
        if d not in seen:
            seen.append(d)
    return seen


def main() -> int:
    ap = argparse.ArgumentParser(description="Audit DOIs in a BibTeX/RIS/Zotero JSON export via EstCheck.")
    ap.add_argument("input_file", help="Path to .bib, .ris, .txt, or Zotero CSL-JSON export")
    ap.add_argument("--offline", action="store_true", help="Check only bundled EstCheck local cache")
    ap.add_argument("--out", default="", help="Optional output JSON report path")
    args = ap.parse_args()

    raw = Path(args.input_file).read_text(encoding="utf-8", errors="replace")
    dois = extract_dois(raw)
    results = [_check_doi_offline_or_live(d, offline=args.offline) for d in dois]
    report = {
        "input_file": args.input_file,
        "dois_found": len(dois),
        "flagged_retracted": sum(1 for r in results if r.get("status") == "retracted" or r.get("is_retracted")),
        "not_checked": sum(1 for r in results if r.get("status") == "not_checked"),
        "in_reconstructed_meta_analyses": sum(1 for r in results if r.get("found_in_local_reconstructions")),
        "results": results,
    }
    txt = json.dumps(report, indent=2)
    if args.out:
        Path(args.out).write_text(txt, encoding="utf-8")
    else:
        print(txt)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
