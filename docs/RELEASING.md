# EstCheck Release Engineering, Provenance & Distribution Guide

SPDX-License-Identifier: Apache-2.0 · Copyright 2026 DWS Offshore Fund

This document specifies how EstCheck builds reproducible Python distributions,
publishes immutable release packages without silently replacing prior versions,
and prepares PyPI Trusted Publishing and durable scholarly archival.

## 1. Installing Verified Releases Today (Zero Account Required)

EstCheck publishes verified wheels, source distributions, SHA-256 checksums,
hash-pinned requirements files, `release-manifest.json`, and CycloneDX 1.5
Software Bills of Materials (SBOMs) on an immutable static
[PEP 503 Simple Repository Index](https://estcheck.com/releases/simple/).

> **Security Notice — Avoiding `--extra-index-url` Dependency Confusion:**
> While the `estcheck` package name remains unclaimed on public PyPI (`HTTP 404`),
> **do not** use bare `pip install --extra-index-url https://estcheck.com/releases/simple/ estcheck`:
> if an unrelated third party were to register `estcheck` on PyPI with a higher version,
> `pip` could resolve it from PyPI. Always prefer **hash-pinned direct wheel URLs**
> or `requirements-estcheck-<version>.txt` with `--require-hashes`:

```bash
# Recommended: direct hash-pinned wheel install (immune to PyPI name hijacking)
pip install --no-deps --require-hashes \
  -r https://estcheck.com/releases/v0.8.0/requirements-estcheck-0.8.0.txt
pip install cryptography>=42.0.0

# Or install the exact wheel URL with inline SHA-256 fragment (see SHA256SUMS.txt):
# pip install "https://estcheck.com/releases/v0.8.0/estcheck-0.8.0-py3-none-any.whl#sha256=<WHEEL_SHA256>"

# Optional scientific analytics or MCP extras from a verified source checkout:
# pip install ".[aletheia]"   # or pip install ".[mcp]"
```

Every wheel and source distribution URL in `/releases/simple/estcheck/` also embeds
its exact `#sha256=<digest>` fragment so `pip` automatically rejects corrupted
or modified archives.

### Verify Checksums Manually

```bash
curl -fsSLO https://estcheck.com/releases/v0.8.0/SHA256SUMS.txt
curl -fsSLO https://estcheck.com/releases/v0.8.0/estcheck-0.8.0-py3-none-any.whl
sha256sum -c --ignore-missing SHA256SUMS.txt
```

## 2. Immutability Policy

1. **Git tags are immutable.** Published release tags (`v0.4.0`, `v0.5.0`,
   `v0.6.0`, `v0.7.0`, `v0.8.0`, ...) are never force-moved or deleted. Any defect
   requires a new semantic version plus an append-only correction record in
   `site/data/corrections.json`.
2. **Release archives are immutable.** `ops/build_release_artifacts.py` refuses
   to overwrite previously published version directories under `site/releases/`
   unless `--allow-rebuild-unreleased` is explicitly passed for a pre-tag
   candidate.

## 3. Reproducible Local Build + CycloneDX 1.5 SBOM

```bash
python3 ops/build_release_artifacts.py \
  --version 0.8.0 \
  --source-date-epoch 1766620800
```

This script:

1. Exports `SOURCE_DATE_EPOCH` so wheel ZIP timestamps and tar mtimes are
   deterministic.
2. Builds `estcheck-<version>-py3-none-any.whl` and `estcheck-<version>.tar.gz`
   via `python -m build`.
3. Emits a CycloneDX 1.5 JSON SBOM (`site/releases/v<version>/sbom.cdx.json`),
   hash-pinned `requirements-estcheck-<version>.txt`, and machine-readable
   `release-manifest.json`.
4. Computes SHA-256 digests for all artifacts into `site/releases/v<version>/SHA256SUMS.txt`.
5. Regenerates the PEP 503 Simple Index (`site/releases/simple/index.html`,
   `site/releases/simple/estcheck/index.html`) and machine-readable catalog
   (`site/releases/index.json`) across all archived versions.

## 4. Owner-Only External Registry Setup (Pending Maintainer Action)

The following external publication surfaces require interactive owner
credentials and have **not** been claimed as completed:

### A. PyPI Trusted Publishing (OIDC)

1. Confirm the `estcheck` package name is available or owned by your PyPI account at `https://pypi.org/project/estcheck/`.
2. Open `https://pypi.org/manage/account/publishing/` and add a Pending Publisher:
   - Project name: `estcheck`
   - Owner: `ultiwrite`
   - Repository: `estcheck-oss`
   - Workflow: `publish-pypi.yml`
   - Environment: `pypi`
3. In GitHub repo settings (`Settings -> Environments`), create environment `pypi`.
4. Re-run `.github/workflows/publish-pypi.yml` (or publish the next release tag) once GitHub Actions billing/quota is active.

### B. GitHub Release Binary Attachments (`uploads.github.com`)

Automated `gh release upload` from restricted OAuth tokens that scope only to
`api.github.com` returns `HTTP 401` on `uploads.github.com`. Repository owners
with a full `repo`-scoped PAT or web session may optionally attach the exact
same SHA-256-verified `.whl`, `.tar.gz`, `SHA256SUMS.txt`, and `sbom.cdx.json`
files from `site/releases/v<version>/` to the GitHub Release page.

### C. Durable Scholarly Archival (Zenodo DOI & Software Heritage)

1. **Zenodo GitHub Integration:** Sign in at `https://zenodo.org/account/settings/github/`, flip the switch ON for `ultiwrite/estcheck-oss`, and publish a GitHub Release to mint a concept DOI + version-specific DOI. Then add the returned DOI to `CITATION.cff` (`identifiers:` field) in the subsequent release.
2. **Software Heritage Archive:** Submit `https://github.com/ultiwrite/estcheck-oss` via `https://archive.softwareheritage.org/save/` (no account required; generates a persistent SWHID).
