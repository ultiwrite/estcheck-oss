import json

from . import config, verdict
from .ledger import Ledger

RESOLUTION_VERSION = 2


def derive_entities(ledger: Ledger, domain: str) -> dict:
    domain = config.normalize_domain(domain)
    obs = ledger.observations(domain=domain)
    domain_eid = ledger.upsert_entity("domain", domain, obs[-1]["observed_at"] if obs else "")
    timeline = []
    edges = []
    for o in reversed(obs):
        p = o["payload"]
        if p.get("error"):
            continue
        c = p.get("claims") if o["source"] == "site" else None
        if c:
            if c.get("claimed_operator"):
                eid = ledger.upsert_entity("legal_operator", c["claimed_operator"], o["observed_at"])
                edges.append(ledger.add_relationship(domain_eid, eid, "operated_by", [o["id"]], "source_claim", o["observed_at"], RESOLUTION_VERSION))
                timeline.append({"at": o["observed_at"], "operator": c["claimed_operator"], "observation": o["id"], "evidence": "source_claim"})
            if c.get("claimed_issuer"):
                eid = ledger.upsert_entity("issuer_bank", c["claimed_issuer"], o["observed_at"])
                conf = "verified_relationship" if o["source"] == "fdic" else "source_claim"
                edges.append(ledger.add_relationship(domain_eid, eid, "card_issued_by", [o["id"]], conf, o["observed_at"], RESOLUTION_VERSION))
                timeline.append({"at": o["observed_at"], "issuer": c["claimed_issuer"], "observation": o["id"], "evidence": conf})
        if o["source"] == "fdic" and p.get("found"):
            for m in p.get("matches", []):
                eid = ledger.upsert_entity("issuer_bank", m.get("name"), o["observed_at"])
                edges.append(ledger.add_relationship(domain_eid, eid, "card_issued_by", [o["id"]], "verified_relationship", o["observed_at"], RESOLUTION_VERSION))
        if o["source"] == "ucp":
            for h in p.get("payment_handlers", []):
                eid = ledger.upsert_entity("payment_handler", h, o["observed_at"])
                edges.append(ledger.add_relationship(domain_eid, eid, "pays_via", [o["id"]], "observed_fact", o["observed_at"], RESOLUTION_VERSION))
            for ep in p.get("endpoints", []):
                eid = ledger.upsert_entity("endpoint_domain", ep, o["observed_at"])
                edges.append(ledger.add_relationship(domain_eid, eid, "checkout_endpoint", [o["id"]], "observed_fact", o["observed_at"], RESOLUTION_VERSION))
    seen_operators = {item.get("operator") for item in timeline if item.get("operator")}
    for item in ledger.assertions(domain=domain):
        value = item.get("value") or {}
        if item["assertion_type"] == "operator_disclosure":
            name = value.get("name")
            if name and name not in seen_operators:
                seen_operators.add(name)
                eid = ledger.upsert_entity("legal_operator", name, item["created_at"])
                edges.append(ledger.add_relationship(domain_eid, eid, "operated_by",
                                                     [item["observation_id"]],
                                                     "source_claim", item["created_at"],
                                                     RESOLUTION_VERSION))
                timeline.append({"at": item["created_at"], "operator": name,
                                 "observation": item["observation_id"],
                                 "evidence": "source_claim"})
        elif item["assertion_type"] == "issuer_disclosure":
            name = value.get("name")
            if name:
                eid = ledger.upsert_entity("issuer_bank", name, item["created_at"])
                edges.append(ledger.add_relationship(domain_eid, eid, "card_issued_by",
                                                     [item["observation_id"]],
                                                     "source_claim", item["created_at"],
                                                     RESOLUTION_VERSION))
    churn = ledger.churn_events(domain)
    return {
        "domain_entity": domain_eid,
        "timeline": sorted(timeline, key=lambda x: x["at"]),
        "edges": edges,
        "churn_events": churn,
        "resolution_version": RESOLUTION_VERSION,
        "observation_count": len(obs),
    }


def co_occurrence_report(ledger: Ledger, domain: str, window_days: int = 30) -> dict:
    import datetime
    events = ledger.churn_events(domain)
    if not events:
        return {"domain": domain, "windows": [], "note": "no churn events recorded"}
    times = []
    for e in events:
        try:
            times.append((datetime.datetime.strptime(e["detected_at"], "%Y-%m-%dT%H:%M:%SZ"), e))
        except ValueError:
            continue
    times.sort()
    windows = []
    i = 0
    while i < len(times):
        start = times[i][0]
        bucket = [times[i][1]]
        j = i + 1
        while j < len(times) and (times[j][0] - start).days <= window_days:
            bucket.append(times[j][1])
            j += 1
        if len(bucket) > 1:
            types = [b["event_type"] for b in bucket]
            sev, score = verdict.co_occurrence_severity(types, window_days)
            windows.append({
                "window_start": bucket[0]["detected_at"],
                "event_types": types,
                "count": len(bucket),
                "combined_severity": sev,
                "combined_score": score,
                "note": "simultaneous operator + payment-destination + fulfillment change outweighs any single change" if score >= 6 else "co-occurring changes within window",
            })
        i = j if j > i else i + 1
    return {"domain": domain, "windows": windows}


def read_tenure_clocks(ledger: Ledger, domain: str) -> dict:
    """Read-only tenure clocks. Does not write entities or relationships."""
    domain = config.normalize_domain(domain)
    obs = ledger.observations(domain=domain)
    successful = [o for o in obs if not o["payload"].get("error")]
    rdap = next((o for o in obs if o["source"] == "rdap" and not o["payload"].get("error")), None)
    reg_date = None
    if rdap:
        reg_date = (rdap["payload"].get("events") or {}).get("registration")
    first_obs = obs[-1]["observed_at"] if obs else None
    last_obs = obs[0]["observed_at"] if obs else None
    clocks = {
        "domain_tenure": {"since": reg_date, "note": "internet identifier age from RDAP registration; a domain can be old and recently acquired — domain age is NOT operational history"},
        "entity_tenure": {"since": None, "note": "legal-entity age requires registry sources (Tier-0, demand-gated); not derivable from domain data — reported as unknown until verified"},
        "relationship_tenure": {"since": None, "note": "how long demonstrably associated actors have been observed together; requires entity resolution (parked beyond demo scale)"},
        "operational_tenure": {"since": first_obs, "until": last_obs,
                               "note": "how long this specific commercial activity has been observed by EstCheck; gaps mean unobserved, not absent"},
    }
    return {
        "domain": domain,
        "first_observed": first_obs,
        "last_observed": last_obs,
        "observation_count": len(obs),
        "successful_observation_count": len(successful),
        "coverage_note": f"coverage is {len(successful)} successful observations between {first_obs or 'n/a'} and {last_obs or 'n/a'}; gaps mean unobserved, not absent",
        "tenure_clocks": clocks,
    }


def tenure_report(ledger: Ledger, domain: str) -> dict:
    domain = config.normalize_domain(domain)
    base = read_tenure_clocks(ledger, domain)
    graph = derive_entities(ledger, domain)
    co = co_occurrence_report(ledger, domain)
    return {
        **base,
        "timeline": graph["timeline"],
        "churn_event_count": len(graph["churn_events"]),
        "churn_events": graph["churn_events"],
        "co_occurrence_windows": co["windows"],
        "resolution_version": graph["resolution_version"],
    }
