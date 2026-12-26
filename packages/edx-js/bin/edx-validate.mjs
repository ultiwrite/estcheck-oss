#!/usr/bin/env node
// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 DWS Offshore Fund
import { readFileSync, writeFileSync } from "node:fs";
import { validateEdxJsonString, migrateV01ToV02, migrateToV03 } from "../src/index.mjs";

const args = process.argv.slice(2);
if (args.length === 0 || args.includes("-h") || args.includes("--help")) {
  console.error("Usage: edx-validate.mjs [--migrate-v02|--migrate-v03] [--out <file>] <bundle.edx.json>");
  process.exit(2);
}

const doMigrateV02 = args.includes("--migrate-v02");
const doMigrateV03 = args.includes("--migrate-v03");
const outIdx = args.indexOf("--out");
const outPath = outIdx >= 0 ? args[outIdx + 1] : null;
const filePath = args.filter(
  (a, i) => a !== "--migrate-v02" && a !== "--migrate-v03" && a !== "--out" && !(outIdx >= 0 && i === outIdx + 1)
)[0];

if (!filePath) {
  console.error("Error: missing input file path");
  process.exit(2);
}

const rawBytes = readFileSync(filePath);
const res = await validateEdxJsonString(new Uint8Array(rawBytes));

if (doMigrateV02 || doMigrateV03) {
  if (!res.ok) {
    console.log(JSON.stringify(res, null, 2));
    process.exit(1);
  }
  const doc = JSON.parse(rawBytes.toString("utf8"));
  const migrated = doMigrateV03 ? await migrateToV03(doc) : await migrateV01ToV02(doc);
  const text = JSON.stringify(migrated, null, 2) + "\n";
  if (outPath) {
    writeFileSync(outPath, text, "utf8");
  } else {
    process.stdout.write(text);
  }
  process.exit(0);
}

console.log(JSON.stringify(res, null, 2));
process.exit(res.ok ? 0 : 1);
