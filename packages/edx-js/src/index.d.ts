// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 DWS Offshore Fund

export type EdxEpistemicStatus = "OBSERVED" | "INFERRED" | "UNRESOLVED";
export type EdxGraphCompleteness = "complete" | "partial_snapshot" | "delta_patch";
export type EdxEpistemicCategory = "primary_epistemic" | "contextual_non_sufficient" | "corroboration";

export interface EdxValidationResult {
  ok: boolean;
  edx_version?: string;
  content_sha256_verified: boolean;
  computed_sha256?: string;
  evidence_count?: number;
  foundation_count?: number;
  relation_count?: number;
  ancestry_edge_count?: number;
  withdrawal_count?: number;
  conflict_count?: number;
  custom_vocab_count?: number;
  error_codes: string[];
  errors: string[];
  warnings: string[];
}

export const CORE_RELATIONS: ReadonlySet<string>;
export const CONTEXTUAL_RELATIONS: ReadonlySet<string>;
export const VALID_DERIVATION_KINDS: ReadonlySet<string>;
export const VALID_WITHDRAWAL_TYPES: ReadonlySet<string>;

export function canonicalizeJcs(value: unknown): string;
export function canonicalEdxPayloadString(doc: Record<string, unknown>): string;
export function computeEdxContentSha256(doc: Record<string, unknown>): Promise<string>;
export function validateEdxBundle(doc: unknown): Promise<EdxValidationResult>;
export function validateEdxJsonString(rawInput: string | Uint8Array): Promise<EdxValidationResult>;
export function migrateV01ToV02(
  docV01: Record<string, unknown>,
  options?: { graphCompleteness?: EdxGraphCompleteness; scopeBoundary?: Record<string, unknown> | null }
): Promise<Record<string, unknown>>;
export function migrateToV03(
  doc: Record<string, unknown>,
  options?: { graphCompleteness?: EdxGraphCompleteness; scopeBoundary?: Record<string, unknown> | null }
): Promise<Record<string, unknown>>;
