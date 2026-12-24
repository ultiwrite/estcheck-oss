# Pilot acceptance rubric

The downstream reviewer marks this before any live portfolio. The dry run is the practice file. A live pilot still needs the buyer's own gates.

## The reviewer can do this on the practice file

- [ ] Name the control: website operator name versus the application name.
- [ ] Open one case without the other cases. Use the bundled **example** key only in this rehearsal.
- [ ] Verify the signed inventory against the original CSV. Check both `ok` and `complete`: explain why integrity succeeds and processing is incomplete. Identify the expected cases with no receipt before closing the case file.
- [ ] Say what NAME CHECK COMPLETE, REVIEW REQUIRED, and INSUFFICIENT EVIDENCE each require the reviewer to do.
- [ ] Point at a source gap. In the dry run, the page is an example and registration is not verified.
- [ ] Show that a modified case reference fails verification.
- [ ] Show that a second run and a conflicting operator do not replace the first file.

## Reopen a superseded case (dry-run step 6)

- [ ] Open the signed archive against the key retained from initial issuance. Do not trust a key just because it came in the archive.
- [ ] Say what improved: the supplied replacement page names the expected operator. This is fictional input, not proof of legal identity, ownership, or settlement authority.
- [ ] Find the earlier hold and confirm its receipt ID and hash match the original. The replacement has no current disposition and awaits review.
- [ ] Identify Merchant Risk as the example exception owner and confirm that no unrelated case appears in the archive.
- [ ] Record whether a second reviewer could reconstruct the finding and decision without a fresh source call. Time the replay separately from the manual workflow; do not infer savings from a synthetic exercise.

## The buyer sets these before live cases

- [ ] The control this evidence will sit next to in the existing file.
- [ ] Who confirms the issuer key through a separate trusted channel, where the buyer keeps it, and who records key rotation. Never substitute the key bundled with the live receipt.
- [ ] The oldest page the reviewer will still read.
- [ ] The person who resolves a name mismatch.
- [ ] The person who records the final underwriting decision, separately from EstCheck's finding.
- [ ] What the buyer can share, and how long the case file is kept.
- [ ] What would make the reviewer refuse the packet: a missing source, an example label on a live case, or a file that does not verify.
- [ ] How to compare analyst time, evidence retrieval time, usable receipts, abstentions, and reviewed exceptions with the incumbent process.

EstCheck's finding is not the disposition. An exception has a reviewer and a decision time in the buyer's system. Those fields are not inside the signed receipt. Replay the export with `ledger.py case-control <case> replay --bundle <dir> --public-key <trusted.pem>` from a clean directory. The finding, the reviewer, and the disposition come back as separate fields. Legal identity remains not established.
