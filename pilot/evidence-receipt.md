# Counterparty Evidence Receipt

EstCheck gives an underwriting team an independent, case-linked record of what it checked before boarding or re-underwriting a merchant. The first control compares the operator name in a merchant application with an explicit operator claim observed on the merchant's current website. It records RDAP and certificate observations as context and routes discrepancies and missing evidence to a reviewer.

The economic buyer is the Head of Merchant Risk at a specialist U.S. payment facilitator or processor handling digital goods or gift cards. The daily user is the merchant underwriter. The first downstream reader is the sponsor-bank oversight team or internal auditor. Ask that reader to accept the receipt as evidence for a named control, and identify the required independent source, observation age and exception owner before the pilot starts. The buyer's case system stores the receipt and the reviewer records their disposition there.

## What the operator can run today

Collect fresh evidence and produce a signed JSON receipt. Use a case reference that contains no personal or cardholder information.

```bash
python3 ledger.py receipt merchant.example \
  --case-ref UW-0123 --expected-operator 'Example Services LLC' \
  --out UW-0123.json --format markdown
```

For a portfolio, use one CSV with the columns `case_ref`, `domain`, and `expected_operator`:

```bash
python3 ledger.py case-batch cases.csv --out case-run
```

The run directory contains a signed `manifest.json`, one directory per completed case, and `collector_public_key.pem`. Re-running the same CSV returns the recorded receipt. A changed operator for the same case reference does not replace that file. See the [case import instructions](examples/README.md) and [offline diagnostic rehearsal](buyer-kit/packets.md).

```bash
python3 ledger.py verify-case-batch case-run \
  --public-key /path/to/trusted-collector-ed25519.pub.pem --cases cases.csv
```

This verifies the inventory, each receipt signature, and the delivered Markdown. Compare the output with the input CSV and review any row that failed to produce a receipt. Archive each delivered manifest before rerunning in the same directory.

The buyer kit is `pilot/buyer-kit/control.md`. `bash pilot/dry-run.sh` runs a fictional portfolio through this command with `--example`. Those packets are supplied page text, not live observations.

The single-case command is intended for a real merchant domain. It uses the existing acquisition and observation workflow and signs references to the exact assessment and its observations. The case reference and application name are stored in the local receipt table and the signed JSON. Provider queries and the observation chain exclude both values. Keep the receipt in the buyer's private case record and restrict access to the local ledger. The Markdown summary is for the reviewer and the JSON is the signed artifact.

| Result | Review action |
| --- | --- |
| NAME CHECK COMPLETE | Proceed with the buyer's normal underwriting checks. An explicit website statement matches the supplied operator name. |
| REVIEW REQUIRED | Reconcile differing names or multiple operator claims and document the disposition. |
| INSUFFICIENT EVIDENCE | Obtain current operator evidence or document the gap. This includes absent or unreadable disclosure, archived evidence, off-domain redirect and stale data. |

Scope covers explicit English operator statements in supported name forms on the directly fetched website. A textual name match leaves legal identity, sanctions, corporate registry, beneficiary and fulfillment unverified. RDAP registration and earliest returned certificate date are separate observations. Entity, operational and commercial relationship tenure remain unverified. Each referenced source records its status, retrieval and ledger timestamps when available, source route and observation hash. A scoped no-match retains its query limits. A source outage cannot complete the operator check.

Verify offline with the issuer's Ed25519 public key obtained through a separate trusted channel. Retain the corresponding public key for old receipts after rotation.

```bash
python3 ledger.py verify-receipt UW-0123.json \
  --public-key /path/to/trusted-collector-ed25519.pub.pem
```

Verification checks the integrity of the signed receipt. The signed issuance time is the issuer's recorded time. Independent timestamping and inclusion proofs for an individual receipt require additional evidence. The portable receipt contains observation digests. Reproducing the source review also requires controlled access to the supporting snapshots. The underwriting decision and any risk acceptance are recorded in the buyer's case system.

## Commercial sequence

| Stage | Offer | Proof needed to advance |
| --- | --- | --- |
| Paid diagnostic | Process 25–50 cases in one digital-goods or gift-card portfolio, in parallel with existing underwriting. Return signed receipts and an analyst-reviewed exception list. The existing proposed discovery range is $2,500–$5,000. | Downstream reviewer names a control the receipt can support and accepts representative match, discrepancy and abstention cases. Establish the current time and evidence baseline against the buyer's existing tools. |
| Monitoring pilot | Run one 30–60 day watchlist and deliver evidence packets for material changes. Use the buyer's existing case workflow. The proposed discovery range is $10,000–$25,000. | Confirm reduced analyst touch time and reliable evidence retrieval. Review all escalations with underwriters, including false escalations and known material misses. |
| Annual control subscription | Sell per portfolio, with included merchant volume and a separate fee for analyst-led escalations. Add the buyer's requested case integration after paid demand. | Document recurring control ownership, exception coverage, renewal sponsor and the amount the customer actually spends on reviews, evidence retrieval and exception handling. |
| Embedded agentic commerce | Accept the platform's own commitment ID and reference the same signed merchant evidence from a machine decision. Add exposure rules and API delivery for a platform with line of sight to volume. | A platform partner agrees on when the check runs, what routes to review and how its auditors or payment partners use the result. |

These are discovery bands already recorded in the founder decision register. Keep all prices as hypotheses until buyer interviews and approved quotes. Separate the recurring portfolio fee from bespoke analyst time so delivery economics are visible.

Before starting, agree which current control the receipt augments and how to compare the pilot with the buyer's current process. Measure analyst minutes per case, time to retrieve evidence, percentage of in-scope files with usable evidence, abstention and false escalation rates, and independently confirmed discoveries the current process missed. Suggested pilot thresholds are a 30% reduction in median touch time, retrieval in under two minutes, downstream acceptance of sampled files, and no known material exception routed as a name-match completion. Set thresholds and manual-review capacity with the buyer before running the cohort. Record every case, including source outages and exceptions the incumbent already found.

## Readiness for a buyer pilot

Use case-linked receipts to demonstrate the named control. The legacy domain verdict still treats a business founded after its domain was registered as a material contradiction. Domain acquisition and reuse can explain that chronology. The general receipt can also be issued from stored history. Those legacy results need an evidence and freshness review before a buyer relies on them. The website operator control routes an observed name difference to the reviewer and preserves the scope of the evidence.

Code-level verification establishes that the record has integrity under the trusted issuer key. A sponsor bank or auditor can judge whether the policy, the source scope, the review owner's recorded disposition and the retained evidence support its control. Before accepting production data, establish a private issuer key and retention policy, demonstrate recovery from an off-box copy, and agree on evidence access and support obligations.

## Engineering priorities after this first control

1. Have a buyer select one jurisdiction or issuer workflow, then add authoritative merchant identity corroboration with clear rules for DBAs, aliases and conflicting records. A bank's existence in FDIC BankFind gives evidence about the bank. Linking the bank to a particular merchant or card program requires evidence of that relationship.
2. Add selective access to assessment snapshots and dated quotes. Give the buyer enough evidence to reproduce the check without including unrelated ledger records. Bind the buyer policy version, review ticket, owner, exception disposition and time in the existing case workflow. Establish key distribution, retention and tested backup/restore before accepting customer data.
3. Harden monitoring before using it for a paid service. Separate re-fetches, archives, parser changes and provider failures from genuine operator changes. Compare repeat successful observations and preserve the exact before and after evidence so a reviewer can confirm the change.
4. Test retrospective hypotheses without future evidence, then score prospective alert usefulness against the buyer's existing workflow. Pair opt-in buyer outcomes with the longitudinal operator and relationship history to learn what actually predicts a review-worthy change.
5. Treat separately contracted reviewer obligations, response SLAs and data handling as part of the purchase. Engage counsel for contractual allocation, insurance and any marketing claims about compliance. EstCheck's commercial offer is documented evidence and a usable review handoff.

## Market reference points

- The Visa payfac and marketplace risk guide describes acquirer oversight and retaining onboarding and monitoring records. The interagency third-party guidance addresses the lifecycle of bank oversight and the bank's ongoing responsibility. [Visa risk guide](https://usa.visa.com/content/dam/VCOM/regional/na/us/partner-with-us/documents/visa-payment-facilitator-and-marketplace-risk-guide.pdf#page=37) · [Federal banking guidance](https://www.federalreserve.gov/supervisionreg/srletters/SR2304.pdf)
- G2 Risk Solutions and LegitScript sell onboarding or monitoring with evidence and analyst review. Validate incremental usefulness against their installed workflows. [G2 Risk Solutions](https://g2risksolutions.com/merchant-risk/monitoring) · [LegitScript](https://www.legitscript.com/solutions/merchant-risk-solutions/merchant-monitoring/)
- Stripe provides infrastructure for agent checkout and payment authorization. A merchant-side decision record can reference a checkout commitment once a partner needs the integration. [Stripe agentic commerce guide](https://stripe.com/guides/agentic-commerce-primer-retailers-and-ecommerce-businesses)
