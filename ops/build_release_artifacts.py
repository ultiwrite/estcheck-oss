#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 DWS Offshore Fund
"""Build reproducible EstCheck release distributions, CycloneDX 1.5 SBOM, and PEP 503 Simple Index.

Never overwrites already-published release versions without explicit opt-in.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def generate_cyclonedx_sbom(repo_root: Path, version: str, out_path: Path) -> dict[str, Any]:
    """Generate a CycloneDX 1.5 JSON Software Bill of Materials from pyproject.toml."""
    pyproject = tomllib.loads((repo_root / "pyproject.toml").read_text(encoding="utf-8"))
    proj = pyproject["project"]
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    license_map = {
        "cryptography": "Apache-2.0 OR BSD-3-Clause",
        "requests": "Apache-2.0",
        "mcp": "MIT",
        "duckdb": "MIT",
        "pyarrow": "Apache-2.0",
        "networkx": "BSD-3-Clause",
        "igraph": "GPL-2.0-or-later",
        "scipy": "BSD-3-Clause",
        "numpy": "BSD-3-Clause",
        "pip-audit": "Apache-2.0",
    }

    components: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _add_dep(spec: str, scope: str, group: str) -> None:
        pkg = spec.split(">=")[0].split("==")[0].split("<")[0].split("~=")[0].strip()
        key = f"{pkg}:{group}"
        if key in seen:
            return
        seen.add(key)
        components.append(
            {
                "type": "library",
                "name": pkg,
                "version": spec,
                "scope": scope,
                "purl": f"pkg:pypi/{pkg}",
                "licenses": [{"expression": license_map.get(pkg, "NOASSERTION")}],
                "properties": [{"name": "estcheck:dependency_group", "value": group}],
            }
        )

    for dep in proj.get("dependencies", []):
        _add_dep(dep, "required", "core")
    for group, deps in (proj.get("optional-dependencies") or {}).items():
        for dep in deps:
            _add_dep(dep, "optional", group)

    sbom = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "version": 1,
        "metadata": {
            "timestamp": now,
            "component": {
                "type": "library",
                "name": proj["name"],
                "version": version,
                "purl": f"pkg:pypi/{proj['name']}@{version}",
                "licenses": [{"license": {"id": "Apache-2.0"}}],
                "copyright": "Copyright 2026 DWS Offshore Fund",
            },
        },
        "components": components,
    }
    out_path.write_text(json.dumps(sbom, indent=2) + "\n", encoding="utf-8")
    return sbom


def rebuild_pep503_index(releases_dir: Path) -> dict[str, Any]:
    """Generate PEP 503 Simple Repository HTML + JSON catalog across all staged v* directories."""
    versions: list[dict[str, Any]] = []
    links: list[str] = []

    for vdir in sorted(releases_dir.glob("v*")):
        if not vdir.is_dir():
            continue
        ver = vdir.name.lstrip("v")
        files_info = []
        for fp in sorted(vdir.iterdir()):
            if not fp.is_file():
                continue
            digest = sha256_file(fp)
            files_info.append({"filename": fp.name, "bytes": fp.stat().st_size, "sha256": digest})
            if fp.name.endswith((".whl", ".tar.gz")):
                rel_href = f"../../{vdir.name}/{fp.name}#sha256={digest}"
                links.append(
                    f'    <a href="{rel_href}" data-requires-python="&gt;=3.11">{fp.name}</a><br>'
                )
        versions.append({"version": ver, "tag": vdir.name, "files": files_info})

    simple_root = releases_dir / "simple"
    pkg_dir = simple_root / "estcheck"
    pkg_dir.mkdir(parents=True, exist_ok=True)

    (simple_root / "index.html").write_text(
        "<!doctype html>\n<html><head><meta charset=\"utf-8\"><title>EstCheck Simple Package Index</title></head>\n"
        "<body><h1>EstCheck PEP 503 Simple Index</h1>\n"
        "  <a href=\"estcheck/\">estcheck</a>\n"
        "</body></html>\n",
        encoding="utf-8",
    )
    (pkg_dir / "index.html").write_text(
        "<!doctype html>\n<html><head><meta charset=\"utf-8\"><title>Links for estcheck</title></head>\n"
        "<body><h1>Links for estcheck</h1>\n"
        + "\n".join(links)
        + "\n</body></html>\n",
        encoding="utf-8",
    )
    catalog = {
        "schema_version": "estcheck.releases.catalog.v1",
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "pep503_simple_index": "https://estcheck.com/releases/simple/",
        "install_command": f"pip install --extra-index-url https://estcheck.com/releases/simple/ estcheck=={versions[-1]['version']}" if versions else "",
        "releases": versions,
    }
    (releases_dir / "index.json").write_text(json.dumps(catalog, indent=2) + "\n", encoding="utf-8")
    return catalog


def main() -> int:
    parser = argparse.ArgumentParser(description="Build reproducible release dists, SBOM, and PEP 503 index.")
    parser.add_argument("--repo", default=str(Path(__file__).resolve().parent.parent))
    parser.add_argument("--version", required=True, help="Release version without leading v (e.g. 0.7.0)")
    parser.add_argument("--source-date-epoch", default="1766620800", help="Fixed UNIX timestamp for reproducible builds")
    parser.add_argument("--allow-rebuild-unreleased", action="store_true")
    args = parser.parse_args()

    repo_root = Path(args.repo).resolve()
    releases_dir = repo_root / "site" / "releases"
    target_dir = releases_dir / f"v{args.version}"
    if target_dir.exists() and not args.allow_rebuild_unreleased:
        raise SystemExit(f"Refusing to overwrite existing immutable release dir: {target_dir}")
    target_dir.mkdir(parents=True, exist_ok=True)

    env = dict(os.environ)
    env["SOURCE_DATE_EPOCH"] = str(args.source_date_epoch)
    with tempfile.TemporaryDirectory(prefix="estcheck_repro_build_") as tmp:
        out_tmp = Path(tmp) / "dist"
        subprocess.run(
            [sys.executable, "-m", "build", "--outdir", str(out_tmp)],
            cwd=str(repo_root),
            env=env,
            check=True,
        )
        checksum_lines = []
        for fp in sorted(out_tmp.iterdir()):
            if fp.is_file():
                dst = target_dir / fp.name
                shutil.copy2(fp, dst)
                checksum_lines.append(f"{sha256_file(dst)}  {dst.name}")

    sbom_path = target_dir / "sbom.cdx.json"
    generate_cyclonedx_sbom(repo_root, args.version, sbom_path)
    checksum_lines.append(f"{sha256_file(sbom_path)}  {sbom_path.name}")
    (target_dir / "SHA256SUMS.txt").write_text("\n".join(checksum_lines) + "\n", encoding="utf-8")

    catalog = rebuild_pep503_index(releases_dir)
    print(json.dumps(catalog, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
