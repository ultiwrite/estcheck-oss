# EstCheck SDK, CLI, Schema & Interoperability Compatibility Policy

**Current Release:** `0.8.0`  
**License:** Apache-2.0 · **Copyright:** 2026 DWS Offshore Fund

## 1. Semantic Versioning Scope

While EstCheck is in `0.x` (`0.8.x`), EstCheck maintains explicit compatibility tiers across every public surface so external researchers, publishers, and AI tooling maintainers can integrate safely:

| Surface | Stability Tier | Compatibility Guarantee |
|---|---|---|
| **EDX Wire Format (`edx_version` `0.1.0` & `0.2.0`)** | **Normative / Backward-Compatible** | Every `0.2.x` validator MUST read valid `0.1.0` bundles. Unknown `x_*` fields and `extensions` objects MUST NOT break validation. Breaking wire changes increment the minor version (`0.3.0`) and declare `min_compatible_reader`. |
| **Cryptographic Ledger Exports (`estcheck-verify`)** | **Immutable / Backward-Compatible** | Offline verification (`verify_export` and browser WebCrypto) MUST continue verifying all historical exports (`v0.4.0` through `v0.8.0`). Previously published Ed25519 keys remain archived in the key registry. |
| **Python SDK (`estcheck.sdk`)** | **Stable Public Facade** | Symbols exported in `estcheck.sdk.__all__` will not be silently removed or renamed within a `0.8.x` series; deprecations are announced at least one minor release in advance in `CHANGELOG.md`. |
| **JavaScript/TypeScript Validator (`packages/edx-js`)** | **Zero-Dependency ESM Stable** | Ships `.mjs` + `.d.ts` targeting Node 20+ and browser WebCrypto with zero runtime dependencies. Conforms bit-for-bit to `conformance/fixtures/` (`26/26`). |
| **Go Validator (`packages/edx-go`)** | **Zero-Dependency Stdlib Stable** | Ships pure Go `1.22+` stdlib CLI with zero external modules. Conforms bit-for-bit to `conformance/fixtures/` (`26/26`). |
| **CLI (`estcheck` & `estcheck-verify`)** | **Stable JSON Output Contracts** | `estcheck edx validate`, `estcheck edx migrate`, `estcheck edx conformance`, `estcheck benchmark run`, `estcheck ancestry resolve`, and `estcheck analyze ...` emit deterministic JSON on `stdout` and use exit code `0` for valid/pass and non-zero for errors/invalid bundles. |
| **MCP Scientific Tools (`estcheck-mcp`)** | **Additive** | Existing MCP tool names and parameter schemas remain backward-compatible; new scientific evidence tools (`estcheck_edx_validate`, `estcheck_edx_migrate`, `estcheck_edx_assess`, `estcheck_ancestry_resolve`) are strictly additive. |

## 2. Minimal Dependency Footprint

- Core installation (`pip install estcheck` via hash-pinned direct wheel URL) requires only `cryptography` for Ed25519 signing/verification; EDX validation, `v0.1 -> v0.2` migration, transitive ancestry resolution, GROOVE CSV import, and EDBench v1.0 scoring run using the Python standard library alone.
- Optional scientific analytics (`numpy`, `scipy`, `requests`) live behind `estcheck[aletheia]`.
- JavaScript (`packages/edx-js`) and Go (`packages/edx-go`) EDX validators have **zero third-party runtime dependencies**.

## 3. Non-Endorsement & Attribution

EDX v0.2.0 interoperates with W3C PROV-O, JSON-LD 1.1, RO-Crate 1.1, DOI/Crossref, ORCID, ROR, OpenAlex, and GROOVE/RevMan matrices. EstCheck does not claim official standards-body endorsement from W3C, Crossref, DataCite, or Cochrane.
