#!/usr/bin/env node
// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 DWS Offshore Fund
import { readFileSync } from "node:fs";
import { validateEdxBundle } from "../src/index.mjs";

const file = process.argv[2];
if (!file) {
  console.error("Usage: edx-validate-js <bundle.edx.json>");
  process.exit(2);
}

let doc;
try {
  doc = JSON.parse(readFileSync(file, "utf8"));
} catch (err) {
  console.log(JSON.stringify({ ok: false, error_codes: ["INVALID_ROOT"], errors: [err.message] }, null, 2));
  process.exit(1);
}

const res = await validateEdxBundle(doc);
console.log(JSON.stringify(res, null, 2));
process.exit(res.ok ? 0 : 1);
