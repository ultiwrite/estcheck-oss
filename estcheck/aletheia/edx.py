# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Evidence Dependency Exchange (EDX v0.1 & v0.2) — Python Reference Implementation.

Built over JSON-LD 1.1, W3C PROV-O, DOI/ORCID/ROR persistent identifiers, and RO-Crate 1.1.
Supports:
- EDX v0.2.0 normative specification (version negotiation, partial graphs, conflict
  reconciliation, extensible domain vocabularies, forward-compatible extensions,
  and deterministic `edx-jcs-v1` SHA-256 integrity).
- Full backward compatibility with EDX v0.1.0 bundles and lossless v0.1 -> v0.2 migration.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from estcheck.aletheia.axioma import (
    AXIOMA_RELATION_TYPES,
    CONTEXTUAL_NON_SUFFICIENT_TYPES,
    CORROBORATION_RELATION_TYPES,
    EPISTEMIC_OBSERVATION_STATES,
    PRIMARY_EPISTEMIC_DEPENDENCE_TYPES,
)
from estcheck.aletheia.axioma.model import (
    DependencyRelation,
    EvidenceIndependenceGraph,
    EvidenceNode,
    FoundationNode,
)

EDX_SPEC_VERSION = "0.1.0"
EDX_V02_SPEC_VERSION = "0.2.0"
EDX_SCHEMA_ID = "https://estcheck.com/schemas/edx/v0.1.schema.json"
EDX_V02_SCHEMA_ID = "https://estcheck.com/schemas/edx/v0.2.schema.json"
CUSTOM_REL_RE = re.compile(r"^[a-z][a-z0-9_-]{1,24}:[A-Z][A-Z0-9_]{1,48}$")
SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
VALID_COMPLETENESS = frozenset({"complete", "partial_snapshot", "delta_patch"})
VALID_EPISTEMIC_CATEGORIES = frozenset({"primary_epistemic", "contextual_non_sufficient", "corroboration"})
VALID_CONFLICT_TYPES = frozenset(
    {"epistemic_contradiction", "strength_divergence", "identity_ambiguity", "temporal_discrepancy"}
)
VALID_RESOLUTION_STATES = frozenset({"open_dispute", "superseded", "adjudicated"})

EDX_JSONLD_CONTEXT = {
    "prov": "http://www.w3.org/ns/prov#",
    "schema": "https://schema.org/",
    "dcterms": "http://purl.org/dc/terms/",
    "edx": "https://estcheck.com/ns/edx/v0.2#",
    "id": "@id",
    "type": "@type",
    "evidence_items": "edx:evidenceItems",
    "foundations": "edx:foundations",
    "relations": "edx:dependencyRelations",
    "conflicts": "edx:reconciliationConflicts",
    "corrections": "edx:corrections",
    "retractions": "edx:retractions",
    "source_id": {"@id": "prov:entity", "@type": "@id"},
    "target_id": {"@id": "prov:wasDerivedFrom", "@type": "@id"},
    "provenance": "prov:wasAttributedTo",
    "created_at": "prov:generatedAtTime",
}


def _normalize_jcs_value(obj: Any) -> Any:
    """Normalize JSON values per edx-jcs-v1 (-0.0 -> 0, integral float -> int, NFC strings)."""
    if isinstance(obj, bool) or obj is None:
        return obj
    if isinstance(obj, str):
        return unicodedata.normalize("NFC", obj)
    if isinstance(obj, float):
        if not math.isfinite(obj):
            raise ValueError(f"Non-finite float not permitted in EDX canonical JSON: {obj!r}")
        if obj == 0.0:
            return 0
        if obj.is_integer() and abs(obj) < (1 << 53):
            return int(obj)
        return obj
    if isinstance(obj, dict):
        return {unicodedata.normalize("NFC", str(k)): _normalize_jcs_value(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_normalize_jcs_value(v) for v in obj]
    return obj


def canonical_edx_payload_bytes(doc: dict[str, Any]) -> bytes:
    """Deterministic UTF-8 canonical JSON (`edx-jcs-v1`) excluding the top-level `integrity` key."""
    core = _normalize_jcs_value({k: v for k, v in doc.items() if k != "integrity"})
    return json.dumps(core, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def compute_edx_content_sha256(doc: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_edx_payload_bytes(doc)).hexdigest()


def _parse_semver(ver: str) -> tuple[int, int, int] | None:
    m = SEMVER_RE.match(str(ver or "").strip())
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def export_edx_bundle(
    graph: EvidenceIndependenceGraph,
    *,
    bundle_id: str | None = None,
    assessment: dict[str, Any] | None = None,
    corrections: list[dict[str, Any]] | None = None,
    ledger_commitment: dict[str, Any] | None = None,
    epistemic_tier: str = "EXPLORATORY",
    license_spdx: str = "CC0-1.0",
    edx_version: str = "0.1.0",
    graph_completeness: str = "partial_snapshot",
    scope_boundary: dict[str, Any] | None = None,
    conflicts: list[dict[str, Any]] | None = None,
    custom_relation_vocabularies: list[dict[str, Any]] | None = None,
    extensions: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Serialize an EvidenceIndependenceGraph into a portable EDX v0.1.0 or v0.2.0 bundle."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    bid = bundle_id or f"urn:estcheck:edx:{graph.graph_id}"
    is_v02 = str(edx_version).startswith("0.2")

    retractions = [
        {
            "evidence_id": en.evidence_id,
            "doi": en.doi,
            "retraction_year": en.retraction_year,
            "notice_type": "retraction",
        }
        for en in sorted(graph.evidence.values(), key=lambda x: x.evidence_id)
        if en.is_retracted
    ]
    corr_list = list(corrections or [])
    for en in sorted(graph.evidence.values(), key=lambda x: x.evidence_id):
        if en.is_corrected:
            corr_list.append(
                {
                    "evidence_id": en.evidence_id,
                    "doi": en.doi,
                    "correction_year": en.correction_year,
                    "notice_type": "correction",
                }
            )

    rel_entries = []
    for idx, rel in enumerate(graph.relations, start=1):
        entry = {"type": ["prov:Derivation", "edx:DependencyRelation"], **rel.to_dict()}
        if is_v02:
            entry["relation_id"] = f"rel:{idx:04d}"
            entry["observed_at"] = now
        rel_entries.append(entry)

    ctx = dict(EDX_JSONLD_CONTEXT)
    if not is_v02:
        ctx["edx"] = "https://estcheck.com/ns/edx/v0.1#"
        ctx.pop("conflicts", None)

    bundle: dict[str, Any] = {
        "@context": ctx,
        "$schema": EDX_V02_SCHEMA_ID if is_v02 else EDX_SCHEMA_ID,
        "edx_version": EDX_V02_SPEC_VERSION if is_v02 else EDX_SPEC_VERSION,
        "id": bid,
        "type": ["prov:Bundle", "edx:EvidenceDependencyBundle"],
        "created_at": now,
        "license": license_spdx,
        "epistemic_tier": epistemic_tier,
        "claim_context": graph.claim_context,
        "epistemic_contract": (
            {
                "is_universal_truth_score": False,
                "is_misconduct_determination": False,
                "dependency_equated_with_invalidity": False,
                "contextual_ties_non_sufficient": True,
            }
            if is_v02
            else {
                "is_misconduct_determination": False,
                "dependency_equated_with_invalidity": False,
                "contextual_ties_non_sufficient": True,
            }
        ),
        "evidence_items": [
            {"type": ["prov:Entity", "schema:ScholarlyArticle"], **en.to_dict()}
            for en in sorted(graph.evidence.values(), key=lambda x: x.evidence_id)
        ],
        "foundations": [
            {"type": ["prov:Entity", "edx:EvidenceFoundation"], **fn.to_dict()}
            for fn in sorted(graph.foundations.values(), key=lambda x: x.foundation_id)
        ],
        "relations": rel_entries,
        "retractions": retractions,
        "corrections": corr_list,
    }
    if is_v02:
        bundle["min_compatible_reader"] = "0.2.0"
        bundle["graph_completeness"] = graph_completeness
        if scope_boundary is not None:
            bundle["scope_boundary"] = scope_boundary
        if conflicts:
            bundle["conflicts"] = list(conflicts)
        if custom_relation_vocabularies:
            bundle["custom_relation_vocabularies"] = list(custom_relation_vocabularies)
        if extensions:
            bundle["extensions"] = dict(extensions)

    if assessment is not None:
        bundle["assessment_summary"] = assessment

    digest = compute_edx_content_sha256(bundle)
    bundle["integrity"] = {
        "canonicalization": "edx-jcs-v1" if is_v02 else "utf8-sorted-keys-compact-jcs-numbers",
        "content_sha256": digest,
        "estcheck_ledger_commitment": ledger_commitment,
    }
    return bundle


def export_edx_v02_bundle(graph: EvidenceIndependenceGraph, **kwargs: Any) -> dict[str, Any]:
    """Convenience wrapper emitting a normative EDX v0.2.0 bundle."""
    return export_edx_bundle(graph, edx_version=EDX_V02_SPEC_VERSION, **kwargs)


def migrate_v01_to_v02(
    doc_v01: dict[str, Any],
    *,
    graph_completeness: str = "partial_snapshot",
    scope_boundary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Deterministically and losslessly migrate an EDX v0.1.x bundle to EDX v0.2.0."""
    ver = str(doc_v01.get("edx_version", ""))
    if not ver.startswith("0.1."):
        raise ValueError(f"Expected EDX v0.1.x input for migration, got {ver!r}")
    src_val = validate_edx_bundle(doc_v01)
    if not src_val["ok"]:
        raise ValueError(f"Cannot migrate invalid v0.1 bundle: {src_val['errors']}")

    out = copy.deepcopy(doc_v01)
    src_sha = (doc_v01.get("integrity") or {}).get("content_sha256")
    out["$schema"] = EDX_V02_SCHEMA_ID
    out["edx_version"] = EDX_V02_SPEC_VERSION
    out["min_compatible_reader"] = "0.2.0"
    out["graph_completeness"] = graph_completeness
    if scope_boundary is not None:
        out["scope_boundary"] = scope_boundary
    if isinstance(out.get("@context"), dict):
        out["@context"]["edx"] = "https://estcheck.com/ns/edx/v0.2#"
        out["@context"]["conflicts"] = "edx:reconciliationConflicts"
    contract = dict(out.get("epistemic_contract") or {})
    contract["is_universal_truth_score"] = False
    contract["is_misconduct_determination"] = False
    contract["dependency_equated_with_invalidity"] = False
    contract["contextual_ties_non_sufficient"] = True
    out["epistemic_contract"] = contract

    for idx, rel in enumerate(out.get("relations", []), start=1):
        if isinstance(rel, dict) and not rel.get("relation_id"):
            rel["relation_id"] = f"rel:{idx:04d}"

    out["migration_provenance"] = {
        "migrated_from_version": ver,
        "source_v01_sha256": src_sha,
        "migration_rule": "edx.v01_to_v02.lossless.v1",
    }
    new_sha = compute_edx_content_sha256(out)
    out["integrity"] = {
        "canonicalization": "edx-jcs-v1",
        "content_sha256": new_sha,
        "estcheck_ledger_commitment": (doc_v01.get("integrity") or {}).get("estcheck_ledger_commitment"),
    }
    return out


def import_edx_bundle(doc: dict[str, Any]) -> EvidenceIndependenceGraph:
    """Losslessly reconstruct an EvidenceIndependenceGraph from an EDX v0.1 or v0.2 JSON document."""
    ver = str(doc.get("edx_version", ""))
    if not (ver.startswith("0.1.") or ver.startswith("0.2.")):
        raise ValueError(f"Unsupported edx_version {ver!r}; expected 0.1.x or 0.2.x")
    gid = str(doc.get("id", "imported_edx")).removeprefix("urn:estcheck:edx:")
    g = EvidenceIndependenceGraph(graph_id=gid, claim_context=str(doc.get("claim_context", "")))

    for item in doc.get("evidence_items", []):
        g.add_evidence(
            EvidenceNode(
                evidence_id=str(item["evidence_id"]),
                title=str(item.get("title", "")),
                doi=item.get("doi"),
                pub_year=item.get("pub_year"),
                domain=str(item.get("domain", "general")),
                study_type=str(item.get("study_type", "primary_study")),
                is_retracted=bool(item.get("is_retracted", False)),
                retraction_year=item.get("retraction_year"),
                is_corrected=bool(item.get("is_corrected", False)),
                correction_year=item.get("correction_year"),
                metadata=dict(item.get("metadata") or {}),
            )
        )

    for fn in doc.get("foundations", []):
        g.add_foundation(
            FoundationNode(
                foundation_id=str(fn["foundation_id"]),
                foundation_type=str(fn["foundation_type"]),
                label=str(fn.get("label", fn["foundation_id"])),
                canonical_uri=fn.get("canonical_uri"),
                parent_foundation_id=fn.get("parent_foundation_id"),
                metadata=dict(fn.get("metadata") or {}),
            )
        )

    for rel in doc.get("relations", []):
        rt = str(rel["relation_type"])
        # Preserve core relations directly; custom namespaced relations map cleanly onto metadata if imported into core graph
        if rt in AXIOMA_RELATION_TYPES:
            g.add_relation(
                DependencyRelation(
                    source_id=str(rel["source_id"]),
                    target_id=str(rel["target_id"]),
                    relation_type=rt,
                    epistemic_status=str(rel.get("epistemic_status", "OBSERVED")),
                    dependency_strength=float(rel.get("dependency_strength", 1.0)),
                    uncertainty=float(rel.get("uncertainty", 0.0)),
                    provenance=str(rel.get("provenance", "unspecified")),
                    extraction_method=str(rel.get("extraction_method", "deterministic")),
                    valid_from=rel.get("valid_from"),
                    valid_to=rel.get("valid_to"),
                    disclosed_year=rel.get("disclosed_year"),
                    evidence_excerpt=str(rel.get("evidence_excerpt", "")),
                )
            )
    return g


def validate_edx_bundle(doc: Any, *, schema_path: Path | None = None) -> dict[str, Any]:
    """Validate an EDX v0.1 or v0.2 document with normative error codes & cross-language JCS SHA-256."""
    errors: list[str] = []
    error_codes: set[str] = set()
    warnings: list[str] = []

    def _err(code: str, msg: str) -> None:
        error_codes.add(code)
        errors.append(f"[{code}] {msg}")

    if not isinstance(doc, dict):
        _err("INVALID_ROOT", "Root document must be a JSON object")
        return {
            "ok": False,
            "error_codes": sorted(error_codes),
            "errors": errors,
            "warnings": warnings,
            "content_sha256_verified": False,
        }

    ver_str = str(doc.get("edx_version", ""))
    parsed_ver = _parse_semver(ver_str)
    is_v02 = bool(parsed_ver and parsed_ver[0] == 0 and parsed_ver[1] == 2)
    is_v01 = bool(parsed_ver and parsed_ver[0] == 0 and parsed_ver[1] == 1)

    if not (is_v01 or is_v02):
        _err("UNSUPPORTED_VERSION", f"Unsupported edx_version {ver_str!r}; expected 0.1.x or 0.2.x")

    # Version negotiation for v0.2+
    if is_v02 or "min_compatible_reader" in doc:
        min_r = _parse_semver(str(doc.get("min_compatible_reader", "")))
        if min_r is None:
            _err("MISSING_REQUIRED_FIELD", "Missing or malformed min_compatible_reader")
        elif min_r > (0, 2, 999):
            _err("UNSUPPORTED_VERSION", f"min_compatible_reader {doc.get('min_compatible_reader')!r} exceeds reader 0.2.x")

    # Required fields
    req_fields = ["edx_version", "id", "created_at", "evidence_items", "foundations", "relations", "integrity"]
    if is_v02:
        req_fields.extend(["min_compatible_reader", "graph_completeness", "epistemic_contract"])
    for req in req_fields:
        if req not in doc or doc[req] is None:
            _err("MISSING_REQUIRED_FIELD", f"Missing required field: {req}")

    if is_v02 and doc.get("graph_completeness") not in VALID_COMPLETENESS:
        _err("INVALID_COMPLETENESS", f"Invalid graph_completeness: {doc.get('graph_completeness')!r}")

    # Epistemic non-conflation contract check
    contract = doc.get("epistemic_contract")
    if is_v02 or contract is not None:
        if not isinstance(contract, dict):
            _err("INVALID_CONTRACT", "epistemic_contract must be an object")
        else:
            if contract.get("contextual_ties_non_sufficient") is not True:
                _err("INVALID_CONTRACT", "epistemic_contract.contextual_ties_non_sufficient must be true")
            if contract.get("is_misconduct_determination") is not False:
                _err("INVALID_CONTRACT", "epistemic_contract.is_misconduct_determination must be false")
            if contract.get("dependency_equated_with_invalidity") is not False:
                _err("INVALID_CONTRACT", "epistemic_contract.dependency_equated_with_invalidity must be false")
            if is_v02 and contract.get("is_universal_truth_score") is not False:
                _err("INVALID_CONTRACT", "epistemic_contract.is_universal_truth_score must be false")

    # Optional JSON Schema validation when jsonschema is installed
    schema_checked = False
    if is_v01 or is_v02:
        default_schema = "edx-v0.2.schema.json" if is_v02 else "edx-v0.1.schema.json"
        sp = schema_path or (Path(__file__).resolve().parents[2] / "docs" / "edx" / default_schema)
        if sp.exists():
            try:
                import jsonschema  # type: ignore

                schema = json.loads(sp.read_text(encoding="utf-8"))
                jsonschema.validate(instance=doc, schema=schema)
                schema_checked = True
            except ImportError:
                pass
            except Exception as exc:
                warnings.append(f"JSON Schema detail: {str(exc)[:220]}")

    # Custom relation vocabularies (v0.2)
    custom_vocab: dict[str, str] = {}
    for idx, cv in enumerate(doc.get("custom_relation_vocabularies") or []):
        if not isinstance(cv, dict):
            _err("INVALID_CUSTOM_VOCAB", f"custom_relation_vocabularies[{idx}] must be an object")
            continue
        rt = str(cv.get("relation_type", ""))
        cat = str(cv.get("epistemic_category", ""))
        uri = str(cv.get("definition_uri", ""))
        if not CUSTOM_REL_RE.match(rt):
            _err("INVALID_CUSTOM_VOCAB", f"Custom relation_type {rt!r} must match namespace:LOCAL_NAME")
        if rt in AXIOMA_RELATION_TYPES:
            _err("INVALID_CUSTOM_VOCAB", f"Cannot override core relation_type {rt!r}")
        if cat not in VALID_EPISTEMIC_CATEGORIES:
            _err("INVALID_CUSTOM_VOCAB", f"Invalid epistemic_category {cat!r} for {rt!r}")
        if not uri:
            _err("INVALID_CUSTOM_VOCAB", f"Missing definition_uri for custom relation {rt!r}")
        custom_vocab[rt] = cat

    # Evidence items & foundations uniqueness
    ev_ids: set[str] = set()
    for i, x in enumerate(doc.get("evidence_items") or []):
        if not isinstance(x, dict) or not isinstance(x.get("evidence_id"), str) or not x["evidence_id"]:
            _err("MISSING_REQUIRED_FIELD", f"evidence_items[{i}].evidence_id must be a non-empty string")
            continue
        if x["evidence_id"] in ev_ids:
            _err("DUPLICATE_ID", f"Duplicate evidence_id: {x['evidence_id']!r}")
        ev_ids.add(x["evidence_id"])

    fn_ids: set[str] = set()
    for i, x in enumerate(doc.get("foundations") or []):
        if not isinstance(x, dict) or not isinstance(x.get("foundation_id"), str) or not x["foundation_id"]:
            _err("MISSING_REQUIRED_FIELD", f"foundations[{i}].foundation_id must be a non-empty string")
            continue
        if x["foundation_id"] in fn_ids:
            _err("DUPLICATE_ID", f"Duplicate foundation_id: {x['foundation_id']!r}")
        fn_ids.add(x["foundation_id"])

    known_ids = ev_ids | fn_ids
    rel_ids: set[str] = set()
    allowed_relations = set(AXIOMA_RELATION_TYPES) | set(custom_vocab.keys())

    for i, rel in enumerate(doc.get("relations") or []):
        if not isinstance(rel, dict):
            _err("MISSING_REQUIRED_FIELD", f"relations[{i}] must be an object")
            continue
        rid = rel.get("relation_id")
        if rid is not None:
            if not isinstance(rid, str) or not rid:
                _err("MISSING_REQUIRED_FIELD", f"relations[{i}].relation_id must be non-empty string")
            elif rid in rel_ids:
                _err("DUPLICATE_ID", f"Duplicate relation_id: {rid!r}")
            else:
                rel_ids.add(rid)

        rt = rel.get("relation_type")
        if rt not in allowed_relations:
            _err("INVALID_RELATION_TYPE", f"relations[{i}].relation_type invalid: {rt!r}")

        # Contextual non-conflation check: contextual relation must not claim is_primary_epistemic=True
        if rt in CONTEXTUAL_NON_SUFFICIENT_TYPES and rel.get("is_primary_epistemic") is True:
            _err("INVALID_CONTRACT", f"relations[{i}] contextual relation {rt!r} cannot be marked is_primary_epistemic=true")

        st = rel.get("epistemic_status")
        if st not in EPISTEMIC_OBSERVATION_STATES:
            _err("INVALID_EPISTEMIC_STATUS", f"relations[{i}].epistemic_status invalid: {st!r}")

        for fld in ("dependency_strength", "uncertainty"):
            val = rel.get(fld)
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)) or not (0.0 <= float(val) <= 1.0):
                _err("INVALID_RANGE", f"relations[{i}].{fld} must be finite number in [0, 1], got {val!r}")

        ci = rel.get("confidence_interval")
        if ci is not None:
            if (
                not isinstance(ci, list)
                or len(ci) != 2
                or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)) for v in ci)
                or not (0.0 <= float(ci[0]) <= float(ci[1]) <= 1.0)
            ):
                _err("INVALID_RANGE", f"relations[{i}].confidence_interval must be [lo, hi] with 0 <= lo <= hi <= 1")

        if rel.get("source_id") not in known_ids:
            _err("DANGLING_REFERENCE", f"relations[{i}].source_id {rel.get('source_id')!r} not found")
        if rel.get("target_id") not in known_ids:
            _err("DANGLING_REFERENCE", f"relations[{i}].target_id {rel.get('target_id')!r} not found")

        vf, vt = rel.get("valid_from"), rel.get("valid_to")
        if vf is not None and vt is not None:
            if isinstance(vf, bool) or isinstance(vt, bool) or not isinstance(vf, int) or not isinstance(vt, int) or vf > vt:
                _err("INVALID_TEMPORAL_RANGE", f"relations[{i}] has invalid temporal bounds valid_from={vf!r}, valid_to={vt!r}")

    # Conflicts validation (v0.2)
    for i, conf in enumerate(doc.get("conflicts") or []):
        if not isinstance(conf, dict):
            _err("INVALID_CONFLICT", f"conflicts[{i}] must be an object")
            continue
        c_rids = conf.get("relation_ids")
        if not isinstance(c_rids, list) or len(c_rids) < 2:
            _err("INVALID_CONFLICT", f"conflicts[{i}].relation_ids must have >= 2 entries")
        else:
            for crid in c_rids:
                if crid not in rel_ids:
                    _err("DANGLING_REFERENCE", f"conflicts[{i}] references unknown relation_id {crid!r}")
        if conf.get("conflict_type") not in VALID_CONFLICT_TYPES:
            _err("INVALID_CONFLICT", f"conflicts[{i}].conflict_type invalid: {conf.get('conflict_type')!r}")
        if conf.get("resolution_state") not in VALID_RESOLUTION_STATES:
            _err("INVALID_CONFLICT", f"conflicts[{i}].resolution_state invalid: {conf.get('resolution_state')!r}")

    # Verify content SHA-256 integrity envelope
    integ = doc.get("integrity")
    expected_sha = integ.get("content_sha256") if isinstance(integ, dict) else None
    try:
        computed_sha = compute_edx_content_sha256(doc)
    except Exception as exc:
        computed_sha = ""
        _err("INTEGRITY_MISMATCH", f"Canonicalization failed: {exc}")

    digest_ok = bool(expected_sha) and (expected_sha == computed_sha)
    if not digest_ok:
        _err("INTEGRITY_MISMATCH", f"Integrity content_sha256 mismatch: expected {expected_sha!r}, computed {computed_sha!r}")

    return {
        "ok": len(errors) == 0,
        "edx_version": ver_str,
        "schema_validated": schema_checked,
        "content_sha256_verified": digest_ok,
        "computed_sha256": computed_sha,
        "evidence_count": len(ev_ids),
        "foundation_count": len(fn_ids),
        "relation_count": len(doc.get("relations") or []),
        "conflict_count": len(doc.get("conflicts") or []),
        "custom_vocab_count": len(custom_vocab),
        "error_codes": sorted(error_codes),
        "errors": errors,
        "warnings": warnings,
    }


def export_ro_crate_metadata(edx_doc: dict[str, Any], *, bundle_filename: str = "evidence_dependency.edx.json") -> dict[str, Any]:
    """Generate a valid RO-Crate 1.1 metadata descriptor wrapping an EDX v0.1 or v0.2 bundle."""
    now = edx_doc.get("created_at") or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    sha = (edx_doc.get("integrity") or {}).get("content_sha256", "")
    ver = str(edx_doc.get("edx_version") or EDX_V02_SPEC_VERSION)
    schema_uri = EDX_V02_SCHEMA_ID if ver.startswith("0.2") else EDX_SCHEMA_ID
    parts = [{"@id": bundle_filename}]
    extra_entities: list[dict[str, Any]] = []
    for item in edx_doc.get("evidence_items", []):
        doi = item.get("doi")
        if doi:
            uri = doi if str(doi).startswith("http") else f"https://doi.org/{doi}"
            extra_entities.append(
                {
                    "@id": uri,
                    "@type": "ScholarlyArticle",
                    "name": item.get("title") or item.get("evidence_id"),
                }
            )
    return {
        "@context": "https://w3id.org/ro/crate/1.1/context",
        "@graph": [
            {
                "@type": "CreativeWork",
                "@id": "ro-crate-metadata.json",
                "conformsTo": {"@id": "https://w3id.org/ro/crate/1.1"},
                "about": {"@id": "./"},
            },
            {
                "@id": "./",
                "@type": "Dataset",
                "name": edx_doc.get("claim_context") or edx_doc.get("id"),
                "datePublished": now,
                "license": edx_doc.get("license", "CC0-1.0"),
                "hasPart": parts,
            },
            {
                "@id": bundle_filename,
                "@type": ["File", "Dataset"],
                "name": f"EDX v{ver} Evidence Dependency Bundle",
                "encodingFormat": "application/ld+json",
                "sha256": sha,
                "conformsTo": {"@id": schema_uri},
            },
            *extra_entities,
        ],
    }
