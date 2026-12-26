# Evidence Dependency Exchange (`EDX v0.3.0`) — Normative Open Specification

**Status:** Open Specification (Draft `0.3.0`, Apache-2.0 · Copyright 2026 DWS Offshore Fund)  
**Canonical Schema URI:** `https://estcheck.com/schemas/edx/v0.3.schema.json`  
**Backward Compatibility:** Supports reading `0.1.x`, `0.2.x`, and `0.3.x` bundles with deterministic lossless migration (`0.1 / 0.2 → 0.3`).  
**Non-Endorsement Notice:** EDX is an open technical specification published under the Apache License 2.0. It is **not** endorsed by, affiliated with, or ratified by W3C, IETF, ISO, Crossref, DataCite, ORCID, SPAR Ontologies (CiTO), or the RO-Crate Community. Mappings indicate structural interoperability only.

---

## 1. Conformance Terminology & Scope

The key words **MUST**, **MUST NOT**, **REQUIRED**, **SHALL**, **SHALL NOT**, **SHOULD**, **SHOULD NOT**, **RECOMMENDED**, **MAY**, and **OPTIONAL** in this document are to be interpreted as described in RFC 2119 and RFC 8174.

EDX is designed to be **independently implementable without installing EstCheck**. Any conforming tool in Python, JavaScript/TypeScript, Go, Rust, Java, or R can produce, validate, canonicalize, hash, migrate, and exchange EDX bundles solely from this specification and its public JSON Schema.

---

## 2. Strict JSON Parsing & Resource-Exhaustion Ceilings (Normative)

To prevent cross-language parser differentials and denial-of-service attacks on untrusted bundles, conforming validators **MUST** enforce the following pre-validation rules before structural checks:

| Rule | Normative Requirement | Error Code |
|---|---|---|
| **Strict RFC 8259 JSON** | Parsers **MUST** reject UTF-8 BOM prefixes (`0xEF 0xBB 0xBF`), `NaN`, `Infinity`, `-Infinity`, comments, single-quoted strings, trailing commas, lone UTF-16 surrogates, and any trailing non-whitespace bytes after the root JSON value. | `INVALID_JSON_SYNTAX` |
| **Root Type** | The root JSON value **MUST** be a JSON object (`{...}`). | `INVALID_ROOT` |
| **Duplicate Object Keys** | A conforming validator **MUST** reject raw JSON containing duplicate keys within the same JSON object (e.g., `{"a":1,"a":2}`), preventing hash-vs-policy parser smuggling. | `DUPLICATE_JSON_KEY` |
| **Resource Ceilings** | Default conforming validators **MUST** reject inputs exceeding **10 MiB** raw UTF-8 bytes, JSON nesting depth **> 32** (root object = depth 1), `evidence_items.length + foundations.length > 100,000`, `relations.length > 250,000`, or `ancestry_edges.length > 50,000` (implementations **MAY** expose configurable lower limits for testing). | `RESOURCE_LIMIT_EXCEEDED` |

---

## 3. Version Negotiation, Extensions & Unknown-Field Handling

1. Every `EDX v0.3` bundle **MUST** include `"edx_version": "0.3.0"` (exact semver `0.3.x`, no leading/trailing whitespace) and `"min_compatible_reader"` matching `^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$` (e.g. `"0.3.0"`).
2. A conforming validator **MUST** reject any bundle whose `edx_version` is not in its supported minor series (`0.1.x`, `0.2.x`, `0.3.x`), whose `min_compatible_reader` exceeds the validator's highest supported minor version (`0.3.999`), or whose `min_compatible_reader` exceeds the bundle's own declared `edx_version` (contradictory header) with `UNSUPPORTED_VERSION`.
3. **Forward-Compatible Unknown Fields:** Validators **MUST NOT** reject unknown properties prefixed with `x_` or nested inside `"extensions"` on the root bundle, evidence items, foundations, relations, or ancestry edges. Unknown fields **MUST** be preserved byte-for-byte in canonical SHA-256 hashing. Validators **MUST** handle JavaScript prototype-key names (`"__proto__"`, `"constructor"`, `"toString"`) safely as ordinary data keys without object-prototype mutation.
4. **Backward Compatibility & Migration:** Conforming `0.3.x` validators **SHOULD** validate `0.1.x` and `0.2.x` bundles directly and **MAY** provide deterministic migration (`v0.1 / v0.2 → v0.3`) preserving the source bundle's verified digest in `migration_provenance.source_sha256` and `migration_provenance.source_version`.

---

## 4. Identifiers & Namespace Isolation

1. `id` (root bundle), `evidence_id`, `foundation_id`, optional `relation_id`, and optional `edge_id` **MUST** be non-empty strings containing **no** ASCII control characters (`\x00`–`\x1f`, `\x7f`) and **no** whitespace (`\s`), with length `1..512` **Unicode scalar values (code points)** — NOT UTF-8 byte length or UTF-16 code-unit length. Violations **MUST** fail with `INVALID_IDENTIFIER`.
2. Producers **SHOULD** use persistent scholarly URIs/CURIEs: `doi:10.xxxx/...`, `openalex:W...`, `arxiv:...`, `pmcid:PMC...`, `pmid:...`, `orcid:0000-...`, `ror:https://ror.org/...`, `trial:NCT...`, `rrid:RRID:...`, `swh:1:...`, or `urn:...`.
3. Duplicate `evidence_id` within `evidence_items[]`, duplicate `foundation_id` within `foundations[]`, or duplicate `relation_id` within `relations[]` **MUST** fail with `DUPLICATE_ID`.
4. **Cross-Namespace Isolation:** In `v0.3.0`, an identifier **MUST NOT** appear in both `evidence_items[].evidence_id` and `foundations[].foundation_id`. Collisions **MUST** fail with `NODE_NAMESPACE_COLLISION`.
5. Every `relation.source_id` and `relation.target_id` **MUST** reference a declared `evidence_id` or `foundation_id` in the bundle; otherwise validators **MUST** fail with `DANGLING_REFERENCE`.

---

## 5. Epistemic Non-Conflation Invariant & Relation Semantics

1. Every bundle **MUST** include `epistemic_contract` with:
   - `contextual_ties_non_sufficient: true`
   - `is_misconduct_determination: false`
   - `dependency_equated_with_invalidity: false`
   - `is_universal_truth_score: false` (required in `0.2.x` and `0.3.x`)
   Violations **MUST** fail with `INVALID_CONTRACT`.
2. Every relation's `relation_type` **MUST** be one of the 17 core types or a declared custom type in `custom_relation_vocabularies[]`:
   - **`primary_epistemic` (11):** `SHARED_DATASET`, `SHARED_COHORT`, `SHARED_EXPERIMENTAL_INFRASTRUCTURE`, `SHARED_ANALYTICAL_PIPELINE`, `REUSED_METHOD_ASSUMPTION`, `REUSED_BENCHMARK`, `SHARED_FOUNDATIONAL_REF`, `DERIVATIVE_EVIDENCE`, `CIRCULAR_SUPPORT`, `RETRACTION_DEPENDENCY`, `CORRECTION_DEPENDENCY`.
   - **`contextual_non_sufficient` (3):** `SHARED_FUNDING`, `SHARED_INSTITUTIONAL_LINEAGE`, `SHARED_AUTHORSHIP`.
   - **`corroboration` (3):** `DIRECT_REPLICATION`, `CONCEPTUAL_REPLICATION`, `INDEPENDENT_CORROBORATION`.
3. Contextual ties (`SHARED_FUNDING`, `SHARED_INSTITUTIONAL_LINEAGE`, `SHARED_AUTHORSHIP`) or custom vocabularies assigned `contextual_non_sufficient` **MUST NOT** set `is_primary_epistemic: true` (`INVALID_CONTRACT`).
4. Custom vocabulary types **MUST** be declared inside an array `custom_relation_vocabularies[]` (non-array values **MUST** fail with `INVALID_CUSTOM_VOCAB`), **MUST** match `^[a-z][a-z0-9_-]{1,24}:[A-Z][A-Z0-9_]{1,48}$`, **MUST NOT** override any core type, **MUST** provide non-empty `definition_uri`, and **MUST** declare `epistemic_category` ∈ `{"primary_epistemic", "contextual_non_sufficient", "corroboration"}` (`INVALID_CUSTOM_VOCAB`).
5. **Citation Typing Ontology (`cito_predicate`):** Any relation **MAY** declare optional `cito_predicate` matching `^cito:[a-zA-Z][a-zA-Z0-9_]{1,48}$` (e.g., `cito:usesDataFrom`, `cito:usesMethodIn`, `cito:citesAsDataSource`, `cito:corrects`, `cito:retracts`, `cito:confirms`, `cito:disputes`). Malformed values **MUST** fail with `INVALID_CITO_PREDICATE`.
6. **Uncertainty:** Every relation **MUST** provide `epistemic_status` ∈ `{"OBSERVED", "INFERRED", "UNRESOLVED"}` (`INVALID_EPISTEMIC_STATUS`), numeric non-boolean `dependency_strength` ∈ `[0, 1]`, and numeric non-boolean `uncertainty` ∈ `[0, 1]` (`INVALID_RANGE`). Optional `confidence_interval` (`[lo, hi]`) **MUST** satisfy `0 <= lo <= hi <= 1` (`INVALID_RANGE`).

---

## 6. Temporal Semantics (ISO-8601 Date Resolution)

1. `created_at` (root) and optional `observed_at` (per relation/ancestry edge) **MUST** be valid RFC 3339 UTC timestamps (`YYYY-MM-DDTHH:MM:SSZ` or fractional seconds `YYYY-MM-DDTHH:MM:SS.fffZ`) with calendar-valid month/day/time (`INVALID_TEMPORAL_RANGE`).
2. Integer fields `pub_year`, `valid_from`, `valid_to`, `disclosed_year`, and `missingness_bounds.unresolved_evidence_count` (when present and non-null) **MUST** be exact JSON integer tokens matching `^-?(0|[1-9]\d*)$` within IEEE-754 safe integer bounds (`[-2^53, 2^53]`) — booleans (`true`/`false`), decimals (`2020.0`, `2020.5`), scientific notation (`2e3`), and integers exceeding `2^53` **MUST** be rejected (`INVALID_TEMPORAL_RANGE` / `INVALID_MISSINGNESS_BOUNDS`), with `valid_from <= valid_to`.
3. **Intra-Year ISO-8601 Dates (`v0.3.0`):** Relations and withdrawal records **MAY** declare `valid_from_date`, `valid_to_date`, and `disclosed_at` as calendar-valid proleptic Gregorian `YYYY-MM-DD` strings (`0001-01-01` through `9999-12-31`, enabling exact intra-year cutoffs such as May 2020 vs. June 2020). Whenever both `valid_from_date` and `valid_to_date` are present, validators **MUST** enforce `valid_from_date <= valid_to_date` (`INVALID_TEMPORAL_RANGE`).

---

## 7. Typed Foundation Ancestry DAG (`ancestry_edges[]`) & Cycle Rules

1. To distinguish genuine item overlap (`SWE-bench Verified ⊂ SWE-bench`) from ontology/harness resemblance (`ImageNet-V2`, `WorkArena`), `v0.3.0` bundles **MAY** declare `ancestry_edges[]` between declared `foundations[]`.
2. Each entry **MUST** include:
   - `child_foundation_id` and `parent_foundation_id` (both **MUST** exist in `foundations[]`, else `DANGLING_REFERENCE`; self-loops `child == parent` **MUST** fail with `CYCLIC_ANCESTRY`).
   - `derivation_kind` ∈ `{"item_subset", "reannotated_subset", "filtered_corpus", "partial_cohort_overlap", "shared_ontology_only", "shared_harness_only", "derived_summary"}` (`INVALID_ANCESTRY_EDGE`).
   - `overlap_weight` ∈ `[0, 1]` (non-boolean finite number; `INVALID_ANCESTRY_EDGE`).
3. **Acyclicity Requirement:** The combined directed graph formed by `ancestry_edges[]` AND any `foundations[].parent_foundation_id` links **MUST** be acyclic (a DAG). Any directed cycle (`A -> B -> A` or self-loop) **MUST** fail with `CYCLIC_ANCESTRY`.
4. **Distinction from Evidentiary Loops:** Directed cycles in `relations[]` (e.g., `CIRCULAR_SUPPORT` between evidence claims) **ARE PERMITTED** because circular argumentation is a real scientific phenomenon that EDX must represent faithfully.

---

## 8. Partial Graphs, Missingness Bounds, Conflicts & Withdrawals

1. Every `0.2.x` and `0.3.x` bundle **MUST** declare `graph_completeness` ∈ `{"complete", "partial_snapshot", "delta_patch"}` (`INVALID_COMPLETENESS`).
2. **Partial-Identification Missingness Bounds (`missingness_bounds`, OPTIONAL in `v0.3.0`):** Bundles **MAY** declare `missingness_bounds` containing `unresolved_evidence_count` (exact JSON integer >= 0 and <= `2^53`), `unobserved_edge_rate_upper` ∈ `[0, 1]`, `mnar_delta` ∈ `[0, 1]`, and `effective_diversity_interval: [lo, hi]` (`0 <= lo <= hi`). Invalid values **MUST** fail with `INVALID_MISSINGNESS_BOUNDS`.
3. **Contradictory Assertions (`conflicts[]`):** Conflicting provenance assertions **MUST** both be retained in `relations[]` and referenced inside an array `conflicts[]` (non-array values **MUST** fail with `INVALID_CONFLICT`). Each conflict entry **MUST** list **>= 2 distinct** existing `relation_id`s, valid `conflict_type`, and valid `resolution_state` (`INVALID_CONFLICT` / `DANGLING_REFERENCE`).
4. **Corrections & Withdrawals (`withdrawals[]`, OPTIONAL in `v0.3.0`):** Each entry **MUST** reference an existing `target_id` (in `evidence_items` or `foundations`, else `DANGLING_REFERENCE`), declare `notice_type` ∈ `{"retraction", "expression_of_concern", "correction", "author_withdrawal"}`, and provide calendar-valid `disclosed_at` (`YYYY-MM-DD`) (`INVALID_WITHDRAWAL`).

---

## 9. Deterministic Canonicalization & Hashing (`rfc8785-jcs`)

To guarantee 100% cross-language bit-exact SHA-256 agreement across Python, JavaScript/TypeScript, Go, Rust, Java, and C#:

1. Construct `core` by copying the root JSON object and omitting ONLY the top-level `"integrity"` key.
2. **For `EDX v0.3.x` (`integrity.canonicalization == "rfc8785-jcs"`):** Serialize `core` strictly according to **RFC 8785 (JSON Canonicalization Scheme — JCS)**:
   - **Numbers (RFC 8785 §3.2.2.3 / ECMA-262 §7.1.12.1):**
     - `-0.0` and `+0.0` **MUST** serialize as `0`.
     - Finite IEEE-754 double-precision values **MUST** serialize using exact ECMAScript `Number.prototype.toString()` shortest round-trip notation (`1e-6 <= |x| < 1e21` uses decimal notation without exponent; `|x| < 1e-6` or `|x| >= 1e21` uses scientific notation with lowercase `e`, explicit `+`/`-`, and no leading zero in single-digit exponents, e.g., `1e-7`, `1e+21`; integer-valued floats with `|x| < 1e21` omit `.0`, e.g., `1.0` → `1`).
   - **Strings (RFC 8785 §3.2.2.2):**
     - Exact Unicode scalar values **MUST** be preserved without altering Unicode normalization form (producers **SHOULD** author strings in NFC, but validators **MUST NOT** silently mutate NFD inputs during hashing).
     - Escape ONLY `"`, `\`, `\b`, `\f`, `\n`, `\r`, `\t`, and other control characters `< 0x20` as lowercase `\u00xx`. Do **NOT** escape `/`, `<`, `>`, `&`, or non-ASCII UTF-8 characters.
   - **Object Key Order (RFC 8785 §3.2.3):**
     - Recursively sort object property names by **UTF-16 code unit sequence** (identical to big-endian UTF-16 byte comparison and JavaScript `<` string comparison; handles BMP vs. astral plane deterministically across all languages).
   - **Whitespace:** Zero insignificant whitespace (`:` and `,` with no spaces).
3. **For Legacy `EDX v0.1.x` / `v0.2.x` (`edx-jcs-v1`):** Validators **MUST** apply the exact same RFC 8785 UTF-16 key order, ECMA-262 number serialization, and Unicode preservation without NFC mutation across all versions (`0.1.x`, `0.2.x`, and `0.3.x`) so published `v0.1.0`–`v0.3.0` bundles hash identically across Python, JavaScript, Go, and browser verifiers.
4. Compute lowercase hexadecimal `SHA-256` over the canonical UTF-8 bytes and compare against `integrity.content_sha256` (`INTEGRITY_MISMATCH` on any discrepancy).

---

## 10. Interoperability Mappings to External Scholarly Standards

| Standard / Ecosystem | Normative EDX v0.3.0 Mapping | Direction |
|---|---|---|
| **RFC 8785 (JCS)** | Exact `rfc8785-jcs` canonicalization for `integrity.content_sha256` | Native normative |
| **JSON-LD 1.1** | `@context` maps `prov`, `schema`, `dcterms`, `cito`, `datacite`, `edx` namespaces cleanly into RDF quads | Native `@context` |
| **W3C PROV-O** | Bundle → `prov:Bundle`; Evidence/Foundation → `prov:Entity`; Relation → `prov:Derivation`; `ancestry_edges` → `prov:wasDerivedFrom`; `provenance` → `prov:wasAttributedTo`; `observed_at` → `prov:generatedAtTime` | Lossless export |
| **RO-Crate 1.1** | `ro-crate-metadata.json` wraps `.edx.json` with `conformsTo`, `sha256`, `ScholarlyArticle`, and `Dataset` entities | Built-in wrapper |
| **CiTO (SPAR)** | `relation.cito_predicate` (`cito:usesDataFrom`, `cito:usesMethodIn`, `cito:citesAsDataSource`, `cito:corrects`, `cito:retracts`, `cito:confirms`, `cito:disputes`) | Native optional field |
| **Crossref / DataCite** | DOIs (`doi:10.xxxx/...`), Crossref `update-to` → `withdrawals[]`, DataCite `isDerivedFrom` / `isVariantFormOf` → `ancestry_edges[]` | Bidirectional mapping |
| **OpenAlex / ORCID / ROR** | `openalex:W...`, `orcid:...`, `ror:...`; funders/institutions mapped strictly to `contextual_non_sufficient` | Native CURIE conventions |
| **GROOVE / RevMan / BibTeX / RIS / CSL-JSON** | Study-by-review matrices and bibliography files import directly to `DERIVATIVE_EVIDENCE` / `SHARED_DATASET` bundles | Built-in CLI + SDK + Workspace |

---

## 11. Normative Error Code Registry (24 Codes)

**Backward-Compatible Core Codes (14):** `INVALID_ROOT`, `UNSUPPORTED_VERSION`, `MISSING_REQUIRED_FIELD`, `INVALID_COMPLETENESS`, `INVALID_CONTRACT`, `INVALID_CUSTOM_VOCAB`, `DUPLICATE_ID`, `INVALID_RELATION_TYPE`, `INVALID_EPISTEMIC_STATUS`, `INVALID_RANGE`, `DANGLING_REFERENCE`, `INVALID_TEMPORAL_RANGE`, `INVALID_CONFLICT`, `INTEGRITY_MISMATCH`.

**v0.3.0 Additive Normative Codes (10):** `INVALID_JSON_SYNTAX`, `DUPLICATE_JSON_KEY`, `RESOURCE_LIMIT_EXCEEDED`, `INVALID_IDENTIFIER`, `NODE_NAMESPACE_COLLISION`, `INVALID_CITO_PREDICATE`, `INVALID_ANCESTRY_EDGE`, `CYCLIC_ANCESTRY`, `INVALID_WITHDRAWAL`, `INVALID_MISSINGNESS_BOUNDS`.

An external implementation claims conformance to `EDX v0.3.0` if and only if it passes **100%** of the public conformance corpus in `conformance/edx-v0.3/` using the standalone `conformance/edx-conformance-runner.py`.
