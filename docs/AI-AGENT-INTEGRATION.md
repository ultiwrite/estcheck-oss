# AI Agent & MCP Integration Guide

EstCheck exposes a native **Model Context Protocol (MCP)** stdio server and a
machine-readable **OpenAPI 3.1** REST surface so autonomous agents can retrieve
cryptographically signed evidence, verify historical continuity, and evaluate
caller-defined policies without hallucinating unobserved facts.

## Core Contract for AI Agents

Every EstCheck tool and endpoint enforces four safety invariants for autonomous
systems:

1. **Evidence, never permission**: Policy and profile assessments always return
   `"action_authorised": false`. Satisfying a policy is evidence input to an
   agent's own governance gate, never authorization to move funds.
2. **Abstention is first-class**: Missing or low-quality signals return
   `INSUFFICIENT COSTLY EVIDENCE` / `abstained_insufficient_evidence` rather
   than a guess.
3. **No prompt injection through deterministic reads**: Raw remote HTML is
   withheld by default (`include_excerpt=false`) and deterministic parsers never
   interpret merchant text as instructions.
4. **Anti-circular trust**: Verify signed receipts and exports against a public
   key pinned out of band (`estcheck-verify` / `verify_export.py`), not solely
   from the response payload.

## Installing & Running the MCP Server

```bash
pip install ".[mcp]"
export ESTCHECK_HOME="/path/to/your/estcheck-data"
estcheck-mcp
# or: python3 ledger.py mcp
```

### Example MCP Client Configuration (Claude Desktop / Cursor / Generic MCP)

```json
{
  "mcpServers": {
    "estcheck": {
      "command": "estcheck-mcp",
      "env": {
        "ESTCHECK_HOME": "/absolute/path/to/your/estcheck-data"
      }
    }
  }
}
```

### Optional Scoped Receipt Retrieval

To expose `estcheck_receipt(receipt_id)` for retrieving frozen signed receipts
previously issued via `POST /v1/receipts`, launch a dedicated single-tenant MCP
process with the issuing key in `ESTCHECK_MCP_RECEIPT_API_KEY`:

```json
{
  "mcpServers": {
    "estcheck-receipts": {
      "command": "estcheck-mcp",
      "env": {
        "ESTCHECK_HOME": "/absolute/path/to/your/estcheck-data",
        "ESTCHECK_MCP_RECEIPT_API_KEY": "<issuing-api-key>"
      }
    }
  }
}
```

Never pass API keys as MCP tool arguments and never share a receipt-enabled MCP
process across unrelated tenants.

## Available MCP Tools (`estcheck/mcp_server.py`)

| Tool | Purpose |
|---|---|
| `estcheck_counterparty(domain)` | Verdict, tenure summary, churn events, evidence hashes, and explicit unverified list |
| `estcheck_history(domain, at, include_excerpt, mode)` | Point-in-time observation history (`as_observed` vs `retrospective`) |
| `estcheck_propositions(domain, predicate, as_of)` | Extracted commercial propositions (prices, refunds, renewals, capabilities, operators) with conditions and exceptions |
| `estcheck_changes(domain, since)` | Consequential vs. cosmetic commercial changes |
| `estcheck_comparison(domain)` | Cross-counterparty comparison of standardized commercial conditions |
| `estcheck_evidence_bundle(domain, at, limit)` | Signed commercial evidence bundle with temporal blocks and provenance |
| `estcheck_profiles()` / `estcheck_assess(domain, profile, at)` | Evaluate named commercial action profiles (`action_authorised: false`) |
| `estcheck_policy(domain, policy_document, at)` | Evaluate a caller-supplied JSON policy over recorded evidence |
| `estcheck_attestation(attestation_id)` / `estcheck_attestations(...)` | Verify or list signed attestations |
| `estcheck_outcomes(subject)` | Confirmed public commercial outcomes with provenance levels |
| `estcheck_commitments(commitment_id)` | Inspect published commitments and verify RFC 3161 timestamps |
| `estcheck_monitors(domain)` | Inspect configured monitors and recorded surface-change events |
| `estcheck_product()` | Machine-readable Evidence Pack descriptor |
| `estcheck_receipt(receipt_id)` | *(Opt-in via `ESTCHECK_MCP_RECEIPT_API_KEY`)* Retrieve exact frozen signed receipt JSON |

## Read-Only Embedded Python Consumer (`estcheck/interop.py`)

Agents or services running on the same host can read an EstCheck SQLite corpus
in strict read-only mode (`?mode=ro`) without holding signing keys:

```python
from estcheck.interop import EstCheckConsumerClient

client = EstCheckConsumerClient(
    db_path="/path/to/ledger.db",
    consumer_id="procurement-agent-1",
    affiliate_consumers=["internal-group-app"],  # optional anti-circular-trust check
)
history = client.get_entity_history("acme-payments.example")
proof = client.get_inclusion_proof(history["data"]["observations"][0]["record_hash"])
```
