#!/usr/bin/env python3
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from estcheck import anchor as anchor_mod
from estcheck import config, engine, entities, evidence, outcomes, sources, trust
from estcheck.case_batch import run_case_batch
from estcheck.ledger import Ledger


def _exit(result: dict, code: int | None = None) -> None:
    _print(result)
    raise SystemExit(code if code is not None else trust.exit_code_for(result))


def _print(obj):
    print(json.dumps(obj, indent=2, ensure_ascii=False))


def _run_observe(l, domain, fixture):
    if fixture:
        from unittest import mock
        from estcheck import sources
        fx = Path(fixture)

        def fixture_fetch(url, fetcher=None):
            name = url.replace("https://", "").replace("/", "_") + ".html"
            p = fx / name
            if p.exists():
                return sources.SourceResult("site", payload={"domain": url.replace("https://", ""), "url": url, "status": 200, "content": p.read_text()}, fetch_method="fixture", http_status=200)
            return sources.SourceResult("site", ok=False, error="no fixture")
        with mock.patch.object(sources, "fetch_site", fixture_fetch):
            return engine.observe_domain(l, domain)
    return engine.observe_domain(l, domain)


def cmd_observe(args):
    with Ledger() as l:
        _print(_run_observe(l, args.domain, args.fixture))


def _fixture_fetcher(fixture_dir):
    if not fixture_dir:
        return None
    import requests
    fx = Path(fixture_dir)

    def fetch(url):
        name = url.replace("https://", "").replace("/", "_") + ".html"
        p = fx / name
        if p.exists():
            class R:
                status_code = 200
                def __init__(self, text, u):
                    self.text = text
                    self.url = u
            return R(p.read_text(), url)
        raise requests.HTTPError(f"no fixture for {url}")
    return fetch


def cmd_verify(args):
    with Ledger() as l:
        pub = Path(args.public_key).read_text() if args.public_key else None
        try:
            result = l.verify_chain(public_key_pem=pub, check_anchors=not args.no_anchors)
        except (ValueError, TypeError) as exc:
            _exit({"ok": False, "status": trust.STATUS_MISSING_TRUST,
                   "reason": f"invalid public key material: {exc}"}, trust.EXIT_TRUST)
        if args.refresh_state:
            l.integrity_state(refresh=True)
        _exit(result)


def cmd_anchor(args):
    with Ledger() as l:
        state = l.verify_chain()
        if not state.get("ok"):
            _exit({"ok": False, "status": trust.STATUS_INTEGRITY_FAILURE,
                   "reason": "refusing to anchor a ledger that does not verify",
                   "verification": state}, trust.EXIT_INTEGRITY)
        res = anchor_mod.publish_anchor(l, repo_path=args.repo)
        _print(res)


def cmd_report(args):
    with Ledger() as l:
        v = engine.verify_domain(l, args.domain)
        if args.tenure:
            v["tenure"] = entities.tenure_report(l, args.domain)
        _print(v)


def cmd_seed(args):
    with Ledger() as l:
        for domain in args.domains:
            v = _run_observe(l, domain.strip(), args.fixture)
            print(f"{domain.strip()}: {v['verdict']} ({len(v['observations'])} observations)")


def cmd_harvest(args):
    path = Path(args.list_file)
    with Ledger() as l:
        for line in path.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            domain = line.split()[0]
            v = _run_observe(l, domain, args.fixture)
            print(f"{domain}: {v['verdict']}")


def cmd_domains(args):
    with Ledger() as l:
        rows = l.conn.execute("SELECT DISTINCT domain FROM observations ORDER BY domain").fetchall()
        for r in rows:
            print(r["domain"])


def cmd_check(args):
    with Ledger() as l:
        v = engine.verify_domain(l, args.domain)
        _print(v)


def cmd_serve(args):
    from estcheck.api import serve
    serve(host=args.host, port=args.port)


def cmd_mcp(args):
    from estcheck.mcp_server import main
    main()


def cmd_validate(args):
    from estcheck.validate import run_validation
    _print(run_validation(Path(args.cases_file), ledger_dir=args.ledger_dir, fixture_dir=args.fixture))


def cmd_dispute(args):
    with Ledger() as l:
        cid = l.add_correction(args.domain, args.claimant, args.subject, args.detail)
        _print({"correction_id": cid, "status": "pending", "note": "appended to audit trail; never a silent edit"})


def cmd_key(args):
    import secrets
    with Ledger() as l:
        key = "eck_" + secrets.token_urlsafe(24)
        l.add_api_key(key, args.label or "default", args.rate_limit)
        _print({"api_key": key, "label": args.label or "default", "rate_limit_per_minute": args.rate_limit})


def cmd_key_status(args):
    """Report whether this environment may extend history or may only verify it."""
    with Ledger() as l:
        state = l.keys.custody_state()
        priv_path, pub_path = l.keys._paths()
        payload = {
            "custody_state": state,
            "key_id": l.keys.key_id() if state != "absent" else None,
            "public_key_path": str(pub_path) if pub_path.exists() else None,
            "private_key_present": priv_path.exists(),
            "keyring_size": len(l.public_keyring_document().get("public_keys") or []),
            "signing_capable": l.keys._signing_capable(),
            "note": ("a restored environment holds public keys only and must report "
                     "verify_only; it must not acquire authority to issue new signed records"),
        }
    _print(payload)


def cmd_key_activate(args):
    with Ledger() as l:
        result = l.activate_signing(args.authorization)
    _exit(result, 0 if result.get("ok") else trust.EXIT_TRUST)


def cmd_key_revoke(args):
    with Ledger() as l:
        revoked = l.revoke_api_key(args.key)
        _print({"key": args.key[:12] + "...", "revoked": revoked})


def cmd_key_rotate(args):
    from estcheck import anchor as _anchor
    with Ledger() as l:
        rot = l.keys.rotate()
        _anchor.log_key_rotation(config.anchor_dir() / "repo", rot)
        _print(rot)


def cmd_export(args):
    from estcheck import cleanroom
    with Ledger() as l:
        export = cleanroom.export_ledger(l, Path(args.out))
        _print({"out": args.out, "record_count": export["record_count"], "anchors": len(export["anchors"]),
                "public_keys": list(export["public_keys"].keys())})


def cmd_cleanroom_verify(args):
    from estcheck import cleanroom
    export = json.loads(Path(args.export).read_text())
    ext = {}
    for pk in args.public_key or []:
        pem = Path(pk).read_text()
        ext[trust.key_fingerprint(pem)] = pem
    published = None
    if args.anchors:
        heads_dir = Path(args.anchors) / "heads"
        published = [json.loads(p.read_text()) for p in sorted(heads_dir.glob("*.json")) if p.name != "latest.json"]
    if not ext:
        _print({"ok": False, "status": trust.STATUS_MISSING_TRUST,
                "verification_mode": trust.MODE_UNKNOWN_ISSUER,
                "reason": "supply the published public key with --public-key; "
                          "an artifact cannot establish its own issuer",
                "limitations": ["structural verification of an export proves consistency, "
                                "not who issued it"]})
        raise SystemExit(trust.EXIT_TRUST)
    result = cleanroom.verify_export(export, external_pubs=ext, published_anchors=published)
    _exit(result)


def cmd_backup(args):
    with Ledger() as l:
        _print({"dest": l.backup(Path(args.dest))})


def cmd_restore(args):
    l = Ledger()
    res = l.restore(Path(args.src), allow_rollback=args.allow_rollback)
    l.close()
    _exit(res)


def cmd_evaluate(args):
    from estcheck.evaluate import evaluate
    _print(evaluate(Path(args.corpus)))


def cmd_onboard(args):
    import csv as _csv
    from estcheck.api import valid_domain
    from estcheck import entities as _ent
    path = Path(args.csv)
    rows = list(_csv.DictReader(path.open()))
    with Ledger() as l:
        report = []
        for row in rows:
            domain = (row.get("domain") or "").lower().strip()
            if not valid_domain(domain):
                report.append({"domain": domain, "status": "rejected_invalid_domain"})
                continue
            had_tenure = bool(l.observations(domain=domain, limit=1))
            v = _run_observe(l, domain, args.fixture)
            report.append({"domain": domain, "status": "observed",
                           "tenure_before_today": had_tenure,
                           "clock_started_today": not had_tenure,
                           "verdict": v["verdict"]})
        _print({"onboarded": len([r for r in report if r["status"] == "observed"]),
                "rejected": len([r for r in report if r["status"] != "observed"]),
                "rows": report})


def cmd_alerts(args):
    from estcheck import verdict as _v
    with Ledger() as l:
        events = l.churn_events()
        alerts = []
        for e in events:
            if e["severity"] != "material":
                continue
            detail = json.loads(e["detail"])
            alerts.append({"alert_date": e["detected_at"], "domain": e["domain"],
                           "event_type": e["event_type"], "severity": e["severity"],
                           "from_observation": e["from_observation"], "to_observation": e["to_observation"],
                           "evidence_diff": detail,
                           "what_to_verify": _v.WHAT_TO_VERIFY.get(e["event_type"], "Review the evidence diff."),
                           "collection_path_change": e["event_type"] == "collection_path_change"})
        by_domain = {}
        for a in alerts:
            by_domain.setdefault(a["domain"], []).append(a)
        combined = []
        for domain, evs in by_domain.items():
            types = [e["event_type"] for e in evs]
            sev, score = _v.co_occurrence_severity(types)
            if score >= 6:
                combined.append({"domain": domain, "combined_severity": sev, "score": score,
                                 "events": types, "note": "co-occurring operator+payment+fulfillment-class changes weighted above any single change"})
        out = {"material_alerts": alerts, "co_occurring_combinations": combined}
        if args.out:
            Path(args.out).write_text(json.dumps(out, indent=2))
        _print(out)


def cmd_case_batch(args):
    out = Path(args.out)
    try:
        with Ledger() as ledger:
            manifest = run_case_batch(
                ledger, Path(args.csv), out,
                workers=args.workers,
                timeout_seconds=args.timeout_seconds,
                new_assessment=args.new_assessment,
                example=args.example,
            )
    except (OSError, ValueError, RuntimeError) as exc:
        raise SystemExit(str(exc)) from exc
    _print({"run_id": manifest["run_id"], "counts": manifest["counts"], "manifest": str(out / "manifest.json")})


def cmd_verify_case_batch(args):
    from estcheck.case_batch_verify import verify_case_batch

    require_complete = getattr(args, "require_complete", False)
    if require_complete and not args.cases:
        _print({"ok": False, "reason": "--require-complete needs the buyer's original --cases CSV"})
        raise SystemExit(2)
    result = verify_case_batch(
        Path(args.run_dir), [Path(path) for path in args.public_key],
        csv_path=Path(args.cases) if args.cases else None,
    )
    _print(result)
    if not result["ok"]:
        raise SystemExit(1)
    if require_complete and result.get("complete") is not True:
        raise SystemExit(3)


def cmd_case_control(args):
    from estcheck import case_control as cc
    try:
        if args.action == "replay":
            if not args.bundle or not args.public_key:
                raise SystemExit("replay requires --bundle and --public-key")
            result = cc.replay_archived_case(
                Path(args.bundle), Path(args.public_key).read_text(encoding="utf-8"),
                case_ref=args.case_ref,
            )
            _print(result)
            if not result["ok"]:
                raise SystemExit(1)
            return
        with Ledger() as l:
            if args.action == "show":
                _print(cc.case_state(l, args.case_ref))
                return
            if args.action == "verify":
                result = cc.verify_case_events(l)
                _print(result)
                if not result["ok"]:
                    raise SystemExit(1)
                return
            if args.action == "export":
                _print(cc.export_case(l, args.case_ref, Path(args.out)))
                return
            if not args.actor:
                raise SystemExit("--actor is required for " + args.action)
            ev = cc.record_event(
                l, args.case_ref, args.action, actor=args.actor,
                receipt_id=args.receipt_id, owner=args.owner, reason=args.reason,
                disposition=args.disposition, decided_at=args.decided_at,
            )
            _print({k: ev[k] for k in ("id", "case_ref", "action", "receipt_id", "record_hash", "event_at")})
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc


def cmd_receipt(args):
    from estcheck import receipt as rcpt
    try:
        with Ledger() as l:
            r = rcpt.issue_receipt(l, args.domain, case_ref=args.case_ref,
                                   expected_operator=args.expected_operator,
                                   allow_unauthenticated=args.allow_unauthenticated,
                                   force=args.force)
    except rcpt.IntegritySuspended as exc:
        raise SystemExit(f"refused: {exc}") from exc
    except rcpt.EvidenceNotAuthenticated as exc:
        raise SystemExit(f"refused: {exc}") from exc
    except (ValueError, RuntimeError) as exc:
        raise SystemExit(str(exc)) from exc
    if args.out:
        Path(args.out).write_text(json.dumps(r, indent=2, ensure_ascii=False), encoding="utf-8")
    if args.format == "markdown":
        print(rcpt.render_markdown(r))
    else:
        _print(r)


def cmd_verify_receipt(args):
    from estcheck import receipt as rcpt
    from estcheck.ledger import strict_loads

    try:
        text = Path(args.file).read_text(encoding="utf-8")
        pub = Path(args.public_key).read_text(encoding="utf-8") if args.public_key is not None else None
    except OSError as exc:
        _exit({"ok": False, "status": trust.STATUS_INVALID_INPUT, "reason": str(exc)},
              trust.EXIT_USAGE)
    try:
        r = strict_loads(text)
    except ValueError as exc:
        _exit({"ok": False, "status": trust.STATUS_INTEGRITY_FAILURE,
               "reason": f"receipt is not unambiguous JSON: {exc}"}, trust.EXIT_INTEGRITY)
    if pub is not None:
        result = rcpt.verify_receipt(r, public_key_pem=pub)
    else:
        with Ledger() as l:
            result = rcpt.verify_receipt(r, ledger=l)
    _exit(result)


def cmd_verify_assessments(args):
    with Ledger() as l:
        _exit(l.verify_assessments(getattr(args, "domain", None)))


def cmd_verify_receipts(args):
    with Ledger() as l:
        _exit(l.verify_receipts())


def cmd_deliveries(args):
    with Ledger() as l:
        rows = l.delivery_events(args.receipt_id)
        _print({"ok": True, "status": trust.STATUS_OK, "receipt_id": args.receipt_id,
                "events": rows,
                "note": ("delivery and retrieval are execution events about the issuer; they are "
                         "not signed and they do not establish the relying party's decision time")})


def cmd_schema_check(args):
    from estcheck.ledger import SchemaIncompatible, schema_drift
    path = config.db_path()
    if not Path(path).exists():
        _print({"ok": True, "status": "ledger_absent", "db": str(path),
                "detail": "no ledger file yet; the first write creates the current schema"})
        return
    import sqlite3
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        drift = schema_drift(conn)
    finally:
        conn.close()
    if not drift:
        _print({"ok": True, "status": "compatible", "db": str(path)})
        return
    _exit({"ok": False, "status": "schema_incompatible", "db": str(path),
           "drift": drift,
           "detail": "this build never drops or rewrites a table it does not understand; "
                     "export with the build that wrote the ledger, or start a new ledger"},
          trust.EXIT_INTEGRITY)


def cmd_anchor_commit(args):
    with Ledger() as l:
        state = l.verify_chain()
        if not state.get("ok"):
            _exit({"ok": False, "status": trust.STATUS_INTEGRITY_FAILURE,
                   "reason": "refusing to publish a commitment for a ledger that does not verify",
                   "verification": state}, trust.EXIT_INTEGRITY)
        _print({"commitment": str(anchor_mod.publish_commitment(
            l, repo_path=args.repo, export_path=args.export, scope=args.scope))})


def cmd_anchor_stamp(args):
    with Ledger() as l:
        repo = Path(args.repo) if args.repo else config.anchor_dir() / "repo"
        if args.commitment:
            path = Path(args.commitment)
        else:
            # Never stamp the mutable pointer: a token is only evidence while the
            # bytes it covers stay unchanged, and latest.json is rewritten by
            # every new anchor. Immutable commitments carry the head in the name.
            heads = sorted((p for p in (repo / "heads").glob("*.json")
                            if p.name != "latest.json"),
                           key=lambda p: p.stat().st_mtime)
            path = heads[-1] if heads else repo / "heads" / "latest.json"
        if not path.exists():
            _exit({"ok": False, "status": trust.STATUS_INVALID_INPUT,
                   "reason": f"no commitment at {path}; run anchor-commit first"},
                  trust.EXIT_USAGE)
        try:
            result = anchor_mod.timestamp_commitment(
                l, path, tsa_url=args.tsa, cafile=args.cafile, timeout=args.timeout,
                fallbacks=tuple(args.fallback or ()))
        except Exception as exc:
            _exit({"ok": False, "status": trust.STATUS_OPERATIONAL_ERROR,
                   "reason": f"timestamping failed: {type(exc).__name__}: {exc}",
                   "commitment": str(path),
                   "detail": "the commitment is published and unproven by an independent party; "
                             "do not describe it as externally timestamped"},
                  trust.EXIT_OPERATIONAL)
        _exit(result, 0 if result.get("ok") else trust.EXIT_INTEGRITY)


def cmd_migrate(args):
    with Ledger() as l:
        report = l.migration_report()
        history = l.classify_history()
        payload = {"ok": True, "status": trust.STATUS_OK, **report,
                   "history": history}
        if args.check:
            _print({**payload, "applied": []})
            return
        applied = l._migrate()
        payload["applied"] = applied["applied"]
        payload["last_migrated_at"] = l.get_meta("schema_migrated_at")
        _print(payload)


def cmd_outcome(args):
    with Ledger() as l:
        oid = l.add_outcome(args.domain, args.type, {"detail": args.detail, "source": args.source or "public_reporting"})
        _print({"outcome_id": oid, "domain": args.domain, "type": args.type})


def cmd_probe(args):
    import time as _time
    from estcheck import sources as src
    domains = [d.strip().split()[0] for d in Path(args.domains).read_text().splitlines()
               if d.strip() and not d.strip().startswith("#")] if args.domains else ["example.com"]
    with Ledger() as l:
        for domain in domains:
            for name, fn in (("rdap", src.rdap), ("crtsh", src.crtsh), ("cfpb", lambda d: src.cfpb_complaints(d, d)),
                             ("fdic", lambda d: src.fdic_bankfind(d)), ("wayback", src.wayback_latest),
                             ("site", lambda d: src.fetch_site(d))):
                t0 = _time.time()
                try:
                    r = fn(domain)
                    l.add_source_health(name, domain, r.available, r.http_status, round((_time.time() - t0) * 1000, 1),
                                        None if r.available else r.error)
                except Exception as e:
                    l.add_source_health(name, domain, False, None, round((_time.time() - t0) * 1000, 1), f"{type(e).__name__}: {e}")
        _print(l.source_health_stats(since_hours=1))




def cmd_collect(args):
    from estcheck import collection
    cohort = collection.load_cohort(args.cohort)
    budget = collection.Budget(max_requests=args.max_requests, delay=args.delay,
                               timeout=args.timeout)
    with Ledger() as l:
        result = collection.collect(l, cohort, budget=budget,
                                    limit_entities=args.limit)
    if args.out:
        Path(args.out).write_text(json.dumps(result, indent=2, ensure_ascii=False),
                                  encoding="utf-8")
    if args.outcomes:
        Path(args.outcomes).write_text(
            json.dumps({"format": "estcheck-acquisition-outcomes", "format_version": 1,
                        "run_id": result["run_id"], "cohort": result["cohort"],
                        "started_at": result["started_at"],
                        "counts": result["counts"],
                        "summary": result["outcome_summary"],
                        "outcomes": result["outcomes"]},
                       indent=2, ensure_ascii=False),
            encoding="utf-8")
    if args.summary:
        summary = {key: result[key] for key in ("run_id", "cohort", "started_at", "counts")}
        summary["outcome_summary"] = result["outcome_summary"]
        summary["outcomes_file"] = args.outcomes
        _print(summary)
    elif not args.out:
        _print(result)


def cmd_deliverable(args):
    from estcheck import deliverable
    with Ledger() as l:
        payload = deliverable.build(l, domains=args.domain or None,
                                    predicate=args.predicate)
        if args.out:
            if args.format == "jsonl":
                deliverable.write_jsonl(payload, args.out)
            else:
                Path(args.out).write_text(json.dumps(payload, indent=2, ensure_ascii=False),
                                          encoding="utf-8")
        summary = deliverable.summary(payload)
        summary["out"] = args.out
        summary["format"] = args.format
        summary["manifest"] = payload["manifest"]
        _print(summary)


def cmd_verify_deliverable(args):
    from estcheck import deliverable
    _print(deliverable.verify(args.path, Path(args.public_key).read_text(encoding="utf-8")))


def cmd_propositions(args):
    from estcheck import propositions
    with Ledger() as l:
        rows = l.propositions(args.domain, predicate=args.predicate)
        summary = propositions.summary([
            {"predicate": row["predicate"], "conditions": row["conditions"],
             "exceptions": row["exceptions"], "geography": row["geography"],
             "evidentiary_status": row["evidentiary_status"]} for row in rows])
        _print({"domain": args.domain, "predicate": args.predicate,
                "count": len(rows), "summary": summary,
                "propositions": rows[:args.limit]})


def cmd_reextract(args):
    from estcheck import reextract
    with Ledger() as l:
        report = reextract.run(l, domain=args.domain, apply=args.apply,
                               limit=args.limit, upgrade=args.upgrade)
        _print(report)


def cmd_rederive(args):
    from estcheck import reextract
    with Ledger() as l:
        _print(reextract.rederive(l, domain=args.domain, apply=args.apply,
                                  limit=args.limit))


def cmd_status(args):
    from estcheck import dashboard
    with Ledger() as l:
        report = dashboard.build(l)
        if args.out:
            Path(args.out).write_text(json.dumps(report, indent=2, ensure_ascii=False),
                                      encoding="utf-8")
        if args.text:
            print(dashboard.render_text(report))
        else:
            _print(report)


def cmd_history(args):
    with Ledger() as l:
        _print(l.history_at(args.domain, args.at or config.utcnow(),
                            since=args.since, until=args.until, surface=args.surface,
                            include_excerpt=getattr(args, "include_excerpt", False)))


def cmd_profiles(args):
    from estcheck import profiles
    _print(profiles.catalogue())


def cmd_assess(args):
    from estcheck import profiles
    with Ledger() as l:
        try:
            result = profiles.assess(l, args.domain, args.profile, at=args.at)
        except ValueError as exc:
            _exit({"ok": False, "status": trust.STATUS_INVALID_INPUT, "reason": str(exc)},
                  trust.EXIT_USAGE)
    _exit(result)


def cmd_commitments(args):
    from estcheck import commitments as commitments_mod
    if args.check:
        if not args.id:
            _exit({"ok": False, "reason": "supply a commitment id with --check"}, trust.EXIT_USAGE)
        result = commitments_mod.verify(args.id, cafile=args.cafile)
        if result.get("status") == "unknown_commitment":
            _exit(result, trust.EXIT_USAGE)
        if result.get("status") == "artifact_missing":
            _exit(result, trust.EXIT_INTEGRITY)
        _exit(result, 0 if result.get("ok") else trust.EXIT_INTEGRITY)
    _print(commitments_mod.load())


def cmd_metrics(args):
    from estcheck import metrics
    with Ledger() as l:
        _print(metrics.collect(l, receipts_file=args.receipts, custody_root=args.custody_root))


def cmd_changes(args):
    with Ledger() as l:
        rows = l.changes(domain=args.domain, since=args.since,
                         consequential=True if args.consequential else None)
    _print({"domain": args.domain, "count": len(rows), "changes": rows})


def cmd_assets(args):
    with Ledger() as l:
        summary = l.assets_summary()
        if args.runs:
            summary["collection_run_history"] = l.collection_runs(limit=args.runs)
        _print(summary)


def cmd_attest(args):
    from estcheck import attestation as att_mod
    with Ledger() as l:
        if args.action == "issue":
            scope = json.loads(Path(args.scope).read_text()) if args.scope and Path(args.scope).exists() else json.loads(args.scope or "{}")
            record = att_mod.issue(
                l, issuer=args.issuer, subject=args.subject, assertion_type=args.type,
                scope=scope, evidence_refs=args.evidence or [],
                effective_from=args.effective_from, expires_at=args.expires_at,
                supersedes=args.supersedes, correction_of=args.correction_of,
                tenant_id=args.tenant)
            _print(record)
        elif args.action == "verify":
            row = l.attestation(args.id)
            if row is None:
                raise SystemExit("unknown attestation")
            key_pem = Path(args.public_key).read_text() if args.public_key else None
            result = att_mod.verify(row, ledger=None if args.public_key else l,
                                    public_key_pem=key_pem, at=args.at)
            _print(result)
            raise SystemExit(trust.exit_code_for(result))
        elif args.action == "revoke":
            _print(att_mod.revoke(l, args.id, args.reason, at=args.at))
        elif args.action == "challenge":
            _print(att_mod.create_challenge(l, args.domain, ttl_hours=args.ttl_hours,
                                            tenant_id=args.tenant))
        elif args.action == "verify-challenge":
            result = att_mod.verify_challenge(l, args.challenge_id, args.token, at=args.at)
            _print(result)
            raise SystemExit(0 if result.get("verified") else 1)
        elif args.action == "show":
            row = l.attestation(args.id)
            _print(row if row else {"error": "unknown attestation"})
            raise SystemExit(0 if row else 1)
        elif args.action == "list":
            _print({"attestations": l.attestations(subject=args.subject,
                                                   assertion_type=args.type,
                                                   status=args.status)})
        else:
            raise SystemExit(f"unknown attestation action: {args.action}")


def cmd_policy(args):
    from estcheck import policy as policy_mod
    with Ledger() as l:
        document = json.loads(Path(args.policy).read_text())
        result = policy_mod.evaluate(l, args.domain, document, at=args.at)
        _print(result)
        raise SystemExit(0 if result["outcome"] in (
            policy_mod.OUTCOME_SATISFIED, policy_mod.OUTCOME_PARTIAL,
            policy_mod.OUTCOME_VERIFY) else 1)


def cmd_primitive(args):
    from estcheck import primitives
    with Ledger() as l:
        if args.name in (None, "list"):
            _print(primitives.CATALOGUE)
            return
        params = json.loads(args.params or "{}")
        result = primitives.run(args.name, l, **params)
        _print(result)
        raise SystemExit(0 if result["ok"] else 1)



def cmd_bundle(args):
    with Ledger() as l:
        _print(evidence.build_bundle(l, args.domain, at=args.at,
                                     history_limit=args.limit))


def cmd_outcome_record(args):
    with Ledger() as l:
        try:
            result = outcomes.submit_outcome(
                l, args.api_key, args.domain, args.type, args.detail,
                submitter=args.submitter, asserted_provenance=args.provenance,
                attestation_id=args.attestation, idempotency_key=args.idempotency_key)
        except outcomes.OutcomeConflict as exc:
            _exit({"ok": False, "status": "conflict", "reason": str(exc),
                   "existing_outcome_id": exc.existing_id}, trust.EXIT_INTEGRITY)
        _print(result)


def cmd_outcome_list(args):
    with Ledger() as l:
        _print({"schema_version": 1, "public_only": args.public,
                "outcomes": outcomes.list_outcomes(l, args.subject,
                                                   public_only=args.public)})


def cmd_outcome_event(args):
    with Ledger() as l:
        _print(outcomes.record_outcome_event(l, args.outcome_id, args.event,
                                             api_key=args.api_key, actor=args.actor,
                                             attestation_id=args.attestation))


def cmd_monitors(args):
    from estcheck import collection
    with Ledger() as l:
        if args.action == "create":
            import json as _json
            surfaces = args.surfaces.split(",") if args.surfaces else ["terms", "privacy"]
            policy_doc = _json.loads(Path(args.policy).read_text()) if args.policy else None
            _print(l.create_monitor(args.tenant, args.domain, surfaces, policy_doc))
        elif args.action == "list":
            _print({"monitors": l.monitors(args.tenant)})
        elif args.action == "run":
            _print(collection.run_monitors(l, tenant_id=args.tenant))
        elif args.action == "events":
            _print({"monitor_id": args.id, "events": l.monitor_events(args.id)})
        else:
            raise SystemExit(f"unknown monitors action: {args.action}")



def _custody_backend(args):
    """Pick a backend from configuration, so activation is a command, not a patch."""
    import os
    from estcheck import custody
    backend = getattr(args, "backend", None) or os.environ.get("ESTCHECK_CUSTODY_BACKEND")
    write_template = (getattr(args, "write_url", None)
                      or os.environ.get("ESTCHECK_CUSTODY_WRITE_URL"))
    read_template = (getattr(args, "read_url", None)
                     or os.environ.get("ESTCHECK_CUSTODY_READ_URL"))
    if backend == "http" or (write_template and read_template):
        if not (write_template and read_template):
            raise SystemExit(
                "the http backend needs both a write and a read URL template, for example"
                " --write-url 'https://host/estcheck-custody/{key}?sig=...'"
                " --read-url 'https://host/estcheck-custody/{key}' (or set"
                " ESTCHECK_CUSTODY_WRITE_URL / ESTCHECK_CUSTODY_READ_URL)")
        return custody.HTTPSObjectBackend(
            write_url=lambda key: write_template.replace("{key}", key),
            read_url=lambda key: read_template.replace("{key}", key))
    if getattr(args, "root", None):
        return custody.LocalDirectoryBackend(args.root)
    raise SystemExit("supply --root <directory> for a local volume, or an http backend"
                     " with --write-url and --read-url")




def cmd_custody(args):
    from estcheck import custody
    if not args.set_id and args.paths and args.action in ("verify", "restore"):
        args.set_id = args.paths[0]
    if args.action == "inventory":
        pem = Path(args.public_key).read_text() if args.public_key else None
        heads = getattr(args, "heads_dir", None)
        _exit(custody.inventory(args.paths, public_key_pem=pem, heads_dir=heads))
    backend = _custody_backend(args)
    if args.action == "export":
        with Ledger() as l:
            result = custody.write_set(l, backend, encrypt_with=args.encrypt_key,
                                       notes=args.note, retain=args.retain)
        _exit(result)
    if args.action == "list":
        _exit({"backend": backend.describe(), "sets": custody.list_sets(backend)})
    if args.action == "verify":
        pem = Path(args.public_key).read_text() if args.public_key else None
        result = custody.verify_set(backend, args.set_id, public_key_pem=pem,
                                    encryption=args.encrypt_key)
        _exit(result, 0 if result["ok"] else trust.EXIT_INTEGRITY)
    if args.action == "restore":
        pem = Path(args.public_key).read_text() if args.public_key else None
        result = custody.restore_set(backend, args.set_id, args.dest, public_key_pem=pem,
                                     encryption=args.encrypt_key)
        _exit(result, 0 if result["ok"] else trust.EXIT_INTEGRITY)
    if args.action == "prune":
        _exit(custody.prune(backend, keep=args.keep, dry_run=not args.apply))
    raise SystemExit(f"unknown custody action: {args.action}")




def cmd_corpus(args):
    from estcheck import corpus
    if args.action == "export":
        with Ledger() as l:
            result = corpus.export_corpus(l, args.dir, include_content=not args.digests_only)
        _print({key: result[key] for key in ("directory", "key_id", "statement_digest")})
        _print(result["manifest"])
    elif args.action == "verify":
        key_pem = Path(args.public_key).read_text() if args.public_key else None
        result = corpus.verify_corpus(args.dir, public_key_pem=key_pem,
                                      expected_head=args.expected_head)
        _print(result)
        raise SystemExit(0 if result["ok"] else 1)
    elif args.action == "restore":
        key_pem = Path(args.public_key).read_text() if args.public_key else None
        result = corpus.restore_corpus(args.dir, args.dest, public_key_pem=key_pem)
        _print(result)
        raise SystemExit(0 if result["ok"] else 1)
    else:
        raise SystemExit(f"unknown corpus action: {args.action}")



def cmd_quality(args):
    from estcheck import quality
    with Ledger() as l:
        report = quality.report(l, now=args.at)
        if args.out:
            Path(args.out).write_text(json.dumps(report, indent=2, ensure_ascii=False),
                                      encoding="utf-8")
        _print(report)


def cmd_schedule(args):
    from estcheck import cadence, collection
    cohort = collection.load_cohort(args.cohort)
    with Ledger() as l:
        plan = cadence.plan(l, cohort, now=args.at, max_items=args.max_items)
        if args.out:
            Path(args.out).write_text(json.dumps(plan, indent=2, ensure_ascii=False),
                                      encoding="utf-8")
        if args.cohort_out:
            by_domain = {entity["domain"]: entity for entity in cohort["entities"]}
            derived = []
            for item in plan["due"]:
                entity = by_domain.get(item["domain"])
                if entity is None:
                    continue
                entry = {key: value for key, value in entity.items() if key != "surfaces"}
                entry["surfaces"] = [item["surface_type"]]
                entry["max_surfaces"] = 1
                existing = next((e for e in derived if e["domain"] == entry["domain"]), None)
                if existing is None:
                    derived.append(entry)
                elif item["surface_type"] not in existing["surfaces"]:
                    existing["surfaces"].append(item["surface_type"])
                    existing["max_surfaces"] = len(existing["surfaces"])
            payload = {"name": f"{cohort.get('name') or 'cohort'}-due",
                       "derived_from": cohort.get("name"),
                       "as_of": plan["as_of"],
                       "selection": "surfaces the cadence planner reported due; not a new cohort",
                       "entities": derived}
            Path(args.cohort_out).write_text(json.dumps(payload, indent=2, ensure_ascii=False),
                                             encoding="utf-8")
        _print({key: plan[key] for key in ("as_of", "cohort", "due_count",
                                          "deferred_count", "truncated")})


def main():
    p = argparse.ArgumentParser(prog="ledger.py", description="EstCheck observation ledger CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, fn, help_text):
        sp = sub.add_parser(name, help=help_text)
        sp.set_defaults(fn=fn)
        return sp

    sp = add("observe", cmd_observe, "observe a domain across all sources"); sp.add_argument("domain"); sp.add_argument("--fixture")
    sp = add("verify", cmd_verify, "verify hash chain integrity"); sp.add_argument("--public-key")
    sp.add_argument("--no-anchors", action="store_true", help="skip anchor cross-checks")
    sp.add_argument("--refresh-state", action="store_true", help="refresh the cached integrity state")
    sp = add("anchor", cmd_anchor, "publish daily chain head anchor"); sp.add_argument("--repo")
    sp = add("report", cmd_report, "verdict report for a domain"); sp.add_argument("domain"); sp.add_argument("--tenure", action="store_true")
    sp = add("seed", cmd_seed, "seed domains"); sp.add_argument("domains", nargs="+"); sp.add_argument("--fixture")
    sp = add("harvest", cmd_harvest, "observe all domains in a list file"); sp.add_argument("list_file"); sp.add_argument("--fixture")
    sp = add("domains", cmd_domains, "list observed domains")
    sp = add("check", cmd_check, "single-shot check of stored observations"); sp.add_argument("domain")
    sp = add("serve", cmd_serve, "run the API + site server"); sp.add_argument("--host", default="127.0.0.1"); sp.add_argument("--port", type=int, default=8080)
    sp = add("mcp", cmd_mcp, "run the MCP server (stdio)")
    sp = add("validate", cmd_validate, "run retrospective validation cases"); sp.add_argument("cases_file"); sp.add_argument("--ledger-dir"); sp.add_argument("--fixture")
    sp = add("dispute", cmd_dispute, "append a correction/dispute record"); sp.add_argument("domain"); sp.add_argument("claimant"); sp.add_argument("subject"); sp.add_argument("detail")
    sp = add("key", cmd_key, "issue an API key"); sp.add_argument("--label"); sp.add_argument("--rate-limit", type=int, default=60)
    sp = add("key-status", cmd_key_status, "report key custody state")
    sp = add("key-activate", cmd_key_activate,
              "record the transition from verify-only to operational signing")
    sp.add_argument("authorization", help="who authorised operational signing, and why")
    sp = add("key-revoke", cmd_key_revoke, "revoke an API key"); sp.add_argument("key")
    sp = add("key-rotate", cmd_key_rotate, "rotate the collector signing key (old pub archived)")
    sp = add("export", cmd_export, "export evidence ledger to JSON (no private key)"); sp.add_argument("--out", default="evidence-export.json")
    sp = add("cleanroom-verify", cmd_cleanroom_verify, "verify an export using only published public keys"); sp.add_argument("export"); sp.add_argument("--public-key", action="append"); sp.add_argument("--anchors")
    sp = add("backup", cmd_backup, "backup ledger.db"); sp.add_argument("--dest", default="backups/ledger-backup.db")
    sp = add("restore", cmd_restore, "restore ledger.db from backup and verify chain"); sp.add_argument("--src", required=True)
    sp.add_argument("--allow-rollback", action="store_true",
                    help="authorise restoring a state older than the current ledger (recorded as a rollback)")
    sp = add("probe", cmd_probe, "probe live source reliability"); sp.add_argument("--domains")
    sp = add("evaluate", cmd_evaluate, "run verdict evaluation corpus"); sp.add_argument("--corpus", default="fixtures/verdict_corpus.json")
    sp = add("onboard", cmd_onboard, "onboard a buyer watchlist CSV (verify + observe same run)"); sp.add_argument("csv"); sp.add_argument("--fixture")
    sp = add("alerts", cmd_alerts, "emit dated material identity-change alerts"); sp.add_argument("--out")
    sp = add("outcome", cmd_outcome, "log a public adverse/fulfillment outcome against a domain"); sp.add_argument("domain"); sp.add_argument("type"); sp.add_argument("detail"); sp.add_argument("--source")
    sp = add("verify-assessments", cmd_verify_assessments, "verify the append-only assessment chain"); sp.add_argument("--domain", default=None)
    sp = add("verify-receipts", cmd_verify_receipts, "verify every stored receipt against its signing key")
    sp = add("deliveries", cmd_deliveries, "show the issuer's delivery and retrieval events for a receipt")
    sp.add_argument("receipt_id")
    sp = add("migrate", cmd_migrate, "report or apply additive schema migrations"); sp.add_argument("--check", action="store_true")
    sp = add("schema-check", cmd_schema_check, "diagnose a stored ledger this build cannot read")
    sp = add("anchor-commit", cmd_anchor_commit, "publish a signed ledger commitment for external timestamping")
    sp.add_argument("--repo")
    sp.add_argument("--export", help="bind the commitment to a published export file")
    sp.add_argument("--scope", default="operator_ledger")
    sp = add("anchor-stamp", cmd_anchor_stamp, "timestamp a published commitment with an RFC 3161 authority")
    sp.add_argument("--commitment")
    sp.add_argument("--repo")
    sp.add_argument("--tsa", default=None, help="timestamp authority URL")
    sp.add_argument("--fallback", action="append", help="additional authority URL to try")
    sp.add_argument("--cafile", default=None, help="trust store the operator verifies the token against")
    sp.add_argument("--timeout", type=int, default=20)
    sp = add("case-control", cmd_case_control, "record the buyer's case control: attach a signed receipt, escalate, disposition, show, verify, export, replay")
    sp.add_argument("case_ref")
    sp.add_argument("action", choices=["attach", "escalate", "disposition", "show", "verify", "export", "replay"])
    sp.add_argument("--receipt-id")
    sp.add_argument("--actor")
    sp.add_argument("--owner")
    sp.add_argument("--reason")
    sp.add_argument("--disposition")
    sp.add_argument("--decided-at")
    sp.add_argument("--out")
    sp.add_argument("--bundle", help="archived case directory for replay")
    sp.add_argument("--public-key", help="trusted Ed25519 public key for replay")
    sp = add("case-batch", cmd_case_batch, "issue website-operator receipts from a CSV with columns case_ref,domain,expected_operator")
    sp.description = "CSV columns: case_ref,domain,expected_operator. Writes manifest.json, one directory per completed case, and collector_public_key.pem."
    sp.add_argument("csv")
    sp.add_argument("--out", required=True)
    sp.add_argument("--workers", type=int, default=1)
    sp.add_argument("--timeout-seconds", type=float, default=120)
    sp.add_argument("--new-assessment", action="store_true")
    sp.add_argument("--example", action="store_true", help="use supplied fictional pages for the dry run")
    sp = add("verify-case-batch", cmd_verify_case_batch, "verify a signed case run offline")
    sp.add_argument("run_dir")
    sp.add_argument("--public-key", action="append", required=True, help="trusted Ed25519 PEM, repeat for rotated keys")
    sp.add_argument("--cases", help="original CSV to check against every signed input row")
    sp.add_argument("--require-complete", action="store_true", help="require original --cases CSV and no unresolved rows; exit 3 for a valid but incomplete run")
    sp = add("receipt", cmd_receipt, "issue a signed Counterparty Evidence Receipt for a domain"); sp.add_argument("domain"); sp.add_argument("--out"); sp.add_argument("--format", choices=["json", "markdown"], default="json")
    sp.add_argument("--case-ref")
    sp.add_argument("--expected-operator")
    sp.add_argument("--allow-unauthenticated", action="store_true",
                    help="diagnostic only: issue over evidence that is not authenticated")
    sp.add_argument("--force", action="store_true",
                    help="record an integrity override on the receipt (audited)")
    sp = add("verify-receipt", cmd_verify_receipt, "verify a signed evidence receipt (keyring or published public key)"); sp.add_argument("file"); sp.add_argument("--public-key")


    sp = add("collect", cmd_collect, "deliberate historical collection over a cohort")
    sp.add_argument("--cohort", default="collection/cohort.json")
    sp.add_argument("--limit", type=int, default=None)
    sp.add_argument("--max-requests", type=int, default=120)
    sp.add_argument("--delay", type=float, default=0.25)
    sp.add_argument("--timeout", type=int, default=10)
    sp.add_argument("--out")
    sp.add_argument("--outcomes", help="write one bounded record per selected entity")
    sp.add_argument("--summary", action="store_true")
    sp = add("deliverable", cmd_deliverable,
             "build a signed, purchasable proposition deliverable from the corpus")
    sp.add_argument("--domain", action="append",
                    help="limit to a domain; repeat for several; omit for the whole corpus")
    sp.add_argument("--predicate")
    sp.add_argument("--format", choices=("json", "jsonl"), default="jsonl")
    sp.add_argument("--out")
    sp = add("verify-deliverable", cmd_verify_deliverable,
             "verify a delivered file against its manifest and a public key")
    sp.add_argument("path")
    sp.add_argument("--public-key", required=True)
    sp = add("propositions", cmd_propositions,
             "commercial propositions observed for an entity")
    sp.add_argument("domain", nargs="?")
    sp.add_argument("--predicate")
    sp.add_argument("--limit", type=int, default=50)
    sp = add("rederive", cmd_rederive,
             "render retained legacy bodies into readable representations (no acquisition)")
    sp.add_argument("--domain")
    sp.add_argument("--limit", type=int)
    sp.add_argument("--apply", action="store_true")
    sp = add("reextract", cmd_reextract,
             "extract propositions from already-retained observations without rewriting them")
    sp.add_argument("--domain")
    sp.add_argument("--limit", type=int)
    sp.add_argument("--apply", action="store_true",
                    help="store the extracted propositions; without this the pass only reports")
    sp.add_argument("--upgrade", action="store_true",
                    help="also re-extract observations whose interpretation is an older version")
    sp = add("status", cmd_status, "operational status: accumulation, quality, operations, commercial")
    sp.add_argument("--text", action="store_true", help="human-readable rather than JSON")
    sp.add_argument("--out")
    sp = add("history", cmd_history, "what had been recorded for a domain by an instant")
    sp.add_argument("domain")
    sp.add_argument("--at")
    sp.add_argument("--since")
    sp.add_argument("--until")
    sp.add_argument("--surface")
    sp.add_argument("--include-excerpt", action="store_true",
                    help="include retained page text; withheld by default")
    sp = add("profiles", cmd_profiles, "list commercial action profiles")
    sp = add("assess", cmd_assess, "assess a domain against one commercial action profile")
    sp.add_argument("domain"); sp.add_argument("profile"); sp.add_argument("--at")
    sp = add("commitments", cmd_commitments, "list published commitments or verify one")
    sp.add_argument("--id"); sp.add_argument("--check", action="store_true")
    sp.add_argument("--cafile")
    sp = add("metrics", cmd_metrics, "operational metrics derived from actual records")
    sp.add_argument("--receipts", help="execution receipt log (JSONL)")
    sp.add_argument("--custody-root", help="custody volume to count sets in")
    sp = add("changes", cmd_changes, "commercial change history for a domain")
    sp.add_argument("domain")
    sp.add_argument("--since")
    sp.add_argument("--consequential", action="store_true")
    sp = add("assets", cmd_assets, "honest accounting of accumulated assets")
    sp.add_argument("--runs", type=int, default=0)
    sp = add("attest", cmd_attest, "issue, verify, revoke, or challenge commercial attestations")
    sp.add_argument("action", choices=["issue", "verify", "revoke", "challenge",
                                       "verify-challenge", "show", "list"])
    sp.add_argument("--id")
    sp.add_argument("--domain")
    sp.add_argument("--issuer")
    sp.add_argument("--subject")
    sp.add_argument("--type")
    sp.add_argument("--scope")
    sp.add_argument("--evidence", action="append")
    sp.add_argument("--effective-from")
    sp.add_argument("--expires-at")
    sp.add_argument("--supersedes")
    sp.add_argument("--correction-of")
    sp.add_argument("--reason")
    sp.add_argument("--token")
    sp.add_argument("--challenge-id")
    sp.add_argument("--ttl-hours", type=int, default=72)
    sp.add_argument("--tenant", default="public")
    sp.add_argument("--public-key")
    sp.add_argument("--status")
    sp.add_argument("--at")
    sp = add("policy", cmd_policy, "evaluate a commercial policy against stored evidence")
    sp.add_argument("domain")
    sp.add_argument("--policy", required=True)
    sp.add_argument("--at")
    sp = add("primitive", cmd_primitive, "list or run a reusable verification primitive")
    sp.add_argument("name", nargs="?")
    sp.add_argument("--params")
    sp = add("bundle", cmd_bundle, "signed commercial evidence bundle for a subject")
    sp.add_argument("domain")
    sp.add_argument("--at")
    sp.add_argument("--limit", type=int, default=100)
    sp = add("outcome-record", cmd_outcome_record, "submit an authorized commercial outcome")
    sp.add_argument("domain")
    sp.add_argument("--api-key", required=True)
    sp.add_argument("--type", required=True, choices=list(outcomes.OUTCOME_TYPES))
    sp.add_argument("--detail", required=True)
    sp.add_argument("--submitter", default="operator")
    sp.add_argument("--provenance", default=outcomes.SELF_REPORTED, choices=list(outcomes.LEVELS))
    sp.add_argument("--attestation")
    sp.add_argument("--idempotency-key")
    sp = add("outcome-list", cmd_outcome_list, "list commercial outcomes")
    sp.add_argument("--subject")
    sp.add_argument("--public", action="store_true")
    sp = add("outcome-event", cmd_outcome_event, "confirm or dispute a recorded outcome")
    sp.add_argument("outcome_id")
    sp.add_argument("event", choices=["confirmed", "disputed"])
    sp.add_argument("--api-key", required=True)
    sp.add_argument("--actor", default="operator")
    sp.add_argument("--attestation")

    sp = add("monitors", cmd_monitors, "create, list, run, or read commercial monitors")
    sp.add_argument("action", choices=["create", "list", "run", "events"])
    sp.add_argument("--domain")
    sp.add_argument("--surfaces")
    sp.add_argument("--policy")
    sp.add_argument("--tenant", default="public")
    sp.add_argument("--id")

    sp = add("custody", cmd_custody, "durable backup sets: export, verify, restore, list, prune, inventory")
    sp.add_argument("action", choices=["export", "verify", "restore", "list", "prune", "inventory"])
    sp.add_argument("--root", help="local custody volume")
    sp.add_argument("--backend", choices=["local", "http"],
                    help="custody backend; http activates off-box storage by configuration")
    sp.add_argument("--write-url", help="write URL template containing {key}")
    sp.add_argument("--read-url", help="read URL template containing {key}")
    sp.add_argument("--set-id", dest="set_id", help="backup set identifier")
    sp.add_argument("--dest", help="isolated home to restore into")
    sp.add_argument("--public-key", help="key that should have signed the manifest")
    sp.add_argument("--encrypt-key", help="32-byte hex key (or set ESTCHECK_BACKUP_KEY)")
    sp.add_argument("--retain", type=int, help="report retention for the newest N sets")
    sp.add_argument("--keep", type=int, default=3)
    sp.add_argument("--apply", action="store_true", help="apply retention instead of reporting it")
    sp.add_argument("--note")
    sp.add_argument("--heads-dir", dest="heads_dir",
                    help="where to look for published commitments (default: docs/anchors/heads)")
    sp.add_argument("paths", nargs="*", help="corpus paths for inventory")
    sp = add("corpus", cmd_corpus, "export, verify, or restore the portable observation corpus")
    sp.add_argument("action", choices=["export", "verify", "restore"])
    sp.add_argument("dir")
    sp.add_argument("--public-key")
    sp.add_argument("--dest")
    sp.add_argument("--expected-head")
    sp.add_argument("--digests-only", action="store_true")

    sp = add("quality", cmd_quality, "measured intelligence quality: activity, usefulness, reliability")
    sp.add_argument("--at")
    sp.add_argument("--out")
    sp = add("schedule", cmd_schedule, "propose which surfaces are due for a bounded collection pass")
    sp.add_argument("--out", help="write the full plan to a JSON file")
    sp.add_argument("--cohort-out",
                    help="write a derived cohort containing only the due surfaces")
    sp.add_argument("--cohort", default="collection/cohort.json")
    sp.add_argument("--at")
    sp.add_argument("--max-items", type=int, default=40)

    args = p.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
