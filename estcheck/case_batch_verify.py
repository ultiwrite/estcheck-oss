"""Verify a signed case run offline with independently trusted public keys."""

import hashlib
from collections import Counter
from pathlib import Path

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .case_batch import COLUMNS, EXPORTED, MANIFEST_TYPE, _prepare, load_cases
from .examples import EXAMPLE_NOTE
from . import trust
from .ledger import canonical_json, sha256_hex, strict_loads
from .receipt import INDEPENDENT_TIMESTAMP, verify_receipt


def _read(path: Path):
    return strict_loads(path.read_text(encoding="utf-8"))


def _artifact(root: Path, path: str) -> Path:
    candidate = root / path
    if not candidate.resolve().is_relative_to(root):
        raise ValueError("artifact leaves the run directory")
    return candidate


def _verify_case(root: Path, case: dict, trusted: dict) -> None:
    public_key = trusted.get(case["key_id"])
    if public_key is None:
        raise ValueError(f"untrusted receipt key {case['key_id']}")
    standard = f"cases/{case['case_ref']}/receipt.json"
    revision = f"cases/{case['case_ref']}/{case['receipt_id']}.json"
    paths = case["files"]
    if paths["json"] not in (standard, revision) or paths["markdown"] != paths["json"][:-5] + ".md":
        raise ValueError("unexpected receipt file path")
    receipt = _read(_artifact(root, paths["json"]))
    result = verify_receipt(receipt, public_key_pem=public_key[1])
    if not result["ok"]:
        raise ValueError(result["reason"])
    review = receipt.get("case_review", {})
    if (
        result["receipt_id"] != case["receipt_id"]
        or result["receipt_hash"] != case["receipt_hash"]
        or receipt["verdict"] != case["outcome"]
        or receipt["counterparty"]["domain"] != case["domain"]
        or (receipt.get("scope_note") == EXAMPLE_NOTE) != case.get("example")
        or review.get("case_reference") != case["case_ref"]
        or review.get("expected_operator") != case["expected_operator"]
    ):
        raise ValueError("signed receipt does not match the manifest row")
    markdown = _artifact(root, paths["markdown"]).read_bytes()
    if hashlib.sha256(markdown).hexdigest() != case["markdown_sha256"]:
        raise ValueError("Markdown digest mismatch")


def verify_case_batch(run_dir: Path, key_paths: list[Path], *, csv_path: Path | None = None) -> dict:
    try:
        trusted = {}
        for path in key_paths:
            key = serialization.load_pem_public_key(path.read_bytes())
            if not isinstance(key, Ed25519PublicKey):
                raise ValueError("expected an Ed25519 verification key")
            pem = key.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
            trusted[sha256_hex(pem)[:16]] = (key, pem)

        root = run_dir.resolve()
        manifest = _read(_artifact(root, "manifest.json"))
        if not isinstance(manifest, dict) or manifest.get("type") != MANIFEST_TYPE or manifest.get("schema_version") != 2:
            raise ValueError("expected a signed case batch manifest (schema 2)")
        signature = manifest.pop("signature", None)
        manifest_version = int(manifest.pop("signature_version", trust.SIGNATURE_V1))
        key_id = manifest["key_id"]
        if key_id not in trusted:
            raise ValueError(f"untrusted manifest key {key_id}")
        if not trust.verify_artifact(trusted[key_id][0], trust.ARTIFACT_CASE_BATCH_MANIFEST,
                                     sha256_hex(canonical_json(manifest)), signature,
                                     manifest_version):
            raise ValueError("manifest signature invalid")
        if manifest.get("public_key") != "collector_public_key.pem":
            raise ValueError("unexpected bundled key path")
        if _artifact(root, manifest["public_key"]).read_bytes() != trusted[key_id][1].encode("ascii"):
            raise ValueError("bundled public key differs from the trusted manifest key")
        cases = manifest["cases"]
        if not isinstance(cases, list) or not isinstance(manifest["example"], bool) or not isinstance(manifest["run_id"], str):
            raise ValueError("invalid manifest metadata")
        counts = Counter(case["status"] for case in cases)
        if counts != manifest["counts"]:
            raise ValueError("manifest status counts do not match its rows")
        if csv_path is not None:
            expected = [_prepare(row) for row in load_cases(csv_path)]
            if (
                [tuple(case[field] for field in COLUMNS) for case in cases]
                != [tuple(case[field] for field in COLUMNS) for case in expected]
            ):
                raise ValueError("manifest rows do not match the input CSV")
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, UnsupportedAlgorithm) as exc:
        return {"ok": False, "reason": str(exc)}

    errors = []
    outcomes = Counter()
    verified = 0
    for case in cases:
        if case["status"] not in EXPORTED:
            continue
        try:
            _verify_case(root, case, trusted)
            if case.get("example") != manifest["example"]:
                raise ValueError("receipt scope does not match the run")
        except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
            errors.append({"case_ref": case["case_ref"], "reason": str(exc)})
        else:
            verified += 1
            outcomes[case["outcome"]] += 1

    return {
        "ok": not errors,
        "complete": not errors and verified > 0 and verified + counts["skipped_empty"] == len(cases),
        "run_id": manifest["run_id"],
        "manifest_key_id": key_id,
        "input_csv_checked": csv_path is not None,
        "counts": dict(counts),
        "verified_receipts": verified,
        "outcomes": dict(outcomes),
        "example": manifest["example"],
        "errors": errors,
        "independent_timestamp": INDEPENDENT_TIMESTAMP,
    }
