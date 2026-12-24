# Durable acquisition

The corpus was lost once. This document is about the mechanism that exists because of
that loss, and about what it does not protect against.

## What failed

Acquisition ran as a detached process (`ops/accumulate_loop.py`) inside a sandbox. The
process was unbounded, kept its ledger and its private signing key on that host, and was
never restarted by anything. When the host went away, three things went with it:

- the ledger past its last export,
- the private key, which had no off-host copy by design,
- the ability to continue the same ledger at all.

The failure was not a bug in the collector. It was an architecture in which the only
copy of the accumulating asset lived on a machine nobody was responsible for.

## What runs now

`ops/acquire_cycle.py` is one cycle treated as a replaceable unit. A durable scheduler
starts it on an empty machine; it must rebuild enough state to continue, not restart.

| Concern | Mechanism | What it actually guarantees |
|---|---|---|
| Restart after host loss | `restore_bootstrap` restores the newest published custody set, including its public keyring | a fresh runner continues the same ledger, and can authenticate its history |
| Two writers | `concurrency` group plus an expiring lease file naming the cycle | a second writer is refused, not serialised |
| Duplicate windows | cycle identifiers derived from the interval window, and a completed-cycle checkpoint | re-running the same window is a no-op, not a second observation |
| Runaway children | each child in its own process group, group-killed on timeout, reaped before the cycle reports | a hung fetch cannot leave un-reaped processes behind |
| Silent stalls | `acquisition-state.json` records the last completed cycle and the next expected one | a missed window is a reported gap, not an absence of noise |
| Corpus durability | a rolling `custody-latest` release holding the ledger, its public keyring and a manifest of digests | survives runner loss; does not survive repository deletion |
| Independent check | a separate job downloads the published set, checks every object against the manifest, restores it in an empty home and verifies the commitment's RFC 3161 token against the published keyring | verification does not trust the cycle's own report |
| External time | the cycle's anchor and RFC 3161 token are copied into the custody set and published with it | a timestamp a third party cannot re-verify is a claim about a timestamp |

## The signing key

The seed is supplied through `ESTCHECK_KEY_SEED_B64` and stored in the Actions cache. It
is never committed and never placed in a release or artifact. That has a consequence that
must be stated rather than hidden: **anyone who can write to this repository can add a
workflow that reads the cache.** That is the same trust boundary a repository secret has,
so the cache is not weaker than the alternative — but it is not stronger either, and it is
evictable.

Eviction and loss are handled as a first-class event, not as a silent fork:

1. the retired public key is archived under `keys/archive/`, so every record it signed
   still verifies;
2. the new key is recorded in `signing.action` and `signing.predecessor_key_id` in the
   cycle report;
3. the public keyring published in the custody set contains both keys.

A rotation is therefore visible in the record. What it costs is continuity of author
identity across the gap: two key ids signed one chain. Nothing is re-signed and no earlier
record is rewritten.

## Failure modes that remain

- **Cache eviction** rotates the key. History stays verifiable; authorship does not stay single.
- **Repository deletion** destroys the published custody stream. A second provider was not
  provisioned, and this document does not claim one exists.
- **Six-hour cadence** is a choice about politeness and cost, not a measurement of source
  volatility. A page that changes every hour is observed as changing between windows.
- **Actions is not an always-on host.** A scheduled workflow can be delayed by GitHub, and a
  disabled workflow stops acquisition entirely. `missed_cycles` in the cycle report is how
  that becomes visible.
- **Each cycle anchors and stamps, but the tokens were previously published nowhere.** The
  ledger row recorded a token digest and serial; the DER token itself stayed in the
  runner's working directory and was discarded with the runner. The custody set now
  carries the commitment, the token and the sidecar, and the verify job re-verifies
  them against the keyring in the published set. A cycle that produces no timestamped
  commitment says so in its manifest instead of leaving the field empty.

## Operating it

```bash
# one cycle by hand, against a checkout
python3 ops/acquire_cycle.py --home .estcheck-home --baseline custody/baseline

# what the last cycle did
cat .estcheck-home/acquisition-cycle.json

# what the next cycle will think the schedule was
cat .estcheck-home/acquisition-state.json

# verify a published set without the original host
mkdir -p /tmp/set /tmp/home
gh release download custody-latest --dir /tmp/set --pattern 'ledger.db*'
ESTCHECK_HOME=/tmp/home python3 ledger.py restore --src /tmp/set/ledger.db
```

A restore reports `signing_capable: false`. That is the guarantee, not a defect: a copy of
the corpus must not be able to extend it.

## The fork of 2026-12-13T09:05Z, and the fix

The first production cycle on `main` did not continue the chain the proof stream had
built. It restored the committed baseline instead and appended from there, so one
ledger identity produced two signed chains:

| Stream | Parent restored | Records | Head |
|---|---|---|---|
| `custody-proof` (feature branch) | previous `custody-proof` release | 97 | `6a9cf520…` |
| `custody-latest` (main) | committed baseline (90) | 93 | `da6d1544…` |

Both verify. Both are signed. Together they are a fork, and the cause was structural,
not incidental: `CUSTODY_TAG` was derived from the ref, so a branch run and a main run
had different parents available and there was no mechanism by which either could
notice the other existed. The lease protects one data directory; it cannot protect two
streams that never meet.

The fix is one stream for every ref. A proof run now appends to `custody-latest` like
any other, so the shared parent plus the lease makes a second writer impossible instead
of merely unlikely. `custody-proof` is left in place as the historical record of the
branch lane; it is not appended to again, and the observation that it holds beyond
record 90 are not on the canonical chain. They remain individually verifiable and are
described as a divergent prefix rather than folded into the main history.

What this cost: four observations acquired on the branch lane at 08:35–08:50 are not in
the canonical chain. What it would have cost to leave it: an accumulating asset that
silently becomes several assets, each looking healthy on its own.
