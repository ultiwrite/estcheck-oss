# Contributing to EstCheck

EstCheck is released under the **Apache License, Version 2.0**. Contributions
are welcome, especially bug fixes, cryptographic verification tests,
documentation improvements, and standards-compliant interop enhancements.

## Maintenance Expectations

EstCheck is maintained on a **best-effort, asynchronous basis**. There are no
guaranteed response times, support commitments, or commercial SLAs. If you
need immediate modifications for your deployment, you are free to fork and
maintain your own build under Apache License 2.0.

## Before Opening a Pull Request

1. **Keep the trust invariants intact**:
   - Never weaken an adversarial or integrity test to make CI pass.
   - All signed artifacts must pass through `estcheck/trust.py` with explicit domain separation.
   - Never claim a stronger verification property than tests can falsify (`action_authorised` must remain `false`).
   - Do not commit live SQLite databases, private keys, credentials, or scraped third-party datasets.
2. **Run local checks**:
   ```bash
   pip install -e ".[dev]"
   python3 ops/run_ci_local.py --summary
   ```
3. **Update OpenAPI on API changes**:
   If you add or modify an endpoint in `estcheck/api.py`, update `docs/openapi.json`
   so `tests/test_openapi.py` passes.

## Local CI

Hosted GitHub Actions is currently unavailable for this repository: runs fail within
seconds, before any step starts, so a red mark there says nothing about the code.
`ops/run_ci_local.py` is the gate instead.

```bash
git config core.hooksPath .githooks                                  # once per clone: check before every push
python3 ops/run_ci_local.py --summary                                # all offline gates
python3 ops/run_ci_local.py --matrix 3.11,3.12 --audit --docker \
  --out ci-receipt.json                                              # before a release
```

`--matrix` needs [uv](https://docs.astral.sh/uv/). `--audit` and `--docker` need network access.
The receipt records the commit, whether the tree was dirty, and which gates were not run. It is
the operator's own statement, not independent verification.

## License of Contributions

Per Section 5 of the Apache License 2.0, any contribution intentionally
submitted for inclusion in this repository is licensed under Apache License 2.0
without additional terms or conditions.
