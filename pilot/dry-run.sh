#!/usr/bin/env bash
# Buyer-kit dry run. Fictional pages only. No network and no live merchant.
# Usage: bash pilot/dry-run.sh [output-directory]
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
if [[ $# -eq 0 ]]; then
  WORK="$(mktemp -d "${TMPDIR:-/tmp}/estcheck-dry-run.XXXXXX")"
else
  mkdir -m 700 -- "$1"
  WORK="$(cd -- "$1" && pwd)"
fi
OUT="$WORK/out"
HOME_DIR="$WORK/home"
export ESTCHECK_HOME="$HOME_DIR"
export ESTCHECK_DEMO_OUT="$OUT" ESTCHECK_DEMO_WORK="$WORK"

mkdir -p "$HOME_DIR" "$OUT"

cd "$ROOT"
echo "EstCheck website-operator dry run"
echo "Work directory: $WORK"
echo "These domains are documentation names. The page text is supplied by EstCheck. It is not a live fetch."
echo

echo "1. Issue the example portfolio"
python3 ledger.py case-batch pilot/examples/dry-run-cases.csv --out "$OUT" --example
echo

python3 - << 'PY'
import json
import os
from pathlib import Path
out = Path(os.environ["ESTCHECK_DEMO_OUT"])
manifest = json.loads((out / "manifest.json").read_text())
print("Manifest counts:", json.dumps(manifest["counts"], sort_keys=True))
print("Example flag:", manifest["example"])
order = ["UW-MATCH", "UW-DISC", "UW-ABSTAIN"]
for ref in order:
    body = json.loads((out / "cases" / ref / "receipt.json").read_text())
    site = body["evidence"]["sources"]["site"]["status"]
    registration = body["case_review"]["domain_history"]["rdap_registration"]
    print(f"{ref}: {body['verdict']} / {body['case_review']['website_operator']['status']} / site {site} / RDAP {registration}")
    if site != "EXAMPLE":
        raise SystemExit(f"{ref} was not labeled EXAMPLE")
    if registration is not None:
        raise SystemExit(f"{ref} treated example text as live RDAP")
gap = [row for row in manifest["cases"] if row["case_ref"] == "UW-GAP"][0]
if gap["status"] != "error":
    raise SystemExit("UW-GAP should be an error and should not get a receipt file")
if (out / "cases" / "UW-GAP").exists():
    raise SystemExit("UW-GAP directory should not exist")
print("UW-GAP: error, no file. Blank row skipped. Invalid domain reported.")
PY

echo
echo "2. Verify only the match case, in a clean directory, with the exported public key"
mkdir -p "$WORK/clean"
ESTCHECK_HOME="$WORK/clean" python3 ledger.py verify-receipt \
  "$OUT/cases/UW-MATCH/receipt.json" \
  --public-key "$OUT/collector_public_key.pem"
echo "Match case verified without opening the other case files."
echo "Verify the whole batch and reconcile the signed manifest against the input CSV"
ESTCHECK_HOME="$WORK/clean" python3 ledger.py verify-case-batch "$OUT" \
  --public-key "$OUT/collector_public_key.pem" \
  --cases pilot/examples/dry-run-cases.csv

echo
echo "3. A modified case reference must fail"
python3 - << 'PY'
import json
import os
from pathlib import Path
src = Path(os.environ["ESTCHECK_DEMO_OUT"]) / "cases/UW-MATCH/receipt.json"
body = json.loads(src.read_text())
body["case_review"]["case_reference"] = "UW-TAMPER"
(Path(os.environ["ESTCHECK_DEMO_WORK"]) / "tampered.json").write_text(json.dumps(body))
PY
if ESTCHECK_HOME="$WORK/clean" python3 ledger.py verify-receipt \
  "$WORK/tampered.json" \
  --public-key "$OUT/collector_public_key.pem"; then
  echo "modified case reference verified; that is a failure" >&2
  exit 1
fi
echo "modified case reference failed, as required"

echo
echo "4. Replay the same CSV. Completed cases stay; the gap stays a gap."
receipt_hash() {
  python3 -c 'import json, sys; from pathlib import Path; print(json.loads(Path(sys.argv[1]).read_text())["receipt_hash"])' \
    "$OUT/cases/UW-MATCH/receipt.json"
}
BEFORE="$(receipt_hash)"
python3 ledger.py case-batch pilot/examples/dry-run-cases.csv --out "$OUT" --example >/dev/null
AFTER="$(receipt_hash)"
if [[ "$BEFORE" != "$AFTER" ]]; then
  echo "replay replaced the match receipt" >&2
  exit 1
fi
echo "replay left UW-MATCH receipt $BEFORE in place"

echo
echo "5. A different operator for UW-MATCH is a conflict and does not replace the file"
cat > "$WORK/conflict.csv" << 'CSV'
case_ref,domain,expected_operator
UW-MATCH,match.example,Other Merchant LLC
CSV
python3 ledger.py case-batch "$WORK/conflict.csv" --out "$WORK/conflict-out" --example
python3 -c 'import json, sys; from pathlib import Path; assert json.loads(Path(sys.argv[1]).read_text())["counts"] == {"conflict": 1}' \
  "$WORK/conflict-out/manifest.json"
CONFLICT="$(receipt_hash)"
if [[ "$BEFORE" != "$CONFLICT" ]]; then
  echo "conflict replaced the match receipt" >&2
  exit 1
fi
echo "conflict left the original file in place"

echo
echo
echo "6. Reopen a buyer decision after new evidence arrives"
receipt_id() {
  python3 -c 'import json, sys; from pathlib import Path; print(json.loads(Path(sys.argv[1]).read_text())["receipt_id"])' "$1"
}
ORIGINAL="$(receipt_id "$OUT/cases/UW-DISC/receipt.json")"
OTHER="$(receipt_id "$OUT/cases/UW-MATCH/receipt.json")"
CASE="UW-DISC"
python3 ledger.py case-control "$CASE" attach --actor demo-analyst --receipt-id "$ORIGINAL" >/dev/null
python3 ledger.py case-control "$CASE" escalate --actor demo-analyst --owner merchant-risk \
  --reason "Confirm settlement authority and keep the buyer decision in the case file." >/dev/null
python3 ledger.py case-control "$CASE" disposition --actor demo-reviewer \
  --receipt-id "$ORIGINAL" --disposition hold >/dev/null
python3 ledger.py case-control UW-MATCH attach --actor unrelated-analyst --receipt-id "$OTHER" >/dev/null

# Change only the supplied fictional page. The issuer deliberately uses example mode.
REPLACEMENT="$(python3 - << 'PY'
from estcheck.examples import PAGES
from estcheck.ledger import Ledger
from estcheck.receipt import issue_receipt

ledger = Ledger()
try:
    PAGES["disc.example"] = "<p>This website is operated by Example Services LLC.</p>"
    print(issue_receipt(ledger, "disc.example", case_ref="UW-DISC",
                        expected_operator="Example Services LLC", example=True)["receipt_id"])
finally:
    ledger.close()
PY
)"
python3 ledger.py case-control "$CASE" attach --actor demo-analyst --receipt-id "$REPLACEMENT" >/dev/null
python3 ledger.py case-control "$CASE" export --out "$WORK/buyer-archive" >/dev/null
# Use the key retained from issuance, not the copy bundled with the archive.
ESTCHECK_HOME="$WORK/clean" python3 ledger.py case-control "$CASE" replay \
  --bundle "$WORK/buyer-archive" --public-key "$OUT/collector_public_key.pem" > "$WORK/buyer-replay.json"

python3 - "$ORIGINAL" "$REPLACEMENT" << 'PY'
import json
import os
import sys
from pathlib import Path

work = Path(os.environ["ESTCHECK_DEMO_WORK"])
original_id, replacement_id = sys.argv[1:]
archive = work / "buyer-archive"
original = json.loads((work / "out/cases/UW-DISC/receipt.json").read_text())
current = json.loads((archive / "receipt.json").read_text())
events = json.loads((archive / "case-events.json").read_text())
replay = json.loads((work / "buyer-replay.json").read_text())
assert original_id != replacement_id
assert current["receipt_id"] == replacement_id
assert original["verdict"] == "REVIEW REQUIRED"
assert current["verdict"] == "NAME CHECK COMPLETE"
assert current["evidence"]["sources"]["site"]["status"] == "EXAMPLE"
assert events["prior_receipts"] == [original]
assert {row["case_ref"] for row in events["events"]} == {"UW-DISC"}
assert replay["ok"] and not replay["check_accepted"]
assert replay["decision_status"] == "awaiting_review" and replay["disposition"] is None
assert replay["review_owner"] == "merchant-risk"
assert "settlement authority" in replay["escalation_reason"]
decision, = replay["decision_history"]
assert decision["disposition"] == "hold"
assert decision["receipt_id"] == original_id and decision["receipt_hash"] == original["receipt_hash"]
print("Buyer replay passed: earlier hold preserved; replacement awaits review; no unrelated case.")
print("The supplied page changed; settlement authority was not established.")
print("Archive:", archive)
PY

echo "Read the three summaries:"
echo "  $OUT/cases/UW-MATCH/receipt.md"
echo "  $OUT/cases/UW-DISC/receipt.md"
echo "  $OUT/cases/UW-ABSTAIN/receipt.md"
echo "The reading guide is pilot/buyer-kit/packets.md. This run is not a live observation."
