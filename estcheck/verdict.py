import time

from . import config

BOT_WALLED_HINTS = (403, 429)


def founding_year_signal(claimed_year, domain_registration_year, registry=None, current_year=None):
    """Compare a claimed founding year with domain history.

    Two different questions live here and must not be merged:

    * a founding year in the future is logically impossible, and is reported as
      a material contradiction;
    * a founding year later than the domain registration is ordinary when the
      domain was acquired, so it is reported as a chronological relationship
      that the evidence does not resolve. Domain acquisition is not examined by
      this methodology, so this can never be a legal-identity contradiction.
    """
    if claimed_year is None:
        return {"signal": "unverified", "severity": None,
                "note": "no founding-year claim extracted"}
    try:
        claimed = int(str(claimed_year)[:4])
    except ValueError:
        return {"signal": "unparseable", "severity": config.SEVERITY_COSMETIC,
                "note": f"could not parse claimed year {claimed_year!r}"}
    year_now = current_year or int(time.strftime("%Y", time.gmtime()))
    if claimed > year_now:
        return {"signal": "claims_future_year", "severity": config.SEVERITY_MATERIAL,
                "note": f"claims founding {claimed}, which is after the current year {year_now}"}
    if domain_registration_year is None:
        return {"signal": "unverifiable", "severity": None,
                "note": "domain registration date unavailable; cannot compare with the claim"}
    reg = int(str(domain_registration_year)[:4])
    if registry and registry.get("founded_year") and int(registry["founded_year"]) != claimed:
        return {"signal": "contradicted_by_registry", "severity": config.SEVERITY_MATERIAL,
                "note": f"claimed founding {claimed} contradicts registry founding {registry['founded_year']}"}
    if claimed > reg:
        return {"signal": "founding_after_registration", "severity": None,
                "note": f"claims founding {claimed} while the domain was registered {reg}; this is "
                        f"ordinary if the domain was acquired or rebranded, which was not examined"}
    return {"signal": "consistent", "severity": None,
            "note": f"company predates or matches domain age (claimed {claimed}, domain {reg}); predating the domain is normal and not a flag"}


def issuer_signal(claimed_issuer, fdic_result):
    if not claimed_issuer:
        return {"signal": "no_claim", "severity": None, "note": "no issuer claim extracted"}
    if fdic_result is None or not getattr(fdic_result, "available", False):
        return {"signal": "unverified", "severity": None,
                "note": f"claims issuer {claimed_issuer!r}; FDIC check unavailable"}
    if fdic_result.payload.get("found"):
        matches = fdic_result.payload.get("matches") or []
        if not matches or not isinstance(matches[0], dict):
            return {"signal": "unverified", "severity": None,
                    "note": f"claims issuer {claimed_issuer!r}; FDIC result was marked found but contained no usable institution record"}
        m = matches[0]
        active = str(m.get("active")) in ("1", "True", "true")
        return {"signal": "verified_issuer", "severity": None,
                "note": f"claimed issuer {claimed_issuer!r} matches FDIC institution {m.get('name')} (cert {m.get('cert')}, active={active})"}
    return {"signal": "issuer_not_in_fdic", "severity": config.SEVERITY_MATERIAL,
            "note": f"claimed issuer {claimed_issuer!r} not found in FDIC BankFind exact-name search"}


def source_availability_signal(source_results):
    unavailable = [r.source for r in source_results if not r.available]
    return unavailable


def diff_observations(prev_payload: dict, curr_payload: dict, source: str):
    events = []
    mapping = {
        "rdap": [("events", "domain_transfer"), ("registrar", "registrar_change"), ("nameservers", "nameserver_change")],
        "crtsh": [("issuers", "issuer_claim_change")],
        "site": [("claimed_operator", "legal_operator_claim_change"), ("claimed_issuer", "issuer_claim_change"),
                 ("claimed_address", "address_claim_change")],
        "ucp": [("key_ids", "ucp_key_rotation"), ("payment_handlers", "ucp_capability_change"),
                ("endpoints", "endpoint_change")],
    }
    for field, ev in mapping.get(source, []):
        if source == "site":
            prev_claims = prev_payload.get("claims") or {}
            curr_claims = curr_payload.get("claims") or {}
            if field not in prev_claims or field not in curr_claims:
                continue
            a, b = prev_claims[field], curr_claims[field]
        else:
            if field not in prev_payload or field not in curr_payload:
                continue
            a, b = prev_payload[field], curr_payload[field]
        if a != b:
            events.append({"event_type": ev, "field": field, "from": a, "to": b})
    if source == "crtsh" and prev_payload.get("first_cert") and curr_payload.get("first_cert"):
        if prev_payload["first_cert"].get("not_before") != curr_payload["first_cert"].get("not_before"):
            events.append({"event_type": "cert_anomaly", "field": "first_cert",
                           "from": prev_payload["first_cert"], "to": curr_payload["first_cert"]})
    return events


WHAT_TO_VERIFY = {
    "legal_operator_claim_change": "Confirm the website's operator claim against corporate registry or cardholder agreement, and who controls the domain.",
    "issuer_claim_change": "Confirm the claimed card issuer against FDIC BankFind and the cardholder agreement.",
    "address_claim_change": "Confirm the claimed business address through an independent source before treating it as identity evidence.",
    "domain_transfer": "Check RDAP transfer history and independently corroborate before treating as an identity change.",
    "registrar_change": "Determine whether this is ordinary renewal or migration; corroborate independently before alerting on identity change.",
    "nameserver_change": "Determine whether this is ordinary DNS migration; corroborate independently before alerting on identity change.",
    "cert_anomaly": "Check certificate transparency history for renewal vs new issuance.",
    "ucp_key_rotation": "Check whether the payment key rotation is ordinary; not identity evidence by itself.",
    "ucp_capability_change": "Review which payment capabilities changed and corroborate with the merchant's own documentation.",
    "endpoint_change": "Review which endpoints changed and verify against the merchant's published documentation.",
    "collection_path_change": "This is a change in how EstCheck collected the evidence (fetch route), not a merchant change; no merchant action needed unless content also changed.",
}

CO_OCCURRING_WEIGHTS = {
    "legal_operator_claim_change": 3,
    "issuer_claim_change": 2,
    "ucp_capability_change": 2,
    "endpoint_change": 2,
    "address_claim_change": 2,
    "ucp_key_rotation": 1,
    "domain_transfer": 2,
    "registrar_change": 1,
    "nameserver_change": 1,
    "cert_anomaly": 1,
}


def co_occurrence_severity(event_types, window_days=30):
    score = sum(CO_OCCURRING_WEIGHTS.get(e, 1) for e in event_types)
    if score >= 6:
        return config.SEVERITY_MATERIAL, score
    if score >= 3:
        return config.SEVERITY_MATERIAL, score
    return config.SEVERITY_COSMETIC, score


def independent_corroboration(observations):
    upstreams = {}
    for o in observations:
        if o.get("payload", {}).get("error") or o.get("payload", {}).get("retired"):
            continue
        origin = (o.get("payload") or {}).get("origin_class") or "unknown"
        upstream = (o.get("payload") or {}).get("upstream") or o.get("source")
        if origin in ("primary_authoritative", "direct_observation"):
            upstreams.setdefault(upstream, 0)
            upstreams[upstream] += 1
    return {"distinct_independent_upstreams": sorted(upstreams), "independent_corroboration_count": len(upstreams),
            "note": "self-reported and aggregator sources are never counted as independent corroboration"}


def build_verdict(domain, signals, unavailable_sources, churn_events):
    material = [s for s in signals if s.get("severity") == config.SEVERITY_MATERIAL]
    cosmetic = [s for s in signals if s.get("severity") == config.SEVERITY_COSMETIC]
    unverified = [s["note"] for s in signals if s.get("signal") in ("unverified", "unverifiable", "no_claim", "unparseable")]
    unverified.extend(f"source unavailable: {s}" for s in unavailable_sources)
    if material:
        verdict = config.VERDICT_INCOHERENT
    elif len(signals) == 0 or all(s.get("signal") in ("unverified", "unverifiable", "no_claim") for s in signals):
        verdict = config.VERDICT_INSUFFICIENT
    else:
        verdict = config.VERDICT_COHERENT
    return {
        "domain": domain,
        "verdict": verdict,
        "verdict_semantics": {
            config.VERDICT_COHERENT: "observed claims are mutually consistent; never means safe, legitimate, or will-fulfill",
            config.VERDICT_INCOHERENT: "material contradictions in observed evidence; never equated with fraudulent or malicious",
            config.VERDICT_INSUFFICIENT: "abstention: evidence too costly or unavailable to assess; a first-class output",
        }[verdict],
        "signals": signals,
        "material_flags": [s["note"] for s in material],
        "cosmetic_flags": [s["note"] for s in cosmetic],
        "churn_event_count": len(churn_events),
        "unverified": unverified,
    }
