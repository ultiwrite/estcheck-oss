# Website-operator case import

The batch command reads one CSV and writes one directory for that run.

```bash
python3 ledger.py case-batch cases.csv --out case-run
```

Required columns are `case_ref`, `domain`, and `expected_operator`. `case_ref` is an opaque id with no cardholder or personal data. A blank row is skipped. An invalid domain is reported and does not get a receipt file. The same case id with a different domain or operator is a conflict: the prior receipt file stays where it is.

`case-run/manifest.json` is a signed inventory of this run. Each case that completed has a separate directory:

```text
case-run/cases/<case_ref>/receipt.json
case-run/cases/<case_ref>/receipt.md
case-run/collector_public_key.pem
```

Verify the whole run with a key obtained from the issuer through a trusted channel. Repeat `--public-key` for historical keys if the run replays receipts across rotations. Before retrying in the same output directory, retain a copy of the delivered packet and its manifest.

```bash
python3 ledger.py verify-case-batch case-run --public-key trusted-collector.pub.pem --cases cases.csv
```

For a schema 1 unsigned manifest, verify each JSON with `verify-receipt` or replay the batch using the original ledger to produce a signed inventory. A partial run can verify successfully with `complete: false`. A failed signature, missing artifact, or CSV mismatch exits with status 1.

Running the same CSV again returns the latest recorded receipt for an unchanged case. `--new-assessment` collects again and writes the new receipt beside the earlier file. Each run processes cases in CSV order with one active writer. `--workers` continues to accept 1 to 4. After `--timeout-seconds`, the active case gets no export and later valid rows are marked `not_run`. The active operation finishes before the ledger closes and can leave a receipt available for replay. Use one batch process per ledger and export directory.

`blank-case-import.csv` is the header-only template. Use the [offline rehearsal](../buyer-kit/packets.md) to generate fictional packets.
