# EstCheck methodology (procurement pack)

## What EstCheck observes
Public, re-checkable sources only: domain registration (RDAP), certificate transparency logs, merchant site claims (with fetch method and HTTP status recorded), bank identity (FDIC BankFind), archived web snapshots (Wayback, labeled as archives), machine-readable merchant profiles (UCP `/.well-known/ucp`) when published. No paid data brokers, no private transaction data, no PII beyond public business contact data.

## Evidence discipline
- Every record: `schema_version`, fetch method, source URLs, evidence grade (registry / log / web / web_botwalled / profile), hash-chained (SHA-256), Ed25519-signed, daily anchored.
- Provenance classes never collapsed: live_observed / independently_archived / retrospectively_reconstructed.
- Negative results are scoped: source, search terms, date range, matching limitations. "No record found in source X under terms Y on date Z" — nothing stronger.
- Reviews and social proof are excluded as signals permanently (manufacturable at near-zero cost).
- An unavailable source is never recorded as adverse evidence.

## Verdict vocabulary (fixed)
- **COHERENT** — observed claims are mutually consistent. Never "safe", never "legitimate", never "will fulfill".
- **INCOHERENT** — material contradictions in observed evidence. Never equated with fraudulent or malicious.
- **INSUFFICIENT COSTLY EVIDENCE** — abstention, a first-class output.
Every verdict ships with per-signal evidence, an explicit not-verified list, and a tenure line (first-observed, observation count, days covered, churn-event count). Coverage honesty: an anchor proves a chain head existed by a date; it does not prove every merchant was observed that day.

## What EstCheck does NOT establish
Coherent identity does not guarantee fulfillment, solvency, security, or future reliability. Tenure raises the cost of bad behavior; it never eliminates it. Anchoring proves the covered chain head existed — not that the original observation was accurate, and not, while anchoring is local, that the operator could not have replaced the whole store. Each record also carries its own signature, and a record with no signature is reported as unauthenticated rather than counted as evidence.

## Independent verification
The current build records signed chain heads locally. OpenTimestamps proof is pending. Given an export, a trusted public key and separately retained checkpoints, a reviewer can recompute the chain and verify signatures: `python3 ledger.py cleanroom-verify export.json --public-key public_key.pem --anchors anchors/repo`.
