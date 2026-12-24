# Counterparty relationship evidence specification (Wave 7, Workstream C)

Roles are distinct nodes: consumer-facing merchant · legal operating entity · domain operator · merchant of record · payment facilitator · acquirer · issuing bank · program manager · processor · distributor · marketplace · redemption provider · settlement intermediary · agentic storefront operator · agent infrastructure provider. Never assume one entity holds several roles.

## Every relationship edge carries
- relationship type (controls / represents / pays / fulfills_for / operates)
- supporting observation IDs · resolution version · confidence · effective date · validity period · current/historical status · contradictory evidence if any
- category: observed fact / source claim / inferred relationship / verified relationship — never collapsed

## Evolution detection (C.2)
Material changes tracked: operating entity, disclosed contractual counterparty, checkout recipient, merchant of record, payment intermediary, program relationship, licensing/ownership representations, ToS identity, redemption/fulfillment representation. Change ≠ wrongdoing; ordinary migrations are controls in validation. Co-occurring operator+payment+fulfillment changes weighted above any single change.

## Cross-counterparty abstraction (C.3)
Reproducible detection of: repeated identity-transition patterns, recurring change combinations, cross-record contradictions, relationship discontinuities, identifier reappearance, claimed-vs-observed structure divergence, shared-infrastructure concentration. Shared infrastructure alone never establishes common ownership. Every pattern exposes why it was identified; legitimate explanations and base rates are explicit.

## Current state
entities/relationships tables + derive_entities exist (demo scale, parked per Addendum 1); assessments chain (new) preserves relationship history append-only. Full graph population remains demand-gated; this spec is the contract it must satisfy.
