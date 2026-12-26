#!/usr/bin/env node
// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 DWS Offshore Fund
// Minimal zero-dependency JavaScript/ESM EDX v0.3.0 validator example.

import { readFileSync } from "node:fs";
import { validateEdxJsonString } from "../../packages/edx-js/src/index.mjs";

const target = process.argv[2] || "conformance/edx-v0.3/001_valid_minimal_v03.edx.json";
const raw = readFileSync(target, "utf8");
const result = await validateEdxJsonString(raw);
console.log(JSON.stringify({ file: target, ok: result.ok, edx_version: result.edx_version, sha256: result.computed_sha256, error_codes: result.error_codes }, null, 2));
process.exit(result.ok ? 0 : 1);
