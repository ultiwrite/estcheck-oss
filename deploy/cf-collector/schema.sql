-- EstCheck Lineage 3 (Cloudflare D1) — Economically Consequential Continuous Collector
-- Strictly distinct successor lineage; never impersonates Lineage 1 (7614afc471b9ff75)
-- or Lineage 2 (137217a6300b7c57).

CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS targets (
  target_id TEXT PRIMARY KEY,
  domain TEXT NOT NULL,
  entity_name TEXT NOT NULL,
  category TEXT NOT NULL,
  surface_type TEXT NOT NULL,
  url TEXT NOT NULL,
  consequence_tier INTEGER NOT NULL,
  priority_score REAL NOT NULL,
  cadence_hours REAL NOT NULL,
  license_class TEXT NOT NULL,
  commercial_rationale TEXT NOT NULL,
  next_due_at TEXT NOT NULL,
  consecutive_errors INTEGER NOT NULL DEFAULT 0,
  backoff_until TEXT,
  last_status INTEGER,
  last_outcome TEXT,
  last_raw_sha256 TEXT,
  last_norm_sha256 TEXT,
  last_sem_sha256 TEXT,
  last_obs_seq INTEGER,
  last_observed_at TEXT,
  last_verified_unchanged_at TEXT
);

CREATE TABLE IF NOT EXISTS observations (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  obs_id TEXT NOT NULL UNIQUE,
  observed_at TEXT NOT NULL,
  target_id TEXT NOT NULL,
  domain TEXT NOT NULL,
  entity_name TEXT NOT NULL,
  surface_type TEXT NOT NULL,
  category TEXT NOT NULL,
  url TEXT NOT NULL,
  http_status INTEGER NOT NULL,
  content_type TEXT,
  raw_bytes INTEGER NOT NULL,
  raw_sha256 TEXT NOT NULL,
  norm_sha256 TEXT NOT NULL,
  sem_sha256 TEXT NOT NULL,
  norm_chars INTEGER NOT NULL,
  excerpt TEXT NOT NULL,
  propositions_json TEXT NOT NULL,
  stated_effective_date TEXT,
  license_class TEXT NOT NULL,
  consequence_tier INTEGER NOT NULL,
  provenance_class TEXT NOT NULL,
  prev_hash TEXT NOT NULL,
  record_hash TEXT NOT NULL UNIQUE,
  signature TEXT NOT NULL,
  key_id TEXT NOT NULL,
  signature_scheme INTEGER NOT NULL DEFAULT 2
);

CREATE INDEX IF NOT EXISTS idx_obs_domain ON observations(domain, seq);
CREATE INDEX IF NOT EXISTS idx_obs_target ON observations(target_id, seq);

CREATE TABLE IF NOT EXISTS commercial_changes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  detected_at TEXT NOT NULL,
  target_id TEXT NOT NULL,
  domain TEXT NOT NULL,
  entity_name TEXT NOT NULL,
  surface_type TEXT NOT NULL,
  category TEXT NOT NULL,
  prev_obs_seq INTEGER NOT NULL,
  prev_obs_id TEXT NOT NULL,
  prev_last_observed_at TEXT NOT NULL,
  new_obs_seq INTEGER NOT NULL,
  new_obs_id TEXT NOT NULL,
  new_first_observed_at TEXT NOT NULL,
  change_class TEXT NOT NULL,
  consequential INTEGER NOT NULL,
  summary TEXT NOT NULL,
  diff_json TEXT NOT NULL,
  commercial_consequence TEXT NOT NULL,
  retention_rights TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_changes_domain ON commercial_changes(domain, detected_at);

CREATE TABLE IF NOT EXISTS retrieval_attempts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  attempted_at TEXT NOT NULL,
  cycle_id TEXT NOT NULL,
  target_id TEXT NOT NULL,
  domain TEXT NOT NULL,
  url TEXT NOT NULL,
  http_status INTEGER,
  outcome_class TEXT NOT NULL,
  elapsed_ms INTEGER NOT NULL,
  error_detail TEXT
);

CREATE INDEX IF NOT EXISTS idx_attempts_cycle ON retrieval_attempts(cycle_id);

CREATE TABLE IF NOT EXISTS collection_runs (
  cycle_id TEXT PRIMARY KEY,
  trigger_type TEXT NOT NULL,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  lease_owner TEXT NOT NULL,
  targets_due INTEGER NOT NULL DEFAULT 0,
  targets_attempted INTEGER NOT NULL DEFAULT 0,
  ok_new INTEGER NOT NULL DEFAULT 0,
  ok_unchanged INTEGER NOT NULL DEFAULT 0,
  blocked_403_429 INTEGER NOT NULL DEFAULT 0,
  not_found_404_410 INTEGER NOT NULL DEFAULT 0,
  errors_5xx_net INTEGER NOT NULL DEFAULT 0,
  changes_detected INTEGER NOT NULL DEFAULT 0,
  consequential_changes INTEGER NOT NULL DEFAULT 0,
  chain_head_seq INTEGER NOT NULL DEFAULT 0,
  chain_head_hash TEXT,
  merkle_root TEXT,
  r2_receipt_key TEXT,
  status TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS collector_leases (
  lease_name TEXT PRIMARY KEY,
  owner_id TEXT NOT NULL,
  acquired_at TEXT NOT NULL,
  expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS checkpoints (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  created_at TEXT NOT NULL,
  tree_size INTEGER NOT NULL,
  head_hash TEXT NOT NULL,
  merkle_root TEXT NOT NULL,
  prev_checkpoint_hash TEXT NOT NULL,
  checkpoint_hash TEXT NOT NULL UNIQUE,
  signature TEXT NOT NULL,
  key_id TEXT NOT NULL
);
