# `edx-go` — Independent Go Reference Validator for EDX v0.1 & v0.2

SPDX-License-Identifier: Apache-2.0 · Copyright 2026 DWS Offshore Fund

Zero-dependency Go 1.24 standard-library validator for **Evidence Dependency Exchange (`EDX v0.1` & `v0.2`)**. Independently implements `edx-jcs-v1` canonical JSON serialization, SHA-256 integrity checking, version negotiation, custom relation vocabularies, contextual non-conflation, and conflict verification without invoking Python or JavaScript.

## Usage

```bash
cd packages/edx-go
go run ./cmd/edx-validate ../../conformance/edx-v0.2/01_valid_v02_minimal.edx.json
```
