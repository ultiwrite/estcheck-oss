# Correction and dispute procedure

- Anyone (merchant, buyer, third party) may challenge a record via the dispute endpoint or form: `POST /v1/dispute {domain, claimant, subject, detail}`.
- Every dispute is **appended** to the ledger as a correction record with its own hash-chain entry — never a silent edit. Historical records are never edited or deleted; they are preserved exactly as committed, including any whose authenticity cannot be established.
- Workflow: submission → acknowledgment (correction ID) → review against source evidence → resolution appended with disposition. Automated processing is not yet live; review is manual and every disposition is itself a logged record.
- A correction can add context or dispute a fact; it cannot delete or rewrite history.
- Public commercial verdict launches are gated on legal review of this procedure and the verdict wording (founder-tracked item).
