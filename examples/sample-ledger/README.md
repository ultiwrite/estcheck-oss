# Synthetic Sample Ledger (`examples/sample-ledger/`)

This directory holds a **100% synthetic demonstration export** built over
RFC 2606 documentation domains (`acme-payments.example`,
`northstar-cloud.example`, `aurora-commerce.example`, `meridian-api.example`)
using an ephemeral Ed25519 keypair whose private key was discarded immediately
after generation.

No real production database, customer record, or third-party website capture is
included.

## Contents

| File | Description |
|---|---|
| `evidence-export.json` | 8 hash-chained, Ed25519-signed synthetic observations + signed anchor (no private key) |
| `collector_public_key.pem` | Public Ed25519 key to supply out of band during clean-room verification |
| `merkle_inclusion_proof.json` | RFC 6962 inclusion proof for observation index 7 under the ledger Merkle root |
| `merkle_consistency_proof.json` | RFC 6962/9162 append-only consistency proof from tree size 4 to tree size 8 |
| `acme-payments.example.receipt.json` | Signed Counterparty Evidence Receipt for `acme-payments.example` |

## Verify everything offline

```bash
# 1. Clean-room ledger export verification (imports nothing from estcheck)
python3 verify_export.py examples/sample-ledger/evidence-export.json \
  --public-key examples/sample-ledger/collector_public_key.pem

# 2. Verify the signed Evidence Receipt
python3 ledger.py verify-receipt examples/sample-ledger/acme-payments.example.receipt.json \
  --public-key examples/sample-ledger/collector_public_key.pem

# 3. Verify the RFC 6962 Merkle inclusion and consistency proofs
python3 - <<'PY'
import json
from estcheck import merkle

inc = json.loads(open("examples/sample-ledger/merkle_inclusion_proof.json").read())
print("Inclusion:", merkle.verify_inclusion(
    leaf=inc["leaf_value"], leaf_index=inc["leaf_index"],
    tree_size=inc["tree_size"], audit_path=inc["audit_path"],
    expected_root=inc["merkle_root"],
))

cons = json.loads(open("examples/sample-ledger/merkle_consistency_proof.json").read())
print("Consistency:", merkle.verify_consistency(
    old_size=cons["old_size"], new_size=cons["new_size"],
    old_root=cons["old_root"], new_root=cons["new_root"],
    consistency_path=cons["consistency_path"],
))
PY
```
