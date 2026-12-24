# Website operator name check

One control, for one merchant case. An underwriter compares the operator name on the application with an explicit operator sentence on the merchant's current website. The sponsor-bank oversight reviewer, or the internal auditor, is the person whose acceptance makes the record useful. EstCheck does not approve the merchant. The buyer decides and writes the disposition in the case file it already uses.

## What the receipt can say

| Result | Meaning | Reviewer action |
| --- | --- | --- |
| NAME CHECK COMPLETE | The application name matches one explicit website sentence. | Continue the buyer's other checks. Record that this control is done. |
| REVIEW REQUIRED | The names differ, or the page states more than one operator. | A named reviewer reconciles the names and records the disposition. |
| INSUFFICIENT EVIDENCE | No usable explicit sentence, or the page was archived, redirected, stale, or unread. | Record the gap. Do not treat it as a match or a discrepancy. |

Legal identity, sanctions, corporate registry, settlement beneficiary, and fulfillment stay `NOT VERIFIED`. A bank's presence in a public charter list is not this control. The signature shows the issuing key signed this file. The issue time is the issuer's clock. There is no independent timestamp on the receipt. There is no customer, insurer, or network recognition attached to it.

## What the buyer keeps

For each case: `cases/<case_ref>/receipt.json` and `receipt.md`. For the run: `manifest.json` and a copy of `collector_public_key.pem`. The case reference is an opaque ID. Do not put card numbers or personal identifiers in it.

Before a live pilot, obtain the issuer’s Ed25519 public key through a separate channel you already trust. Record who confirmed it and keep the verified key in your own evidence store. The copy packaged with the receipt does not establish the issuer’s identity. If no independently confirmed key is available, leave issuer authentication unverified and ask your evidence owner to resolve it.

```bash
python3 ledger.py verify-receipt cases/UW-MATCH/receipt.json \
  --public-key /path/to/buyer-held/trusted-collector.pub.pem
```

For a portfolio, reconcile the signed inventory against the buyer’s original CSV, not a copy supplied in the evidence package:

```bash
python3 ledger.py verify-case-batch /path/to/delivered-run \
  --public-key /path/to/buyer-held/trusted-collector.pub.pem \
  --cases /path/to/buyer-held/original-cases.csv
```

Read both `ok` and `complete`. A successful command can verify an incomplete run. Review the counts and signed manifest for cases with no receipt; do not file those as completed checks. Keep the old confirmed public key for records already issued when the issuer rotates its key.

For an automated intake gate, add `--require-complete` to the batch command and supply the buyer’s original `--cases` CSV. Exit `0` means the signed batch verified and the inventory is complete, `1` means verification failed, `2` means required input was missing or invalid at the command line, and `3` means the batch verified but at least one nonblank row was unresolved, or there were no verified receipts. A complete batch is not an approval, and individual receipts can still report insufficient evidence.

A changed case field fails the receipt check. Running the same CSV again returns the stored receipt. A different operator or domain for the same case reference does not replace the file.

The buyer's decision is a separate record. `ledger.py case-control` attaches the receipt, names the reviewer, and stores the disposition and decision time against the receipt ID and signed digest. Use `--receipt-id` to identify what the buyer reviewed. A replacement or reattachment starts a new review; older decisions remain in history, and old decisions without a signed receipt binding cannot satisfy this control. That record is not inside the receipt. `case-control <case> replay --bundle <dir> --public-key <trusted.pem>` checks the signed case-only export, including prior signed receipts, with no ledger. The collector signature establishes what the collector recorded, not who the buyer was or when a decision was made independently. Keep the buyer-system record for that proof. An evidence gap, a source outage, an example packet, or an expired receipt cannot be stored as an accepted result. A buyer acceptance still leaves legal identity `NOT VERIFIED`.

## Before a live portfolio

Agree the control name, the oldest acceptable page, who resolves a mismatch, and who records the final decision. Use the acceptance rubric in this folder. The dry run uses fictional `.example` domains and supplied page text. It is not a live observation. A live case uses `ledger.py case-batch` without `--example`.
