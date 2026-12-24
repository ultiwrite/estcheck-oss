# Verification

Two commands, no accounts, no repository access.

## 1. Verify the pack

```bash
python3 verify.py          # human-readable
python3 verify.py --json   # machine-readable
```

Exit code 0 means every required check passed. Exit code 1 means at least one did not, and
the failing checks are named.

## 2. Verify the timestamp by hand, if you prefer

```bash
openssl ts -verify -in manifest.json.tsr -data manifest.json \
  -CAfile /etc/ssl/certs/ca-certificates.crt
openssl ts -reply -in manifest.json.tsr -text | head -20
```

The second command prints the authority, the serial number and the time it recorded.
`Verification: OK` means the token is genuine and covers exactly these manifest bytes.

## What the checks establish

| Check | Establishes |
|---|---|
| file digests | these files are the ones the manifest lists, unaltered |
| disclosure bound | no quoted fragment exceeds the declared limit, and no source document body is included |
| count fidelity | the advertised number of records is the number actually present |
| commitment signature | a key identified by fingerprint signed a commitment naming this corpus head |
| head binding | the pack's claimed corpus state is the state that commitment names |
| external timestamp | an authority independent of EstCheck observed this manifest at a provable time |

## What they do not establish

- that a vendor's published claim was true, or that it was honoured;
- that the signer is the party you think it is, unless the fingerprint in
  `trust/TRUST-ANCHOR.md` matches the fingerprint you expected from an independent source;
- that the corpus is complete, or that conditions were stable between observations;
- that the observations were not already wrong when they were recorded.

A signature proves who committed bytes and when. It says nothing about whether the
commercial statement inside them is accurate.
