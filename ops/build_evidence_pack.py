#!/usr/bin/env python3
"""Build a standalone, buyer-ready evidence pack from the canonical corpus.

The output must survive leaving this repository: a buyer unzips it, reads three
files, runs one command, and gets a verdict. That constraint drives every choice
here.

- It reads the canonical ledger. It never writes to it, never signs new records
  and never creates a second history.
- It ships no retained document bodies. Propositions carry a bounded evidence
  fragment; the disclosure policy and that bound are written into the manifest
  and checked by the verifier.
- It carries the corpus's own signed commitment plus an independent RFC 3161
  timestamp over the pack manifest, so "this existed at this time and was not
  edited afterwards" is checkable without the operator, a credential or a clone.
- It states the coverage window and its gaps rather than implying continuous
  observation.
"""
import argparse
import csv
import hashlib
import json
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from estcheck import config, consequence, deliverable, observation, profiles  # noqa: E402
from estcheck.ledger import Ledger  # noqa: E402

PACK_VERSION = 1
PRODUCT_ID = "commercial-conditions-pack"
DEFAULT_FRAGMENT_LIMIT = 240
VERIFIER_SOURCE = ROOT / "packaging" / "verify_standalone.py"
DEFAULT_PROFILES = ("digital_service_procurement", "payment_acceptance")

# A length cap bounds how much text a pack reproduces. It does not decide whether
# the text may leave the operator at all. The ledger already records that per
# observation, so the pack asks it instead of assuming every observation is
# publishable: a `link_only` or `digest_only` licence permits a citation, not an
# excerpt, and a non-public access class permits neither.
DISTRIBUTABLE_LICENSES = (observation.LICENSE_PUBLIC_OBSERVATION,
                          observation.LICENSE_PERMITTED_EXCERPT)
DISTRIBUTION_EXCERPT = "public_excerpt"
DISTRIBUTION_DIGEST = "digest_only"
DISTRIBUTION_WITHHELD = "withheld"


def distribution_class(access_class, license_class) -> str:
    """How much of an observation this pack may reproduce.

    No content object means no recorded licence, which is not the same as a
    public one; an observation nobody classified is treated as digest-only.
    """
    if (access_class or "") != observation.ACCESS_PUBLIC:
        return DISTRIBUTION_WITHHELD
    if (license_class or "") in DISTRIBUTABLE_LICENSES:
        return DISTRIBUTION_EXCERPT
    return DISTRIBUTION_DIGEST


def now_iso() -> str:
    return config.utcnow()


def write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=1, sort_keys=True) + "\n")


def clip(text, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def history_document(ledger, observations: list[dict], scope: dict | None, limit: int = 5000) -> dict:
    """What changed between observations, dated to the interval and not the day.

    A change is visible only because two observations of the same surface disagree.
    It happened somewhere between them, so the honest fields are the interval
    bounds; `effective_date` stays null unless a source states one, because a
    detection time is not an effective date.
    """
    query = scope_query(scope)
    seen = {row["observation_id"]: row for row in observations}
    rows = ledger.changes(limit=limit)
    if query.get("domain"):
        rows = [row for row in rows if row.get("domain") == query["domain"]]
    changes = []
    for row in rows:
        before = seen.get(row.get("from_observation")) or {}
        after = seen.get(row.get("to_observation")) or {}
        start = before.get("observed_at")
        end = after.get("observed_at")
        try:
            interval = round((_epoch(end) - _epoch(start)) / 3600, 3)
        except (TypeError, ValueError):
            interval = None
        detail = row.get("detail") or {}
        deltas = detail.get("deltas") or []
        proposition_deltas = detail.get("proposition_deltas") or []
        if deltas or proposition_deltas:
            evidence_class = "assertion_change"
        elif row.get("uncertain"):
            evidence_class = "unstable_acquisition"
        else:
            evidence_class = "presentation_change"
        changes.append({
            "evidence_class": evidence_class,
            "change_id": row.get("id"),
            "domain": row.get("domain"),
            "surface": row.get("surface_type"),
            "change_class": row.get("change_class"),
            "consequential": bool(row.get("consequential")),
            "uncertain": bool(row.get("uncertain")),
            "event": detail.get("event"),
            "note": detail.get("note"),
            "observed_before": start,
            "observed_after": end,
            "interval_hours": interval,
            "from_observation": row.get("from_observation"),
            "to_observation": row.get("to_observation"),
            "deltas": deltas,
            "proposition_deltas": proposition_deltas,
            "effective_date": None,
            "effective_date_established": False,
            "detected_at": row.get("detected_at"),
        })
    changes.sort(key=lambda item: (item.get("observed_after") or "", item.get("domain") or ""))
    verdicts = {item["change_id"]: item for item in consequence.annotate(
        [row for row in rows if (row.get("detail") or {}).get("deltas")
         or (row.get("detail") or {}).get("proposition_deltas")])}
    for item in changes:
        verdict = verdicts.get(item["change_id"])
        item["consequences"] = verdict["consequences"] if verdict else [consequence.CONSEQUENCE_UNCERTAIN]
        item["verdict"] = verdict["verdict"] if verdict else item["evidence_class"]
        item["verdict_note"] = verdict["note"] if verdict else None
    consequential = [item for item in changes if item["consequential"]]
    uncertain = [item for item in changes if item["uncertain"]]
    surfaces = sorted({item["surface"] for item in changes if item.get("surface")})
    by_class: dict[str, int] = {}
    for item in changes:
        by_class[item["evidence_class"]] = by_class.get(item["evidence_class"], 0) + 1
    # A surface that keeps producing uncertain changes with no assertion delta is
    # more likely to be a rendering or acquisition artifact than a merchant
    # rewriting its terms. Saying so is cheaper than letting a buyer guess.
    unstable: dict[str, int] = {}
    for item in changes:
        if item["evidence_class"] == "unstable_acquisition":
            unstable[item["domain"]] = unstable.get(item["domain"], 0) + 1
    repeat_offenders = sorted(domain for domain, count in unstable.items() if count >= 2)
    first = changes[0] if changes else None
    return {
        "format": "estcheck-history", "format_version": 1,
        "scope": query or None,
        "counts": {"observations_compared": len(observations), "surfaces_compared": len(surfaces),
                   "changes": len(changes), "consequential": len(consequential),
                   "uncertain": len(uncertain),
                   "commercial_assertion_changes": by_class.get("assertion_change", 0),
                   "by_evidence_class": dict(sorted(by_class.items())),
                   "surfaces_with_repeated_instability": repeat_offenders,
                   "by_consequence": _tally(changes, "consequences"),
                   "by_verdict": _tally(changes, "verdict")},
        "surfaces_compared": surfaces,
        "first_detected_change": ({"change_id": first["change_id"], "domain": first["domain"],
                                   "surface": first["surface"],
                                   "observed_after": first["observed_after"]}
                                  if first else None),
        "changes": changes,
        "time_semantics": {
            "observed_before": "the last observation before the change that this pack holds",
            "observed_after": "the first observation after it; the change happened between them",
            "effective_date": ("null unless the source itself states one; a detection time is "
                               "not an effective date and this pack does not invent one"),
            "detected_at": "when EstCheck recorded the comparison, which is not when anything happened",
            "untouched_interval": ("time between two observations of a surface is not a period of "
                                   "stability; nothing was watched during it"),
        },
        "does_not_establish": [
            "that every row is a commercial change: rows classified unstable_acquisition "
            "carry no assertion delta and repeat without consequence, which is what a "
            "changing render looks like rather than a changing policy",
            "that a change is still in force, or that anything changed during an unobserved interval",
            "that a change was effective on the observation date rather than before it",
            "that the surfaces listed are every surface the counterparty operates",
        ],
    }


def _tally(changes: list, field: str) -> dict:
    counts: dict = {}
    for change in changes or []:
        value = change.get(field)
        for name in (value if isinstance(value, list) else [value]):
            if name:
                counts[name] = counts.get(name, 0) + 1
    return dict(sorted(counts.items()))


def _epoch(moment) -> float:
    return time.mktime(time.strptime(config.validate_timestamp(moment, "moment"),
                                     config.TIMESTAMP_FORMAT))


def write_history(out: Path, document: dict) -> None:
    write_json(out / "history.json", document)
    lines = ["# Commercial history", "",
             f"{document['counts']['changes']} change(s) between "
             f"{document['counts']['observations_compared']} observation(s) across "
             f"{document['counts']['surfaces_compared']} surface(s).", ""]
    if not document["changes"]:
        lines += ["No change has been detected yet. This is not evidence that conditions were "
                  "stable: it means no two observations of the same surface disagree.", ""]
    else:
        lines += ["| counterparty | surface | consequence | verdict | observed before | "
                  "observed after | interval (h) |", "|---|---|---|---|---|---|---|"]
        for item in document["changes"][:200]:
            lines.append(f"| {item['domain']} | {item['surface']} | "
                         f"{', '.join(item.get('consequences') or [])} | "
                         f"{item.get('verdict')} | "
                         f"{item['observed_before']} | {item['observed_after']} | "
                         f"{item['interval_hours']} |")
        verdicts = (document["counts"].get("by_verdict") or {})
        if verdicts:
            lines += ["", "**Reading the verdict column.** " + "; ".join(
                f"{count} {name.replace('_', ' ')}" for name, count in verdicts.items()) + ".",
                      "", "- `settled change`: an assertion moved and has not been seen to move back.",
                      "- `oscillating assertion`: the surface was seen returning to a state it had "
                      "already left, so it is reported as instability rather than as commerce.",
                      "- `unconfirmed change`: content differs but nothing is marked material in "
                      "either direction, so no commercial consequence is claimed.",
                      "- `unstable acquisition` / `presentation change`: no assertion moved at all."]
        lines += ["", "A change is dated to the interval between the two observations that "
                  "disagree. No effective date is claimed for any row: the source said nothing "
                  "about when the new wording took effect, and neither does this table.", ""]
    lines += ["## What this history does not establish", ""]
    lines += [f"- {item}" for item in document["does_not_establish"]]
    (out / "history.md").write_text("\n".join(lines) + "\n")

def corpus_facts(ledger) -> dict:
    row = ledger.conn.execute(
        "SELECT COUNT(*) AS n, MIN(observed_at) AS first, MAX(observed_at) AS last,"
        " COUNT(DISTINCT domain) AS entities FROM observations").fetchone()
    surfaces = {r["source"] for r in ledger.conn.execute(
        "SELECT DISTINCT source FROM observations")}
    head = ledger.last_record()
    return {"ledger_id": ledger.ledger_id(),
            "head_hash": head["record_hash"] if head else "0" * 64,
            "chain_head": ledger.chain_head(),
            "observations": row["n"], "entities": row["entities"],
            "first_observed_at": row["first"], "last_observed_at": row["last"],
            "surfaces": sorted(surfaces)}


def depth_hours(facts: dict) -> float:
    try:
        start = config.validate_timestamp(facts["first_observed_at"], "first")
        end = config.validate_timestamp(facts["last_observed_at"], "last")
    except (ValueError, TypeError):
        return 0.0
    import time as _time
    return round((_time.mktime(_time.strptime(end, config.TIMESTAMP_FORMAT))
                  - _time.mktime(_time.strptime(start, config.TIMESTAMP_FORMAT))) / 3600, 3)


def proposition_rows(ledger, limit: int, distributable=None) -> list[dict]:
    """Proposition rows, with excerpts blanked where the licence forbids them.

    `distributable` is the set of observation ids whose text the pack may quote.
    Omitting it means nothing may be quoted, so a caller that forgets to pass it
    withholds text rather than publishing it.
    """
    payload = deliverable.build(ledger)
    allowed = set(distributable or ())
    rows = []
    for record in payload.get("records") or []:
        quotable = record.get("observation_id") in allowed
        rows.append({
            "id": record.get("id"),
            "domain": record.get("domain"),
            "subject": clip(record.get("subject"), 160),
            "predicate": record.get("predicate"),
            "object": record.get("object"),
            "conditions": record.get("conditions") or [],
            "exceptions": record.get("exceptions") or [],
            "geography": record.get("geography") or [],
            "temporal": record.get("temporal") or {},
            "source": record.get("source"),
            "evidentiary_status": record.get("evidentiary_status"),
            "limitations": record.get("limitations") or [],
            "relevance": record.get("relevance") or [],
            "observation_id": record.get("observation_id"),
            "recorded_at": record.get("created_at"),
            "evidence_refs": [{"surface_type": (ref or {}).get("surface_type"),
                               "span": clip((ref or {}).get("span"), limit) if quotable else ""}
                              for ref in (record.get("evidence_refs") or [])],
            "excerpt_withheld": not quotable,
        })
    return rows


def observation_rows(ledger) -> list[dict]:
    """Observational facts only: identifiers, times, digests and lengths.

    `body_chars` is a count, never content. It exists so the pack can state how
    much of the retained document its own quoted fragments reconstruct, and a
    verifier can check that statement instead of trusting it.
    """
    rows = []
    for row in ledger.conn.execute(
            "SELECT observations.id AS id, observations.domain AS domain,"
            " observations.source AS source, observations.observed_at AS observed_at,"
            " observations.fetch_method AS fetch_method,"
            " observations.http_status AS http_status,"
            " observations.provenance_class AS provenance_class,"
            " observations.evidence_quality AS evidence_quality,"
            " observations.payload AS payload,"
            " c.access_class AS access_class, c.license_class AS license_class,"
            " c.retention_class AS retention_class, LENGTH(c.body) AS body_chars"
            " FROM observations LEFT JOIN content_objects c"
            "   ON c.observation_id = observations.id"
            " ORDER BY observations.observed_at ASC, observations.rowid ASC"):
        payload = json.loads(row["payload"] or "{}")
        rows.append({"observation_id": row["id"], "domain": row["domain"],
                     "surface": row["source"], "observed_at": row["observed_at"],
                     "fetch_method": row["fetch_method"], "http_status": row["http_status"],
                     "provenance_class": row["provenance_class"],
                     "evidence_quality": row["evidence_quality"],
                     "access_class": row["access_class"],
                     "license_class": row["license_class"],
                     "retention_class": row["retention_class"],
                     "distribution": distribution_class(row["access_class"],
                                                        row["license_class"]),
                     "content_digest": payload.get("content_digest"),
                     "body_chars": int(row["body_chars"] or 0),
                     "fragment_chars": 0,
                     "retained": bool(payload.get("excerpt_withheld")
                                      or payload.get("excerpt"))})
    return rows


def scope_query(scope: dict | None) -> dict:
    return {key: value for key, value in (scope or {}).items() if value not in (None, "")}


def apply_scope(propositions: list[dict], observations: list[dict],
                scope: dict | None) -> tuple[list, list, dict | None]:
    """Reduce a cohort pack to the records one declared question needs.

    The hard part is not filtering; it is saying honestly what the filter proves.
    Every candidate in scope is counted, and the ones left out are listed by
    identifier with the reason, so an omission is a declared exclusion rather than
    a silence. Authenticity of the included rows is a different claim from
    completeness of the selection, and both are weaker than completeness of the
    corpus, which no pack can prove about itself.
    """
    query = scope_query(scope)
    if not query:
        return propositions, observations, None
    domain = query.get("domain")
    predicate = query.get("predicate")
    since = query.get("since")
    until = query.get("until")

    observed_at = {row["observation_id"]: row.get("observed_at") or "" for row in observations}

    def matches(prop):
        if domain and prop.get("domain") != domain:
            return False
        if predicate and prop.get("predicate") != predicate:
            return False
        if not (since or until):
            return True
        # A proposition inherits its time from the observation that produced it.
        # Reading the extraction's own temporal field would date the price to when
        # it was extracted, which is not when anybody saw it.
        moment = observed_at.get(prop.get("observation_id"), "")
        if since and moment < since:
            return False
        if until and moment > until:
            return False
        return True

    def observation_in_scope(row):
        if domain and row.get("domain") != domain:
            return False
        moment = row.get("observed_at") or ""
        if since and moment < since:
            return False
        if until and moment > until:
            return False
        return True

    candidates = [prop for prop in propositions if matches(prop)]
    included = [prop for prop in candidates if not prop.get("excerpt_withheld")]
    omitted = [{"kind": "proposition", "proposition_id": prop.get("id"),
                "observation_id": prop.get("observation_id"),
                "reason": "not_distributable"}
               for prop in candidates if prop.get("excerpt_withheld")]

    in_scope_observations = [row for row in observations if observation_in_scope(row)]
    restricted_observations = [row for row in in_scope_observations
                               if row["distribution"] != DISTRIBUTION_EXCERPT]
    quoted = {prop.get("observation_id") for prop in included}
    included_observations = [row for row in in_scope_observations
                             if row["observation_id"] in quoted
                             or row["distribution"] == DISTRIBUTION_EXCERPT]
    for row in restricted_observations:
        omitted.append({"kind": "observation", "observation_id": row["observation_id"],
                        "domain": row["domain"], "surface": row["surface"],
                        "observed_at": row["observed_at"],
                        "access_class": row["access_class"],
                        "license_class": row["license_class"],
                        "reason": "not_distributable"})
    kept_observations = {prop.get("observation_id") for prop in included}
    observations = [row for row in observations if row["observation_id"] in kept_observations]
    selection_digest = sha256_hex("\n".join(sorted(
        f"{prop.get('id')}:{prop.get('observation_id')}:"
        f"{'omitted' if prop.get('excerpt_withheld') else 'included'}"
        for prop in candidates)))
    block = {
        "query": query,
        "selection_rule": (
            "every proposition in the ledger matching the query is a candidate; a candidate "
            "is included when its observation's recorded access and licence classes permit "
            "redistribution, and otherwise appears in omitted.json by identifier only"),
        "corpus_head": None,
        "candidates": len(candidates),
        "included": len(included),
        "propositions_omitted": sum(1 for row in omitted if row["kind"] == "proposition"),
        "omitted": len(omitted),
        "observations_in_scope": len(in_scope_observations),
        "observations_included": len(included_observations),
        "observations_restricted": len(restricted_observations),
        "selection_digest": selection_digest,
        "digest_covers": ("every candidate proposition id, its observation id, and whether it "
                          "was included or omitted, so the selection outcome is pinned and not "
                          "only the list of things that were looked at"),
        "establishes": [
            "this pack was selected from exactly the candidates its digest covers",
            "no candidate was dropped without a stated reason",
            "the selected records are authentic under the corpus commitment "
            "carried alongside this pack",
        ],
        "does_not_establish": [
            "that the scope contains no contradicting evidence outside this corpus",
            "that the corpus itself is complete or continuously observed",
            "that an omitted record would have borne on the question in either direction",
            "that an observation held but not redistributable says nothing about the "
            "question; it is listed so its absence from the pack is visible rather than "
            "mistaken for an absence of evidence",
        ],
    }
    return included, observations, {"block": block, "omitted": omitted}


def measure_disclosure(propositions: list[dict], observations: list[dict]) -> dict:
    """How much of each retained document the pack's own fragments reproduce."""
    by_observation = {row["observation_id"]: row for row in observations}
    for prop in propositions:
        target = by_observation.get(prop.get("observation_id"))
        if target is None:
            continue
        target["fragment_chars"] += sum(len(ref.get("span") or "")
                                        for ref in prop.get("evidence_refs") or [])
    ratios = [(row["fragment_chars"] / row["body_chars"], row["observation_id"])
              for row in observations if row["body_chars"]]
    worst = max(ratios, default=(0.0, None))
    by_class: dict[str, int] = {}
    for row in observations:
        by_class[row["distribution"]] = by_class.get(row["distribution"], 0) + 1
    return {"max_reconstruction_ratio": round(worst[0], 3),
            "worst_observation_id": worst[1],
            "observations_measured": len(ratios),
            "observations_by_distribution": dict(sorted(by_class.items())),
            "excerpts_withheld": by_class.get(DISTRIBUTION_WITHHELD, 0),
            "digest_only": by_class.get(DISTRIBUTION_DIGEST, 0),
            "policy": ("fragments quote the sentence each proposition came from; a very "
                       "short document can be largely reproduced by its own claims, so the "
                       "ratio is measured and published rather than asserted; text is quoted "
                       "only where the recorded licence and access class permit it")}


def coverage_rows(propositions: list[dict], observations: list[dict]) -> list[dict]:
    by_domain: dict[str, dict] = {}
    for obs in observations:
        entry = by_domain.setdefault(obs["domain"], {
            "domain": obs["domain"], "observations": 0, "surfaces": set(),
            "first_observed_at": obs["observed_at"], "last_observed_at": obs["observed_at"],
            "propositions": 0, "price_propositions": 0})
        entry["observations"] += 1
        entry["surfaces"].add(obs["surface"])
        entry["first_observed_at"] = min(entry["first_observed_at"], obs["observed_at"])
        entry["last_observed_at"] = max(entry["last_observed_at"], obs["observed_at"])
    for prop in propositions:
        entry = by_domain.get(prop["domain"])
        if entry is None:
            continue
        entry["propositions"] += 1
        if prop["predicate"] == "price":
            entry["price_propositions"] += 1
    return [{"domain": e["domain"], "observations": e["observations"],
             "surfaces_observed": ",".join(sorted(e["surfaces"])),
             "first_observed_at": e["first_observed_at"],
             "last_observed_at": e["last_observed_at"],
             "propositions": e["propositions"],
             "price_propositions": e["price_propositions"]}
            for e in sorted(by_domain.values(), key=lambda r: r["domain"])]


def assessment_rows(ledger, profile_names) -> list[dict]:
    rows = []
    domains = [r["domain"] for r in ledger.conn.execute(
        "SELECT DISTINCT domain FROM observations ORDER BY domain")]
    for domain in domains:
        for name in profile_names:
            try:
                result = profiles.assess(ledger, domain, name)
            except (ValueError, KeyError) as exc:
                rows.append({"domain": domain, "profile": name, "decision": "error",
                             "status": "error", "detail": str(exc)})
                continue
            requirements = result.get("requirements") or []
            rows.append({
                "domain": domain, "profile": name,
                "title": result.get("title"),
                "decision": result.get("decision"),
                "status": result.get("status"),
                "requirements_met": sum(1 for r in requirements if r.get("met")),
                "requirements_total": len(requirements),
                "unmet": [r.get("requirement") for r in requirements if not r.get("met")],
                "action_authorised": False,
            })
    return rows


def changes_summary(ledger) -> dict:
    rows = ledger.changes(limit=5000)
    material = [r for r in rows if r.get("consequential")]
    return {"events_total": len(rows), "material": len(material),
            "note": ("no committed history" if not rows else
                     "only changes between two recorded observations are reported; "
                     "an unobserved interval is not a period of stability")}


def limitations(facts: dict, depth: float, withheld: int = 0) -> list[str]:
    lines = [
        "this pack describes what the counterparties themselves published at the "
        "moments EstCheck observed it; it is not an independent verification of any claim",
        f"observed history covers {depth} hours between {facts['first_observed_at']} and "
        f"{facts['last_observed_at']}; it is a short record, not longitudinal intelligence",
        "conditions are periodic observations: an unobserved interval is not evidence that a "
        "condition stayed the same, and absence of an observation is not evidence that a "
        "condition does not exist",
        "no retained document body is included; each proposition carries a bounded evidence "
        "fragment and an observation id that resolves in the operator's ledger",
        "coverage is limited to the domains listed; nothing here establishes completeness",
        "verification establishes who committed these bytes and when, not that the "
        "underlying commercial statements are accurate",
    ]
    if withheld:
        lines.append(
            f"{withheld} observation(s) are listed by identifier, digest and count only: their "
            "recorded access or licence class does not permit redistribution of their text, so "
            "their propositions carry no quoted fragment here")
    return lines


def build(ledger, out: Path, *, fragment_limit: int, profile_names, tsa_url: str | None,
          title: str, commitment_dir: Path | None = None, scope: dict | None = None) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    facts = corpus_facts(ledger)
    depth = depth_hours(facts)
    observations = observation_rows(ledger)
    timeline = list(observations)
    distributable = [row["observation_id"] for row in observations
                     if row["distribution"] == DISTRIBUTION_EXCERPT]
    withheld_excerpts = sum(1 for row in observations
                            if row["distribution"] != DISTRIBUTION_EXCERPT)
    propositions = proposition_rows(ledger, fragment_limit, distributable)
    scope_result = None
    if scope_query(scope):
        propositions, observations, scope_result = apply_scope(propositions, observations, scope)
    coverage = coverage_rows(propositions, observations)
    scoped_domains = {row["domain"] for row in coverage}
    assessments = [row for row in assessment_rows(ledger, profile_names)
                   if not scope_query(scope) or row["domain"] in scoped_domains]
    pack_id = "estcheck-" + facts["head_hash"][:12] + "-" + now_iso().replace(":", "").replace("-", "")

    evidence = {
        "pack_format_version": PACK_VERSION,
        "pack_id": pack_id,
        "product": PRODUCT_ID,
        "produced_at": now_iso(),
        "corpus": {**facts, "depth_hours": depth},
        "disclosure": {
            "retained_bodies_included": False,
            "proposition_fragments_included": True,
            "max_fragment_chars": fragment_limit,
            "honours_recorded_licence": True,
            "note": ("fragments are the sentence a proposition was extracted from, bounded, "
                     "and quoted only where the observation's recorded access and licence "
                     "classes permit redistribution; the full retained document stays with "
                     "the operator"),
        },
        "propositions": propositions,
        "observations": observations,
        "coverage": coverage,
        "assessments": assessments,
        "changes": changes_summary(ledger),
        "limitations": limitations(facts, depth, withheld_excerpts),
        "scope": None,
    }
    if scope_result:
        scope_result["block"]["corpus_head"] = {
            "ledger_id": facts["ledger_id"], "chain_head": facts["chain_head"],
            "head_hash": facts["head_hash"]}
        scope_result["block"]["corpus_observations"] = facts["observations"]
        scope_result["block"]["corpus_entities"] = facts["entities"]
        evidence["scope"] = scope_result["block"]
        write_json(out / "omitted.json", {
            "format": "estcheck-omitted-candidates", "format_version": 1,
            "scope": scope_result["block"]["query"],
            "selection_digest": scope_result["block"]["selection_digest"],
            "count": len(scope_result["omitted"]),
            "reason": scope_result["block"]["selection_rule"],
            "omitted": scope_result["omitted"],
        })
        evidence["limitations"].append(
            f"this pack answers one declared question and carries {len(propositions)} of "
            f"{scope_result['block']['candidates']} candidate proposition(s); the rest are "
            "listed in omitted.json by identifier with the reason they were left out")
    history = history_document(ledger, timeline, scope)
    write_history(out, history)
    evidence["history"] = {
        "document": "history.json",
        "counts": history["counts"],
        "first_detected_change": history["first_detected_change"],
        "time_semantics": history["time_semantics"],
        "does_not_establish": history["does_not_establish"],
    }
    disclosure_measure = measure_disclosure(propositions, observations)
    evidence["disclosure"]["measurement"] = disclosure_measure
    evidence["observations"] = observations
    write_json(out / "evidence.json", evidence)

    with open(out / "evidence.csv", "w", newline="") as handle:
        writer = csv.writer(handle, quoting=csv.QUOTE_MINIMAL)
        writer.writerow(["domain", "predicate", "amount", "currency", "period",
                         "conditions", "geography", "observed_from", "observed_to",
                         "evidentiary_status", "observation_id"])
        for row in propositions:
            obj = row["object"] if isinstance(row["object"], dict) else {}
            temporal = row.get("temporal") or {}
            writer.writerow([
                row["domain"], row["predicate"], obj.get("amount", ""),
                obj.get("currency", ""), obj.get("period", ""),
                " | ".join(str(c) for c in (row.get("conditions") or []))[:300],
                " | ".join(str(g) for g in (row.get("geography") or []))[:120],
                temporal.get("effective_from") or temporal.get("observed_at") or "",
                temporal.get("effective_to") or "",
                row["evidentiary_status"], row["observation_id"]])
    with open(out / "coverage.csv", "w", newline="") as handle:
        writer = csv.writer(handle, quoting=csv.QUOTE_MINIMAL)
        writer.writerow(["domain", "observations", "surfaces_observed", "first_observed_at",
                         "last_observed_at", "propositions", "price_propositions"])
        for row in coverage:
            writer.writerow([row["domain"], row["observations"], row["surfaces_observed"],
                             row["first_observed_at"], row["last_observed_at"],
                             row["propositions"], row["price_propositions"]])

    trust = out / "trust"
    trust.mkdir(parents=True, exist_ok=True)
    machine = {
        "machine_format_version": PACK_VERSION,
        "product": PRODUCT_ID,
        "pack_id": pack_id,
        "capability": ("structured, independently committed observations of vendor pricing "
                       "and commercial conditions, with per-record observation ids and a "
                       "verifiable corpus commitment"),
        "answers": [
            "what a counterparty published about prices, refunds, renewals and licensing at "
            "the recorded observation times",
            "which conditions, exceptions and geographies accompany a published claim",
            "whether a stated corpus state existed at a provable time",
        ],
        "does_not_answer": [
            "whether a claim was true or honoured",
            "what happened during unobserved intervals",
            "coverage outside the listed domains",
        ],
        "freshness": {
            "first_observed_at": facts["first_observed_at"],
            "last_observed_at": facts["last_observed_at"],
            "depth_hours": depth,
            "acquisition_is_periodic": True,
            "stability_between_observations_is_not_claimed": True,
        },
        "identifiers": {"ledger_id": facts["ledger_id"], "chain_head": facts["chain_head"],
                        "head_hash": facts["head_hash"], "pack_id": pack_id},
        "datasets": [
            {"path": "evidence.json", "media_type": "application/json",
             "schema": "schema/evidence.schema.json"},
            {"path": "evidence.csv", "media_type": "text/csv"},
            {"path": "coverage.csv", "media_type": "text/csv"},
            {"path": "machine.json", "media_type": "application/json"},
        ],
        "verification": {
            "command": "python3 verify.py --json",
            "dependencies": ["python3 (standard library for Ed25519 and digests)",
                             "openssl for the RFC 3161 token (optional, disclosed)"],
            "requires_repository_access": False,
            "requires_operator_access": False,
            "requires_network": False,
            "trust_anchor": "trust/TRUST-ANCHOR.md",
        },
        "commercial": {
            "listing_status": "not listed",
            "purchase_path": None,
            "note": "no storefront is connected in the producing environment; this pack is "
                    "distributed directly",
        },
    }
    write_json(out / "machine.json", machine)

    shutil.copy2(VERIFIER_SOURCE, out / "verify.py")
    write_schemas(out / "schema", fragment_limit)
    write_brief(out / "brief.md", facts, depth, propositions, coverage, assessments,
                title)
    write_readme(out / "README.md", facts, depth, propositions, coverage)
    write_verify_doc(out / "VERIFY.md", facts)
    write_trust_anchor(out / "trust" / "TRUST-ANCHOR.md", facts)

    manifest = {
        "format": "estcheck-evidence-pack",
        "format_version": PACK_VERSION,
        "pack_id": pack_id,
        "product": PRODUCT_ID,
        "title": title,
        "produced_at": now_iso(),
        "ledger": {"ledger_id": facts["ledger_id"], "chain_head": facts["chain_head"],
                   "head_hash": facts["head_hash"]},
        "scope": (scope_result["block"] if scope_result else None),
        "claims": {"propositions": len(propositions), "observations": len(observations),
                   "entities": facts["entities"], "domains": len(coverage),
                   "depth_hours": depth},
        "disclosure": {"policy": "proposition_fragments_only",
                       "max_fragment_chars": fragment_limit,
                       "retained_bodies_included": False,
                       "max_reconstruction_ratio": disclosure_measure[
                           "max_reconstruction_ratio"]},
        "trust": {"public_keys": "trust/public_keys.json", "commitments": [],
                  "manifest_timestamp": {"token": "manifest.json.tsr",
                                         "tsa_url": tsa_url or "",
                                         "cafile": "/etc/ssl/certs/ca-certificates.crt"}},
        "establishes": ["these exact bytes are the pack that was described",
                        "the corpus head recorded here is the head the signed commitment names",
                        "the pack manifest existed no later than the timestamp the token carries"],
        "does_not_establish": ["that any observation is factually accurate",
                               "that the corpus is complete or continuously observed",
                               "that the seller identity was known independently of the "
                               "published key fingerprint"],
        "files": [],
    }
    write_json(out / "manifest.json", manifest)

    if tsa_url:
        stamp_manifest(out, tsa_url)

    manifest_path = out / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    commit_entries = copy_commitments(out, ledger, commitment_dir)
    manifest["trust"]["commitments"] = commit_entries
    write_json(trust / "public_keys.json",
               published_keyring(ledger, commitment_dir, commit_entries))
    files = []
    for path in sorted(out.rglob("*")):
        if not path.is_file():
            continue
        name = str(path.relative_to(out))
        if name in ("manifest.json", "manifest.json.tsr", "manifest.tsa.json"):
            continue
        files.append({"path": name, "sha256": sha256_file(path), "size": path.stat().st_size})
    manifest["files"] = files
    write_json(manifest_path, manifest)
    if tsa_url:
        stamp_manifest(out, tsa_url)

    return {"pack_id": pack_id, "out": str(out), "files": len(files),
            "propositions": len(propositions), "observations": len(observations),
            "domains": len(coverage), "depth_hours": depth,
            "ledger": manifest["ledger"],
            "timestamped": bool(tsa_url)}


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    import hashlib
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def stamp_manifest(out: Path, tsa_url: str) -> dict:
    """Get an independent time for the manifest, or record that none was obtained."""
    from estcheck import timestamp
    manifest = out / "manifest.json"
    summary = {"token": "manifest.json.tsr", "tsa_url": tsa_url,
               "cafile": "/etc/ssl/certs/ca-certificates.crt"}
    try:
        result = timestamp.stamp(manifest, tsa_url=tsa_url, timeout=25)
    except Exception as exc:  # a missing timestamp must be visible, never implied
        summary["error"] = f"{type(exc).__name__}: {exc}"
        summary["status"] = "not_timestamped"
        write_json(out / "manifest.tsa.json", summary)
        return summary
    (out / "manifest.json.tsr").write_bytes(result["token"])
    summary.update({"status": "timestamped",
                    "gen_time": result["parsed"].get("gen_time"),
                    "serial": result["parsed"].get("serial"),
                    "policy": result["parsed"].get("policy"),
                    "manifest_sha256": sha256_file(manifest),
                    "verification": result["verification"],
                    "establishes": ["an independent authority observed this manifest before "
                                    "gen_time"],
                    "does_not_establish": ["who produced it, or that its contents are true"]})
    write_json(out / "manifest.tsa.json", summary)
    return summary


def published_keyring(ledger, source_dir: Path | None, commit_entries: list) -> dict:
    """Every public key a buyer needs, and a refusal when one is missing.

    A restored, verify-only home holds no key of its own. The custody set that
    carried the corpus also carried the keyring that verifies its commitments,
    so the pack publishes what that set attests to rather than whatever identity
    the build host happens to hold. Publishing the build host's key here would
    name the wrong signer for a commitment it did not make.
    """
    document = ledger.public_keyring_document()
    keys = dict(document.get("public_keys") or {})
    active = document.get("active_key_id")
    ledger_id = document.get("ledger_id")
    sources = []
    candidates = []
    if source_dir:
        candidates.extend(sorted(Path(source_dir).glob("*keys*.json")))
    candidates.extend(sorted((ROOT / "docs" / "anchors").glob("*keys*.json")))
    for path in candidates:
        try:
            other = json.loads(Path(path).read_text())
        except (OSError, ValueError):
            continue
        if other.get("format") != "estcheck-public-keyring":
            continue
        if other.get("ledger_id") not in (None, ledger_id):
            continue
        found = {key: pem for key, pem in (other.get("public_keys") or {}).items()
                 if "PRIVATE KEY" not in pem}
        if not found:
            continue
        added = sorted(set(found) - set(keys))
        keys.update(found)
        sources.append({"path": str(Path(path).relative_to(ROOT)) if Path(path).is_relative_to(ROOT)
                        else Path(path).name,
                        "keys": sorted(found), "added": added})
        if not active:
            active = other.get("active_key_id")
    required = {entry["key_id"] for entry in commit_entries if entry.get("key_id")}
    for entry in commit_entries:
        for field in ("anchor_key_id",):
            if entry.get(field):
                required.add(entry[field])
    missing = sorted(key for key in required if key not in keys)
    if missing:
        raise SystemExit(
            f"the commitment was signed by {', '.join(missing)}, and no authorised source "
            "publishes that public key. A pack whose buyer cannot check the signature is not "
            "built; supply the custody set that carries the keyring (--commitment-dir).")
    return {"format": "estcheck-public-keyring", "format_version": 1,
            "ledger_id": ledger_id, "written_at": now_iso(),
            "active_key_id": active, "public_keys": keys,
            "contains_private_key": False, "sources": sources,
            "required_key_ids": sorted(required)}


def copy_commitments(out: Path, ledger, source_dir: Path | None) -> list[dict]:
    """Carry the published commitment for exactly this corpus head.

    A pack that rebuilds a commitment proves nothing a buyer can check against a
    timestamp: the token covers the bytes that were published, not the bytes we
    generate now. So the published artifact is copied, and if none exists the build
    fails rather than shipping a pack whose binding cannot be verified.
    """
    facts = corpus_facts(ledger)
    candidates = []
    for directory in [d for d in (source_dir, ROOT / "docs" / "anchors" / "heads") if d]:
        directory = Path(directory)
        if not directory.is_dir():
            continue
        candidates.extend(sorted(directory.glob("*.json")))
    chosen = None
    for path in candidates:
        if path.name.endswith(".rfc3161.json") or path.name.endswith(".tsr"):
            continue
        try:
            document = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if document.get("format") != "estcheck-anchor-commitment":
            continue
        if document.get("ledger_id") != facts["ledger_id"]:
            continue
        if int(document.get("chain_head") or -1) == facts["chain_head"]:
            chosen = (path, document)
            break
    if chosen is None:
        raise SystemExit(
            f"no published commitment names this corpus head ({facts['chain_head']}, "
            f"{facts['head_hash'][:16]}…). A pack without one cannot bind its claims to a "
            "timestamped statement, so it is not built.")
    path, document = chosen
    trust = out / "trust"
    trust.mkdir(parents=True, exist_ok=True)
    name = f"commitment-{document.get('chain_head')}-{str(document.get('head_hash'))[:12]}.json"
    target = trust / name
    shutil.copy2(path, target)
    entry = {"path": f"trust/{name}", "sha256": sha256_file(target),
             "chain_head": document.get("chain_head"),
             "head_hash": document.get("head_hash"),
             "anchored_at": document.get("anchored_at"),
             "key_id": document.get("commitment_key_id")}
    for suffix in (".tsr", ".rfc3161.json"):
        companion = path.parent / (path.name + suffix)
        if companion.exists():
            copytarget = trust / (name + suffix)
            shutil.copy2(companion, copytarget)
            entry["timestamp_token" if suffix == ".tsr" else "timestamp_summary"] = (
                f"trust/{name}{suffix}")
    return [entry]


def write_schemas(directory: Path, fragment_limit: int) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    write_json(directory / "evidence.schema.json", {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "EstCheck evidence pack dataset",
        "type": "object",
        "required": ["pack_format_version", "pack_id", "corpus", "disclosure",
                     "propositions", "observations", "coverage", "limitations"],
        "properties": {
            "pack_format_version": {"const": PACK_VERSION},
            "pack_id": {"type": "string"},
            "corpus": {"type": "object", "required": ["ledger_id", "head_hash", "chain_head",
                                                      "observations", "first_observed_at",
                                                      "last_observed_at", "depth_hours"]},
            "disclosure": {"type": "object",
                           "required": ["retained_bodies_included", "max_fragment_chars"],
                           "properties": {"retained_bodies_included": {"const": False},
                                          "max_fragment_chars": {"const": fragment_limit}}},
            "propositions": {"type": "array", "items": {"$ref": "#/$defs/proposition"}},
            "observations": {"type": "array", "items": {"$ref": "#/$defs/observation"}},
            "coverage": {"type": "array"},
            "assessments": {"type": "array"},
            "changes": {"type": "object"},
            "limitations": {"type": "array", "items": {"type": "string"}},
        },
        "$defs": {
            "proposition": {
                "type": "object",
                "required": ["id", "domain", "predicate", "object", "evidentiary_status",
                             "observation_id"],
                "properties": {"id": {"type": "string"}, "domain": {"type": "string"},
                               "predicate": {"type": "string"},
                               "object": {"type": ["object", "string", "null"]},
                               "conditions": {"type": "array"},
                               "geography": {"type": "array"},
                               "evidentiary_status": {"type": "string"},
                               "observation_id": {"type": "string"},
                               "excerpt_withheld": {"type": "boolean"},
                               "evidence_refs": {"type": "array", "items": {
                                   "type": "object",
                                   "properties": {"span": {"type": "string",
                                                           "maxLength": fragment_limit}}}}}},
            "observation": {
                "type": "object",
                "required": ["observation_id", "domain", "surface", "observed_at"],
                "properties": {"observation_id": {"type": "string"},
                               "domain": {"type": "string"},
                               "surface": {"type": "string"},
                               "observed_at": {"type": "string"},
                               "access_class": {"type": "string"},
                               "license_class": {"type": "string"},
                               "distribution": {"enum": [DISTRIBUTION_EXCERPT, DISTRIBUTION_DIGEST,
                                                          DISTRIBUTION_WITHHELD]},
                               "content_digest": {"type": ["string", "null"]}}},
        },
    })
    write_json(directory / "manifest.schema.json", {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "EstCheck evidence pack manifest",
        "type": "object",
        "required": ["format", "format_version", "pack_id", "ledger", "claims", "disclosure",
                     "trust", "files", "establishes", "does_not_establish"],
        "properties": {
            "format": {"const": "estcheck-evidence-pack"},
            "format_version": {"const": PACK_VERSION},
            "ledger": {"type": "object", "required": ["ledger_id", "chain_head", "head_hash"]},
            "claims": {"type": "object",
                       "required": ["propositions", "observations", "entities", "domains"]},
            "disclosure": {"type": "object",
                           "required": ["policy", "max_fragment_chars",
                                        "retained_bodies_included"]},
            "trust": {"type": "object", "required": ["public_keys", "commitments"]},
            "files": {"type": "array", "items": {"type": "object",
                                                 "required": ["path", "sha256", "size"]}},
        },
    })


def write_brief(path: Path, facts, depth, propositions, coverage, assessments, title) -> None:
    prices = [p for p in propositions if p["predicate"] == "price"]
    domains = sorted({p["domain"] for p in propositions})
    conditional = [p for p in propositions if p.get("conditions")]
    unmet: dict[str, int] = {}
    for row in assessments:
        for name in row.get("unmet") or []:
            unmet[name] = unmet.get(name, 0) + 1
    lines = [
        f"# {title}",
        "",
        f"Produced {now_iso()} from ledger `{facts['ledger_id'][:16]}…` at head "
        f"{facts['chain_head']}.",
        "",
        "## The question this pack answers",
        "",
        "What did these counterparties publish about their prices, refunds, renewals and",
        "licensing at the times EstCheck observed them — and can I check that record myself",
        "without trusting the seller?",
        "",
        "## What is in it",
        "",
        f"- {len(propositions)} commercial propositions across {len(domains)} counterparties",
        f"- {len(prices)} of them are price statements with a machine-readable amount and unit",
        f"- {len(conditional)} carry an explicit condition attached to the claim",
        f"- {len(facts['surfaces'])} surface types observed "
        f"({', '.join(s.replace('surface:', '') for s in facts['surfaces'][:6])}…)",
        f"- {facts['observations']} observations, {depth} hours of observed history, "
        f"{facts['first_observed_at']} → {facts['last_observed_at']}",
        "",
        "## History, stated accurately",
        "",
        f"The observed window is **{depth} hours**. That is a snapshot with timestamps, not",
        "longitudinal intelligence. Specifically:",
        "",
        "- first observed / last observed per counterparty are in `coverage.csv`;",
        "- no material commercial change events are claimed"
        if not propositions else "- changes between two observations are reported only where "
                                 "both observations exist;",
        "- an unobserved interval is **not** a period of stability, and absence of a record is",
        "  **not** evidence that a condition does not exist.",
        "",
        "## What a buyer can do with it",
        "",
        "1. Load `evidence.csv` into a spreadsheet and see current published pricing and terms",
        "   with the observation time beside every row.",
        "2. Diff a future pack against this one to see what actually changed, at condition",
        "   level, rather than being told a page changed.",
        "3. Cite `observation_id` values that resolve in the operator's append-only ledger.",
        "4. Hand `machine.json` to an agent so it can decide relevance without a human.",
        "5. Run `python3 verify.py` to confirm nothing in the pack was altered after it was",
        "   timestamped.",
        "",
        "## Where the evidence is thin",
        "",
    ]
    for name, count in sorted(unmet.items(), key=lambda item: -item[1])[:6]:
        lines.append(f"- `{name}` was unmet for {count} of {len(assessments)} assessments")
    lines += [
        "",
        "Every proposition is a first-party representation. None is an independently verified",
        "fact, and none is a recommendation.",
        "",
        "## Verification",
        "",
        "`python3 verify.py` checks file digests, the disclosure bound, the record counts, the",
        "corpus commitment signature and the external timestamp. It needs no account, no",
        "network and no repository. See `VERIFY.md` for exactly what it does and does not",
        "establish.",
        "",
    ]
    path.write_text("\n".join(lines))


def write_readme(path: Path, facts, depth, propositions, coverage) -> None:
    path.write_text(f"""# EstCheck commercial conditions pack

Independently committed observations of what vendors published about their prices,
refunds, renewals and licensing — with the time of each observation and a record you can
verify yourself.

- **{len(propositions)} propositions** across **{len(coverage)} counterparties**
- **{facts['observations']} observations**, {depth} hours of observed history
- corpus head `{facts['head_hash'][:16]}…`, ledger `{facts['ledger_id'][:16]}…`

## Start here

| If you are | Open |
|---|---|
| a decision maker with five minutes | `brief.md` |
| an analyst with a spreadsheet | `evidence.csv`, `coverage.csv` |
| an engineer or an agent | `machine.json`, `evidence.json`, `schema/` |
| a sceptic | `VERIFY.md`, then run `python3 verify.py` |
| a reviewer checking our claims | `trust/TRUST-ANCHOR.md` |

## Verify it, do not take our word

```bash
python3 verify.py
```

That needs only Python 3. It checks that every file matches the manifest, that the quoted
fragments respect the declared disclosure limit, that the record counts are honest, that
the corpus head matches a commitment signed by the published key, and — when `openssl` is
available — that an independent timestamp authority observed this manifest.

## What this pack is not

- It is **not** a verification that any vendor will honour what it published.
- It is **not** continuous monitoring. Acquisition is periodic; {depth} hours is the entire
  observed history.
- It is **not** complete coverage of any market.
- It does **not** contain the retained source documents. Each proposition carries a bounded
  fragment and an observation id.

A missing condition means nobody observed it, not that it does not exist.
""")


def write_verify_doc(path: Path, facts) -> None:
    path.write_text(f"""# Verification

Two commands, no accounts, no repository access.

## 1. Verify the pack

```bash
python3 verify.py          # human-readable
python3 verify.py --json   # machine-readable
```

Exit code 0 means every required check passed. Exit code 1 means at least one did not, and
the failing checks are named.

## 2. Verify the timestamp by hand, if you prefer

```bash
openssl ts -verify -in manifest.json.tsr -data manifest.json \\
  -CAfile /etc/ssl/certs/ca-certificates.crt
openssl ts -reply -in manifest.json.tsr -text | head -20
```

The second command prints the authority, the serial number and the time it recorded.
`Verification: OK` means the token is genuine and covers exactly these manifest bytes.

## What the checks establish

| Check | Establishes |
|---|---|
| file digests | these files are the ones the manifest lists, unaltered |
| disclosure bound | no quoted fragment exceeds the declared {facts and 'limit'}, and no source document body is included |
| count fidelity | the advertised number of records is the number actually present |
| commitment signature | a key identified by fingerprint signed a commitment naming this corpus head |
| head binding | the pack's claimed corpus state is the state that commitment names |
| external timestamp | an authority independent of EstCheck observed this manifest at a provable time |

## What they do not establish

- that a vendor's published claim was true, or that it was honoured;
- that the signer is the party you think it is, unless the fingerprint in
  `trust/TRUST-ANCHOR.md` matches the fingerprint you expected from an independent source;
- that the corpus is complete, or that conditions were stable between observations;
- that the observations were not already wrong when they were recorded.

A signature proves who committed bytes and when. It says nothing about whether the
commercial statement inside them is accurate.
""")


def write_trust_anchor(path: Path, facts) -> None:
    path.write_text(f"""# Trust anchor

## What is in this pack

- `trust/public_keys.json` — every public key needed to check this pack's commitment, by
  key id. No private key material is included, and the verifier refuses a file that
  contains any.
- `trust/commitment-*.json` — the signed commitment naming this corpus head
  (`{facts['head_hash'][:16]}…`, {facts['chain_head']} records).
- `trust/commitment-*.json.tsr` — the RFC 3161 token over that commitment, where present.
- `manifest.json.tsr` — the RFC 3161 token over this pack's manifest.

## How you decide whether to trust the signer

The pack cannot prove who the seller is; no self-contained package can. It can make the
question precise. Compare the key fingerprint you see with a fingerprint you obtained from
a source that is not this pack:

1. Run `python3 verify.py`. It reports the key id that signed the commitment.
2. Ask the seller for their published key fingerprint through a second channel.
3. If the fingerprints match, the pack was signed by the party you were told about. If they
   do not, treat the contents as unattributed regardless of how well they verify.

A substituted public key will always verify against itself. That is why the fingerprint
comparison, not the signature alone, is the trust decision.

## What the timestamp adds

The timestamp token is issued by an authority EstCheck does not control. It fixes the
manifest bytes to a time. It therefore rules out a pack manufactured *after* the fact and
backdated, provided you check the token's own time against your expectations. It does not
attest to authorship.
""")


def main() -> int:
    parser = argparse.ArgumentParser(description="Build a standalone EstCheck evidence pack.")
    parser.add_argument("--out", required=True)
    parser.add_argument("--title", default="Commercial conditions pack")
    parser.add_argument("--fragment-limit", type=int, default=DEFAULT_FRAGMENT_LIMIT)
    parser.add_argument("--profiles", default=",".join(DEFAULT_PROFILES))
    parser.add_argument("--tsa", default="https://timestamp.sectigo.com")
    parser.add_argument("--commitment-dir", default=None,
                        help="directory holding the published commitment for this head")
    parser.add_argument("--no-stamp", action="store_true")
    parser.add_argument("--domain", default=None,
                        help="scope the pack to one counterparty (implies a scoped pack)")
    parser.add_argument("--predicate", default=None,
                        help="scope the pack to one condition family, e.g. price or refund")
    parser.add_argument("--since", default=None, help="scope: earliest observed_at to include")
    parser.add_argument("--until", default=None, help="scope: latest observed_at to include")
    args = parser.parse_args()
    ledger = Ledger()
    try:
        result = build(ledger, Path(args.out), fragment_limit=args.fragment_limit,
                       profile_names=[p.strip() for p in args.profiles.split(",") if p.strip()],
                       tsa_url=None if args.no_stamp else args.tsa,
                       title=args.title,
                       commitment_dir=Path(args.commitment_dir) if args.commitment_dir else None,
                       scope={"domain": args.domain, "predicate": args.predicate,
                              "since": args.since, "until": args.until})
    finally:
        ledger.close()
    print(json.dumps(result, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
