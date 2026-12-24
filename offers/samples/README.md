# Synthetic Demonstration Samples

All sample artifacts under `offers/samples/` are generated exclusively from
**synthetic RFC 2606 documentation domains** (`acme-payments.example`,
`northstar-cloud.example`, `aurora-commerce.example`, `meridian-api.example`)
using an ephemeral demonstration signing keypair whose private key was discarded
immediately after generation.

No production database, customer record, or scraped third-party website is
included.

## Verify the synthetic evidence pack (standard library only)

```bash
cd offers/samples/estcheck-pack
python3 verify.py
```

## Verify the synthetic signed dossier

```bash
python3 ledger.py verify-deliverable \
  offers/samples/dossier/acme-payments.example.jsonl \
  --public-key offers/samples/dossier/collector_public_key.pem
```
