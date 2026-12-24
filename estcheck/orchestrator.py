import time
from dataclasses import dataclass, field

from . import sources


class FailureClass:
    OK = "ok"
    NOT_FOUND_SCOPED = "not_found_scoped"
    UNAVAILABLE = "unavailable"
    RATE_LIMITED = "rate_limited"
    MALFORMED = "malformed"
    CIRCUIT_OPEN = "circuit_open"
    RETIRED = "retired"


@dataclass
class SourceSpec:
    name: str
    fn_name: str
    timeout: float = 20.0
    retries: int = 1
    status: str = "active"
    breaker_failures: int = 3
    breaker_cooldown_s: float = 300.0

    def fn(self, *args):
        return getattr(sources, self.fn_name)(*args)


@dataclass
class CircuitBreaker:
    failures: int = 0
    opened_at: float | None = None

    def allow(self, spec: SourceSpec) -> bool:
        if self.opened_at is None:
            return True
        if time.time() - self.opened_at >= spec.breaker_cooldown_s:
            self.opened_at = None
            self.failures = 0
            return True
        return False

    def record(self, ok: bool, spec: SourceSpec):
        if ok:
            self.failures = 0
            self.opened_at = None
        else:
            self.failures += 1
            if self.failures >= spec.breaker_failures and self.opened_at is None:
                self.opened_at = time.time()


@dataclass
class Orchestrator:
    specs: dict = field(default_factory=dict)
    breakers: dict = field(default_factory=dict)

    @classmethod
    def default(cls) -> "Orchestrator":
        o = cls()
        o.register(SourceSpec("rdap", "rdap", timeout=15, retries=2))
        o.register(SourceSpec("crtsh", "crtsh", timeout=8, retries=1, breaker_cooldown_s=600))
        o.register(SourceSpec("site", "fetch_site", timeout=20, retries=0))
        o.register(SourceSpec("wayback", "wayback_latest", timeout=15, retries=1))
        o.register(SourceSpec("fdic", "fdic_bankfind", timeout=15, retries=2))
        o.register(SourceSpec("cfpb", "cfpb_complaints", timeout=10, retries=0, status="retired"))
        return o

    def register(self, spec: SourceSpec):
        self.specs[spec.name] = spec
        self.breakers[spec.name] = CircuitBreaker()

    def classify(self, res) -> str:
        if res is None:
            return FailureClass.CIRCUIT_OPEN
        if not res.available:
            if res.http_status in (403, 429):
                return FailureClass.RATE_LIMITED
            return FailureClass.UNAVAILABLE
        if res.negative_evidence and res.payload:
            return FailureClass.NOT_FOUND_SCOPED
        return FailureClass.OK

    def acquire(self, name: str, *args):
        spec = self.specs.get(name)
        if spec is None:
            raise KeyError(f"unknown source {name}")
        if spec.status == "retired":
            return None, FailureClass.RETIRED
        br = self.breakers[name]
        if not br.allow(spec):
            return None, FailureClass.CIRCUIT_OPEN
        res = spec.fn(*args)
        br.record(res is not None and res.available, spec)
        return res, self.classify(res)

    def set_site_fn(self, fn):
        self.specs["site"].fn = fn

    def acquire_all(self, domain: str, company_hint: str | None = None):
        out = {}
        out["rdap"] = self.acquire("rdap", domain)
        out["crtsh"] = self.acquire("crtsh", domain)
        site = self.acquire("site", domain)
        out["site"] = site
        site_claims = None
        if site[0] is not None and site[0].available and site[0].http_status == 200:
            from . import claims
            site_claims = claims.extract_claims(site[0].payload.get("content", ""), domain)
            site[0].payload["claims"] = site_claims
        out["wayback"] = self.acquire("wayback", domain)
        if site_claims and site_claims.get("claimed_issuer"):
            out["fdic"] = self.acquire("fdic", site_claims["claimed_issuer"])
        else:
            out["fdic"] = (None, FailureClass.RETIRED if False else "skipped_no_issuer_claim")
        out["cfpb"] = self.acquire("cfpb", company_hint or (site_claims or {}).get("claimed_operator") or domain, domain)
        if site_claims and site_claims.get("mentions_ucp"):
            ucp = self.acquire("site", domain + "/.well-known/ucp")
            if ucp[0] is not None and ucp[0].available and ucp[0].http_status == 200:
                from . import claims as _c
                ucp[0].payload = _c.extract_ucp_profile(ucp[0].payload.get("content", ""), domain)
            out["ucp"] = ucp
        return out, site_claims
