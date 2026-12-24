# EstCheck — Empirical Validation

## Regression corpus (synthetic, mocked)
`fixtures/verdict_corpus.json` — 22 labeled cases, all `provenance: synthetic-mocked`. Run: `python3 ledger.py evaluate`. Result (2026-12-03): 22/22 pass, INCOHERENT recall 1.0, precision 1.0, false positives on benign 0, abstention 27.3%. **This is a regression fixture, not a real-world performance benchmark.**

## Live empirical run (publicly sourced labels, live providers)
2026-12-03, 12 well-known domains with public-record "legitimate" labels (amazon, target, walmart, etsy, wayfair, perfectgift, cardcash, bestbuy, apple, microsoft, example, iana), live end-to-end `observe_domain` per domain.

- **Before parser fix:** 6/12 falsely INCOHERENT — root cause: copyright-year (`© 2026`) misread as a founding-year claim. **Real defect found by live validation and fixed** (copyright pattern removed from founding extraction; regression test in corpus).
- **After fix:** **0/12 INCOHERENT (false-positive rate 0 on this set)**; 1 COHERENT (perfectgift.com, live, incl. FDIC-verified Sutton Bank), 11 INSUFFICIENT COSTLY EVIDENCE (abstention — large merchants are bot-walled/JS-heavy so few parseable claims; abstention is the designed honest output, not an adverse verdict).
- Latency per full multi-source observation: seconds to ~1 min (crt.sh timeout-dominated).

## Statistical limitations (explicit)
- n=12 live cases, all one label class (legitimate). No fraud/impersonation live cases were executed (labeling them defensibly requires dated public enforcement evidence per case — not fabricated here).
- No precision/recall against adverse classes can be claimed from this run. Target of ≥100 defensibly labeled mixed cases remains outstanding and is founder/researcher-dependent (public enforcement records).
- Synthetic corpus metrics must never be reported as real-world detection accuracy.

## Verdict semantics reminder
COHERENT = observed claims mutually consistent (never "safe"). INCOHERENT = material contradictions in observed evidence (never "fraudulent"). INSUFFICIENT COSTLY EVIDENCE = abstention, first-class output.
