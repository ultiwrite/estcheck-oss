# Security Policy

## Scope

Security reports are most valuable when they identify a way to bypass EstCheck's
documented integrity, authentication, SSRF, custody, or verification guarantees:

- Forging or replaying an Ed25519 signature across artifact domains
- Bypassing hash-chain, Merkle proof, RFC 3161 verification, or tamper detection
- Bypassing `estcheck/netguard.py` SSRF / DNS-rebinding protections
- Leaking private signing keys, backup encryption keys, or API keys
- Bypassing verify-only custody enforcement after restore

Before reporting, review [`THREAT-MODEL.md`](THREAT-MODEL.md) and
[`docs/TRUST-ARCHITECTURE.md`](docs/TRUST-ARCHITECTURE.md) for explicitly
documented non-guarantees (for example, local anchors without external
witnessing do not protect against a malicious operator controlling the host).

## Reporting a Vulnerability

Please **do not** open a public GitHub issue for an unpatched security
vulnerability.

Instead, use **GitHub Private Vulnerability Reporting** via the repository's
**Security → Advisories → Report a vulnerability** page.

Include:
1. A clear description of the vulnerability and affected files/commit.
2. Minimal reproduction steps or a standalone failing test case.
3. Observed impact relative to EstCheck's trust model.

## Response Policy

Reports are reviewed on a **best-effort basis** with no guaranteed response
window, bounty program, or commercial SLA. Confirmed vulnerabilities will be
addressed via a patch release and public advisory when resolved.
