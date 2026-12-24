import hashlib

from . import claims, config, sources, trust, verdict
from .ledger import Ledger, canonical_json

SOURCE_ORDER = ["rdap", "crtsh", "site", "ucp", "cfpb", "fdic"]

# failure_class values that mean the source answered. Anything else is not a result.
_RESPONDED = frozenset({"ok", "not_found_scoped"})
_OUTAGE = frozenset({"unavailable", "rate_limited", "malformed", "circuit_open"})


def _payload(obs) -> dict:
    if not obs:
        return {}
    payload = obs.get("payload") or {}
    return payload if isinstance(payload, dict) else {}


OBSERVATION_STATES = ("substantive", "not_found_scoped", "source_unavailable",
                      "circuit_open", "rate_limited", "retired", "not_attempted")


def observation_outcome(obs: dict) -> str:
    """Classify what a stored record actually establishes.

    A record about EstCheck's execution is not evidence about the counterparty.
    Only `substantive` and `not_found_scoped` records answer a question about the
    domain; everything else describes the collection attempt.
    """
    payload = _payload(obs)
    if payload.get("retired"):
        return "retired"
    failure = payload.get("failure_class")
    if failure in ("circuit_open",):
        return "circuit_open"
    if failure in ("rate_limited",):
        return "rate_limited"
    if str(failure).startswith("skipped_"):
        return "not_attempted"
    if failure in ("unavailable", "malformed") or payload.get("error"):
        return "source_unavailable"
    if obs.get("negative_evidence") or payload.get("negative_evidence"):
        return "not_found_scoped"
    return "substantive"


def observation_responded(obs: dict) -> bool:
    """True when this stored observation is a source answer, including a scoped not-found."""
    payload = _payload(obs)
    if payload.get("error") or payload.get("retired"):
        return False
    failure_class = payload.get("failure_class")
    if failure_class is None:
        return True
    return failure_class in _RESPONDED


def observation_outage(obs: dict) -> bool:
    """True when the latest observation is an outage. Retired sources are excluded."""
    payload = _payload(obs)
    if payload.get("retired"):
        return False
    if payload.get("failure_class") in _OUTAGE:
        return True
    return bool(payload.get("error"))


class StoredSource:
    """Adapt a stored observation to the SourceResult surface issuer_signal reads."""

    def __init__(self, observation: dict):
        self.source = observation.get("source")
        self.payload = _payload(observation)
        self.available = observation_responded(observation)


def _registration_year(rdap_payload):
    ev = rdap_payload.get("events", {}) if rdap_payload else {}
    for key in ("registration", "last changed", "last update of RDAP database"):
        if ev.get(key):
            return str(ev[key])[:4]
    return None


def observe_domain(ledger: Ledger, domain: str, fetcher=None, company_hint=None, do_fdic=True, orchestrator=None) -> dict:
    from .orchestrator import Orchestrator, FailureClass
    domain = config.normalize_domain(domain)
    orch = orchestrator or Orchestrator.default()
    if fetcher is not None:
        orch.set_site_fn(lambda d: sources.fetch_site(d, fetcher=fetcher))
    acquired, site_claims = orch.acquire_all(domain, company_hint)
    results = {k: v[0] for k, v in acquired.items()}
    failure_classes = {k: v[1] for k, v in acquired.items()}
    site_res = results.get("site")
    rdap_res = results.get("rdap")
    crtsh_res = results.get("crtsh")
    fdic_res = results.get("fdic")
    if fdic_res is None and not do_fdic:
        fdic_res = None

    stored = {}
    for name in SOURCE_ORDER:
        res = results.get(name)
        if res is None:
            fc = failure_classes.get(name, FailureClass.CIRCUIT_OPEN)
            if fc == FailureClass.RETIRED:
                rec = ledger.append_observation(
                    domain, name, {"retired": True, "fetched_at": None},
                    "registry", fetch_method=None, http_status=None,
                    negative_evidence={"source": name, "search_terms": [domain],
                                       "date_range": "source retired; no runtime requests",
                                       "coverage_note": "retired source: preserved for provenance, excluded from active execution and verdicts"})
                stored[name] = rec
            else:
                rec = ledger.append_observation(
                    domain, name, {"failure_class": fc, "fetched_at": None},
                    "web", fetch_method=None, http_status=None,
                    negative_evidence={"source": name, "search_terms": [domain],
                                       "date_range": "source unavailable at observation time",
                                       "coverage_note": f"{fc}: never treated as negative evidence or churn"})
                stored[name] = rec
            continue
        fc = failure_classes.get(name, FailureClass.OK)
        if res.available:
            q = "registry" if name in ("rdap", "fdic") else ("log" if name == "crtsh" else ("web_botwalled" if res.http_status in verdict.BOT_WALLED_HINTS else ("profile" if name == "ucp" else "web")))
            payload = dict(res.payload)
            payload["fetched_at"] = res.fetched_at
            payload["failure_class"] = fc
            payload["origin_class"] = getattr(res, "origin_class", "unknown")
            payload["upstream"] = getattr(res, "upstream", res.source)
            rec = ledger.append_observation(
                domain, name, payload, q,
                fetch_method=res.fetch_method, http_status=res.http_status,
                negative_evidence=res.negative_evidence)
            stored[name] = rec
        else:
            rec = ledger.append_observation(
                domain, name, {"error": res.error, "failure_class": fc, "fetch_method": res.fetch_method, "http_status": res.http_status, "fetched_at": res.fetched_at},
                "web" if name == "site" else ("registry" if name in ("rdap", "fdic") else "log"),
                fetch_method=res.fetch_method, http_status=res.http_status,
                negative_evidence={"source": name, "search_terms": [domain],
                                   "date_range": "source unavailable at observation time",
                                   "coverage_note": f"{fc}: source outage recorded as source-unavailable observation; never treated as churn or negative evidence"})
            stored[name] = rec

    churn_new = _detect_churn(ledger, domain, results, {r["id"] for r in stored.values()})
    signals = []
    signals.append(verdict.founding_year_signal(
        (site_claims or {}).get("claimed_founding_year"),
        _registration_year(rdap_res.payload) if rdap_res.available else None))
    if fdic_res is not None:
        signals.append(verdict.issuer_signal((site_claims or {}).get("claimed_issuer"), fdic_res))
    elif site_claims and site_claims.get("claimed_issuer"):
        signals.append(verdict.issuer_signal(site_claims["claimed_issuer"], None))
    unavailable = verdict.source_availability_signal([r for r in results.values() if r is not None])
    v = verdict.build_verdict(domain, signals, unavailable, ledger.churn_events(domain))
    v["observations"] = {k: r["record_hash"] for k, r in stored.items()}
    v["claims"] = site_claims
    v["new_churn_events"] = churn_new
    v["failure_classes"] = failure_classes
    from . import investigate
    v["investigation"] = investigate.run_investigation(ledger, domain, v)
    v["dimensions"] = investigate.verdict_dimensions(domain, v, v["investigation"])
    v["assessment"] = ledger.store_assessment(domain, v["verdict"], v, list(v["observations"].values()))
    return v


def _detect_churn(ledger: Ledger, domain: str, current_results: dict, skip_ids: set) -> list:
    new_events = []
    for name, res in current_results.items():
        if res is None or not res.available:
            continue
        prev_obs = None
        for obs in ledger.observations(domain=domain, source=name, limit=50):
            if obs["id"] in skip_ids:
                continue
            prev_obs = obs
            break
        if prev_obs is None:
            continue
        if prev_obs["payload"].get("error"):
            # An outage interrupted the success sequence: the new observation
            # re-baselines the source and cannot confirm churn on its own.
            continue
        path_change = None
        prev_route = {"fetch_method": prev_obs["fetch_method"], "http_status": prev_obs["http_status"]}
        curr_route = {"fetch_method": res.fetch_method, "http_status": res.http_status}
        if prev_obs["fetch_method"] and res.fetch_method and prev_route != curr_route:
            path_change = {"event_type": "collection_path_change", "field": "fetch_route",
                           "from": prev_route, "to": curr_route}
        if prev_obs["payload"] == res.payload:
            events = [path_change] if path_change else []
        else:
            events = verdict.diff_observations(prev_obs["payload"], res.payload, name)
            if path_change:
                events.append(path_change)
        for ev in events:
            sev, _score = verdict.co_occurrence_severity([ev["event_type"]])
            cid = ledger.add_churn_event(domain, ev["event_type"], prev_obs["id"], "current", ev, severity=sev)
            new_events.append({"id": cid, **ev})
    return new_events


def verify_domain(ledger: Ledger, domain: str) -> dict:
    domain = config.normalize_domain(domain)
    obs = ledger.observations(domain=domain)
    latest = {}
    for o in obs:
        if o["source"] not in latest:
            latest[o["source"]] = o
    signals = []
    site = latest.get("site")
    site_claims = (_payload(site).get("claims") if site and observation_responded(site) else None) or {}
    rdap = latest.get("rdap")
    reg_year = _registration_year(_payload(rdap)) if rdap and observation_responded(rdap) else None
    signals.append(verdict.founding_year_signal(site_claims.get("claimed_founding_year"), reg_year))
    fdic = latest.get("fdic")
    if fdic is not None and not _payload(fdic).get("retired"):
        signals.append(verdict.issuer_signal(site_claims.get("claimed_issuer"), StoredSource(fdic)))
    elif site_claims.get("claimed_issuer"):
        signals.append(verdict.issuer_signal(site_claims["claimed_issuer"], None))
    # Outages stick only while they are the latest observation for that source.
    # A later successful answer retires the outage. Historical errors are not current evidence.
    seen_uniques = sorted(name for name, o in latest.items() if observation_outage(o))
    churn = ledger.churn_events(domain)
    v = verdict.build_verdict(domain, signals, seen_uniques, churn)
    v["corroboration"] = verdict.independent_corroboration(obs)
    span = ledger.conn.execute(
        "SELECT COUNT(*) AS c, MIN(observed_at) AS lo, MAX(observed_at) AS hi"
        " FROM observations WHERE domain=?", (domain,)).fetchone()
    v["observation_count"] = span["c"]
    v["first_observed"] = span["lo"]
    v["latest_observed"] = span["hi"]
    v["substantive_observation_count"] = sum(
        1 for o in obs if observation_outcome(o) in ("substantive", "not_found_scoped"))
    v["claims"] = site_claims
    keyring = ledger.keys.keyring()
    v["sources"] = {}
    for k, o in latest.items():
        outcome = observation_outcome(o)
        auth = trust.record_authentication(o, keyring)
        v["sources"][k] = {
            "record_hash": o["record_hash"], "observed_at": o["observed_at"],
            "fetch_method": o["fetch_method"], "http_status": o["http_status"],
            "provenance_class": o["provenance_class"],
            "availability": "observed" if outcome in ("substantive", "not_found_scoped") else "unavailable",
            "observation_outcome": outcome,
            "signed": auth["signed"],
            "authentication": auth,
        }
    v["evidence"] = _evidence_summary(v["sources"])
    return v


def _evidence_summary(sources: dict) -> dict:
    cited = [ref for ref in sources.values()]
    unsigned = sorted(name for name, ref in sources.items() if not ref.get("signed"))
    invalid = sorted(name for name, ref in sources.items()
                     if ref.get("authentication", {}).get("status") == trust.EVIDENCE_INVALID)
    answered = sorted(name for name, ref in sources.items()
                      if ref.get("observation_outcome") in ("substantive", "not_found_scoped"))
    return {
        "cited_records": len(cited),
        "answered_sources": answered,
        "operational_only_sources": sorted(set(sources) - set(answered)),
        "unsigned_sources": unsigned,
        "invalid_signature_sources": invalid,
        "all_cited_authenticated": not unsigned and not invalid,
    }


def canonical(obj) -> str:
    return canonical_json(obj)
