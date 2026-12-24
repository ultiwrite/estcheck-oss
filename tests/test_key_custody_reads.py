import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from estcheck import config, deliverable, observation  # noqa: E402
from estcheck.ledger import Ledger  # noqa: E402

POLICY = ("<h2>Pricing</h2><table><tr><th>Plan</th><th>Price</th></tr>"
          "<tr><td>Growth</td><td>$99</td></tr></table>")


class KeylessReadTests(unittest.TestCase):
    """A restored, verify-only corpus must stay verify-only when it is read.

    Reading a ledger used to call `ensure_keypair` first, so a report-only
    command minted a fresh signing identity in a home that deliberately held
    nothing and then had the pack builder publish that identity as the signer of
    a commitment it never made.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.db = base / "ledger.db"
        self.keys = base / "keys"
        seeded = Ledger(self.db, self.keys)
        record = self.ledger_append(seeded)
        seeded.store_content(record["id"], observation.content_record(POLICY, assertions=[]))
        seeded.close()
        shutil.rmtree(self.keys)
        self.ledger = Ledger(self.db, self.keys)
        self.addCleanup(self.ledger.close)

    def ledger_append(self, ledger):
        return ledger.append_observation(
            "readonly.example", "surface:pricing",
            {"surface_type": "pricing", "status": 200}, "web",
            fetch_method="direct", http_status=200, observed_at=config.utcnow())

    def material(self):
        return sorted(path.name for path in self.keys.rglob("*") if path.is_file())

    def test_the_home_really_holds_no_key(self):
        self.assertEqual(self.material(), [])
        self.assertEqual(self.ledger.keys.existing_key_id(), "")

    def test_reading_the_keyring_does_not_create_one(self):
        self.assertEqual(self.ledger.keys.keyring(), {})
        self.assertEqual(self.material(), [])

    def test_a_status_report_does_not_create_one(self):
        summary = self.ledger.assets_summary()
        self.assertEqual(summary["observations_total"], 1)
        self.assertEqual(summary["observations_authenticated"], 0)
        self.assertEqual(self.material(), [])

    def test_the_public_keyring_document_claims_no_active_key(self):
        document = self.ledger.public_keyring_document()
        self.assertIsNone(document["active_key_id"])
        self.assertEqual(document["public_keys"], {})
        self.assertEqual(self.material(), [])

    def test_a_report_is_marked_unsigned_rather_than_silently_signed(self):
        payload = deliverable.build(self.ledger)
        manifest = payload["manifest"]
        self.assertFalse(manifest["signed"])
        self.assertEqual(manifest["signature"], "")
        self.assertEqual(manifest["key_id"], "")
        self.assertIn("signing_unavailable", manifest)
        self.assertEqual(self.material(), [])


class SignedReadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.ledger = Ledger(base / "ledger.db", base / "keys")
        self.addCleanup(self.ledger.close)

    def test_a_signing_home_still_signs_its_report(self):
        self.ledger.append_observation(
            "signed.example", "surface:pricing", {"surface_type": "pricing", "status": 200},
            "web", fetch_method="direct", http_status=200, observed_at=config.utcnow())
        self.assertTrue(self.ledger.keys.existing_key_id())
        payload = deliverable.build(self.ledger)
        self.assertTrue(payload["manifest"]["signed"])
        self.assertTrue(payload["manifest"]["signature"])
        self.assertEqual(payload["manifest"]["key_id"], self.ledger.keys.existing_key_id())

    def test_existing_key_id_matches_key_id_when_a_key_exists(self):
        self.ledger.append_observation(
            "signed.example", "surface:pricing", {"surface_type": "pricing", "status": 200},
            "web", fetch_method="direct", http_status=200, observed_at=config.utcnow())
        self.assertTrue(self.ledger.keys.existing_key_id())
        self.assertEqual(self.ledger.keys.existing_key_id(), self.ledger.keys.key_id())


if __name__ == "__main__":
    unittest.main()
