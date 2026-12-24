"""Agent identity and delegated authority verification.

The question is not whether an agent can perform a task, or whether it holds an
endpoint. It is whether a stated principal conferred a stated scope of
commercial authority on a stated agent, within a stated period, and whether
that authority remains valid.

EstCheck verifies delegation evidence. It does not issue unrestricted
credentials and does not decide that an agent is trustworthy.
"""

from . import attestation as attestation_mod
from . import config

AUTHORITY_ESTABLISHED = "established"
AUTHORITY_NOT_ESTABLISHED = "not_established"
AUTHORITY_EXPIRED = "expired"
AUTHORITY_REVOKED = "revoked"
AUTHORITY_OUTSIDE_SCOPE = "outside_scope"
AUTHORITY_UNKNOWN = "unknown"


def _scope_allows(scope: dict, *, action, amount, domain) -> tuple[bool, str]:
    actions = scope.get("actions")
    if not isinstance(actions, list) or not actions:
        return False, "delegation scope states no permitted actions"
    if "*" not in actions and action not in actions:
        return False, f"action {action!r} is outside the delegated scope"
    if amount is not None:
        limit = scope.get("max_amount")
        if limit is None:
            return False, "delegation states no monetary limit; the requested amount is outside scope"
        try:
            if float(amount) > float(limit):
                return False, f"amount {amount} exceeds the delegated limit {limit}"
        except (TypeError, ValueError):
            return False, "amount or delegated limit is not numeric"
    if domain is not None:
        domains = scope.get("domains")
        if isinstance(domains, list) and domains and "*" not in domains:
            if config.normalize_domain(domain) not in [config.normalize_domain(d) for d in domains]:
                return False, f"domain {domain!r} is outside the delegated domain scope"
    return True, "within the delegated scope"


def verify_delegation(ledger, *, agent: str, action: str, at: str | None = None,
                      amount=None, domain=None, attestation_id=None,
                      public_key_pem=None) -> dict:
    """Verify a delegation claim for one action.

    Returns an authority verdict with the evidence that produced it and an
    explicit statement of what a successful check does not establish.
    """
    at = config.validate_timestamp(at or config.utcnow(), "at")
    if attestation_id:
        rows = [ledger.attestation(attestation_id)] if ledger.attestation(attestation_id) else []
    else:
        rows = ledger.attestations(subject=agent,
                                   assertion_type=attestation_mod.TYPE_AGENT_DELEGATION)
    rows = [row for row in rows if row]
    if not rows:
        return {
            "agent": agent, "action": action, "authority": AUTHORITY_UNKNOWN,
            "reason": "no delegation attestation is on record for this agent",
            "evidence_refs": [], "checked_at": at,
            "does_not_establish": ["that the agent lacks authority elsewhere; no record is not a denial"],
        }

    evidence = []
    expired = []
    for row in rows:
        check = attestation_mod.verify(row, ledger=ledger, public_key_pem=public_key_pem, at=at)
        evidence.append(check["attestation_id"])
        if check["status"] == attestation_mod.STATUS_REVOKED:
            continue
        if check["temporal_status"] == "expired":
            if row.get("subject") == agent:
                expired.append(row)
            continue
        if check["temporal_status"] == "not_yet_effective" or not check["ok"]:
            continue
        scope = row.get("scope") or {}
        if row.get("subject") != agent:
            continue
        allowed, reason = _scope_allows(scope, action=action, amount=amount, domain=domain)
        if allowed:
            return {
                "agent": agent,
                "operator": scope.get("operator"),
                "principal": scope.get("principal"),
                "represented_organization": scope.get("represented_organization"),
                "declared_capabilities": scope.get("capabilities"),
                "delegated_action": action,
                "authority": AUTHORITY_ESTABLISHED,
                "reason": reason,
                "attestation_id": row["id"],
                "evidence_refs": evidence,
                "effective_from": row.get("effective_from"),
                "expires_at": row.get("expires_at"),
                "checked_at": at,
                "establishes": ["a stated principal conferred this scope on this agent identifier",
                                "the delegation is signed and within its stated period"],
                "does_not_establish": [
                    "that the agent will act within its scope",
                    "that endpoint control implies authority to spend or contract",
                    "that the principal is solvent, honest, or itself authorised",
                ],
                "limitation": ("delegation is evidence about stated authority; it is not a guarantee "
                               "about behaviour and it is not an authority issuer"),
            }
        if row.get("expires_at") and at >= row["expires_at"]:
            return {"agent": agent, "action": action, "authority": AUTHORITY_EXPIRED,
                    "reason": f"delegation expired at {row['expires_at']}",
                    "attestation_id": row["id"], "evidence_refs": evidence, "checked_at": at,
                    "does_not_establish": ["that any earlier action was authorised"]}
        return {"agent": agent, "action": action, "authority": AUTHORITY_OUTSIDE_SCOPE,
                "reason": reason, "attestation_id": row["id"], "evidence_refs": evidence,
                "checked_at": at,
                "does_not_establish": ["that the agent acted outside authority on a prior occasion"]}

    if expired:
        return {
            "agent": agent, "action": action, "authority": AUTHORITY_EXPIRED,
            "reason": "the only delegation on record for this agent has expired",
            "expires_at": expired[0].get("expires_at"),
            "attestation_id": expired[0]["id"], "evidence_refs": evidence, "checked_at": at,
            "does_not_establish": ["that any action taken after expiry was authorised"],
        }
    return {
        "agent": agent, "action": action, "authority": AUTHORITY_NOT_ESTABLISHED,
        "reason": "delegation records exist but none currently verifies as active for this agent",
        "checked_at": at,
    }


def issue_delegation(ledger, *, principal: str, agent: str, actions: list,
                     operator=None, represented_organization=None, capabilities=None,
                     max_amount=None, domains=None, effective_from=None,
                     expires_at=None, evidence_refs=None) -> dict:
    """Record a delegation representation made by a principal and witnessed by EstCheck."""
    if not isinstance(actions, list) or not actions:
        raise ValueError("a delegation must state at least one action")
    scope = {
        "principal": principal,
        "operator": operator,
        "represented_organization": represented_organization,
        "actions": list(actions),
        "capabilities": list(capabilities or []),
        "max_amount": max_amount,
        "domains": list(domains or []),
        "granted_by": "principal_representation_witnessed_by_estcheck",
    }
    return attestation_mod.issue(
        ledger, issuer=principal, subject=agent,
        assertion_type=attestation_mod.TYPE_AGENT_DELEGATION,
        scope=scope,
        evidence_refs=evidence_refs or [f"principal:{principal}"],
        effective_from=effective_from, expires_at=expires_at)
