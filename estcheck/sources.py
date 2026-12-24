import json
import time
import urllib.parse

import requests

from . import config, netguard

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36 EstCheckBot/0.3 (+counterparty-intelligence)"
)
TIMEOUT = 20


ORIGIN_PRIMARY = "primary_authoritative"
ORIGIN_DIRECT = "direct_observation"
ORIGIN_SELF_REPORTED = "self_reported"
ORIGIN_AGGREGATOR = "aggregator"

SOURCE_ORIGINS = {
    "rdap": (ORIGIN_PRIMARY, "IANA/registry RDAP"),
    "crtsh": (ORIGIN_PRIMARY, "certificate transparency logs"),
    "fdic": (ORIGIN_PRIMARY, "FDIC BankFind"),
    "cfpb": (ORIGIN_PRIMARY, "CFPB (retired endpoint)"),
    "wayback": (ORIGIN_DIRECT, "Internet Archive captures (archived, not contemporaneous)"),
    "site": (ORIGIN_SELF_REPORTED, "counterparty's own site"),
    "ucp": (ORIGIN_SELF_REPORTED, "counterparty's own UCP profile"),
}


class SourceResult:
    def __init__(self, source, ok=True, payload=None, fetch_method=None, http_status=None,
                 negative_evidence=None, error=None, fetched_at=None, origin_class=None, upstream=None):
        self.source = source
        self.ok = ok
        self.payload = payload or {}
        self.fetch_method = fetch_method
        self.http_status = http_status
        self.negative_evidence = negative_evidence
        self.error = error
        self.fetched_at = fetched_at or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        oc, up = SOURCE_ORIGINS.get(source, (ORIGIN_DIRECT, source))
        self.origin_class = origin_class or oc
        self.upstream = upstream or up

    @property
    def available(self):
        return self.ok and self.error is None

    def negative(self, source, search_terms, date_range, coverage_note):
        self.negative_evidence = {
            "source": source,
            "search_terms": search_terms,
            "date_range": date_range,
            "coverage_note": coverage_note,
        }
        return self


def _get(url, headers=None, timeout=TIMEOUT, retries=2):
    last_exc = None
    for attempt in range(retries + 1):
        try:
            return requests.get(url, headers=headers or {"User-Agent": UA, "Accept": "application/json, text/html, */*"}, timeout=timeout)
        except requests.RequestException as e:
            last_exc = e
            if attempt < retries:
                time.sleep(0.5 * (attempt + 1))
    raise last_exc


def rdap(domain: str) -> SourceResult:
    url = f"https://rdap.org/domain/{urllib.parse.quote(domain)}"
    try:
        r = _get(url)
        if r.status_code == 200:
            data = r.json()
            events = {}
            for ev in data.get("events", []):
                events[ev.get("eventAction")] = ev.get("eventDate")
            registrant = None
            entities = data.get("entities", [])
            names = [e.get("vcardArray", [None, []])[1] for e in entities]
            for n in names:
                for item in n:
                    if item and item[0] == "fn":
                        registrant = item[3]
            registrar = None
            for e in entities:
                roles = e.get("roles", [])
                if "registrar" in roles:
                    v = e.get("vcardArray", [None, []])[1]
                    for item in v:
                        if item and item[0] == "fn":
                            registrar = item[3]
            payload = {
                "domain": domain,
                "handle": data.get("handle"),
                "status": data.get("status", []),
                "events": events,
                "registrar": registrar,
                "registrant": registrant,
                "nameservers": [ns.get("ldhName") for ns in data.get("nameservers", []) if ns.get("ldhName")],
            }
            return SourceResult("rdap", payload=payload, fetch_method="direct", http_status=r.status_code)
        if r.status_code == 404:
            return SourceResult("rdap", payload={"domain": domain, "events": {}}, fetch_method="direct",
                                http_status=r.status_code).negative(
                "rdap.org", [domain], _today_range(),
                "RDAP returned 404: no registration record for this object. Absence of an RDAP record is not proof of non-registration.")
        return SourceResult("rdap", ok=False, fetch_method="direct", http_status=r.status_code,
                            error=f"rdap http {r.status_code}")
    except requests.RequestException as e:
        return SourceResult("rdap", ok=False, error=f"rdap unavailable: {type(e).__name__}")


def crtsh(domain: str) -> SourceResult:
    url = "https://crt.sh/?q=%25." + urllib.parse.quote(domain) + "&output=json"
    try:
        r = _get(url)
        if r.status_code == 200:
            rows = r.json()
            first = None
            issuers = sorted({row.get("issuer_name", "") for row in rows})
            for row in sorted(rows, key=lambda x: x.get("not_before", "")):
                first = {"not_before": row.get("not_before"), "issuer": row.get("issuer_name"),
                         "common_name": row.get("common_name")}
                break
            payload = {"domain": domain, "cert_count": len(rows), "first_cert": first, "issuers": issuers}
            if not rows:
                return SourceResult("crtsh", payload=payload, fetch_method="direct",
                                    http_status=r.status_code).negative(
                    "crt.sh", [f"%.{domain}"], _today_range(),
                    "crt.sh CT-log search returned zero certificates; CT logs may lag and only cover CA-issued certs.")
            return SourceResult("crtsh", payload=payload, fetch_method="direct", http_status=r.status_code)
        return SourceResult("crtsh", ok=False, fetch_method="direct", http_status=r.status_code,
                            error=f"crtsh http {r.status_code}")
    except requests.RequestException as e:
        return SourceResult("crtsh", ok=False, error=f"crtsh unavailable: {type(e).__name__}")


def cfpb_complaints(company: str, domain: str) -> SourceResult:
    if not company:
        return SourceResult("cfpb", payload={"company": company, "count": 0}).negative(
            "consumerfinance.gov complaint API", [company or domain], _today_range(),
            "No company name extracted; search skipped.")
    url = "https://www.consumerfinance.gov/data-research/consumer-complaint-database/api/v1/"
    params = {"company": company, "size": 100}
    try:
        r = requests.get(url, params=params, headers={"User-Agent": UA, "Accept": "application/json"}, timeout=TIMEOUT)
        if r.status_code == 200:
            data = r.json()
            hits = data.get("hits", {}).get("total", {})
            count = hits.get("value", 0) if isinstance(hits, dict) else hits
            payload = {"company": company, "domain": domain, "complaint_count": count}
            if count == 0:
                return SourceResult("cfpb", payload=payload, fetch_method="direct",
                                    http_status=r.status_code).negative(
                    "CFPB consumer complaint database (public API)", [company], _today_range(),
                    "Zero complaints matched the exact company name string; name variants and subsidiaries are not covered by exact-match search.")
            return SourceResult("cfpb", payload=payload, fetch_method="direct", http_status=r.status_code)
        return SourceResult("cfpb", ok=False, fetch_method="direct", http_status=r.status_code,
                            error=f"cfpb http {r.status_code}")
    except requests.RequestException as e:
        return SourceResult("cfpb", ok=False, error=f"cfpb unavailable: {type(e).__name__}")


def fdic_bankfind(name: str) -> SourceResult:
    url = "https://banks.data.fdic.gov/api/institutions"
    params = {
        "filters": f'NAME:"{name}"',
        "fields": "NAME,CERT,STNAME,ACTIVE,CHANGEC1,CHANGEC2,CHANGEC3,CHANGEC4",
        "limit": 10,
        "format": "json",
    }
    try:
        r = requests.get(url, params=params, headers={"User-Agent": UA, "Accept": "application/json"}, timeout=TIMEOUT)
        if r.status_code == 200:
            data = r.json().get("data", [])
            matches = []
            for d in data:
                v = d.get("data", d)
                matches.append({
                    "name": v.get("NAME"),
                    "cert": v.get("CERT"),
                    "state": v.get("STNAME"),
                    "active": v.get("ACTIVE"),
                })
            payload = {"query": name, "matches": matches, "found": bool(matches)}
            if not matches:
                return SourceResult("fdic", payload=payload, fetch_method="direct",
                                    http_status=r.status_code).negative(
                    "FDIC BankFind Suite API (public)", [name], _today_range(),
                    "Exact-name search returned no institution; DBAs, trade names, and recently chartered banks may not match the claimed legal name.")
            return SourceResult("fdic", payload=payload, fetch_method="direct", http_status=r.status_code)
        return SourceResult("fdic", ok=False, fetch_method="direct", http_status=r.status_code,
                            error=f"fdic http {r.status_code}")
    except requests.RequestException as e:
        return SourceResult("fdic", ok=False, error=f"fdic unavailable: {type(e).__name__}")


def wayback_latest(domain: str) -> SourceResult:
    targets = [domain] if domain.startswith("www.") else [domain, "www." + domain]
    payload = {"domain": domain, "snapshot": None, "timestamp": None, "status": None, "queried": targets}
    for target in targets:
        url = f"https://archive.org/wayback/available?url={urllib.parse.quote(target)}"
        try:
            r = _get(url)
        except requests.RequestException as e:
            return SourceResult("wayback", ok=False, error=f"wayback unavailable: {type(e).__name__}")
        if r.status_code != 200:
            return SourceResult("wayback", ok=False, fetch_method="wayback-api", http_status=r.status_code,
                                error=f"wayback http {r.status_code}")
        snap = r.json().get("archived_snapshots", {}).get("closest", {})
        if snap.get("url"):
            payload.update({"snapshot": snap.get("url"), "timestamp": snap.get("timestamp"),
                            "status": snap.get("status"), "matched": target})
            return SourceResult("wayback", payload=payload, fetch_method="wayback-api", http_status=r.status_code)
    return SourceResult("wayback", payload=payload, fetch_method="wayback-api", http_status=200).negative(
        "Internet Archive Wayback Machine", targets, _today_range(),
        "No archived snapshot for bare or www host; coverage is incomplete and skewed to popular pages.")


def fetch_site(domain: str, fetcher=None) -> SourceResult:
    url = "https://" + domain
    attempts = []
    routes = [("direct", lambda u: netguard.safe_get(u, headers={"User-Agent": UA}, timeout=TIMEOUT))]
    if fetcher is not None:
        routes.append(("fallback", fetcher))
    else:
        def _wayback_fetch(u):
            snap = wayback_latest(domain)
            if snap.available and snap.payload.get("snapshot"):
                snap_url = snap.payload["snapshot"]
                if snap_url.startswith("http://"):
                    snap_url = "https://" + snap_url[len("http://"):]
                return netguard.safe_get(snap_url, headers={"User-Agent": UA}, timeout=TIMEOUT)
            raise requests.HTTPError("no wayback snapshot")
        routes.append(("wayback-snapshot", _wayback_fetch))
    for method, fn in routes:
        try:
            r = fn(url)
            status = r.status_code
            attempts.append((method, status))
            if status == 200:
                return SourceResult("site", payload={
                    "domain": domain, "url": r.url, "final_url": r.url,
                    "status": status, "content": r.text, "fetch_attempts": attempts,
                }, fetch_method=method, http_status=status)
            if status in (403, 429) or status >= 500:
                continue
            return SourceResult("site", payload={"domain": domain, "url": url, "status": status,
                                                 "fetch_attempts": attempts},
                                fetch_method=method, http_status=status,
                                negative_evidence=None)
        except requests.RequestException:
            attempts.append((method, None))
            continue
    return SourceResult("site", ok=False, fetch_method="exhausted",
                        http_status=None,
                        error="; ".join(f"{m}:{s}" for m, s in attempts) or "no routes")


def _today_range() -> str:
    t = time.strftime("%Y-%m-%d", time.gmtime())
    return f"query executed {t}"
