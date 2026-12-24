## Summary

<!-- Briefly describe what changed and why. -->

## Verification Checklist

- [ ] `python3 -m unittest discover -s tests` passes
- [ ] `python3 ops/check_asset_boundary.py` passes (no private keys, databases, or internal identifiers)
- [ ] `python3 examples/quickstart_walkthrough.py` passes
- [ ] No adversarial or integrity tests were weakened
- [ ] `docs/openapi.json` updated (if API routes changed)
