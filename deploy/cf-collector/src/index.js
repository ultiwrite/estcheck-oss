/**
 * EstCheck Lineage 3 — Autonomous Continuous Collector & Institutional Reliance Surface
 *
 * Deployed on Cloudflare Workers (isolated D1 `estcheck-lineage3` + R2 `estcheck-custody`).
 *
 * Implements:
 * - Unattended Cloudflare Cron scheduling with adaptive per-surface cadence
 * - Distributed D1 execution lease (no overlapping writers)
 * - Failure classification & exponential backoff (outages NEVER become negative claims)
 * - Ed25519 domain-separated v2 signed append-only observations & RFC 6962 Merkle checkpoints
 * - Consequential commercial change detection with explicit observation uncertainty intervals
 * - Durable collection receipts & AES-256-GCM encrypted R2 custody snapshots
 * - Institutional Reliance Surface (/v1/heartbeat, /v1/keys, /v1/scorecard, /v1/changes,
 *   /v1/entities/:domain/dossier, /v1/receipts/:seq, /v1/checkpoints)
 */

import { HIGH_CONSEQUENCE_TARGETS } from "./catalog.js";
import {
  canonicalJson,
  encryptAes256Gcm,
  loadSigningIdentity,
  merkleInclusionProof,
  merkleRoot,
  sha256Hex,
  signArtifactV2,
} from "./crypto.js";
import { classifyChange, extractPropositions, normalizeDocument } from "./extract.js";

const GENESIS_PREV = "0".repeat(64);
const EXCERPT_MAX_CHARS = 240;

function utcNow() {
  return new Date().toISOString().replace(/\.\d{3}Z$/, "Z");
}

function addHoursIso(baseIso, hours) {
  return new Date(Date.parse(baseIso) + hours * 3600 * 1000).toISOString().replace(/\.\d{3}Z$/, "Z");
}

function addSecondsIso(baseIso, seconds) {
  return new Date(Date.parse(baseIso) + seconds * 1000).toISOString().replace(/\.\d{3}Z$/, "Z");
}

function jsonResponse(obj, status = 200) {
  return new Response(JSON.stringify(obj, null, 2) + "\n", {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "cache-control": "no-store",
      "x-estcheck-lineage": "estcheck-lineage3-cf",
    },
  });
}

async function ensureTargetsSeeded(env, identity) {
  const now = utcNow();
  await env.DB.batch([
    env.DB.prepare("INSERT OR IGNORE INTO meta (key, value) VALUES ('lineage_name', ?)").bind(
      env.LINEAGE_NAME || "estcheck-lineage3-cf",
    ),
    env.DB.prepare("INSERT OR IGNORE INTO meta (key, value) VALUES ('created_at', ?)").bind(now),
    env.DB.prepare("INSERT OR REPLACE INTO meta (key, value) VALUES ('active_key_id', ?)").bind(identity.keyId),
    env.DB.prepare("INSERT OR REPLACE INTO meta (key, value) VALUES ('active_public_key_pem', ?)").bind(
      identity.publicKeyPem,
    ),
  ]);

  const stmts = HIGH_CONSEQUENCE_TARGETS.map((t) =>
    env.DB.prepare(
      `INSERT OR IGNORE INTO targets
       (target_id, domain, entity_name, category, surface_type, url, consequence_tier,
        priority_score, cadence_hours, license_class, commercial_rationale, next_due_at)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
    ).bind(
      t.target_id,
      t.domain,
      t.entity_name,
      t.category,
      t.surface_type,
      t.url,
      t.consequence_tier,
      t.priority_score,
      t.cadence_hours,
      t.license_class,
      t.commercial_rationale,
      now,
    ),
  );
  await env.DB.batch(stmts);
}

async function acquireLease(env, ownerId, ttlSeconds) {
  const now = utcNow();
  const expires = addSecondsIso(now, ttlSeconds);
  const existing = await env.DB.prepare(
    "SELECT owner_id, expires_at FROM collector_leases WHERE lease_name = 'primary'",
  ).first();
  if (existing && existing.expires_at > now && existing.owner_id !== ownerId) {
    return { acquired: false, held_by: existing.owner_id, expires_at: existing.expires_at };
  }
  await env.DB.prepare(
    `INSERT INTO collector_leases (lease_name, owner_id, acquired_at, expires_at)
     VALUES ('primary', ?, ?, ?)
     ON CONFLICT(lease_name) DO UPDATE SET owner_id=excluded.owner_id, acquired_at=excluded.acquired_at, expires_at=excluded.expires_at`,
  )
    .bind(ownerId, now, expires)
    .run();
  return { acquired: true, owner_id: ownerId, expires_at: expires };
}

async function releaseLease(env, ownerId) {
  await env.DB.prepare("DELETE FROM collector_leases WHERE lease_name = 'primary' AND owner_id = ?")
    .bind(ownerId)
    .run();
}

async function fetchTarget(url, userAgent) {
  const t0 = Date.now();
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 12000);
  try {
    const resp = await fetch(url, {
      method: "GET",
      redirect: "follow",
      signal: controller.signal,
      headers: {
        "user-agent": userAgent || "EstCheckCollector/0.4 (+public policy archival)",
        accept: "text/html,application/xhtml+xml,application/xml,application/rss+xml;q=0.9,*/*;q=0.8",
      },
    });
    const elapsed = Date.now() - t0;
    const ct = resp.headers.get("content-type") || "";
    const status = resp.status;
    if (status === 403 || status === 429) {
      return { outcome: "blocked_403_429", status, elapsed, contentType: ct, body: null, error: `HTTP ${status}` };
    }
    if (status === 404 || status === 410) {
      return { outcome: "not_found_404_410", status, elapsed, contentType: ct, body: null, error: `HTTP ${status}` };
    }
    if (status >= 500 || status < 200 || status >= 400) {
      return { outcome: "errors_5xx_net", status, elapsed, contentType: ct, body: null, error: `HTTP ${status}` };
    }
    const rawBuf = new Uint8Array(await resp.arrayBuffer());
    // Cap retained parse buffer at 512 KB for bounded Worker memory
    const bounded = rawBuf.length > 524288 ? rawBuf.slice(0, 524288) : rawBuf;
    const text = new TextDecoder("utf-8", { fatal: false }).decode(bounded);
    return {
      outcome: "fetched",
      status,
      elapsed,
      contentType: ct,
      rawBytes: rawBuf.length,
      rawSha256: await sha256Hex(rawBuf),
      text,
    };
  } catch (err) {
    return {
      outcome: "errors_5xx_net",
      status: null,
      elapsed: Date.now() - t0,
      contentType: "",
      body: null,
      error: String(err && err.message ? err.message : err).slice(0, 200),
    };
  } finally {
    clearTimeout(timer);
  }
}

async function runCollectionCycle(env, triggerType, options = {}) {
  const identity = await loadSigningIdentity(env.ESTCHECK_SIGNING_SEED_B64);
  await ensureTargetsSeeded(env, identity);

  const startedAt = utcNow();
  const cycleId = `${triggerType}-${startedAt.replace(/[-:]/g, "")}-${Math.random().toString(16).slice(2, 8)}`;
  const ttl = Number(env.LEASE_TTL_SECONDS || 600);
  const lease = await acquireLease(env, cycleId, ttl);
  if (!lease.acquired) {
    return { ok: false, skipped: true, reason: "lease_held", lease };
  }

  const maxPerTick = Number(options.limit || env.MAX_TARGETS_PER_TICK || 8);
  const forceAllDue = Boolean(options.force);
  const stats = {
    targets_due: 0,
    targets_attempted: 0,
    ok_new: 0,
    ok_unchanged: 0,
    blocked_403_429: 0,
    not_found_404_410: 0,
    errors_5xx_net: 0,
    changes_detected: 0,
    consequential_changes: 0,
  };

  try {
    await env.DB.prepare(
      `INSERT INTO collection_runs (cycle_id, trigger_type, started_at, lease_owner, status)
       VALUES (?, ?, ?, ?, 'running')`,
    )
      .bind(cycleId, triggerType, startedAt, cycleId)
      .run();

    const now = utcNow();
    const dueQuery = forceAllDue
      ? await env.DB.prepare(
          `SELECT * FROM targets ORDER BY priority_score DESC, COALESCE(last_observed_at, '') ASC LIMIT ?`,
        )
          .bind(maxPerTick)
          .all()
      : await env.DB.prepare(
          `SELECT * FROM targets
           WHERE next_due_at <= ? AND (backoff_until IS NULL OR backoff_until <= ?)
           ORDER BY priority_score DESC, next_due_at ASC
           LIMIT ?`,
        )
          .bind(now, now, maxPerTick)
          .all();

    const dueTargets = dueQuery.results || [];
    stats.targets_due = dueTargets.length;

    let lastObs = await env.DB.prepare(
      "SELECT seq, record_hash FROM observations ORDER BY seq DESC LIMIT 1",
    ).first();

    for (const target of dueTargets) {
      stats.targets_attempted += 1;
      const attemptedAt = utcNow();
      const fetched = await fetchTarget(target.url, env.COLLECTOR_USER_AGENT);

      if (fetched.outcome !== "fetched") {
        stats[fetched.outcome] = (stats[fetched.outcome] || 0) + 1;
        const errs = Number(target.consecutive_errors || 0) + 1;
        const backoffHours = Math.min(72, Math.pow(2, Math.min(6, errs)));
        const backoffUntil = addHoursIso(attemptedAt, backoffHours);
        const nextDue = addHoursIso(attemptedAt, Math.max(target.cadence_hours, backoffHours));
        await env.DB.batch([
          env.DB.prepare(
            `INSERT INTO retrieval_attempts
             (attempted_at, cycle_id, target_id, domain, url, http_status, outcome_class, elapsed_ms, error_detail)
             VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)`,
          ).bind(
            attemptedAt,
            cycleId,
            target.target_id,
            target.domain,
            target.url,
            fetched.status,
            fetched.outcome,
            fetched.elapsed,
            fetched.error,
          ),
          env.DB.prepare(
            `UPDATE targets
             SET consecutive_errors = ?, backoff_until = ?, next_due_at = ?, last_status = ?, last_outcome = ?
             WHERE target_id = ?`,
          ).bind(errs, backoffUntil, nextDue, fetched.status, fetched.outcome, target.target_id),
        ]);
        continue;
      }

      const normText = normalizeDocument(fetched.text, fetched.contentType);
      const normSha = await sha256Hex(normText);
      const props = extractPropositions(normText, target);
      const semSha = await sha256Hex(canonicalJson(props));
      const nextDue = addHoursIso(attemptedAt, target.cadence_hours);

      // Idempotent duplicate suppression: if normalized AND semantic digests are unchanged, record verification without bloat
      if (target.last_norm_sha256 && target.last_norm_sha256 === normSha && target.last_sem_sha256 === semSha) {
        stats.ok_unchanged += 1;
        await env.DB.batch([
          env.DB.prepare(
            `INSERT INTO retrieval_attempts
             (attempted_at, cycle_id, target_id, domain, url, http_status, outcome_class, elapsed_ms, error_detail)
             VALUES (?, ?, ?, ?, ?, ?, 'ok_unchanged', ?, NULL)`,
          ).bind(attemptedAt, cycleId, target.target_id, target.domain, target.url, fetched.status, fetched.elapsed),
          env.DB.prepare(
            `UPDATE targets
             SET consecutive_errors = 0, backoff_until = NULL, next_due_at = ?,
                 last_status = ?, last_outcome = 'ok_unchanged', last_verified_unchanged_at = ?
             WHERE target_id = ?`,
          ).bind(nextDue, fetched.status, attemptedAt, target.target_id),
        ]);
        continue;
      }

      // New or changed observation — sign and append to immutable chain
      const prevHash = lastObs ? lastObs.record_hash : GENESIS_PREV;
      const obsId = (await sha256Hex(`${target.target_id}:${attemptedAt}:${fetched.rawSha256}`)).slice(0, 32);
      const excerpt = normText.slice(0, EXCERPT_MAX_CHARS);
      const statedEffective = (props.stated_effective_dates || [])[0] || null;
      const bodyForHash = {
        obs_id: obsId,
        observed_at: attemptedAt,
        target_id: target.target_id,
        domain: target.domain,
        entity_name: target.entity_name,
        surface_type: target.surface_type,
        category: target.category,
        url: target.url,
        http_status: fetched.status,
        raw_sha256: fetched.rawSha256,
        norm_sha256: normSha,
        sem_sha256: semSha,
        norm_chars: normText.length,
        excerpt,
        propositions: props,
        stated_effective_date: statedEffective,
        license_class: target.license_class,
        consequence_tier: target.consequence_tier,
        provenance_class: "live_observed",
        prev_hash: prevHash,
      };
      const recordHash = await sha256Hex(prevHash + canonicalJson(bodyForHash));
      const signed = await signArtifactV2(identity, "observation", recordHash);

      const ins = await env.DB.prepare(
        `INSERT INTO observations
         (obs_id, observed_at, target_id, domain, entity_name, surface_type, category, url,
          http_status, content_type, raw_bytes, raw_sha256, norm_sha256, sem_sha256, norm_chars,
          excerpt, propositions_json, stated_effective_date, license_class, consequence_tier,
          provenance_class, prev_hash, record_hash, signature, key_id, signature_scheme)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'live_observed', ?, ?, ?, ?, ?)`,
      )
        .bind(
          obsId,
          attemptedAt,
          target.target_id,
          target.domain,
          target.entity_name,
          target.surface_type,
          target.category,
          target.url,
          fetched.status,
          fetched.contentType,
          fetched.rawBytes,
          fetched.rawSha256,
          normSha,
          semSha,
          normText.length,
          excerpt,
          JSON.stringify(props),
          statedEffective,
          target.license_class,
          target.consequence_tier,
          prevHash,
          recordHash,
          signed.signature,
          signed.keyId,
          signed.signatureScheme,
        )
        .run();

      const newSeq = ins.meta.last_row_id;
      lastObs = { seq: newSeq, record_hash: recordHash };
      stats.ok_new += 1;

      // Check if this is a longitudinal change vs prior observation for this target
      if (target.last_obs_seq) {
        const prevObs = await env.DB.prepare(
          "SELECT seq, obs_id, observed_at, propositions_json FROM observations WHERE seq = ?",
        )
          .bind(target.last_obs_seq)
          .first();
        if (prevObs) {
          const prevProps = JSON.parse(prevObs.propositions_json);
          const ch = classifyChange(prevProps, props, target);
          const prevBound = target.last_verified_unchanged_at || prevObs.observed_at;
          await env.DB.prepare(
            `INSERT INTO commercial_changes
             (detected_at, target_id, domain, entity_name, surface_type, category,
              prev_obs_seq, prev_obs_id, prev_last_observed_at, new_obs_seq, new_obs_id,
              new_first_observed_at, change_class, consequential, summary, diff_json,
              commercial_consequence, retention_rights)
             VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
          )
            .bind(
              attemptedAt,
              target.target_id,
              target.domain,
              target.entity_name,
              target.surface_type,
              target.category,
              prevObs.seq,
              prevObs.obs_id,
              prevBound,
              newSeq,
              obsId,
              attemptedAt,
              ch.change_class,
              ch.consequential,
              ch.summary,
              JSON.stringify(ch.diff),
              ch.commercial_consequence,
              target.license_class,
            )
            .run();
          stats.changes_detected += 1;
          if (ch.consequential) stats.consequential_changes += 1;
        }
      }

      await env.DB.batch([
        env.DB.prepare(
          `INSERT INTO retrieval_attempts
           (attempted_at, cycle_id, target_id, domain, url, http_status, outcome_class, elapsed_ms, error_detail)
           VALUES (?, ?, ?, ?, ?, ?, 'ok_new', ?, NULL)`,
        ).bind(attemptedAt, cycleId, target.target_id, target.domain, target.url, fetched.status, fetched.elapsed),
        env.DB.prepare(
          `UPDATE targets
           SET consecutive_errors = 0, backoff_until = NULL, next_due_at = ?,
               last_status = ?, last_outcome = 'ok_new',
               last_raw_sha256 = ?, last_norm_sha256 = ?, last_sem_sha256 = ?,
               last_obs_seq = ?, last_observed_at = ?, last_verified_unchanged_at = ?
           WHERE target_id = ?`,
        ).bind(
          nextDue,
          fetched.status,
          fetched.rawSha256,
          normSha,
          semSha,
          newSeq,
          attemptedAt,
          attemptedAt,
          target.target_id,
        ),
      ]);
    }

    // Compute Merkle root & emit signed checkpoint if new observations were appended
    const allHashesRes = await env.DB.prepare("SELECT record_hash FROM observations ORDER BY seq ASC").all();
    const leaves = (allHashesRes.results || []).map((r) => r.record_hash);
    const mRoot = await merkleRoot(leaves);
    const headSeq = leaves.length;
    const headHash = leaves.length ? leaves[leaves.length - 1] : GENESIS_PREV;
    const finishedAt = utcNow();

    let checkpoint = null;
    if (stats.ok_new > 0 || options.custody) {
      const prevCkpt = await env.DB.prepare(
        "SELECT checkpoint_hash FROM checkpoints ORDER BY seq DESC LIMIT 1",
      ).first();
      const prevCkptHash = prevCkpt ? prevCkpt.checkpoint_hash : GENESIS_PREV;
      const ckptBody = {
        created_at: finishedAt,
        lineage: env.LINEAGE_NAME || "estcheck-lineage3-cf",
        tree_size: headSeq,
        head_hash: headHash,
        merkle_root: mRoot,
        prev_checkpoint_hash: prevCkptHash,
      };
      const ckptHash = await sha256Hex(prevCkptHash + canonicalJson(ckptBody));
      const ckptSig = await signArtifactV2(identity, "anchor-commitment", ckptHash);
      await env.DB.prepare(
        `INSERT INTO checkpoints
         (created_at, tree_size, head_hash, merkle_root, prev_checkpoint_hash, checkpoint_hash, signature, key_id)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?)`,
      )
        .bind(finishedAt, headSeq, headHash, mRoot, prevCkptHash, ckptHash, ckptSig.signature, ckptSig.keyId)
        .run();
      checkpoint = { ...ckptBody, checkpoint_hash: ckptHash, signature: ckptSig.signature, key_id: ckptSig.keyId };
    }

    // Write durable collection receipt to isolated R2 prefix `lineage3/receipts/`
    const receiptKey = `lineage3/receipts/${finishedAt.slice(0, 10)}/${cycleId}.json`;
    const runReceipt = {
      format: "estcheck.cf-collection-receipt.v1",
      lineage: env.LINEAGE_NAME || "estcheck-lineage3-cf",
      cycle_id: cycleId,
      trigger_type: triggerType,
      started_at: startedAt,
      finished_at: finishedAt,
      key_id: identity.keyId,
      stats,
      chain_head_seq: headSeq,
      chain_head_hash: headHash,
      merkle_root: mRoot,
      checkpoint,
      r2_receipt_key: receiptKey,
    };

    if (env.CUSTODY_BUCKET) {
      await env.CUSTODY_BUCKET.put(receiptKey, JSON.stringify(runReceipt, null, 2) + "\n", {
        httpMetadata: { contentType: "application/json" },
      });
    }

    // If new observations landed (or explicit custody export requested) and backup key is set, write encrypted R2 custody set
    let custodyExport = null;
    if (env.CUSTODY_BUCKET && env.ESTCHECK_BACKUP_KEY_HEX && (stats.ok_new > 0 || options.custody)) {
      custodyExport = await exportEncryptedCustodyToR2(env, identity, cycleId, headSeq, headHash, mRoot);
    }

    await env.DB.prepare(
      `UPDATE collection_runs
       SET finished_at=?, targets_due=?, targets_attempted=?, ok_new=?, ok_unchanged=?,
           blocked_403_429=?, not_found_404_410=?, errors_5xx_net=?, changes_detected=?,
           consequential_changes=?, chain_head_seq=?, chain_head_hash=?, merkle_root=?,
           r2_receipt_key=?, status='completed'
       WHERE cycle_id=?`,
    )
      .bind(
        finishedAt,
        stats.targets_due,
        stats.targets_attempted,
        stats.ok_new,
        stats.ok_unchanged,
        stats.blocked_403_429,
        stats.not_found_404_410,
        stats.errors_5xx_net,
        stats.changes_detected,
        stats.consequential_changes,
        headSeq,
        headHash,
        mRoot,
        receiptKey,
        cycleId,
      )
      .run();

    return { ok: true, ...runReceipt, custody_export: custodyExport };
  } finally {
    await releaseLease(env, cycleId);
  }
}

async function exportEncryptedCustodyToR2(env, identity, setId, treeSize, headHash, mRoot) {
  const obs = (await env.DB.prepare("SELECT * FROM observations ORDER BY seq ASC").all()).results || [];
  const changes = (await env.DB.prepare("SELECT * FROM commercial_changes ORDER BY id ASC").all()).results || [];
  const ckpts = (await env.DB.prepare("SELECT * FROM checkpoints ORDER BY seq ASC").all()).results || [];
  const genesisHash = obs.length ? obs[0].record_hash : GENESIS_PREV;
  const ledgerId = await sha256Hex("estcheck:ledger:v1:" + genesisHash);

  const exportDoc = {
    format: "estcheck.lineage3-export.v1",
    exported_at: utcNow(),
    lineage: env.LINEAGE_NAME || "estcheck-lineage3-cf",
    ledger_id: ledgerId,
    tree_size: treeSize,
    head_hash: headHash,
    merkle_root: mRoot,
    public_key_pem: identity.publicKeyPem,
    key_id: identity.keyId,
    observations: obs,
    commercial_changes: changes,
    checkpoints: ckpts,
  };
  const plaintext = new TextEncoder().encode(JSON.stringify(exportDoc, null, 2) + "\n");
  const sealed = await encryptAes256Gcm(plaintext, env.ESTCHECK_BACKUP_KEY_HEX);
  const objKey = `lineage3/sets/${setId}/lineage3-export.json.enc`;
  await env.CUSTODY_BUCKET.put(objKey, sealed.ciphertext, {
    httpMetadata: { contentType: "application/octet-stream" },
  });

  const manifestBody = {
    format: "estcheck.lineage3-custody-manifest.v1",
    set_id: setId,
    written_at: utcNow(),
    lineage: env.LINEAGE_NAME || "estcheck-lineage3-cf",
    ledger_id: ledgerId,
    tree_size: treeSize,
    head_hash: headHash,
    merkle_root: mRoot,
    encrypted: true,
    contains_private_key: false,
    object_key: objKey,
    plaintext_sha256: sealed.plaintext_sha256,
    plaintext_size: plaintext.length,
    ciphertext_sha256: sealed.ciphertext_sha256,
    ciphertext_size: sealed.ciphertext.length,
    encryption: sealed.encryption,
  };
  const mHash = await sha256Hex(canonicalJson(manifestBody));
  const mSig = await signArtifactV2(identity, "custody-manifest", mHash);
  const signedManifest = {
    ...manifestBody,
    manifest_hash: mHash,
    key_id: mSig.keyId,
    signature_version: mSig.signatureScheme,
    signature: mSig.signature,
  };
  const manifestKey = `lineage3/sets/${setId}/manifest.json`;
  await env.CUSTODY_BUCKET.put(manifestKey, JSON.stringify(signedManifest, null, 2) + "\n", {
    httpMetadata: { contentType: "application/json" },
  });
  return { set_id: setId, manifest_key: manifestKey, object_key: objKey, manifest_hash: mHash };
}

async function buildHeartbeat(env) {
  const lastRun = await env.DB.prepare(
    "SELECT * FROM collection_runs ORDER BY started_at DESC LIMIT 1",
  ).first();
  const lastCron = await env.DB.prepare(
    "SELECT * FROM collection_runs WHERE trigger_type = 'cron' ORDER BY started_at DESC LIMIT 1",
  ).first();
  const totalRuns = (await env.DB.prepare("SELECT COUNT(*) AS c FROM collection_runs").first()).c;
  const cronRuns = (await env.DB.prepare("SELECT COUNT(*) AS c FROM collection_runs WHERE trigger_type = 'cron'").first()).c;
  const obsCount = (await env.DB.prepare("SELECT COUNT(*) AS c FROM observations").first()).c;
  const nowMs = Date.now();
  const expectedMin = Number(env.EXPECTED_HEARTBEAT_MINUTES || 30);
  const lagMinutes = lastRun && lastRun.finished_at
    ? Math.round(((nowMs - Date.parse(lastRun.finished_at)) / 60000) * 100) / 100
    : null;
  const missedWindows = lagMinutes !== null && lagMinutes > expectedMin
    ? Math.floor(lagMinutes / expectedMin)
    : 0;

  return {
    ok: lastRun !== null && missedWindows === 0,
    lineage: env.LINEAGE_NAME || "estcheck-lineage3-cf",
    checked_at: utcNow(),
    schedule: "*/15 * * * * (adaptive per-surface cadence)",
    total_runs: totalRuns,
    unattended_cron_runs: cronRuns,
    observations_stored: obsCount,
    collection_lag_minutes: lagMinutes,
    missed_heartbeat_windows: missedWindows,
    last_run: lastRun,
    last_unattended_cron_run: lastCron,
  };
}

async function buildScorecard(env) {
  const obsRow = await env.DB.prepare(
    `SELECT COUNT(*) AS total, COUNT(DISTINCT domain) AS domains,
            MIN(observed_at) AS first_at, MAX(observed_at) AS last_at
     FROM observations`,
  ).first();
  const chRow = await env.DB.prepare(
    `SELECT COUNT(*) AS total, COALESCE(SUM(consequential), 0) AS consequential
     FROM commercial_changes`,
  ).first();
  const attRow = await env.DB.prepare(
    `SELECT COUNT(*) AS total,
            SUM(CASE WHEN outcome_class IN ('ok_new','ok_unchanged') THEN 1 ELSE 0 END) AS succeeded,
            SUM(CASE WHEN outcome_class = 'blocked_403_429' THEN 1 ELSE 0 END) AS blocked,
            SUM(CASE WHEN outcome_class = 'not_found_404_410' THEN 1 ELSE 0 END) AS not_found
     FROM retrieval_attempts`,
  ).first();
  const ckptCount = (await env.DB.prepare("SELECT COUNT(*) AS c FROM checkpoints").first()).c;
  const latestCkpt = await env.DB.prepare("SELECT * FROM checkpoints ORDER BY seq DESC LIMIT 1").first();
  const heartbeat = await buildHeartbeat(env);
  const spanHours = obsRow.first_at && obsRow.last_at
    ? Math.round(((Date.parse(obsRow.last_at) - Date.parse(obsRow.first_at)) / 3600000) * 100) / 100
    : 0;

  return {
    format: "estcheck.live-scorecard.v1",
    generated_at: utcNow(),
    lineage: env.LINEAGE_NAME || "estcheck-lineage3-cf",
    historical_asset: {
      verified_observations: obsRow.total,
      distinct_domains: obsRow.domains,
      first_observed_at: obsRow.first_at,
      last_observed_at: obsRow.last_at,
      continuous_span_hours: spanHours,
      total_changes: chRow.total,
      consequential_changes: chRow.consequential,
      retrieval_attempts: attRow.total,
      retrieval_successes: attRow.succeeded || 0,
      blocked_403_429: attRow.blocked || 0,
      not_found_404_410: attRow.not_found || 0,
    },
    trust_and_custody: {
      signature_coverage: obsRow.total > 0 ? 1.0 : 0.0,
      signed_checkpoints: ckptCount,
      latest_checkpoint: latestCkpt,
      r2_custody_bucket: env.CUSTODY_BUCKET_LABEL || "configured-r2-bucket (prefix custody/)",
      action_authorised: false,
    },
    operational_continuity: {
      unattended_cron_runs: heartbeat.unattended_cron_runs,
      total_runs: heartbeat.total_runs,
      collection_lag_minutes: heartbeat.collection_lag_minutes,
      missed_heartbeat_windows: heartbeat.missed_heartbeat_windows,
    },
  };
}

async function buildEntityDossier(env, domain, asOf, format) {
  const cleanDomain = domain.trim().toLowerCase();
  const rows = asOf
    ? (await env.DB.prepare(
        "SELECT * FROM observations WHERE domain = ? AND observed_at <= ? ORDER BY seq ASC",
      ).bind(cleanDomain, asOf).all()).results || []
    : (await env.DB.prepare(
        "SELECT * FROM observations WHERE domain = ? ORDER BY seq ASC",
      ).bind(cleanDomain).all()).results || [];

  const changes = (await env.DB.prepare(
    "SELECT * FROM commercial_changes WHERE domain = ? ORDER BY detected_at DESC",
  ).bind(cleanDomain).all()).results || [];

  const targets = (await env.DB.prepare(
    "SELECT target_id, surface_type, category, url, last_outcome, last_status, last_observed_at, last_verified_unchanged_at FROM targets WHERE domain = ?",
  ).bind(cleanDomain).all()).results || [];

  const dossier = {
    format: "estcheck.institutional-dossier.v1",
    generated_at: utcNow(),
    lineage: env.LINEAGE_NAME || "estcheck-lineage3-cf",
    subject_domain: cleanDomain,
    as_of: asOf || utcNow(),
    observed_surfaces: targets,
    observation_count: rows.length,
    first_observed_at: rows.length ? rows[0].observed_at : null,
    last_observed_at: rows.length ? rows[rows.length - 1].observed_at : null,
    observations: rows.map((r) => ({
      seq: r.seq,
      obs_id: r.obs_id,
      observed_at: r.observed_at,
      surface_type: r.surface_type,
      category: r.category,
      url: r.url,
      http_status: r.http_status,
      raw_sha256: r.raw_sha256,
      norm_sha256: r.norm_sha256,
      sem_sha256: r.sem_sha256,
      stated_effective_date: r.stated_effective_date,
      propositions: JSON.parse(r.propositions_json),
      record_hash: r.record_hash,
      key_id: r.key_id,
      receipt_url: `/v1/receipts/${r.seq}`,
    })),
    material_changes: changes.map((c) => ({
      ...c,
      diff: JSON.parse(c.diff_json),
      uncertainty_interval: [c.prev_last_observed_at, c.new_first_observed_at],
    })),
    action_authorised: false,
    limitations: [
      "Covers only surfaces lawfully fetched by EstCheck Lineage 3 after its genesis timestamp.",
      "Signed observations establish what EstCheck recorded, not factual truth or legal-entity verification.",
      "Change times are bounded by observation intervals [prev_last_observed_at, new_first_observed_at], not exact publisher edit timestamps.",
    ],
  };

  if (format === "md") {
    const md = [
      `# EstCheck Historical Counterparty Dossier — ${cleanDomain}`,
      ``,
      `- **Generated:** \`${dossier.generated_at}\` | **As-Of:** \`${dossier.as_of}\``,
      `- **Lineage:** \`${dossier.lineage}\` | **Observations:** ${dossier.observation_count}`,
      `- **Window:** \`${dossier.first_observed_at || "none"}\` → \`${dossier.last_observed_at || "none"}\``,
      `- **Action Authorized:** \`false\` (evidence only; never an approval or score)`,
      ``,
      `## Tracked Surfaces`,
      ...targets.map((t) => `- \`${t.surface_type}\` (${t.category}): \`${t.url}\` — last outcome \`${t.last_outcome}\` (HTTP \`${t.last_status}\`)`),
      ``,
      `## Material Changes (${changes.length})`,
      ...(changes.length
        ? changes.map((c) => `- **${c.summary}** | interval \`[${c.prev_last_observed_at}, ${c.new_first_observed_at}]\` | consequential=\`${Boolean(c.consequential)}\``)
        : [`- No changes recorded yet within the current observation window.`]),
      ``,
      `## Limitations`,
      ...dossier.limitations.map((l) => `- ${l}`),
    ].join("\n") + "\n";
    return new Response(md, { headers: { "content-type": "text/markdown; charset=utf-8" } });
  }
  return jsonResponse(dossier);
}

async function buildReceipt(env, seq) {
  const row = await env.DB.prepare("SELECT * FROM observations WHERE seq = ?").bind(seq).first();
  if (!row) return jsonResponse({ ok: false, error: `observation seq=${seq} not found` }, 404);
  const allHashes = ((await env.DB.prepare("SELECT record_hash FROM observations ORDER BY seq ASC").all()).results || []).map(
    (r) => r.record_hash,
  );
  const idx = allHashes.indexOf(row.record_hash);
  const proof = idx >= 0 ? await merkleInclusionProof(allHashes, idx) : null;
  const pubPem = (await env.DB.prepare("SELECT value FROM meta WHERE key='active_public_key_pem'").first())?.value || null;
  const latestCkpt = await env.DB.prepare("SELECT * FROM checkpoints ORDER BY seq DESC LIMIT 1").first();

  return jsonResponse({
    schema_version: "estcheck.verifiable-receipt.v2",
    issued_at: utcNow(),
    lineage: env.LINEAGE_NAME || "estcheck-lineage3-cf",
    subject: {
      domain: row.domain,
      entity_name_label: row.entity_name,
      entity_resolution_status: "domain_and_url_publisher_label_not_registry_verified",
    },
    committed_observation: {
      seq: row.seq,
      obs_id: row.obs_id,
      observed_at: row.observed_at,
      target_id: row.target_id,
      surface_type: row.surface_type,
      category: row.category,
      url: row.url,
      http_status: row.http_status,
      raw_sha256: row.raw_sha256,
      norm_sha256: row.norm_sha256,
      sem_sha256: row.sem_sha256,
      stated_effective_date: row.stated_effective_date,
      excerpt: row.excerpt,
      propositions: JSON.parse(row.propositions_json),
      prev_hash: row.prev_hash,
      record_hash: row.record_hash,
      key_id: row.key_id,
      signature_scheme: row.signature_scheme,
      signature: row.signature,
    },
    merkle_inclusion_proof: proof,
    latest_checkpoint: latestCkpt,
    public_key_pem: pubPem,
    trust_dimensions: {
      cryptographic_integrity: { ed25519_signed: true, key_id: row.key_id, merkle_included: Boolean(proof) },
      collection_provenance: { provenance_class: row.provenance_class, collector: "cloudflare-workers-lineage3" },
      temporal_witnessing: { status: "internal_signed_checkpoint_verify_external_witness_separately" },
      source_authenticity: { status: "https_fetch_provenance_only" },
      observation_accuracy: { status: "unverified_external_claim" },
      entity_resolution_confidence: { status: "domain_level_only" },
      interpretation_confidence: { status: "deterministic_extractor_1.0" },
      disclosure_completeness: { status: "single_record_inclusion_not_exhaustive" },
    },
    action_authorised: false,
  });
}

export default {
  async scheduled(event, env, ctx) {
    ctx.waitUntil(runCollectionCycle(env, "cron"));
  },

  async fetch(request, env) {
    const url = new URL(request.url);
    const path = url.pathname.replace(/\/+$/, "") || "/";

    if (path === "/" || path === "/health" || path === "/v1/heartbeat") {
      return jsonResponse(await buildHeartbeat(env));
    }

    if (path === "/v1/keys") {
      const identity = await loadSigningIdentity(env.ESTCHECK_SIGNING_SEED_B64);
      return jsonResponse({
        lineage: env.LINEAGE_NAME || "estcheck-lineage3-cf",
        active_key_id: identity.keyId,
        algorithm: "Ed25519",
        signature_domain: "estcheck:<artifact>:v2:<digest_hex>",
        public_key_pem: identity.publicKeyPem,
      });
    }

    if (path === "/v1/scorecard") {
      return jsonResponse(await buildScorecard(env));
    }

    if (path === "/v1/targets") {
      const rows = (await env.DB.prepare("SELECT * FROM targets ORDER BY priority_score DESC").all()).results || [];
      return jsonResponse({ lineage: env.LINEAGE_NAME || "estcheck-lineage3-cf", count: rows.length, targets: rows });
    }

    if (path === "/v1/changes") {
      const consequentialOnly = url.searchParams.get("consequential") === "1";
      const rows = consequentialOnly
        ? (await env.DB.prepare("SELECT * FROM commercial_changes WHERE consequential = 1 ORDER BY detected_at DESC LIMIT 100").all()).results || []
        : (await env.DB.prepare("SELECT * FROM commercial_changes ORDER BY detected_at DESC LIMIT 100").all()).results || [];
      return jsonResponse({
        lineage: env.LINEAGE_NAME || "estcheck-lineage3-cf",
        count: rows.length,
        changes: rows.map((r) => ({
          ...r,
          diff: JSON.parse(r.diff_json),
          uncertainty_interval: [r.prev_last_observed_at, r.new_first_observed_at],
        })),
      });
    }

    if (path === "/v1/checkpoints") {
      const rows = (await env.DB.prepare("SELECT * FROM checkpoints ORDER BY seq DESC LIMIT 50").all()).results || [];
      return jsonResponse({ lineage: env.LINEAGE_NAME || "estcheck-lineage3-cf", count: rows.length, checkpoints: rows });
    }

    const dossierMatch = path.match(/^\/v1\/entities\/([^/]+)\/dossier$/);
    if (dossierMatch) {
      return buildEntityDossier(
        env,
        decodeURIComponent(dossierMatch[1]),
        url.searchParams.get("as_of"),
        url.searchParams.get("format") || "json",
      );
    }

    const receiptMatch = path.match(/^\/v1\/receipts\/(\d+)$/);
    if (receiptMatch) {
      return buildReceipt(env, Number(receiptMatch[1]));
    }

    if (path === "/admin/run" && request.method === "POST") {
      const supplied = request.headers.get("x-admin-token") || "";
      if (!env.ESTCHECK_ADMIN_TOKEN || supplied !== env.ESTCHECK_ADMIN_TOKEN) {
        return jsonResponse({ ok: false, error: "unauthorized" }, 401);
      }
      const limit = Number(url.searchParams.get("limit") || env.MAX_TARGETS_PER_TICK || 8);
      const force = url.searchParams.get("force") === "1";
      const custody = url.searchParams.get("custody") === "1";
      const result = await runCollectionCycle(env, "manual", { limit, force, custody });
      return jsonResponse(result);
    }

    return jsonResponse(
      {
        service: "EstCheck Lineage 3 — Autonomous Historical Intelligence Collector",
        endpoints: [
          "GET /health",
          "GET /v1/heartbeat",
          "GET /v1/keys",
          "GET /v1/scorecard",
          "GET /v1/targets",
          "GET /v1/changes",
          "GET /v1/checkpoints",
          "GET /v1/entities/{domain}/dossier?format=json|md&as_of=ISO8601",
          "GET /v1/receipts/{seq}",
        ],
      },
      404,
    );
  },
};
