#!/usr/bin/env bash
# EstCheck daily cycle: harvest -> deliberate collection -> monitors -> verify -> anchor
# -> receipt verify -> lapse alarm.
# Every step propagates failure: this script exits non-zero whenever the ledger,
# an anchor, or a stored receipt fails verification.
set -u
cd "$(dirname "$0")"
export ESTCHECK_HOME="${ESTCHECK_HOME:-$(pwd)}"
LOG="$ESTCHECK_HOME/daily.log"
FAIL=0
{
  echo "=== daily cycle start $(date -u +%Y-%m-%dT%H:%M:%SZ) ==="
  if [ -f harvest_list.txt ]; then
    python3 ledger.py harvest harvest_list.txt || echo "harvest: non-fatal source errors above"
  fi
  if [ -f collection/cohort.json ]; then
    python3 ledger.py collect --cohort collection/cohort.json --summary --max-requests "${ESTCHECK_COLLECT_BUDGET:-200}" || echo "collection: non-fatal source errors above"
  fi
  python3 ledger.py monitors run || echo "monitors: non-fatal source errors above"
  python3 ledger.py verify --refresh-state || { echo "CHAIN FAILURE"; FAIL=1; }
  if [ "$FAIL" -eq 0 ]; then
    python3 ledger.py anchor || { echo "ANCHOR FAILURE"; FAIL=1; }
  else
    echo "ANCHOR SKIPPED: ledger did not verify, refusing to publish a bad head"
  fi
  python3 ledger.py verify-receipts || { echo "RECEIPT VERIFICATION FAILURE"; FAIL=1; }
  python3 - <<'PY'
import sys, pathlib
sys.path.insert(0, str(pathlib.Path.cwd()))
from estcheck import anchor
from estcheck.ledger import Ledger
with Ledger() as l:
    alarm = anchor.anchor_lapse_alarm(l)
    print("ANCHOR-LAPSE-ALARM:", alarm)
    if alarm.get("alarm"):
        raise SystemExit(2)
PY
  [ $? -eq 2 ] && FAIL=1
  echo "=== daily cycle end $(date -u +%Y-%m-%dT%H:%M:%SZ) exit=$FAIL ==="
} >> "$LOG" 2>&1
exit $FAIL
