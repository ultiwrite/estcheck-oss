# Independent verification

You do not have to trust EstCheck's website, its API, or its code to check an EstCheck artifact.
`verify_export.py` in the repository root imports **nothing** from the `estcheck` package. It
recomputes the chain, re-derives every hash from the record fields, verifies signatures under a
key you supply, and checks each anchor statement against the records actually present.

```bash
# 1. Obtain the export and the public key by two independent channels.
#    The key must not come from the same message as the export.
python3 verify_export.py evidence-export.json --public-key collector_public_key.pem

# 2. If you have previously published or retained a signed head, pass it too.
#    This is the only way a verifier can detect that the export is an older state.
python3 verify_export.py evidence-export.json \
  --public-key collector_public_key.pem \
  --published-heads anchors/repo/heads
```

Exit codes: `0` verified, `1` verification failed, `2` unreadable input, `3` no usable key.

## The trust mode is the point

A successful run reports `"verification_mode": "externally_anchored"` and the fingerprint of the
key you supplied. If you supply the wrong key, nothing authenticates and the exit code is `1`.
There is no mode in which the artifact supplies its own key and still reports success.

## Establishing the properties separately

| Field | Meaning |
|---|---|
| `ok` | the chain recomputes, every record authenticates under your key, anchors verify, and (with published heads) the export is not an older state |
| `fully_authenticated` | every record carries a valid signature from a key you supplied |
| `unauthenticated_positions` | records whose signature is missing or invalid — these are not evidence |
| `anchors[].authenticated_fields` | which fields the anchor signature actually covers |
| `anchors[].discovered_position` | where the anchored head was found, computed from the hash, not from the anchor's own claim |
| `published_rollback_detected` | `true` when a head you supplied covers more records than this export |
| `not_established` | what this run did not prove, in plain language |

`verify_export.py` and `cleanroom.verify_export` are cross-checked by
`tests/test_trust_invariants.py` on the same synthetic artifacts, so the documented behaviour and
the in-package verifier cannot drift apart silently.

## What it cannot tell you

- Whether a source told the truth. A signature authenticates the signer, not the claim.
- Whether records were omitted **unless** an anchor or a published head covers a longer chain. A
  truncated tail with no anchor is undetectable, and the tool says so rather than implying
  completeness.
- Whether delivery reached you, or when anyone decided anything.
- That the operator could not have replaced the whole store. That requires a head published
  somewhere the operator does not control.

These are properties of evidence, not of cryptography, and the tool reports them as
`not_established` rather than leaving you to infer a stronger guarantee.

## Producing the artifacts to verify

```bash
python3 ledger.py export --out evidence-export.json          # records, anchors, public keys
python3 ledger.py cleanroom-verify evidence-export.json --public-key collector_public_key.pem
```

The export contains public keys so a reviewer can see which keys the issuer claims. Those keys
are structural only: supplying your own copy out of band is what turns internal consistency into
issuer authenticity.
