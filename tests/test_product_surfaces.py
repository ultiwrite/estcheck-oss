import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from estcheck import config, product  # noqa: E402
from estcheck.api import App  # noqa: E402
from estcheck.ledger import Ledger  # noqa: E402

PACK = ROOT / "offers" / "samples" / "estcheck-pack"


class ProductDescriptorTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self._previous_home = os.environ.get("ESTCHECK_HOME")
        self._previous_default = config.DEFAULT_HOME
        os.environ["ESTCHECK_HOME"] = self.tmp.name
        config.DEFAULT_HOME = Path(self.tmp.name)
        self.addCleanup(self._restore)

    def _restore(self):
        config.DEFAULT_HOME = self._previous_default
        if self._previous_home is None:
            os.environ.pop("ESTCHECK_HOME", None)
        else:
            os.environ["ESTCHECK_HOME"] = self._previous_home

    def test_the_descriptor_describes_the_pack_that_exists(self):
        payload = product.descriptor()
        self.assertTrue(payload["available"])
        manifest = json.loads((PACK / "manifest.json").read_text())
        self.assertEqual(payload["pack"]["pack_id"], manifest["pack_id"])
        self.assertEqual(payload["pack"]["claims"]["propositions"],
                         payload["measured_coverage"]["propositions"])

    def test_measured_coverage_is_read_from_the_pack_not_typed_in(self):
        evidence = json.loads((PACK / "evidence.json").read_text())
        measured = product.coverage()
        self.assertEqual(measured["propositions"], len(evidence["propositions"]))
        self.assertEqual(measured["counterparties"],
                         len({row["domain"] for row in evidence["propositions"]}))
        self.assertEqual(measured["observations"], evidence["corpus"]["observations"])

    def test_the_descriptor_claims_no_buyer_and_no_revenue(self):
        payload = product.descriptor()
        self.assertEqual(payload["realised"]["buyers"], 0)
        self.assertEqual(payload["realised"]["revenue_usd"], 0)
        self.assertFalse(payload["purchase"]["listed"])
        self.assertIsNone(payload["purchase"]["purchase_path"])

    def test_the_descriptor_does_not_promise_repository_free_verification_it_cannot_give(self):
        payload = product.descriptor()
        self.assertFalse(payload["verification"]["requires_repository_access"])
        self.assertFalse(payload["verification"]["requires_account"])
        self.assertFalse(payload["verification"]["requires_network"])

    def test_the_historical_depth_is_reported_as_hours(self):
        payload = product.descriptor()
        depth = payload["measured_coverage"]["depth_hours"]
        self.assertIsNotNone(depth)
        self.assertLess(depth, 48, "a marketable claim of maturity would be dishonest here")
        self.assertTrue(any("hours long" in item for item in payload["limitations"]))

    def test_the_sample_zip_contains_a_verifier_and_a_manifest(self):
        import io
        import zipfile
        blob = product.sample_zip_bytes()
        self.assertIsNotNone(blob)
        names = zipfile.ZipFile(io.BytesIO(blob)).namelist()
        self.assertIn("estcheck-pack/verify.py", names)
        self.assertIn("estcheck-pack/manifest.json", names)
        self.assertIn("estcheck-pack/evidence.json", names)

    def test_the_sample_zip_carries_no_retained_body(self):
        import io
        import zipfile
        blob = product.sample_zip_bytes()
        archive = zipfile.ZipFile(io.BytesIO(blob))
        for name in archive.namelist():
            if not name.endswith((".json", ".md", ".csv")):
                continue
            text = archive.read(name).decode("utf-8", "ignore")
            self.assertNotIn("<html", text, f"markup in {name}")
            self.assertNotIn("</p>", text, f"markup in {name}")


class ProductApiTestCase(ProductDescriptorTestCase):
    def test_the_pack_endpoint_returns_the_descriptor(self):
        app = App()
        self.addCleanup(app.ledger.close)
        status, body = app.product()
        self.assertEqual(status, 200)
        self.assertTrue(body["available"])
        self.assertEqual(body["id"], product.PRODUCT_ID)

    def test_the_pack_endpoint_is_reachable_without_a_key(self):
        app = App()
        self.addCleanup(app.ledger.close)
        status, body = app.product()
        self.assertEqual(status, 200)
        self.assertNotIn("error", body)

    def test_the_sample_zip_endpoint_returns_a_zip(self):
        app = App()
        self.addCleanup(app.ledger.close)
        status, body = app.product_sample_zip()
        self.assertEqual(status, 200)
        self.assertEqual(body["content_type"], "application/zip")
        self.assertTrue(body["__binary__"].startswith(b"PK"))

    def test_capabilities_advertise_the_product_operations(self):
        app = App()
        self.addCleanup(app.ledger.close)
        status, body = app.capabilities()
        self.assertEqual(status, 200)
        names = {op["name"] for op in body["operations"]}
        self.assertIn("get_product", names)
        self.assertIn("download_product_sample", names)
        operation = [op for op in body["operations"] if op["name"] == "get_product"][0]
        self.assertEqual(operation["path"], "/v1/pack")
        self.assertEqual(operation["auth"], "none")

    def test_the_offer_catalog_points_at_the_pack(self):
        app = App()
        self.addCleanup(app.ledger.close)
        status, body = app.offers()
        self.assertEqual(status, 200)
        entry = [o for o in body["offers"] if o["id"] == product.PRODUCT_ID][0]
        self.assertEqual(entry["deliverable"]["sample"], "offers/samples/estcheck-pack")
        self.assertFalse(entry["evidence_integrity"]["verification_requires_repository_access"])
        self.assertEqual(entry["realised"]["buyers"], 0)


class ProductMcpTestCase(ProductDescriptorTestCase):
    def test_the_product_tool_is_registered_on_the_canonical_path(self):
        from estcheck import mcp_server
        server = mcp_server.build_server()
        tools = server._tool_manager._tools
        self.assertIn("estcheck_product", tools)
        self.assertGreaterEqual(len(tools), 14)

    def test_the_product_tool_executes_and_returns_the_descriptor(self):
        from estcheck import mcp_server
        server = mcp_server.build_server()
        tool = server._tool_manager._tools["estcheck_product"]
        payload = json.loads(tool.fn())
        self.assertTrue(payload["available"])
        self.assertEqual(payload["verification"]["command"], "python3 verify.py")
        self.assertEqual(payload["realised"]["revenue_usd"], 0)

    def test_the_tool_and_the_endpoint_agree(self):
        from estcheck import mcp_server
        server = mcp_server.build_server()
        tool_payload = json.loads(server._tool_manager._tools["estcheck_product"].fn())
        app = App()
        self.addCleanup(app.ledger.close)
        _, api_payload = app.product()
        self.assertEqual(tool_payload["measured_coverage"], api_payload["measured_coverage"])
        self.assertEqual(tool_payload["purchase"], api_payload["purchase"])


if __name__ == "__main__":
    unittest.main()
