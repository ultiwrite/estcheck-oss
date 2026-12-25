# Evidence Dependency Exchange (EDX) — Open Specification v0.1.0

**Status:** Open Draft Specification (Apache-2.0, Copyright 2026 DWS Offshore Fund)  
**Disclaimer:** EDX v0.1 is an open, publicly reviewable specification and reference implementation published by EstCheck. It is **not** an accredited W3C, ISO, or industry-wide standard. Independent organizations may adopt or validate EDX bundles without installing EstCheck's Python stack.

---

## 1. Purpose & Minimal Extension Principle

Existing scholarly metadata standards excel at describing *individual* works and general provenance:

| Existing Standard | What It Already Solves | Gap Addressed by EDX v0.1 |
|---|---|---|
| **DOI / Crossref / DataCite** | Persistent article & dataset identifiers, citation links | Does not separate `OBSERVED` vs. `INFERRED` shared-cohort/benchmark dependency strength or distinguish social ties from evidentiary coupling. |
| **W3C PROV-O** | General provenance graph (`prov:Entity`, `prov:wasDerivedFrom`) | Lacks a compact, typed 17-class scientific dependency vocabulary, temporal `disclosed_year` leakage guards, and non-conflation rules. |
| **RO-Crate 1.1** | Research-object packaging (`ro-crate-metadata.json`) | Packages files & citations; EDX rides *inside* an RO-Crate as a typed `application/ld+json` evidence-dependency manifest. |
| **CSL-JSON / BibTeX / RIS** | Reference lists for manuscripts & systematic reviews | Flat bibliographies without shared foundation edges, uncertainty, or counterfactual resilience metadata. |

EDX v0.1 therefore **does not reinvent** persistent IDs, provenance graphs, or packaging: every EDX bundle is valid **JSON-LD 1.1** mapping onto **W3C PROV-O** and **Schema.org**, references persistent URIs (`DOI`, `ORCID`, `ROR`, `PMC`, `arXiv`), exports cleanly to **RO-Crate 1.1**, and adds only the minimal `edx:` vocabulary required for reproducible evidence-independence analysis.

---

## 2. Canonical Data Model

An EDX v0.1 document contains:

1. **Header & Epistemic Contract:** `@context`, `$schema`, `edx_version` (`0.1.x`), `id`, `created_at` (UTC ISO-8601), `epistemic_tier` (`PUBLISHED | VALIDATED | EXPLORATORY | NEGATIVE_RESULT | UNRESOLVED_HYPOTHESIS | CORRECTED`), and mandatory non-adjudicative invariants (`is_misconduct_determination: false`, `dependency_equated_with_invalidity: false`, `contextual_ties_non_sufficient: true`).
2. **`evidence_items` (`prov:Entity` / `schema:ScholarlyArticle`):** Stable `evidence_id`, optional `doi`, `pub_year`, `domain`, `study_type`, and temporally dated `is_retracted` / `retraction_year` / `is_corrected` / `correction_year` fields.
3. **`foundations` (`prov:Entity` / `edx:EvidenceFoundation`):** Underlying cohorts, datasets, clinical trials, benchmarks, pipelines, facilities, or foundational studies, with optional `canonical_uri` and `parent_foundation_id`.
4. **`relations` (`prov:Derivation` / `edx:DependencyRelation`):** Strictly typed across 17 canonical classes:
   - **Primary Epistemic Dependence (11):** `SHARED_DATASET`, `SHARED_COHORT`, `SHARED_EXPERIMENTAL_INFRASTRUCTURE`, `SHARED_ANALYTICAL_PIPELINE`, `REUSED_METHOD_ASSUMPTION`, `REUSED_BENCHMARK`, `SHARED_FOUNDATIONAL_REF`, `DERIVATIVE_EVIDENCE`, `CIRCULAR_SUPPORT`, `RETRACTION_DEPENDENCY`, `CORRECTION_DEPENDENCY`.
   - **Contextual Non-Sufficient Ties (3):** `SHARED_FUNDING`, `SHARED_INSTITUTIONAL_LINEAGE`, `SHARED_AUTHORSHIP`. *Must not be treated as establishing scientific dependence on their own.*
   - **Corroborative / Replication Relations (3):** `DIRECT_REPLICATION`, `CONCEPTUAL_REPLICATION`, `INDEPENDENT_CORROBORATION`.
   - Every relation carries `epistemic_status` (`OBSERVED | INFERRED | UNRESOLVED`), `dependency_strength ∈ [0, 1]`, `uncertainty ∈ [0, 1]`, `provenance`, optional `valid_from` / `valid_to` / `disclosed_year` (for hindsight-free `as_of_year` slicing).
5. **`retractions` & `corrections`:** Explicit audit lists of notices affecting items in the bundle.
6. **`integrity`:** Canonical UTF-8 sorted-keys compact JSON `content_sha256` digest plus optional `estcheck_ledger_commitment` (Ed25519 v2 + RFC 6962 Merkle proof) verifiable offline with zero server calls.

---

## 3. Independent Validation Without EstCheck

Any JSON Schema (Draft 2020-12) validator can validate an EDX bundle directly against `docs/edx/edx-v0.1.schema.json`. To verify the `integrity.content_sha256` digest independently in Python stdlib:

```python
import hashlib, json
doc = json.load(open("bundle.edx.json", encoding="utf-8"))
core = {k: v for k, v in doc.items() if k != "integrity"}
digest = hashlib.sha256(json.dumps(core, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()
assert digest == doc["integrity"]["content_sha256"]
```

Or via EstCheck CLI:

```bash
estcheck edx validate bundle.edx.json
estcheck edx to-ro-crate bundle.edx.json --out ro-crate-metadata.json
```

---

## 4. Versioning & Migration Policy

- **SemVer (`MAJOR.MINOR.PATCH`):** `0.1.x` is the initial public draft series.
- **Additive minor changes (`0.2.0`):** May add optional fields or new relation enum values while preserving backward compatibility for `0.1.x` readers.
- **Breaking changes (`1.0.0+`):** Must publish a new `$schema` URI (`v1.0.schema.json`), preserve all historical schemas immutably, and ship a deterministic migration command (`estcheck edx migrate`).
- **Immutability of signed bundles:** Corrections to a published bundle MUST be emitted as a new versioned bundle referencing the superseded `id` and `content_sha256` in `corrections` — never silently mutating signed historical artifacts.
