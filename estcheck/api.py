import json
import re
import sqlite3
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import clientip, comparison, config, consequence, engine, entities, trust, verdicts
from .anchor import anchor_lapse_alarm
from .ledger import Ledger, canonical_json, strict_loads

INTEGRITY_MAX_AGE_SECONDS = 300

SITE_DIR = Path(__file__).parent.parent / "site"

DOMAIN_RE = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
ANON_LIMIT_PER_MINUTE = 5
RECEIPT_REQUEST_KEY = re.compile(r"[A-Za-z0-9._:-]{1,128}")
RECEIPT_REQUEST_BYTES = 4096


def valid_domain(domain) -> bool:
    return bool(domain and DOMAIN_RE.match(domain))


class App:
    def __init__(self, ledger=None, anon_limit=ANON_LIMIT_PER_MINUTE):
        if isinstance(ledger, int) and not isinstance(ledger, bool):
            anon_limit = ledger
            ledger = None
        self._owns_ledger = ledger is None
        self.ledger = ledger if ledger is not None else Ledger()
        self.lock = threading.RLock()
        self.anon_limit = anon_limit

    def close(self):
        if getattr(self, "_owns_ledger", False) and getattr(self, "ledger", None) is not None:
            self.ledger.close()
            self._owns_ledger = False

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    def anon_key(self, ip):
        return f"anon:{ip}"

    def resolve_ip(self, peer, headers):
        return clientip.resolve_client_ip(peer, headers.get("X-Forwarded-For"))

    def check(self, domain, api_key=None, endpoint="/v1/check", client_ip="unknown", allow_anon=False):
        domain = config.normalize_domain(domain)
        if not domain:
            return 400, {"error": "missing domain parameter"}
        if not valid_domain(domain):
            return 400, {"error": "invalid domain format"}
        with self.lock:
            if api_key:
                key = self.ledger.api_key(api_key)
                if key is None:
                    self.ledger.log_usage(domain, endpoint, 401, api_key)
                    return 401, {"error": "invalid or revoked API key"}
                if self.ledger.usage_count(api_key, 60) >= key["rate_limit_per_minute"]:
                    self.ledger.log_usage(domain, endpoint, 429, api_key)
                    return 429, {"error": "rate limit exceeded", "limit_per_minute": key["rate_limit_per_minute"]}
                ak = api_key
            elif allow_anon:
                ak = self.anon_key(client_ip)
                if self.ledger.usage_count(ak, 60) >= self.anon_limit:
                    self.ledger.log_usage(domain, endpoint, 429, ak)
                    return 429, {"error": "anonymous rate limit exceeded", "limit_per_minute": self.anon_limit}
            else:
                self.ledger.log_usage(domain, endpoint, 401, api_key)
                return 401, {"error": "valid API key required (X-API-Key header)"}
            if not self.ledger.observations(domain=domain, limit=1):
                engine.observe_domain(self.ledger, domain)
            v = engine.verify_domain(self.ledger, domain)
            if not v.get("sources"):
                return 404, {"error": "no observations on record for this domain"}
            from . import investigate
            inv = investigate.run_investigation(self.ledger, domain, v)
            v["investigation"] = inv
            v["dimensions"] = investigate.verdict_dimensions(domain, v, inv)
            v["tenure_summary"] = entities.tenure_report(self.ledger, domain)
            v["evidence_references"] = v.get("sources", {})
            v["provenance"] = sorted({o["provenance_class"] for o in self.ledger.observations(domain=domain)})
            v["schema_version"] = 1
            integrity = self.ledger.integrity_state(refresh=True)
            if not (integrity.get("ok") and integrity.get("fresh")):
                self.ledger.log_usage(domain, endpoint, 503, ak)
                return 503, {
                    "error": "assessment withheld: ledger integrity is not currently verified",
                    "status": trust.STATUS_INTEGRITY_FAILURE,
                    "degraded": True,
                    "integrity": {"ok": bool(integrity.get("ok")),
                                  "fresh": bool(integrity.get("fresh")),
                                  "reason": integrity.get("reason"),
                                  "checked_at": integrity.get("checked_at")},
                    "note": ("no assessment is composed from a ledger whose integrity has not been "
                             "verified; read-only diagnostics remain available"),
                }
            assessment = self.ledger.store_assessment(
                domain, v["verdict"], v, sorted(ref["record_hash"] for ref in v["sources"].values()))
            v["assessment_id"] = assessment["assessment_id"]
            v["assessment_asset_hash"] = assessment["record_hash"]
            v["assessment_timestamp"] = self.ledger.conn.execute(
                "SELECT assessed_at FROM assessments WHERE id=?", (assessment["assessment_id"],)
            ).fetchone()["assessed_at"]
            v["event_times"] = {
                "T1_observation": {"first": v.get("first_observed"),
                                   "latest": v.get("latest_observed")},
                "T2_assessment_issuance": v["assessment_timestamp"],
                "semantics": ("T1 is when a source was observed; T2 is when this assessment was "
                              "composed. A later assessment does not make the underlying "
                              "observation contemporaneous with it."),
            }
            v["evidence_state"] = {
                "all_cited_authenticated": v.get("evidence", {}).get("all_cited_authenticated", False),
                "unsigned_sources": v.get("evidence", {}).get("unsigned_sources", []),
                "ledger": self.ledger.integrity_state(),
            }
            self.ledger.log_usage(domain, endpoint, 200, ak)
            return 200, v


    def propositions(self, domain=None, predicate=None, at=None, api_key=None):
        if domain and not valid_domain(domain):
            return 400, {"error": "invalid domain format"}
        if at:
            try:
                config.validate_timestamp(at, "at")
            except ValueError as exc:
                return 400, {"error": str(exc)}
        rows = self.ledger.propositions(config.normalize_domain(domain) if domain else None,
                                        predicate=predicate)
        if at:
            rows = [row for row in rows if row["created_at"] <= at]
        public = [{
            "id": row["id"], "domain": row["domain"], "subject": row["subject"],
            "predicate": row["predicate"], "object": row["object"],
            "conditions": row["conditions"], "exceptions": row["exceptions"],
            "geography": row["geography"], "temporal": row["temporal"],
            "source": row["source"], "evidence_refs": row["evidence_refs"],
            "evidentiary_status": row["evidentiary_status"],
            "limitations": row["limitations"], "relevance": row["relevance"],
            "observation_id": row["observation_id"], "recorded_at": row["created_at"]}
            for row in rows]
        self.ledger.log_usage(domain or "", "/v1/propositions", 200, api_key)
        return 200, {
            "domain": config.normalize_domain(domain) if domain else None,
            "as_of": at or config.utcnow(),
            "count": len(public),
            "propositions": public,
            "limitations": [
                "a proposition is a representation EstCheck observed, not an independently "
                "verified fact",
                "a proposition recorded before the as_of instant describes what was claimed "
                "then; it does not establish that the claim was true or continuously "
                "applicable",
            ],
        }

    def comparison(self, domains=None, api_key=None):
        """Cross-counterparty snapshot over conditions the corpus can compare.

        No retained text is returned: the cells are normalized conditions and the
        observation identities behind them. Assembling many excerpts from one source
        is a separate disclosure question and this route does not create it.
        """
        wanted = [config.normalize_domain(domain) for domain in (domains or []) if domain]
        if domains and not wanted:
            return 400, {"error": "invalid domain format"}
        document = comparison.compare(self.ledger, wanted or None)
        document["generated_at"] = config.utcnow()
        self.ledger.log_usage("", "/v1/comparison", 200, api_key)
        return 200, document

    def history(self, domain, at=None, api_key=None, *, since=None, until=None, surface=None,
                include_excerpt=False, mode=None):
        if not valid_domain(domain):
            return 400, {"error": "invalid domain format"}
        if include_excerpt and not api_key:
            return 403, {"error": "retained text requires an API key",
                         "policy": ("a history response references evidence by default; the "
                                    "underlying text is a separate permission")}
        try:
            payload = self.ledger.history_at(config.normalize_domain(domain),
                                             at or config.utcnow(),
                                             since=since, until=until, surface=surface,
                                             include_excerpt=bool(include_excerpt),
                                             **({"mode": mode} if mode else {}))
        except ValueError as exc:
            return 400, {"error": str(exc)}
        public = [
            {"observation_id": row["id"], "observed_at": row["observed_at"],
             "source": row["source"], "fetch_method": row["fetch_method"],
             "http_status": row["http_status"], "provenance_class": row["provenance_class"],
             "content_digest": (row.get("payload") or {}).get("content_digest"),
             "knowledge": row.get("knowledge"),
             **({"acquired_at": row["acquired_at"], "event_time": row.get("event_time"),
                 "event_time_basis": row.get("event_time_basis"),
                 "retrospective_scope": row.get("retrospective_scope")}
                if row.get("knowledge") == "acquired_after_cutoff" else {})}
            for row in payload["observations"]
        ]
        return 200, {
            "domain": payload["domain"],
            "as_of": payload["as_of"],
            "observation_count": payload["observation_count"],
            "observations": public,
            "assertions": [
                {"assertion_type": item["assertion_type"], "value": item["value"],
                 "status": item["status"], "observation_id": item["observation_id"],
                 "observed_at": item["created_at"],
                 "applicability": item["applicability"],
                 "temporal": item["temporal"]}
                for item in payload["assertions"]],
            "mode": payload["mode"],
            "retrospective": payload["retrospective"],
            "note": payload["note"],
            "limitations": [
                "history begins at the first actual observation; nothing earlier was recorded",
                "an assertion's applicable period is not the time it was retrieved",
            ] + ([payload["limitations"][-1]]
                 if payload["mode"] == "retrospective" else []),
        }

    def changes(self, domain=None, since=None, consequential=False):
        if domain and not valid_domain(domain):
            return 400, {"error": "invalid domain format"}
        try:
            rows = self.ledger.changes(domain=domain, since=since,
                                       consequential=True if consequential else None)
        except ValueError as exc:
            return 400, {"error": str(exc)}
        annotated = consequence.annotate(rows)
        verdicts: dict[str, int] = {}
        for item in annotated:
            verdicts[item["verdict"]] = verdicts.get(item["verdict"], 0) + 1
        return 200, {"domain": domain, "count": len(rows), "verdict_counts": verdicts,
                     "changes": [dict(row, **{"verdict": item["verdict"],
                                              "consequences": item["consequences"],
                                              "material_delta": item["material_delta"],
                                              "verdict_note": item["note"]})
                                 for row, item in zip(rows, annotated)],
                     "note": ("a failed retrieval is never reported as a commercial change; "
                              "cosmetic changes are separated from consequential ones, and a "
                              "difference is reported as oscillating or unconfirmed rather "
                              "than as a settled commercial change when the evidence does not "
                              "support one")}

    def assets(self):
        return 200, self.ledger.assets_summary()

    def primitives(self, name=None, params=None):
        from . import primitives as primitives_mod
        if not name:
            return 200, {"primitive_version": primitives_mod.PRIMITIVE_VERSION,
                         "primitives": primitives_mod.CATALOGUE}
        result = primitives_mod.run(name, self.ledger, **(params or {}))
        return (200 if result["ok"] else
                (400 if any(e["code"] == "invalid_input" for e in result["errors"]) else 404),
                result)

    def attestation(self, attestation_id):
        from . import attestation as att_mod
        row = self.ledger.attestation(attestation_id)
        if row is None:
            return 404, {"error": "unknown attestation"}
        check = att_mod.verify(row, ledger=self.ledger)
        public = {key: row.get(key) for key in
                  ("id", "issuer", "subject", "assertion_type", "scope", "issued_at",
                   "effective_from", "expires_at", "status", "supersedes", "correction_of")}
        return 200, {"attestation": public, "verification": check}

    def attestations(self, subject=None, assertion_type=None):
        rows = self.ledger.attestations(subject=subject, assertion_type=assertion_type)
        return 200, {"count": len(rows), "attestations": [
            {key: row.get(key) for key in
             ("id", "issuer", "subject", "assertion_type", "issued_at", "expires_at", "status")}
            for row in rows]}

    def policy_evaluate(self, body, api_key):
        from . import policy as policy_mod
        if not api_key or self.ledger.api_key(api_key) is None:
            return 401, {"error": "valid API key required"}
        domain = config.normalize_domain((body or {}).get("domain"))
        if not valid_domain(domain):
            return 400, {"error": "valid domain required"}
        document = body.get("policy")
        try:
            result = policy_mod.evaluate(self.ledger, domain, document,
                                         at=body.get("at"))
        except ValueError as exc:
            return 400, {"error": str(exc)}
        self.ledger.log_usage(domain, "/v1/policy", 200, api_key)
        return 200, result

    def profiles_catalogue(self):
        from . import profiles
        return 200, profiles.catalogue()

    def assess(self, domain, profile, api_key, *, at=None):
        from . import profiles
        if not valid_domain(domain):
            return 400, {"error": "invalid domain format"}
        credential = self.ledger.api_key(api_key) if api_key else None
        if credential is None:
            return 401, {"error": "valid API key required"}
        try:
            result = profiles.assess(self.ledger, domain, profile, at=at)
        except ValueError as exc:
            return 400, {"error": str(exc)}
        self.ledger.log_usage(config.normalize_domain(domain), "/v1/assess", 200, api_key)
        return 200, result

    def commitments(self):
        """Published commitments this operator has made, with verification metadata."""
        from . import commitments as commitments_mod
        return 200, commitments_mod.load()

    def commitment(self, commitment_id):
        status, payload = self.commitments()
        for entry in payload.get("commitments", []):
            if entry.get("id") == commitment_id:
                return 200, {"commitment": entry,
                             "verification": entry.get("verification", {}),
                             "action_authorised": False}
        return 404, {"error": "no published commitment with that identifier"}
    def offers(self):
        from pathlib import Path
        import json as json_mod
        path = Path(__file__).resolve().parent.parent / "offers" / "catalog.json"
        if not path.exists():
            return 404, {"error": "no offer catalog is published"}
        catalog = json_mod.loads(path.read_text(encoding="utf-8"))
        # Coverage is measured here, not stored in the file. Hardcoded figures went
        # stale the moment acquisition continued, and a catalog that understates its
        # own corpus by half is the same class of error as one that overstates it.
        catalog["corpus_today"] = self._corpus_coverage()
        for offer in catalog.get("offers") or []:
            # Every offer is produced from this one corpus, so none of them is allowed
            # to publish a figure of its own that acquisition has already outgrown.
            if isinstance(offer.get("readiness"), dict):
                offer["readiness"].pop("entities", None)
                offer["readiness"].pop("domains_with_propositions", None)
        return 200, {**catalog,
                     "retrieval": {
                         "each_offer_names_its_generator": True,
                         "prices_are_hypotheses": True,
                         "note": ("a listed offer is a deliverable this operator can produce from "
                                  "evidence already accumulated; listing it is not a claim that "
                                  "anyone has bought it")}}

    def _corpus_coverage(self) -> dict:
        row = self.ledger.conn.execute(
            "SELECT COUNT(*) AS observations, COUNT(DISTINCT domain) AS entities,"
            " MIN(observed_at) AS first_observed, MAX(observed_at) AS last_observed"
            " FROM observations").fetchone()
        propositions = self.ledger.conn.execute(
            "SELECT COUNT(*) AS n, COUNT(DISTINCT domain) AS d"
            " FROM commercial_propositions").fetchone()
        depth = 0.0
        if row["first_observed"] and row["last_observed"]:
            parse = __import__("datetime").datetime.fromisoformat
            start = parse(str(row["first_observed"]).replace("Z", "+00:00"))
            end = parse(str(row["last_observed"]).replace("Z", "+00:00"))
            depth = round((end - start).total_seconds() / 3600, 3)
        return {"observations": row["observations"], "entities": row["entities"],
                "propositions_current": propositions["n"],
                "domains_with_propositions": propositions["d"],
                "historical_depth_hours": depth,
                "first_observed": row["first_observed"],
                "last_observed": row["last_observed"],
                "measured_at": config.utcnow(),
                "note": ("measured from the ledger when this catalog was requested; the "
                         "figures in this block are not stored in the file")}

    def product(self):
        """The commercial product, described from the pack that actually exists."""
        from . import product as product_mod
        payload = product_mod.descriptor()
        return (200 if payload.get("available") else 404), payload

    def product_sample_zip(self):
        from . import product as product_mod
        blob = product_mod.sample_zip_bytes()
        if blob is None:
            return 404, {"error": "no sample pack is published"}
        return 200, {"__binary__": blob, "content_type": "application/zip",
                     "filename": "estcheck-commercial-conditions-pack.zip"}

    def capabilities(self):
        return 200, {
            "schema_version": 1,
            "service": "estcheck",
            "description": ("Independent counterparty evidence infrastructure. Returns what was "
                            "observed, by whom, when, which records are authenticated, what "
                            "changed, what is attested, and what remains unknown. It does not "
                            "certify legitimacy or authorise transactions."),
            "operations": [
                {"name": "get_evidence_bundle", "method": "GET", "path": "/v1/evidence",
                 "auth": "X-API-Key", "input": ["domain", "at", "limit"],
                 "output": "signed commercial evidence bundle v1"},
                {"name": "get_history", "method": "GET", "path": "/v1/history",
                 "auth": "none or X-API-Key", "input": ["domain", "at"]},
                {"name": "compare_counterparties", "method": "GET",
                 "path": "/v1/comparison", "auth": "none",
                 "input": ["domain (repeatable, optional)"],
                 "output": ("comparative snapshot: refund position, renewal terms and "
                            "agent-callable interface per counterparty, with the unknown "
                            "rate counted over every observed counterparty and the "
                            "observation identity behind each cell")},
                {"name": "list_offers", "method": "GET", "path": "/v1/offers",
                 "auth": "none",
                 "output": "machine-readable offer catalog with pricing hypotheses and their "
                           "validation status"},
                {"name": "get_propositions", "method": "GET", "path": "/v1/propositions",
                 "query": {"domain": "optional", "predicate": "optional",
                           "as_of": "optional"},
                 "auth": "X-API-Key"},
                {"name": "get_changes", "method": "GET", "path": "/v1/changes",
                 "auth": "none", "input": ["domain", "since", "consequential"]},
                {"name": "list_primitives", "method": "GET", "path": "/v1/primitives",
                 "auth": "none", "input": ["name", "params"]},
                {"name": "evaluate_policy", "method": "POST", "path": "/v1/policy",
                 "auth": "X-API-Key", "input": ["domain", "policy", "at"]},
                {"name": "verify_attestation", "method": "GET", "path": "/v1/attestations/{id}",
                 "auth": "none"},
                {"name": "create_monitor", "method": "POST", "path": "/v1/monitors",
                 "auth": "X-API-Key"},
                {"name": "submit_authorized_outcome", "method": "POST", "path": "/v1/outcomes",
                 "auth": "X-API-Key"},
                {"name": "list_outcomes", "method": "GET", "path": "/v1/outcomes",
                 "auth": "none for confirmed public outcomes; X-API-Key for all"},
                {"name": "confirm_or_dispute_outcome", "method": "POST",
                 "path": "/v1/outcomes/{id}/{action}", "auth": "X-API-Key",
                 "path_parameters": {"action": ["confirm", "dispute"]}},
                {"name": "list_action_profiles", "method": "GET", "path": "/v1/profiles",
                 "auth": "none"},
                {"name": "assess_commercial_action", "method": "GET", "path": "/v1/assess",
                 "auth": "X-API-Key", "input": ["domain", "profile", "at"],
                 "output": "structured requirement results; action_authorised is always false"},
                {"name": "list_commitments", "method": "GET", "path": "/v1/commitments",
                 "auth": "none"},
                {"name": "get_commitment", "method": "GET", "path": "/v1/commitments/{id}",
                 "auth": "none"},
                {"name": "get_product", "method": "GET", "path": "/v1/pack",
                 "auth": "none",
                 "output": ("product descriptor: buyer question, contents, measured coverage, "
                            "verification command, pricing hypothesis and its validation "
                            "status, listing state")},
                {"name": "download_product_sample", "method": "GET",
                 "path": "/v1/pack/sample.zip", "auth": "none",
                 "output": "zip containing a verifiable evidence pack with a standalone verifier"},
            ],
            "authentication": {"header": "X-API-Key",
                               "anonymous": "GET /v1/check, 5/min per client"},
            "schemas": {"evidence_bundle": 1, "attestation": 1, "policy": "estcheck-policy-1",
                        "commercial_outcome": 1},
            "limitations": ["only published commitments carry an external RFC 3161 timestamp; "
                            "individual records do not",
                            "an external timestamp establishes that a commitment existed "
                            "before a time, not that its contents are accurate",
                            "domain control does not establish legal identity",
                            "satisfying a policy does not authorise a transaction"],
            "verification_entry_points": ["GET /v1/commitments",
                                          "GET /v1/commitments/{id}",
                                          "docs/anchors/README.md",
                                          "ops/verify_anchor.py"],
        }

    def evidence_bundle(self, domain, api_key, *, at=None, limit=100):
        from . import evidence as evidence_mod
        domain = config.normalize_domain(domain)
        if not valid_domain(domain):
            return 400, {"error": "invalid domain format"}
        if not api_key or self.ledger.api_key(api_key) is None:
            return 401, {"error": "valid API key required"}
        try:
            bundle = evidence_mod.build_bundle(self.ledger, domain, at=at,
                                               history_limit=limit)
        except ValueError as exc:
            return 400, {"error": str(exc)}
        self.ledger.log_usage(domain, "/v1/evidence", 200, api_key)
        return 200, bundle

    def outcome_submit(self, body, api_key):
        from . import outcomes
        domain = config.normalize_domain((body or {}).get("subject"))
        if not api_key or self.ledger.api_key(api_key) is None:
            return 401, {"error": "valid API key required"}
        try:
            result = outcomes.submit_outcome(
                self.ledger, api_key, domain, body.get("outcome_type"), body.get("detail"),
                submitter=body.get("submitter") or "api-client",
                evidence_refs=body.get("evidence_refs"),
                attestation_id=body.get("attestation_id"),
                corroborating_attestation_id=body.get("corroborating_attestation_id"),
                asserted_provenance=body.get("asserted_provenance", outcomes.SELF_REPORTED),
                idempotency_key=body.get("idempotency_key"))
        except outcomes.OutcomeConflict as exc:
            return 409, {"error": str(exc), "existing_outcome_id": exc.existing_id}
        except (ValueError, TypeError) as exc:
            return 400, {"error": str(exc)}
        self.ledger.log_usage(domain, "/v1/outcomes", 201, api_key)
        return 201, result

    def outcome_list(self, subject, api_key, limit=100):
        from . import outcomes
        domain = config.normalize_domain(subject) if subject else ""
        public_only = not api_key or self.ledger.api_key(api_key) is None
        try:
            views = outcomes.list_outcomes(self.ledger, domain or None,
                                           public_only=public_only, limit=limit)
        except ValueError as exc:
            return 400, {"error": str(exc)}
        return 200, {"schema_version": 1, "public_only": public_only,
                     "subject": domain or None, "outcomes": views}

    def outcome_event(self, body, outcome_id, api_key, event_type):
        from . import outcomes
        if not api_key or self.ledger.api_key(api_key) is None:
            return 401, {"error": "valid API key required"}
        try:
            result = outcomes.record_outcome_event(
                self.ledger, outcome_id, event_type, api_key=api_key,
                actor=(body or {}).get("actor") or "api-client",
                attestation_id=(body or {}).get("attestation_id"))
        except (ValueError, TypeError) as exc:
            return 400, {"error": str(exc)}
        self.ledger.log_usage(result.get("subject") or "", f"/v1/outcomes/{event_type}", 200, api_key)
        return 200, result

    def create_monitor(self, body, api_key):
        if not api_key:
            return 401, {"error": "valid API key required"}
        key = self.ledger.api_key(api_key)
        if key is None:
            return 401, {"error": "invalid or revoked API key"}
        domain = config.normalize_domain((body or {}).get("domain"))
        if not valid_domain(domain):
            return 400, {"error": "valid domain required"}
        surfaces = body.get("surfaces") or ["terms", "privacy"]
        if not isinstance(surfaces, list) or not all(isinstance(s, str) for s in surfaces):
            return 400, {"error": "surfaces must be a list of surface names"}
        monitor = self.ledger.create_monitor(key.get("tenant_id", "public"), domain,
                                             surfaces, body.get("policy"))
        return 201, {"monitor": monitor,
                     "note": ("a monitor records a subscription; it does not promise a schedule "
                              "until an operator runs collection on that schedule")}

    def dispute(self, body, client_ip="unknown"):
        with self.lock:
            ak = self.anon_key(client_ip)
            if self.ledger.usage_count(ak, 60) >= self.anon_limit:
                self.ledger.log_usage("", "/v1/dispute", 429, ak)
                return 429, {"error": "rate limit exceeded", "limit_per_minute": self.anon_limit}
            domain = config.normalize_domain(body.get("domain"))
            if not valid_domain(domain) or not body.get("detail"):
                return 400, {"error": "valid domain and non-empty detail required"}
            if len(str(body.get("detail"))) > 5000:
                return 400, {"error": "detail too long (max 5000 chars)"}
            cid = self.ledger.add_correction(domain, str(body.get("claimant", "anonymous"))[:200],
                                             str(body.get("subject", ""))[:200], str(body.get("detail")))
            self.ledger.log_usage(domain, "/v1/dispute", 200, ak)
            return 200, {"correction_id": cid, "status": "pending",
                         "note": "appended to the audit trail; corrections never silently edit history"}


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        def _send_binary(self, status, data, ctype, filename):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _send(self, status, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            path = urllib.parse.urlparse(self.path).path
            if (path in ("/v1/receipt", "/v1/receipts", "/v1/evidence", "/v1/outcomes")
                    or path.startswith(("/v1/receipts/", "/v1/outcomes/"))):
                self.send_header("Cache-Control", "private, no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _key(self):
            return self.headers.get("X-API-Key")

        def log_message(self, *a):
            pass

        def do_GET(self):
            with app.lock:
                return self._get()

        def _get(self):
            parsed = urllib.parse.urlparse(self.path)
            path, qs = parsed.path, urllib.parse.parse_qs(parsed.query)
            if path in ("/", "/index.html", "/methodology.html", "/chain.html", "/dispute.html",
                        "/pricing-history-pack.html"):
                f = SITE_DIR / (path.lstrip("/") or "index.html")
                if f.exists():
                    return self._send(200, f.read_bytes(), "text/html; charset=utf-8")
                return self._send(404, {"error": "page not found"})
            if path in ("/health", "/live", "/ready", "/integrity"):
                return self._health(path, qs)
            if path == "/v1/verify":
                result = app.ledger.verify_chain()
                return self._send(200 if result.get("ok") else 503, result)
            if path == "/v1/receipts/verify":
                key = self._key()
                if not key or app.ledger.api_key(key) is None:
                    return self._send(401, {"error": "valid API key required"})
                return self._send(200, app.ledger.verify_receipts())
            if path == "/v1/capabilities":
                return self._send(*app.capabilities())
            if path == "/v1/evidence":
                try:
                    limit = max(1, min(int((qs.get("limit") or ["100"])[0]), 500))
                except ValueError:
                    return self._send(400, {"error": "limit must be an integer"})
                status, body = app.evidence_bundle(qs.get("domain", [""])[0], self._key(),
                                                   at=(qs.get("at") or [None])[0], limit=limit)
                return self._send(status, body)
            if path == "/v1/outcomes":
                status, body = app.outcome_list((qs.get("subject") or [None])[0], self._key())
                return self._send(status, body)
            if path == "/v1/history":
                status, body = app.history(qs.get("domain", [""])[0],
                                           (qs.get("at") or [None])[0],
                                           api_key=self._key(),
                                           since=(qs.get("since") or [None])[0],
                                           until=(qs.get("until") or [None])[0],
                                           surface=(qs.get("surface") or [None])[0],
                                           include_excerpt=(qs.get("include_excerpt") or [""])[0]
                                           in ("1", "true", "yes"),
                                           mode=(qs.get("mode") or [None])[0])
                return self._send(status, body)
            if path == "/v1/comparison":
                status, body = app.comparison(qs.get("domain") or [], api_key=self._key())
                return self._send(status, body)
            if path == "/v1/offers":
                status, body = app.offers()
                return self._send(status, body)
            if path == "/v1/pack":
                return self._send(*app.product())
            if path == "/v1/pack/sample.zip":
                status, body = app.product_sample_zip()
                if status != 200:
                    return self._send(status, body)
                return self._send_binary(status, body["__binary__"],
                                         body["content_type"], body["filename"])
            if path == "/v1/propositions":
                status, body = app.propositions((qs.get("domain") or [None])[0],
                                                (qs.get("predicate") or [None])[0],
                                                (qs.get("as_of") or [None])[0],
                                                api_key=self._key())
                return self._send(status, body)
            if path == "/v1/profiles":
                status, body = app.profiles_catalogue()
                return self._send(status, body)
            if path == "/v1/assess":
                status, body = app.assess(qs.get("domain", [""])[0],
                                          (qs.get("profile") or [""])[0],
                                          self._key(), at=(qs.get("at") or [None])[0])
                return self._send(status, body)
            if path == "/v1/commitments":
                status, body = app.commitments()
                return self._send(status, body)
            if re.fullmatch(r"/v1/commitments/[0-9a-zA-Z._-]{1,80}", path):
                status, body = app.commitment(path.rsplit("/", 1)[1])
                return self._send(status, body)
            if path == "/v1/changes":
                status, body = app.changes((qs.get("domain") or [None])[0],
                                           (qs.get("since") or [None])[0],
                                           bool(qs.get("consequential")))
                return self._send(status, body)
            if path == "/v1/assets":
                status, body = app.assets()
                return self._send(status, body)
            if path == "/v1/primitives":
                params = {}
                raw = (qs.get("params") or [None])[0]
                if raw:
                    try:
                        params = json.loads(raw)
                    except json.JSONDecodeError:
                        return self._send(400, {"error": "params must be JSON"})
                status, body = app.primitives((qs.get("name") or [None])[0], params)
                return self._send(status, body)
            if path == "/v1/attestations":
                status, body = app.attestations((qs.get("subject") or [None])[0],
                                                (qs.get("type") or [None])[0])
                return self._send(status, body)
            if path.startswith("/v1/attestations/"):
                status, body = app.attestation(path.rsplit("/", 1)[-1])
                return self._send(status, body)
            if path == "/v1/check":
                status, body = app.check(qs.get("domain", [""])[0], api_key=self._key(),
                                         client_ip=app.resolve_ip(self.client_address[0], self.headers), allow_anon=True)
                return self._send(status, body)
            if path == "/v1/report":
                status, body = app.check(qs.get("domain", [""])[0], api_key=self._key(),
                                         client_ip=app.resolve_ip(self.client_address[0], self.headers))
                return self._send(status, body)
            if path.startswith("/v1/receipts/"):
                from .receipt import read_delivered_receipt
                status, stored = read_delivered_receipt(
                    app.ledger, path.removeprefix("/v1/receipts/"), self._key())
                return self._send(status, stored.encode("utf-8") if status == 200 else stored)
            if path == "/v1/receipt":
                status, body = app.check(qs.get("domain", [""])[0], api_key=self._key(), endpoint="/v1/receipt",
                                         client_ip=app.resolve_ip(self.client_address[0], self.headers))
                if status != 200:
                    return self._send(status, body)
                from . import receipt as rcpt
                try:
                    issued = rcpt.issue_receipt(app.ledger, body["domain"], delivery_key=self._key())
                except rcpt.ReceiptSigningUnavailable:
                    return self._send(503, {"error": "receipt signing unavailable",
                                            "status": trust.STATUS_MISSING_TRUST})
                except rcpt.IntegritySuspended as exc:
                    return self._send(503, {"error": str(exc), "status": trust.STATUS_INTEGRITY_FAILURE})
                except rcpt.EvidenceNotAuthenticated as exc:
                    return self._send(409, {"error": str(exc),
                                            "status": trust.STATUS_AUTHENTICATION_FAILURE})
                return self._send(200, canonical_json(issued).encode("utf-8"))
            if path == "/v1/anchor-status":
                return self._send(200, anchor_lapse_alarm(app.ledger))
            return self._send(404, {"error": "not found"})

        def _health(self, path, qs):
            if path == "/live":
                return self._send(200, {"ok": True, "status": "live"})
            refresh = qs.get("refresh", [""])[0] in ("1", "true")
            if refresh and not app.ledger.api_key(self._key() or ""):
                return self._send(401, {"error": "integrity refresh requires a valid API key"})
            state = app.ledger.integrity_state(max_age_seconds=INTEGRITY_MAX_AGE_SECONDS,
                                               refresh=refresh)
            signing = bool(state.get("signing_capable"))
            lapse = anchor_lapse_alarm(app.ledger)
            integrity_ok = bool(state.get("ok")) and bool(state.get("fresh"))
            ready = integrity_ok and signing and not lapse.get("alarm")
            body = {
                "ok": ready,
                "live": True,
                "ready": ready,
                "status": (trust.STATUS_OK if ready else
                           (trust.STATUS_MISSING_TRUST if not signing else trust.STATUS_INTEGRITY_FAILURE)),
                "integrity": {
                    "ok": bool(state.get("ok")),
                    "fresh": bool(state.get("fresh")),
                    "checked_at": state.get("checked_at"),
                    "age_seconds": state.get("age_seconds"),
                    "checked": state.get("checked"),
                    "head_hash": state.get("head_hash"),
                    "chain_authenticated": state.get("chain_authenticated"),
                    "unsigned_records": state.get("unsigned_records"),
                    "reason": state.get("reason"),
                },
                "signing_capable": signing,
                "anchor": {"alarm": bool(lapse.get("alarm")), "reason": lapse.get("reason"),
                           "head_matches": lapse.get("head_matches"),
                           "unanchored_records": lapse.get("unanchored_records")},
            }
            if path == "/integrity":
                body["anchor_detail"] = lapse
            return self._send(200 if ready else 503, body)

        def do_POST(self):
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/v1/receipts":
                return self._post_receipt(parsed.query)
            with app.lock:
                return self._post()

        def _post_receipt(self, query):
            from .receipt import (EvidenceNotAuthenticated, IntegritySuspended,
                                  ReceiptSigningUnavailable, build_receipt)

            credentials = self.headers.get_all("X-API-Key", [])
            if len(credentials) != 1 or not credentials[0]:
                return self._send(401, {"error": "valid API key required"})
            tokens = self.headers.get_all("Idempotency-Key", [])
            if len(tokens) != 1 or not RECEIPT_REQUEST_KEY.fullmatch(tokens[0]):
                return self._send(400, {"error": "valid Idempotency-Key required, 1–128 characters"})
            lengths = self.headers.get_all("Content-Length", [])
            if query or self.headers.get_all("Transfer-Encoding") or len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,10}", lengths[0]):
                return self._send(400, {"error": "invalid receipt request framing"})
            if self.headers.get_content_type() != "application/json":
                return self._send(415, {"error": "application/json required"})
            length = int(lengths[0])
            if length > RECEIPT_REQUEST_BYTES:
                return self._send(413, {"error": "payload too large"})
            # Read the bounded request before taking the shared app lock.
            self.connection.settimeout(5)
            try:
                raw = self.rfile.read(length)
                if len(raw) != length:
                    return self._send(400, {"error": "incomplete JSON body"})
                body = strict_loads(raw.decode("utf-8"))
            except TimeoutError:
                return self._send(408, {"error": "request body timed out"})
            except (ValueError, RecursionError):
                return self._send(400, {"error": "invalid JSON"})
            initial_fields = {"domain"}
            correction_fields = initial_fields | {"supersedes_receipt_id", "correction_reason"}
            if (not isinstance(body, dict) or set(body) not in (initial_fields, correction_fields)
                    or not isinstance(body["domain"], str)):
                return self._send(400, {"error": "supply a domain and, for a correction, both correction fields"})
            correction = None
            if set(body) == correction_fields:
                predecessor = body["supersedes_receipt_id"]
                reason = body["correction_reason"]
                if (not isinstance(predecessor, str) or not re.fullmatch(r"[0-9a-f]{32}", predecessor)
                        or not isinstance(reason, str) or not reason.isprintable() or not 1 <= len(reason.strip()) <= 240):
                    return self._send(400, {"error": "invalid predecessor receipt ID or correction reason"})
                correction = {"supersedes_receipt_id": predecessor, "correction_reason": reason.strip()}
            domain = config.normalize_domain(body["domain"])
            if not valid_domain(domain):
                return self._send(400, {"error": "invalid domain format"})
            with app.lock:
                try:
                    status, result = app.ledger.issue_idempotent_receipt(
                        credentials[0], tokens[0], domain, build_receipt, correction=correction)
                except ReceiptSigningUnavailable:
                    status, result = 503, {"error": "receipt signing unavailable",
                                           "status": trust.STATUS_MISSING_TRUST}
                except IntegritySuspended as exc:
                    status, result = 503, {"error": str(exc), "status": trust.STATUS_INTEGRITY_FAILURE}
                except EvidenceNotAuthenticated as exc:
                    status, result = 409, {"error": str(exc),
                                           "status": trust.STATUS_AUTHENTICATION_FAILURE}
                except sqlite3.OperationalError as exc:
                    code = getattr(exc, "sqlite_errorcode", 0)
                    if (code & 0xFF) not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                        raise
                    status, result = 503, {"error": "receipt store busy; retry with the same Idempotency-Key"}
            return self._send(status, result)

        def _post_json(self, handler, **kwargs):
            lengths = self.headers.get_all("Content-Length", [])
            if self.headers.get_all("Transfer-Encoding") or len(lengths) != 1 \
                    or not re.fullmatch(r"[0-9]{1,10}", lengths[0]):
                return self._send(400, {"error": "invalid request framing"})
            length = int(lengths[0])
            if length > 65536:
                return self._send(413, {"error": "payload too large"})
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except (json.JSONDecodeError, UnicodeDecodeError):
                return self._send(400, {"error": "invalid JSON"})
            if not isinstance(body, dict):
                return self._send(400, {"error": "JSON object required"})
            status, payload = handler(body, **kwargs)
            return self._send(status, payload)

        def _post(self):
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/v1/policy":
                return self._post_json(app.policy_evaluate, api_key=self._key())
            if parsed.path == "/v1/monitors":
                return self._post_json(app.create_monitor, api_key=self._key())
            if parsed.path == "/v1/outcomes":
                return self._post_json(app.outcome_submit, api_key=self._key())
            match = re.fullmatch(r"/v1/outcomes/([0-9a-f]{32})/(confirm|dispute)",
                                 parsed.path)
            if match:
                event_type = "confirmed" if match.group(2) == "confirm" else "disputed"
                return self._post_json(app.outcome_event, outcome_id=match.group(1),
                                       event_type=event_type, api_key=self._key())
            if parsed.path == "/v1/dispute":
                length = int(self.headers.get("Content-Length", 0))
                if length > 65536:
                    return self._send(413, {"error": "payload too large"})
                try:
                    body = json.loads(self.rfile.read(length) or b"{}")
                except json.JSONDecodeError:
                    return self._send(400, {"error": "invalid JSON"})
                if not isinstance(body, dict):
                    return self._send(400, {"error": "JSON object required"})
                status, resp = app.dispute(body, client_ip=app.resolve_ip(self.client_address[0], self.headers))
                return self._send(status, resp)
            return self._send(404, {"error": "not found"})

    return Handler


def serve(host="127.0.0.1", port=8080):
    app = App()
    server = ThreadingHTTPServer((host, port), make_handler(app))
    print(f"EstCheck API + site on http://{host}:{port}")
    server.serve_forever()


if __name__ == "__main__":
    serve()
