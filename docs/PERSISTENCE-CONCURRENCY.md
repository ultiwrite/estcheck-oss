# Persistence concurrency — what is guaranteed, and what is not

One SQLite database, one hash-chained observation table, Ed25519 signatures per record. This
document states the actual guarantee after the 2026-12-13 audit.

## The defect that existed

`append_observation` read the chain head, built the record, then inserted and committed. Two
concurrent writers could read the same head and both link to it, forking the chain. A
process-local re-entrant lock fixed the in-process case only.

Two further defects were found while testing across processes:

1. **Key generation race.** Two processes starting against an empty keys directory could each
   generate a keypair; the last writer won the files, and records signed by the other process
   became unverifiable. Now key generation takes an `O_EXCL` lock, re-checks the files after
   acquiring it, and installs the keypair with atomic `os.replace`.
2. **Busy/locked errors surfaced as crashes.** They are now absorbed by a bounded retry
   (6 attempts, linear backoff) on top of SQLite's 10-second busy timeout.

## The guarantee now

- `append_observation` performs the head read and the insert inside one `BEGIN IMMEDIATE`
  transaction. SQLite allows one writer at a time, so the head cannot be read by a second writer
  while the first is committing.
- Every write method is serialised by a process-local re-entrant lock, so threads sharing the
  connection cannot interleave a head read with a commit from another method.
- Verified by `tests/test_concurrency.py`, which uses **separate OS processes**: three workers ×
  four appends produce twelve records, one key, an unbroken chain, full authentication, no lost
  observations, no duplicate assertion identities, and a reader that never observed a partial
  record.

## What is *not* guaranteed

- **Multiple simultaneous collectors.** Nothing coordinates two collector processes over the same
  cohort. They will not fork the chain, but they will duplicate requests and interleave
  surface-policy updates. The supported topology is one writer at a time: the API process, the
  collector, or a monitor pass — not several of each.
- **Distributed writers.** SQLite on a local filesystem does not provide multi-host safety. A
  network filesystem with multiple writers is not supported.
- **Backup during writes.** `backup()` copies the database file; it is safe against a live writer
  only because SQLite's WAL and the copy's verification step catch torn state, and a restore is
  refused if the chain does not verify. A consistent point-in-time copy should be taken from a
  quiesced writer or via SQLite's backup API; a scheduled backup should therefore run outside the
  collection window.
- **Worker restart mid-collection.** A killed worker leaves retrieval attempts and stored
  observations up to the last commit; a collection run stays `running` and is not rewritten. That
  is deliberate: the run's partial state is a fact, not a transaction.
- **Checkpoint/counters.** Collection counters are written once at run completion. A crash loses
  the counters, not the observations. No checkpoint ever advances past committed records.

## Operating rule

Run **one** writer process at a time. The daily script (verify → collect → monitors → anchor) and
the API may run concurrently with respect to *reads*, and the append path is safe under SQLite's
writer serialisation, but collection runs themselves should not overlap. If a deployed topology
needs parallel collection, it needs a queue and a single writer, not more writers.
