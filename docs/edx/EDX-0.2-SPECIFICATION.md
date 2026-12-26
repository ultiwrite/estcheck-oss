# Evidence Dependency Exchange (`EDX v0.2.0`) — Normative Specification

**Status:** Open Specification (Draft `0.2.0`, Apache-2.0 · Copyright 2026 DWS Offshore Fund)  
**Canonical Schema URI:** `https://estcheck.com/schemas/edx/v0.2.schema.json`  
**Non-Endorsement Notice:** EDX is an open technical specification published under the Apache License 2.0. It is **not** endorsed by, affiliated with, or ratified by W3C, ISO, IETF, Crossref, DataCite, ORCID, or the RO-Crate Community. Interoperability mappings indicate structural compatibility with those open formats only.

---

## 1. Conformance Keywords & Version Negotiation

The key words **MUST**, **MUST NOT**, **REQUIRED**, **SHALL**, **SHOULD**, **SHOULD NOT**, **RECOMMENDED**, **MAY**, and **OPTIONAL** in this document are to be interpreted as described in RFC 2119 and RFC 8174.

### 1.1 Version Negotiation
1. Every EDX v0.2 document **MUST** include `"edx_version": "0.2.0"` (semver `0.2.x`) and **MUST** include `"min_compatible_reader"` (e.g., `"0.2.0"`).
2. A conforming validator **MUST** reject any document whose `min_compatible_reader` exceeds the validator's highest supported minor version (e.g., a `0.2` reader **MUST** reject `min_compatible_reader: "0.3.0"`).
3. **Forward-Compatible Unknown-Field Handling:** A conforming `0.2.x` validator **MUST NOT** reject unknown properties prefixed with `x_` or nested under an `"extensions"` object on the root bundle, evidence items, foundations, or relations, **PROVIDED** those fields are included unchanged in canonical SHA-256 hashing. Unknown unprefixed core fields **SHOULD** emit a non-fatal warning rather than a hard failure unless they violate explicit schema constraints.
4. **Backward Compatibility (`v0.1.0` → `v0.2.0`):** Validators **SHOULD** support reading `v0.1.0` bundles and **MAY** provide deterministic migration (`migrate_v01_to_v02`) that preserves the source bundle's `content_sha256` inside `migration_provenance.source_v01_sha256`.

---

## 2. Epistemic Non-Conflation Invariant (Normative)

1. A conforming EDX producer **MUST** classify every relation into exactly one epistemic category:
   - **`primary_epistemic`** (11 core classes): `SHARED_DATASET`, `SHARED_COHORT`, `SHARED_EXPERIMENTAL_INFRASTRUCTURE`, `SHARED_ANALYTICAL_PIPELINE`, `REUSED_METHOD_ASSUMPTION`, `REUSED_BENCHMARK`, `SHARED_FOUNDATIONAL_REF`, `DERIVATIVE_EVIDENCE`, `CIRCULAR_SUPPORT`, `RETRACTION_DEPENDENCY`, `CORRECTION_DEPENDENCY`.
   - **`contextual_non_sufficient`** (3 core classes): `SHARED_FUNDING`, `SHARED_INSTITUTIONAL_LINEAGE`, `SHARED_AUTHORSHIP`.
   - **`corroboration`** (3 core classes): `DIRECT_REPLICATION`, `CONCEPTUAL_REPLICATION`, `INDEPENDENT_CORROBORATION`.
2. Contextual ties (`SHARED_FUNDING`, `SHARED_INSTITUTIONAL_LINEAGE`, `SHARED_AUTHORSHIP`) **MUST NOT** be declared as `primary_epistemic`, and `epistemic_contract.contextual_ties_non_sufficient` **MUST** be `true`.
3. **Extensible Domain-Specific Relation Vocabularies:** Producers **MAY** define custom relation types in `custom_relation_vocabularies[]`. Each custom type **MUST** use a namespaced identifier matching `^[a-z][a-z0-9_-]{1,24}:[A-Z][A-Z0-9_]{1,48}$` (e.g., `genomics:SHARED_GWAS_SUMMARY_STATS`), **MUST** declare a `definition_uri`, and **MUST** explicitly assign `epistemic_category` to one of `"primary_epistemic"`, `"contextual_non_sufficient"`, or `"corroboration"`. Validators **MUST** reject any undeclared custom relation type.

---

## 3. Identifiers, Temporal Semantics & Uncertainty

1. **Stable Identifiers:** `evidence_id` and `foundation_id` **MUST** be non-empty strings unique within their respective arrays and **SHOULD** use persistent URIs/CURIEs (DOI `doi:10.xxxx/...`, OpenAlex `openalex:W...`, ORCID, ROR, NCT `trial:NCT...`, arXiv `arxiv:...`, RRID, or SWHID).
2. **Observation vs. Validity Timestamps:**
   - `created_at` (root) and optional `observed_at` (per relation) **MUST** be RFC 3339 UTC timestamps (`YYYY-MM-DDTHH:MM:SSZ`) recording *when the assertion was observed/recorded*.
   - `valid_from` and `valid_to` (integer years) record *when the underlying scientific relationship held*. Whenever both are non-null, validators **MUST** enforce `valid_from <= valid_to`.
   - `disclosed_year` records *when an integrity event or dependency became publicly observable* to prevent hindsight leakage.
   - Retraction/correction entries **SHOULD** declare `temporal_relation_to_notice` (`"pre_notice_retrospective_exposure"` vs. `"post_notice_inclusion"` vs. `"not_applicable"`) distinguishing papers published *before* a notice from papers citing a notice *after* disclosure.
3. **Explicit Uncertainty:** Every relation **MUST** specify `epistemic_status` ∈ `{"OBSERVED", "INFERRED", "UNRESOLVED"}`, `dependency_strength` ∈ `[0, 1]`, and `uncertainty` ∈ `[0, 1]`. If optional `confidence_interval` (`[lo, hi]`) is present, validators **MUST** enforce `0 <= lo <= hi <= 1`. For `UNRESOLVED` relations, `dependency_strength` **SHOULD** be `0` or accompanied by `uncertainty >= 0.5`.

---

## 4. Partial Graph Exchange & Conflict Reconciliation

1. **Partial Graph Exchange:** Every `v0.2.0` bundle **MUST** declare `graph_completeness` ∈ `{"complete", "partial_snapshot", "delta_patch"}`. Partial graphs **SHOULD** include `scope_boundary` documenting `source_corpus`, `as_of_date`, and `unobserved_scope_note` so downstream consumers never mistake unobserved edges for proven independence.
2. **Graph Reconciliation & Conflicts:** When two provenance sources disagree (e.g., Source A asserts `SHARED_COHORT` while Source B asserts `INDEPENDENT_CORROBORATION`), producers **MUST NOT** silently erase the conflicting assertion. Instead, producers **MUST** record both relations with distinct `relation_id` values and declare a structured entry in `conflicts[]` referencing both `relation_ids`, `conflict_type` (`"epistemic_contradiction" | "strength_divergence" | "identity_ambiguity" | "temporal_discrepancy"`), and `resolution_state` (`"open_dispute" | "superseded" | "adjudicated"`). Validators **MUST** verify every `relation_id` listed in `conflicts[]` exists in `relations[]`.

---

## 5. Deterministic Serialization & Cryptographic Integrity (`edx-jcs-v1`)

To guarantee cross-language bit-for-bit hash agreement across Python, JavaScript/TypeScript, Go, Rust, and browser WebCrypto:

1. Construct `core` by copying the root JSON object and omitting ONLY the top-level `"integrity"` key.
2. Recursively normalize all numeric values:
   - `-0.0` **MUST** serialize as `0`.
   - Any finite IEEE-754 number with zero fractional part (`Math.floor(x) === x` and `|x| < 2^53`) **MUST** serialize as an integer without `.0` (e.g., `1.0` → `1`, `0.0` → `0`).
   - `NaN` and `±Infinity` **MUST** be rejected as invalid JSON.
3. Recursively sort all JSON object keys lexicographically by Unicode code point (UTF-16 / ASCII for standard keys; standard UTF-8 code-point order).
4. Serialize with zero insignificant whitespace (`separators=(",", ":")`) and unescaped UTF-8 (`ensure_ascii=False`) using standard JSON string escaping (`\"`, `\\`, `\b`, `\f`, `\n`, `\r`, `\t`, and `\u00xx` for control chars `< 0x20`).
5. Compute lowercase hexadecimal `SHA-256` over the resulting UTF-8 byte sequence and compare against `integrity.content_sha256`. Any mismatch **MUST** fail validation.
6. Optional `integrity.estcheck_ledger_commitment` **MAY** reference an external Ed25519 + RFC 6962 ledger record hash, key ID, and verification URL.

---

## 6. Scholarly Ecosystem Interoperability Mappings

| External Ecosystem | EDX `v0.2.0` Mapping | Integration Mode |
|---|---|---|
| **W3C PROV-O** | Bundle → `prov:Bundle`; Evidence/Foundation → `prov:Entity`; Relation → `prov:Derivation`; `provenance` → `prov:wasAttributedTo`; `observed_at` → `prov:generatedAtTime` | Native JSON-LD `@context` |
| **RO-Crate 1.1** | `export_ro_crate_metadata()` wraps `.edx.json` with `conformsTo`, `sha256`, and `ScholarlyArticle` DOI entities | Built-in lossless wrapper |
| **Crossref / DataCite** | DOIs normalized to `doi:10.xxxx/...`; dataset DOIs map to `FoundationNode(foundation_type="dataset")` | Native identifier convention |
| **OpenAlex / ORCID / ROR** | OpenAlex Work IDs (`openalex:W...`), ORCID (`https://orcid.org/...`), ROR (`https://ror.org/...`) mapped to evidence/contextual foundations | Built-in `estcheck analyze` resolver |
| **ORKG / Scholarly KGs** | JSON-LD `@context` + typed `relations[]` export directly as RDF quads | JSON-LD 1.1 compatible |
| **Systematic Review Formats** | BibTeX (`.bib`), RIS (`.ris`), CSL-JSON (`.json`), and GROOVE / RevMan study-by-review CSV matrices import into EDX `DERIVATIVE_EVIDENCE` graphs | Built-in CLI + SDK |

---

## 7. Conformance Requirements

An independent implementation claims conformance to `EDX v0.2.0` if and only if it passes **100%** of the public conformance corpus in `conformance/edx-v0.2/` (valid, invalid, adversarial, ambiguous/incomplete, migration, and boundary fixtures) with exact expected `ok` status, error-code classification, and bit-for-bit identical `content_sha256` computation.
