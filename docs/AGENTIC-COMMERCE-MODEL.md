# Agentic-commerce differentiation & threat model (Wave 7, Workstream I)

## Narrowed, defensible claim (Addendum 2 §A.11)
Incumbent agentic-commerce work (Visa Trusted Agent Protocol, Mastercard Agent Pay, Google AP2, OpenAI/Stripe ACP, UCP) covers buyer-side verification and — on the merchant side — registration/discovery/identity-at-a-point (e.g., merchant-domain registration, merchant encryption keys). Nobody operates an independent, longitudinal, cross-network continuity-and-outcome record of counterparties. That is EstCheck's lane.

## Problems specific to agent-mediated commerce
- **Delegated purchasing**: an agent commits capital on a mandate; the counterparty is verified at most at a point in time. What is needed is the counterparty's *observed continuity*, not its presentation today.
- **Dynamic representations**: storefront content, claims, and even machine-readable profiles (UCP) change per request; present-day self-representation is cheap to fake and cheap to change.
- **Agent-generated storefronts**: low-cost, high-churn; identity churn is the designed detectable pattern.
- **Human-visible vs machine-visible divergence**: the page a human sees and the machine-readable profile can diverge; EstCheck records both with provenance.
- **Presentation change vs counterparty change**: a merchant rebranding or migrating is legitimate; the intelligence question is whether the *underlying commercial counterparty* (the actor receiving money) is continuous — the relationship/identity-continuity question, not the storefront question.

## Threat model additions (beyond THREAT-MODEL.md)
- **Aged-entity fabrication**: purchasing an old domain/entity to inherit apparent tenure — countered by the four clocks (domain tenure ≠ entity/operational tenure) and by relationship tenure.
- **Self-published corroboration**: a counterparty publishing multiple sites repeating one claim — countered by origin-class independence (self-reported never counts as corroboration).
- **Selective omission**: archives show prior representations; current site omits them — preserved as independently_archived observations, never blended into live_observed.
- **Prompt/evidence injection**: retrieved merchant content is untrusted data; deterministic checks never consume it as instructions (no LLM in the deterministic path).
- **Verdict wording abuse**: INCOHERENT never rendered as fraudulent/scam in any output (language-scrub test, journey N).

## Deliberately NOT built
No speculative protocol integrations (no UCP/ACP client code beyond reading published profiles); API/MCP frozen per Addendum 2 §A.9 except integrity/security/regression corrections. EstCheck stays framework-, network-, and provider-independent.
