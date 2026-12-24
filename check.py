#!/usr/bin/env python3
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from estcheck import engine
from estcheck.ledger import Ledger


def main():
    p = argparse.ArgumentParser(prog="check.py", description="EstCheck single-shot counterparty check")
    p.add_argument("domain")
    p.add_argument("--format", choices=["json", "markdown"], default="json")
    p.add_argument("--fixture")
    args = p.parse_args()
    with Ledger() as l:
        engine.observe_domain(l, args.domain, fetcher=None)
        v = engine.verify_domain(l, args.domain)
    if args.format == "markdown":
        t = v.get("tenure") or {}
        print(f"# EstCheck report — {v['domain']}")
        print(f"**Verdict:** {v['verdict']}")
        print(f"*({v['verdict_semantics']})*")
        print(f"**Tenure:** first observed {v.get('first_observed') or 'n/a'} · {v.get('observation_count', 0)} observations · last {v.get('latest_observed') or 'n/a'} · churn events: {v['churn_event_count']}")
        print("## Per-signal evidence")
        for s in v.get("signals", []):
            sev = f" [{s['severity']}]" if s.get("severity") else ""
            print(f"- {s.get('signal')}{sev}: {s.get('note')}")
        print("## Material flags" if v["material_flags"] else "## No material flags")
        for f in v["material_flags"]:
            print(f"- {f}")
        print("## Explicitly NOT verified")
        for u in v["unverified"]:
            print(f"- {u}")
        print("## Identity-change event history")
        for e in v.get("churn_events", []) if isinstance(v.get("churn_events"), list) else []:
            print(f"- {e.get('detected_at')} {e.get('event_type')} [{e.get('severity')}]")
        if not v.get("churn_events"):
            print("- none recorded")
        print("## Evidence references (record hashes)")
        for k, s in (v.get("sources") or {}).items():
            print(f"- {k}: {s.get('record_hash', '')[:16]}… observed {s.get('observed_at')} via {s.get('fetch_method')} (HTTP {s.get('http_status')}, {s.get('provenance_class')}, outcome {s.get('observation_outcome')})")
        evidence = v.get("evidence") or {}
        print("## Evidence authentication")
        print(f"- cited records authenticated: {bool(evidence.get('all_cited_authenticated'))}")
        if evidence.get("unsigned_sources"):
            print(f"- unauthenticated sources: {', '.join(evidence['unsigned_sources'])}")
        if evidence.get("invalid_signature_sources"):
            print(f"- sources with an invalid signature: {', '.join(evidence['invalid_signature_sources'])}")
        print("## Time semantics")
        print(f"- T1 observation: first {v.get('first_observed') or 'n/a'}, latest {v.get('latest_observed') or 'n/a'}")
        print("- T2 issuance: this report is a new assessment; it is not the observation time")
    else:
        print(json.dumps(v, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
