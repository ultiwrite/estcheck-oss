"""Tests for S3-compatible R2/B2 custody backend and AWS SigV4 test vectors."""
from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

from estcheck import config, custody, s3_custody
from estcheck.ledger import Ledger


class SigV4VectorTests(unittest.TestCase):
    def test_official_aws_sigv4_get_object_vector(self):
        """Validate against official AWS S3 SigV4 GET example vector."""
        # Reference from AWS Signature Version 4 test suite (Example: GET Object)
        headers = s3_custody.sign_s3_request(
            method="GET",
            host="examplebucket.s3.amazonaws.com",
            path="/test.txt",
            headers={"range": "bytes=0-9"},
            payload_sha256="e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
            access_key_id="AKIAIOSFODNN7EXAMPLE",
            secret_access_key="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
            region="us-east-1",
            service="s3",
            amz_date="20130524T000000Z",
        )
        expected_sig = "f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"
        self.assertIn(f"Signature={expected_sig}", headers["authorization"])
        self.assertIn("SignedHeaders=host;range;x-amz-content-sha256;x-amz-date", headers["authorization"])

    def test_official_aws_sigv4_put_object_vector(self):
        """Validate against official AWS S3 SigV4 PUT example vector."""
        payload = b"Welcome to Amazon S3."
        payload_hash = hashlib.sha256(payload).hexdigest()
        headers = s3_custody.sign_s3_request(
            method="PUT",
            host="examplebucket.s3.amazonaws.com",
            path="/test$file.text",
            headers={
                "date": "Fri, 24 May 2013 00:00:00 GMT",
                "x-amz-storage-class": "REDUCED_REDUNDANCY",
            },
            payload_sha256=payload_hash,
            access_key_id="AKIAIOSFODNN7EXAMPLE",
            secret_access_key="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
            region="us-east-1",
            service="s3",
            amz_date="20130524T000000Z",
        )
        expected_sig = "98ad721746da40c64f1a55b78f14c238d841ea1380cd77a1b5971af0ece108bd"
        self.assertIn(f"Signature={expected_sig}", headers["authorization"])


class _FakeS3Transport:
    """In-memory S3 HTTP simulator for testing R2/B2 endpoints, retries, and tamper detection."""

    def __init__(self, *, fail_first_puts: int = 0, corrupt_readback: bool = False):
        self.objects: dict[str, bytes] = {}
        self.fail_first_puts = fail_first_puts
        self.corrupt_readback = corrupt_readback
        self.calls: list[tuple[str, str]] = []

    def __call__(self, method: str, url: str, headers: dict, data: bytes):
        self.calls.append((method, url))
        self.assert_signed(headers)
        # Extract path after host
        path = url.split("://", 1)[1].split("/", 1)[1]
        if "?" in path:
            path, qs = path.split("?", 1)
        else:
            qs = ""
        if method == "PUT":
            if self.fail_first_puts > 0:
                self.fail_first_puts -= 1
                return 503, {}, b"transient error"
            self.objects[path] = data
            return 200, {"ETag": '"test-etag"'}, b""
        if method == "HEAD":
            if path in self.objects:
                return 200, {}, b""
            return 404, {}, b""
        if method == "GET":
            if "list-type=2" in qs:
                bucket = path.split("/", 1)[0]
                prefix = ""
                for part in qs.split("&"):
                    if part.startswith("prefix="):
                        import urllib.parse
                        prefix = urllib.parse.unquote(part.split("=", 1)[1])
                items = []
                for full_k in sorted(self.objects.keys()):
                    k = full_k[len(bucket) + 1:]
                    if k.startswith(prefix):
                        items.append(f"<Contents><Key>{k}</Key></Contents>")
                xml = f"<ListBucketResult><IsTruncated>false</IsTruncated>{''.join(items)}</ListBucketResult>"
                return 200, {}, xml.encode("utf-8")
            if path not in self.objects:
                return 404, {}, b""
            blob = self.objects[path]
            if self.corrupt_readback:
                blob = bytes([blob[0] ^ 0xFF]) + blob[1:]
            return 200, {}, blob
        if method == "DELETE":
            if path in self.objects:
                del self.objects[path]
                return 204, {}, b""
            return 404, {}, b""
        return 405, {}, b""

    @staticmethod
    def assert_signed(headers: dict):
        if "authorization" not in headers or not headers["authorization"].startswith("AWS4-HMAC-SHA256 "):
            raise AssertionError("unsigned S3 request")


class S3CustodyBackendTests(unittest.TestCase):
    def test_r2_and_b2_constructors_hide_secrets(self):
        r2 = s3_custody.S3CompatibleBackend.for_cloudflare_r2(
            account_id="acct123", bucket="estcheck-custody",
            access_key_id="AK_TEST", secret_access_key="SUPER_SECRET_VALUE",
            prefix="prod",
        )
        b2 = s3_custody.S3CompatibleBackend.for_backblaze_b2(
            region="us-west-004", bucket="estcheck-dr",
            access_key_id="B2_KEY", secret_access_key="ANOTHER_SECRET",
            prefix="dr",
        )
        self.assertEqual(r2.endpoint_url, "https://acct123.r2.cloudflarestorage.com")
        self.assertEqual(b2.endpoint_url, "https://s3.us-west-004.backblazeb2.com")
        for desc in (str(r2.describe()), str(b2.describe())):
            self.assertNotIn("SUPER_SECRET_VALUE", desc)
            self.assertNotIn("ANOTHER_SECRET", desc)

    def test_encrypted_custody_roundtrip_and_retries_and_immutability(self):
        transport = _FakeS3Transport(fail_first_puts=1)
        backend = s3_custody.S3CompatibleBackend.for_cloudflare_r2(
            account_id="acct123", bucket="estcheck-custody",
            access_key_id="AK_TEST", secret_access_key="SECRET",
            prefix="sets-root", retry_backoff=0.0, transport=transport,
        )
        key_hex = "a1" * 32
        old_home = config.DEFAULT_HOME
        try:
            with tempfile.TemporaryDirectory() as src_tmp, tempfile.TemporaryDirectory() as dst_tmp:
                config.DEFAULT_HOME = Path(src_tmp)
                with Ledger() as ledger:
                    ledger.append_observation("example.com", "site", {"hello": "world"}, "web")
                    pub_pem = ledger.keys.public_key_pem()
                    res = custody.write_set(ledger, backend, set_id="s3-test-1", encrypt_with=key_hex)
                self.assertTrue(bool(res.get("manifest_hash")))
                self.assertTrue(res["encrypted"])
                # Verify ciphertext commitment exists in manifest
                import json
                m = json.loads(backend.get("sets/s3-test-1/manifest.json").decode("utf-8"))
                for entry in m["objects"]:
                    self.assertIn("ciphertext_sha256", entry)
                    self.assertIn("sha256", entry)
                    self.assertNotEqual(entry["ciphertext_sha256"], entry["sha256"])

                # Immutable overwrite refusal
                with self.assertRaises(custody.CustodyError):
                    backend.put("sets/s3-test-1/manifest.json", b"tampered", immutable=True)

                # Independent encrypted restore succeeds
                rest = custody.restore_set(
                    backend, "s3-test-1", Path(dst_tmp) / "restored",
                    encryption=key_hex, public_key_pem=pub_pem,
                )
                self.assertTrue(rest["ok"])
                self.assertEqual(rest["chain_head"], 1)
                self.assertFalse(rest["signing_capable"])

                # Wrong key rejected
                bad = custody.restore_set(
                    backend, "s3-test-1", Path(dst_tmp) / "bad",
                    encryption="b2" * 32, public_key_pem=pub_pem,
                )
                self.assertFalse(bad["ok"])
                self.assertFalse(bad["restored"])
                undec = (bad.get("verification") or {}).get("undecryptable") or []
                self.assertIn("ledger.db", undec)
        finally:
            config.DEFAULT_HOME = old_home

    def test_post_upload_corruption_detected(self):
        transport = _FakeS3Transport(corrupt_readback=True)
        backend = s3_custody.S3CompatibleBackend.for_backblaze_b2(
            region="us-west-004", bucket="estcheck-dr",
            access_key_id="B2_KEY", secret_access_key="SECRET",
            retry_backoff=0.0, transport=transport,
        )
        with self.assertRaises(custody.CustodyError):
            backend.put("obj.bin", b"authentic-bytes", verify_after_put=True)


if __name__ == "__main__":
    unittest.main()
