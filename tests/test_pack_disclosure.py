import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "ops"))

import build_evidence_pack as pack  # noqa: E402
from estcheck import config, observation, propositions  # noqa: E402
from estcheck.ledger import Ledger  # noqa: E402

POLICY = ("<h2>Pricing</h2><table><tr><th>Plan</th><th>Price</th><th>Billing</th></tr>"
          "<tr><td>Growth</td><td>$99</td><td>per month, billed annually</td></tr></table>"
          "<h2>Refunds</h2><ul><li>Refunds are available within 30 days of purchase.</li></ul>")


class DisclosureClassTests(unittest.TestCase):
    def test_a_public_permitted_excerpt_may_be_quoted(self):
        self.assertEqual(pack.distribution_class(observation.ACCESS_PUBLIC,
                                                 observation.LICENSE_PERMITTED_EXCERPT),
                         pack.DISTRIBUTION_EXCERPT)

    def test_link_only_permits_a_citation_not_an_excerpt(self):
        self.assertEqual(pack.distribution_class(observation.ACCESS_PUBLIC,
                                                 observation.LICENSE_LINK_ONLY),
                         pack.DISTRIBUTION_DIGEST)

    def test_digest_only_permits_a_citation_not_an_excerpt(self):
        self.assertEqual(pack.distribution_class(observation.ACCESS_PUBLIC,
                                                 observation.LICENSE_DIGEST_ONLY),
                         pack.DISTRIBUTION_DIGEST)

    def test_a_private_access_class_is_withheld_even_when_the_licence_is_public(self):
        self.assertEqual(pack.distribution_class(observation.ACCESS_TENANT_PRIVATE,
                                                 observation.LICENSE_PUBLIC_OBSERVATION),
                         pack.DISTRIBUTION_WITHHELD)

    def test_an_unclassified_observation_is_not_treated_as_public(self):
        self.assertEqual(pack.distribution_class(None, None), pack.DISTRIBUTION_WITHHELD)


class PackQuotingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.ledger = Ledger(base / "ledger.db", base / "keys")
        self.addCleanup(self.ledger.close)

    def add(self, domain, license_class, access_class=observation.ACCESS_PUBLIC):
        record = observation.content_record(POLICY, assertions=[])
        record["access_class"] = access_class
        record["license_class"] = license_class
        row = self.ledger.append_observation(
            domain, "surface:pricing",
            {"surface_type": "pricing", "status": 200,
             "content_digest": record["raw_digest"]}, "web",
            fetch_method="direct", http_status=200, observed_at=config.utcnow())
        self.ledger.store_content(row["id"], record)
        self.ledger.store_propositions(
            row["id"], domain,
            propositions.extract(POLICY, domain=domain, surface_type="pricing",
                                 retrieved_at=config.utcnow()))
        return row

    def rows(self):
        observations = pack.observation_rows(self.ledger)
        allowed = [row["observation_id"] for row in observations
                   if row["distribution"] == pack.DISTRIBUTION_EXCERPT]
        propositions = pack.proposition_rows(self.ledger, 240, allowed)
        return observations, propositions

    def test_the_licence_is_read_from_the_content_object(self):
        self.add("quotable.example", observation.LICENSE_PERMITTED_EXCERPT)
        self.add("cited.example", observation.LICENSE_LINK_ONLY)
        observations, _ = self.rows()
        by_domain = {row["domain"]: row for row in observations}
        self.assertEqual(by_domain["quotable.example"]["distribution"],
                         pack.DISTRIBUTION_EXCERPT)
        self.assertEqual(by_domain["cited.example"]["distribution"], pack.DISTRIBUTION_DIGEST)
        self.assertEqual(by_domain["cited.example"]["license_class"],
                         observation.LICENSE_LINK_ONLY)

    def test_link_only_text_never_reaches_a_proposition(self):
        self.add("cited.example", observation.LICENSE_LINK_ONLY)
        observations, propositions = self.rows()
        spans = [ref.get("span") for prop in propositions
                 for ref in prop.get("evidence_refs") or []]
        self.assertTrue(all(span == "" for span in spans))
        self.assertTrue(all(prop["excerpt_withheld"] for prop in propositions))
        self.assertEqual(pack.measure_disclosure(propositions, observations)["excerpts_withheld"],
                         0)
        self.assertEqual(pack.measure_disclosure(propositions, observations)["digest_only"], 1)

    def test_a_tenant_private_body_is_withheld_entirely(self):
        self.add("private.example", observation.LICENSE_PUBLIC_OBSERVATION,
                 access_class=observation.ACCESS_TENANT_PRIVATE)
        observations, propositions = self.rows()
        self.assertEqual(observations[0]["distribution"], pack.DISTRIBUTION_WITHHELD)
        spans = [ref.get("span") for prop in propositions
                 for ref in prop.get("evidence_refs") or []]
        self.assertTrue(all(span == "" for span in spans))

    def test_a_quotable_observation_keeps_its_fragment(self):
        self.add("quotable.example", observation.LICENSE_PERMITTED_EXCERPT)
        _, propositions = self.rows()
        spans = [ref.get("span") for prop in propositions
                 for ref in prop.get("evidence_refs") or []]
        self.assertTrue(any(span for span in spans))
        self.assertFalse(any(prop["excerpt_withheld"] for prop in propositions))

    def test_the_withheld_count_is_reported_rather_than_silently_dropped(self):
        self.add("quotable.example", observation.LICENSE_PERMITTED_EXCERPT)
        self.add("private.example", observation.LICENSE_PUBLIC_OBSERVATION,
                 access_class=observation.ACCESS_TENANT_PRIVATE)
        observations, propositions = self.rows()
        measured = pack.measure_disclosure(propositions, observations)
        self.assertEqual(measured["excerpts_withheld"], 1)
        self.assertEqual(measured["observations_by_distribution"],
                         {pack.DISTRIBUTION_WITHHELD: 1, pack.DISTRIBUTION_EXCERPT: 1})
        lines = pack.limitations({"first_observed_at": "a", "last_observed_at": "b"},
                                 1.0, measured["excerpts_withheld"])
        self.assertTrue(any("does not permit redistribution" in line for line in lines))

    def test_no_limitation_is_claimed_when_nothing_is_withheld(self):
        lines = pack.limitations({"first_observed_at": "a", "last_observed_at": "b"}, 1.0, 0)
        self.assertFalse(any("does not permit redistribution" in line for line in lines))


if __name__ == "__main__":
    unittest.main()
