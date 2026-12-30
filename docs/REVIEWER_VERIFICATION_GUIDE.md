# Independent Reviewer Verification Guide — EstCheck v0.14.0 (Project ANANKE)

This guide enables an unaffiliated researcher, peer reviewer, or journal editor to independently verify EstCheck's mathematical estimators, cryptographic ledgers, and public scientific claims in under **5 minutes** with **zero credentials**, **zero private datasets**, and **`$0.00` cost**.

---

## 1. 60-Second Offline Demonstration

```bash
pip install ".[aletheia]"  # from a checkout; EstCheck is not on PyPI, so do not `pip install estcheck`
estcheck demo
```

Outputs live checks on the classic 13-trial Colditz et al. (1994) BCG dataset, `statsmodels` parity, published R `metafor::rma` reference comparison, Bell–McCaffrey CR2 analytical identity, the 60-pair hard-negative study-identity benchmark, and a synthetic overlapping-cohort CR2-RVE walkthrough.

---

## 2. Independent Verification of Published Cryptographic Receipts

Verify that every frozen preregistration, prospective fragility prediction, and signed empirical ledger has **not** been modified since Sectigo RFC 3161 timestamping:

```bash
openssl ts -verify -in site/data/ananke_preregistration.tsr \
  -data site/data/ananke_preregistration.json \
  -CAfile /etc/ssl/certs/ca-certificates.crt

openssl ts -verify -in site/data/ananke_prospective_predictions.tsr \
  -data site/data/ananke_prospective_predictions.json \
  -CAfile /etc/ssl/certs/ca-certificates.crt

openssl ts -verify -in site/data/ananke-ledger-export.tsr \
  -data site/data/ananke-ledger-export.json \
  -CAfile /etc/ssl/certs/ca-certificates.crt
```

Each command must print `Verification: OK`. Browser-side WebCrypto verification (zero backend calls) is live at `/ananke`.

---

## 3. Cross-Language & R `metafor` / `clubSandwich` Parity Check

- **Python (`statsmodels` + Bell–McCaffrey analytical CR2):**
  ```bash
  estcheck ananke verify-baselines
  ```
- **Pure-stdlib zero-dependency reference (`numpy`-free, `scipy`-free):**
  ```bash
  python3 -I reproduce/ananke_tiers/run_ananke_reproduction.py
  ```
- **R (`metafor` + `clubSandwich`):**
  ```bash
  Rscript examples/r_interop_metafor_bridge.R site/data/ananke_case_studies.json
  Rscript reproduce/r_parity/generate_reference.R site/data/ananke_case_studies.json r_reference.json
  ```
  The second script recomputes the reference values that `tests/test_r_parity.py` checks on all 27 published case studies.

Note on `I^2`: EstCheck's `meta_engine.py` reports Cochran's `I^2 = 100 * (Q - df) / Q` (`92.1173%` on `dat.bcg`), whereas R `metafor` reports Higgins–Thompson–Viechtbauer `I^2 = 100 * tau^2 / (tau^2 + v_tilde)` (`92.22%` on `dat.bcg`). Both are reported explicitly by `external_baselines.py`.

---

## 4. What Independent Verification Does *Not* Establish

- Passing `openssl ts -verify` or `estcheck-verify` proves **integrity, authorship key continuity, and existence-before-timestamp** — **not** factual truth.
- Cross-checking against `statsmodels` or R `metafor` proves **software numerical parity** — **not** independent third-party human reproduction of EstCheck's empirical findings (`EXTERNALLY_REPRODUCED` remains `0` until an unaffiliated group publishes a reproduction receipt).
- Structural overlap or retraction flagging **does not establish misconduct or scientific falsity**.
