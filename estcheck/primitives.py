"""Reusable, versioned commercial verification primitives.

Each primitive has a stable name and version, an explicit input contract, an
explicit output contract, evidence references, temporal semantics, stated
limitations and structured errors. The fixed counterparty pipeline keeps its
own behaviour; it is not rewritten here. New commercial surfaces call these
primitives, and so can external consumers.

A primitive reports what its evidence establishes and what it does not. None of
them returns a universal trust score.
"""

from . import attestation as attestation_mod
from . import changes, config, delegation as delegation_mod, engine, entities
from . import policy as policy_mod, temporal, trust

PRIMITIVE_VERSION = 1


def _result(name, *, ok, result, evidence_refs=None, temporal_semantics=None,
            limitations=None, errors=None) -> dict:
    return {
        "primitive": name,
        "primitive_version": PRIMITIVE_VERSION,
        "ok": bool(ok),
        "result": result,
        "evidence_refs": evidence_refs or [],
        "temporal_semantics": temporal_semantics or {},
        "limitations": limitations or [],
        "errors": errors or [],
        "generated_at": config.utcnow(),
    }


def _latest_by_source(ledger, domain):
    latest = {}
    for row in ledger.observations(domain=domain, limit=500):
        latest.setdefault(row["source"], row)
    return latest


CATALOGUE = {
    "resolve_identity": {
        "inputs": {"domain": "string"},
        "outputs": {"entities": "list", "relationships": "list", "tenure": "object"},
        "authorization": "public",
        "limitations": ["a claimed operator is not a verified legal entity",
                        "relationship edges carry their evidentiary status"],
    },
    "current_evidence": {
        "inputs": {"domain": "string"},
        "outputs": {"sources": "object", "freshness": "object"},
        "authorization": "public",
        "limitations": ["latest observation per source, not a continuous observation"],
    },
    "historical_evidence": {
        "inputs": {"domain": "string", "since": "timestamp?", "until": "timestamp?"},
        "outputs": {"observations": "list", "assertions": "list"},
        "authorization": "public or tenant",
        "limitations": ["history begins at the first actual observation"],
    },
    "compare_representations": {
        "inputs": {"domain": "string", "assertion_type": "string?"},
        "outputs": {"deltas": "list"},
        "authorization": "public",
        "limitations": ["compares extracted representations, not page prose"],
    },
    "verify_evidence_integrity": {
        "inputs": {"domain": "string?", "observation_ids": "list?"},
        "outputs": {"records": "list", "fully_authenticated": "boolean"},
        "authorization": "public",
        "limitations": ["authentication is against keys this verifier holds",
                        "a valid signature does not make the source truthful"],
    },
    "verify_source_provenance": {
        "inputs": {"domain": "string"},
        "outputs": {"sources": "list"},
        "authorization": "public",
        "limitations": ["origin class is a property of the source, not of the claim"],
    },
    "evaluate_freshness": {
        "inputs": {"domain": "string", "max_age_days": "integer"},
        "outputs": {"sources": "list", "status": "string"},
        "authorization": "public",
        "limitations": ["freshness is retrieval age, not content change"],
    },
    "identify_changes": {
        "inputs": {"domain": "string", "since": "timestamp?", "consequential": "boolean?"},
        "outputs": {"changes": "list"},
        "authorization": "public or tenant",
        "limitations": ["a retrieval failure is never reported as a change finding"],
    },
    "evaluate_source_independence": {
        "inputs": {"domain": "string"},
        "outputs": {"independent_groups": "integer", "sources": "list"},
        "authorization": "public",
        "limitations": ["shared infrastructure alone never establishes common ownership"],
    },
    "identify_contradictions": {
        "inputs": {"domain": "string"},
        "outputs": {"material_flags": "list", "verdict": "string"},
        "authorization": "public",
        "limitations": ["a contradiction is not an allegation of wrongdoing"],
    },
    "verify_attestation": {
        "inputs": {"attestation_id": "string"},
        "outputs": {"verification": "object"},
        "authorization": "public",
        "limitations": ["an attestation is a signed representation, not verification of the fact"],
    },
    "evaluate_policy": {
        "inputs": {"domain": "string", "policy": "object"},
        "outputs": {"outcome": "string", "requirements": "list"},
        "authorization": "tenant key",
        "limitations": ["evaluation never authorizes a commercial action"],
    },
    "verify_delegation": {
        "inputs": {"agent": "string", "action": "string", "amount": "number?",
                   "domain": "string?"},
        "outputs": {"authority": "string"},
        "authorization": "public",
        "limitations": ["authority evidence is not a guarantee of behaviour"],
    },
}


def _require(params, key):
    value = params.get(key)
    if value in (None, ""):
        raise ValueError(f"missing required input: {key}")
    return value


def run(name: str, ledger, **params) -> dict:
    if name not in CATALOGUE:
        return _result(name, ok=False, result=None,
                       errors=[{"code": "unknown_primitive", "message": f"no primitive named {name!r}"}])
    try:
        return _dispatch(name, ledger, params)
    except ValueError as exc:
        return _result(name, ok=False, result=None,
                       errors=[{"code": "invalid_input", "message": str(exc)}])
    except PermissionError as exc:
        return _result(name, ok=False, result=None,
                       errors=[{"code": "authorization_required", "message": str(exc)}])


def _dispatch(name, ledger, params):
    if name == "resolve_identity":
        domain = config.normalize_domain(_require(params, "domain"))
        derived = entities.derive_entities(ledger, domain)
        return _result(name, ok=True,
                       result={"entities": ledger.entities(), "relationships": derived["edges"],
                               "tenure": entities.tenure_report(ledger, domain),
                               "resolution_version": derived["resolution_version"]},
                       limitations=CATALOGUE[name]["limitations"])

    if name == "current_evidence":
        domain = config.normalize_domain(_require(params, "domain"))
        latest = _latest_by_source(ledger, domain)
        sources = {}
        for source, row in latest.items():
            payload = row.get("payload") or {}
            sources[source] = {
                "observation_id": row["id"], "observed_at": row["observed_at"],
                "fetch_method": row["fetch_method"], "http_status": row["http_status"],
                "provenance_class": row["provenance_class"],
                "outcome": engine.observation_outcome(row),
                "error": payload.get("error"),
            }
        return _result(name, ok=bool(sources), result={"sources": sources},
                       evidence_refs=[r["id"] for r in latest.values()],
                       temporal_semantics={"clocks": "T1 observation per record; retrieval time in payload"},
                       limitations=CATALOGUE[name]["limitations"])

    if name == "historical_evidence":
        domain = config.normalize_domain(_require(params, "domain"))
        since = params.get("since")
        until = params.get("until")
        rows = [r for r in ledger.observations(domain=domain, limit=5000)]
        if since:
            since = config.validate_timestamp(since, "since")
            rows = [r for r in rows if r["observed_at"] >= since]
        if until:
            until = config.validate_timestamp(until, "until")
            rows = [r for r in rows if r["observed_at"] <= until]
        assertions = []
        for row in rows:
            assertions.extend(ledger.assertions(observation_id=row["id"]))
        return _result(name, ok=bool(rows),
                       result={"observations": [
                           {"observation_id": r["id"], "observed_at": r["observed_at"],
                            "source": r["source"], "fetch_method": r["fetch_method"],
                            "http_status": r["http_status"],
                            "provenance_class": r["provenance_class"]} for r in rows],
                           "assertions": assertions},
                       evidence_refs=[r["id"] for r in rows],
                       limitations=CATALOGUE[name]["limitations"])

    if name == "compare_representations":
        domain = config.normalize_domain(_require(params, "domain"))
        wanted = params.get("assertion_type")
        rows = ledger.assertions(domain=domain)
        if wanted:
            rows = [r for r in rows if r["assertion_type"] == wanted]
        by_type = {}
        for row in rows:
            by_type.setdefault(row["assertion_type"], []).append(
                {"value": row["value"], "observation_id": row["observation_id"]})
        deltas = []
        for assertion_type, items in by_type.items():
            if len(items) > 1 and items[0]["value"] != items[-1]["value"]:
                deltas.append({"assertion_type": assertion_type,
                               "from": items[0], "to": items[-1]})
        return _result(name, ok=True, result={"deltas": deltas,
                                              "compared": len(by_type)},
                       evidence_refs=sorted({r["observation_id"] for r in rows}),
                       limitations=CATALOGUE[name]["limitations"])

    if name == "verify_evidence_integrity":
        domain = params.get("domain")
        ids = params.get("observation_ids")
        rows = ledger.observations(domain=config.normalize_domain(domain) if domain else None,
                                   record_hashes=None, limit=5000) if not ids else [
            r for r in ledger.observations(limit=5000) if r["id"] in set(ids)]
        keyring = ledger.keys.keyring()
        records = []
        for row in rows:
            auth = trust.record_authentication(row, keyring)
            records.append({"observation_id": row["id"], "status": auth["status"],
                            "reason": auth["reason"]})
        ok = bool(records) and all(r["status"] == trust.EVIDENCE_AUTHENTICATED for r in records)
        return _result(name, ok=ok,
                       result={"records": records, "fully_authenticated": ok,
                               "count": len(records)},
                       evidence_refs=[r["id"] for r in rows],
                       limitations=CATALOGUE[name]["limitations"])

    if name == "verify_source_provenance":
        domain = config.normalize_domain(_require(params, "domain"))
        latest = _latest_by_source(ledger, domain)
        from . import sources as sources_mod
        out = []
        for source, row in latest.items():
            origin, upstream = sources_mod.SOURCE_ORIGINS.get(source, (sources_mod.ORIGIN_DIRECT, source))
            out.append({"source": source, "origin_class": origin, "upstream": upstream,
                        "observation_id": row["id"], "provenance_class": row["provenance_class"]})
        return _result(name, ok=bool(out), result={"sources": out},
                       evidence_refs=[r["id"] for r in latest.values()],
                       limitations=CATALOGUE[name]["limitations"])

    if name == "evaluate_freshness":
        domain = config.normalize_domain(_require(params, "domain"))
        max_age = int(params.get("max_age_days") or 90)
        latest = _latest_by_source(ledger, domain)
        now = config.utcnow()
        statuses = []
        for source, row in latest.items():
            block = temporal.build_temporal(retrieval_time=row["observed_at"],
                                            assertion_time=row["observed_at"])
            statuses.append({"source": source, **temporal.currency(block, now, max_age)})
        worst = temporal.STALE if any(s["status"] == temporal.STALE for s in statuses) else (
            temporal.CURRENT if statuses else temporal.CURRENCY_UNKNOWN)
        return _result(name, ok=bool(statuses), result={"sources": statuses, "status": worst,
                                                        "max_age_days": max_age},
                       evidence_refs=[r["id"] for r in latest.values()],
                       limitations=CATALOGUE[name]["limitations"])

    if name == "identify_changes":
        domain = config.normalize_domain(_require(params, "domain"))
        rows = ledger.changes(domain=domain, since=params.get("since"),
                              consequential=params.get("consequential"))
        return _result(name, ok=True,
                       result={"changes": rows, "count": len(rows)},
                       evidence_refs=[r["id"] for r in rows],
                       limitations=CATALOGUE[name]["limitations"])

    if name == "evaluate_source_independence":
        domain = config.normalize_domain(_require(params, "domain"))
        latest = _latest_by_source(ledger, domain)
        from . import sources as sources_mod
        groups = {}
        for source, row in latest.items():
            origin, _ = sources_mod.SOURCE_ORIGINS.get(
                source, (sources_mod.ORIGIN_DIRECT, source))
            groups.setdefault(origin, []).append(source)
        return _result(name, ok=True,
                       result={"independent_groups": len(groups),
                               "groups": groups,
                               "note": ("self-reported sources never corroborate one another; "
                                        "shared upstream infrastructure is not independence")},
                       evidence_refs=[r["id"] for r in latest.values()],
                       limitations=CATALOGUE[name]["limitations"])

    if name == "identify_contradictions":
        domain = config.normalize_domain(_require(params, "domain"))
        verdict = engine.verify_domain(ledger, domain)
        return _result(name, ok=True,
                       result={"material_flags": verdict.get("material_flags") or [],
                               "verdict": verdict.get("verdict"),
                               "unverified": verdict.get("unverified") or []},
                       evidence_refs=sorted({r.get("record_hash") for r in
                                             (verdict.get("sources") or {}).values()
                                             if r.get("record_hash")}),
                       limitations=CATALOGUE[name]["limitations"])

    if name == "verify_attestation":
        attestation_id = _require(params, "attestation_id")
        row = ledger.attestation(attestation_id)
        if row is None:
            return _result(name, ok=False, result=None,
                           errors=[{"code": "not_found", "message": "unknown attestation"}])
        check = attestation_mod.verify(row, ledger=ledger, at=params.get("at"))
        return _result(name, ok=check["ok"], result={"verification": check},
                       evidence_refs=[attestation_id],
                       limitations=CATALOGUE[name]["limitations"])

    if name == "evaluate_policy":
        domain = config.normalize_domain(_require(params, "domain"))
        policy = _require(params, "policy")
        evaluated = policy_mod.evaluate(ledger, domain, policy, at=params.get("at"))
        return _result(name, ok=evaluated["outcome"] != policy_mod.OUTCOME_CONTRADICTION,
                       result=evaluated,
                       evidence_refs=[ref for item in evaluated["requirements"]
                                      for ref in (item.get("evidence_refs") or [])],
                       limitations=CATALOGUE[name]["limitations"])

    if name == "verify_delegation":
        check = delegation_mod.verify_delegation(
            ledger, agent=_require(params, "agent"), action=_require(params, "action"),
            at=params.get("at"), amount=params.get("amount"), domain=params.get("domain"))
        return _result(name, ok=check["authority"] == delegation_mod.AUTHORITY_ESTABLISHED,
                       result={"authority": check},
                       evidence_refs=check.get("evidence_refs") or [],
                       limitations=CATALOGUE[name]["limitations"])

    raise ValueError(f"primitive {name!r} has no implementation")
