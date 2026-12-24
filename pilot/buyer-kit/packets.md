# Three example packets

These are reading notes for the files `pilot/dry-run.sh` writes. They are not signed receipts. The signed files are created when the script runs, and each one says it is a development example.

The pages live in `estcheck/examples.py`. The domains `match.example`, `disc.example`, and `abstain.example` are documentation names. No live fetch is made. RDAP registration and certificate dates stay unverified because this run does not query those sources.

| Case | Application name | Supplied page | Result | Source gap |
| --- | --- | --- | --- | --- |
| UW-MATCH | Example Services LLC | "This website is operated by Example Services LLC." | NAME CHECK COMPLETE | Site status is EXAMPLE, not a live fetch. Registration is not verified. |
| UW-DISC | Example Services LLC | "Operated by Other Merchant LLC." | REVIEW REQUIRED, website name discrepancy | Same source gap. The reviewer, not EstCheck, reconciles the names. |
| UW-ABSTAIN | Example Services LLC | "This website is not operated by Example Services LLC." | INSUFFICIENT EVIDENCE | A denial is not an operator claim. No usable sentence was found. |

`UW-GAP` uses `gap.example`, which has no supplied page. The run records an error and writes no file for it. A blank row is skipped. `BAD-1` is an invalid domain and gets no file.

After the script, open only `cases/UW-MATCH/receipt.json` and `collector_public_key.pem` to verify that one case. The other case files are not required for that check.

For the whole portfolio, run:

```bash
bash pilot/dry-run.sh
```

The script prints its work directory and verifies the signed run inventory, all three receipts, and the Markdown summaries against the supplied CSV. Expect `ok: true` and `complete: false` because the gap and invalid case have no receipts. The script uses its exported example key. Verify real portfolios with keys obtained from the issuer through a separate trusted channel.
