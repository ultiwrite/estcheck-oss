"""Portfolio run for the website-operator case receipt.

One CSV of opaque case reference, domain, and expected operator becomes a
directory of signed receipts plus a manifest for that run only. Cases are
processed in input order, with one active ledger writer.
"""

import csv
import hashlib
import io
import json
import math
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout
from functools import partial
from pathlib import Path

from . import config, trust
from .api import valid_domain
from .examples import EXAMPLE_NOTE
from .ledger import canonical_json, sha256_hex, strict_loads
from .operator_review import validate_case
from .receipt import issue_receipt, render_markdown

MAX_WORKERS = 4
COLUMNS = ("case_ref", "domain", "expected_operator")
MANIFEST_TYPE = "estcheck.case-batch"
EXPORTED = ("issued", "replayed")


def load_cases(path: Path) -> list[dict]:
    text = path.read_text(encoding="utf-8-sig")
    reader = csv.DictReader(io.StringIO(text), strict=True)
    try:
        if not reader.fieldnames:
            raise ValueError("case CSV needs a header row: case_ref,domain,expected_operator")
        fields = [(name or "").strip() for name in reader.fieldnames]
        missing = [name for name in COLUMNS if name not in fields]
        if missing:
            raise ValueError("case CSV is missing columns: " + ", ".join(missing))
        if len(fields) != len(set(fields)):
            raise ValueError("case CSV contains duplicate columns")
        reader.fieldnames = fields
        rows = []
        for raw in reader:
            if None in raw:
                raise ValueError(f"case CSV line {reader.line_num} has more fields than its header")
            rows.append({name: (raw.get(name) or "").strip() for name in COLUMNS})
        return rows
    except csv.Error as exc:
        raise ValueError(f"invalid case CSV at line {reader.line_num}: {exc}") from exc


def _case_receipts(ledger, case_ref: str) -> list[dict]:
    found = []
    for row in ledger.receipts():
        payload = strict_loads(row["payload"])
        case = payload.get("case_review") or {}
        if case.get("case_reference") == case_ref:
            found.append(payload)
    return found


def _prepare(row: dict) -> dict:
    base = {"case_ref": row["case_ref"], "domain": row["domain"], "expected_operator": row["expected_operator"]}
    if not any(base.values()):
        return {**base, "status": "skipped_empty"}
    try:
        operator = validate_case(row["case_ref"], row["expected_operator"])
        domain = config.normalize_domain(row["domain"])
        if not valid_domain(domain):
            raise ValueError("invalid domain format")
    except ValueError as exc:
        return {**base, "status": "invalid", "detail": str(exc)}
    return {**base, "status": "ready", "domain": domain, "expected_operator": operator}


def _source_status(receipt: dict) -> dict:
    sources = (receipt.get("evidence") or {}).get("sources") or {}
    return {name: item.get("status") for name, item in sources.items() if isinstance(item, dict)}


def _read_receipt(path: Path):
    try:
        return strict_loads(path.read_text(encoding="utf-8"))
    except (ValueError, RecursionError):
        return {}


def _atomic_write(path: Path, content: bytes) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temp_path = Path(handle.name)
        try:
            handle.write(content)
            handle.close()
            temp_path.replace(path)
        finally:
            temp_path.unlink(missing_ok=True)


def _place(out_dir: Path, result: dict) -> dict:
    receipt = result.pop("receipt")
    priors = result.pop("priors")
    directory = out_dir / "cases" / result["case_ref"]
    directory.mkdir(parents=True, exist_ok=True)
    stable_json = directory / "receipt.json"
    result["outcome"] = receipt.get("verdict")
    result["receipt_id"] = receipt.get("receipt_id")
    result["receipt_hash"] = receipt.get("receipt_hash")
    result["source_status"] = _source_status(receipt)

    json_path = stable_json
    existing = _read_receipt(stable_json) if stable_json.exists() else None
    if existing is not None and existing != receipt and existing in priors:
        json_path = directory / f"{receipt['receipt_id']}.json"
        existing = _read_receipt(json_path) if json_path.exists() else None
    markdown_path = json_path.with_suffix(".md")
    markdown = render_markdown(receipt).encode("utf-8")
    if (
        (json_path.exists() and existing != receipt)
        or (markdown_path.exists() and markdown_path.read_bytes() != markdown)
    ):
        result["status"] = "artifact_conflict"
        result["detail"] = "existing case export does not match the recorded receipt; left in place"
        return result
    if not json_path.exists():
        _atomic_write(json_path, (json.dumps(receipt, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    if not markdown_path.exists():
        _atomic_write(markdown_path, markdown)
    result["files"] = {
        "json": json_path.relative_to(out_dir).as_posix(),
        "markdown": markdown_path.relative_to(out_dir).as_posix(),
    }
    result["key_id"] = receipt["key_id"]
    result["markdown_sha256"] = hashlib.sha256(markdown).hexdigest()
    result["example"] = receipt.get("scope_note") == EXAMPLE_NOTE
    return result


def run_case_batch(
    ledger,
    csv_path: Path,
    out_dir: Path,
    *,
    workers: int = 1,
    timeout_seconds: float = 120,
    new_assessment: bool = False,
    example: bool = False,
    issue_fn=None,
) -> dict:
    if not 1 <= workers <= MAX_WORKERS:
        raise ValueError(f"workers must be from 1 to {MAX_WORKERS}")
    if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be finite and positive")
    issuer = issue_fn if issue_fn is not None else partial(issue_receipt, example=example)
    rows = [_prepare(row) for row in load_cases(csv_path)]
    if not ledger.keys.ensure_keypair():
        raise RuntimeError("case batch manifest signing unavailable")
    out_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    started = time.time()

    def execute(plan: dict) -> dict:
        t0 = time.perf_counter()
        priors = _case_receipts(ledger, plan["case_ref"])
        if any((item.get("scope_note") == EXAMPLE_NOTE) != example for item in priors):
            return {**plan, "status": "conflict", "detail": "use a separate ledger for live and example cases"}
        conflict = [
            item for item in priors
            if item.get("counterparty", {}).get("domain") != plan["domain"]
            or (item.get("case_review") or {}).get("expected_operator") != plan["expected_operator"]
        ]
        if conflict:
            prior = conflict[-1]
            return {
                **plan,
                "status": "conflict",
                "detail": "stored case reference has a different domain or operator; prior receipt left unchanged",
                "receipt_id": prior.get("receipt_id"),
                "receipt_hash": prior.get("receipt_hash"),
                "elapsed_seconds": round(time.perf_counter() - t0, 3),
            }
        if priors and not new_assessment:
            return {
                **plan,
                "status": "replayed",
                "receipt": priors[-1],
                "priors": priors,
                "elapsed_seconds": round(time.perf_counter() - t0, 3),
            }
        try:
            receipt = issuer(
                ledger, plan["domain"],
                case_ref=plan["case_ref"], expected_operator=plan["expected_operator"],
            )
        except (ValueError, RuntimeError, OSError) as exc:
            return {**plan, "status": "error", "detail": str(exc), "elapsed_seconds": round(time.perf_counter() - t0, 3)}
        return {**plan, "status": "issued", "receipt": receipt, "priors": priors,
                "elapsed_seconds": round(time.perf_counter() - t0, 3)}

    placed = []
    timed_out = False
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for plan in rows:
            if plan["status"] != "ready":
                placed.append(plan)
                continue
            if timed_out:
                placed.append({**plan, "status": "not_run", "detail": "an earlier case timed out"})
                continue
            try:
                item = pool.submit(execute, plan).result(timeout=timeout_seconds)
            except FuturesTimeout:
                timed_out = True
                placed.append({
                    **plan,
                    "status": "timeout",
                    "detail": f"case exceeded {timeout_seconds:g}s; no receipt was exported for it",
                })
                continue
            if item["status"] in EXPORTED:
                try:
                    item = _place(out_dir, item)
                except OSError as exc:
                    item.update(status="error", detail=f"case export could not be written: {exc.strerror}")
            placed.append(item)
    counts: dict[str, int] = {}
    for item in placed:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    manifest = {
        "type": MANIFEST_TYPE,
        "schema_version": 2,
        "run_id": uuid.uuid4().hex,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started)),
        "finished_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "workers": workers,
        "timeout_seconds": timeout_seconds,
        "new_assessment": new_assessment,
        "example": example,
        "public_key": "collector_public_key.pem",
        "key_id": ledger.keys.key_id(),
        "counts": counts,
        "cases": placed,
    }
    signature = ledger.keys.sign(trust.signing_digest(
        trust.ARTIFACT_CASE_BATCH_MANIFEST, trust.SIGNATURE_V2,
        sha256_hex(canonical_json(manifest))))
    if not signature:
        raise RuntimeError("case batch manifest signing unavailable")
    manifest["signature"] = signature
    manifest["signature_version"] = trust.SIGNATURE_V2
    _atomic_write(out_dir / manifest["public_key"], ledger.keys.public_key_pem().encode("utf-8"))
    _atomic_write(out_dir / "manifest.json", (json.dumps(manifest, indent=2) + "\n").encode("utf-8"))
    return manifest
