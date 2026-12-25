# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Evidence Dependency Exchange (EDX v0.1) — Lightweight Open Interoperability Reference Implementation.

Built over JSON-LD 1.1, W3C PROV-O, DOI/ORCID/ROR persistent identifiers, and RO-Crate 1.1.
Enables independent organizations to exchange, validate, and cryptographically verify
typed evidence-dependency graphs without adopting EstCheck's full Python stack.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from estcheck.aletheia.axioma import (
    AXIOMA_RELATION_TYPES,
    EPISTEMIC_OBSERVATION_STATES,
)
from estcheck.aletheia.axioma.model import (
    DependencyRelation,
    EvidenceIndependenceGraph,
    EvidenceNode,
    FoundationNode,
)

EDX_SPEC_VERSION = "0.1.0"
EDX_SCHEMA_ID = "https://estcheck.com/schemas/edx/v0.1.schema.json"
EDX_JSONLD_CONTEXT = {
    "prov": "http://www.w3.org/ns/prov#",
    "schema": "https://schema.org/",
    "dcterms": "http://purl.org/dc/terms/",
    "edx": "https://estcheck.com/ns/edx/v0.1#",
    "id": "@id",
    "type": "@type",
    "evidence_items": "edx:evidenceItems",
    "foundations": "edx:foundations",
    "relations": "edx:dependencyRelations",
    "corrections": "edx:corrections",
    "retractions": "edx:retractions",
    "source_id": {"@id": "prov:entity", "@type": "@id"},
    "target_id": {"@id": "prov:wasDerivedFrom", "@type": "@id"},
    "provenance": "prov:wasAttributedTo",
    "created_at": "prov:generatedAtTime",
}


def _normalize_jcs_numbers(obj: Any) -> Any:
    """Normalize integral floats (1.0 -> 1, 0.0 -> 0) so Python and JS/WebCrypto match byte-for-byte."""
    if isinstance(obj, bool) or obj is None:
        return obj
    if isinstance(obj, float):
        if obj.is_integer():
            return int(obj)
        return obj
    if isinstance(obj, dict):
        return {k: _normalize_jcs_numbers(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_normalize_jcs_numbers(v) for v in obj]
    return obj


def canonical_edx_payload_bytes(doc: dict[str, Any]) -> bytes:
    """Deterministic UTF-8 canonical JSON of the EDX payload (excluding integrity envelope)."""
    core = _normalize_jcs_numbers({k: v for k, v in doc.items() if k != "integrity"})
    return json.dumps(core, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def compute_edx_content_sha256(doc: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_edx_payload_bytes(doc)).hexdigest()


def export_edx_bundle(
    graph: EvidenceIndependenceGraph,
    *,
    bundle_id: str | None = None,
    assessment: dict[str, Any] | None = None,
    corrections: list[dict[str, Any]] | None = None,
    ledger_commitment: dict[str, Any] | None = None,
    epistemic_tier: str = "EXPLORATORY",
    license_spdx: str = "CC0-1.0",
) -> dict[str, Any]:
    """Serialize an EvidenceIndependenceGraph into a self-contained, portable EDX v0.1 bundle."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    bid = bundle_id or f"urn:estcheck:edx:{graph.graph_id}"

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

    bundle: dict[str, Any] = {
        "@context": EDX_JSONLD_CONTEXT,
        "$schema": EDX_SCHEMA_ID,
        "edx_version": EDX_SPEC_VERSION,
        "id": bid,
        "type": ["prov:Bundle", "edx:EvidenceDependencyBundle"],
        "created_at": now,
        "license": license_spdx,
        "epistemic_tier": epistemic_tier,
        "claim_context": graph.claim_context,
        "epistemic_contract": {
            "is_misconduct_determination": False,
            "dependency_equated_with_invalidity": False,
            "contextual_ties_non_sufficient": True,
        },
        "evidence_items": [
            {
                "type": ["prov:Entity", "schema:ScholarlyArticle"],
                **en.to_dict(),
            }
            for en in sorted(graph.evidence.values(), key=lambda x: x.evidence_id)
        ],
        "foundations": [
            {
                "type": ["prov:Entity", "edx:EvidenceFoundation"],
                **fn.to_dict(),
            }
            for fn in sorted(graph.foundations.values(), key=lambda x: x.foundation_id)
        ],
        "relations": [
            {
                "type": ["prov:Derivation", "edx:DependencyRelation"],
                **rel.to_dict(),
            }
            for rel in graph.relations
        ],
        "retractions": retractions,
        "corrections": corr_list,
    }
    if assessment is not None:
        bundle["assessment_summary"] = assessment

    digest = compute_edx_content_sha256(bundle)
    bundle["integrity"] = {
        "canonicalization": "utf8-sorted-keys-compact-jcs-numbers",
        "content_sha256": digest,
        "estcheck_ledger_commitment": ledger_commitment,
    }
    return bundle


def import_edx_bundle(doc: dict[str, Any]) -> EvidenceIndependenceGraph:
    """Losslessly reconstruct an EvidenceIndependenceGraph from an EDX v0.1 JSON document."""
    ver = str(doc.get("edx_version", ""))
    if not ver.startswith("0.1"):
        raise ValueError(f"Unsupported edx_version {ver!r}; expected 0.1.x")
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
        g.add_relation(
            DependencyRelation(
                source_id=str(rel["source_id"]),
                target_id=str(rel["target_id"]),
                relation_type=str(rel["relation_type"]),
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


def validate_edx_bundle(doc: dict[str, Any], *, schema_path: Path | None = None) -> dict[str, Any]:
    """Validate an EDX v0.1 document against JSON Schema (if jsonschema installed) + semantic invariants."""
    errors: list[str] = []
    warnings: list[str] = []

    if not isinstance(doc, dict):
        return {"ok": False, "errors": ["Root document must be a JSON object"], "warnings": []}

    # Optional JSON Schema validation when jsonschema is available
    sp = schema_path or (Path(__file__).resolve().parents[2] / "docs" / "edx" / "edx-v0.1.schema.json")
    schema_checked = False
    if sp.exists():
        try:
            import jsonschema  # type: ignore

            schema = json.loads(sp.read_text(encoding="utf-8"))
            jsonschema.validate(instance=doc, schema=schema)
            schema_checked = True
        except ImportError:
            warnings.append("jsonschema package not installed; ran built-in semantic validation only.")
        except Exception as exc:
            errors.append(f"JSON Schema validation failed: {exc}")

    # Semantic & referential checks (zero external dependencies)
    for req in ("edx_version", "id", "created_at", "evidence_items", "foundations", "relations", "integrity"):
        if req not in doc:
            errors.append(f"Missing required field: {req}")

    ver = str(doc.get("edx_version", ""))
    if not ver.startswith("0.1."):
        errors.append(f"Unsupported edx_version {ver!r}; expected 0.1.x")

    ev_ids = {str(x.get("evidence_id")) for x in doc.get("evidence_items", []) if isinstance(x, dict) and x.get("evidence_id")}
    fn_ids = {str(x.get("foundation_id")) for x in doc.get("foundations", []) if isinstance(x, dict) and x.get("foundation_id")}
    known_ids = ev_ids | fn_ids

    for i, rel in enumerate(doc.get("relations", [])):
        if not isinstance(rel, dict):
            errors.append(f"relations[{i}] must be an object")
            continue
        rt = rel.get("relation_type")
        if rt not in AXIOMA_RELATION_TYPES:
            errors.append(f"relations[{i}].relation_type invalid: {rt!r}")
        st = rel.get("epistemic_status")
        if st not in EPISTEMIC_OBSERVATION_STATES:
            errors.append(f"relations[{i}].epistemic_status invalid: {st!r}")
        for fld in ("dependency_strength", "uncertainty"):
            val = rel.get(fld)
            if not isinstance(val, (int, float)) or not (0.0 <= float(val) <= 1.0):
                errors.append(f"relations[{i}].{fld} must be a number in [0, 1], got {val!r}")
        if rel.get("source_id") not in known_ids:
            errors.append(f"relations[{i}].source_id {rel.get('source_id')!r} not found in evidence_items/foundations")
        if rel.get("target_id") not in known_ids:
            errors.append(f"relations[{i}].target_id {rel.get('target_id')!r} not found in evidence_items/foundations")
        vf, vt = rel.get("valid_from"), rel.get("valid_to")
        if vf is not None and vt is not None and int(vf) > int(vt):
            errors.append(f"relations[{i}] has valid_from ({vf}) > valid_to ({vt})")

    # Verify content SHA-256 integrity envelope
    integ = doc.get("integrity") or {}
    expected_sha = integ.get("content_sha256")
    computed_sha = compute_edx_content_sha256(doc)
    digest_ok = bool(expected_sha) and (expected_sha == computed_sha)
    if not digest_ok:
        errors.append(f"Integrity content_sha256 mismatch: expected {expected_sha!r}, computed {computed_sha!r}")

    return {
        "ok": len(errors) == 0,
        "edx_version": ver,
        "schema_validated": schema_checked,
        "content_sha256_verified": digest_ok,
        "evidence_count": len(ev_ids),
        "foundation_count": len(fn_ids),
        "relation_count": len(doc.get("relations", [])),
        "errors": errors,
        "warnings": warnings,
    }


def export_ro_crate_metadata(edx_doc: dict[str, Any], *, bundle_filename: str = "evidence_dependency.edx.json") -> dict[str, Any]:
    """Generate a valid RO-Crate 1.1 metadata descriptor wrapping an EDX v0.1 bundle."""
    now = edx_doc.get("created_at") or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    sha = (edx_doc.get("integrity") or {}).get("content_sha256", "")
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
                "name": f"EDX v{EDX_SPEC_VERSION} Evidence Dependency Bundle",
                "encodingFormat": "application/ld+json",
                "sha256": sha,
                "conformsTo": {"@id": EDX_SCHEMA_ID},
            },
            *extra_entities,
        ],
    }
