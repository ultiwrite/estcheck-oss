# EstCheck Governance, Stewardship & Epistemic Policy

SPDX-License-Identifier: Apache-2.0 · Copyright 2026 DWS Offshore Fund

## 1. Stewardship Model (Sustainable Low-Maintenance Open Source)

EstCheck (`ultiwrite/estcheck-oss`) is maintained by **DWS Offshore Fund** as an independent open-source scientific infrastructure project under the **Apache License 2.0**.

- **No commercial SLA or guaranteed response times:** Issues, pull requests, and methodology challenges are reviewed on a best-effort basis. The software is engineered so third parties can fork, run, audit, and cryptographically verify every output indefinitely even with zero active maintainer intervention.
- **Architectural independence:** EstCheck has zero runtime or build dependencies on any private commercial system. Every release passes an automated full-history asset-boundary check (`ops/check_asset_boundary.py --check-history`).

## 2. Scientific Integrity & Public Corrections Policy

1. **Append-only corrections:** Mathematical errors, extraction defects, or temporal-leakage bugs are never silently erased. Corrections are appended to `site/data/corrections.json`, committed to a signed Ed25519 ledger export, and linked to the superseded version.
2. **Pre-registration & negative results:** Empirical campaigns pre-register falsifiable hypotheses before execution and publish falsified or null outcomes alongside supported findings.
3. **Non-conflation & non-adjudication:** EstCheck reports descriptive structural relationships and bounded uncertainty intervals. It never asserts scientific misconduct, falsification, or truth scores.

## 3. Release & Schema Governance

- **Semantic Versioning:** Core Python APIs and the `EDX` interchange specification follow Semantic Versioning (`0.x` minor releases may add optional fields; breaking schema changes increment the minor version in `0.x` or major version after `1.0`).
- **Immutable tags & artifacts:** Published Git tags (`v0.4.0`, `v0.5.0`, `v0.6.0`, `v0.7.0`) and release archives under `site/releases/` are never rewritten in place.

## 4. Security & Vulnerability Reporting

See `SECURITY.md` for vulnerability reporting instructions and responsible disclosure scope.
