## Summary

<!-- Briefly describe what changed and why. -->

## Verification Checklist

- [ ] `python3 ops/run_ci_local.py --summary` passes (hosted Actions is unavailable; paste the last line)
- [ ] `python3 ops/check_asset_boundary.py` passes (no private keys, databases, or internal identifiers)
- [ ] `python3 examples/quickstart_walkthrough.py` passes
- [ ] No adversarial or integrity tests were weakened
- [ ] `docs/openapi.json` updated (if API routes changed)
