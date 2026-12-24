import html
import re
import sqlite3
import uuid

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from . import config, engine, operator_review, trust, verdicts
from .api import valid_domain
from .engine import verify_domain
from .examples import EXAMPLE_NOTE, record_example
from .ledger import Ledger, SigningKeys, canonical_json, sha256_hex, utcnow
from .trust import SIGNATURE_V1, SIGNATURE_V2

NOT_VERIFIED = "NOT VERIFIED"
INDEPENDENT_TIMESTAMP = "NOT ESTABLISHED"
RULES_VERSION = "estcheck-rules-1.1"


class ReceiptSigningUnavailable(RuntimeError):
    pass


class EvidenceNotAuthenticated(ValueError):
    """Raised when a receipt would be signed over evidence that is not authenticated."""


class IntegritySuspended(RuntimeError):
    """Raised when ledger integrity has not been verified recently enough to issue receipts."""

ELEMENT_NAMES = (
    "legal_identity_corroboration",
    "domain_continuity",
    "material_contradictions",
    "settlement_beneficiary_status",
    "fulfillment_capability_status",
    "sanctions_screening",
    "corporate_registry",
)


def _elements(v: dict) -> list:
    signals = v.get("signals", [])
    material = v.get("material_flags", [])
    issuer = next((s for s in signals if s.get("signal") in ("verified_issuer", "issuer_not_in_fdic")), None)
    founding = next((s for s in signals if s.get("signal") in
                     ("consistent", "claims_future_year", "contradicted_by_registry",
                      "founding_after_registration", "unverifiable", "unverified",
                      "no_claim", "unparseable")), None)
    if founding and founding["signal"] == "claims_future_year":
        legal = {"element": "legal_identity_corroboration", "status": "CONTRADICTED", "detail": founding["note"]}
    elif founding and founding["signal"] == "contradicted_by_registry":
        legal = {"element": "legal_identity_corroboration", "status": "CONTRADICTED", "detail": founding["note"]}
    elif founding and founding["signal"] == "founding_after_registration":
        legal = {"element": "legal_identity_corroboration", "status": NOT_VERIFIED,
                 "detail": (founding["note"] + "; reported as a chronology, not a contradiction")}
    elif issuer and issuer["signal"] == "verified_issuer":
        legal = {"element": "legal_identity_corroboration", "status": NOT_VERIFIED,
                 "detail": "An FDIC exact-name match is not legal-identity corroboration. " + issuer["note"]}
    elif issuer and issuer["signal"] == "issuer_not_in_fdic":
        legal = {"element": "legal_identity_corroboration", "status": NOT_VERIFIED,
                 "detail": "A failed FDIC exact-name lookup is not a legal-identity finding. " + issuer["note"]}
    elif v.get("observation_count"):
        legal = {"element": "legal_identity_corroboration", "status": NOT_VERIFIED,
                 "detail": "no registry/issuer corroboration available; see per-signal evidence"}
    else:
        legal = {"element": "legal_identity_corroboration", "status": NOT_VERIFIED,
                 "detail": "no observations on record"}
    evidence = v.get("sources", {})
    answered = {name for name, ref in evidence.items()
                if ref.get("observation_outcome") in ("substantive", "not_found_scoped")}
    operational = sorted(name for name, ref in evidence.items()
                         if ref.get("observation_outcome") not in (None, "substantive", "not_found_scoped"))
    if answered.intersection({"rdap", "crtsh"}):
        continuity = {"element": "domain_continuity", "status": "OBSERVED",
                      "detail": f"first observed {v.get('first_observed')}; "
                                f"{v.get('substantive_observation_count', 0)} answered observations of "
                                f"{v.get('observation_count')} stored; last {v.get('latest_observed')}; "
                                f"churn events: {v.get('churn_event_count', 0)}"
                                + (f"; operational-only sources: {', '.join(operational)}" if operational else "")}
    else:
        continuity = {"element": "domain_continuity", "status": NOT_VERIFIED,
                      "detail": "no usable domain continuity evidence in the latest source observations"}
    if material:
        contradiction_status, contradiction_detail = "OBSERVED", "; ".join(material)
    elif v.get("verdict") == config.VERDICT_INSUFFICIENT:
        contradiction_status = NOT_VERIFIED
        contradiction_detail = "insufficient evidence to assess material contradictions"
    else:
        contradiction_status = "NONE OBSERVED"
        contradiction_detail = "no material contradictions in the evidence assessed; this is not clearance"
    contradictions = {"element": "material_contradictions", "status": contradiction_status,
                      "detail": contradiction_detail}
    return [
        legal,
        continuity,
        contradictions,
        {"element": "settlement_beneficiary_status", "status": NOT_VERIFIED,
         "detail": "escalation-tier element; not assessed in the essential signal tier"},
        {"element": "fulfillment_capability_status", "status": NOT_VERIFIED,
         "detail": "escalation-tier element; never established by any verdict"},
        {"element": "sanctions_screening", "status": NOT_VERIFIED,
         "detail": "not performed; this receipt is not a sanctions clearance"},
        {"element": "corporate_registry", "status": NOT_VERIFIED,
         "detail": "not performed; no corporate-registry source is in this methodology"},
    ]


def _dependency_block(ledger: Ledger, domain: str, v: dict) -> dict:
    sources = v.get("sources", {})
    head = ledger.last_record()
    return {
        "ledger_id": ledger.ledger_id(),
        "ledger_format_version": 2,
        "chain_head": ledger.chain_head(),
        "head_hash": head["record_hash"] if head else "0" * 64,
        "domain": domain,
        "rule_version": RULES_VERSION,
        "methodology_version": config.METHODOLOGY_VERSION,
        "record_hashes": sorted(ref["record_hash"] for ref in sources.values()),
        "observation_times": sorted(ref["observed_at"] for ref in sources.values()),
    }


def build_receipt(ledger: Ledger, domain: str, *, correction: dict | None = None,
                  allow_unauthenticated: bool = False) -> dict:
    domain = config.normalize_domain(domain)
    v = verify_domain(ledger, domain)
    evidence_summary = v.get("evidence", {})
    unsigned = evidence_summary.get("unsigned_sources", [])
    invalid = evidence_summary.get("invalid_signature_sources", [])
    if (unsigned or invalid) and not allow_unauthenticated:
        raise EvidenceNotAuthenticated(
            "cited evidence is not authenticated (unsigned: "
            + (", ".join(unsigned) or "none") + "; invalid signature: "
            + (", ".join(invalid) or "none")
            + "); no receipt was issued")
    evidence_refs = v.get("sources", {})
    evidence_hash = sha256_hex(canonical_json({
        "domain": domain,
        "verdict": v["verdict"],
        "signals": v["signals"],
        "material_flags": v["material_flags"],
        "unverified": v["unverified"],
        "churn_event_count": v["churn_event_count"],
        "sources": evidence_refs,
    }))
    last_anchor = ledger.last_anchor()
    integrity = ledger.integrity_state()
    receipt = {
        "schema_version": config.RECEIPT_SCHEMA_VERSION,
        "receipt_type": "domain_evidence",
        "receipt_id": uuid.uuid4().hex,
        "issued_at": utcnow(),
        "counterparty": {"domain": domain},
        "verdict": v["verdict"],
        "verdict_semantics": v["verdict_semantics"],
        "elements": _elements(v),
        "unverified": v["unverified"],
        "evidence": {
            "methodology_version": config.METHODOLOGY_VERSION,
            "rule_version": RULES_VERSION,
            "evidence_hash": evidence_hash,
            "sources": evidence_refs,
            "observation_count": v.get("observation_count", 0),
            "substantive_observation_count": v.get("substantive_observation_count", 0),
            "first_observed": v.get("first_observed"),
            "latest_observed": v.get("latest_observed"),
            "churn_event_count": v.get("churn_event_count", 0),
            "chain_head": ledger.chain_head(),
            "head_hash": (ledger.last_record() or {}).get("record_hash", "0" * 64),
            "ledger_id": ledger.ledger_id(),
            "dependencies": _dependency_block(ledger, domain, v),
            "authentication": {
                "all_cited_records_signed": evidence_summary.get("all_cited_authenticated", False),
                "unsigned_sources": unsigned,
                "invalid_signature_sources": invalid,
                "ledger": {
                    "ok": integrity.get("ok"),
                    "checked_at": integrity.get("checked_at"),
                    "fresh": integrity.get("fresh"),
                    "fully_authenticated": integrity.get("fully_authenticated"),
                    "legacy_unsigned_records": integrity.get("legacy_unsigned_records"),
                    "note": ("this ledger keeps historical records that were written before record "
                             "signing existed; they are not authenticated and are not relied on as "
                             "authenticated evidence"
                             if integrity.get("legacy_unsigned_records") else None),
                },
            },
            "last_anchor": ({key: last_anchor[key] for key in ("anchored_at", "chain_head", "head_hash")}
                            if last_anchor else None),
        },
        "time_semantics": {
            "T1_observation": {
                "first": v.get("first_observed"),
                "latest": v.get("latest_observed"),
                "note": "when the cited sources were observed",
            },
            "T2_issuance": "issued_at is set by this receipt and is signed with it",
            "T3_delivery": ("not part of this signed artifact: delivery and retrieval are "
                            "recorded by the issuer as separate, unsigned execution events"),
            "T4_decision": ("not part of this signed artifact: a relying party's decision time "
                            "must come from that party's own record"),
        },
        "disclaimer": config.RECEIPT_DISCLAIMER,
    }
    if not evidence_summary.get("all_cited_authenticated", False):
        receipt["unverified"].append(
            "cited evidence records are not all authenticated by a ledger signing key")
        receipt["evidence_override"] = {"allow_unauthenticated": True}
    if correction is not None:
        receipt["correction"] = correction
    return _sign(ledger, receipt)


def _sign(ledger: Ledger, receipt: dict) -> dict:
    receipt["signature_version"] = SIGNATURE_V2
    receipt["receipt_hash"] = sha256_hex(canonical_json(
        {k: v for k, v in receipt.items() if k not in ("receipt_hash", "signature", "key_id")}))
    try:
        receipt["signature"] = ledger.keys.sign(
            trust.signing_digest(trust.ARTIFACT_RECEIPT, SIGNATURE_V2, receipt["receipt_hash"]))
        receipt["key_id"] = ledger.keys.key_id()
    except (OSError, RuntimeError, ValueError) as exc:
        raise ReceiptSigningUnavailable("receipt signing unavailable") from exc
    if not receipt["signature"] or not receipt["key_id"]:
        raise ReceiptSigningUnavailable("receipt signing unavailable")
    return receipt


def issue_receipt(ledger: Ledger, domain: str, *, case_ref=None, expected_operator=None, example: bool = False,
                  delivery_key: str | None = None, allow_unauthenticated: bool = False,
                  force: bool = False) -> dict:
    if delivery_key is not None and (case_ref is not None or expected_operator is not None or example):
        raise ValueError("case receipts and examples cannot use API delivery")
    if case_ref is None and expected_operator is None:
        domain = config.normalize_domain(domain)
        if not valid_domain(domain):
            raise ValueError("invalid domain format")
        receipt = build_receipt(ledger, domain, allow_unauthenticated=allow_unauthenticated)
    else:
        domain = config.normalize_domain(domain)
        if not valid_domain(domain):
            raise ValueError("invalid domain format")
        if case_ref is None or expected_operator is None:
            raise ValueError("case reference and expected operator must be supplied together")
        expected_operator = operator_review.validate_case(case_ref, expected_operator)
        if example:
            result = record_example(ledger, domain)
        else:
            result = engine.observe_domain(ledger, domain)
        issued_at = utcnow()
        case = operator_review.assess(
            ledger, domain, case_ref, expected_operator, result["assessment"]["assessment_id"], issued_at
        )
        sources = case.pop("evidence")
        head = ledger.last_record()
        receipt = {
            "schema_version": config.RECEIPT_SCHEMA_VERSION,
            "receipt_type": "case_website_operator",
            "receipt_id": uuid.uuid4().hex,
            "issued_at": issued_at,
            "counterparty": {"domain": domain},
            "verdict": case["outcome"],
            "verdict_semantics": case["next_action"],
            "elements": [
                {"element": "website_operator", "status": case["website_operator"]["status"],
                 "detail": (
                     "Compares the application name with explicit operator statements in supplied example text. Not a live fetch."
                     if example else
                     "Compares the application name with explicit operator statements in the fetched website text."
                 )},
                *({"element": field, "status": status, "detail": "Outside the website name check."}
                  for field, status in case["verification_limits"].items()),
            ],
            "unverified": list(case["verification_limits"]),
            "evidence": {
                "methodology_version": operator_review.METHODOLOGY,
                "rule_version": RULES_VERSION,
                "evidence_hash": sha256_hex(canonical_json(sources)),
                "sources": {source["source"]: source for source in sources},
                "observation_count": len(sources),
                "substantive_observation_count": len(sources),
                "chain_head": ledger.chain_head(),
                "head_hash": head["record_hash"] if head else "0" * 64,
                "ledger_id": ledger.ledger_id(),
                "dependencies": {
                    "ledger_id": ledger.ledger_id(),
                    "chain_head": ledger.chain_head(),
                    "head_hash": head["record_hash"] if head else "0" * 64,
                    "domain": domain,
                    "rule_version": RULES_VERSION,
                    "methodology_version": operator_review.METHODOLOGY,
                    "record_hashes": sorted(source["record_hash"] for source in sources),
                    "assessment_hash": case.get("assessment_hash"),
                },
                "authentication": {
                    "all_cited_records_signed": True,
                    "enforced_by": "operator_review.assess verifies every cited record signature",
                    "unsigned_sources": [],
                    "invalid_signature_sources": [],
                },
                "last_anchor": (lambda a: ({key: a[key] for key in ("anchored_at", "chain_head", "head_hash")}
                                           if a else None))(ledger.last_anchor()),
            },
            "case_review": case,
            "time_semantics": {
                "T1_observation": {
                    "first": min([s["observed_at"] for s in sources], default=None),
                    "latest": max([s["observed_at"] for s in sources], default=None),
                    "note": "when the cited sources were observed",
                },
                "T2_issuance": "issued_at is set by this receipt and is signed with it",
                "T3_delivery": ("not part of this signed artifact: delivery and retrieval are "
                                "recorded by the issuer as separate, unsigned execution events"),
                "T4_decision": ("not part of this signed artifact: the case event chain records "
                                "the buyer's decision separately and is signed on its own"),
            },
            "disclaimer": config.RECEIPT_DISCLAIMER,
        }
        if example:
            receipt["scope_note"] = EXAMPLE_NOTE
        receipt = _sign(ledger, receipt)
    if not force:
        blocked, state = ledger.integrity_blocks_issuance()
        if blocked:
            raise IntegritySuspended(
                "ledger integrity is not currently verified: "
                + str(state.get("reason") or state.get("status")))
    else:
        receipt["integrity_override"] = {"force": True, "at": utcnow()}
        receipt = _sign(ledger, receipt)
    ledger.store_receipt(receipt, delivery_key=delivery_key)
    return receipt


def read_delivered_receipt(ledger: Ledger, receipt_id: str, api_key: str | None):
    # Return canonical stored JSON or the same non-disclosing error.
    if not api_key or ledger.api_key(api_key) is None:
        return 401, {"error": "valid API key required"}
    if re.fullmatch(r"[0-9a-f]{32}", receipt_id):
        payload = ledger.delivered_receipt(receipt_id, api_key)
        if payload is not None:
            try:
                ledger.record_delivery_event(receipt_id, "retrieved", channel="api",
                                             api_key=api_key, commit=True)
            except sqlite3.Error:
                pass
            return 200, payload
    return 404, {"error": "receipt not found"}


def _contract_problems(receipt: dict, receipt_type: str | None) -> list[str]:
    problems = []
    if receipt_type is None:
        problems.append("receipt type is unknown")
    elif not verdicts.verdict_allowed(receipt_type, receipt.get("verdict")):
        problems.append(f"verdict {receipt.get('verdict')!r} is not valid for {receipt_type}")
    elements = receipt.get("elements")
    if not isinstance(elements, list) or not elements:
        problems.append("element status list is missing")
    elif receipt_type == "domain_evidence":
        present = {element.get("element") for element in elements if isinstance(element, dict)}
        missing = [name for name in ELEMENT_NAMES if name not in present]
        if missing:
            problems.append("element status omitted for: " + ", ".join(missing))
    elif receipt_type == "case_website_operator" and not isinstance(receipt.get("case_review"), dict):
        problems.append("case receipt is missing its case review")
    if receipt.get("disclaimer") != config.RECEIPT_DISCLAIMER:
        problems.append("standing disclaimer was altered")
    if not isinstance(receipt.get("unverified"), list):
        problems.append("unverified list is missing")
    return problems


def _verify_dependencies(receipt: dict, ledger: Ledger) -> dict:
    dependencies = (receipt.get("evidence") or {}).get("dependencies")
    if not isinstance(dependencies, dict):
        return {"declared": False, "checked": False,
                "reason": "receipt does not declare its evidence dependencies"}
    failures = []
    ledger_id = ledger.ledger_id()
    if dependencies.get("ledger_id") != ledger_id:
        failures.append("receipt was issued from a different ledger identity")
    for record_hash in dependencies.get("record_hashes") or []:
        row = ledger.conn.execute("SELECT * FROM observations WHERE record_hash=?",
                                  (record_hash,)).fetchone()
        if row is None:
            failures.append(f"cited record {record_hash[:12]} is not in this ledger")
            continue
        auth = trust.record_authentication(dict(row), ledger.keys.keyring())
        if auth["status"] != trust.EVIDENCE_AUTHENTICATED:
            failures.append(f"cited record {record_hash[:12]} is {auth['status']}")
    return {"declared": True, "checked": True, "ok": not failures, "failures": failures}


def verify_receipt(receipt: dict, ledger: Ledger | None = None, public_key_pem: str | None = None) -> dict:
    """Verify a receipt and report each property it established.

    `ok` means: the body is structurally valid, its hash matches, its signature
    verifies under the supplied or local key, and it obeys the receipt contract.
    It does not mean the evidence was authenticated, sufficient, or true; those
    are reported separately and, where a ledger is supplied, actually checked.
    """
    properties = {
        "structure_valid": False, "hash_valid": False, "signature_valid": False,
        "issuer_key_match": False, "contract_valid": False,
        "evidence_dependencies_declared": False, "evidence_dependencies_valid": None,
        "evidence_claimed_authenticated": None,
    }
    if not isinstance(receipt, dict) or receipt.get("schema_version") != config.RECEIPT_SCHEMA_VERSION:
        return {"ok": False, "status": trust.STATUS_INVALID_INPUT, "reason": "invalid_receipt_schema",
                "properties": properties, "limitations": ["receipt schema is not supported"]}
    required = ("receipt_id", "issued_at", "counterparty", "verdict", "verdict_semantics",
                "elements", "unverified", "evidence", "disclaimer")
    if any(key not in receipt for key in required):
        return {"ok": False, "status": trust.STATUS_INTEGRITY_FAILURE,
                "reason": "receipt_missing_required_fields", "receipt_id": receipt.get("receipt_id"),
                "properties": properties, "limitations": []}
    properties["structure_valid"] = True
    unsigned_body = {k: v for k, v in receipt.items()
                     if k not in ("receipt_hash", "signature", "key_id")}
    expected = sha256_hex(canonical_json(unsigned_body))
    if expected != receipt.get("receipt_hash"):
        return {"ok": False, "status": trust.STATUS_INTEGRITY_FAILURE,
                "reason": "receipt_hash_mismatch", "receipt_id": receipt.get("receipt_id"),
                "properties": properties, "limitations": []}
    properties["hash_valid"] = True
    signature_version = int(receipt.get("signature_version") or SIGNATURE_V1)
    signature = receipt.get("signature", "")
    if public_key_pem:
        try:
            pub_obj = serialization.load_pem_public_key(public_key_pem.encode())
            if not isinstance(pub_obj, Ed25519PublicKey):
                return {"ok": False, "status": trust.STATUS_MISSING_TRUST,
                        "reason": "invalid_public_key", "properties": properties,
                        "limitations": []}
            pem = pub_obj.public_bytes(serialization.Encoding.PEM,
                                       serialization.PublicFormat.SubjectPublicKeyInfo)
        except (ValueError, TypeError, UnsupportedAlgorithm):
            return {"ok": False, "status": trust.STATUS_MISSING_TRUST,
                    "reason": "invalid_public_key", "properties": properties, "limitations": []}
        if sha256_hex(pem.decode())[:16] != receipt.get("key_id"):
            return {"ok": False, "status": trust.STATUS_AUTHENTICATION_FAILURE,
                    "reason": "key_id_mismatch", "receipt_id": receipt.get("receipt_id"),
                    "properties": properties,
                    "limitations": ["the supplied key did not issue this receipt"]}
        properties["issuer_key_match"] = True
        signature_ok = trust.verify_artifact(pub_obj, trust.ARTIFACT_RECEIPT, expected,
                                             signature, signature_version)
        key_note = "external_public_key"
        mode = trust.MODE_EXTERNAL
    elif ledger is not None:
        pub_obj = ledger.keys.keyring().get(receipt.get("key_id", ""))
        signature_ok = (trust.verify_artifact(pub_obj, trust.ARTIFACT_RECEIPT, expected,
                                              signature, signature_version)
                        if pub_obj else False)
        properties["issuer_key_match"] = pub_obj is not None
        key_note = "keyring" if pub_obj else "unknown_key_id"
        mode = trust.MODE_TRUST_STORE
    else:
        return {"ok": False, "status": trust.STATUS_MISSING_TRUST,
                "reason": "no_verification_key", "properties": properties,
                "limitations": ["no trust material was supplied"]}
    if not signature_ok:
        return {"ok": False, "status": trust.STATUS_AUTHENTICATION_FAILURE,
                "reason": "signature_invalid", "receipt_id": receipt.get("receipt_id"),
                "key_source": key_note, "properties": properties, "limitations": []}
    properties["signature_valid"] = True
    receipt_type = verdicts.receipt_type_of(receipt)
    problems = _contract_problems(receipt, receipt_type)
    properties["contract_valid"] = not problems
    evidence = receipt.get("evidence") or {}
    properties["evidence_dependencies_declared"] = isinstance(evidence.get("dependencies"), dict)
    auth = evidence.get("authentication") or {}
    properties["evidence_claimed_authenticated"] = auth.get("all_cited_records_signed")
    dependency_report = {"declared": properties["evidence_dependencies_declared"], "checked": False}
    if ledger is not None:
        dependency_report = _verify_dependencies(receipt, ledger)
        properties["evidence_dependencies_valid"] = dependency_report.get("ok")
    limitations = ["the receipt signature authenticates the issuing key and the content, "
                   "not the accuracy of what a source said"]
    if not properties["evidence_dependencies_declared"]:
        limitations.append("this receipt does not declare which evidence records it depends on")
    if properties["evidence_claimed_authenticated"] is not True:
        limitations.append("the receipt does not claim that its cited evidence is authenticated")
    dependencies_failed = properties["evidence_dependencies_valid"] is False
    if dependencies_failed:
        limitations.append(
            "the evidence this receipt relies on is not the evidence this ledger holds: "
            + "; ".join(dependency_report.get("failures") or ["dependency check failed"]))
    signature_only = (properties["structure_valid"] and properties["hash_valid"]
                      and properties["signature_valid"] and properties["issuer_key_match"]
                      and properties["contract_valid"])
    ok = signature_only and not dependencies_failed
    reason = "; ".join(problems)
    if dependencies_failed:
        reason = ("; ".join(filter(None, [reason] + (dependency_report.get("failures") or [])))
                  or "evidence dependencies do not verify")
    return {
        "ok": ok,
        "signature_only_ok": signature_only,
        "status": trust.STATUS_OK if ok else trust.STATUS_INTEGRITY_FAILURE,
        "receipt_id": receipt.get("receipt_id"),
        "receipt_type": receipt_type,
        "receipt_hash": expected,
        "key_id": receipt.get("key_id"),
        "key_source": key_note,
        "signature_version": signature_version,
        "verification_mode": mode,
        "independent_timestamp": INDEPENDENT_TIMESTAMP,
        "properties": properties,
        "contract_problems": problems,
        "dependencies": dependency_report,
        "limitations": limitations,
        "reason": reason or None,
    }


def render_markdown(r: dict) -> str:
    lines = [
        f"# EstCheck Counterparty Evidence Receipt — {r['counterparty']['domain']}",
        f"**Receipt ID:** `{r['receipt_id']}` · **Issued:** {r['issued_at']} · **Methodology:** {r['evidence']['methodology_version']}",
        f"**Verdict:** {r['verdict']} — *{r['verdict_semantics']}*",
        "",
    ]
    if r.get("scope_note"):
        lines += [r["scope_note"], ""]
    lines.append("## Element status (NOT VERIFIED is printed, never omitted)")
    case = r.get("case_review")
    if case:
        # Treat external names as text when a case summary is pasted into a ticket.
        names = ", ".join(case["website_operator"]["observed_names"]) or NOT_VERIFIED
        heading = lines.index("## Element status (NOT VERIFIED is printed, never omitted)")
        lines[heading:heading] = [
            f"- Case reference: `{case['case_reference']}`",
            f"- Application operator: {html.escape(case['expected_operator']).replace('`', '&#96;').replace('[', '&#91;')}",
            f"- Website operator claims: {html.escape(names)}",
            f"- RDAP registration: {case['domain_history']['rdap_registration'] or NOT_VERIFIED}",
            f"- Earliest certificate returned: {case['domain_history']['earliest_certificate_returned'] or NOT_VERIFIED}",
            "",
        ]
    for e in r["elements"]:
        lines.append(f"- **{e['element']}**: {e['status']} — {e['detail']}")
    lines += ["", "## Explicitly NOT verified"]
    for u in r.get("unverified", []):
        lines.append(f"- {u}")
    ev = r["evidence"]
    lines += ["", "## Evidence", f"- evidence hash: `{ev['evidence_hash']}`",
              f"- observations: {ev.get('observation_count')}",
              "- The signature authenticates the issuing key and receipt content. The issue time is not independently timestamped."]
    if "chain_head" in ev:
        lines.append(f"- ledger head recorded at issuance: {ev['chain_head']}")
        lines.append(f"- first {ev.get('first_observed')} · last {ev.get('latest_observed')} · churn events {ev.get('churn_event_count')}")
    for k, s in (ev.get("sources") or {}).items():
        status = f" {s['status']} ·" if "status" in s else ""
        lines.append(f"- {k}:{status} `{str(s.get('record_hash', ''))[:16]}…` observed {s.get('observed_at')} via {s.get('fetch_method')} (HTTP {s.get('http_status')}, {s.get('provenance_class')})")
    lines += ["", "## Disclaimer", r["disclaimer"], "",
              f"**Signed receipt identifier:** `{r['receipt_hash']}` · key `{r['key_id']}` · signature `{r['signature'][:32]}…`",
              "Verify: `python3 ledger.py verify-receipt <file> --public-key <published_pub.pem>`"]
    return "\n".join(lines) + "\n"
