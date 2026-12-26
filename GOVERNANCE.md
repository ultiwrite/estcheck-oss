# EstCheck Governance, Maintenance Boundaries & Evidence Sovereignty

- **Project:** EstCheck (`ultiwrite/estcheck-oss`, `https://estcheck.com`)
- **License:** Apache License 2.0 (`LICENSE`, `NOTICE`)
- **Copyright:** 2026 DWS Offshore Fund
- **Independence:** EstCheck is an open-source public-interest scientific infrastructure initiative maintained strictly separate from private Ultiwrite commercial products.

## 1. Maintenance Posture & Non-SLA Policy

EstCheck is designed to remain verifiable and useful even with minimal ongoing maintainer intervention:
- There is **no guaranteed response time, commercial support SLA, or obligation to implement bespoke requests**.
- All cryptographic verification (`estcheck-verify`, browser WebCrypto, `openssl ts -verify`), EDX validation (`estcheck edx validate`, `packages/edx-js`, `packages/edx-go`), and conformance suites (`conformance/edx-conformance-runner.py`) run **100% offline without operator servers**.
- Historical releases (`v0.4.0`–`v0.9.0`), schemas (`v0.1`–`v0.3`), benchmarks (`edbench-v1`, `edbench-v2`), and signed ledgers are **append-only and immutable**.

## 2. Scientific Corrections & Epistemic Governance

1. **No silent rewriting:** Methodological errors or overstatements discovered in published releases are corrected via permanent, Ed25519-signed records appended to `site/data/corrections.json` and the current release ledger.
2. **Negative results published equally:** Falsified preregistered hypotheses and slices where conventional baselines outperform graph methods remain permanently documented alongside positive findings.
3. **Non-adjudication invariant:** EstCheck outputs structural dependency measurements, partial-identification bounds, and cryptographic integrity checks. EstCheck never issues misconduct verdicts, universal truth scores, or automated action authorizations.

## 3. Specification Versioning (EDX)

- Minor versions (`0.1.0 -> 0.2.0 -> 0.3.0`) follow RFC 2119 normative semantics and require cross-language differential verification across Python, JavaScript, and Go before release.
- Unknown `x_*` and `extensions` fields MUST be preserved/ignored forward-compatibly unless `min_compatible_reader` exceeds the reader's supported version.

## 4. Security & Key Governance

Vulnerability disclosure procedures are defined in [`SECURITY.md`](SECURITY.md); key rotation, compromise recovery, revocation registry, and algorithm agility policies are specified in [`docs/TRUST_ARCHITECTURE.md`](docs/TRUST_ARCHITECTURE.md).
