# Read-Only Consumer & Anti-Circular-Trust Interoperability Boundary

**Contract version:** `estcheck.interop.v1`  
**Implementation:** [`estcheck/interop.py`](../estcheck/interop.py) (`EstCheckConsumerClient`)

EstCheck is designed to operate as independent historical evidence
infrastructure. Downstream underwriting systems, risk engines, AI agents, or
affiliated applications can query an EstCheck corpus through
`EstCheckConsumerClient` without gaining write access, signing keys, or shared
failure domains.

## Separation Boundaries

| Boundary | EstCheck Node | Downstream Consumer | Enforcement |
|---|---|---|---|
| **Data ownership** | Owns append-only observation ledger, snapshots, and commitments | Owns cases, dispositions, and application state | Read-only SQLite URI (`?mode=ro`); separate storage |
| **Credentials & keys** | Holds Ed25519 signing keys and backup keys | Never holds EstCheck signing or backup keys | `shared_signing_authority: false`, `shared_write_access: false` |
| **Consumer accounting** | Tracks per-consumer query metadata | Supplies mandatory `consumer_id` | Raises `InteropBoundaryError` if `consumer_id` is empty |
| **Failure isolation** | Independent health and integrity verification | Degrades gracefully if corpus is unavailable | Zero shared write locks |

## Authorized Read-Only Operations

1. `get_entity_history(domain, limit)` — historical observations and corpus bounds
2. `get_material_changes(domain, consequential_only)` — classified commercial changes
3. `get_inclusion_proof(record_hash)` — RFC 6962 Merkle inclusion proof bound to the corpus root
4. `get_provenance_summary()` — unsigned-record classification and 8-dimension trust breakdown

## Anti-Circular-Trust Policy

If an organization operates both EstCheck and a downstream consumer, relying
parties must not be misled into treating affiliated evidence as unaffiliated
third-party certification.

Configure affiliate identifiers via `affiliate_consumers=[...]` or the
`ESTCHECK_AFFILIATE_CONSUMERS` environment variable (comma-separated):

- Matching consumers receive `boundary.consumer_is_affiliate: true` and a
  non-removable `boundary.circular_trust_warning`.
- Affiliated reports should disclose common ownership and ship offline
  verification material (public key + export / receipt + external RFC 3161 or
  OpenTimestamps witness tokens) so external reviewers can verify integrity
  independently.
