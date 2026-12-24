"""RFC 3161 timestamp evidence for a published ledger commitment.

The local anchor proves that the operator signed a chain position. It does not
prove *when*. Anyone who controls the machine and the key can produce an
identical-looking anchor tomorrow, so a local anchor alone cannot distinguish a
faithful history from a rewritten one.

A timestamp authority is an independent third party that signs
`genTime || messageImprint` under its own key. Once a commitment is stamped and
the token is published, the operator can no longer move that commitment in
time, and a verifier who does not trust the operator can check the token
against a certificate chain they choose.

What this establishes, and what it does not:

- Establishes: an independent party observed this exact byte sequence before
  `genTime`. Combined with a signature the operator cannot forge and a chain the
  operator cannot reorder unnoticed, a rewrite of that commitment after
  `genTime` is detectable.
- Does not establish: that every claim inside the commitment is true, that the
  observations were collected honestly, or that the operator published every
  commitment it stamped. A gap in the sequence is visible as a gap, not as
  proof of good faith.

Transport is stdlib only. ASN.1 and CMS handling are delegated to `openssl ts`,
which is present on any machine that can verify a certificate chain, so the
verifier does not need this package.
"""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

TIMESTAMP_VERSION = 1
DEFAULT_TSA = "https://timestamp.digicert.com"
FALLBACK_TSAS = ("https://timestamp.sectigo.com",)
MAX_RESPONSE_BYTES = 1 << 20
MAX_QUERY_BYTES = 1 << 16
CA_BUNDLE_CANDIDATES = (
    "/etc/ssl/certs/ca-certificates.crt",
    "/etc/pki/tls/certs/ca-bundle.crt",
    "/etc/ssl/cert.pem",
    "/usr/local/etc/openssl/cert.pem",
)
CA_BUNDLE_ENV = "ESTCHECK_TSA_CAFILE"
REQUEST_CONTENT_TYPE = "application/timestamp-query"


class TimestampError(Exception):
    pass


def openssl_available() -> bool:
    return shutil.which("openssl") is not None


def _openssl(args, *, stdin: bytes | None = None, timeout: int = 30) -> subprocess.CompletedProcess:
    if not openssl_available():
        raise TimestampError("openssl is not available; RFC 3161 verification cannot run here")
    try:
        return subprocess.run(["openssl", *args], input=stdin, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise TimestampError("openssl timed out") from exc


def ca_bundle(explicit: str | None = None) -> str | None:
    """The trust store a verifier chooses. Never inferred from the operator."""
    if explicit:
        return explicit
    configured = os.environ.get(CA_BUNDLE_ENV)
    if configured:
        return configured
    for candidate in CA_BUNDLE_CANDIDATES:
        if Path(candidate).exists():
            return candidate
    return None


def build_query(path) -> bytes:
    """A timestamp request over the exact bytes of `path`."""
    path = Path(path)
    data = path.read_bytes()
    if not data:
        raise TimestampError("cannot timestamp an empty file")
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "request.tsq"
        result = _openssl(["ts", "-query", "-data", str(path), "-sha256", "-cert",
                           "-out", str(out)])
        if result.returncode != 0 or not out.exists():
            raise TimestampError("openssl could not build a timestamp request: "
                                 + result.stderr.decode("utf-8", "replace").strip()[:200])
        query = out.read_bytes()
    if len(query) > MAX_QUERY_BYTES:
        raise TimestampError("timestamp request is implausibly large")
    return query


def submit(query: bytes, tsa_url: str = DEFAULT_TSA, *, timeout: int = 20) -> bytes:
    """Send one timestamp request. One attempt: retries belong to the caller."""
    if not query:
        raise TimestampError("empty timestamp request")
    if not tsa_url.startswith(("https://", "http://")):
        raise TimestampError("timestamp authority must be an http(s) URL")
    request = urllib.request.Request(
        tsa_url, data=query,
        headers={"Content-Type": REQUEST_CONTENT_TYPE,
                 "User-Agent": "estcheck-timestamp/1"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        raise TimestampError(f"timestamp authority returned HTTP {exc.code}") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise TimestampError(f"timestamp authority unreachable: {type(exc).__name__}") from exc
    if len(body) > MAX_RESPONSE_BYTES:
        raise TimestampError("timestamp response is implausibly large")
    return body


def _reply_text(token: bytes) -> str:
    with tempfile.NamedTemporaryFile(suffix=".tsr", delete=False) as handle:
        handle.write(token)
        name = handle.name
    try:
        result = _openssl(["ts", "-reply", "-in", name, "-text"])
        if result.returncode != 0:
            raise TimestampError("openssl could not read the timestamp response: "
                                 + result.stderr.decode("utf-8", "replace").strip()[:200])
        return result.stdout.decode("utf-8", "replace")
    finally:
        Path(name).unlink(missing_ok=True)


def _gmt_to_iso(text: str) -> str | None:
    try:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.strptime(text, "%b %d %H:%M:%S %Y GMT"))
    except (TypeError, ValueError):
        return None


def parse_reply(token: bytes) -> dict:
    """The facts a timestamp response states about itself, before verification."""
    text = _reply_text(token)
    if "Status: Granted" not in text:
        reason = "timestamp authority refused the request"
        for line in text.splitlines():
            if "Status description" in line and "unspecified" not in line:
                reason = line.split(":", 1)[1].strip()
        return {"granted": False, "reason": reason, "status_text": text[:400]}
    fields = {}
    for line in text.splitlines():
        stripped = line.strip()
        if ":" not in stripped:
            continue
        key, _, value = stripped.partition(":")
        fields.setdefault(key.strip(), value.strip())
    granted_at = _gmt_to_iso(fields.get("Time stamp", ""))
    if granted_at is None:
        return {"granted": False, "reason": "timestamp response has no readable genTime"}
    return {
        "granted": True,
        "gen_time": granted_at,
        "serial": fields.get("Serial number"),
        "policy": fields.get("Policy OID"),
        "hash_algorithm": fields.get("Hash Algorithm"),
    }


def _verify_with(token: bytes, *, cafile: str | None, query: bytes | None = None,
                 data_path=None) -> dict:
    exporter = ca_bundle(cafile)
    if exporter is None:
        return {"ok": False, "status": "trust_store_unavailable",
                "reason": "no CA bundle available for timestamp verification"}
    with tempfile.TemporaryDirectory() as tmp:
        tsr = Path(tmp) / "token.tsr"
        tsr.write_bytes(token)
        command = ["ts", "-verify", "-in", str(tsr)]
        if query is not None:
            tsq = Path(tmp) / "request.tsq"
            tsq.write_bytes(query)
            command += ["-queryfile", str(tsq)]
        else:
            command += ["-data", str(data_path)]
        command += ["-CAfile", exporter]
        result = _openssl(command)
    output = (result.stdout + result.stderr).decode("utf-8", "replace")
    ok = result.returncode == 0 and "Verification: OK" in output
    return {
        "ok": ok,
        "status": "verified" if ok else "verification_failed",
        "ca_bundle": exporter,
        "bound_by": "request_and_nonce" if query is not None else "message_imprint",
        "detail": output.strip()[:600],
        "reason": None if ok else "the timestamp token does not verify against the chosen trust store",
    }


def verify(token: bytes, query: bytes, *, cafile: str | None = None) -> dict:
    """Submission-time check: proves the authority answered this very request.

    Checking the nonce is possible only while the original request is in hand.
    """
    return _verify_with(token, cafile=cafile, query=query)


def verify_file(token: bytes, path, *, cafile: str | None = None) -> dict:
    """Third-party check: proves the token was issued over this exact file.

    A verifier who did not make the request cannot check the nonce, so this
    binds on the message imprint, which is what the signature actually covers.
    """
    path = Path(path)
    if not path.exists():
        return {"ok": False, "status": "bad_input", "reason": f"no file at {path}"}
    return _verify_with(token, cafile=cafile, data_path=path)


def evidence_record(commitment_path, token: bytes, query: bytes, *, tsa_url: str,
                    verification: dict, parsed: dict | None = None) -> dict:
    """The published sidecar for one stamped commitment.

    It carries no secret and no evidence content: a digest, a token, and the URL
    a verifier can reach to obtain their own copy of the same commitment.
    """
    commitment_path = Path(commitment_path)
    parsed = parsed if parsed is not None else parse_reply(token)
    record = {
        "format": "estcheck-rfc3161-evidence",
        "format_version": TIMESTAMP_VERSION,
        "commitment_file": commitment_path.name,
        "commitment_sha256": hashlib.sha256(commitment_path.read_bytes()).hexdigest(),
        "tsa_url": tsa_url,
        "hash_algorithm": parsed.get("hash_algorithm") or "sha256",
        "gen_time": parsed.get("gen_time"),
        "serial": parsed.get("serial"),
        "policy": parsed.get("policy"),
        "token_file": commitment_path.name + ".tsr",
        "verification": {k: v for k, v in verification.items() if k != "detail"},
        "independently_timestamped": bool(verification.get("ok")),
        "establishes": [
            "an independent timestamp authority observed this exact commitment before gen_time",
            "the commitment's ledger head predates gen_time unless the operator also controlled the authority",
        ],
        "does_not_establish": [
            "that the operator stamped or published every commitment it produced",
            "that the observations inside the commitment are accurate",
        ],
        "written_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    return record


def stamp(commitment_path, *, tsa_url: str = DEFAULT_TSA, cafile: str | None = None,
          timeout: int = 20, submitter=submit, fallbacks: tuple = ()) -> dict:
    """Request, store in memory, and independently verify one timestamp token."""
    commitment_path = Path(commitment_path)
    query = build_query(commitment_path)
    attempts = [tsa_url, *[url for url in fallbacks if url != tsa_url]]
    errors = []
    token = None
    used = tsa_url
    for url in attempts:
        try:
            token = submitter(query, url, timeout=timeout)
            used = url
            break
        except TimestampError as exc:
            errors.append({"tsa_url": url, "error": str(exc)})
    if token is None:
        raise TimestampError("no timestamp authority granted the request: "
                             + json.dumps(errors))
    parsed = parse_reply(token)
    if not parsed.get("granted"):
        raise TimestampError(parsed.get("reason") or "timestamp request was not granted")
    verification = verify(token, query, cafile=cafile)
    record = evidence_record(commitment_path, token, query, tsa_url=used,
                             verification=verification, parsed=parsed)
    record["attempts"] = errors
    return {"token": token, "query": query, "evidence": record,
            "parsed": parsed, "verification": verification, "ok": bool(verification.get("ok"))}


def verify_commitment(path, token_bytes: bytes, *, cafile: str | None = None) -> dict:
    """Clean-room check of a published commitment against its published token."""
    path = Path(path)
    verification = verify_file(token_bytes, path, cafile=cafile)
    parsed = parse_reply(token_bytes)
    return {
        "ok": bool(verification.get("ok")) and bool(parsed.get("granted")),
        "commitment_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "gen_time": parsed.get("gen_time"),
        "serial": parsed.get("serial"),
        "verification": verification,
        "reason": None if verification.get("ok") else verification.get("reason"),
    }
