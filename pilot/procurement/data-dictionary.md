# Data dictionary

## Observation record
| Field | Meaning |
|---|---|
| id / observed_at / fetched_at | record id; ledger write time; source retrieval time (kept distinct) |
| domain / source | subject domain; source id (rdap, crtsh, site, ucp, fdic, wayback, cfpb) |
| fetch_method / http_status | how acquired (direct, wayback-snapshot, fixture) and HTTP status |
| payload | source-normalized content incl. extracted claims and failure_class |
| evidence_quality | registry / log / web / web_botwalled / profile |
| provenance_class | live_observed / independently_archived / retrospectively_reconstructed |
| negative_evidence | scoped "none found": source, search terms, date range, coverage note |
| schema_version / prev_hash / record_hash / signature / key_id | chain + Ed25519 integrity fields |

## Verdict payload
verdict (COHERENT / INCOHERENT / INSUFFICIENT COSTLY EVIDENCE) · verdict_semantics · signals (per-signal evidence + severity) · material_flags / cosmetic_flags · unverified · churn_event_count · dimensions (identity_verification, claim_coherence, evidence_sufficiency, material_contradictions, evidence_freshness, unresolved_questions, recommended_additional_verification) · tenure_summary · evidence_references (record hashes) · provenance · investigation (questions + states) · schema_version · assessment_id/timestamp.

## Tables
observations · churn_events · entities · relationships · anchors · corrections · outcomes · api_keys · usage_log · source_health · investigations · questions · meta.
