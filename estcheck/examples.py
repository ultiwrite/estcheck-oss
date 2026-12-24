"""Fictional pages for the buyer-kit dry run.

These strings are supplied by EstCheck. They are not fetches of the domains,
and the domains are documentation names, not merchants.
"""

from . import config
from .ledger import utcnow

EXAMPLE_NOTE = (
    "Development example. The website text was supplied with this case. "
    "It is not a live fetch and it is not evidence about a real merchant."
)

# Explicit English operator sentences. The negative sentence is not an operator claim.
PAGES = {
    "match.example": "<p>This website is operated by Example Services LLC.</p>",
    "disc.example": "<p>Operated by Other Merchant LLC.</p>",
    "abstain.example": "<p>This website is not operated by Example Services LLC.</p>",
}


def record_example(ledger, domain: str) -> dict:
    """Store one supplied page and an assessment. Does not contact the network."""
    domain = config.normalize_domain(domain)
    page = PAGES.get(domain)
    if page is None:
        raise ValueError("no example page for this domain")
    now = utcnow()
    stored = ledger.append_observation(
        domain,
        "site",
        {
            "url": f"https://{domain}",
            "content": page,
            "fetched_at": now,
            "failure_class": "ok",
            "upstream": "estcheck.examples",
        },
        "web",
        fetch_method="example",
        http_status=200,
    )
    assessment = ledger.store_assessment(
        domain, "EXAMPLE", {"example": True, "domain": domain}, [stored["record_hash"]]
    )
    return {"assessment": assessment}
