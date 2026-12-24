"""The change feed is the product surface for transitions, so it must carry the verdict.

A classification that stays inside the evidence pack is not available to an agent
asking over REST or MCP, which is where a commercial decision is actually made.
"""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from estcheck import config  # noqa: E402
from estcheck.api import App  # noqa: E402
from estcheck.ledger import Ledger  # noqa: E402
from estcheck import mcp_server  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        import os
        self._previous_home = os.environ.get("ESTCHECK_HOME")
        self._previous_default = config.DEFAULT_HOME
        os.environ["ESTCHECK_HOME"] = str(base)
        config.DEFAULT_HOME = base
        self.addCleanup(self._restore_home)
        self.ledger = Ledger(base / "ledger.db", base / "keys")
        self.addCleanup(self.ledger.close)

    def _restore_home(self):
        import os
        config.DEFAULT_HOME = self._previous_default
        if self._previous_home is None:
            os.environ.pop("ESTCHECK_HOME", None)
        else:
            os.environ["ESTCHECK_HOME"] = self._previous_home

    def change(self, change_class, delta, *, domain="one.example", consequential=True):
        return self.ledger.record_change(
            domain=domain, change_class=change_class, consequential=consequential,
            uncertain=False, detail={"event": "material_assertion_change",
                                     "surface_type": "terms", "deltas": [delta],
                                     "proposition_deltas": []},
            detected_at="2026-12-13T06:00:00Z", surface_type="terms")


class RestFeedTests(Base):
    def test_the_rest_feed_reports_a_verdict_and_its_consequence(self):
        self.change("capability",
                    {"assertion_type": "capability_declaration", "discriminator": "sdk",
                     "before": {"capability": "sdk"}, "after": None, "material": True,
                     "change_class": "capability", "direction": "withdrawn"})
        status, body = App(self.ledger).changes()
        self.assertEqual(status, 200)
        self.assertEqual(body["count"], 1)
        change = body["changes"][0]
        self.assertEqual(change["verdict"], "settled_change")
        self.assertIn("product_capability", change["consequences"])
        self.assertTrue(change["material_delta"])
        self.assertIn("when the new state took effect", change["verdict_note"])
        self.assertEqual(body["verdict_counts"], {"settled_change": 1})

    def test_a_flickering_value_is_not_reported_as_settled_over_rest(self):
        for count in range(3):
            self.change("pricing",
                        {"assertion_type": "price", "discriminator": None,
                         "before": None if count % 2 == 0 else {"amount": 20},
                         "after": {"amount": 20} if count % 2 == 0 else None,
                         "material": True, "change_class": "pricing",
                         "direction": "added" if count % 2 == 0 else "withdrawn"})
        status, body = App(self.ledger).changes()
        self.assertEqual(status, 200)
        self.assertEqual(body["verdict_counts"].get("oscillating_assertion"), 3)
        self.assertNotIn("settled_change", body["verdict_counts"])


class McpFeedTests(Base):
    def test_the_agent_feed_carries_the_same_verdicts(self):
        self.change("capability",
                    {"assertion_type": "capability_declaration", "discriminator": "sdk",
                     "before": {"capability": "sdk"}, "after": None, "material": True,
                     "change_class": "capability", "direction": "withdrawn"})
        body = mcp_server.changes_payload("one.example")
        self.assertEqual(body["verdict_counts"], {"settled_change": 1})
        self.assertEqual(body["changes"][0]["verdict"], "settled_change")

    def test_rest_and_mcp_do_not_disagree(self):
        self.change("refund",
                    {"assertion_type": "refund_window", "discriminator": None,
                     "before": None, "after": {"days": 30}, "material": True,
                     "change_class": "refund", "direction": "added"})
        _status, rest = App(self.ledger).changes()
        mcp = mcp_server.changes_payload("one.example")
        self.assertEqual(rest["verdict_counts"], mcp["verdict_counts"])
        self.assertEqual([c["verdict"] for c in rest["changes"]],
                         [c["verdict"] for c in mcp["changes"]])


if __name__ == "__main__":
    unittest.main()
