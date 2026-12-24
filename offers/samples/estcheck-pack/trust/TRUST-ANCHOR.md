# Trust anchor

## What is in this pack

- `trust/public_keys.json` — every public key needed to check this pack's commitment, by
  key id. No private key material is included, and the verifier refuses a file that
  contains any.
- `trust/commitment-*.json` — the signed commitment naming this corpus head
  (`704aae0d3dea7656…`, 8 records).
- `trust/commitment-*.json.tsr` — the RFC 3161 token over that commitment, where present.
- `manifest.json.tsr` — the RFC 3161 token over this pack's manifest.

## How you decide whether to trust the signer

The pack cannot prove who the seller is; no self-contained package can. It can make the
question precise. Compare the key fingerprint you see with a fingerprint you obtained from
a source that is not this pack:

1. Run `python3 verify.py`. It reports the key id that signed the commitment.
2. Ask the seller for their published key fingerprint through a second channel.
3. If the fingerprints match, the pack was signed by the party you were told about. If they
   do not, treat the contents as unattributed regardless of how well they verify.

A substituted public key will always verify against itself. That is why the fingerprint
comparison, not the signature alone, is the trust decision.

## What the timestamp adds

The timestamp token is issued by an authority EstCheck does not control. It fixes the
manifest bytes to a time. It therefore rules out a pack manufactured *after* the fact and
backdated, provided you check the token's own time against your expectations. It does not
attest to authorship.
