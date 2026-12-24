# EstCheck Architecture

EstCheck is organized around a single canonical core package (`estcheck/`) so
every transport — CLI (`estcheck` / `ledger.py`), REST API (`estcheck/api.py`),
and MCP server (`estcheck/mcp_server.py`) — delegates to the same persistence,
cryptography, and verification primitives.

## System Architecture

```mermaid
flowchart TB
    subgraph Inputs["Observation & Input Layer"]
        SRC["Public Sources\n(RDAP, crt.sh, FDIC, Wayback, HTTPS)"]
        NET["Pinned-IP Netguard\n(netguard.py — HTTPS:443 SSRF Guard)"]
        EXT["Deterministic Extractors\n(assertions.py, propositions.py, structure.py)"]
        SRC --> NET --> EXT
    end

    subgraph Core["Canonical Evidence Core (estcheck/)"]
        TRUST["Trust Primitives\n(trust.py — Ed25519 v2 Domains)"]
        LEDGER["SQLite WAL Ledger\n(ledger.py — BEGIN IMMEDIATE)"]
        MERKLE["RFC 6962 Merkle Engine\n(merkle.py — Inclusion & Consistency)"]
        ENGINE["Evaluation & Policy Engine\n(engine.py, policy.py, primitives.py, profiles.py)"]
        EXCHANGE["Interchange & Case Control\n(receipt.py, evidence.py, deliverable.py, case_control.py)"]
        CUSTODY["Encrypted Custody\n(custody.py, s3_custody.py, corpus.py)"]
        WITNESS["Anchors & Witnessing\n(anchor.py, timestamp.py)"]

        EXT --> LEDGER
        TRUST --> LEDGER
        TRUST --> EXCHANGE
        TRUST --> CUSTODY
        TRUST --> WITNESS
        LEDGER --> MERKLE
        LEDGER --> ENGINE
        LEDGER --> EXCHANGE
        LEDGER --> CUSTODY
        LEDGER --> WITNESS
    end

    subgraph Surfaces["Transports & Independent Verifiers"]
        CLI["CLI (estcheck / ledger.py)"]
        REST["REST API (api.py + docs/openapi.json)"]
        MCP["MCP Server (mcp_server.py — stdio)"]
        INTEROP["Read-Only Consumer Client (interop.py)"]
        VERIFY["Offline Verifiers\n(verify_export.py, verify_standalone.py, ops/verify_anchor.py)"]
    end

    Core --> CLI
    Core --> REST
    Core --> MCP
    Core --> INTEROP
    EXCHANGE --> VERIFY
    WITNESS --> VERIFY
    MERKLE --> VERIFY
```

## Key Design Invariants

1. **Single Trust Layer (`estcheck/trust.py`)**: All signing and verification
   flows pass through one domain-separated Ed25519 layer.
2. **Strict Separation of Four Clocks**: Observation time (`T1`), issuance time
   (`T2`), delivery time (`T3`), and relying-party decision time (`T4`) are
   recorded separately and never conflated.
3. **Verify-Only Restore Custody**: Restoring any backup or custody set never
   copies a private key. Restored nodes boot in `verify_only` mode and refuse
   appends until an operator explicitly installs a key and records
   `estcheck key-activate "<authorization>"`.
4. **No LLM in the Deterministic Evidence Path**: Retrieved third-party web
   content is treated strictly as untrusted data, never as instructions.
5. **Single-Writer SQLite Persistence**: Chain appends execute inside
   `BEGIN IMMEDIATE` transactions (see
   [`docs/PERSISTENCE-CONCURRENCY.md`](PERSISTENCE-CONCURRENCY.md)).

## Deployment Topologies

```mermaid
flowchart LR
    subgraph SelfHosted["Self-Hosted VPS / Docker"]
        PROXY["TLS Reverse Proxy\n(Caddy / nginx)"] --> API["estcheck serve\n127.0.0.1:8080"]
        CRON["Scheduled Collector\n(ops/scheduled_run.py)"] --> DB["/data/ledger.db\n+ keys/ (0600)"]
        API --> DB
        DB --> OFFBOX["Encrypted Off-Box Custody\n(S3 / Cloudflare R2 / Backblaze B2)"]
        DB --> TSA["External Witnesses\n(RFC 3161 TSA + OpenTimestamps)"]
    end

    subgraph Edge["Optional Serverless Edge Collector (deploy/cf-collector)"]
        CFW["Cloudflare Worker\n(Cron + WebCrypto Ed25519)"] --> D1["Cloudflare D1\n(Observations + Checkpoints)"]
        CFW --> R2["Cloudflare R2\n(AES-256-GCM Snapshots)"]
    end
```

## Module Map

| Area | Modules |
|---|---|
| Ledger & cryptography | `estcheck/ledger.py`, `estcheck/trust.py`, `estcheck/merkle.py`, `estcheck/config.py` |
| Collection & extraction | `estcheck/sources.py`, `estcheck/netguard.py`, `estcheck/collection.py`, `estcheck/observation.py`, `estcheck/assertions.py`, `estcheck/propositions.py`, `estcheck/structure.py`, `estcheck/cadence.py`, `estcheck/orchestrator.py` |
| Temporal & change analysis | `estcheck/temporal.py`, `estcheck/changes.py`, `estcheck/consequence.py`, `estcheck/asymmetry.py` |
| Assessment, policy & attestation | `estcheck/engine.py`, `estcheck/verdict.py`, `estcheck/verdicts.py`, `estcheck/claims.py`, `estcheck/policy.py`, `estcheck/primitives.py`, `estcheck/profiles.py`, `estcheck/attestation.py`, `estcheck/delegation.py`, `estcheck/outcomes.py`, `estcheck/entities.py` |
| Receipts, packs & case control | `estcheck/receipt.py`, `estcheck/evidence.py`, `estcheck/deliverable.py`, `estcheck/comparison.py`, `estcheck/product.py`, `estcheck/case_control.py`, `estcheck/case_batch.py`, `estcheck/case_batch_verify.py` |
| Custody, anchoring & verification | `estcheck/anchor.py`, `estcheck/timestamp.py`, `estcheck/commitments.py`, `estcheck/cleanroom.py`, `estcheck/custody.py`, `estcheck/s3_custody.py`, `estcheck/corpus.py`, `estcheck/provenance.py`, `estcheck/scarcity.py` |
| Transports & interop | `estcheck/api.py`, `estcheck/mcp_server.py`, `estcheck/interop.py`, `estcheck/notify.py`, `estcheck/clientip.py` |
