"""The commercial product, described once for every surface.

A buyer-facing product has to be discoverable by three different consumers: a
person reading a page, an analyst opening files, and an agent deciding relevance
without a human. If the REST endpoint, the MCP tool and the catalog each described
the product separately, they would eventually disagree about price, scope or
verification. They therefore all call this module.

The descriptor is built from the pack actually on disk. If the pack is missing,
the pack is missing here too — nothing invents a product that does not exist.
"""
import json
import zipfile
from io import BytesIO
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACK_DIR = ROOT / "offers" / "samples" / "estcheck-pack"
CATALOG = ROOT / "offers" / "catalog.json"
PRODUCT_ID = "commercial-conditions-pack"

PRODUCT = {
    "id": PRODUCT_ID,
    "name": "Commercial conditions pack",
    "schema_version": 1,
    "buyer_question": (
        "Which prices, refund windows, renewal terms and licensing restrictions do these "
        "vendors publish — at what moment were they observed, and can I confirm the record "
        "was not altered after the fact without trusting the seller?"),
    "audience": ["procurement and FinOps analysts", "AI and API infrastructure buyers",
                 "commercial intelligence developers", "autonomous purchasing agents"],
    "contains": ["a signed manifest with a file digest per artifact",
                 "an independently timestamped commitment over the corpus head",
                 "propositions with conditions, exceptions, geography and observation time",
                 "an observation index with digests and body lengths",
                 "per-counterparty coverage including what was never observed",
                 "JSON Schemas for the dataset and the manifest",
                 "a standard-library verifier and printed verification instructions"],
    "does_not_contain": ["retained source documents",
                         "any statement that a claim was true or honoured",
                         "completeness of coverage beyond the listed counterparties",
                         "a claim that conditions were stable between observations"],
    "verification": {
        "command": "python3 verify.py",
        "requires": ["python3 standard library"],
        "optional_dependency": "openssl, to check the RFC 3161 token independently",
        "requires_account": False,
        "requires_repository_access": False,
        "requires_network": False,
    },
    "delivery": {
        "format": "zip of a directory; unpack and run verify.py",
        "included_sample": True,
        "sample_path": "offers/samples/estcheck-pack",
        "http_download": "/v1/pack/sample.zip",
        "http_descriptor": "/v1/pack",
    },
    "purchase": {
        "listed": False,
        "purchase_path": None,
        "reason": ("no storefront or payment credential is available in the producing "
                   "environment; the sample is downloadable and verifiable without one"),
    },
}


def _read_json(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def pack_manifest() -> dict | None:
    return _read_json(PACK_DIR / "manifest.json")


def pack_machine() -> dict | None:
    return _read_json(PACK_DIR / "machine.json")


def coverage() -> dict:
    """What the shipped pack actually covers, measured from the pack itself."""
    evidence = _read_json(PACK_DIR / "evidence.json") or {}
    corpus = evidence.get("corpus") or {}
    return {
        "propositions": len(evidence.get("propositions") or []),
        "counterparties": len({row.get("domain") for row in evidence.get("propositions") or []}),
        "observations": corpus.get("observations"),
        "depth_hours": corpus.get("depth_hours"),
        "first_observed_at": corpus.get("first_observed_at"),
        "last_observed_at": corpus.get("last_observed_at"),
        "ledger_id": corpus.get("ledger_id"),
        "head_hash": corpus.get("head_hash"),
        "chain_head": corpus.get("chain_head"),
        "material_changes_detected": (evidence.get("changes") or {}).get("material"),
    }


def catalogue_entry() -> dict | None:
    catalog = _read_json(CATALOG) or {}
    for offer in catalog.get("offers") or []:
        if offer.get("id") == PRODUCT_ID:
            return offer
    return None


def descriptor() -> dict:
    """One machine-readable answer to 'is this product relevant to my question?'"""
    manifest = pack_manifest()
    entry = catalogue_entry() or {}
    measured = coverage()
    available = manifest is not None and (PACK_DIR / "evidence.json").exists()
    return {
        **PRODUCT,
        "available": available,
        "pack": None if manifest is None else {
            "pack_id": manifest.get("pack_id"),
            "format_version": manifest.get("format_version"),
            "produced_at": manifest.get("produced_at"),
            "title": manifest.get("title"),
            "files": len(manifest.get("files") or []),
            "claims": manifest.get("claims"),
            "disclosure": manifest.get("disclosure"),
            "manifest_timestamp": (manifest.get("trust") or {}).get("manifest_timestamp"),
        },
        "measured_coverage": measured,
        "pricing_hypothesis": entry.get("pricing_hypothesis"),
        "pricing_is_a_hypothesis": True,
        "listing_status": (entry.get("readiness") or "unknown"),
        "realised": {"listings": 0, "buyers": 0, "revenue_usd": 0},
        "limitations": [
            "the observed window is hours long; this is a timestamped snapshot, not a trend",
            "every proposition is a first-party representation, not an independently verified fact",
            "an unobserved interval is not evidence that a condition stayed the same",
            "verification establishes who committed these bytes and when, not that the "
            "commercial statements are accurate",
        ],
    }


def sample_zip_bytes() -> bytes | None:
    """The sample pack as a zip, assembled from the files on disk."""
    if not PACK_DIR.is_dir():
        return None
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(PACK_DIR.rglob("*")):
            if path.is_file():
                archive.write(path, arcname=str(Path("estcheck-pack") / path.relative_to(PACK_DIR)))
    return buffer.getvalue()
