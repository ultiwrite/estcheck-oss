# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Evidence Dependency Exchange (EDX v0.1, v0.2 & v0.3) — Python Reference Implementation.

Built over RFC 8785 (JCS), JSON-LD 1.1, W3C PROV-O, CiTO (SPAR), DataCite/Crossref DOIs,
ORCID/ROR persistent identifiers, and RO-Crate 1.1.

Supports:
- Normative EDX v0.3.0 (strict RFC 8785 JCS canonicalization, ISO-8601 YYYY-MM-DD dates,
  typed foundation ancestry DAGs with cycle detection, CiTO predicate mapping, unified
  withdrawals, partial-identification missingness bounds, strict RFC 8259 JSON parsing,
  duplicate-key rejection, and resource-exhaustion ceilings).
- Full backward compatibility with EDX v0.1.0 and v0.2.0 bundles and lossless migrations.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from datetime import date, datetime, timezone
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
EDX_V03_SPEC_VERSION = "0.3.0"
EDX_SCHEMA_ID = "https://estcheck.com/schemas/edx/v0.1.schema.json"
EDX_V02_SCHEMA_ID = "https://estcheck.com/schemas/edx/v0.2.schema.json"
EDX_V03_SCHEMA_ID = "https://estcheck.com/schemas/edx/v0.3.schema.json"

DEFAULT_MAX_BYTES = 10 * 1024 * 1024  # 10 MiB
DEFAULT_MAX_DEPTH = 32
DEFAULT_MAX_NODES = 100_000
DEFAULT_MAX_RELATIONS = 250_000
DEFAULT_MAX_ANCESTRY_EDGES = 50_000

CUSTOM_REL_RE = re.compile(r"^[a-z][a-z0-9_-]{1,24}:[A-Z][A-Z0-9_]{1,48}$")
CITO_RE = re.compile(r"^cito:[a-zA-Z][a-zA-Z0-9_]{1,48}$")
SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
IDENT_BAD_RE = re.compile(r"[\s\x00-\x1f\x7f]")
ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
RFC3339_UTC_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,9}))?Z$")

VALID_COMPLETENESS = frozenset({"complete", "partial_snapshot", "delta_patch"})
VALID_EPISTEMIC_CATEGORIES = frozenset({"primary_epistemic", "contextual_non_sufficient", "corroboration"})
VALID_CONFLICT_TYPES = frozenset(
    {"epistemic_contradiction", "strength_divergence", "identity_ambiguity", "temporal_discrepancy"}
)
VALID_RESOLUTION_STATES = frozenset({"open_dispute", "superseded", "adjudicated"})
VALID_DERIVATION_KINDS = frozenset(
    {
        "item_subset",
        "reannotated_subset",
        "filtered_corpus",
        "partial_cohort_overlap",
        "shared_ontology_only",
        "shared_harness_only",
        "derived_summary",
    }
)
VALID_WITHDRAWAL_TYPES = frozenset({"retraction", "expression_of_concern", "correction", "author_withdrawal"})

EDX_JSONLD_CONTEXT = {
    "prov": "http://www.w3.org/ns/prov#",
    "schema": "https://schema.org/",
    "dcterms": "http://purl.org/dc/terms/",
    "cito": "http://purl.org/spar/cito/",
    "datacite": "http://purl.org/spar/datacite/",
    "edx": "https://estcheck.com/ns/edx/v0.3#",
    "id": "@id",
    "type": "@type",
    "evidence_items": "edx:evidenceItems",
    "foundations": "edx:foundations",
    "relations": "edx:dependencyRelations",
    "ancestry_edges": "edx:foundationAncestryEdges",
    "conflicts": "edx:reconciliationConflicts",
    "withdrawals": "edx:withdrawals",
    "missingness_bounds": "edx:missingnessBounds",
    "corrections": "edx:corrections",
    "retractions": "edx:retractions",
    "source_id": {"@id": "prov:entity", "@type": "@id"},
    "target_id": {"@id": "prov:wasDerivedFrom", "@type": "@id"},
    "provenance": "prov:wasAttributedTo",
    "created_at": "prov:generatedAtTime",
}


# ---------------------------------------------------------------------------
# Strict RFC 8785 (JCS) Serialization (ECMA-262 numbers + UTF-16 key order)
# ---------------------------------------------------------------------------


def format_rfc8785_number(val: int | float) -> str:
    """Exact RFC 8785 §3.2.2.3 / ECMA-262 Number::toString() serialization."""
    if isinstance(val, bool):
        raise TypeError("bool is not a JSON number")
    if isinstance(val, int) and abs(val) < (1 << 53):
        return str(val)
    f = float(val)
    if not math.isfinite(f):
        raise ValueError(f"Non-finite number not permitted in RFC 8785 JCS: {val!r}")
    if f == 0.0:
        return "0"
    sign = "-" if f < 0 else ""
    ax = abs(f)
    # repr(ax) in Python 3 produces the shortest IEEE-754 round-trip decimal representation.
    rep = repr(ax)
    if "e" in rep or "E" in rep:
        mant, exp_s = rep.lower().split("e")
        exp = int(exp_s)
    else:
        mant = rep
        exp = 0
    if "." in mant:
        int_part, frac_part = mant.split(".")
        raw_digits = int_part + frac_part
        # n = position of decimal point relative to start of significant digits
        # ax = 0.<digits> * 10^n
        first_nz = 0
        while first_nz < len(raw_digits) and raw_digits[first_nz] == "0":
            first_nz += 1
        digits = raw_digits[first_nz:].rstrip("0")
        n = len(int_part) - first_nz + exp
    else:
        digits = mant.rstrip("0")
        n = len(mant) + exp
    k = len(digits)
    if k <= n <= 21:
        body = digits + ("0" * (n - k))
    elif 0 < n <= 21:
        body = digits[:n] + "." + digits[n:]
    elif -6 < n <= 0:
        body = "0." + ("0" * (-n)) + digits
    else:
        e_val = n - 1
        e_sign = "+" if e_val >= 0 else ""
        if k == 1:
            body = f"{digits}e{e_sign}{e_val}"
        else:
            body = f"{digits[0]}.{digits[1:]}e{e_sign}{e_val}"
    return sign + body


def _escape_rfc8785_string(s: str) -> str:
    """RFC 8785 §3.2.2.2 string escaping preserving raw Unicode scalar values (no NFC mutation)."""
    out = ['"']
    for ch in s:
        cp = ord(ch)
        if 0xD800 <= cp <= 0xDFFF:
            raise ValueError(f"Lone UTF-16 surrogate U+{cp:04X} not permitted in UTF-8 JSON")
        if ch == '"':
            out.append('\\"')
        elif ch == "\\":
            out.append("\\\\")
        elif ch == "\b":
            out.append("\\b")
        elif ch == "\f":
            out.append("\\f")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif cp < 0x20:
            out.append(f"\\u{cp:04x}")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def _utf16_sort_key(k: str) -> bytes:
    """RFC 8785 §3.2.3 object property name sort key: UTF-16 code unit sequence."""
    return k.encode("utf-16-be")


def canonicalize_rfc8785(obj: Any) -> str:
    """Serialize a Python JSON-compatible value into strict RFC 8785 (JCS) text."""
    if obj is None:
        return "null"
    if isinstance(obj, bool):
        return "true" if obj else "false"
    if isinstance(obj, (int, float)):
        return format_rfc8785_number(obj)
    if isinstance(obj, str):
        return _escape_rfc8785_string(obj)
    if isinstance(obj, list):
        return "[" + ",".join(canonicalize_rfc8785(v) for v in obj) + "]"
    if isinstance(obj, dict):
        items = sorted(obj.items(), key=lambda kv: _utf16_sort_key(str(kv[0])))
        return "{" + ",".join(f"{_escape_rfc8785_string(str(k))}:{canonicalize_rfc8785(v)}" for k, v in items) + "}"
    raise TypeError(f"Unsupported value type in RFC 8785 JCS: {type(obj).__name__}")


def canonical_edx_payload_bytes(doc: dict[str, Any]) -> bytes:
    """Deterministic UTF-8 RFC 8785 (JCS) canonical JSON excluding the top-level `integrity` key."""
    core = {k: v for k, v in doc.items() if k != "integrity"}
    return canonicalize_rfc8785(core).encode("utf-8")


def compute_edx_content_sha256(doc: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_edx_payload_bytes(doc)).hexdigest()


# ---------------------------------------------------------------------------
# Strict Raw-JSON Scanner (Duplicate Keys, Depth Bomb, Surrogates, NaN/Inf)
# ---------------------------------------------------------------------------


def _scan_raw_json_limits(text: str, *, max_depth: int) -> str | None:
    """Fast linear scan enforcing max nesting depth before invoking recursive json.loads."""
    depth = 0
    in_str = False
    escaped = False
    for ch in text:
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "{[":
            depth += 1
            if depth > max_depth:
                return "RESOURCE_LIMIT_EXCEEDED"
        elif ch in "}]":
            depth -= 1
    return None


class _DuplicateKeyError(ValueError):
    pass


class _NonFiniteJsonError(ValueError):
    pass


def _strict_object_pairs_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for k, v in pairs:
        if k in obj:
            raise _DuplicateKeyError(f"Duplicate JSON object key: {k!r}")
        obj[k] = v
    return obj


def _reject_non_finite_constant(val: str) -> Any:
    raise _NonFiniteJsonError(f"Non-RFC8259 JSON constant rejected: {val!r}")


def _has_lone_surrogate(obj: Any) -> bool:
    if isinstance(obj, str):
        return any(0xD800 <= ord(c) <= 0xDFFF for c in obj)
    if isinstance(obj, list):
        return any(_has_lone_surrogate(x) for x in obj)
    if isinstance(obj, dict):
        return any(_has_lone_surrogate(k) or _has_lone_surrogate(v) for k, v in obj.items())
    return False


# ---------------------------------------------------------------------------
# Helpers: Semver, Identifiers, Calendar Dates, Cycle Detection
# ---------------------------------------------------------------------------


def _parse_semver(ver: str) -> tuple[int, int, int] | None:
    if not isinstance(ver, str):
        return None
    m = SEMVER_RE.match(ver)
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def _is_valid_identifier(val: Any) -> bool:
    return isinstance(val, str) and 1 <= len(val) <= 512 and IDENT_BAD_RE.search(val) is None


def _is_valid_iso_date(val: Any) -> bool:
    if not isinstance(val, str):
        return False
    m = ISO_DATE_RE.match(val)
    if not m:
        return False
    try:
        date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        return True
    except ValueError:
        return False


def _is_valid_rfc3339_utc(val: Any) -> bool:
    if not isinstance(val, str):
        return False
    m = RFC3339_UTC_RE.match(val)
    if not m:
        return False
    yr, mo, dy, hh, mm, ss = (int(m.group(i)) for i in range(1, 7))
    try:
        datetime(yr, mo, dy, hh, mm, ss, tzinfo=timezone.utc)
        return True
    except ValueError:
        return False


def _is_exact_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool) and abs(val) <= 9007199254740992


def _is_finite_unit_float(val: Any) -> bool:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return False
    f = float(val)
    return math.isfinite(f) and 0.0 <= f <= 1.0


def _detect_ancestry_cycle(edges: list[tuple[str, str]]) -> bool:
    adj: dict[str, list[str]] = {}
    nodes: set[str] = set()
    for child, parent in edges:
        if child == parent:
            return True
        adj.setdefault(child, []).append(parent)
        nodes.add(child)
        nodes.add(parent)
    color: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done
    for start in nodes:
        if color.get(start, 0) != 0:
            continue
        stack: list[tuple[str, int]] = [(start, 0)]
        color[start] = 1
        while stack:
            u, idx = stack[-1]
            nbrs = adj.get(u, ())
            if idx < len(nbrs):
                stack[-1] = (u, idx + 1)
                v = nbrs[idx]
                c = color.get(v, 0)
                if c == 1:
                    return True
                if c == 0:
                    color[v] = 1
                    stack.append((v, 0))
            else:
                color[u] = 2
                stack.pop()
    return False


# ---------------------------------------------------------------------------
# Export, Migration & Import
# ---------------------------------------------------------------------------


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
    ancestry_edges: list[dict[str, Any]] | None = None,
    withdrawals: list[dict[str, Any]] | None = None,
    missingness_bounds: dict[str, Any] | None = None,
    extensions: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Serialize an EvidenceIndependenceGraph into a portable EDX v0.1.0, v0.2.0, or v0.3.0 bundle."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    bid = bundle_id or f"urn:estcheck:edx:{graph.graph_id}"
    is_v03 = str(edx_version).startswith("0.3")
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
        if is_v02 or is_v03:
            entry["relation_id"] = f"rel:{idx:04d}"
            entry["observed_at"] = now
        rel_entries.append(entry)

    ctx = dict(EDX_JSONLD_CONTEXT)
    if is_v02:
        ctx["edx"] = "https://estcheck.com/ns/edx/v0.2#"
        for k in ("cito", "datacite", "ancestry_edges", "withdrawals", "missingness_bounds"):
            ctx.pop(k, None)
    elif not is_v03:
        ctx["edx"] = "https://estcheck.com/ns/edx/v0.1#"
        for k in ("cito", "datacite", "ancestry_edges", "withdrawals", "missingness_bounds", "conflicts"):
            ctx.pop(k, None)

    schema_id = EDX_V03_SCHEMA_ID if is_v03 else (EDX_V02_SCHEMA_ID if is_v02 else EDX_SCHEMA_ID)
    spec_ver = EDX_V03_SPEC_VERSION if is_v03 else (EDX_V02_SPEC_VERSION if is_v02 else EDX_SPEC_VERSION)

    bundle: dict[str, Any] = {
        "@context": ctx,
        "$schema": schema_id,
        "edx_version": spec_ver,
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
            if (is_v02 or is_v03)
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
    if is_v02 or is_v03:
        bundle["min_compatible_reader"] = "0.3.0" if is_v03 else "0.2.0"
        bundle["graph_completeness"] = graph_completeness
        if scope_boundary is not None:
            bundle["scope_boundary"] = scope_boundary
        if conflicts:
            bundle["conflicts"] = list(conflicts)
        if custom_relation_vocabularies:
            bundle["custom_relation_vocabularies"] = list(custom_relation_vocabularies)
        if extensions:
            bundle["extensions"] = dict(extensions)
    if is_v03:
        if ancestry_edges:
            bundle["ancestry_edges"] = list(ancestry_edges)
        if withdrawals:
            bundle["withdrawals"] = list(withdrawals)
        if missingness_bounds is not None:
            bundle["missingness_bounds"] = dict(missingness_bounds)

    if assessment is not None:
        bundle["assessment_summary"] = assessment

    digest = compute_edx_content_sha256(bundle)
    canon_name = "rfc8785-jcs" if is_v03 else ("edx-jcs-v1" if is_v02 else "utf8-sorted-keys-compact-jcs-numbers")
    bundle["integrity"] = {
        "canonicalization": canon_name,
        "content_sha256": digest,
        "estcheck_ledger_commitment": ledger_commitment,
    }
    return bundle


def export_edx_v02_bundle(graph: EvidenceIndependenceGraph, **kwargs: Any) -> dict[str, Any]:
    """Convenience wrapper emitting a normative EDX v0.2.0 bundle."""
    return export_edx_bundle(graph, edx_version=EDX_V02_SPEC_VERSION, **kwargs)


def export_edx_v03_bundle(graph: EvidenceIndependenceGraph, **kwargs: Any) -> dict[str, Any]:
    """Convenience wrapper emitting a normative EDX v0.3.0 bundle."""
    return export_edx_bundle(graph, edx_version=EDX_V03_SPEC_VERSION, **kwargs)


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
        "source_version": ver,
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


def migrate_to_v03(
    doc_src: dict[str, Any],
    *,
    graph_completeness: str | None = None,
    scope_boundary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Deterministically and losslessly migrate an EDX v0.1.x or v0.2.x bundle to EDX v0.3.0 (rfc8785-jcs)."""
    ver = str(doc_src.get("edx_version", ""))
    if not (ver.startswith("0.1.") or ver.startswith("0.2.")):
        raise ValueError(f"Expected EDX v0.1.x or v0.2.x input for v0.3 migration, got {ver!r}")
    src_val = validate_edx_bundle(doc_src)
    if not src_val["ok"]:
        raise ValueError(f"Cannot migrate invalid bundle: {src_val['errors']}")

    out = copy.deepcopy(doc_src)
    src_sha = (doc_src.get("integrity") or {}).get("content_sha256")
    out["$schema"] = EDX_V03_SCHEMA_ID
    out["edx_version"] = EDX_V03_SPEC_VERSION
    out["min_compatible_reader"] = "0.3.0"
    out["graph_completeness"] = graph_completeness or str(out.get("graph_completeness") or "partial_snapshot")
    if scope_boundary is not None:
        out["scope_boundary"] = scope_boundary
    if isinstance(out.get("@context"), dict):
        out["@context"]["edx"] = "https://estcheck.com/ns/edx/v0.3#"
        out["@context"]["cito"] = "http://purl.org/spar/cito/"
        out["@context"]["datacite"] = "http://purl.org/spar/datacite/"
        out["@context"]["ancestry_edges"] = "edx:foundationAncestryEdges"
        out["@context"]["withdrawals"] = "edx:withdrawals"
        out["@context"]["missingness_bounds"] = "edx:missingnessBounds"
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
        "source_version": ver,
        "migrated_from_version": ver,
        "source_sha256": src_sha,
        "migration_rule": "edx.to_v03.lossless.v1",
    }
    new_sha = compute_edx_content_sha256(out)
    out["integrity"] = {
        "canonicalization": "rfc8785-jcs",
        "content_sha256": new_sha,
        "estcheck_ledger_commitment": (doc_src.get("integrity") or {}).get("estcheck_ledger_commitment"),
    }
    return out


def import_edx_bundle(doc: dict[str, Any]) -> EvidenceIndependenceGraph:
    """Losslessly reconstruct an EvidenceIndependenceGraph from an EDX v0.1, v0.2, or v0.3 document."""
    ver = str(doc.get("edx_version", ""))
    if not (ver.startswith("0.1.") or ver.startswith("0.2.") or ver.startswith("0.3.")):
        raise ValueError(f"Unsupported edx_version {ver!r}; expected 0.1.x, 0.2.x, or 0.3.x")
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
                foundation_type=str(fn.get("foundation_type", "dataset")),
                label=str(fn.get("label", fn["foundation_id"])),
                canonical_uri=fn.get("canonical_uri"),
                parent_foundation_id=fn.get("parent_foundation_id"),
                metadata=dict(fn.get("metadata") or {}),
            )
        )

    # Preserve EDX v0.3 typed ancestry_edges on imported FoundationNodes & graph metadata
    from dataclasses import replace as _dc_replace

    anc_edges = doc.get("ancestry_edges")
    if isinstance(anc_edges, list) and anc_edges:
        for ae in anc_edges:
            if not isinstance(ae, dict):
                continue
            cid = str(ae.get("child_foundation_id") or "")
            pid = str(ae.get("parent_foundation_id") or "")
            if cid in g.foundations and pid in g.foundations:
                fn_node = g.foundations[cid]
                new_meta = dict(fn_node.metadata)
                new_meta.setdefault("ancestry_parents", []).append(
                    {
                        "parent_foundation_id": pid,
                        "derivation_kind": ae.get("derivation_kind"),
                        "overlap_weight": ae.get("overlap_weight"),
                    }
                )
                g.foundations[cid] = _dc_replace(
                    fn_node,
                    parent_foundation_id=fn_node.parent_foundation_id or pid,
                    metadata=new_meta,
                )

    # Preserve EDX v0.3 withdrawals onto imported EvidenceNodes
    withdrawals = doc.get("withdrawals")
    if isinstance(withdrawals, list):
        for wd in withdrawals:
            if not isinstance(wd, dict):
                continue
            tid = str(wd.get("target_id") or "")
            ntype = str(wd.get("notice_type") or "")
            disc = str(wd.get("disclosed_at") or "")
            yr = int(disc[:4]) if len(disc) >= 4 and disc[:4].isdigit() else None
            if tid in g.evidence:
                ev_node = g.evidence[tid]
                new_meta = dict(ev_node.metadata)
                new_meta.setdefault("withdrawals", []).append(dict(wd))
                is_ret = ev_node.is_retracted or (ntype in ("retraction", "author_withdrawal"))
                ret_yr = yr if (ntype in ("retraction", "author_withdrawal") and yr is not None) else ev_node.retraction_year
                is_cor = ev_node.is_corrected or (ntype == "correction")
                cor_yr = yr if (ntype == "correction" and yr is not None) else ev_node.correction_year
                g.evidence[tid] = _dc_replace(
                    ev_node,
                    is_retracted=is_ret,
                    retraction_year=ret_yr,
                    is_corrected=is_cor,
                    correction_year=cor_yr,
                    metadata=new_meta,
                )

    for rel in doc.get("relations", []):
        rt = str(rel["relation_type"])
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


# ---------------------------------------------------------------------------
# Strict Raw-Bytes & Parsed Validation (EDX v0.1, v0.2 & v0.3)
# ---------------------------------------------------------------------------


def validate_edx_bytes(
    raw: bytes | str,
    *,
    schema_path: Path | None = None,
    max_bytes: int = DEFAULT_MAX_BYTES,
    max_depth: int = DEFAULT_MAX_DEPTH,
    max_nodes: int = DEFAULT_MAX_NODES,
    max_relations: int = DEFAULT_MAX_RELATIONS,
    max_ancestry_edges: int = DEFAULT_MAX_ANCESTRY_EDGES,
) -> dict[str, Any]:
    """Validate raw UTF-8 JSON bytes against EDX v0.1/v0.2/v0.3 with strict RFC 8259 & DoS guards."""
    raw_bytes = raw.encode("utf-8", errors="surrogatepass") if isinstance(raw, str) else bytes(raw)
    if len(raw_bytes) > max_bytes:
        return {
            "ok": False,
            "error_codes": ["RESOURCE_LIMIT_EXCEEDED"],
            "errors": [f"[RESOURCE_LIMIT_EXCEEDED] Payload size {len(raw_bytes)} exceeds limit {max_bytes}"],
            "warnings": [],
            "content_sha256_verified": False,
        }
    try:
        text = raw_bytes.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        return {
            "ok": False,
            "error_codes": ["INVALID_JSON_SYNTAX"],
            "errors": [f"[INVALID_JSON_SYNTAX] Invalid UTF-8 encoding: {exc}"],
            "warnings": [],
            "content_sha256_verified": False,
        }

    limit_err = _scan_raw_json_limits(text, max_depth=max_depth)
    if limit_err:
        return {
            "ok": False,
            "error_codes": [limit_err],
            "errors": [f"[{limit_err}] JSON nesting depth exceeds limit {max_depth}"],
            "warnings": [],
            "content_sha256_verified": False,
        }

    def _strict_parse_float(raw: str) -> float:
        val = float(raw)
        if not math.isfinite(val):
            raise _NonFiniteJsonError(f"IEEE-754 non-finite float overflow rejected: {raw!r}")
        return val

    try:
        parsed = json.loads(
            text,
            object_pairs_hook=_strict_object_pairs_hook,
            parse_constant=_reject_non_finite_constant,
            parse_float=_strict_parse_float,
        )
    except _DuplicateKeyError as exc:
        return {
            "ok": False,
            "error_codes": ["DUPLICATE_JSON_KEY"],
            "errors": [f"[DUPLICATE_JSON_KEY] {exc}"],
            "warnings": [],
            "content_sha256_verified": False,
        }
    except (_NonFiniteJsonError, json.JSONDecodeError, ValueError) as exc:
        return {
            "ok": False,
            "error_codes": ["INVALID_JSON_SYNTAX"],
            "errors": [f"[INVALID_JSON_SYNTAX] Strict JSON parse failed: {exc}"],
            "warnings": [],
            "content_sha256_verified": False,
        }

    if _has_lone_surrogate(parsed):
        return {
            "ok": False,
            "error_codes": ["INVALID_JSON_SYNTAX"],
            "errors": ["[INVALID_JSON_SYNTAX] Unpaired UTF-16 surrogate code point rejected"],
            "warnings": [],
            "content_sha256_verified": False,
        }

    return validate_edx_bundle(
        parsed,
        schema_path=schema_path,
        max_nodes=max_nodes,
        max_relations=max_relations,
        max_ancestry_edges=max_ancestry_edges,
    )


def validate_edx_bundle(
    doc: Any,
    *,
    schema_path: Path | None = None,
    max_nodes: int = DEFAULT_MAX_NODES,
    max_relations: int = DEFAULT_MAX_RELATIONS,
    max_ancestry_edges: int = DEFAULT_MAX_ANCESTRY_EDGES,
) -> dict[str, Any]:
    """Validate an EDX v0.1, v0.2, or v0.3 document with 24 normative error codes & RFC 8785 JCS SHA-256."""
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

    ver_str = doc.get("edx_version") if isinstance(doc.get("edx_version"), str) else ""
    parsed_ver = _parse_semver(ver_str)
    is_v01 = bool(parsed_ver and parsed_ver[0] == 0 and parsed_ver[1] == 1)
    is_v02 = bool(parsed_ver and parsed_ver[0] == 0 and parsed_ver[1] == 2)
    is_v03 = bool(parsed_ver and parsed_ver[0] == 0 and parsed_ver[1] == 3)
    is_v02_plus = is_v02 or is_v03

    if not (is_v01 or is_v02 or is_v03):
        _err("UNSUPPORTED_VERSION", f"Unsupported edx_version {ver_str!r}; expected 0.1.x, 0.2.x, or 0.3.x")

    # Version negotiation for v0.2+
    if is_v02_plus or "min_compatible_reader" in doc:
        min_r = _parse_semver(doc.get("min_compatible_reader"))
        if min_r is None:
            _err("MISSING_REQUIRED_FIELD", "Missing or malformed min_compatible_reader")
        elif min_r > (0, 3, 999) or (parsed_ver is not None and min_r > parsed_ver):
            _err(
                "UNSUPPORTED_VERSION",
                f"min_compatible_reader {doc.get('min_compatible_reader')!r} exceeds reader 0.3.x or bundle edx_version {ver_str!r}",
            )

    # Required fields
    req_fields = ["edx_version", "id", "created_at", "evidence_items", "foundations", "relations", "integrity"]
    if is_v02_plus:
        req_fields.extend(["min_compatible_reader", "graph_completeness", "epistemic_contract"])
    for req in req_fields:
        if req not in doc or doc[req] is None:
            _err("MISSING_REQUIRED_FIELD", f"Missing required field: {req}")

    # Root identifier & created_at validation
    if "id" in doc and doc["id"] is not None:
        if not isinstance(doc["id"], str) or not doc["id"]:
            _err("MISSING_REQUIRED_FIELD", "id must be a non-empty string")
        elif not _is_valid_identifier(doc["id"]):
            _err("INVALID_IDENTIFIER", f"Invalid root id: {doc['id']!r}")
    if "created_at" in doc and doc["created_at"] is not None:
        if not _is_valid_rfc3339_utc(doc["created_at"]):
            _err("INVALID_TEMPORAL_RANGE", f"Invalid RFC 3339 UTC created_at: {doc['created_at']!r}")

    if is_v02_plus and doc.get("graph_completeness") not in VALID_COMPLETENESS:
        _err("INVALID_COMPLETENESS", f"Invalid graph_completeness: {doc.get('graph_completeness')!r}")

    # Resource bounds on collection lengths
    raw_ev = doc.get("evidence_items")
    raw_fn = doc.get("foundations")
    raw_rel = doc.get("relations")
    raw_anc = doc.get("ancestry_edges")
    if isinstance(raw_ev, list) and isinstance(raw_fn, list) and (len(raw_ev) + len(raw_fn) > max_nodes):
        _err("RESOURCE_LIMIT_EXCEEDED", f"Node count {len(raw_ev) + len(raw_fn)} exceeds limit {max_nodes}")
    if isinstance(raw_rel, list) and len(raw_rel) > max_relations:
        _err("RESOURCE_LIMIT_EXCEEDED", f"Relation count {len(raw_rel)} exceeds limit {max_relations}")
    if isinstance(raw_anc, list) and len(raw_anc) > max_ancestry_edges:
        _err("RESOURCE_LIMIT_EXCEEDED", f"Ancestry edge count {len(raw_anc)} exceeds limit {max_ancestry_edges}")

    # Type checks on core arrays
    if "evidence_items" in doc and doc["evidence_items"] is not None and not isinstance(raw_ev, list):
        _err("MISSING_REQUIRED_FIELD", "evidence_items must be an array")
        raw_ev = []
    if "foundations" in doc and doc["foundations"] is not None and not isinstance(raw_fn, list):
        _err("MISSING_REQUIRED_FIELD", "foundations must be an array")
        raw_fn = []
    if "relations" in doc and doc["relations"] is not None and not isinstance(raw_rel, list):
        _err("MISSING_REQUIRED_FIELD", "relations must be an array")
        raw_rel = []

    # Epistemic non-conflation contract check
    contract = doc.get("epistemic_contract")
    if is_v02_plus or contract is not None:
        if not isinstance(contract, dict):
            _err("INVALID_CONTRACT", "epistemic_contract must be an object")
        else:
            if contract.get("contextual_ties_non_sufficient") is not True:
                _err("INVALID_CONTRACT", "epistemic_contract.contextual_ties_non_sufficient must be true")
            if contract.get("is_misconduct_determination") is not False:
                _err("INVALID_CONTRACT", "epistemic_contract.is_misconduct_determination must be false")
            if contract.get("dependency_equated_with_invalidity") is not False:
                _err("INVALID_CONTRACT", "epistemic_contract.dependency_equated_with_invalidity must be false")
            if is_v02_plus and contract.get("is_universal_truth_score") is not False:
                _err("INVALID_CONTRACT", "epistemic_contract.is_universal_truth_score must be false")

    # Optional JSON Schema validation when jsonschema is installed
    schema_checked = False
    if is_v01 or is_v02 or is_v03:
        default_schema = "edx-v0.3.schema.json" if is_v03 else ("edx-v0.2.schema.json" if is_v02 else "edx-v0.1.schema.json")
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

    # Custom relation vocabularies (strictly check array type; never crash on int/str!)
    custom_vocab: dict[str, str] = {}
    raw_cv = doc.get("custom_relation_vocabularies")
    if raw_cv is not None:
        if not isinstance(raw_cv, list):
            _err("INVALID_CUSTOM_VOCAB", "custom_relation_vocabularies must be an array")
        else:
            for idx, cv in enumerate(raw_cv):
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

    # Evidence items & foundations uniqueness + identifier hygiene
    ev_ids: set[str] = set()
    for i, x in enumerate(raw_ev or []):
        if not isinstance(x, dict) or not isinstance(x.get("evidence_id"), str) or not x["evidence_id"]:
            _err("MISSING_REQUIRED_FIELD", f"evidence_items[{i}].evidence_id must be a non-empty string")
            continue
        eid = x["evidence_id"]
        if not _is_valid_identifier(eid):
            _err("INVALID_IDENTIFIER", f"Invalid evidence_id: {eid!r}")
        if eid in ev_ids:
            _err("DUPLICATE_ID", f"Duplicate evidence_id: {eid!r}")
        ev_ids.add(eid)
        if x.get("pub_date") is not None and not _is_valid_iso_date(x.get("pub_date")):
            _err("INVALID_TEMPORAL_RANGE", f"evidence_items[{i}].pub_date invalid ISO date: {x.get('pub_date')!r}")
        if x.get("pub_year") is not None and not _is_exact_int(x.get("pub_year")):
            _err("INVALID_TEMPORAL_RANGE", f"evidence_items[{i}].pub_year must be an exact safe integer: {x.get('pub_year')!r}")

    fn_ids: set[str] = set()
    pfid_pairs: list[tuple[str, str]] = []
    for i, x in enumerate(raw_fn or []):
        if not isinstance(x, dict) or not isinstance(x.get("foundation_id"), str) or not x["foundation_id"]:
            _err("MISSING_REQUIRED_FIELD", f"foundations[{i}].foundation_id must be a non-empty string")
            continue
        fid = x["foundation_id"]
        if not _is_valid_identifier(fid):
            _err("INVALID_IDENTIFIER", f"Invalid foundation_id: {fid!r}")
        if fid in fn_ids:
            _err("DUPLICATE_ID", f"Duplicate foundation_id: {fid!r}")
        fn_ids.add(fid)
        pfid = x.get("parent_foundation_id")
        if isinstance(pfid, str) and pfid:
            pfid_pairs.append((fid, pfid))

    # Cross-namespace isolation in v0.3+
    if is_v03:
        collisions = ev_ids & fn_ids
        for col_id in sorted(collisions):
            _err("NODE_NAMESPACE_COLLISION", f"ID {col_id!r} appears in both evidence_items and foundations")

    known_ids = ev_ids | fn_ids
    rel_ids: set[str] = set()
    allowed_relations = set(AXIOMA_RELATION_TYPES) | set(custom_vocab.keys())

    for i, rel in enumerate(raw_rel or []):
        if not isinstance(rel, dict):
            _err("MISSING_REQUIRED_FIELD", f"relations[{i}] must be an object")
            continue
        rid = rel.get("relation_id")
        if rid is not None:
            if not isinstance(rid, str) or not rid:
                _err("MISSING_REQUIRED_FIELD", f"relations[{i}].relation_id must be non-empty string")
            elif not _is_valid_identifier(rid):
                _err("INVALID_IDENTIFIER", f"relations[{i}].relation_id invalid: {rid!r}")
            elif rid in rel_ids:
                _err("DUPLICATE_ID", f"Duplicate relation_id: {rid!r}")
            else:
                rel_ids.add(rid)

        rt = rel.get("relation_type")
        if rt not in allowed_relations:
            _err("INVALID_RELATION_TYPE", f"relations[{i}].relation_type invalid: {rt!r}")

        is_ctx_custom = custom_vocab.get(str(rt)) == "contextual_non_sufficient"
        if (rt in CONTEXTUAL_NON_SUFFICIENT_TYPES or is_ctx_custom) and (
            rel.get("is_primary_epistemic") is True or rel.get("epistemic_category") == "primary_epistemic"
        ):
            _err("INVALID_CONTRACT", f"relations[{i}] contextual relation {rt!r} cannot be marked primary_epistemic")

        cito = rel.get("cito_predicate")
        if cito is not None and (not isinstance(cito, str) or not CITO_RE.match(cito)):
            _err("INVALID_CITO_PREDICATE", f"relations[{i}].cito_predicate invalid: {cito!r}")

        st = rel.get("epistemic_status")
        if st not in EPISTEMIC_OBSERVATION_STATES:
            _err("INVALID_EPISTEMIC_STATUS", f"relations[{i}].epistemic_status invalid: {st!r}")

        for fld in ("dependency_strength", "uncertainty"):
            val = rel.get(fld)
            if not _is_finite_unit_float(val):
                _err("INVALID_RANGE", f"relations[{i}].{fld} must be finite number in [0, 1], got {val!r}")

        ci = rel.get("confidence_interval")
        if ci is not None:
            if (
                not isinstance(ci, list)
                or len(ci) != 2
                or not _is_finite_unit_float(ci[0])
                or not _is_finite_unit_float(ci[1])
                or float(ci[0]) > float(ci[1])
            ):
                _err("INVALID_RANGE", f"relations[{i}].confidence_interval must be [lo, hi] with 0 <= lo <= hi <= 1")

        if rel.get("source_id") not in known_ids:
            _err("DANGLING_REFERENCE", f"relations[{i}].source_id {rel.get('source_id')!r} not found")
        if rel.get("target_id") not in known_ids:
            _err("DANGLING_REFERENCE", f"relations[{i}].target_id {rel.get('target_id')!r} not found")

        # Strict integer year & ISO date checks (explicitly rejecting bools & floats!)
        vf, vt, dy = rel.get("valid_from"), rel.get("valid_to"), rel.get("disclosed_year")
        if vf is not None and not _is_exact_int(vf):
            _err("INVALID_TEMPORAL_RANGE", f"relations[{i}].valid_from must be exact integer, got {vf!r}")
        if vt is not None and not _is_exact_int(vt):
            _err("INVALID_TEMPORAL_RANGE", f"relations[{i}].valid_to must be exact integer, got {vt!r}")
        if dy is not None and not _is_exact_int(dy):
            _err("INVALID_TEMPORAL_RANGE", f"relations[{i}].disclosed_year must be exact integer, got {dy!r}")
        if _is_exact_int(vf) and _is_exact_int(vt) and vf > vt:
            _err("INVALID_TEMPORAL_RANGE", f"relations[{i}] valid_from={vf} > valid_to={vt}")

        vfd, vtd, da = rel.get("valid_from_date"), rel.get("valid_to_date"), rel.get("disclosed_at")
        if vfd is not None and not _is_valid_iso_date(vfd):
            _err("INVALID_TEMPORAL_RANGE", f"relations[{i}].valid_from_date invalid ISO date: {vfd!r}")
        if vtd is not None and not _is_valid_iso_date(vtd):
            _err("INVALID_TEMPORAL_RANGE", f"relations[{i}].valid_to_date invalid ISO date: {vtd!r}")
        if da is not None and not _is_valid_iso_date(da):
            _err("INVALID_TEMPORAL_RANGE", f"relations[{i}].disclosed_at invalid ISO date: {da!r}")
        if _is_valid_iso_date(vfd) and _is_valid_iso_date(vtd) and vfd > vtd:
            _err("INVALID_TEMPORAL_RANGE", f"relations[{i}] valid_from_date={vfd} > valid_to_date={vtd}")

        obs_at = rel.get("observed_at")
        if obs_at is not None and not _is_valid_rfc3339_utc(obs_at):
            _err("INVALID_TEMPORAL_RANGE", f"relations[{i}].observed_at invalid RFC 3339 UTC: {obs_at!r}")

    # Foundation ancestry DAG validation (ancestry_edges[] + foundations[].parent_foundation_id)
    anc_pairs: list[tuple[str, str]] = [(c, p) for c, p in pfid_pairs if c in fn_ids and p in fn_ids]
    if raw_anc is not None:
        if not isinstance(raw_anc, list):
            _err("INVALID_ANCESTRY_EDGE", "ancestry_edges must be an array")
        else:
            edge_ids: set[str] = set()
            for i, ae in enumerate(raw_anc):
                if not isinstance(ae, dict):
                    _err("INVALID_ANCESTRY_EDGE", f"ancestry_edges[{i}] must be an object")
                    continue
                eid = ae.get("edge_id")
                if eid is not None:
                    if not _is_valid_identifier(eid):
                        _err("INVALID_IDENTIFIER", f"ancestry_edges[{i}].edge_id invalid: {eid!r}")
                    elif eid in edge_ids:
                        _err("DUPLICATE_ID", f"Duplicate ancestry edge_id: {eid!r}")
                    else:
                        edge_ids.add(eid)
                cid = ae.get("child_foundation_id")
                pid = ae.get("parent_foundation_id")
                if cid not in fn_ids:
                    _err("DANGLING_REFERENCE", f"ancestry_edges[{i}].child_foundation_id {cid!r} not in foundations")
                if pid not in fn_ids:
                    _err("DANGLING_REFERENCE", f"ancestry_edges[{i}].parent_foundation_id {pid!r} not in foundations")
                dk = ae.get("derivation_kind")
                if dk not in VALID_DERIVATION_KINDS:
                    _err("INVALID_ANCESTRY_EDGE", f"ancestry_edges[{i}].derivation_kind invalid: {dk!r}")
                ow = ae.get("overlap_weight")
                if not _is_finite_unit_float(ow):
                    _err("INVALID_ANCESTRY_EDGE", f"ancestry_edges[{i}].overlap_weight must be in [0, 1], got {ow!r}")
                if ae.get("observed_at") is not None and not _is_valid_rfc3339_utc(ae.get("observed_at")):
                    _err("INVALID_TEMPORAL_RANGE", f"ancestry_edges[{i}].observed_at invalid RFC 3339 UTC")
                if isinstance(cid, str) and isinstance(pid, str) and cid in fn_ids and pid in fn_ids:
                    anc_pairs.append((cid, pid))
    if anc_pairs and _detect_ancestry_cycle(anc_pairs):
        _err("CYCLIC_ANCESTRY", "Directed cycle detected in foundation ancestry DAG")

    # Conflicts validation (strict array check + >= 2 DISTINCT relation_ids!)
    raw_conf = doc.get("conflicts")
    conflict_count_val = 0
    if raw_conf is not None:
        if not isinstance(raw_conf, list):
            _err("INVALID_CONFLICT", "conflicts must be an array")
        else:
            conflict_count_val = len(raw_conf)
            for i, conf in enumerate(raw_conf):
                if not isinstance(conf, dict):
                    _err("INVALID_CONFLICT", f"conflicts[{i}] must be an object")
                    continue
                c_rids = conf.get("relation_ids")
                if not isinstance(c_rids, list) or len(c_rids) < 2 or len({str(x) for x in c_rids}) < 2:
                    _err("INVALID_CONFLICT", f"conflicts[{i}].relation_ids must contain >= 2 distinct relation_ids")
                else:
                    for crid in c_rids:
                        if crid not in rel_ids:
                            _err("DANGLING_REFERENCE", f"conflicts[{i}] references unknown relation_id {crid!r}")
                if conf.get("conflict_type") not in VALID_CONFLICT_TYPES:
                    _err("INVALID_CONFLICT", f"conflicts[{i}].conflict_type invalid: {conf.get('conflict_type')!r}")
                if conf.get("resolution_state") not in VALID_RESOLUTION_STATES:
                    _err("INVALID_CONFLICT", f"conflicts[{i}].resolution_state invalid: {conf.get('resolution_state')!r}")

    # Withdrawals validation (v0.3)
    raw_wd = doc.get("withdrawals")
    if raw_wd is not None:
        if not isinstance(raw_wd, list):
            _err("INVALID_WITHDRAWAL", "withdrawals must be an array")
        else:
            for i, wd in enumerate(raw_wd):
                if not isinstance(wd, dict):
                    _err("INVALID_WITHDRAWAL", f"withdrawals[{i}] must be an object")
                    continue
                tid = wd.get("target_id")
                if tid not in known_ids:
                    _err("DANGLING_REFERENCE", f"withdrawals[{i}].target_id {tid!r} not found")
                if wd.get("notice_type") not in VALID_WITHDRAWAL_TYPES:
                    _err("INVALID_WITHDRAWAL", f"withdrawals[{i}].notice_type invalid: {wd.get('notice_type')!r}")
                if not _is_valid_iso_date(wd.get("disclosed_at")):
                    _err("INVALID_WITHDRAWAL", f"withdrawals[{i}].disclosed_at must be valid YYYY-MM-DD")

    # Partial-identification missingness_bounds validation (v0.3)
    mb = doc.get("missingness_bounds")
    if mb is not None:
        if not isinstance(mb, dict):
            _err("INVALID_MISSINGNESS_BOUNDS", "missingness_bounds must be an object")
        else:
            uec = mb.get("unresolved_evidence_count")
            if uec is not None and (not _is_exact_int(uec) or uec < 0):
                _err("INVALID_MISSINGNESS_BOUNDS", "unresolved_evidence_count must be integer >= 0")
            for uf in ("unobserved_edge_rate_upper", "mnar_delta"):
                if mb.get(uf) is not None and not _is_finite_unit_float(mb.get(uf)):
                    _err("INVALID_MISSINGNESS_BOUNDS", f"missingness_bounds.{uf} must lie in [0, 1]")
            edi = mb.get("effective_diversity_interval")
            if edi is not None:
                if (
                    not isinstance(edi, list)
                    or len(edi) != 2
                    or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)) or float(v) < 0.0 for v in edi)
                    or float(edi[0]) > float(edi[1])
                ):
                    _err("INVALID_MISSINGNESS_BOUNDS", "effective_diversity_interval must be [lo, hi] with 0 <= lo <= hi")

    # Integrity verification (strict RFC 8785 JCS)
    integ = doc.get("integrity")
    if is_v03 and isinstance(integ, dict) and integ.get("canonicalization") != "rfc8785-jcs":
        _err("INTEGRITY_MISMATCH", f"EDX v0.3 requires integrity.canonicalization == 'rfc8785-jcs', got {integ.get('canonicalization')!r}")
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
        "relation_count": len(raw_rel or []),
        "ancestry_edge_count": len(raw_anc) if isinstance(raw_anc, list) else 0,
        "conflict_count": conflict_count_val,
        "withdrawal_count": len(raw_wd) if isinstance(raw_wd, list) else 0,
        "custom_vocab_count": len(custom_vocab),
        "error_codes": sorted(error_codes),
        "errors": errors,
        "warnings": warnings,
    }


def export_ro_crate_metadata(edx_doc: dict[str, Any], *, bundle_filename: str = "evidence_dependency.edx.json") -> dict[str, Any]:
    """Generate a valid RO-Crate 1.1 metadata descriptor wrapping an EDX v0.1, v0.2, or v0.3 bundle."""
    now = edx_doc.get("created_at") or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    sha = (edx_doc.get("integrity") or {}).get("content_sha256", "")
    ver = str(edx_doc.get("edx_version") or EDX_V03_SPEC_VERSION)
    schema_uri = EDX_V03_SCHEMA_ID if ver.startswith("0.3") else (EDX_V02_SCHEMA_ID if ver.startswith("0.2") else EDX_SCHEMA_ID)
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


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print(json.dumps({"ok": False, "error_codes": ["PARSE_ERROR"], "errors": ["Usage: python -m estcheck.aletheia.edx <file>"]}))
        raise SystemExit(1)
    res = validate_edx_bytes(Path(sys.argv[1]).read_bytes())
    print(json.dumps(res))
    raise SystemExit(0 if res.get("ok") else 1)

