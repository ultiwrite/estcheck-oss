# `@estcheck/edx` — Independent JavaScript / TypeScript EDX Validator

SPDX-License-Identifier: Apache-2.0 · Copyright 2026 DWS Offshore Fund

Zero-dependency ESM reference implementation of **Evidence Dependency Exchange (`EDX v0.1` & `v0.2`)** for Node.js (`>=20`) and modern WebCrypto browsers. Implements `edx-jcs-v1` deterministic canonicalization, SHA-256 verification, version negotiation, custom relation vocabularies, contextual non-conflation, conflict checking, and lossless `v0.1 -> v0.2` migration independently of Python.

## Usage

```js
import { readFileSync } from "node:fs";
import { validateEdxBundle, migrateV01ToV02 } from "./src/index.mjs";

const doc = JSON.parse(readFileSync("../../conformance/edx-v0.2/01_valid_v02_minimal.edx.json", "utf8"));
const result = await validateEdxBundle(doc);
console.log(result.ok, result.computed_sha256);
```

CLI:

```bash
node ./bin/edx-validate.mjs ../../conformance/edx-v0.2/01_valid_v02_minimal.edx.json
```
