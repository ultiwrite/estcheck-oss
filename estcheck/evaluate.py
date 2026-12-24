import json
import os
import tempfile
from pathlib import Path

from . import config, engine, sources
from .ledger import Ledger


def _sr(source, payload, ok=True, status=200, neg=None):
    r = sources.SourceResult(source, ok=ok, payload=payload, fetch_method="fixture", http_status=status)
    if neg:
        r.negative_evidence = neg
    return r


def run_case(case, ledger):
    from unittest import mock
    domain = case["domain"]
    src = case["sources"]
    patches = [
        mock.patch.object(sources, "rdap", lambda d: _sr("rdap", src.get("rdap", {"events": {}}), ok=src.get("rdap_ok", True))),
        mock.patch.object(sources, "crtsh", lambda d: _sr("crtsh", src.get("crtsh", {"cert_count": 1, "first_cert": {"not_before": "2020-01-01", "issuer": "LE", "common_name": d}, "issuers": ["LE"]}), ok=src.get("crtsh_ok", True))),
        mock.patch.object(sources, "fetch_site", lambda d, fetcher=None: _sr("site", {"domain": d, "url": "https://" + d, "status": 200, "content": src.get("site_html", "")} if src.get("site_ok", True) else {"error": "unavailable"}, ok=src.get("site_ok", True), status=200 if src.get("site_ok", True) else 403)),
        mock.patch.object(sources, "cfpb_complaints", lambda c, d: _sr("cfpb", {"company": c, "count": 0}, ok=src.get("cfpb_ok", True), status=200 if src.get("cfpb_ok", True) else 404)),
        mock.patch.object(sources, "fdic_bankfind", lambda n: _sr("fdic", src.get("fdic", {"query": n, "found": False, "matches": []}), ok=True)),
        mock.patch.object(sources, "wayback_latest", lambda d: _sr("wayback", {"domain": d, "snapshot": None, "queried": [d]}, ok=True, neg={"source": "wayback", "search_terms": [d], "date_range": "test", "coverage_note": "mocked"})),
    ]
    observation_year = case.get("observation_year")
    if observation_year is not None:
        from estcheck import verdict as verdict_mod
        original = verdict_mod.founding_year_signal
        patches.append(mock.patch.object(
            verdict_mod, "founding_year_signal",
            lambda claimed, registered, registry=None, current_year=None:
            original(claimed, registered, registry, current_year or observation_year)))
    for p in patches:
        p.start()
    try:
        v = engine.observe_domain(ledger, domain)
    finally:
        for p in patches:
            p.stop()
    return v


def evaluate(corpus_path: Path, tmp_root=None) -> dict:
    cases = json.loads(Path(corpus_path).read_text())
    results = []
    for case in cases:
        tmp = tempfile.TemporaryDirectory()
        old = config.DEFAULT_HOME
        config.DEFAULT_HOME = Path(tmp.name)
        try:
            ledger = Ledger(db_path=Path(tmp.name) / "l.db")
            try:
                v = run_case(case, ledger)
            finally:
                ledger.close()
        finally:
            config.DEFAULT_HOME = old
            tmp.cleanup()
        expected = case["expected_verdict"]
        actual = v["verdict"]
        results.append({
            "id": case["id"], "label": case["label"], "category": case.get("category", "uncategorized"),
            "provenance": case.get("provenance", "unknown"),
            "expected": expected, "actual": actual,
            "pass": actual == expected,
            "material_flags": v["material_flags"],
            "unverified_count": len(v["unverified"]),
            "churn_events": v["churn_event_count"],
        })
    total = len(results)
    passed = sum(1 for r in results if r["pass"])
    suspicious = [r for r in results if r["label"] == "suspicious"]
    tp = sum(1 for r in suspicious if r["actual"] == config.VERDICT_INCOHERENT)
    fn = sum(1 for r in suspicious if r["actual"] != config.VERDICT_INCOHERENT)
    benign = [r for r in results if r["label"] in ("legitimate", "insufficient")]
    fp = sum(1 for r in benign if r["actual"] == config.VERDICT_INCOHERENT)
    abstentions = sum(1 for r in results if r["actual"] == config.VERDICT_INSUFFICIENT)
    per_class = {}
    for r in results:
        c = per_class.setdefault(r["label"], {"n": 0, "pass": 0, "fp": 0, "fn": 0})
        c["n"] += 1
        c["pass"] += 1 if r["pass"] else 0
        if r["label"] == "suspicious" and r["actual"] != config.VERDICT_INCOHERENT:
            c["fn"] += 1
        if r["label"] != "suspicious" and r["actual"] == config.VERDICT_INCOHERENT:
            c["fp"] += 1
    provider_failure = [r for r in results if "provider-failure" in r["category"] or "provider-flap" in r["category"]]
    pf_pass = sum(1 for r in provider_failure if r["pass"])
    return {
        "corpus": str(corpus_path),
        "corpus_size": total,
        "passed": passed,
        "accuracy": round(passed / total, 4) if total else None,
        "incoherent_detection": {
            "true_positives": tp, "false_negatives": fn,
            "recall": round(tp / (tp + fn), 4) if (tp + fn) else None,
            "precision": round(tp / (tp + fp), 4) if (tp + fp) else None,
        },
        "false_positives_on_benign": fp,
        "false_positive_rate_on_benign": round(fp / len(benign), 4) if benign else None,
        "abstention_rate": round(abstentions / total, 4) if total else None,
        "per_class": per_class,
        "provider_failure_cases": {"n": len(provider_failure), "passed": pf_pass},
        "provenance_breakdown": {p: sum(1 for r in results if r["provenance"] == p) for p in {r["provenance"] for r in results}},
        "cases": results,
        "note": "synthetic labeled corpus (mocked sources); metrics are reproducible but not live-provider measurements; sample size is small and not statistically meaningful for production claims",
    }
