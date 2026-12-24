"""Evidence for a merchant website-operator underwriting control."""

import re
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

from . import claims, config, trust
from .ledger import canonical_json, observation_hash, sha256_hex, strict_loads

METHODOLOGY = "website-operator-review.v1"
FRESHNESS = timedelta(hours=24)
NOT_VERIFIED = "NOT VERIFIED"


def _name(value):
    return " ".join(value.split()).rstrip(".").casefold()


def validate_case(case_ref, expected_operator):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", case_ref):
        raise ValueError("case reference must be an opaque ID of up to 128 characters")
    operator = expected_operator.strip()
    if not 2 <= len(operator) <= 160 or not operator.isprintable() or not any(c.isalnum() for c in operator):
        raise ValueError("expected operator must be a printable business name of 2–160 characters")
    return operator


def _recent(timestamp, now):
    try:
        observed = datetime.fromisoformat(timestamp)
    except (TypeError, ValueError):
        return False
    return observed.tzinfo is not None and timedelta(0) <= now - observed <= FRESHNESS


def _public_site_host(value):
    try:
        url = urlsplit(value)
        if url.scheme == "https" and not url.username and not url.password and url.port in (None, 443):
            return url.hostname
    except (ValueError, TypeError):
        pass
    return None


def _source_status(row, now):
    payload = row["payload"]
    failure = payload.get("failure_class")
    if row["fetch_method"] == "wayback-snapshot":
        return "ARCHIVED"
    if failure == "retired" or str(failure).startswith("skipped_"):
        return "NOT RUN"
    if row["fetch_method"] == "fixture":
        return "FIXTURE"
    if row["fetch_method"] == "example":
        if row["http_status"] != 200 or failure != "ok":
            return "UNAVAILABLE"
        if not _recent(row["observed_at"], now) or not _recent(payload.get("fetched_at"), now):
            return "STALE"
        return "EXAMPLE"
    if failure == "not_found_scoped":
        return "SCOPED NO MATCH"
    if row["http_status"] != 200 or failure != "ok":
        return "UNAVAILABLE"
    if row["provenance_class"] != config.PROVENANCE_LIVE or row["fetch_method"] != "direct":
        return "OUTSIDE LIVE SCOPE"
    if not _recent(row["observed_at"], now) or not _recent(payload.get("fetched_at"), now):
        return "STALE"
    return "LIVE OBSERVED"


def _source_reference(row, status):
    payload = row["payload"]
    provenance = row["provenance_class"]
    if status == "ARCHIVED":
        provenance = config.PROVENANCE_ARCHIVED
    return {
        "source": row["source"],
        "status": status,
        "observed_at": row["observed_at"],
        "fetched_at": payload.get("fetched_at"),
        "fetch_method": row["fetch_method"],
        "http_status": row["http_status"],
        "provenance_class": provenance,
        "upstream": payload.get("upstream"),
        "source_query_scope": row["negative_evidence"] if status == "SCOPED NO MATCH" else None,
        "record_hash": row["record_hash"],
    }


def assess(ledger, domain, case_ref, expected_operator, assessment_id, issued_at):
    """Evaluate only observations from the specified stored assessment."""
    expected_operator = validate_case(case_ref, expected_operator)
    domain = config.normalize_domain(domain)
    assessment = ledger.assessment(assessment_id)
    if assessment is None or assessment["domain"] != domain:
        raise ValueError("assessment is missing or belongs to a different domain")
    hashes = strict_loads(assessment["evidence_record_hashes"])
    record = {key: assessment[key] for key in ("id", "assessed_at", "domain", "verdict", "prev_assessment_hash")}
    record.update(payload=strict_loads(assessment["payload"]), evidence_record_hashes=hashes)
    if sha256_hex(record["prev_assessment_hash"] + canonical_json(record)) != assessment["record_hash"]:
        raise ValueError("assessment hash does not match its recorded data")
    rows = ledger.observations(domain=domain, record_hashes=hashes)
    by_source = {row["source"]: row for row in rows}
    if not hashes or len(by_source) != len(hashes) or {row["record_hash"] for row in rows} != set(hashes):
        raise ValueError("assessment observation references are incomplete or ambiguous")

    keyring = ledger.keys.keyring()
    authentication = []
    for row in rows:
        auth = trust.record_authentication(row, keyring)
        if observation_hash(row) != row["record_hash"]:
            raise ValueError("an assessment observation failed hash verification")
        if auth["status"] != trust.EVIDENCE_AUTHENTICATED:
            raise ValueError("an assessment observation is not authenticated: " + str(auth["reason"]))
        authentication.append({"source": row["source"], "record_hash": row["record_hash"],
                               "status": auth["status"], "key_id": auth["key_id"],
                               "signature_version": auth["signature_version"]})

    now = datetime.fromisoformat(issued_at).astimezone(UTC)
    status = {name: _source_status(row, now) for name, row in by_source.items()}
    if "FIXTURE" in status.values():
        raise ValueError("fixture observations cannot be used to issue an evidence receipt")

    site = by_source.get("site", {}).get("payload", {})
    host = _public_site_host(site.get("final_url") or site.get("url") or "")
    bare_domain = domain.removeprefix("www.")
    site_readable = status.get("site") in ("LIVE OBSERVED", "EXAMPLE")
    if site_readable and host not in (bare_domain, "www." + bare_domain):
        status["site"] = "OUTSIDE REQUESTED DOMAIN"
        site_readable = False
    candidates = {}
    if site_readable:
        for name in claims.explicit_operators(site.get("content", "")):
            candidates.setdefault(_name(name), name)
    next_action = "Continue the buyer's normal underwriting workflow."
    if len(candidates) > 1:
        operator_status = "AMBIGUOUS OPERATOR CLAIMS"
        outcome = "REVIEW REQUIRED"
        next_action = "Assign an underwriting reviewer to reconcile the website's operator claims."
    elif not candidates:
        operator_status = NOT_VERIFIED
        outcome = "INSUFFICIENT EVIDENCE"
        next_action = "Obtain current operator evidence or record the evidence gap in the underwriting case."
    elif _name(expected_operator) in candidates:
        operator_status = "WEBSITE NAME MATCH"
        outcome = "NAME CHECK COMPLETE"
    else:
        operator_status = "WEBSITE NAME DISCREPANCY"
        outcome = "REVIEW REQUIRED"
        next_action = "Assign an underwriting reviewer to reconcile the application and website names."

    rdap = by_source.get("rdap", {}).get("payload", {})
    registration = (rdap.get("events") or {}).get("registration") if status.get("rdap") == "LIVE OBSERVED" else None
    cert_log = by_source.get("crtsh", {}).get("payload", {})
    first_cert = (cert_log.get("first_cert") or {}).get("not_before") if status.get("crtsh") == "LIVE OBSERVED" else None
    references = [_source_reference(by_source[name], status[name]) for name in sorted(by_source)]
    return {
        "assessment_id": assessment["id"],
        "assessment_hash": assessment["record_hash"],
        "assessed_at": assessment["assessed_at"],
        "case_reference": case_ref,
        "expected_operator": expected_operator,
        "website_operator": {"status": operator_status, "observed_names": list(candidates.values()), "observed_host": host},
        "outcome": outcome,
        "next_action": next_action,
        "domain_history": {"rdap_registration": registration, "earliest_certificate_returned": first_cert},
        "verification_limits": dict.fromkeys((
            "legal_operator_identity", "legal_entity_tenure", "operational_tenure",
            "relationship_tenure", "uninterrupted_domain_control", "sanctions",
            "settlement_beneficiary", "fulfillment_capability", "corporate_registry",
        ), NOT_VERIFIED),
        "evidence": references,
        "evidence_authentication": authentication,
    }
