# EstCheck SDK, CLI, Schema & Interoperability Compatibility Policy

**Current Release:** `0.9.0`  
**License:** Apache-2.0 · **Copyright:** 2026 DWS Offshore Fund

## 1. Semantic Versioning Scope

While EstCheck is in `0.x` (`0.9.x`), EstCheck maintains explicit compatibility tiers across every public surface so external researchers, publishers, and AI tooling maintainers can integrate safely:

| Surface | Stability Tier | Compatibility Guarantee |
|---|---|---|
| **EDX Wire Format (`0.1.0`, `0.2.0`, `0.3.0`)** | **Normative / Backward-Compatible** | Every `0.3.x` validator MUST read valid `0.1.0`, `0.2.0`, and `0.3.0` bundles. `v0.3.0` enforces normative RFC 8785 JCS (`rfc8785-jcs`, zero NFC mutation), raw JSON duplicate-key rejection, depth-32 / 10 MiB resource ceilings, acyclic `ancestry_edges[]`, `withdrawals[]`, and `missingness_bounds`. Unknown `x_*` fields and `extensions` MUST NOT break validation. |
| **Cryptographic Ledger Exports (`estcheck-verify`)** | **Immutable / Backward-Compatible** | Offline verification (`verify_export` and browser WebCrypto) MUST continue verifying all historical exports (`v0.4.0` through `v0.9.0`). Previously published Ed25519 keys and RFC 3161 TSA tokens remain archived. |
| **Python SDK (`estcheck.sdk`)** | **Stable Public Facade** | Symbols exported in `estcheck.sdk.__all__` will not be silently removed or renamed within a `0.9.x` series; deprecations are announced at least one minor release in advance in `CHANGELOG.md`. |
| **JavaScript/TypeScript Validator (`packages/edx-js`, `0.3.0`)** | **Zero-Dependency ESM Stable** | Ships `.mjs` + `.d.ts` targeting Node 20+ and browser WebCrypto with zero runtime dependencies. Conforms bit-for-bit across `286/286` `conformance/edx-v0.3/` + `26/26` `conformance/edx-v0.2/` fixtures. |
| **Go Validator (`packages/edx-go`)** | **Zero-Dependency Stdlib Stable** | Ships pure Go `1.22+` stdlib CLI with zero external modules. Conforms bit-for-bit across `286/286` `conformance/edx-v0.3/` + `26/26` `conformance/edx-v0.2/` fixtures. |
| **CLI (`estcheck` & `estcheck-verify`)** | **Stable JSON Output Contracts** | `estcheck edx validate|migrate|assess`, `estcheck benchmark run` (auto-detecting `edbench-v1` and `edbench-v2`), `estcheck ancestry resolve`, and `estcheck analyze ...` emit deterministic JSON on `stdout` (`0` = valid/pass, non-zero = error/invalid). |
| **MCP Scientific Tools (`estcheck-mcp`)** | **Additive (19 Focused Tools)** | Existing MCP tool names and parameter schemas remain backward-compatible; `estcheck_edx_validate` and `estcheck_edx_migrate` support `EDX v0.3.0`. |

## 2. Minimal Dependency Footprint

- Core installation (`pip install estcheck` via hash-pinned direct wheel URL) installs only `cryptography`, `numpy`, and `requests`, so every scientific workflow (`estcheck edx assess`, `estcheck benchmark run`, `examples/python/quickstart_edx.py`, `examples/ai_rag_corroboration/rag_dependency_check.py`) works out of the box with zero missing-dependency errors.
- Heavy optional corpus tooling (`duckdb`, `pyarrow`, `networkx`, `igraph`, `scipy`) lives behind `estcheck[aletheia]`.
- JavaScript (`packages/edx-js`) and Go (`packages/edx-go`) EDX validators have **zero third-party runtime dependencies**.

## 3. Non-Endorsement & Attribution

EDX v0.3.0 defines explicit mappings to W3C PROV-O, JSON-LD 1.1, RO-Crate 1.1, Crossref, DataCite, OpenAlex, ORCID, CiTO, and GROOVE/RevMan matrices. EstCheck does not claim official standards-body endorsement from W3C, Crossref, DataCite, or Cochrane.
