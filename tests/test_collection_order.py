import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from estcheck import collection  # noqa: E402
from estcheck.ledger import Ledger  # noqa: E402


class OrderByNeedTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.ledger = Ledger(base / "ledger.db", base / "keys")
        self.addCleanup(self.ledger.close)

    def observe(self, domain, when):
        self.ledger.append_observation(domain, "surface:homepage", {"content_digest": when},
                                       "web", fetch_method="https", http_status=200,
                                       observed_at=when)

    def entities(self, *domains):
        return [{"domain": domain, "category": "test", "surfaces": ["homepage"]}
                for domain in domains]

    def test_never_observed_domains_come_first(self):
        self.observe("seen.example", "2026-12-13T02:00:00Z")
        ordered = collection.order_by_need(
            self.ledger, self.entities("seen.example", "new.example"))
        self.assertEqual([e["domain"] for e in ordered], ["new.example", "seen.example"])

    def test_among_observed_domains_the_stalest_comes_first(self):
        self.observe("fresh.example", "2026-12-13T10:00:00Z")
        self.observe("stale.example", "2026-12-13T02:00:00Z")
        ordered = collection.order_by_need(
            self.ledger, self.entities("fresh.example", "stale.example"))
        self.assertEqual([e["domain"] for e in ordered], ["stale.example", "fresh.example"])

    def test_a_limited_cycle_widens_rather_than_repeating(self):
        for domain in ("a.example", "b.example"):
            self.observe(domain, "2026-12-13T02:00:00Z")
        cohort = self.entities("a.example", "b.example", "c.example", "d.example")
        first = collection.order_by_need(self.ledger, cohort)[:2]
        self.assertEqual(sorted(e["domain"] for e in first), ["c.example", "d.example"])

    def test_alphabetical_order_breaks_ties_so_runs_are_reproducible(self):
        ordered = collection.order_by_need(
            self.ledger, self.entities("zeta.example", "alpha.example"))
        self.assertEqual([e["domain"] for e in ordered], ["alpha.example", "zeta.example"])


if __name__ == "__main__":
    unittest.main()
