import time
import uuid

from . import config, verdict
from .ledger import Ledger

Q_UNRESOLVED = "unresolved"
Q_PARTIAL = "partially_resolved"
Q_CORROBORATED = "corroborated"
Q_CONTRADICTED = "contradicted"
Q_SUPERSEDED = "superseded"
Q_DEFERRED = "deferred"
Q_NOT_RESOLVABLE = "not_resolvable_with_available_evidence"

DEFAULT_BUDGET = {"max_questions": 6, "max_seconds": 60.0, "max_requests": 12}


def run_investigation(ledger: Ledger, domain: str, observe_result: dict, budget=None) -> dict:
    budget = {**DEFAULT_BUDGET, **(budget or {})}
    domain = config.normalize_domain(domain)
    t0 = time.time()
    inv_id = ledger.open_investigation(domain, budget["max_questions"])
    questions = []

    def ask(question, state=Q_UNRESOLVED, explanation="", evidence_ids=None):
        if len(questions) >= budget["max_questions"] or time.time() - t0 > budget["max_seconds"]:
            qid = ledger.add_question(inv_id, domain, question, Q_DEFERRED, "budget exhausted; deferred", [])
            questions.append({"id": qid, "question": question, "state": Q_DEFERRED})
            return qid
        qid = ledger.add_question(inv_id, domain, question, state, explanation, evidence_ids or [])
        questions.append({"id": qid, "question": question, "state": state})
        return qid

    claims = observe_result.get("claims") or {}
    signals = observe_result.get("signals", [])
    obs_ids = list((observe_result.get("observations") or {}).values())

    if claims.get("claimed_issuer"):
        sig = next((s for s in signals if "issuer" in s["signal"]), None)
        if sig and sig["signal"] == "verified_issuer":
            ask(f"Is claimed issuer '{claims['claimed_issuer']}' a real FDIC-insured institution?",
                Q_CORROBORATED, sig["note"], obs_ids)
        elif sig and sig["signal"] == "issuer_not_in_fdic":
            ask(f"Is claimed issuer '{claims['claimed_issuer']}' a real FDIC-insured institution?",
                Q_CONTRADICTED, sig["note"], obs_ids)
        else:
            ask(f"Is claimed issuer '{claims['claimed_issuer']}' verifiable in FDIC BankFind?",
                Q_NOT_RESOLVABLE, sig["note"] if sig else "FDIC unavailable", obs_ids)

    if claims.get("claimed_founding_year"):
        sig = next((s for s in signals if "founding" in s["signal"] or s["signal"] in ("impossible", "consistent", "contradicted_by_registry")), None)
        if sig:
            state = {"consistent": Q_CORROBORATED, "impossible": Q_CONTRADICTED,
                     "contradicted_by_registry": Q_CONTRADICTED}.get(sig["signal"], Q_PARTIAL)
            ask(f"Is the claimed founding year {claims['claimed_founding_year']} coherent with domain history?",
                state, sig["note"], obs_ids)

    if claims.get("claimed_operator"):
        ask(f"Can operator '{claims['claimed_operator']}' be corroborated by any independent registry?",
            Q_NOT_RESOLVABLE, "corporate-registry sources parked (demand-gated); claim remains self-reported", obs_ids)

    if not claims or not any(claims.get(k) for k in ("claimed_issuer", "claimed_founding_year", "claimed_operator")):
        ask("What material identity claims does this counterparty make?",
            Q_NOT_RESOLVABLE, "no parseable claims extracted from retrieved content", obs_ids)

    unavailable = [s for s in observe_result.get("unverified", []) if "unavailable" in s]
    if unavailable:
        ask("Which evidence sources were unavailable, and does their absence change the assessment?",
            Q_PARTIAL, "unavailable sources listed as unverified; never treated as adverse: " + "; ".join(unavailable), [])

    ask("Does any combination of changes co-occur within the observation window?",
        Q_CORROBORATED if observe_result.get("churn_event_count", 0) == 0 else Q_CONTRADICTED,
        f"churn events recorded: {observe_result.get('churn_event_count', 0)}", obs_ids)

    unresolved = [q for q in questions if q["state"] in (Q_UNRESOLVED, Q_PARTIAL, Q_NOT_RESOLVABLE, Q_DEFERRED)]
    outcome = "resolved" if not unresolved else ("partial" if any(q["state"] == Q_PARTIAL for q in questions) else "open")
    ledger.close_investigation(inv_id, outcome)
    return {
        "investigation_id": inv_id,
        "domain": domain,
        "questions": questions,
        "unresolved_questions": [q["question"] for q in unresolved],
        "budget": budget,
        "outcome": outcome,
    }


def verdict_dimensions(domain: str, v: dict, investigation: dict | None = None) -> dict:
    signals = v.get("signals", [])
    material = [s for s in signals if s.get("severity") == config.SEVERITY_MATERIAL]
    unverified = v.get("unverified", [])
    sources = v.get("sources", {})
    freshest = max((s.get("observed_at") or "" for s in sources.values()), default=None)
    dims = {
        "identity_verification": "contradicted" if any("issuer" in s.get("signal", "") and s.get("severity") == config.SEVERITY_MATERIAL for s in signals)
        else ("corroborated" if any(s.get("signal") == "verified_issuer" for s in signals) else "unverified"),
        "claim_coherence": "incoherent" if v.get("verdict") == config.VERDICT_INCOHERENT else ("coherent" if v.get("verdict") == config.VERDICT_COHERENT else "undetermined"),
        "evidence_sufficiency": "insufficient" if v.get("verdict") == config.VERDICT_INSUFFICIENT else ("sufficient" if sources else "insufficient"),
        "material_contradictions": v.get("material_flags", []),
        "evidence_freshness": freshest,
        "unresolved_questions": (investigation or {}).get("unresolved_questions", []),
        "recommended_additional_verification": [],
    }
    if dims["identity_verification"] == "unverified":
        dims["recommended_additional_verification"].append("corporate registry / licensing check for claimed operator")
    if material:
        dims["recommended_additional_verification"].append("independent confirmation of contradicted claims before any commitment")
    if v.get("verdict") == config.VERDICT_INSUFFICIENT:
        dims["recommended_additional_verification"].append("re-check after source recovery; abstention is not adverse evidence")
    return dims
