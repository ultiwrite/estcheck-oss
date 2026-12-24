"""Commercial action policy evaluation.

A policy states which evidence an authorized decision-maker requires before a
particular commercial action. Evaluation reports what the evidence satisfies,
what it does not, what remains unknown, and what is expired. It never
authorizes the action: the output always carries a decision-authority
statement, because EstCheck supplies decision infrastructure, not decisions.
"""

from . import attestation as attestation_mod
from . import config, delegation as delegation_mod, temporal

POLICY_VERSION = "estcheck-policy-1"

SATISFIED = "satisfied"
UNSATISFIED = "unsatisfied"
UNKNOWN = "unknown"
EXPIRED = "expired"
CONTRADICTION = "contradiction"

OUTCOME_SATISFIED = "requirements_satisfied"
OUTCOME_PARTIAL = "requirements_partially_satisfied"
OUTCOME_VERIFY = "additional_verification_required"
OUTCOME_REVIEW = "human_review_required"
OUTCOME_CONTRADICTION = "material_contradiction"
OUTCOME_EXPIRED = "evidence_expired"
OUTCOME_INSUFFICIENT = "insufficient_evidence"
OUTCOME_ABSTAINED = "abstained"

REQUIREMENT_TYPES = (
    "identity_supported",
    "registration_observed",
    "evidence_freshness",
    "capability_observed",
    "representation_observed",
    "no_material_contradiction",
    "attestation_valid",
    "delegation_valid",
)

MAX_REQUIREMENTS = 25


def validate_policy(policy: dict) -> dict:
    if not isinstance(policy, dict):
        raise ValueError("policy must be an object")
    if policy.get("policy_version") != POLICY_VERSION:
        raise ValueError(f"policy_version must be {POLICY_VERSION!r}")
    requirements = policy.get("requirements")
    if not isinstance(requirements, list) or not requirements:
        raise ValueError("policy requires a non-empty requirements list")
    if len(requirements) > MAX_REQUIREMENTS:
        raise ValueError(f"at most {MAX_REQUIREMENTS} requirements are accepted")
    for index, requirement in enumerate(requirements):
        if not isinstance(requirement, dict):
            raise ValueError(f"requirement {index} must be an object")
        kind = requirement.get("type")
        if kind not in REQUIREMENT_TYPES:
            raise ValueError(f"unknown requirement type: {kind!r}")
        if kind == "evidence_freshness":
            days = requirement.get("max_age_days")
            if not isinstance(days, int) or days <= 0:
                raise ValueError("evidence_freshness requires a positive max_age_days")
        if kind == "capability_observed" and not requirement.get("capability"):
            raise ValueError("capability_observed requires a capability")
        if kind == "attestation_valid" and requirement.get("assertion_type") not in attestation_mod.TYPES:
            raise ValueError("attestation_valid requires a known assertion_type")
        if kind == "delegation_valid":
            if not requirement.get("agent") or not requirement.get("action"):
                raise ValueError("delegation_valid requires agent and action")
    return policy


def _latest_observation(ledger, domain, source):
    for row in ledger.observations(domain=domain, source=source, limit=1):
        if row.get("payload") and not row["payload"].get("error"):
            return row
    return None


def _evaluate_requirement(ledger, domain, requirement, at, context):
    from . import attestation as att_mod
    from . import engine
    kind = requirement["type"]

    if kind == "identity_supported":
        claims = ledger.assertions(domain=domain)
        operators = [a for a in claims if a["assertion_type"] == "operator_disclosure"]
        issuers = [a for a in claims if a["assertion_type"] == "issuer_disclosure"]
        if operators or issuers:
            refs = [a["observation_id"] for a in (operators + issuers)]
            return {"status": SATISFIED, "detail": "a commercial identity representation was observed",
                    "evidence_refs": refs,
                    "limitation": "a self-described operator or issuer is a claim, not corroboration"}
        rdap = _latest_observation(ledger, domain, "rdap")
        if rdap:
            return {"status": UNKNOWN, "detail": "a domain registration was observed but no identity representation was extracted",
                    "evidence_refs": [rdap["id"]],
                    "limitation": "domain registration is not legal-entity identity"}
        return {"status": UNKNOWN, "detail": "no identity representation is on record",
                "evidence_refs": []}

    if kind == "registration_observed":
        source = requirement.get("source")
        sources = [source] if source else ["rdap", "fdic"]
        seen, refs = [], []
        for name in sources:
            obs = _latest_observation(ledger, domain, name)
            if obs:
                seen.append(name)
                refs.append(obs["id"])
        if seen:
            return {"status": SATISFIED, "detail": f"registration observation present from {', '.join(seen)}",
                    "evidence_refs": refs,
                    "limitation": "an observation of a registration is not a current legal standing check"}
        attempts = [a for a in ledger.retrieval_attempts(domain=domain) if a["source"] in sources]
        if attempts and all(a["ok"] == 0 for a in attempts):
            return {"status": UNKNOWN, "detail": "registration sources were unavailable; absence is not a negative finding",
                    "evidence_refs": []}
        return {"status": UNKNOWN, "detail": "no registration observation is on record", "evidence_refs": []}

    if kind == "evidence_freshness":
        max_age = requirement["max_age_days"]
        sources = requirement.get("sources") or ["rdap", "site"]
        results, worst = [], SATISFIED
        for name in sources:
            obs = _latest_observation(ledger, domain, name)
            if obs is None:
                results.append({"source": name, "status": UNKNOWN})
                worst = UNKNOWN if worst == SATISFIED else worst
                continue
            block = temporal.build_temporal(retrieval_time=obs["observed_at"], assertion_time=obs["observed_at"])
            cur = temporal.currency(block, at, max_age)
            status = SATISFIED if cur["status"] == temporal.CURRENT else EXPIRED
            if status == EXPIRED:
                worst = EXPIRED
            elif worst == SATISFIED and status == UNKNOWN:
                worst = UNKNOWN
            results.append({"source": name, "status": status, "age_days": cur["age_days"],
                            "observation_id": obs["id"]})
        return {"status": worst, "detail": "per-source freshness evaluated", "sources": results,
                "evidence_refs": [r["observation_id"] for r in results if r.get("observation_id")],
                "limitation": "freshness describes retrieval time, not whether the page's content changed"}

    if kind == "capability_observed":
        capability = requirement["capability"]
        found = [a for a in ledger.assertions(domain=domain)
                 if a["assertion_type"] == "capability_declaration"
                 and a["value"].get("capability") == capability]
        if found:
            return {"status": SATISFIED,
                    "detail": f"capability '{capability}' was declared on an observed surface",
                    "evidence_refs": [a["observation_id"] for a in found],
                    "limitation": "a declaration is not a tested capability"}
        return {"status": UNKNOWN, "detail": f"no declaration of '{capability}' was observed",
                "evidence_refs": []}

    if kind == "representation_observed":
        wanted = requirement.get("assertion_type")
        rows = ledger.assertions(domain=domain, assertion_type=wanted) if wanted else ledger.assertions(domain=domain)
        if rows:
            return {"status": SATISFIED, "detail": f"{len(rows)} representation(s) observed",
                    "evidence_refs": [a["observation_id"] for a in rows],
                    "limitation": "an observed representation is not necessarily current or true"}
        return {"status": UNKNOWN, "detail": "no matching representation is on record",
                "evidence_refs": []}

    if kind == "no_material_contradiction":
        verdict = engine.verify_domain(ledger, domain)
        flags = list(verdict.get("material_flags") or [])
        from . import verdict as verdict_mod
        for item in ledger.assertions(domain=domain,
                                      assertion_type="founding_year"):
            signal = verdict_mod.founding_year_signal(
                (item.get("value") or {}).get("year"), None)
            if signal.get("signal") == "claims_future_year":
                flags.append(signal["note"] + f" (assertion {item['observation_id']})")
        if flags:
            return {"status": CONTRADICTION, "detail": "; ".join(flags),
                    "evidence_refs": [r.get("record_hash") for r in verdict.get("sources", {}).values()
                                      if r.get("record_hash")]}
        if verdict.get("verdict") == config.VERDICT_INSUFFICIENT:
            return {"status": UNKNOWN, "detail": "insufficient evidence to assess contradictions",
                    "evidence_refs": []}
        return {"status": SATISFIED, "detail": "no material contradiction was observed",
                "evidence_refs": []}

    if kind == "attestation_valid":
        subject = requirement.get("subject") or domain
        rows = ledger.attestations(subject=subject,
                                   assertion_type=requirement["assertion_type"])
        if not rows:
            return {"status": UNKNOWN, "detail": "no matching attestation is on record",
                    "evidence_refs": []}
        for row in rows:
            check = att_mod.verify(row, ledger=ledger, at=at)
            if check["ok"]:
                if requirement.get("max_age_days"):
                    block = temporal.build_temporal(assertion_time=row["issued_at"],
                                                    retrieval_time=row["issued_at"])
                    if temporal.currency(block, at, requirement["max_age_days"])["status"] != temporal.CURRENT:
                        return {"status": EXPIRED, "detail": "the attestation is older than the policy allows",
                                "evidence_refs": [row["id"]], "attestation": check}
                return {"status": SATISFIED, "detail": "an active attestation verifies",
                        "evidence_refs": [row["id"]], "attestation": check,
                        "limitation": "an attestation records a representation; it does not verify the fact"}
            if check["temporal_status"] == "expired":
                return {"status": EXPIRED, "detail": "the attestation has expired",
                        "evidence_refs": [row["id"]], "attestation": check}
        return {"status": UNSATISFIED, "detail": "no matching attestation currently verifies",
                "evidence_refs": [row["id"] for row in rows]}

    if kind == "delegation_valid":
        check = delegation_mod.verify_delegation(
            ledger, agent=requirement["agent"], action=requirement["action"],
            at=at, amount=requirement.get("max_amount"),
            domain=requirement.get("domain"),
            attestation_id=requirement.get("attestation_id"))
        status = SATISFIED if check["authority"] == delegation_mod.AUTHORITY_ESTABLISHED else (
            EXPIRED if check["authority"] == delegation_mod.AUTHORITY_EXPIRED else
            UNSATISFIED if check["authority"] in (delegation_mod.AUTHORITY_REVOKED,
                                                  delegation_mod.AUTHORITY_OUTSIDE_SCOPE,
                                                  delegation_mod.AUTHORITY_NOT_ESTABLISHED)
            else UNKNOWN)
        return {"status": status, "detail": check["reason"],
                "evidence_refs": check.get("evidence_refs") or [], "delegation": check,
                "limitation": "delegation evidence establishes a stated authority, not the agent's behaviour"}

    return {"status": UNKNOWN, "detail": "unsupported requirement", "evidence_refs": []}


def evaluate(ledger, domain: str, policy: dict, *, at: str | None = None) -> dict:
    validate_policy(policy)
    at = config.validate_timestamp(at or config.utcnow(), "at")
    results = []
    for requirement in policy["requirements"]:
        outcome = _evaluate_requirement(ledger, config.normalize_domain(domain),
                                        requirement, at, policy.get("context"))
        results.append({"requirement": requirement, **outcome})

    statuses = [r["status"] for r in results]
    if CONTRADICTION in statuses:
        outcome = OUTCOME_CONTRADICTION
    elif EXPIRED in statuses:
        outcome = OUTCOME_EXPIRED
    elif all(s == SATISFIED for s in statuses):
        outcome = OUTCOME_SATISFIED
    elif all(s == UNSATISFIED for s in statuses):
        outcome = OUTCOME_INSUFFICIENT
    elif SATISFIED in statuses and UNKNOWN in statuses:
        outcome = OUTCOME_PARTIAL
    elif UNSATISFIED in statuses:
        outcome = OUTCOME_INSUFFICIENT
    else:
        outcome = OUTCOME_VERIFY

    additional = []
    for item in results:
        if item["status"] == UNKNOWN:
            additional.append({"requirement": item["requirement"]["type"],
                               "why": item.get("detail")})
    return {
        "policy_version": POLICY_VERSION,
        "policy_name": policy.get("name"),
        "domain": config.normalize_domain(domain),
        "evaluated_at": at,
        "outcome": outcome,
        "satisfied": [r for r in results if r["status"] == SATISFIED],
        "unsatisfied": [r for r in results if r["status"] == UNSATISFIED],
        "unknown": [r for r in results if r["status"] == UNKNOWN],
        "expired": [r for r in results if r["status"] == EXPIRED],
        "contradictions": [r for r in results if r["status"] == CONTRADICTION],
        "additional_verification": additional,
        "requirements": results,
        "action_authorized": False,
        "action_authorised": False,
        "decision_authority": ("EstCheck evaluates evidence against a stated policy. It does not "
                               "authorize, execute, or block the commercial action; the authorized "
                               "actor remains responsible for the decision."),
        "limitations": ["policy evaluation is only as good as the requirements written into it",
                        "a satisfied policy does not establish trustworthiness or future performance"],
    }
