"""Re-extraction of propositions from already-retained observations.

Extraction improves. The historical observations do not, and they are not
rewritten. This pass reads the excerpt retained with an existing observation,
extracts propositions with the current extractor, and records them against the
same observation id with an explicit note that the extraction happened later.

Three limits are stated rather than smoothed over:

- the stored content is a bounded excerpt, so this can find only what the
  excerpt contains;
- the extraction version is recorded per proposition, so a later extractor does
  not silently replace an earlier interpretation;
- an observation that already has propositions is skipped, so a re-run does not
  duplicate the same claim.
"""

from . import propositions, structure


def _versions(ledger, domain=None):
    versions = {}
    for row in ledger.propositions(domain=domain, limit=100000, latest=False):
        method = row.get("extraction_method") or {}
        version = method.get("version") or 0
        versions[row["observation_id"]] = max(versions.get(row["observation_id"], 0), version)
    return versions


def pending_observations(ledger, *, domain=None, upgrade=False):
    """Observations whose interpretation is missing or older than the current one."""
    versions = _versions(ledger, domain=domain)
    pending = []
    for row in ledger.observations(domain=domain, limit=100000):
        current = versions.get(row["id"])
        if current is None:
            pending.append(row)
        elif upgrade and current < propositions.PROPOSITION_VERSION:
            pending.append(row)
    return pending


UPGRADE_LIMITATION = (
    "this is a later re-extraction of the same reading; an earlier interpretation of it is still "
    "stored with its own extraction version and is not deleted")


def rederive(ledger, *, domain=None, apply=False, limit=None) -> dict:
    """Render already-retained legacy bytes into a readable representation.

    This is recovery, not acquisition: no request is made, no observation is
    created, no timestamp moves. The representation records which retained format
    it came from and when it was produced, so a reader can tell that the corpus was
    improved today and observed earlier.
    """
    report = {"domain": domain, "applied": apply, "candidates": 0, "derived": 0,
              "already_had_representation": 0, "empty": 0, "unreadable": 0}
    for row in ledger.observations(domain=domain, limit=100000):
        if limit and report["candidates"] >= int(limit):
            break
        content = ledger.content_object(row["id"])
        if content is None or not content.get("body"):
            continue
        if content.get("body_format"):
            continue
        report["candidates"] += 1
        if ledger.body_representations(row["id"]):
            report["already_had_representation"] += 1
            continue
        rendered = structure.render(content["body"])
        if not rendered.strip():
            report["empty"] += 1
            continue
        if len(rendered) < 40:
            report["unreadable"] += 1
            continue
        if apply:
            stored = ledger.store_body_representation(
                row["id"], kind=structure.RENDER_VERSION, body=rendered,
                derived_from_format=content.get("body_format") or "legacy_raw_markup",
                derived_from_digest=content.get("raw_digest"),
                extractor_version=propositions.PROPOSITION_VERSION,
                note=("rendered from bytes retained with this observation; the retained body and "
                      "the acquisition time are unchanged"))
            if stored:
                report["derived"] += 1
        else:
            report["derived"] += 1
    return report


def run(ledger, *, domain=None, apply=False, limit=None, upgrade=False) -> dict:
    pending = pending_observations(ledger, domain=domain, upgrade=upgrade)
    if limit:
        pending = pending[:int(limit)]
    report = {"domain": domain, "candidates": len(pending), "applied": apply,
              "upgrade": upgrade, "observations": 0, "propositions": 0, "with_content": 0,
              "with_conditions": 0, "with_exceptions": 0, "with_geography": 0,
              "skipped_no_content": 0, "by_predicate": {}, "body_sources": {}}
    for row in pending:
        body, body_source = ledger.readable_body(row["id"])
        if not body:
            report["skipped_no_content"] += 1
            continue
        report["body_sources"][body_source] = report["body_sources"].get(body_source, 0) + 1
        report["with_content"] += 1
        surface_type = (row.get("payload") or {}).get("surface_type") or row["source"]
        limitations = [propositions.RETROSPECTIVE_LIMITATION]
        if body_source == "derived_representation":
            limitations.append(
                "read from a readable-structure rendering derived from the retained bytes after "
                "the observation; the original retained body is unchanged and the observation's "
                "acquisition time is not altered")
        elif body_source == "legacy_body":
            limitations.append(
                "read from a legacy raw-markup body retained before readable-structure retention; "
                "commercial content beyond that truncation was never kept")
        if upgrade:
            limitations.append(UPGRADE_LIMITATION)
        found = propositions.extract(
            body, domain=row["domain"], surface_type=surface_type,
            source=row["source"], retrieved_at=row["observed_at"],
            extra_limitations=limitations)
        report["observations"] += 1
        report["propositions"] += len(found)
        report["with_conditions"] += sum(1 for item in found if item["conditions"])
        report["with_exceptions"] += sum(1 for item in found if item["exceptions"])
        report["with_geography"] += sum(1 for item in found if item["geography"])
        for item in found:
            report["by_predicate"][item["predicate"]] = \
                report["by_predicate"].get(item["predicate"], 0) + 1
        if apply:
            if found:
                ledger.store_propositions(row["id"], row["domain"], found)
            if upgrade:
                report["superseded"] = report.get("superseded", 0) + \
                    ledger.supersede_propositions(
                        row["id"], below_version=propositions.PROPOSITION_VERSION,
                        reason="re-extraction at a newer version does not support the earlier "
                               "interpretation of this reading")
    return report
