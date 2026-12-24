"""Deliberate historical collection of commercial surfaces.

The objective is not maximum page count. It is the acquisition, at a known
time, of representations that may become impossible to reconstruct later:
terms, refund and cancellation policies, privacy terms, pricing and advertised
capabilities.

Collection is bounded and lawful:

- robots.txt is consulted before a surface is read;
- one retrieval attempt per surface per run, no crawling;
- identical re-reads are not stored again (deduplication), so the store grows
  only when reality or the reading changes;
- a failed retrieval is recorded as an operational fact, never as evidence that
  a business changed or disappeared;
- only a bounded excerpt is retained, under a stated licence and retention
  class, with the content digest always kept.
"""

import re
import time
import urllib.parse

from . import assertions, changes, config, netguard, observation, propositions, sources, temporal

SURFACE_TERMS = "terms"
SURFACE_REFUND = "refund"
SURFACE_CANCELLATION = "cancellation"
SURFACE_PRIVACY = "privacy"
SURFACE_PRICING = "pricing"
SURFACE_SERVICE = "service"
SURFACE_API = "api_docs"
SURFACE_SECURITY = "security"
SURFACE_RDAP = "rdap"
SURFACE_CERTIFICATE = "certificate"

WEB_SURFACE_TYPES = (SURFACE_TERMS, SURFACE_REFUND, SURFACE_CANCELLATION, SURFACE_PRIVACY,
                     SURFACE_PRICING, SURFACE_SERVICE, SURFACE_API, SURFACE_SECURITY,
                     "homepage")

REGISTRY_SURFACES = (SURFACE_RDAP, SURFACE_CERTIFICATE)

SURFACE_TYPES = WEB_SURFACE_TYPES + REGISTRY_SURFACES

CANDIDATES = {
    SURFACE_TERMS: ["/terms", "/terms-of-service", "/legal/terms", "/policies/terms-of-service"],
    SURFACE_REFUND: ["/refund-policy", "/returns", "/refunds", "/policies/refund-policy"],
    SURFACE_CANCELLATION: ["/cancellation-policy", "/cancellation", "/policies/cancellation"],
    SURFACE_PRIVACY: ["/privacy", "/privacy-policy", "/legal/privacy"],
    SURFACE_PRICING: ["/pricing", "/plans", "/pricing/"],
    SURFACE_SERVICE: ["/services", "/products", "/solutions"],
    SURFACE_API: ["/docs", "/developers", "/api", "/docs/api"],
    SURFACE_SECURITY: ["/security", "/trust", "/compliance"],
}

SURFACE_PATTERNS = {
    SURFACE_TERMS: re.compile(r"terms|conditions|tos\b", re.I),
    SURFACE_REFUND: re.compile(r"refund|returns?\b|money[- ]back", re.I),
    SURFACE_CANCELLATION: re.compile(r"cancel", re.I),
    SURFACE_PRIVACY: re.compile(r"privacy", re.I),
    SURFACE_PRICING: re.compile(r"pricing|plans\b", re.I),
    SURFACE_SERVICE: re.compile(r"services?\b|products?\b|solutions?\b", re.I),
    SURFACE_API: re.compile(r"\bdocs?\b|\bapi\b|developers?\b", re.I),
    SURFACE_SECURITY: re.compile(r"security|trust|compliance", re.I),
}

DEFAULT_MAX_REQUESTS = 120
DEFAULT_TIMEOUT = 10
DEFAULT_DELAY = 0.25
MAX_EXCERPT = observation.MAX_EXCERPT_CHARS
_MAX_BODY_BYTES = 400_000

_LINK = re.compile(r"<a\b[^>]*href=[\"']([^\"'#]+)[\"'][^>]*>(.*?)</a>", re.I | re.S)


class Budget:
    def __init__(self, max_requests=DEFAULT_MAX_REQUESTS, delay=DEFAULT_DELAY, timeout=DEFAULT_TIMEOUT):
        self.max_requests = int(max_requests)
        self.delay = float(delay)
        self.timeout = int(timeout)
        self.requests = 0

    def spend(self):
        if self.requests >= self.max_requests:
            raise BudgetExceeded("collection request budget exhausted")
        self.requests += 1
        if self.delay:
            time.sleep(self.delay)


class BudgetExceeded(Exception):
    pass


def load_cohort(path) -> dict:
    import json
    from pathlib import Path
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("entities"), list):
        raise ValueError("cohort must be an object with an entities list")
    seen = set()
    for entity in data["entities"]:
        domain = config.normalize_domain(entity.get("domain"))
        if not domain or "." not in domain:
            raise ValueError(f"invalid cohort domain: {entity.get('domain')!r}")
        if domain in seen:
            raise ValueError(f"duplicate cohort domain: {domain}")
        seen.add(domain)
        entity["domain"] = domain
        surfaces = entity.get("surfaces") or [SURFACE_TERMS, SURFACE_PRIVACY]
        unknown = [s for s in surfaces if s not in SURFACE_TYPES]
        if unknown:
            raise ValueError(f"unknown surface types for {domain}: {unknown}")
    return data


def robots_allows(robots_text: str, path: str, user_agent: str = "estcheckbot") -> bool:
    """Conservative robots evaluation for our own user agent and for '*'."""
    if not robots_text:
        return True
    groups = []
    current_agents, current_rules = [], []
    for raw in robots_text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        key, _, value = line.partition(":")
        key, value = key.strip().lower(), value.strip()
        if key == "user-agent":
            if current_rules:
                groups.append((current_agents, current_rules))
                current_agents, current_rules = [], []
            current_agents.append(value.lower())
        elif key in ("allow", "disallow"):
            if value:
                current_rules.append((key, value))
    if current_rules:
        groups.append((current_agents, current_rules))

    applicable = [rules for agents, rules in groups
                  if user_agent in agents or "*" in agents
                  or any(a and a in user_agent for a in agents)]
    if not applicable:
        return True
    best = None
    for rules in applicable:
        for kind, prefix in rules:
            prefix_path = prefix.split("$")[0]
            if path.startswith(prefix_path):
                score = len(prefix_path)
                if best is None or score > best[0] or (score == best[0] and kind == "allow"):
                    best = (score, kind)
    return best is None or best[1] == "allow"


def _fetch(fetcher, url, timeout, headers=None):
    if fetcher is not None:
        if headers:
            try:
                return fetcher(url, headers=headers)
            except TypeError:
                return fetcher(url)
        return fetcher(url)
    return netguard.safe_get(url, timeout=timeout, headers=headers)


def _discover(html_text: str, base_url: str) -> dict:
    """Find one same-host link per surface type. No crawling beyond one hop."""
    base_host = urllib.parse.urlsplit(base_url).netloc.lower()
    found = {}
    for href, label in _LINK.findall(html_text or ""):
        href = href.strip()
        if href.startswith(("mailto:", "tel:", "javascript:")):
            continue
        absolute = urllib.parse.urljoin(base_url, href)
        parts = urllib.parse.urlsplit(absolute)
        if parts.scheme not in ("http", "https") or parts.netloc.lower() != base_host:
            continue
        path = parts.path.rstrip("/") or "/"
        text = re.sub(r"<[^>]+>", " ", label)
        for surface, pattern in SURFACE_PATTERNS.items():
            if surface in found:
                continue
            if pattern.search(path) or pattern.search(text):
                found[surface] = absolute
                break
    return found


def _conditional_headers(ledger, observation_id):
    if not observation_id:
        return {}
    content = ledger.content_object(observation_id)
    if not content:
        return {}
    headers = {}
    if content.get("etag"):
        headers["If-None-Match"] = content["etag"]
    if content.get("last_modified"):
        headers["If-Modified-Since"] = content["last_modified"]
    return headers


def _record_policy(ledger, domain, source, status):
    ledger.record_surface_result(domain, source, status)
    backoff = ledger.backoff_seconds(domain, source)
    if backoff:
        ledger.record_surface_result(domain, source, status, backoff_seconds=backoff)
    return backoff


def _reading(status, content, surface_type, url, domain=None, observed_at=None):
    extracted = assertions.extract_assertions(content) if status == 200 and content else []
    claimed = (propositions.extract(content, domain=domain, surface_type=surface_type,
                                    source=f"surface:{surface_type}",
                                    retrieved_at=observed_at)
               if status == 200 and content and domain else [])
    return {
        "surface_type": surface_type,
        "url": url,
        "status": status,
        "raw_digest": observation.raw_digest(content) if content else None,
        "normalized_digest": observation.normalized_digest(content) if content else None,
        "assertions": extracted,
        "propositions": claimed,
    }


UNCHANGED_REREAD_LIMITATION = (
    "derived from a later re-read whose normalised content was byte-identical to the "
    "observation it is attached to; the observation's own retrieval time and digests are "
    "unchanged")


def _backfill_propositions(ledger, previous_row, current, *, tenant_id="public") -> int:
    """Attach extraction to an existing observation only when the content is identical.

    A surface that answers 304, or answers with content whose normalized digest
    matches the stored reading, is the same content EstCheck already observed.
    Extracting propositions from it now and attaching them to the original
    observation records a new interpretation without touching the observation.
    """
    if previous_row is None or not current.get("propositions"):
        return 0
    existing = ledger.propositions(observation_id=previous_row["id"], limit=500,
                                   latest=False)
    current_version = propositions.PROPOSITION_VERSION
    if existing:
        newest = max((row["extraction_method"] or {}).get("version") or 0
                     for row in existing)
        if newest >= current_version:
            return 0
    original_temporal = (previous_row.get("payload") or {}).get("temporal")
    claimed = []
    for item in current["propositions"]:
        copy = dict(item)
        if original_temporal:
            copy["temporal"] = original_temporal
        else:
            copy["temporal"] = temporal.build_temporal(
                assertion_time=previous_row["observed_at"],
                retrieval_time=previous_row["observed_at"],
                uncertainty=["content was re-read and found byte-identical; the retrieval "
                             "time recorded here is the original observation's"])
        copy["limitations"] = list(item["limitations"]) + [UNCHANGED_REREAD_LIMITATION]
        if existing:
            copy["limitations"].append(
                "a later re-read of unchanged content produced this interpretation at "
                f"version {current_version}; the earlier interpretation remains stored")
        copy["extraction_method"] = dict(item["extraction_method"], reread=True)
        claimed.append(copy)
    ledger.store_propositions(previous_row["id"], previous_row["domain"], claimed,
                              tenant_id=tenant_id)
    return len(claimed)


def _previous_reading(ledger, domain, source):
    for row in ledger.observations(domain=domain, source=source, limit=1):
        content = ledger.content_object(row["id"])
        if content is None:
            return {"status": row.get("http_status"), "raw_digest": None,
                    "normalized_digest": None, "assertions": [], "propositions": []}, row
        return {
            "surface_type": (row.get("payload") or {}).get("surface_type"),
            "url": (row.get("payload") or {}).get("url"),
            "status": row.get("http_status"),
            "raw_digest": content["raw_digest"],
            "normalized_digest": content["normalized_digest"],
            "assertions": [{"assertion_type": a["assertion_type"], "value": a["value"]}
                           for a in ledger.assertions(observation_id=row["id"])],
            "propositions": [{"predicate": p["predicate"], "object": p["object"]}
                             for p in ledger.propositions(observation_id=row["id"])],
        }, row
    return None, None


def collect_surface(ledger, entity, surface_type, url, *, run_id, budget, fetcher=None,
                    tenant_id="public", alternate=False) -> dict:
    domain = entity["domain"]
    now = config.utcnow()
    source_name = f"surface:{surface_type}"
    due = ledger.surface_due(domain, source_name, now)
    if not due["due"]:
        return {"surface_type": surface_type, "url": url, "stored": False,
                "skipped": "backoff", "reason": due["reason"]}
    previous, previous_row = _previous_reading(ledger, domain, source_name)
    previous_content = (ledger.content_object(previous_row["id"])
                        if previous_row else None)
    retention_repair = bool(previous_content) and not previous_content.get("body_format")
    headers = ({} if retention_repair
               else _conditional_headers(ledger, previous_row["id"] if previous_row else None))
    try:
        response = _fetch(fetcher, url, budget.timeout, headers=headers)
    except Exception as exc:
        ledger.record_retrieval_attempt(
            domain=domain, source=f"surface:{surface_type}", url=url, method="https",
            attempted_at=now, ok=False, failure_class="unavailable",
            error=f"{type(exc).__name__}: {exc}", run_id=run_id, tenant_id=tenant_id)
        return {"surface_type": surface_type, "url": url, "status": None,
                "stored": False, "failure": f"{type(exc).__name__}"}

    status = int(getattr(response, "status_code", 0) or 0)
    text = getattr(response, "text", "") or ""
    if len(text) > _MAX_BODY_BYTES:
        text = text[:_MAX_BODY_BYTES]

    if status == 304:
        _record_policy(ledger, domain, source_name, 200)
        ledger.record_retrieval_attempt(
            domain=domain, source=source_name, url=url, method="https",
            attempted_at=now, http_status=304, ok=True, run_id=run_id,
            tenant_id=tenant_id)
        return {"surface_type": surface_type, "url": url, "status": 304,
                "stored": False, "skipped_unchanged": True,
                "conditional": True,
                "previous_observation": previous_row["id"] if previous_row else None}

    _record_policy(ledger, domain, source_name, status or None)
    ledger.record_retrieval_attempt(
        domain=domain, source=source_name, url=url, method="https",
        attempted_at=now, http_status=status, ok=status == 200,
        failure_class=None if status == 200 else (
            "blocked" if status in (401, 403, 429) else
            "server_error" if status >= 500 else "not_found" if status in (404, 410) else "http_error"),
        run_id=run_id, tenant_id=tenant_id)

    if status != 200:
        return {"surface_type": surface_type, "url": url, "status": status,
                "stored": False, "failure": f"http_{status}"}

    current = _reading(status, text, surface_type, url, domain=domain, observed_at=now)

    if previous and previous.get("normalized_digest") == current["normalized_digest"]:
        upgraded = False
        if previous_row is not None:
            upgraded = ledger.upgrade_content_body(
                previous_row["id"], observation.content_record(
                    text, license_class=observation.LICENSE_PERMITTED_EXCERPT,
                    assertions=[], excerpt_chars=MAX_EXCERPT))
        backfilled = _backfill_propositions(ledger, previous_row, current,
                                            tenant_id=tenant_id)
        return {"surface_type": surface_type, "url": url, "status": status,
                "stored": False, "skipped_unchanged": True,
                "body_upgraded": upgraded,
                "retention_repair": retention_repair,
                "backfilled_propositions": backfilled,
                "previous_observation": previous_row["id"] if previous_row else None}

    temporal_block = temporal.from_page(text, now)
    response_headers = getattr(response, "headers", {}) or {}
    content = observation.content_record(
        text, content_type=(response_headers.get("Content-Type")
                            if hasattr(response_headers, "get") else "text/html"),
        license_class=observation.LICENSE_PERMITTED_EXCERPT,
        assertions=current["assertions"], excerpt_chars=MAX_EXCERPT)
    if hasattr(response_headers, "get"):
        content["etag"] = response_headers.get("ETag") or response_headers.get("Etag")
        content["last_modified"] = response_headers.get("Last-Modified")
    accepted = [a for a in current["assertions"]]
    claimed = current["propositions"]
    payload = {
        "surface_type": surface_type,
        "url": url,
        "first_party_alternate": bool(alternate),
        "status": status,
        "content_digest": content["raw_digest"],
        "normalized_digest": content["normalized_digest"],
        "semantic_digest": content["semantic_digest"],
        "canonicalization_version": content["canonicalization_version"],
        "excerpt": (content.get("body") or "")[:MAX_EXCERPT],
        "assertion_count": len(accepted),
        "proposition_count": len(claimed),
        "proposition_summary": propositions.summary(claimed),
        "temporal": temporal_block,
    }
    record = ledger.append_observation(
        domain, f"surface:{surface_type}", payload,
        evidence_quality="web", provenance_class=config.PROVENANCE_LIVE,
        fetch_method="https", http_status=status, observed_at=now)
    ledger.store_content(record["id"], content)
    ledger.store_assertions(record["id"], domain, accepted, temporal_block,
                            subject=domain, tenant_id=tenant_id)
    ledger.store_propositions(record["id"], domain, claimed, tenant_id=tenant_id)
    ledger.upsert_entity("domain", domain, now)
    for item in accepted:
        if item["assertion_type"] == assertions.ASSERTION_OPERATOR:
            name = (item.get("value") or {}).get("name")
            if name:
                ledger.upsert_entity("legal_operator", name, now)

    change = changes.classify(previous=previous, current=current, surface_type=surface_type)
    change_row = None
    if change is not None:
        change_row = ledger.record_change(
            domain=domain, change_class=change["change_class"],
            consequential=change["consequential"], uncertain=change["uncertain"],
            detail=change["detail"], detected_at=now,
            from_observation=previous_row["id"] if previous_row else None,
            to_observation=record["id"], surface_type=surface_type, tenant_id=tenant_id)

    return {"surface_type": surface_type, "url": url, "status": status,
            "observation_id": record["id"], "stored": True,
            "assertions": len(accepted), "propositions": len(claimed),
            "change": change_row}


def _registry_url(surface_type, domain):
    if surface_type == SURFACE_RDAP:
        return f"https://rdap.org/domain/{domain}"
    return f"https://crt.sh/?q=%25.{domain}&output=json"


def collect_registry(ledger, entity, surface_type, *, run_id, budget, tenant_id="public",
                     rdap_client=None, ct_client=None) -> dict:
    """Deliberate registry and certificate collection for one entity.

    These sources are not web pages, so they are not fetched like surfaces: the
    registry answers a structured question about the domain itself. They are
    collected even when the entity's website denies automated access, because a
    bot wall is not evidence about the business and must not remove it from the
    corpus.
    """
    import json as json_mod

    domain = entity["domain"]
    now = config.utcnow()
    source_name = surface_type
    url = _registry_url(surface_type, domain)
    due = ledger.surface_due(domain, source_name, now)
    if not due["due"]:
        return {"surface_type": surface_type, "url": url, "stored": False,
                "skipped": "backoff", "reason": due["reason"]}
    previous, previous_row = _previous_reading(ledger, domain, source_name)
    client = (rdap_client or sources.rdap) if surface_type == SURFACE_RDAP \
        else (ct_client or sources.crtsh)
    try:
        budget.spend()
        result = client(domain)
    except Exception as exc:
        ledger.record_retrieval_attempt(
            domain=domain, source=source_name, url=url, method=surface_type,
            attempted_at=now, ok=False, failure_class="unavailable",
            error=f"{type(exc).__name__}: {exc}", run_id=run_id, tenant_id=tenant_id)
        return {"surface_type": surface_type, "url": url, "status": None,
                "stored": False, "failure": f"{type(exc).__name__}"}

    available = bool(getattr(result, "available", False))
    status = getattr(result, "http_status", None)
    _record_policy(ledger, domain, source_name, status if available else (status or None))
    ledger.record_retrieval_attempt(
        domain=domain, source=source_name, url=url, method=surface_type,
        attempted_at=now, http_status=status, ok=available,
        failure_class=None if available else "unavailable",
        error=None if available else str(getattr(result, "error", "") or "")[:200],
        run_id=run_id, tenant_id=tenant_id)
    if not available:
        return {"surface_type": surface_type, "url": url, "status": status,
                "stored": False, "failure": str(getattr(result, "error", "unavailable"))}

    payload = dict(getattr(result, "payload", {}) or {})
    payload.pop("registrant", None)
    payload["fetched_at"] = getattr(result, "fetched_at", now)
    payload["origin_class"] = getattr(result, "origin_class", None)
    payload["upstream"] = getattr(result, "upstream", source_name)
    payload.pop("registrant", None)
    canonical = json_mod.dumps(payload, sort_keys=True, ensure_ascii=False)
    claimed = propositions.from_registry(surface_type, payload, domain=domain,
                                        observed_at=now, source=source_name)
    digest = observation.raw_digest(canonical)
    current = {"surface_type": surface_type, "url": url, "status": status or 200,
               "raw_digest": digest, "normalized_digest": digest,
               "assertions": [], "propositions": claimed}
    if previous and previous.get("normalized_digest") == digest:
        return {"surface_type": surface_type, "url": url, "status": status,
                "stored": False, "skipped_unchanged": True,
                "previous_observation": previous_row["id"] if previous_row else None}

    temporal_block = temporal.build_temporal(
        assertion_time=now, retrieval_time=now,
        uncertainty=["this records when EstCheck read the registry, not when any registry "
                     "event occurred"])
    content = observation.content_record(
        canonical, content_type="application/json",
        license_class=observation.LICENSE_PUBLIC_OBSERVATION,
        assertions=[], excerpt_chars=MAX_EXCERPT)
    record = ledger.append_observation(
        domain, source_name,
        {"surface_type": surface_type, "url": url, "status": status,
         "content_digest": content["raw_digest"],
         "normalized_digest": content["normalized_digest"],
         "semantic_digest": content["semantic_digest"],
         "canonicalization_version": content["canonicalization_version"],
         "excerpt": (content.get("body") or "")[:MAX_EXCERPT],
         "proposition_count": len(claimed),
         "proposition_summary": propositions.summary(claimed),
         "temporal": temporal_block},
        evidence_quality="registry" if surface_type == SURFACE_RDAP else "log",
        provenance_class=config.PROVENANCE_LIVE,
        fetch_method=surface_type, http_status=status, observed_at=now,
        negative_evidence=getattr(result, "negative_evidence", None))
    ledger.store_content(record["id"], content)
    ledger.store_propositions(record["id"], domain, claimed, tenant_id=tenant_id)
    change = changes.classify(previous=previous, current=current,
                              surface_type=surface_type)
    change_row = None
    if change is not None:
        change_row = ledger.record_change(
            domain=domain, change_class=change["change_class"],
            consequential=change["consequential"], uncertain=change["uncertain"],
            detail=change["detail"], detected_at=now,
            from_observation=previous_row["id"] if previous_row else None,
            to_observation=record["id"], surface_type=surface_type,
            tenant_id=tenant_id)
    return {"surface_type": surface_type, "url": url, "status": status,
            "observation_id": record["id"], "stored": True,
            "propositions": len(claimed), "change": change_row}


def collect_entity(ledger, entity, *, run_id, budget, fetcher=None,
                   surfaces=None, tenant_id="public", rdap_client=None,
                   ct_client=None) -> dict:
    domain = entity["domain"]
    requested = list(surfaces or entity.get("surfaces") or [SURFACE_TERMS, SURFACE_PRIVACY])
    registry_requested = [item for item in requested if item in REGISTRY_SURFACES]
    requested = [item for item in requested if item not in REGISTRY_SURFACES]
    max_surfaces = int(entity.get("max_surfaces") or 3)
    now = config.utcnow()
    result = {"domain": domain, "category": entity.get("category"),
              "surfaces": [], "observed": False, "failure": None}

    robots_url = f"https://{domain}/robots.txt"
    cached_robots = ledger.robots_cached(domain, max_age_seconds=86400)
    if cached_robots is not None:
        robots_text = cached_robots.get("body") or ""
        robots_source = "cache"
    else:
        robots_source = "fetched"
        try:
            budget.spend()
            robots = _fetch(fetcher, robots_url, budget.timeout)
            robots_text = getattr(robots, "text", "") or ""
            robots_status = getattr(robots, "status_code", None)
            ledger.store_robots(domain, robots_text, robots_status, now)
            ledger.record_retrieval_attempt(
                domain=domain, source="robots", url=robots_url, method="https",
                attempted_at=now, http_status=robots_status,
                ok=robots_status == 200, run_id=run_id, tenant_id=tenant_id)
        except Exception as exc:
            robots_text = ""
            ledger.record_retrieval_attempt(
                domain=domain, source="robots", url=robots_url, method="https",
                attempted_at=now, ok=False, failure_class="unavailable",
                error=f"{type(exc).__name__}: {exc}", run_id=run_id, tenant_id=tenant_id)
    result["robots"] = robots_source

    for surface_type in registry_requested:
        try:
            outcome = collect_registry(ledger, entity, surface_type, run_id=run_id,
                                       budget=budget, tenant_id=tenant_id,
                                       rdap_client=rdap_client, ct_client=ct_client)
        except BudgetExceeded:
            result["surfaces"].append({"surface_type": surface_type, "skipped": "budget"})
            break
        except Exception as exc:
            outcome = {"surface_type": surface_type, "stored": False,
                       "failure": f"{type(exc).__name__}: {exc}"}
        result["surfaces"].append(outcome)
        if outcome.get("stored"):
            result["observed"] = True

    homepage = f"https://{domain}"
    discovered = {}
    due = ledger.surface_due(domain, "surface:homepage", now)
    if not due["due"]:
        result["skipped"] = "backoff"
        result["reason"] = due["reason"]
        return result
    if not robots_allows(robots_text, "/"):
        result["surfaces"].append({"surface_type": "homepage", "url": homepage,
                                   "skipped": "robots_disallow"})
        result["failure"] = "homepage_robots_disallow"
        return result
    try:
        budget.spend()
        homepage_previous, homepage_previous_row = _previous_reading(
            ledger, domain, "surface:homepage")
        page = _fetch(fetcher, homepage, budget.timeout,
                      headers=_conditional_headers(
                          ledger, homepage_previous_row["id"] if homepage_previous_row else None))
        status = int(getattr(page, "status_code", 0) or 0)
        text = getattr(page, "text", "") or ""
        if status == 304:
            _record_policy(ledger, domain, "surface:homepage", 200)
            ledger.record_retrieval_attempt(
                domain=domain, source="surface:homepage", url=homepage, method="https",
                attempted_at=now, http_status=304, ok=True, run_id=run_id,
                tenant_id=tenant_id)
            result["observed"] = True
            result["homepage_status"] = 304
            result["surfaces"].append({"surface_type": "homepage", "status": 304,
                                       "stored": False, "skipped_unchanged": True,
                                       "conditional": True})
            return result
        _record_policy(ledger, domain, "surface:homepage",
                       200 if status == 200 else (status or None))
        ledger.record_retrieval_attempt(
            domain=domain, source="surface:homepage", url=homepage, method="https",
            attempted_at=now, http_status=status, ok=status == 200,
            failure_class=None if status == 200 else "http_error", run_id=run_id,
            tenant_id=tenant_id)
        result["homepage_status"] = status
        if status == 200:
            result["observed"] = True
            discovered = _discover(text, homepage)
            previous, previous_row = homepage_previous, homepage_previous_row
            current = _reading(status, text, "homepage", homepage, domain=domain,
                               observed_at=now)
            if previous and previous.get("normalized_digest") == current["normalized_digest"]:
                backfilled = _backfill_propositions(ledger, previous_row, current,
                                                    tenant_id=tenant_id)
                result["surfaces"].append({"surface_type": "homepage", "status": status,
                                           "stored": False, "skipped_unchanged": True,
                                           "backfilled_propositions": backfilled})
            else:
                temporal_block = temporal.from_page(text, now)
                content = observation.content_record(
                    text, license_class=observation.LICENSE_PERMITTED_EXCERPT,
                    assertions=current["assertions"], excerpt_chars=MAX_EXCERPT)
                record = ledger.append_observation(
                    domain, "surface:homepage",
                    {"surface_type": "homepage", "url": homepage, "status": status,
                     "content_digest": content["raw_digest"],
                     "normalized_digest": content["normalized_digest"],
                     "semantic_digest": content["semantic_digest"],
                     "canonicalization_version": content["canonicalization_version"],
                     "excerpt": (content.get("body") or "")[:MAX_EXCERPT],
                     "assertion_count": len(current["assertions"]),
                     "proposition_count": len(current["propositions"]),
                     "proposition_summary": propositions.summary(current["propositions"]),
                     "temporal": temporal_block},
                    evidence_quality="web", provenance_class=config.PROVENANCE_LIVE,
                    fetch_method="https", http_status=status, observed_at=now)
                ledger.store_content(record["id"], content)
                ledger.store_assertions(record["id"], domain, current["assertions"],
                                        temporal_block, subject=domain, tenant_id=tenant_id)
                ledger.store_propositions(record["id"], domain, current["propositions"],
                                          tenant_id=tenant_id)
                ledger.upsert_entity("domain", domain, now)
                change = changes.classify(previous=previous, current=current,
                                          surface_type="homepage")
                change_row = None
                if change is not None:
                    change_row = ledger.record_change(
                        domain=domain, change_class=change["change_class"],
                        consequential=change["consequential"], uncertain=change["uncertain"],
                        detail=change["detail"], detected_at=now,
                        from_observation=previous_row["id"] if previous_row else None,
                        to_observation=record["id"], surface_type="homepage",
                        tenant_id=tenant_id)
                result["surfaces"].append({"surface_type": "homepage", "status": status,
                                           "stored": True, "observation_id": record["id"],
                                           "propositions": len(current["propositions"]),
                                           "change": change_row})
    except BudgetExceeded:
        raise
    except Exception as exc:
        ledger.record_retrieval_attempt(
            domain=domain, source="surface:homepage", url=homepage, method="https",
            attempted_at=now, ok=False, failure_class="unavailable",
            error=f"{type(exc).__name__}: {exc}", run_id=run_id, tenant_id=tenant_id)
        result["failure"] = f"{type(exc).__name__}: {exc}"

    if not result["observed"]:
        # Do not overwrite a real cause with a summary. The homepage attempt already
        # records the exception that ended it; replacing that with "homepage_http_None"
        # loses whether the host timed out, refused the connection or answered an
        # error, and those call for different responses.
        if not result.get("failure"):
            status = result.get("homepage_status")
            result["failure"] = (f"homepage_http_{status}" if status is not None
                                 else "homepage_not_attempted")
        alternates = entity.get("alternates") or {}
        for surface_type, alternate_url in list(alternates.items())[:max_surfaces]:
            if surface_type not in SURFACE_TYPES:
                continue
            if not robots_allows(robots_text, urllib.parse.urlsplit(alternate_url).path or "/"):
                result["surfaces"].append({"surface_type": surface_type,
                                           "url": alternate_url,
                                           "skipped": "robots_disallow"})
                continue
            try:
                budget.spend()
                outcome = collect_surface(ledger, entity, surface_type, alternate_url,
                                          run_id=run_id, budget=_NoSpend(budget),
                                          fetcher=fetcher, tenant_id=tenant_id,
                                          alternate=True)
                result["surfaces"].append(outcome)
                if outcome.get("stored"):
                    result["observed"] = True
                    result["coverage_source"] = "first_party_alternate"
            except BudgetExceeded:
                result["surfaces"].append({"surface_type": surface_type, "skipped": "budget"})
                break
            except Exception as exc:
                result["surfaces"].append({"surface_type": surface_type,
                                           "failure": f"{type(exc).__name__}: {exc}"})
        return result

    for surface_type in requested:
        if len([s for s in result["surfaces"]
                if s.get("stored") or s.get("skipped_unchanged")]) >= max_surfaces:
            break
        url = discovered.get(surface_type)
        blocked_by_robots = False
        if not url:
            for candidate in CANDIDATES.get(surface_type, []):
                if not robots_allows(robots_text, candidate):
                    blocked_by_robots = True
                    continue
                url = f"https://{domain}{candidate}"
                break
        if not url:
            # Try every permitted path before giving up, and record why the surface
            # was abandoned. Breaking after the first candidate meant a site that
            # disallowed /terms but served /terms-of-service was recorded as having
            # no terms page at all, and the empty surface list left no trace of it.
            result["surfaces"].append({
                "surface_type": surface_type, "url": None,
                "skipped": "robots_disallow" if blocked_by_robots
                else "no_candidate_surface"})
            continue
        parsed = urllib.parse.urlsplit(url)
        if not robots_allows(robots_text, parsed.path or "/"):
            result["surfaces"].append({"surface_type": surface_type, "url": url,
                                       "skipped": "robots_disallow"})
            continue
        try:
            budget.spend()
        except BudgetExceeded:
            result["surfaces"].append({"surface_type": surface_type, "skipped": "budget"})
            break
        try:
            outcome = collect_surface(ledger, entity, surface_type, url, run_id=run_id,
                                      budget=_NoSpend(budget), fetcher=fetcher,
                                      tenant_id=tenant_id)
            result["surfaces"].append(outcome)
        except BudgetExceeded:
            result["surfaces"].append({"surface_type": surface_type, "skipped": "budget"})
            break
        except Exception as exc:
            result["surfaces"].append({"surface_type": surface_type,
                                       "failure": f"{type(exc).__name__}: {exc}"})
    return result


class _NoSpend:
    """Pass the budget through to a surface fetch that was already charged."""

    def __init__(self, budget):
        self._budget = budget
        self.timeout = budget.timeout
        self.requests = budget.requests
        self.delay = 0.0

    def spend(self):
        return None


OUTCOME_OBSERVED = "observed"
OUTCOME_PARTIAL = "partial"
OUTCOME_UNCHANGED = "unchanged"
OUTCOME_FAILED = "failed"
OUTCOME_DEFERRED = "deferred"
OUTCOME_UNKNOWN = "unknown"

_MAX_FAILURE_CHARS = 120


def _surface_result(surface: dict) -> str:
    if surface.get("stored"):
        return "stored"
    if surface.get("skipped_unchanged"):
        return "unchanged"
    if surface.get("failure"):
        return "failed"
    if surface.get("skipped"):
        return "deferred"
    return "unknown"


def _classify_failure(failure) -> str:
    text = str(failure).lower()
    if "timeout" in text or "timedout" in text:
        return "failed:timeout"
    if text.startswith("http_") or text.startswith("homepage_http_"):
        return f"failed:{text[:_MAX_FAILURE_CHARS]}"
    if "connection" in text or "ssl" in text or "unreachable" in text:
        return "failed:unreachable"
    if "dns" in text or "resolve" in text or "nodename" in text:
        return "failed:dns"
    return "failed:other"


def failure_class(surface: dict) -> str | None:
    """Why a surface did not produce an observation, in a bounded vocabulary.

    The raw exception text is transport detail; what a later decision needs is the
    kind of failure. The distinction that matters operationally is between a host
    that answered and refused, a host that could not be reached, and a source this
    collector chose not to read again yet.
    """
    result = _surface_result(surface)
    if result in ("stored", "unchanged"):
        return None
    skipped = surface.get("skipped")
    if skipped:
        return f"deferred:{skipped}"
    failure = surface.get("failure")
    if not failure:
        return None
    return _classify_failure(failure)


def selection_state(ledger, entities: list[dict]) -> dict:
    """Why each selected entity was selected, in the terms the ordering used.

    An acquisition record that says an entity was attempted but not why is not
    diagnosable: "never observed" and "stale" are different facts, and the first is
    the one that moves breadth.
    """
    rows = ledger.conn.execute(
        "SELECT domain, MAX(observed_at) AS last_observed FROM observations"
        " GROUP BY domain").fetchall()
    last = {row["domain"]: row["last_observed"] for row in rows}
    state = {}
    for entity in entities:
        domain = entity["domain"]
        state[domain] = {
            "reason": "never_observed" if domain not in last else "stale",
            "last_observed": last.get(domain),
        }
    return state


def entity_outcomes(result: dict, *, selection: dict | None = None) -> list[dict]:
    """One durable, bounded record per selected entity.

    The cycle used to print counts and discard the per-entity detail, so an entity
    that failed could not be diagnosed without re-running the whole acquisition.
    This keeps the diagnosable part and drops the transport noise: no response
    bodies, no headers, no unbounded exception text.
    """
    selection = selection or {}
    records = []
    for entity in result.get("results") or []:
        domain = entity.get("domain")
        surfaces = entity.get("surfaces") or []
        stored = [s for s in surfaces if s.get("stored")]
        failed = [s for s in surfaces if _surface_result(s) == "failed"]
        deferred = [s for s in surfaces if _surface_result(s) == "deferred"]
        unchanged = [s for s in surfaces if _surface_result(s) == "unchanged"]
        entity_failure = entity.get("failure")
        if entity.get("skipped"):
            outcome = OUTCOME_DEFERRED
        elif stored and (failed or deferred):
            outcome = OUTCOME_PARTIAL
        elif stored:
            outcome = OUTCOME_OBSERVED
        elif failed:
            outcome = OUTCOME_FAILED
        elif deferred:
            outcome = OUTCOME_DEFERRED
        elif entity_failure:
            outcome = OUTCOME_FAILED
        elif unchanged:
            outcome = OUTCOME_UNCHANGED
        else:
            outcome = OUTCOME_UNKNOWN
        classes = sorted({c for c in (failure_class(s) for s in surfaces) if c})
        if entity_failure and not classes:
            classes = [_classify_failure(entity_failure)]
        yield_count = sum(int(s.get("propositions") or 0) for s in stored)
        yield_count += sum(int(s.get("backfilled_propositions") or 0) for s in surfaces)
        chosen = selection.get(domain) or {}
        records.append({
            "domain": domain,
            "category": entity.get("category"),
            "selection": {"reason": chosen.get("reason"),
                          "last_observed": chosen.get("last_observed")},
            "outcome": outcome,
            "surfaces": [{"surface_type": s.get("surface_type"),
                          "result": _surface_result(s),
                          "status": s.get("status"),
                          "failure_class": failure_class(s),
                          "observation_id": s.get("observation_id"),
                          "skipped": s.get("skipped")}
                         for s in surfaces][:8],
            "failure_classes": classes,
            "observation_ids": [s["observation_id"] for s in stored
                                if s.get("observation_id")][:5],
            "proposition_yield": yield_count,
            "retry_eligible": outcome in (OUTCOME_FAILED, OUTCOME_PARTIAL,
                                          OUTCOME_UNKNOWN),
            "not_retry_eligible_because": (
                "the source itself is being backed off" if any(
                    (s.get("skipped") == "backoff") for s in deferred) else None),
        })
    return records


def outcome_summary(records: list[dict]) -> dict:
    by_outcome: dict[str, int] = {}
    by_class: dict[str, int] = {}
    for record in records:
        by_outcome[record["outcome"]] = by_outcome.get(record["outcome"], 0) + 1
        for name in record["failure_classes"]:
            by_class[name] = by_class.get(name, 0) + 1
    return {
        "entities": len(records),
        "by_outcome": by_outcome,
        "by_failure_class": by_class,
        "proposition_yield": sum(record["proposition_yield"] for record in records),
        "retry_eligible": sum(1 for record in records if record["retry_eligible"]),
        "note": ("a deferred surface was not attempted by choice, a failed surface was "
                 "attempted and did not yield an observation, and an entity with no "
                 "stored observation is not evidence that it has no commercial terms"),
    }


def order_by_need(ledger, entities: list[dict]) -> list[dict]:
    """Never-observed first, then the stalest, then alphabetical.

    Taking the first N of the cohort file meant the same leading domains were
    re-observed every cycle while the rest of the cohort was never reached: a
    hundred and twenty counterparties were configured and thirty-three were ever
    seen. Ordering by need makes a limited cycle widen the corpus instead of
    polishing the same corner of it.
    """
    last_seen = {row["domain"]: row["last"] for row in ledger.conn.execute(
        "SELECT domain, MAX(observed_at) AS last FROM observations GROUP BY domain")}
    def key(entity):
        domain = entity.get("domain") or ""
        seen = last_seen.get(domain)
        return (0 if seen is None else 1, seen or "", domain)
    return sorted(entities, key=key)


def collect(ledger, cohort, *, budget=None, limit_entities=None, fetcher=None,
            tenant_id="public", rdap_client=None, ct_client=None) -> dict:
    entities = cohort.get("entities", [])
    if limit_entities:
        entities = order_by_need(ledger, entities)[:int(limit_entities)]
    reasons = selection_state(ledger, entities)
    budget = budget or Budget()
    run = ledger.start_collection_run(cohort.get("name") or "cohort")
    counts = {"entities_attempted": 0, "entities_observed": 0, "requests": 0,
              "stored": 0, "skipped_unchanged": 0, "failures": 0, "changes": 0,
              "propositions": 0}
    results = []
    try:
        for entity in entities:
            counts["entities_attempted"] += 1
            try:
                outcome = collect_entity(ledger, entity, run_id=run["id"], budget=budget,
                                         fetcher=fetcher, tenant_id=tenant_id,
                                         rdap_client=rdap_client, ct_client=ct_client)
            except BudgetExceeded:
                results.append({"domain": entity["domain"], "skipped": "budget_exhausted"})
                break
            results.append(outcome)
            if outcome.get("observed"):
                counts["entities_observed"] += 1
            for surface in outcome.get("surfaces", []):
                if surface.get("stored"):
                    counts["stored"] += 1
                if surface.get("skipped_unchanged"):
                    counts["skipped_unchanged"] += 1
                counts["propositions"] += int(surface.get("propositions") or 0)
                counts["propositions"] += int(surface.get("backfilled_propositions") or 0)
                if surface.get("failure"):
                    counts["failures"] += 1
                if surface.get("change"):
                    counts["changes"] += 1
            if outcome.get("failure"):
                counts["failures"] += 1
    finally:
        counts["requests"] = budget.requests
        ledger.finish_collection_run(run["id"], **counts)
    records = entity_outcomes({"results": results}, selection=reasons)
    return {"run_id": run["id"], "cohort": cohort.get("name"),
            "started_at": run["started_at"], "counts": counts, "results": results,
            "outcomes": records, "outcome_summary": outcome_summary(records)}


def run_monitors(ledger, *, fetcher=None, budget=None, tenant_id=None) -> dict:
    """Execute active monitors once, recording traceable events.

    A monitor run performs the same bounded collection as a cohort run for the
    subscribed surfaces, then records one event per detected change. Running
    this from a scheduler is what makes recurring monitoring true; a monitor
    record alone is not a schedule.
    """
    budget = budget or Budget(max_requests=60)
    monitors = ledger.monitors(tenant_id)
    results = []
    for monitor in monitors:
        if not monitor.get("active"):
            continue
        entity = {"domain": monitor["domain"],
                  "surfaces": monitor["surfaces"],
                  "max_surfaces": max(1, len(monitor["surfaces"])) + 1}
        run = ledger.start_collection_run(f"monitor:{monitor['id']}")
        counts = {"entities_attempted": 1, "entities_observed": 0, "requests": 0,
                  "stored": 0, "skipped_unchanged": 0, "failures": 0, "changes": 0}
        outcome = collect_entity(ledger, entity, run_id=run["id"], budget=budget,
                                 fetcher=fetcher, tenant_id=monitor["tenant_id"])
        counts["entities_observed"] = 1 if outcome.get("observed") else 0
        detected = []
        for surface in outcome.get("surfaces", []):
            if surface.get("stored"):
                counts["stored"] += 1
            if surface.get("skipped_unchanged"):
                counts["skipped_unchanged"] += 1
            if surface.get("failure"):
                counts["failures"] += 1
            change = surface.get("change")
            if change:
                counts["changes"] += 1
                event = ledger.add_monitor_event(
                    monitor["id"], change["id"],
                    f"{change['change_class']} on {change.get('surface_type')}")
                from . import notify
                delivery = notify.deliver(ledger, monitor, event, change)
                detected.append({**event, "delivery": {
                    "channel": delivery.get("channel"),
                    "status": delivery.get("status"),
                    "duplicate": delivery.get("duplicate", False),
                    "notification_hash": delivery.get("notification_hash")}})
        counts["requests"] = budget.requests
        ledger.finish_collection_run(run["id"], **counts)
        results.append({"monitor_id": monitor["id"], "domain": monitor["domain"],
                        "events": detected, "counts": counts})
    return {"monitors_run": len(results), "results": results,
            "note": ("a monitor run is a real observation run; each event is backed by an "
                     "observation and a change record, and no event is emitted for a failed "
                     "retrieval")}
