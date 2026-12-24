"""Commercial action profiles: what a specific decision needs, and what is missing.

A single undifferentiated verdict is wrong for commercial use. A counterparty can
be well understood for a small stored-value purchase and poorly understood for an
annual contract, and the difference is coverage, not sentiment. A profile states,
for one decision context:

- which evidence it needs (required surfaces, freshness, identity, contradictions);
- what this ledger actually has;
- which requirements are unmet, and why (absent, stale, unobserved, contradictory);
- whether the profile abstains, and on what.

A profile never authorises a transaction. `action_authorised` is always false and
is not configurable. A satisfied profile means "the evidence this decision context
requires is present and current", not "this counterparty is safe".

Requirements are declared in code because they are the product's opinion about
what each decision needs; the evidence behind them is not.
"""
from . import config

PROFILE_VERSION = 1

STATUS_SATISFIED = "requirements_satisfied"
STATUS_PARTIAL = "requirements_partially_satisfied"
STATUS_ABSTAIN = "abstained_insufficient_evidence"
STATUS_CONTRADICTION = "unresolved_contradiction"

DECISION_ABSTAIN = "abstain"
DECISION_PROCEED_WITH_EVIDENCE = "evidence_sufficient_for_context"

FRESH_DAYS = {"identity": 30, "terms": 14, "pricing": 7, "refund": 14,
              "cancellation": 14, "privacy": 30, "service": 14, "api_docs": 14}

PROFILES = {
    "counterparty_discovery": {
        "title": "Initial counterparty discovery",
        "decision_context": ("An actor has a domain or name and needs to know what is publicly "
                             "established about the commercial entity behind it."),
        "requires": {"identity_surface": False, "surfaces": ["terms"], "contradictions": False,
                     "attestation": None, "delegation": False},
        "review": "none",
        "not_established": ["legal identity", "solvency", "fulfilment record"],
    },
    "vendor_onboarding": {
        "title": "Vendor onboarding",
        "decision_context": ("An organisation is about to add a supplier to an approved list and "
                             "needs a defensible evidence trail for the decision."),
        "requires": {"identity_surface": True, "surfaces": ["terms", "privacy"],
                     "contradictions": True, "attestation": None, "delegation": False},
        "review": "human review of contradictions before approval",
        "not_established": ["legal identity", "financial standing", "regulatory status"],
    },
    "agent_mediated_purchase": {
        "title": "Agent-mediated purchase",
        "decision_context": ("An autonomous agent is about to buy from a merchant on a user's "
                             "behalf and needs the merchant's refund and terms representations."),
        "requires": {"identity_surface": True, "surfaces": ["terms", "refund"],
                     "contradictions": True, "attestation": None, "delegation": False},
        "review": "agent must surface unmet requirements to its principal",
        "not_established": ["that the purchase will be fulfilled", "price accuracy at checkout"],
    },
    "payment_acceptance": {
        "title": "Payment acceptance onboarding",
        "decision_context": ("A merchant is about to accept payments through a provider and needs "
                             "the provider's terms, fees and privacy representations."),
        "requires": {"identity_surface": True, "surfaces": ["terms", "pricing", "privacy"],
                     "contradictions": True, "attestation": None, "delegation": False},
        "review": "human review of pricing and terms before signing",
        "not_established": ["fee accuracy at contract", "regulatory licensing"],
    },
    "commercial_integration": {
        "title": "Commercial API integration",
        "decision_context": ("Engineering is about to depend on a third-party API and needs the "
                             "operator identity, documented capability and terms."),
        "requires": {"identity_surface": True, "surfaces": ["terms", "api_docs"],
                     "contradictions": False, "attestation": None, "delegation": False},
        "review": "none",
        "not_established": ["endpoint availability", "service levels", "data handling practice"],
    },
    "stored_value_transaction": {
        "title": "Stored-value / gift-card transaction",
        "decision_context": ("An actor is about to acquire stored value and needs the issuer's "
                             "terms, refund and cancellation representations."),
        "requires": {"identity_surface": True, "surfaces": ["terms", "refund", "cancellation"],
                     "contradictions": True, "attestation": None, "delegation": False},
        "review": "human review where a refund representation is absent",
        "not_established": ["issuer solvency", "redemption at third parties"],
    },
    "digital_service_procurement": {
        "title": "Digital service procurement",
        "decision_context": ("A buyer is selecting a software service and needs current pricing, "
                             "terms and the operator's identity."),
        "requires": {"identity_surface": True, "surfaces": ["terms", "pricing"],
                     "contradictions": False, "attestation": None, "delegation": False},
        "review": "none",
        "not_established": ["actual price at checkout", "contractual variation"],
    },
    "continuing_monitoring": {
        "title": "Continuing counterparty monitoring",
        "decision_context": ("An existing commercial relationship needs to know when a material "
                             "representation changes."),
        "requires": {"identity_surface": True, "surfaces": ["terms"],
                     "contradictions": False, "attestation": None, "delegation": False,
                     "monitor": True},
        "review": "human review of every consequential change",
        "not_established": ["that no change occurred while unobserved"],
    },
    "evidence_verification": {
        "title": "Evidence verification",
        "decision_context": ("A party holds an EstCheck artifact and needs to establish what it "
                             "cryptographically proves before relying on it."),
        "requires": {"identity_surface": False, "surfaces": [], "contradictions": False,
                     "attestation": None, "delegation": False, "artifact": True},
        "review": "none",
        "not_established": ["factual accuracy of the contents", "completeness of the corpus"],
    },
    "historical_dispute_investigation": {
        "title": "Historical dispute investigation",
        "decision_context": ("A disagreement concerns what a counterparty represented at an "
                             "earlier time, and the question is what was observed then."),
        "requires": {"identity_surface": True, "surfaces": ["terms"], "contradictions": False,
                     "attestation": None, "delegation": False, "history": True},
        "review": "human review of coverage before relying on an absence",
        "not_established": ["what the counterparty represented while unobserved"],
    },
}


def catalogue() -> dict:
    return {
        "profile_version": PROFILE_VERSION,
        "profiles": [{"name": name, **{k: v for k, v in body.items()}}
                     for name, body in sorted(PROFILES.items())],
        "action_authorised": False,
        "note": ("profiles describe the evidence a decision context needs; satisfying one is not "
                 "authorisation to transact and is not a guarantee of counterparty behaviour"),
    }


def _freshness(observed_at: str, surface: str, now: str) -> tuple[bool, float | None]:
    from .ledger import _hours_between

    def days_between(later: str, earlier: str) -> float | None:
        try:
            import time
            a = time.mktime(time.strptime(earlier, "%Y-%m-%dT%H:%M:%SZ"))
            b = time.mktime(time.strptime(later, "%Y-%m-%dT%H:%M:%SZ"))
        except (TypeError, ValueError):
            return None
        return (b - a) / 86400.0

    age = days_between(now, observed_at)
    if age is None:
        return False, None
    limit = FRESH_DAYS.get(surface, 14)
    return age <= limit, round(age, 2)


def assess(ledger, domain: str, profile_name: str, *, now: str | None = None,
           at: str | None = None) -> dict:
    """Evaluate one decision context against the evidence actually held."""
    if profile_name not in PROFILES:
        raise ValueError(f"unknown profile: {profile_name!r}")
    profile = PROFILES[profile_name]
    domain = config.normalize_domain(domain)
    now = config.validate_timestamp(now or config.utcnow(), "now")
    as_of = config.validate_timestamp(at, "at") if at else now
    history = ledger.history_at(domain, as_of)
    observations = history["observations"]
    by_surface: dict[str, dict] = {}
    for row in reversed(observations):
        by_surface.setdefault(row["source"].replace("surface:", ""), row)

    requirements = []
    for surface in profile["requires"]["surfaces"]:
        latest = by_surface.get(surface)
        if latest is None:
            requirements.append({
                "requirement": f"observed_{surface}", "met": False,
                "status": "not_observed",
                "detail": (f"no {surface} observation exists for this domain; that is an absence "
                           f"of evidence, not evidence that the representation does not exist")})
            continue
        fresh, age = _freshness(latest["observed_at"], surface, now)
        requirements.append({
            "requirement": f"observed_{surface}", "met": bool(fresh),
            "status": "current" if fresh else "stale",
            "observed_at": latest["observed_at"], "age_days": age,
            "freshness_limit_days": FRESH_DAYS.get(surface, 14),
            "observation_id": latest["id"], "source": latest["source"]})

    changes = ledger.changes(domain=domain, limit=200)
    material = [c for c in changes if c.get("consequential")]
    if profile["requires"].get("contradictions"):
        contradictions = ledger.contradictions(domain) if hasattr(ledger, "contradictions") else []
        requirements.append({
            "requirement": "no_unresolved_contradiction", "met": not contradictions,
            "status": "clear" if not contradictions else "unresolved",
            "detail": None if not contradictions else
                      "conflicting representations are preserved and remain unresolved",
            "count": len(contradictions)})

    if profile["requires"].get("monitor"):
        monitors = [m for m in ledger.monitors() if m["domain"] == domain and m["active"]]
        requirements.append({"requirement": "active_monitor", "met": bool(monitors),
                             "status": "present" if monitors else "absent",
                             "monitor_ids": [m["id"] for m in monitors]})

    if profile["requires"].get("history"):
        requirements.append({
            "requirement": "historical_coverage", "met": bool(history["observations"]),
            "status": "covered" if history["observations"] else "no_coverage",
            "first_in_window": history["coverage"]["first_in_window"],
            "surfaces_in_window": history["coverage"]["surfaces_in_window"]})

    if profile["requires"].get("artifact"):
        requirements.append({"requirement": "artifact_supplied", "met": False,
                             "status": "not_applicable",
                             "detail": "this profile applies to verifying a supplied artifact,"
                                       " not to a domain; use ops/verify_anchor.py or"
                                       " /v1/commitments"})

    unmet = [r for r in requirements if not r["met"]]
    if any(r["status"] == "unresolved" for r in requirements):
        status = STATUS_CONTRADICTION
    elif not unmet:
        status = STATUS_SATISFIED
    elif len(unmet) == len(requirements):
        status = STATUS_ABSTAIN
    else:
        status = STATUS_PARTIAL

    return {
        "profile_version": PROFILE_VERSION,
        "profile": profile_name,
        "title": profile["title"],
        "domain": domain,
        "as_of": as_of,
        "decision": (DECISION_ABSTAIN if status in (STATUS_ABSTAIN, STATUS_CONTRADICTION)
                     else DECISION_PROCEED_WITH_EVIDENCE),
        "status": status,
        "requirements": requirements,
        "unmet_requirements": [r["requirement"] for r in unmet],
        "consequential_changes_observed": len(material),
        "coverage": history["coverage"],
        "action_authorised": False,
        "review_required": profile["review"],
        "not_established_by_this_profile": profile["not_established"],
        "limitations": [
            "a satisfied profile means the required evidence is present and current, not that the"
            " counterparty will behave well",
            "this is not authorisation to transact and transfers no liability",
            "unobserved surfaces and unobserved periods are reported as such, not as clean",
        ] + history["limitations"],
    }
