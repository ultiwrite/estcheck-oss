# EDX Informative Implementation Guide, Compatibility Matrix & Migration Policy

**SPDX-License-Identifier:** `Apache-2.0` · **Copyright:** `2026 DWS Offshore Fund`  
**Applies to:** `EDX v0.1.0`, `EDX v0.2.0`, and `EDX v0.3.0` (normative spec: [`EDX-0.3-SPECIFICATION.md`](EDX-0.3-SPECIFICATION.md))

---

## 1. Implementing an Independent EDX Validator (Without EstCheck)

Any developer can implement a fully conforming `EDX v0.3.0` validator in ~350–500 lines of standard-library code using zero EstCheck dependencies:

1. **Pre-Parse Hygiene (`INVALID_JSON_SYNTAX`, `DUPLICATE_JSON_KEY`, `RESOURCE_LIMIT_EXCEEDED`):**
   - Reject raw inputs exceeding `10 MiB` before decoding.
   - Use a strict RFC 8259 JSON parser that rejects `NaN`, `±Infinity`, trailing garbage after the root value, and lone UTF-16 surrogates.
   - Scan/hook object decoding (`object_pairs_hook` in Python, token-stream parser in Go, custom scanner in JS) to detect duplicate keys in any JSON object (`DUPLICATE_JSON_KEY`) and track recursion depth (`> 32` -> `RESOURCE_LIMIT_EXCEEDED`).
2. **RFC 8785 (JCS) Canonicalization (`rfc8785-jcs`):**
   - Omit only the top-level `"integrity"` property.
   - Sort object keys by **UTF-16 code units** (NOT UTF-8 bytes and NOT Unicode scalar code points, which diverge on `\uE000` vs. `\U0001F600`!).
   - Format numbers strictly per **ECMA-262 `Number.prototype.toString()`** (`-0` → `0`; `1e-6 <= |x| < 1e21` decimal; otherwise scientific with `e+`/`e-` and no leading zero in single-digit exponents).
   - Preserve exact Unicode scalar values without mutating NFC/NFD normalization; escape only `"`, `\`, `\b`, `\f`, `\n`, `\r`, `\t`, and `< 0x20` as `\u00xx`.
3. **Semantic & Graph Invariants:**
   - Reject booleans (`true`/`false`) wherever numbers or integer years are required.
   - Verify `evidence_items` and `foundations` IDs are disjoint (`NODE_NAMESPACE_COLLISION`), non-empty, and free of whitespace/control characters (`INVALID_IDENTIFIER`).
   - Run 3-color DFS cycle detection over `ancestry_edges[]` (`CYCLIC_ANCESTRY`) while allowing cycles in `relations[]` (`CIRCULAR_SUPPORT`).
   - Enforce `epistemic_contract` flags and contextual non-conflation (`CONTEXTUAL_CONFLATION`).
4. **Verify Conformance:**
   ```bash
   python3 conformance/edx-conformance-runner.py --cmd "your-validator {file}"
   ```

---

## 2. Version Compatibility Matrix

| Feature / Property | `EDX v0.1.0` | `EDX v0.2.0` | `EDX v0.3.0` |
|---|---|---|---|
| **Canonicalization** | `utf8-sorted-keys-compact-jcs-numbers` | `edx-jcs-v1` (NFC + JCS numbers) | **`rfc8785-jcs`** (strict RFC 8785; raw Unicode preserved, UTF-16 key sort, ECMA-262 numbers) |
| **Version negotiation (`min_compatible_reader`)** | Optional | Required (`0.2.x`) | Required (`0.3.x`) |
| **Strict parser checks (`DUPLICATE_JSON_KEY`, trailing bytes, `NaN`)** | Recommended | Enforced by v0.3 readers | **Mandatory** |
| **Resource limits (`10 MiB`, depth `<= 32`)** | Unspecified | Enforced by v0.3 readers | **Mandatory (`RESOURCE_LIMIT_EXCEEDED`)** |
| **Temporal granularity** | Integer year | Integer year + RFC 3339 `observed_at` | **ISO-8601 `YYYY-MM-DD`** (`valid_from_date`, `valid_to_date`, `disclosed_at`) + integer year |
| **Foundation Ancestry DAG (`ancestry_edges[]`)** | None | None (flat relations) | **Typed, weighted DAG (`overlap_weight`, 7 `derivation_kind`s, `CYCLIC_ANCESTRY` check)** |
| **Withdrawals (`withdrawals[]`)** | Flat `retractions[]`/`corrections[]` | Flat `retractions[]`/`corrections[]` | **Unified typed `withdrawals[]`** (`retraction`, `expression_of_concern`, `correction`, `author_withdrawal`) |
| **Partial-identification bounds (`missingness_bounds`)** | None | None | **Native optional block (`mnar_delta`, `effective_diversity_interval`)** |
| **CiTO predicate mapping (`cito_predicate`)** | None | None | **Native optional `cito:*` predicate on relations** |
| **Read by v0.3.0 Python / JS / Go validators** | **YES (100%)** | **YES (100%)** | **YES (100%)** |

---

## 3. Migration Policy (`0.1.x / 0.2.x → 0.3.0`)

1. **Non-Destructive Lossless Migration:** Migrating a verified `v0.1.0` or `v0.2.0` bundle to `v0.3.0` (`estcheck edx migrate <in.edx.json> --target-version 0.3.0`) **MUST** preserve every evidence item, foundation, relation, conflict, custom vocabulary, and extension unchanged, record the original digest in `migration_provenance.source_sha256`, upgrade `edx_version` and `min_compatible_reader` to `"0.3.0"`, set `integrity.canonicalization = "rfc8785-jcs"`, and recompute `integrity.content_sha256` per RFC 8785.
2. **Deprecation & Immutability Policy:** Previously published `v0.1.0` and `v0.2.0` schemas (`https://estcheck.com/schemas/edx/v0.1.schema.json`, `v0.2.schema.json`) remain **permanently hosted and immutable**. A `0.3.x` reader **MUST** continue validating `v0.1.0` and `v0.2.0` bundles without breaking existing published scientific archives.
3. **Breaking Changes Trigger Minor Bump (Pre-1.0) / Major Bump (Post-1.0):** Any change that invalidates previously valid bundles or alters canonical SHA-256 digests requires incrementing `min_compatible_reader`.
