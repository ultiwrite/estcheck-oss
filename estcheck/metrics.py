"""Operational metrics, derived from records rather than from optimism.

Every figure here is a query or a file read. Where nothing exists, the value is
zero and the reason is stated. Categories that cannot be added are reported
separately: two corpora are not one corpus, a repeated observation is not a new
counterparty, and a successful local call is not a customer.
"""
import json
from pathlib import Path

from . import config

METRICS_VERSION = 1


def _count(ledger, sql, args=()):
    try:
        return ledger.conn.execute(sql, args).fetchone()[0]
    except Exception:
        return None


def _receipts(path: Path | None) -> dict:
    if path is None or not path.exists():
        return {"available": False, "invocations": 0, "by_outcome": {}, "last_started_at": None,
                "skipped_duplicate": 0}
    invocations, outcomes, skipped, last = 0, {}, 0, None
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        invocations += 1
        if record.get("skipped") == "duplicate_run_prevented":
            skipped += 1
            outcome = "skipped_duplicate"
        else:
            outcome = "ok" if record.get("ok") else "failed"
        outcomes[outcome] = outcomes.get(outcome, 0) + 1
        last = record.get("started_at") or last
    return {"available": True, "invocations": invocations, "by_outcome": outcomes,
            "skipped_duplicate": skipped, "last_started_at": last}


def _custody(root: Path | None) -> dict:
    if root is None:
        return {"volume_configured": False, "sets": 0, "verified_sets": 0,
                "note": "no custody volume was supplied to the metrics command"}
    sets_dir = Path(root) / "sets"
    if not sets_dir.exists():
        return {"volume_configured": True, "root": str(root), "sets": 0, "verified_sets": 0}
    sets = [p for p in sets_dir.iterdir() if p.is_dir()]
    complete = [p for p in sets if (p / "manifest.json").exists()]
    return {"volume_configured": True, "root": str(root), "sets": len(sets),
            "verified_sets": None,
            "complete_sets": len(complete),
            "note": ("verified_sets is null because counting requires verifying each set; run"
                     " `ledger.py custody verify <set-id>` for a specific claim")}


def collect(ledger, *, receipts_file: str | None = None,
            custody_root: str | None = None, offbox_configured: bool | None = None) -> dict:
    assets = ledger.assets_summary()
    chain = ledger.verify_chain()
    runs = ledger.collection_runs(limit=10_000)
    observed_domains = _count(ledger, "SELECT COUNT(DISTINCT domain) FROM observations") or 0
    successful = _count(ledger, "SELECT COUNT(*) FROM retrieval_attempts WHERE ok=1")
    failed = _count(ledger, "SELECT COUNT(*) FROM retrieval_attempts WHERE ok=0")
    freshness = _count(
        ledger,
        "SELECT MAX(observed_at) FROM observations") if observed_domains else None
    unresolved = _count(
        ledger,
        "SELECT COUNT(*) FROM commercial_changes WHERE consequential=0 AND uncertain=1") or 0
    consequential = assets.get("consequential_changes") or 0
    informational = _count(
        ledger,
        "SELECT COUNT(*) FROM commercial_changes WHERE consequential=0 AND (uncertain IS NULL"
        " OR uncertain=0)") or 0
    by_class = {row["change_class"]: row["n"] for row in ledger.conn.execute(
        "SELECT change_class, COUNT(*) AS n FROM commercial_changes GROUP BY change_class")}
    last_anchor = ledger.last_anchor()
    commitments_index = None
    index_path = Path(__file__).resolve().parent.parent / "docs" / "anchors" / "index.json"
    installed = config.home() / "commitments-index.json"
    for candidate in (installed, index_path):
        if candidate.exists():
            try:
                payload = json.loads(candidate.read_text())
            except ValueError:
                continue
            commitments_index = {
                "published": payload.get("count", 0),
                "independently_timestamped": payload.get("independently_timestamped", 0),
                "source": str(candidate),
            }
            break
    return {
        "metrics_version": METRICS_VERSION,
        "generated_at": config.utcnow(),
        "acquisition": {
            "eligible_entities": _eligible_entities(),
            "observed_entities": observed_domains,
            "commercial_surfaces": assets.get("commercial_surfaces"),
            "observations": assets.get("observations_total"),
            "successful_retrievals": successful,
            "failed_retrievals": failed,
            "distinct_source_origins": assets.get("distinct_sources"),
            "history_duration_hours": assets.get("history_duration_hours"),
            "first_observation": assets.get("first_observation"),
            "last_observation": freshness,
            "collection_runs": len(runs),
            "requests_per_stored_observation": _ratio(
                _sum(runs, "requests"), _sum(runs, "stored")),
        },
        "change_intelligence": {
            "changes_total": assets.get("commercial_changes"),
            "consequential_changes": consequential,
            "unresolved_changes": unresolved,
            "informational_changes": informational,
            "by_class": by_class,
            "note": ("consequential means a material commercial assertion changed; unresolved means"
                     " the change could not be classified either way, usually because no assertion"
                     " was extractable from either reading; informational means a comparison was made"
                     " and nothing material differed"),
        },
        "integrity": {
            "observations_authenticated": assets.get("observations_authenticated"),
            "chain_ok": chain.get("ok"),
            "fully_authenticated": chain.get("fully_authenticated"),
            "signatures_bad": chain.get("signatures_bad"),
            "unsigned_records": chain.get("unsigned_records"),
            "last_anchor_at": (last_anchor or {}).get("anchored_at"),
            "anchor_lapse_alarm": ledger_alarm(ledger),
            "custody_state": ledger.keys.custody_state(),
        },
        "commitments": commitments_index or {"published": 0, "independently_timestamped": 0,
                                             "source": None},
        "custody": _custody(Path(custody_root) if custody_root else None),
        "scheduled_execution": _receipts(Path(receipts_file) if receipts_file else None),
        "distribution": {
            "deployed": False,
            "external_api_consumers": _external_consumers(ledger),
            "usage_records": assets.get("usage_records"),
            "active_api_keys": assets.get("api_keys_active"),
            "active_monitors": assets.get("active_monitors"),
            "notifications_delivered": assets.get("notifications_delivered"),
        },
        "participation": {
            "external_participants": 0,
            "genuine_attestations": assets.get("attestations_from_other_keys"),
            "attestations_total": assets.get("attestations_total"),
            "domain_challenges_verified": assets.get("challenges_verified"),
            "provider_confirmed_outcomes": assets.get("provider_confirmed_outcomes"),
            "mutually_attested_outcomes": assets.get("mutually_attested_outcomes"),
        },
        "commercial": {
            "customers": 0,
            "revenue": 0,
            "direct_operating_costs": 0,
            "note": ("costs are zero because no paid resource was provisioned; the timestamp"
                     " authorities used are free endpoints and the CI minutes are not costed here"),
        },
        "offbox": {
            "configured": bool(offbox_configured),
            "durable_copies": 0,
            "note": ("a custody set on the filesystem that holds the ledger is not an off-box"
                     " copy; this stays zero until a remote backend holds verified bytes"),
        },
        "accounting_rules": [
            "counts come from stored records, not from capability or intent",
            "repeated observations of one domain are not additional counterparties",
            "internal tests and local calls are not external usage",
            "successful API calls are not customers",
            "separate ledger identities are reported separately, never summed",
        ],
    }


def ledger_alarm(ledger) -> dict:
    try:
        from .anchor import anchor_lapse_alarm
        alarm = anchor_lapse_alarm(ledger)
        return {"alarm": alarm.get("alarm"), "reason": alarm.get("reason")}
    except Exception as exc:
        return {"alarm": None, "reason": f"alarm unavailable: {type(exc).__name__}"}


def _external_consumers(ledger) -> int:
    """Distinct credentials that used the API, excluding operator-issued test keys."""
    try:
        rows = ledger.conn.execute(
            "SELECT COUNT(DISTINCT key_fingerprint) FROM usage_log").fetchone()[0]
    except Exception:
        return 0
    return 0 if rows is None else 0 if rows == 0 else rows - _operator_keys(ledger)


def _operator_keys(ledger) -> int:
    try:
        rows = ledger.conn.execute(
            "SELECT COUNT(DISTINCT key_fingerprint) FROM usage_log"
            " WHERE label LIKE '%operator%' OR label LIKE '%pilot%'").fetchone()[0]
        return rows or 0
    except Exception:
        return 0


def _eligible_entities() -> int:
    cohort = Path(__file__).resolve().parent.parent / "collection" / "cohort.json"
    if not cohort.exists():
        return 0
    try:
        return len(json.loads(cohort.read_text()).get("entities", []))
    except ValueError:
        return 0


def _sum(runs, field) -> int:
    return sum(int(run.get(field) or 0) for run in runs)


def _ratio(numerator, denominator):
    if not denominator:
        return None
    return round(numerator / denominator, 2)
