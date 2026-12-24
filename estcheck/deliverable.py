"""A deliverable that can actually be handed to a buyer.

The corpus is the asset; a deliverable is the part of it a customer can hold.
This module builds that artifact from the ledger without publishing source text:
a proposition record, its conditions, its geography, its temporal block, its
evidence references and its coverage limitations, plus a signed manifest so the
recipient can check the file was not edited after it was produced.

What it deliberately excludes: retained page excerpts, third-party prose beyond a
bounded evidence span, keys, tenant-private rows, and any conclusion the evidence
does not support. What it deliberately includes: the limitations that make the
record honest, including how much of the corpus is withdrawn from the current
view.
"""

import json
from pathlib import Path

from . import config, propositions, trust

DELIVERABLE_VERSION = 1

FIELDS = ("id", "domain", "subject", "predicate", "object", "conditions", "exceptions",
          "geography", "temporal", "source", "evidence_refs", "extraction_method",
          "evidentiary_status", "limitations", "relevance", "observation_id", "created_at")


def _row(proposition):
    out = {field: proposition.get(field) for field in FIELDS}
    refs = []
    for ref in proposition.get("evidence_refs") or []:
        refs.append({key: value for key, value in ref.items() if key in ("surface_type",
                                                                        "component",
                                                                        "span")})
    out["evidence_refs"] = refs
    return out


def build(ledger, *, domains=None, predicate=None, tenant_id="public") -> dict:
    """Assemble the deliverable for one entity, several, or a whole cohort."""
    domains = [config.normalize_domain(domain) for domain in domains] if domains else None
    rows = []
    for domain in (domains or [None]):
        rows.extend(ledger.propositions(domain, predicate=predicate, tenant_id=tenant_id,
                                        limit=100000))
    records = [_row(row) for row in sorted(rows, key=lambda item: (item["domain"],
                                                                  item["predicate"],
                                                                  item["created_at"]))]
    assets = ledger.assets_summary()
    covered = sorted({record["domain"] for record in records})
    requested = domains or covered
    payload = {
        "deliverable_version": DELIVERABLE_VERSION,
        "produced_at": config.utcnow(),
        "ledger_id": ledger.ledger_id(),
        "chain_head": ledger.chain_head(),
        "requested_domains": requested,
        "covered_domains": covered,
        "domains_without_evidence": [domain for domain in requested
                                     if domain not in covered],
        "predicate_filter": predicate,
        "record_count": len(records),
        "records": records,
        "coverage": {
            "observed_entities_in_source_corpus": assets["distinct_entities"],
            "observations_behind_this_deliverable": assets["observations_authenticated"],
            "historical_window_hours": assets["history_duration_hours"],
            "first_observation": assets["first_observation"],
            "last_observation": assets["last_observation"],
        },
        "provenance_summary": {
            "extraction_versions": sorted({str((record["extraction_method"] or {}).get("version"))
                                           for record in records}),
            "evidentiary_statuses": sorted({record["evidentiary_status"] for record in records}),
        },
        "limitations": [
            "every record is a first-party representation EstCheck observed; none is an "
            "independently verified fact",
            "a record states what was claimed at the time of observation, not that the claim was "
            "true, performed, or continuously applicable",
            "withdrawn interpretations are excluded from this file but retained in the ledger; "
            "the ledger reports how many",
            "absence of a record means EstCheck has no retained observation supporting it, which "
            "is not evidence that the condition does not exist",
            "retained evidence is a bounded excerpt of each source; a source whose commercial "
            "content fell outside the retained window may be under-represented",
            "the manifest proves the file was produced by this ledger and not edited afterwards; "
            "it does not establish the truth of any record",
        ],
    }
    payload_digest = trust.sha256_hex(json.dumps(payload, sort_keys=True,
                                                ensure_ascii=False))
    manifest = {
        "deliverable_version": DELIVERABLE_VERSION,
        "manifest_version": 1,
        "produced_at": payload["produced_at"],
        "record_count": len(records),
        "ledger_id": payload["ledger_id"],
        "chain_head": payload["chain_head"],
        "payload_digest": payload_digest,
        "artifact": trust.ARTIFACT_EVIDENCE_BUNDLE,
        "signature_version": trust.CURRENT_SIGNATURE_VERSION,
    }
    # Having a key id is not the same as being able to sign. A restore installs the
    # public keyring only, so `existing_key_id()` is truthy in an environment that
    # cannot produce a signature at all. Claiming `signed: true` there is worse than
    # claiming nothing: the buyer's verifier reports an invalid signature on an
    # untampered file and cannot tell the difference between that and tampering.
    signature_hex, key_id = "", ""
    # Both conditions are needed. A key id alone is satisfied by a restored public
    # keyring that cannot sign; capability alone is satisfied by an empty key
    # directory, where signing would create a key during a read.
    if ledger.keys.existing_key_id() and ledger.keys._signing_capable():
        signature_hex, key_id = trust.sign_artifact(
            ledger.keys, trust.ARTIFACT_EVIDENCE_BUNDLE, payload_digest)
    manifest["signed"] = bool(signature_hex)
    if not manifest["signed"]:
        manifest["signing_unavailable"] = (
            "this environment holds the public keyring but no signing key, so the "
            "manifest is marked unsigned rather than mis-signed; an unsigned report "
            "is not evidence that the corpus is unsigned")
    manifest["key_id"] = key_id
    manifest["signature"] = signature_hex
    payload["manifest"] = manifest
    payload["manifest_signature"] = signature_hex
    return payload


def write_jsonl(payload, path):
    """One record per line, then the manifest, so a buyer can stream or diff it."""
    lines = []
    for record in payload["records"]:
        lines.append(json.dumps({"kind": "proposition", **record}, sort_keys=True,
                                ensure_ascii=False))
    header = {key: value for key, value in payload.items() if key != "records"}
    lines.append(json.dumps({"kind": "manifest_block", **header}, sort_keys=True,
                            ensure_ascii=False))
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    return path


def _public_key(pem):
    from cryptography.hazmat.primitives.serialization import load_pem_public_key
    return load_pem_public_key(pem.encode("utf-8") if isinstance(pem, str) else pem)


CSV_COLUMNS = ("domain", "predicate", "value", "currency", "unit", "conditions",
               "exceptions", "geography", "effective_from", "effective_to", "observed_at",
               "evidentiary_status", "extraction_version", "observation_id")


def _csv_value(record):
    obj = record.get("object") or {}
    value = obj.get("amount")
    if value is None:
        value = obj.get("days")
    if value is None:
        value = obj.get("notice_days")
    if value is None:
        value = obj.get("uptime_percent")
    if value is None:
        value = obj.get("name") or obj.get("authority") or obj.get("jurisdiction") or \
            obj.get("identifier") or obj.get("counterparty") or obj.get("capability") or \
            obj.get("host") or obj.get("path") or obj.get("auto_renew")
    return value


def write_csv(payload, path):
    """A flat file a buyer can open without reading a schema document."""
    import csv as csv_mod

    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv_mod.writer(handle)
        writer.writerow(CSV_COLUMNS)
        for record in payload["records"]:
            obj = record.get("object") or {}
            temporal = record.get("temporal") or {}
            writer.writerow([
                record["domain"], record["predicate"], _csv_value(record),
                obj.get("currency"), obj.get("period") or obj.get("days") or obj.get("notice_days"),
                " | ".join(clause["text"] for clause in record["conditions"]),
                " | ".join(clause["text"] for clause in record["exceptions"]),
                " ".join(record["geography"]),
                temporal.get("applicable_from"), temporal.get("applicable_to"),
                (record.get("extraction_method") or {}).get("observed_at")
                or temporal.get("retrieval_time"),
                record["evidentiary_status"],
                (record.get("extraction_method") or {}).get("version"),
                record["observation_id"],
            ])
    return path


def write_digest(payload, path):
    """A human-readable digest: what is claimed, on what terms, since when."""
    lines = [f"# Commercial evidence digest — produced {payload['produced_at']}", ""]
    lines.append(f"Records: {payload['record_count']} over {len(payload['covered_domains'])} "
                 f"domains. Historical window: {payload['coverage']['historical_window_hours']} "
                 f"hours ({payload['coverage']['first_observation']} to "
                 f"{payload['coverage']['last_observation']}).")
    lines.append("")
    by_domain = {}
    for record in payload["records"]:
        by_domain.setdefault(record["domain"], []).append(record)
    for domain in sorted(by_domain):
        lines.append(f"## {domain}")
        for record in by_domain[domain]:
            obj = record.get("object") or {}
            value = _csv_value(record)
            unit = obj.get("period") or ""
            currency = obj.get("currency") or ""
            rendered = " ".join(str(part) for part in (currency, value, unit) if part != "")
            line = f"- **{record['predicate']}**: {rendered or record['predicate']}"
            if record["conditions"]:
                line += " — subject to " + "; ".join(
                    clause["text"] for clause in record["conditions"])
            if record["exceptions"]:
                line += " — except " + "; ".join(
                    clause["text"] for clause in record["exceptions"])
            if record["geography"]:
                line += f" — applies to {', '.join(record['geography'])}"
            lines.append(line)
        lines.append("")
    lines.append("## What this digest does not establish")
    for limitation in payload["limitations"]:
        lines.append(f"- {limitation}")
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def verify(path, public_key_pem):
    """Check a delivered file against its own manifest and the issuer's public key.

    A buyer can be handed either shape. The JSONL is the documented default and the
    single-document JSON is what `--format json` writes, and a verifier that only
    understood the first would report the second as "no manifest block" - telling a
    customer their untampered file is broken.
    """
    text = Path(path).read_text(encoding="utf-8")
    records, manifest = [], None
    stripped = text.strip()
    document = None
    try:
        document = json.loads(stripped)
    except ValueError:
        document = None
    if isinstance(document, dict):
        records = [dict(record, kind="proposition")
                   for record in document.get("records") or []]
        manifest = {key: value for key, value in document.items() if key != "records"}
        manifest["kind"] = "manifest_block"
    else:
        for line in stripped.splitlines():
            line = line.strip()
            if not line:
                continue
            item = json.loads(line)
            if item.get("kind") == "proposition":
                records.append(item)
            elif item.get("kind") == "manifest_block":
                manifest = item
    if manifest is None:
        return {"ok": False, "reason": "no manifest block in the file"}
    block = manifest["manifest"]
    payload_for_digest = {key: value for key, value in manifest.items()
                          if key not in ("kind", "manifest", "manifest_signature")}
    payload_for_digest["records"] = [
        {key: value for key, value in record.items() if key != "kind"} for record in records]
    digest_ok = block["payload_digest"] == trust.sha256_hex(
        json.dumps(payload_for_digest, sort_keys=True, ensure_ascii=False))
    signature_hex = manifest.get("manifest_signature") or ""
    signature_ok = bool(trust.verify_artifact(
        _public_key(public_key_pem), trust.ARTIFACT_EVIDENCE_BUNDLE,
        block["payload_digest"], signature_hex))
    if not signature_hex:
        reason = ("this file carries no signature at all, so it says nothing about who "
                  "produced it; an unsigned file is not a modified one")
    elif not signature_ok:
        reason = ("the signature does not verify under this key, which means either the "
                  "file was edited after signing or the wrong key was supplied")
    else:
        reason = None
    return {
        "ok": signature_ok and digest_ok,
        "record_count": len(records),
        "signature": {"ok": signature_ok, "present": bool(signature_hex),
                      "key_id": block.get("key_id")},
        "reason": reason,
        "digest_matches": digest_ok,
        "establishes": (
            "this file was produced by the holder of the signing key and has not been "
            "edited since" if signature_ok else
            "that the records are internally consistent with the manifest digest they "
            "carry; nothing about who produced the file"),
        "does_not_establish": "that any proposition is true, or that the observation was not "
                              "already altered before delivery",
    }


def summary(payload) -> dict:
    counts = {}
    for record in payload["records"]:
        counts[record["predicate"]] = counts.get(record["predicate"], 0) + 1
    return {"records": payload["record_count"],
            "domains": len(payload["covered_domains"]),
            "without_evidence": payload["domains_without_evidence"],
            "by_predicate": counts,
            "limitations": len(payload["limitations"])}
