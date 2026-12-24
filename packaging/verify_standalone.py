#!/usr/bin/env python3
"""Verify an EstCheck evidence pack. Standard library only.

A buyer should not have to clone a repository, install a package, or trust a
report the seller generated. This file verifies the package it ships inside, and
it needs nothing but Python 3:

    python3 verify.py            # verify the pack in this directory
    python3 verify.py --json     # machine-readable report

What it checks, and what each check is worth:

1. file integrity      every file listed in manifest.json has the digest and size
                       the manifest records, and no unlisted file is present
2. disclosure bound    every quoted fragment is within the declared character
                       limit, and no retained document body is present
3. count fidelity      the record counts in the manifest match the rows actually
                       in the dataset
4. commitment binding  the corpus head hash, record count and ledger id in the
                       manifest are exactly the ones in the signed commitment
5. commitment signature both signatures in the commitment verify against the
                       public key in trust/, over the domain-separated digest
                       the producer signs (Ed25519, implemented here)
6. external time       manifest.json carries an independent RFC 3161 timestamp;
                       this script runs `openssl ts -verify` when openssl exists
                       and otherwise reports the token as unchecked rather than
                       as verified

What it does not check, and the pack must not pretend otherwise:

- that any observation is factually accurate;
- that a vendor honoured what it published;
- that the signing key belongs to the seller, unless the expected key
  fingerprint in trust/TRUST-ANCHOR.md matches the one used here;
- that the corpus is complete, or that conditions were stable between
  observations.

Exit codes: 0 all checks passed, 1 a check failed, 2 usage or missing material.
"""
import argparse
import base64
import binascii
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

PACK_VERSION = 1
MANIFEST = "manifest.json"
EXEMPT_FILES = {"manifest.json", "manifest.json.tsr", "manifest.tsa.json",
                "verify-report.json"}


# ---------------------------------------------------------------- Ed25519
# RFC 8032 verification, implemented here so the pack needs no dependency.

_Q = 2 ** 255 - 19
_L = 2 ** 252 + 27742317777372353535851937790883648493
_D = -121665 * pow(121666, _Q - 2, _Q) % _Q
_I = pow(2, (_Q - 1) // 4, _Q)


def _sha512(data):
    return hashlib.sha512(data).digest()


def _inv(x):
    return pow(x, _Q - 2, _Q)


def _xrecover(y):
    xx = (y * y - 1) * _inv(_D * y * y + 1)
    x = pow(xx, (_Q + 3) // 8, _Q)
    if (x * x - xx) % _Q != 0:
        x = (x * _I) % _Q
    if (x * x - xx) % _Q != 0:
        return None
    if x % 2 != 0:
        x = _Q - x
    return x


_BY = 4 * _inv(5) % _Q
_BX = _xrecover(_BY)
_BASE = (_BX % _Q, _BY % _Q, 1, (_BX * _BY) % _Q)


def _edwards_add(p, q):
    x1, y1, z1, t1 = p
    x2, y2, z2, t2 = q
    a = ((y1 - x1) * (y2 - x2)) % _Q
    b = ((y1 + x1) * (y2 + x2)) % _Q
    c = (t1 * 2 * _D * t2) % _Q
    dd = (z1 * 2 * z2) % _Q
    e, f, g, h = b - a, dd - c, dd + c, b + a
    return ((e * f) % _Q, (g * h) % _Q, (f * g) % _Q, (e * h) % _Q)


def _scalar_mult(point, scalar):
    if scalar == 0:
        return (0, 1, 1, 0)
    q = _scalar_mult(point, scalar // 2)
    q = _edwards_add(q, q)
    if scalar & 1:
        q = _edwards_add(q, point)
    return q


def _encode_point(p):
    x, y, z, _ = p
    zinv = _inv(z)
    x, y = x * zinv % _Q, y * zinv % _Q
    value = y | ((x & 1) << 255)
    return value.to_bytes(32, "little")


def _decode_point(data):
    if len(data) != 32:
        raise ValueError("point must be 32 bytes")
    value = int.from_bytes(data, "little")
    sign = value >> 255
    y = value & ((1 << 255) - 1)
    if y >= _Q:
        raise ValueError("point is not canonical")
    x = _xrecover(y)
    if x is None:
        raise ValueError("point is not on the curve")
    if x & 1 != sign:
        x = _Q - x
    return (x, y, 1, (x * y) % _Q)


def ed25519_verify(public_key: bytes, signature: bytes, message: bytes) -> bool:
    """True only for a signature this key produced over this message."""
    if len(public_key) != 32 or len(signature) != 64:
        return False
    try:
        r_encoded, s_encoded = signature[:32], signature[32:]
        s = int.from_bytes(s_encoded, "little")
        if s >= _L:
            return False
        a = _decode_point(public_key)
        r = _decode_point(r_encoded)
        h = int.from_bytes(_sha512(r_encoded + public_key + message), "little") % _L
        left = _scalar_mult(_BASE, s)
        right = _edwards_add(r, _scalar_mult(a, h))
        return _encode_point(left) == _encode_point(right)
    except (ValueError, ZeroDivisionError):
        return False


def raw_public_key(pem_text: str) -> bytes:
    """The 32-byte key inside an Ed25519 SubjectPublicKeyInfo PEM."""
    if "PRIVATE KEY" in pem_text:
        raise ValueError("this file contains private key material")
    body = "".join(line for line in pem_text.strip().splitlines()
                   if not line.startswith("-----"))
    der = base64.b64decode(body)
    marker = bytes.fromhex("032100")
    index = der.find(marker)
    if index >= 0 and len(der) >= index + 3 + 32:
        return der[index + 3:index + 3 + 32]
    return der[-32:]


# ---------------------------------------------------------------- helpers

def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def canonical_json(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def signing_digest(artifact: str, version: int, digest_hex: str) -> str:
    """The domain-separated digest the producer signs, reproduced exactly."""
    if version == 1:
        return digest_hex
    return sha256_hex(f"estcheck:{artifact}:v{version}:{digest_hex}")


def verify_signature(public_key_pem: str, artifact: str, digest_hex: str,
                     signature_hex: str, version: int) -> bool:
    try:
        key = raw_public_key(public_key_pem)
        signature = bytes.fromhex(signature_hex or "")
    except (ValueError, binascii.Error):
        return False
    message = bytes.fromhex(signing_digest(artifact, version, digest_hex))
    return ed25519_verify(key, signature, message)


COMMITMENT_SIGNED_FIELDS = ("commitment_signature", "commitment_key_id",
                            "commitment_signature_version")


def commitment_body(commitment: dict) -> dict:
    return {k: v for k, v in commitment.items() if k not in COMMITMENT_SIGNED_FIELDS}


# ---------------------------------------------------------------- checks

class Report:
    def __init__(self):
        self.checks = []

    def add(self, name, ok, detail, weight="required"):
        self.checks.append({"check": name, "ok": bool(ok), "detail": detail,
                            "weight": weight})
        return ok

    @property
    def ok(self):
        return all(c["ok"] for c in self.checks if c["weight"] == "required")

    def as_dict(self):
        return {"ok": self.ok, "pack_version": PACK_VERSION,
                "checks": self.checks,
                "failed": [c["check"] for c in self.checks
                           if not c["ok"] and c["weight"] == "required"]}


def check_files(root: Path, manifest: dict, report: Report):
    listed = set()
    for entry in manifest.get("files", []):
        path = root / entry["path"]
        listed.add(entry["path"])
        if not path.is_file():
            report.add(f"file present: {entry['path']}", False, "missing")
            continue
        digest = sha256_file(path)
        size = path.stat().st_size
        report.add(f"file intact: {entry['path']}",
                   digest == entry.get("sha256") and size == entry.get("size"),
                   f"sha256={digest[:16]}… size={size}")
    present = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
    listed_posix = {item.replace("\\", "/") for item in listed}
    extra = sorted(present - listed_posix - EXEMPT_FILES)
    report.add("no unlisted files", not extra,
               "none" if not extra else f"unexpected: {extra}")


def check_disclosure(root: Path, manifest: dict, evidence: dict, report: Report):
    policy = manifest.get("disclosure") or {}
    limit = int(policy.get("max_fragment_chars") or 0)
    report.add("disclosure policy declared", bool(policy.get("policy")),
               policy.get("policy") or "missing")
    bodies = []
    too_long = []
    for record in evidence.get("propositions", []):
        for ref in record.get("evidence_refs") or []:
            span = ref.get("span") or ""
            if len(span) > limit:
                too_long.append((record.get("id"), len(span)))
    for path in root.rglob("*.json"):
        if path.name == MANIFEST:
            continue
        try:
            text = path.read_text()
        except (OSError, UnicodeDecodeError):
            continue
        if '"body"' in text and '"body_chars"' not in text:
            bodies.append(str(path.relative_to(root)))
    report.add("fragments within the declared limit", not too_long,
               f"limit={limit}" if not too_long else f"over limit: {too_long[:3]}")
    report.add("no retained document body included", not bodies,
               "none" if not bodies else f"suspicious: {bodies}")
    declared = policy.get("max_reconstruction_ratio")
    measured = recompute_ratio(evidence)
    report.add("declared disclosure is not understated",
               declared is not None and measured["max_ratio"] <= float(declared) + 1e-6,
               f"declared={declared} measured={measured['max_ratio']}"
               + (f" (worst observation {measured['worst'][:8]}…)"
                  if measured["worst"] else ""))


def recompute_ratio(evidence: dict) -> dict:
    """How much of each retained document its own quoted fragments reproduce."""
    fragments: dict[str, int] = {}
    for record in evidence.get("propositions", []):
        key = record.get("observation_id")
        if not key:
            continue
        fragments[key] = fragments.get(key, 0) + sum(
            len(ref.get("span") or "") for ref in record.get("evidence_refs") or [])
    worst_ratio, worst = 0.0, None
    for row in evidence.get("observations", []):
        body = int(row.get("body_chars") or 0)
        if not body:
            continue
        ratio = fragments.get(row.get("observation_id"), 0) / body
        if ratio > worst_ratio:
            worst_ratio, worst = ratio, row.get("observation_id")
    return {"max_ratio": round(worst_ratio, 3), "worst": worst}


def check_counts(manifest: dict, evidence: dict, report: Report):
    claims = manifest.get("claims") or {}
    propositions = len(evidence.get("propositions") or [])
    observations = len(evidence.get("observations") or [])
    report.add("proposition count matches the dataset",
               claims.get("propositions") == propositions,
               f"claimed={claims.get('propositions')} actual={propositions}")
    report.add("observation count matches the dataset",
               claims.get("observations") == observations,
               f"claimed={claims.get('observations')} actual={observations}")
    corpus = evidence.get("corpus") or {}
    report.add("ledger identity matches the dataset",
               corpus.get("ledger_id") == (manifest.get("ledger") or {}).get("ledger_id")
               and corpus.get("head_hash") == (manifest.get("ledger") or {}).get("head_hash"),
               "ledger id and head hash agree")


def check_scope(root: Path, manifest: dict, evidence: dict, report: Report):
    """A scoped pack must account for every candidate it considered.

    Authenticity is not completeness. This does not prove the scope contains no
    contradicting evidence; it proves the pack did not quietly drop a candidate it
    said it considered, and that the omissions it declares are the ones it made.
    """
    scope = evidence.get("scope") or manifest.get("scope")
    if not scope:
        return
    candidates = scope.get("candidates")
    included = scope.get("included")
    omitted = scope.get("omitted")
    if not all(isinstance(value, int) for value in (candidates, included, omitted)):
        report.add("scope declares its candidate counts", False,
                   f"candidates={candidates} included={included} omitted={omitted}")
        return
    declared_prop_omitted = scope.get("propositions_omitted")
    report.add("scope accounts for every candidate",
               included + (omitted if declared_prop_omitted is None else declared_prop_omitted)
               == candidates,
               f"included={included} + propositions_omitted={declared_prop_omitted} "
               f"vs candidates={candidates}")
    in_scope_obs = scope.get("observations_in_scope")
    obs_included = scope.get("observations_included")
    obs_restricted = scope.get("observations_restricted")
    if all(isinstance(value, int) for value in (in_scope_obs, obs_included, obs_restricted)):
        report.add("scope accounts for every observation it holds",
                   obs_included + obs_restricted == in_scope_obs,
                   f"included={obs_included} + restricted={obs_restricted} "
                   f"vs in_scope={in_scope_obs}")
    report.add("scope matches the rows actually shipped",
               included == len(evidence.get("propositions") or []),
               f"declared {included}, shipped {len(evidence.get('propositions') or [])}")
    path = root / "omitted.json"
    if not path.is_file():
        report.add("omitted candidates are listed", omitted == 0,
                   "omitted.json is missing" if omitted else "nothing was omitted")
        return
    document = json.loads(path.read_text())
    listed = document.get("omitted") or []
    report.add("omitted candidate list is complete", len(listed) == omitted,
               f"listed {len(listed)}, declared {omitted}")
    listed_digest = document.get("selection_digest") or ""
    declared_digest = scope.get("selection_digest") or ""
    report.add("omitted list carries the declared selection digest",
               listed_digest == declared_digest,
               f"omitted={listed_digest[:16]}\u2026 declared={declared_digest[:16]}\u2026")
    shipped = {prop.get("observation_id") for prop in evidence.get("propositions") or []}
    leaked = sorted({row.get("observation_id") for row in listed} & shipped)
    report.add("no omitted observation is also shipped", not leaked,
               ", ".join(leaked) if leaked else "no overlap")
    limits = scope.get("does_not_establish") or []
    report.add("the pack states what a scope does not prove", bool(limits),
               f"{len(limits)} limitation(s) stated")

def check_history(root: Path, manifest: dict, evidence: dict, report: Report):
    """The history file must be the one the dataset describes."""
    summary = evidence.get("history")
    if not summary:
        return
    name = summary.get("document") or "history.json"
    path = root / name
    if not path.is_file():
        report.add("the history document is present", False, name)
        return
    document = json.loads(path.read_text())
    counts = summary.get("counts") or {}
    actual = len(document.get("changes") or [])
    report.add("the history document matches its declared counts",
               counts.get("changes") == actual,
               f"declared {counts.get('changes')}, document holds {actual}")
    report.add("the history document states what it does not establish",
               bool(document.get("does_not_establish")),
               f"{len(document.get('does_not_establish') or [])} limitation(s) stated")
    dated = [row for row in document.get("changes") or []
             if row.get("effective_date") is not None and not row.get("effective_date_established")]
    report.add("no change claims an unestablished effective date", not dated,
               f"{len(dated)} change(s) carry an effective date with no basis")


def check_commitment(root: Path, manifest: dict, report: Report):
    anchors = (manifest.get("trust") or {}).get("commitments") or []
    if not anchors:
        report.add("a signed commitment is included", False, "none listed")
        return
    entry = anchors[0]
    path = root / entry["path"]
    if not path.is_file():
        report.add("commitment file present", False, entry["path"])
        return
    commitment = json.loads(path.read_text())
    keys = json.loads((root / (manifest["trust"]["public_keys"])).read_text())
    key_id = commitment.get("commitment_key_id")
    pem = (keys.get("public_keys") or {}).get(key_id)
    report.add("commitment names a published key", bool(pem),
               f"key_id={key_id}" if pem else f"key {key_id} not in trust/public_keys.json")
    if not pem:
        return
    body = commitment_body(commitment)
    digest = sha256_hex(canonical_json(body))
    version = int(commitment.get("commitment_signature_version") or 2)
    report.add("commitment body signature verifies",
               verify_signature(pem, "anchor-commitment", digest,
                                commitment.get("commitment_signature", ""), version),
               "Ed25519 over the domain-separated body digest")
    report.add("anchor statement hash verifies",
               sha256_hex(commitment.get("statement") or "") == commitment.get("statement_hash"),
               "sha256(statement)")
    report.add("anchor signature verifies over the statement",
               verify_signature(pem, "anchor", commitment.get("statement_hash", ""),
                                commitment.get("anchor_signature", ""), 2),
               "Ed25519 over the statement digest")
    token_name = entry.get("timestamp_token")
    if token_name:
        token = root / token_name
        openssl = shutil.which("openssl")
        if not token.is_file():
            report.add("commitment carries an RFC 3161 token", False, token_name)
        elif not openssl:
            report.add("commitment carries an RFC 3161 token", True,
                       "token present; openssl not installed, so it was NOT verified here",
                       weight="informational")
        else:
            cafile = "/etc/ssl/certs/ca-certificates.crt"
            command = [openssl, "ts", "-verify", "-in", str(token), "-data", str(path)]
            if Path(cafile).exists():
                command += ["-CAfile", cafile]
            completed = subprocess.run(command, capture_output=True, text=True, timeout=120)
            report.add("commitment carries an RFC 3161 token",
                       completed.returncode == 0
                       and "Verification: OK" in (completed.stdout or ""),
                       (completed.stdout or completed.stderr).strip().splitlines()[-1]
                       if (completed.stdout or completed.stderr).strip() else "no output")
    ledger = manifest.get("ledger") or {}
    report.add("manifest head is the committed head",
               ledger.get("head_hash") == commitment.get("head_hash")
               and ledger.get("chain_head") == commitment.get("chain_head")
               and ledger.get("ledger_id") == commitment.get("ledger_id"),
               f"head={str(commitment.get('head_hash'))[:16]}… "
               f"count={commitment.get('chain_head')}")


def check_external_time(root: Path, manifest: dict, report: Report):
    entry = (manifest.get("trust") or {}).get("manifest_timestamp") or {}
    token = root / (entry.get("token") or "manifest.json.tsr")
    if not token.is_file():
        report.add("manifest carries an external timestamp", False,
                   "no manifest.json.tsr in the pack")
        return
    openssl = shutil.which("openssl")
    if not openssl:
        report.add("manifest carries an external timestamp", True,
                   "token present; openssl not installed, so it was NOT verified here",
                   weight="informational")
        return
    cafile = entry.get("cafile") or "/etc/ssl/certs/ca-certificates.crt"
    command = [openssl, "ts", "-verify", "-in", str(token),
               "-data", str(root / MANIFEST)]
    if Path(cafile).exists():
        command += ["-CAfile", cafile]
    completed = subprocess.run(command, capture_output=True, text=True, timeout=120)
    output = (completed.stdout + completed.stderr).strip().splitlines()
    verdict = output[-1] if output else ""
    report.add("manifest carries an external timestamp",
               completed.returncode == 0 and "Verification: OK" in (completed.stdout or ""),
               verdict or f"openssl exit {completed.returncode}")
    report.add("timestamp authority is named",
               bool(entry.get("tsa_url")), entry.get("tsa_url") or "missing",
               weight="informational")


def verify(root: Path) -> Report:
    report = Report()
    manifest_path = root / MANIFEST
    if not manifest_path.is_file():
        report.add("manifest present", False, str(manifest_path))
        return report
    manifest = json.loads(manifest_path.read_text())
    report.add("manifest schema version", manifest.get("format_version") == PACK_VERSION,
               f"format_version={manifest.get('format_version')}")
    check_files(root, manifest, report)
    evidence_path = root / "evidence.json"
    evidence = json.loads(evidence_path.read_text()) if evidence_path.is_file() else {}
    check_disclosure(root, manifest, evidence, report)
    check_counts(manifest, evidence, report)
    check_scope(root, manifest, evidence, report)
    check_history(root, manifest, evidence, report)
    check_commitment(root, manifest, report)
    check_external_time(root, manifest, report)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify an EstCheck evidence pack offline.")
    parser.add_argument("path", nargs="?", default=".", help="pack directory")
    parser.add_argument("--json", action="store_true", help="machine-readable report")
    args = parser.parse_args()
    root = Path(args.path).resolve()
    if not root.is_dir():
        print(f"not a directory: {root}", file=sys.stderr)
        return 2
    report = verify(root)
    payload = report.as_dict()
    if args.json:
        print(json.dumps(payload, indent=1))
    else:
        for check in report.checks:
            mark = "PASS" if check["ok"] else ("FAIL" if check["weight"] == "required"
                                               else "NOTE")
            print(f"[{mark}] {check['check']}: {check['detail']}")
        print()
        print("VERIFIED" if report.ok else "NOT VERIFIED: "
              + ", ".join(payload["failed"]))
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
