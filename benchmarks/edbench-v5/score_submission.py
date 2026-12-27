#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Zero-import stdlib scorer for EDBench v5.0 (runs under python3 -I)."""
import json, sys
from pathlib import Path

def main():
    if len(sys.argv) != 3:
        print("Usage: python3 -I score_submission.py <sealed_labels.json> <predictions.json>")
        return 2
    labels = json.loads(Path(sys.argv[1]).read_text())
    preds = json.loads(Path(sys.argv[2]).read_text())
    tot = len(labels)
    ok = sum(1 for k, v in labels.items() if preds.get(k) == v["gold"]["label"])
    print(json.dumps({"exact_correct": ok, "total": tot, "accuracy": round(ok / tot, 6) if tot else 0.0}, indent=2))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
