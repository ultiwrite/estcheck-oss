# Synthetic Demonstration Evidence Pack (RFC 2606 .example domains)

Produced 2026-12-24T06:18:31Z from ledger `075f0789039825ff…` at head 8.

## The question this pack answers

What did these counterparties publish about their prices, refunds, renewals and
licensing at the times EstCheck observed them — and can I check that record myself
without trusting the seller?

## What is in it

- 19 commercial propositions across 4 counterparties
- 5 of them are price statements with a machine-readable amount and unit
- 5 carry an explicit condition attached to the claim
- 6 surface types observed (crtsh, rdap, site, pricing, refund, terms…)
- 8 observations, 4.167 hours of observed history, 2026-12-01T09:50:00Z → 2026-12-01T14:00:00Z

## History, stated accurately

The observed window is **4.167 hours**. That is a snapshot with timestamps, not
longitudinal intelligence. Specifically:

- first observed / last observed per counterparty are in `coverage.csv`;
- changes between two observations are reported only where both observations exist;
- an unobserved interval is **not** a period of stability, and absence of a record is
  **not** evidence that a condition does not exist.

## What a buyer can do with it

1. Load `evidence.csv` into a spreadsheet and see current published pricing and terms
   with the observation time beside every row.
2. Diff a future pack against this one to see what actually changed, at condition
   level, rather than being told a page changed.
3. Cite `observation_id` values that resolve in the operator's append-only ledger.
4. Hand `machine.json` to an agent so it can decide relevance without a human.
5. Run `python3 verify.py` to confirm nothing in the pack was altered after it was
   timestamped.

## Where the evidence is thin

- `observed_terms` was unmet for 4 of 4 assessments
- `observed_pricing` was unmet for 4 of 4 assessments

Every proposition is a first-party representation. None is an independently verified
fact, and none is a recommendation.

## Verification

`python3 verify.py` checks file digests, the disclosure bound, the record counts, the
corpus commitment signature and the external timestamp. It needs no account, no
network and no repository. See `VERIFY.md` for exactly what it does and does not
establish.
