"""Production off-box custody backends for Cloudflare R2 and Backblaze B2.

Implements two complementary off-box storage backends sharing the exact
`estcheck.custody` backend interface (`put`, `get`, `exists`, `list`, `delete`,
`describe`):

1. `S3CompatibleBackend`: Zero-dependency AWS Signature Version 4 (SigV4) client
   supporting Cloudflare R2 (`https://<account>.r2.cloudflarestorage.com`) and
   Backblaze B2 (`https://s3.<region>.backblazeb2.com`) via a common interface.
   Uses standard library `hmac`/`hashlib`/`urllib` (no bespoke cryptography).
   Validated against official AWS SigV4 test vectors.

2. `WranglerR2Backend`: Uses an authenticated local `wrangler` CLI session
   (`wrangler r2 object put/get/delete --remote`) so authorized operators with
   existing Cloudflare OAuth access can execute encrypted off-box backups and
   restores without provisioning or storing static S3 keys.

Security invariants:
- Never logs secret access keys, authorization signatures, or encryption keys.
- Never writes plaintext databases to public storage; callers should pass
  `encrypt_key` (AES-256-GCM via `estcheck.custody.write_set`).
- Enforces create-only immutability checks when `immutable=True` by checking
  existence before overwrite and verifying post-upload SHA-256 / ETag integrity.
"""
from __future__ import annotations

import datetime
import hashlib
import hmac
import os
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

from .custody import CustodyError, sha256_hex

S3_UNSIGNED_PAYLOAD = "UNSIGNED-PAYLOAD"
DEFAULT_MAX_RETRIES = 3
DEFAULT_RETRY_BACKOFF = 1.0


def _hmac_sha256(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def sigv4_signing_key(secret_key: str, date_stamp: str, region: str, service: str = "s3") -> bytes:
    """Derive an AWS Signature Version 4 signing key (RFC 2104 HMAC-SHA256)."""
    k_date = _hmac_sha256(("AWS4" + secret_key).encode("utf-8"), date_stamp)
    k_region = _hmac_sha256(k_date, region)
    k_service = _hmac_sha256(k_region, service)
    return _hmac_sha256(k_service, "aws4_request")


def canonical_uri(path: str) -> str:
    """URI-encode path segments per AWS SigV4 specification (preserve '/')."""
    if not path:
        return "/"
    if not path.startswith("/"):
        path = "/" + path
    return "/".join(urllib.parse.quote(seg, safe="-_.~") for seg in path.split("/"))


def canonical_query_string(query: dict[str, str] | None) -> str:
    if not query:
        return ""
    pairs = sorted(
        (urllib.parse.quote(str(k), safe="-_.~"), urllib.parse.quote(str(v), safe="-_.~"))
        for k, v in query.items()
    )
    return "&".join(f"{k}={v}" for k, v in pairs)


def sign_s3_request(
    *,
    method: str,
    host: str,
    path: str,
    query: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
    payload_sha256: str,
    access_key_id: str,
    secret_access_key: str,
    region: str = "auto",
    service: str = "s3",
    amz_date: str | None = None,
) -> dict[str, str]:
    """Compute AWS Signature Version 4 headers for an S3-compatible request.

    Returns a clean header dict suitable for `urllib.request.Request`.
    Never mutates inputs and never exposes the secret key in returned headers.
    """
    if amz_date is None:
        now = datetime.datetime.now(datetime.timezone.utc)
        amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = amz_date[:8]

    norm_headers: dict[str, str] = {}
    for k, v in (headers or {}).items():
        norm_headers[k.strip().lower()] = " ".join(str(v).strip().split())
    norm_headers["host"] = host.strip().lower()
    norm_headers["x-amz-content-sha256"] = payload_sha256
    norm_headers["x-amz-date"] = amz_date

    sorted_keys = sorted(norm_headers.keys())
    canon_headers = "".join(f"{k}:{norm_headers[k]}\n" for k in sorted_keys)
    signed_headers = ";".join(sorted_keys)

    canon_req = "\n".join([
        method.upper(),
        canonical_uri(path),
        canonical_query_string(query),
        canon_headers,
        signed_headers,
        payload_sha256,
    ])
    credential_scope = f"{date_stamp}/{region}/{service}/aws4_request"
    string_to_sign = "\n".join([
        "AWS4-HMAC-SHA256",
        amz_date,
        credential_scope,
        hashlib.sha256(canon_req.encode("utf-8")).hexdigest(),
    ])
    signing_key = sigv4_signing_key(secret_access_key, date_stamp, region, service)
    signature = hmac.new(signing_key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()

    auth_header = (
        f"AWS4-HMAC-SHA256 Credential={access_key_id}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )

    out = dict(norm_headers)
    out["authorization"] = auth_header
    return out


class S3CompatibleBackend:
    """Production S3-compatible custody backend for Cloudflare R2 and Backblaze B2.

    Uses path-style addressing (`https://<endpoint>/<bucket>/<prefix>/<key>`)
    which works uniformly across Cloudflare R2, Backblaze B2, and MinIO.
    """

    name = "s3_compatible"

    def __init__(
        self,
        *,
        provider: str,
        endpoint_url: str,
        bucket: str,
        access_key_id: str,
        secret_access_key: str,
        region: str = "auto",
        prefix: str = "",
        timeout: int = 60,
        max_retries: int = DEFAULT_MAX_RETRIES,
        retry_backoff: float = DEFAULT_RETRY_BACKOFF,
        transport=None,
    ):
        if not endpoint_url.startswith(("https://", "http://")):
            raise CustodyError("endpoint_url must start with https:// or http://")
        if not bucket or "/" in bucket:
            raise CustodyError("bucket name must be non-empty and contain no '/'")
        if not access_key_id or not secret_access_key:
            raise CustodyError("access_key_id and secret_access_key are required")

        self.provider = provider  # e.g. "cloudflare_r2" or "backblaze_b2"
        parsed = urllib.parse.urlparse(endpoint_url.rstrip("/"))
        self.scheme = parsed.scheme
        self.host = parsed.netloc
        self.endpoint_url = f"{self.scheme}://{self.host}"
        self.bucket = bucket
        self._access_key_id = access_key_id
        self._secret_access_key = secret_access_key
        self.region = region
        self.prefix = prefix.strip("/")
        self.timeout = timeout
        self.max_retries = max(1, int(max_retries))
        self.retry_backoff = float(retry_backoff)
        self._transport = transport

    @classmethod
    def for_cloudflare_r2(
        cls,
        *,
        account_id: str,
        bucket: str,
        access_key_id: str,
        secret_access_key: str,
        prefix: str = "",
        **kwargs,
    ) -> "S3CompatibleBackend":
        return cls(
            provider="cloudflare_r2",
            endpoint_url=f"https://{account_id}.r2.cloudflarestorage.com",
            bucket=bucket,
            access_key_id=access_key_id,
            secret_access_key=secret_access_key,
            region="auto",
            prefix=prefix,
            **kwargs,
        )

    @classmethod
    def for_backblaze_b2(
        cls,
        *,
        region: str,
        bucket: str,
        access_key_id: str,
        secret_access_key: str,
        prefix: str = "",
        **kwargs,
    ) -> "S3CompatibleBackend":
        return cls(
            provider="backblaze_b2",
            endpoint_url=f"https://s3.{region}.backblazeb2.com",
            bucket=bucket,
            access_key_id=access_key_id,
            secret_access_key=secret_access_key,
            region=region,
            prefix=prefix,
            **kwargs,
        )

    @classmethod
    def from_env(cls, provider: str = "auto") -> "S3CompatibleBackend":
        """Construct from standard R2_* or B2_* environment variables.

        Never prints or returns credential values in error messages.
        """
        want = provider.lower()
        r2_ready = all(
            os.environ.get(k)
            for k in ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET")
        )
        b2_ready = all(
            os.environ.get(k)
            for k in ("B2_REGION", "B2_KEY_ID", "B2_APPLICATION_KEY", "B2_BUCKET")
        )
        if want in ("auto", "r2", "cloudflare_r2") and r2_ready:
            return cls.for_cloudflare_r2(
                account_id=os.environ["R2_ACCOUNT_ID"],
                bucket=os.environ["R2_BUCKET"],
                access_key_id=os.environ["R2_ACCESS_KEY_ID"],
                secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
                prefix=os.environ.get("R2_PREFIX", "estcheck-custody"),
            )
        if want in ("auto", "b2", "backblaze_b2") and b2_ready:
            return cls.for_backblaze_b2(
                region=os.environ["B2_REGION"],
                bucket=os.environ["B2_BUCKET"],
                access_key_id=os.environ["B2_KEY_ID"],
                secret_access_key=os.environ["B2_APPLICATION_KEY"],
                prefix=os.environ.get("B2_PREFIX", "estcheck-custody"),
            )
        raise CustodyError(
            f"off-box S3 credentials not configured for provider={provider!r} "
            "(set R2_ACCOUNT_ID/R2_ACCESS_KEY_ID/R2_SECRET_ACCESS_KEY/R2_BUCKET "
            "or B2_REGION/B2_KEY_ID/B2_APPLICATION_KEY/B2_BUCKET)"
        )

    def _full_key(self, key: str) -> str:
        clean = key.lstrip("/")
        if ".." in Path(clean).parts:
            raise CustodyError(f"object key escapes bucket prefix: {key!r}")
        return f"{self.prefix}/{clean}" if self.prefix else clean

    def _object_path(self, key: str) -> str:
        return f"/{self.bucket}/{self._full_key(key)}"

    def describe(self) -> dict:
        return {
            "backend": self.name,
            "provider": self.provider,
            "endpoint": self.endpoint_url,
            "bucket": self.bucket,
            "prefix": self.prefix,
            "region": self.region,
            "durable": True,
            "off_box": True,
            "credentials_in_repo": False,
        }

    def _request(
        self,
        method: str,
        path: str,
        *,
        query: dict[str, str] | None = None,
        data: bytes = b"",
        extra_headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        payload_hash = hashlib.sha256(data).hexdigest()
        last_exc: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            headers = sign_s3_request(
                method=method,
                host=self.host,
                path=path,
                query=query,
                headers=extra_headers,
                payload_sha256=payload_hash,
                access_key_id=self._access_key_id,
                secret_access_key=self._secret_access_key,
                region=self.region,
            )
            qs = canonical_query_string(query)
            url = f"{self.endpoint_url}{canonical_uri(path)}" + (f"?{qs}" if qs else "")
            if self._transport is not None:
                status, resp_headers, body = self._transport(method, url, headers, data)
                if status < 500 and status != 429:
                    return status, resp_headers, body
                last_exc = CustodyError(f"S3 {self.provider} returned HTTP {status}")
            else:
                req = urllib.request.Request(
                    url,
                    data=data if method in ("PUT", "POST") else None,
                    method=method,
                    headers=headers,
                )
                try:
                    with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                        return resp.status, dict(resp.headers.items()), resp.read()
                except urllib.error.HTTPError as exc:
                    body = exc.read() if exc.fp else b""
                    if exc.code < 500 and exc.code != 429:
                        return exc.code, dict(exc.headers.items()), body
                    last_exc = CustodyError(f"S3 {self.provider} returned HTTP {exc.code}")
                except OSError as exc:
                    last_exc = CustodyError(f"S3 {self.provider} unreachable: {type(exc).__name__}")
            if attempt < self.max_retries and self.retry_backoff > 0:
                time.sleep(self.retry_backoff * attempt)
        raise last_exc or CustodyError(f"S3 {self.provider} request failed")

    def put(self, key: str, data: bytes, *, immutable: bool = True, verify_after_put: bool = True) -> dict:
        digest = sha256_hex(data)
        if immutable and self.exists(key):
            existing = self.get(key)
            if existing != data:
                raise CustodyError(f"refusing to overwrite immutable object {key}")
            return {"key": key, "sha256": digest, "written": False, "idempotent": True}

        path = self._object_path(key)
        status, resp_headers, _ = self._request(
            "PUT",
            path,
            data=data,
            extra_headers={
                "content-type": "application/octet-stream",
                "x-amz-meta-estcheck-sha256": digest,
            },
        )
        if status not in (200, 201, 204):
            raise CustodyError(f"S3 {self.provider} PUT refused {key}: HTTP {status}")

        if verify_after_put:
            readback = self.get(key)
            actual = sha256_hex(readback)
            if actual != digest:
                raise CustodyError(
                    f"post-upload integrity check failed for {key}: "
                    f"expected {digest[:16]}, got {actual[:16]}"
                )

        return {
            "key": key,
            "sha256": digest,
            "size": len(data),
            "written": True,
            "verified_readback": verify_after_put,
            "etag": resp_headers.get("ETag") or resp_headers.get("etag"),
        }

    def get(self, key: str) -> bytes:
        status, _, body = self._request("GET", self._object_path(key))
        if status == 404:
            raise FileNotFoundError(key)
        if status != 200:
            raise CustodyError(f"S3 {self.provider} GET failed for {key}: HTTP {status}")
        return body

    def exists(self, key: str) -> bool:
        status, _, _ = self._request("HEAD", self._object_path(key))
        if status == 200:
            return True
        if status == 404:
            return False
        raise CustodyError(f"S3 {self.provider} HEAD failed for {key}: HTTP {status}")

    def list(self, prefix: str = "") -> list[str]:
        full_prefix = self._full_key(prefix) if prefix else (self.prefix + "/" if self.prefix else "")
        keys: list[str] = []
        token: str | None = None
        while True:
            query = {"list-type": "2"}
            if full_prefix:
                query["prefix"] = full_prefix
            if token:
                query["continuation-token"] = token
            status, _, body = self._request("GET", f"/{self.bucket}", query=query)
            if status != 200:
                raise CustodyError(f"S3 {self.provider} LIST failed: HTTP {status}")
            root = ET.fromstring(body)
            ns = ""
            if root.tag.startswith("{"):
                ns = root.tag.split("}")[0] + "}"
            for content in root.findall(f"{ns}Contents"):
                key_el = content.find(f"{ns}Key")
                if key_el is not None and key_el.text:
                    rel = key_el.text
                    if self.prefix and rel.startswith(self.prefix + "/"):
                        rel = rel[len(self.prefix) + 1:]
                    keys.append(rel)
            trunc = root.find(f"{ns}IsTruncated")
            if trunc is not None and trunc.text == "true":
                nxt = root.find(f"{ns}NextContinuationToken")
                token = nxt.text if nxt is not None else None
                if not token:
                    break
            else:
                break
        return sorted(keys)

    def delete(self, key: str) -> bool:
        status, _, _ = self._request("DELETE", self._object_path(key))
        if status in (200, 204):
            return True
        if status == 404:
            return False
        raise CustodyError(f"S3 {self.provider} DELETE failed for {key}: HTTP {status}")


def find_wrangler_executable() -> str | None:
    """Locate an authorized local wrangler executable without installing packages."""
    env_bin = os.environ.get("ESTCHECK_WRANGLER_BIN")
    if env_bin and Path(env_bin).exists():
        return env_bin
    on_path = shutil.which("wrangler")
    if on_path:
        return on_path
    exe_name = "wrangler.cmd" if os.name == "nt" else "wrangler"
    local_bin = Path.cwd() / "node_modules" / ".bin" / exe_name
    if local_bin.exists():
        return str(local_bin)
    return None


class WranglerR2Backend:
    """Off-box Cloudflare R2 custody backend backed by an authenticated Wrangler CLI.

    Enables immediate encrypted R2 off-box custody using existing Cloudflare OAuth
    credentials with zero static S3 keys stored in the repository or environment.
    """

    name = "cloudflare_r2_wrangler"

    def __init__(
        self,
        *,
        bucket: str,
        prefix: str = "estcheck-custody",
        wrangler_bin: str | None = None,
        timeout: int = 120,
    ):
        if not bucket or "/" in bucket:
            raise CustodyError("bucket name must be non-empty and contain no '/'")
        exe = wrangler_bin or find_wrangler_executable()
        if not exe:
            raise CustodyError("wrangler CLI not found; install wrangler or configure S3CompatibleBackend")
        self.bucket = bucket
        self.prefix = prefix.strip("/")
        self.wrangler_bin = exe
        self.timeout = timeout

    def _object_ref(self, key: str) -> str:
        clean = key.lstrip("/")
        if ".." in Path(clean).parts:
            raise CustodyError(f"object key escapes bucket prefix: {key!r}")
        full = f"{self.prefix}/{clean}" if self.prefix else clean
        return f"{self.bucket}/{full}"

    def describe(self) -> dict:
        return {
            "backend": self.name,
            "provider": "cloudflare_r2",
            "bucket": self.bucket,
            "prefix": self.prefix,
            "durable": True,
            "off_box": True,
            "auth_mode": "wrangler_oauth_session",
            "credentials_in_repo": False,
        }

    def _run(self, args: list[str]) -> subprocess.CompletedProcess:
        cmd = [self.wrangler_bin, "r2", "object", *args, "--remote"]
        return subprocess.run(cmd, capture_output=True, text=True, timeout=self.timeout)

    def put(self, key: str, data: bytes, *, immutable: bool = True, verify_after_put: bool = True) -> dict:
        digest = sha256_hex(data)
        if immutable and self.exists(key):
            existing = self.get(key)
            if existing != data:
                raise CustodyError(f"refusing to overwrite immutable object {key}")
            return {"key": key, "sha256": digest, "written": False, "idempotent": True}

        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "object.bin"
            src.write_bytes(data)
            res = self._run(["put", self._object_ref(key), "--file", str(src), "--content-type", "application/octet-stream"])
        if res.returncode != 0:
            raise CustodyError(f"wrangler r2 put failed for {key}: {(res.stderr or res.stdout).strip()[:300]}")

        if verify_after_put:
            readback = self.get(key)
            actual = sha256_hex(readback)
            if actual != digest:
                raise CustodyError(
                    f"post-upload integrity check failed for {key}: "
                    f"expected {digest[:16]}, got {actual[:16]}"
                )
        return {
            "key": key,
            "sha256": digest,
            "size": len(data),
            "written": True,
            "verified_readback": verify_after_put,
        }

    def get(self, key: str) -> bytes:
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp) / "object.bin"
            res = self._run(["get", self._object_ref(key), "--file", str(dst)])
            if res.returncode != 0:
                msg = (res.stderr or res.stdout).strip()
                if "404" in msg or "not found" in msg.lower() or "specified key does not exist" in msg.lower():
                    raise FileNotFoundError(key)
                raise CustodyError(f"wrangler r2 get failed for {key}: {msg[:300]}")
            return dst.read_bytes()

    def exists(self, key: str) -> bool:
        try:
            self.get(key)
            return True
        except FileNotFoundError:
            return False

    def list(self, prefix: str = "") -> list[str]:
        raise CustodyError("WranglerR2Backend does not enumerate objects; reference sets by set_id/manifest")

    def delete(self, key: str) -> bool:
        res = self._run(["delete", self._object_ref(key)])
        if res.returncode == 0:
            return True
        msg = (res.stderr or res.stdout).strip()
        if "404" in msg or "not found" in msg.lower():
            return False
        raise CustodyError(f"wrangler r2 delete failed for {key}: {msg[:300]}")
