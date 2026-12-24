import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from estcheck import config, engine
from estcheck.ledger import Ledger


def run_validation(cases_file: Path, ledger_dir: Path | None = None, fixture_dir: Path | None = None) -> dict:
    cases = json.loads(Path(cases_file).read_text())
    results = []
    for case in cases:
        domain = case["domain"]
        home = Path(ledger_dir) if ledger_dir else config.home()
        with Ledger(db_path=home / config.DB_NAME) as l:
            v = engine.verify_domain(l, domain)
            flagged = [s["note"] for s in v["signals"] if s.get("severity") == config.SEVERITY_MATERIAL]
            results.append({
                "domain": domain,
                "expected": case.get("expected_flag"),
                "verdict": v["verdict"],
                "material_flags": flagged,
                "churn_events": v["churn_event_count"],
                "matched_expectation": bool(flagged) == bool(case.get("expected_flag")),
            })
    return {
        "cases": results,
        "passed": sum(1 for r in results if r["matched_expectation"]),
        "total": len(results),
        "note": "minimal demo-scale harness; full retrospective validation program is demand-gated",
    }
