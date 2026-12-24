# EstCheck commercial conditions pack

Independently committed observations of what vendors published about their prices,
refunds, renewals and licensing — with the time of each observation and a record you can
verify yourself.

- **19 propositions** across **4 counterparties**
- **8 observations**, 4.167 hours of observed history
- corpus head `704aae0d3dea7656…`, ledger `075f0789039825ff…`

## Start here

| If you are | Open |
|---|---|
| a decision maker with five minutes | `brief.md` |
| an analyst with a spreadsheet | `evidence.csv`, `coverage.csv` |
| an engineer or an agent | `machine.json`, `evidence.json`, `schema/` |
| a sceptic | `VERIFY.md`, then run `python3 verify.py` |
| a reviewer checking our claims | `trust/TRUST-ANCHOR.md` |

## Verify it, do not take our word

```bash
python3 verify.py
```

That needs only Python 3. It checks that every file matches the manifest, that the quoted
fragments respect the declared disclosure limit, that the record counts are honest, that
the corpus head matches a commitment signed by the published key, and — when `openssl` is
available — that an independent timestamp authority observed this manifest.

## What this pack is not

- It is **not** a verification that any vendor will honour what it published.
- It is **not** continuous monitoring. Acquisition is periodic; 4.167 hours is the entire
  observed history.
- It is **not** complete coverage of any market.
- It does **not** contain the retained source documents. Each proposition carries a bounded
  fragment and an observation id.

A missing condition means nobody observed it, not that it does not exist.
