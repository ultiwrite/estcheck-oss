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
   python3 -m unittest discover -s tests -v
   python3 -m unittest tests.test_fuzz -v
   python3 ops/check_asset_boundary.py
   python3 examples/quickstart_walkthrough.py
   ```
3. **Update OpenAPI on API changes**:
   If you add or modify an endpoint in `estcheck/api.py`, update `docs/openapi.json`
   so `tests/test_openapi.py` passes.

## License of Contributions

Per Section 5 of the Apache License 2.0, any contribution intentionally
submitted for inclusion in this repository is licensed under Apache License 2.0
without additional terms or conditions.
