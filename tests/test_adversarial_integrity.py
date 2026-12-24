"""Adversarial integrity suite (hostile audit, 2026-12-12).

Every test asserts the property EstCheck's own documents claim
(README "Trust model", CRYPTOGRAPHIC-VERIFICATION.md, THREAT-MODEL.md).
A failing test is a demonstrated failure path, not a style objection.

Synthetic data only: temporary databases, synthetic observation payloads,
mocked source functions. No network, no live ledger, no keys from the host.

Finding map (test name prefix -> audit finding ID)
  A* unsigned evidence accepted and receipted         A01..A05
  B* anchor coverage, rollback, restore, equivocation B01..B06
  C* coherence and absent-versus-changed             C02, C03
  D* continuity reporting from non-evidence          D01..D03
  E* health and operator signals that lie            E01..E04
  F* clean-room verification trust anchor            F01, F02
  G* case-control acceptance and decision time       G01..G04, J01
  H* tenure arithmetic and record shape              H01..H04
  I* identity and domain attribution                 I01..I03
  K* controls that must keep passing                 K01..K10
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent.parent))

from estcheck import anchor, case_control, cleanroom, config, engine, receipt, sources, trust
from estcheck.ledger import (
    Ledger,
    SigningKeys,
    anchor_claims,
    anchor_statement,
    canonical_json,
    observation_hash,
    sha256_hex,
)

REPO = Path(__file__).parent.parent


class AdversarialCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        os.environ["ESTCHECK_HOME"] = str(self.home)
        config.DEFAULT_HOME = self.home
        self.ledger = Ledger(db_path=self.home / "ledger.db")
        self.addCleanup(self.ledger.close)

    def forge_observation(self, ledger, domain, source, payload, evidence_quality="registry",
                          observed_at="2019-01-01T00:00:00Z", http_status=200, fetch_method="direct"):
        last = ledger.last_record()
        prev_hash = last["record_hash"] if last else "0" * 64
        record = {
            "id": os.urandom(16).hex(), "observed_at": observed_at, "domain": domain,
            "source": source, "fetch_method": fetch_method, "http_status": http_status,
            "payload": payload, "evidence_quality": evidence_quality,
            "provenance_class": "live_observed", "negative_evidence": None,
            "schema_version": 2, "prev_hash": prev_hash,
        }
        record_hash = observation_hash(record)
        ledger.conn.execute(
            "INSERT INTO observations (id, observed_at, domain, source, fetch_method, http_status,"
            " payload, evidence_quality, provenance_class, negative_evidence, schema_version,"
            " prev_hash, record_hash, signature, key_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,'','')",
            (record["id"], record["observed_at"], domain, source, fetch_method, http_status,
             canonical_json(payload), evidence_quality, "live_observed", None, 2, prev_hash, record_hash),
        )
        ledger.conn.commit()
        return record_hash


def patched_sources(rdap=None, crtsh=None, site=None, cfpb=None, fdic=None):
    names = {"rdap": "rdap", "crtsh": "crtsh", "site": "fetch_site",
             "cfpb": "cfpb_complaints", "fdic": "fdic_bankfind"}
    defaults = {
        "rdap": lambda d: sources.SourceResult(
            "rdap", payload={"domain": d, "events": {"registration": "2012-01-01T00:00:00Z"},
                             "registrar": "Registrar One, Inc.", "nameservers": ["ns1.example-dns.com"]},
            fetch_method="direct", http_status=200),
        "crtsh": lambda d: sources.SourceResult(
            "crtsh", payload={"domain": d, "cert_count": 1,
                              "first_cert": {"not_before": "2012-01-01", "issuer": "LE", "common_name": d},
                              "issuers": ["LE"]}, fetch_method="direct", http_status=200),
        "site": lambda d, fetcher=None: sources.SourceResult(
            "site", payload={"domain": d, "url": "https://" + d, "status": 200,
                             "content": "<html><body><p>Operated by Alpha Holdings LLC.</p>"
                                        "<p>founded in 2015</p></body></html>"},
            fetch_method="direct", http_status=200),
        "cfpb": lambda c, d: sources.SourceResult(
            "cfpb", payload={"company": c, "complaint_count": 0}, fetch_method="direct", http_status=200),
        "fdic": lambda n: sources.SourceResult(
            "fdic", payload={"query": n, "found": True,
                             "matches": [{"name": n, "cert": "1", "state": "OH", "active": "1"}]},
            fetch_method="direct", http_status=200),
    }
    chosen = {"rdap": rdap, "crtsh": crtsh, "site": site, "cfpb": cfpb, "fdic": fdic}
    patches = [mock.patch.object(sources, names[name], chosen[name] or defaults[name]) for name in defaults]
    for patch in patches:
        patch.start()
    return patches


class UnsignedEvidenceAccepted(AdversarialCase):
    def test_A01_verify_rejects_appended_record_with_no_signature(self):
        for i in range(3):
            self.ledger.append_observation(f"d{i}.com", "rdap", {"i": i}, "registry")
        self.forge_observation(self.ledger, "victim.com", "rdap", {"domain": "victim.com"})
        result = self.ledger.verify_chain()
        self.assertEqual(result["signatures_missing"], 1)
        self.assertFalse(result["ok"], "a record no key ever signed must not verify as ok")

    def test_A02_receipt_refuses_evidence_records_with_no_signature(self):
        self.ledger.append_observation("real.com", "rdap", {"i": 0}, "registry")
        self.forge_observation(self.ledger, "victim.com", "site",
                              {"domain": "victim.com", "url": "https://victim.com",
                               "claims": {"claimed_founding_year": "1990"}}, "web")
        self.forge_observation(self.ledger, "victim.com", "rdap",
                              {"domain": "victim.com", "events": {"registration": "2001-05-05T00:00:00Z"}},
                              "registry")
        with self.assertRaises(ValueError):
            receipt.issue_receipt(self.ledger, "victim.com")

    def test_A03_a_stripped_signature_is_disclosed_and_never_called_authenticated(self):
        for i in range(3):
            self.ledger.append_observation(f"d{i}.com", "rdap", {"i": i}, "registry")
        self.ledger.conn.execute("UPDATE observations SET signature='' WHERE rowid=1")
        self.ledger.conn.commit()
        result = self.ledger.verify_chain()
        self.assertEqual(result["unsigned_records"], 1)
        self.assertFalse(result["fully_authenticated"],
                         "a ledger with an unauthenticated record is not fully authenticated")
        issued = receipt.issue_receipt(self.ledger, "d2.com")
        auth = issued["evidence"]["authentication"]["ledger"]
        self.assertEqual(auth["legacy_unsigned_records"], 1)
        self.assertFalse(auth["fully_authenticated"])
        self.assertIsNotNone(auth["note"])
        with self.assertRaises(receipt.EvidenceNotAuthenticated):
            receipt.issue_receipt(self.ledger, "d0.com")

    def test_A03c_unsigned_intermediate_record_breaks_append_integrity(self):
        for i in range(3):
            self.ledger.append_observation(f"d{i}.com", "rdap", {"i": i}, "registry")
        self.ledger.conn.execute("UPDATE observations SET signature='' WHERE rowid=2")
        self.ledger.conn.commit()
        result = self.ledger.verify_chain()
        self.assertEqual(result["unsigned_after_signing"], 1)
        self.assertFalse(result["ok"],
                         "a record stripped of its signature after signing began must not verify as ok")
        with self.assertRaises(receipt.IntegritySuspended):
            receipt.issue_receipt(self.ledger, "d2.com")

    def test_A03b_historical_unsigned_prefix_is_disclosed_and_not_called_authenticated(self):
        for i in range(4):
            self.ledger.append_observation(f"d{i}.com", "rdap", {"i": i}, "registry")
        self.ledger.conn.execute("UPDATE observations SET signature='', signature_scheme=1"
                                 " WHERE rowid <= 2")
        self.ledger.conn.commit()
        result = self.ledger.verify_chain()
        self.assertEqual(result["legacy_unsigned_records"], 2)
        self.assertEqual(result["unsigned_after_signing"], 0)
        self.assertFalse(result["fully_authenticated"],
                         "a ledger with unsigned historical records is not fully authenticated")
        issued = receipt.issue_receipt(self.ledger, "d3.com")
        auth = issued["evidence"]["authentication"]
        self.assertEqual(auth["ledger"]["legacy_unsigned_records"], 2)
        self.assertFalse(auth["ledger"]["fully_authenticated"])
        self.assertIsNotNone(auth["ledger"]["note"])

    def test_A05_cleanroom_rejects_an_unsigned_tail_record(self):
        for i in range(3):
            self.ledger.append_observation("a.com", "rdap", {"i": i}, "registry")
        export = cleanroom.export_ledger(self.ledger, self.home / "export.json")
        export["observations"][-1]["signature"] = ""
        result = cleanroom.verify_export(
            export, external_pubs={self.ledger.keys.key_id(): self.ledger.keys.public_key_pem()})
        self.assertFalse(result["ok"], "an export whose newest record is unsigned must not verify as ok")

    def test_A04_lost_private_key_does_not_silently_append_unsigned_records(self):
        self.ledger.append_observation("a.com", "rdap", {"i": 0}, "registry")
        (self.ledger.keys_dir / "collector_ed25519.pem").unlink()
        self.ledger.close()
        reopened = Ledger(db_path=self.home / "ledger.db")
        self.addCleanup(reopened.close)
        with self.assertRaises((RuntimeError, ValueError)):
            reopened.append_observation("a.com", "rdap", {"i": 1}, "registry")


class AnchorCoverage(AdversarialCase):
    def test_B01_anchor_signature_covers_chain_position_and_time(self):
        for i in range(6):
            self.ledger.append_observation("a.com", "rdap", {"i": i}, "registry")
        anchor.publish_anchor(self.ledger, repo_path=self.home / "repo")
        row = self.ledger.last_anchor()
        pub = self.ledger.keys.keyring()[row["key_id"]]
        claims = anchor_claims(row)
        self.assertTrue(claims["authenticated"],
                        "the anchor's security fields must come from a signed statement")
        for field in ("chain_head", "head_hash", "anchored_at"):
            self.assertIn(field, claims, f"anchor signature must cover {field}")
            self.assertEqual(str(claims[field]), str(row[field]),
                             f"anchor statement must bind {field}")
        self.assertEqual(claims["ledger_id"], self.ledger.ledger_id(),
                         "the anchor statement must bind the ledger identity")
        self.assertTrue(trust.verify_artifact(
            pub, trust.ARTIFACT_ANCHOR, anchor_statement(row), row["signature"], 2),
            "anchor signature must verify under the anchor signing domain")
        for field, value in (("chain_head", 3), ("anchored_at", "2000-01-01T00:00:00Z"),
                             ("head_hash", "0" * 64)):
            self.ledger.conn.execute(f"UPDATE anchors SET {field}=?", (value,))
            self.ledger.conn.commit()
            result = self.ledger.verify_chain()
            self.assertFalse(result["ok"], f"rewriting anchor {field} must not verify as ok")
            self.ledger.conn.execute(f"UPDATE anchors SET {field}=?", (row[field],))
            self.ledger.conn.commit()

    def test_B02_rewriting_anchor_row_cannot_hide_truncation(self):
        for i in range(6):
            self.ledger.append_observation("a.com", "rdap", {"i": i}, "registry")
        anchor.publish_anchor(self.ledger, repo_path=self.home / "repo")
        self.ledger.conn.execute("DELETE FROM observations WHERE rowid > 3")
        self.ledger.conn.execute("UPDATE anchors SET chain_head=3")
        self.ledger.conn.commit()
        self.assertFalse(self.ledger.verify_chain()["ok"])

    def test_B03_deleting_anchor_rows_cannot_erase_truncation_evidence(self):
        for i in range(4):
            self.ledger.append_observation("a.com", "rdap", {"i": i}, "registry")
        anchor.publish_anchor(self.ledger, repo_path=self.home / "repo")
        self.ledger.conn.execute("DELETE FROM anchors")
        self.ledger.conn.execute("DELETE FROM observations WHERE rowid > 2")
        self.ledger.conn.commit()
        self.assertFalse(self.ledger.verify_chain()["ok"],
                         "anchors written outside the DB must still constrain the ledger")

    def test_B04_restore_of_older_backup_does_not_report_ok(self):
        for i in range(5):
            self.ledger.append_observation("a.com", "rdap", {"i": i}, "registry")
        self.ledger.backup(self.home / "backup-5.db")
        for i in range(5, 10):
            self.ledger.append_observation("a.com", "rdap", {"i": i}, "registry")
        anchor.publish_anchor(self.ledger, repo_path=self.home / "repo")
        result = self.ledger.restore(self.home / "backup-5.db")
        self.assertFalse(result["ok"],
                         "restoring a superseded backup silently drops records, signatures and anchors")

    def test_B06_manifest_binds_each_backup_file_to_the_ledger_state_it_holds(self):
        for i in range(3):
            self.ledger.append_observation("a.com", "rdap", {"i": i}, "registry")
        self.ledger.backup(self.home / "backups" / "ledger-2026-12-01.db")
        for i in range(3, 6):
            self.ledger.append_observation("a.com", "rdap", {"i": i}, "registry")
        self.ledger.backup(self.home / "backups" / "ledger-2026-12-02.db")
        proc = subprocess.run([sys.executable, str(REPO / "ops" / "sync_backup.py")],
                              capture_output=True, text=True,
                              env={**os.environ, "ESTCHECK_HOME": str(self.home)}, cwd=str(REPO))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        manifest = json.loads((self.home / "backups" / "manifest.json").read_text())
        counts = {entry["file"]: (entry.get("ledger") or {}).get("record_count")
                  for entry in manifest["entries"]}
        self.assertEqual(counts["ledger-2026-12-01.db"], 3,
                         "a restore must be able to check the file against the head it captured")
        self.assertEqual(counts["ledger-2026-12-02.db"], 6)

    def test_B05_receipt_pins_the_head_hash_of_the_ledger_it_read(self):
        issued = receipt.issue_receipt(self.ledger, "a.com")
        self.assertIn("head_hash", issued["evidence"],
                      "a receipt that names only a count cannot be compared against a forked ledger")


class ChurnEvidence(AdversarialCase):
    def test_C03_domain_age_is_not_reported_as_a_legal_identity_contradiction(self):
        self.ledger.append_observation("acquired.com", "rdap",
                                       {"domain": "acquired.com",
                                        "events": {"registration": "1997-01-01T00:00:00Z"},
                                        "registrar": "R", "nameservers": []}, "registry")
        self.ledger.append_observation("acquired.com", "site",
                                       {"domain": "acquired.com", "url": "https://acquired.com",
                                        "claims": {"claimed_founding_year": "2024"}}, "web")
        issued = receipt.issue_receipt(self.ledger, "acquired.com")
        legal = next(e for e in issued["elements"] if e["element"] == "legal_identity_corroboration")
        self.assertNotEqual(legal["status"], "CONTRADICTED",
                            "a later founding claim against an older domain does not contradict legal identity; "
                            "domain acquisition and rebranding are not examined")

    def test_C02_partial_payload_is_not_recorded_as_an_identity_change(self):
        self.ledger.append_observation("a.com", "rdap", {
            "domain": "a.com", "events": {"registration": "2012-01-01T00:00:00Z"},
            "registrar": "Registrar One, Inc.", "nameservers": ["ns1.example-dns.com"]}, "registry")
        partial = {"domain": "a.com", "events": {"registration": "2012-01-01T00:00:00Z"},
                   "registrar": "Registrar One, Inc.", "failure_class": "ok"}
        partial_result = sources.SourceResult("rdap", payload=partial, fetch_method="direct", http_status=200)
        engine._detect_churn(self.ledger, "a.com", {"rdap": partial_result}, set())
        events = [e["event_type"] for e in self.ledger.churn_events("a.com")]
        self.assertEqual(events, [],
                         "a field missing from a partial response is absent evidence, not a change")


class ContinuityReporting(AdversarialCase):
    def test_D01_continuity_is_not_observed_from_outage_records(self):
        self.ledger.append_observation("circ.com", "rdap", {"failure_class": "circuit_open", "fetched_at": None},
                                       "registry")
        self.ledger.append_observation("circ.com", "crtsh", {"failure_class": "circuit_open", "fetched_at": None},
                                       "log")
        issued = receipt.issue_receipt(self.ledger, "circ.com")
        continuity = next(e for e in issued["elements"] if e["element"] == "domain_continuity")
        self.assertNotEqual(continuity["status"], "OBSERVED",
                           "two circuit-open markers are not two observations of the domain")

    def test_D02_source_availability_is_not_reported_as_observed_when_nothing_was_queried(self):
        self.ledger.append_observation("skip.com", "fdic", {"failure_class": "skipped_no_issuer_claim",
                                                            "fetched_at": None}, "web")
        view = engine.verify_domain(self.ledger, "skip.com")
        self.assertEqual(view["sources"]["fdic"]["availability"], "unavailable")

    def test_D03_assessment_timestamp_is_not_an_observation_timestamp(self):
        for patch in patched_sources():
            self.addCleanup(patch.stop)
        self.ledger.append_observation("a.com", "rdap", {"i": 0}, "registry",
                                       observed_at="2024-01-01T00:00:00Z")
        engine.observe_domain(self.ledger, "a.com")
        from estcheck.api import App
        app = App()
        self.addCleanup(app.ledger.close)
        app.ledger = self.ledger
        status, body = app.check("a.com", api_key=None, allow_anon=True, client_ip="127.0.0.1")
        self.assertEqual(status, 200)
        times = body["event_times"]
        self.assertEqual(times["T1_observation"]["first"], "2024-01-01T00:00:00Z")
        self.assertGreater(body["assessment_timestamp"], "2024-01-01T00:00:00Z",
                           "a backdated observation must not be reported as the assessment time")
        self.assertEqual(times["T2_assessment_issuance"], body["assessment_timestamp"])


class OperatorSignals(AdversarialCase):
    def test_E01_chain_verify_cli_fails_loudly_on_a_broken_chain(self):
        for i in range(4):
            self.ledger.append_observation("a.com", "rdap", {"i": i}, "registry")
        self.ledger.conn.execute("UPDATE observations SET payload='{\"i\":99}' WHERE rowid=2")
        self.ledger.conn.commit()
        env = {**os.environ, "ESTCHECK_HOME": str(self.home)}
        proc = subprocess.run([sys.executable, str(REPO / "ledger.py"), "verify"],
                              capture_output=True, text=True, env=env, cwd=str(self.home))
        self.assertFalse(json.loads(proc.stdout)["ok"])
        self.assertNotEqual(proc.returncode, 0, "run_daily.sh relies on this exit code to raise an alarm")

    def test_E02_health_endpoint_reflects_chain_failure(self):
        for i in range(3):
            self.ledger.append_observation("a.com", "rdap", {"i": i}, "registry")
        self.ledger.conn.execute("UPDATE observations SET payload='{\"i\":99}' WHERE rowid=2")
        self.ledger.conn.commit()
        from estcheck.api import App, make_handler
        from http.server import ThreadingHTTPServer
        import threading
        app = App()
        app.ledger = self.ledger
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        try:
            body = json.loads(urllib.request.urlopen(
                f"http://127.0.0.1:{server.server_address[1]}/health", timeout=10).read())
        except urllib.error.HTTPError as exc:
            body = json.loads(exc.read())
        self.assertFalse(body["ok"], "health must not report healthy while the chain fails verification")

    def test_E05_cached_integrity_is_not_reused_after_the_chain_moves(self):
        self.ledger.append_observation("a.com", "rdap", {"i": 0}, "registry")
        first = self.ledger.integrity_state()
        self.assertTrue(first["ok"])
        self.ledger.append_observation("a.com", "rdap", {"i": 1}, "registry")
        second = self.ledger.integrity_state()
        self.assertNotEqual(second["head_hash"], first["head_hash"],
                            "a cached verification describes the head it checked, not the current one")
        self.assertEqual(second["checked"], 2)

    def test_E06_a_restored_ledger_does_not_inherit_signing_capability(self):
        self.ledger.append_observation("a.com", "rdap", {"i": 0}, "registry")
        source = self.ledger.integrity_state()
        self.assertTrue(source["signing_capable"])
        dest = self.home / "backup.db"
        self.ledger.backup(dest)
        isolated = Path(self.enterContext(tempfile.TemporaryDirectory()))
        restored_home = isolated / "home"
        (restored_home / "keys").mkdir(parents=True)
        shutil.copy(dest, restored_home / "ledger.db")
        for public in (self.home / "keys").glob("*.pub.pem"):
            shutil.copy(public, restored_home / "keys" / public.name)
        with mock.patch.object(config, "DEFAULT_HOME", restored_home):
            restored = Ledger(db_path=restored_home / "ledger.db")
            self.addCleanup(restored.close)
            state = restored.integrity_state()
            self.assertEqual(restored.keys.custody_state(), "verify_only")
        self.assertTrue(state["ok"])
        self.assertEqual(state["checked"], 1)
        self.assertFalse(state["signing_capable"],
                         "a verify-only snapshot must not report that it can extend history")

    def test_E03_anchor_status_reports_whether_it_still_covers_the_head(self):
        for i in range(3):
            self.ledger.append_observation("a.com", "rdap", {"i": i}, "registry")
        anchor.publish_anchor(self.ledger, repo_path=self.home / "repo")
        self.assertTrue(anchor.anchor_lapse_alarm(self.ledger).get("head_matches"))
        for i in range(3, 40):
            self.ledger.append_observation("a.com", "rdap", {"i": i}, "registry")
        status = anchor.anchor_lapse_alarm(self.ledger)
        self.assertFalse(status.get("head_matches"),
                         "an operator must be able to see that the last anchor no longer covers the head")
        self.assertEqual(status.get("unanchored_records"), 37)

    def test_E04_anchor_alarm_cannot_be_silenced_by_rewriting_anchored_at(self):
        for i in range(3):
            self.ledger.append_observation("a.com", "rdap", {"i": i}, "registry")
        anchor.publish_anchor(self.ledger, repo_path=self.home / "repo")
        self.ledger.conn.execute("UPDATE anchors SET anchored_at='2099-01-01T00:00:00Z'")
        self.ledger.conn.commit()
        self.assertTrue(anchor.anchor_lapse_alarm(self.ledger)["alarm"])


class CleanRoomTrust(AdversarialCase):
    def forge_export(self, key_dir, observed_at, payload_marker):
        keys = SigningKeys(key_dir)
        export = json.loads(json.dumps(cleanroom.export_ledger(self.ledger, self.home / "source.json")))
        prev = "0" * 64
        records = []
        for row in export["observations"]:
            payload = json.loads(row["payload"])
            payload["marker"] = payload_marker
            record = {
                "id": row["id"], "observed_at": observed_at, "domain": row["domain"],
                "source": row["source"], "fetch_method": row["fetch_method"],
                "http_status": row["http_status"], "payload": payload,
                "evidence_quality": row["evidence_quality"], "provenance_class": row["provenance_class"],
                "negative_evidence": None, "schema_version": row["schema_version"], "prev_hash": prev,
            }
            record_hash = observation_hash(record)
            forged = dict(row)
            forged.update(observed_at=observed_at, prev_hash=prev, record_hash=record_hash,
                          signature=keys.sign(record_hash), key_id=keys.key_id(),
                          payload=canonical_json(payload), negative_evidence=None)
            records.append(forged)
            prev = record_hash
        export["observations"] = records
        export["anchors"] = []
        export["public_keys"] = {keys.key_id(): keys.public_key_pem()}
        return export, keys

    def test_F01_cleanroom_ignores_keys_embedded_in_the_artifact_being_verified(self):
        for i in range(3):
            self.ledger.append_observation("a.com", "rdap", {"i": i}, "registry")
        export, _ = self.forge_export(self.home / "attacker-keys", "1999-01-01T00:00:00Z", "forged")
        result = cleanroom.verify_export(export, external_pubs={self.ledger.keys.key_id():
                                                                self.ledger.keys.public_key_pem()})
        self.assertFalse(result["ok"], "supplying the published key must not admit attacker-signed records")

    def test_F02_cleanroom_requires_an_external_trust_anchor(self):
        for i in range(3):
            self.ledger.append_observation("a.com", "rdap", {"i": i}, "registry")
        result = cleanroom.verify_export(cleanroom.export_ledger(self.ledger, self.home / "e.json"))
        self.assertFalse(result["ok"], "an export that vouches for its own keys proves nothing")
        self.assertTrue(result.get("trust_anchor_supplied") is False)


class CaseControlAcceptance(AdversarialCase):
    def abstention_receipt(self):
        self.ledger.append_observation("abstain.com", "rdap", {"events": {}}, "registry")
        issued = receipt.issue_receipt(self.ledger, "abstain.com")
        self.assertEqual(issued["verdict"], config.VERDICT_INSUFFICIENT)
        case_control.record_event(self.ledger, "CASE-1", "attach", actor="buyer",
                                  receipt_id=issued["receipt_id"])
        return issued

    def test_G01_an_abstention_cannot_be_recorded_as_accepted(self):
        issued = self.abstention_receipt()
        with self.assertRaises(ValueError):
            case_control.record_event(self.ledger, "CASE-1", "disposition", actor="buyer",
                                      receipt_id=issued["receipt_id"], disposition="accepted")
        self.assertFalse(case_control.case_state(self.ledger, "CASE-1")["check_accepted"])

    def test_G02_receipt_gaps_are_read_from_the_field_the_receipt_actually_carries(self):
        issued = self.abstention_receipt()
        state = case_control.case_state(self.ledger, "CASE-1")
        self.assertTrue(state["source_gaps"] or state["not_established"],
                        "a receipt with every element unverified must expose that as a gap")

    def test_G03_a_decision_cannot_predate_the_receipt_it_relies_on(self):
        issued = self.abstention_receipt()
        with self.assertRaises(ValueError):
            case_control.record_event(self.ledger, "CASE-1", "disposition", actor="buyer",
                                      receipt_id=issued["receipt_id"], disposition="reviewed",
                                      decided_at="2001-01-01T00:00:00Z")

    def test_G04_case_receipts_are_distinguishable_from_domain_receipts(self):
        issued = self.abstention_receipt()
        self.assertIn("receipt_type", issued,
                      "two incompatible bodies share schema_version 1; a verifier cannot tell them apart")


class TenureArithmetic(AdversarialCase):
    def test_H01_tenure_is_computed_from_timestamps_not_from_the_row_cap(self):
        for i in range(5):
            self.ledger.append_observation("old.com", "rdap", {"i": i}, "registry",
                                           observed_at="1995-01-01T00:00:00Z")
        for i in range(1000):
            self.ledger.append_observation("old.com", "rdap", {"i": i}, "registry",
                                           observed_at="2024-01-01T00:00:00Z")
        issued = receipt.issue_receipt(self.ledger, "old.com")
        self.assertEqual(issued["evidence"]["first_observed"], "1995-01-01T00:00:00Z")
        self.assertEqual(issued["evidence"]["observation_count"], self.ledger.chain_head())

    def test_H02_out_of_order_observation_times_are_rejected_or_ordered(self):
        self.ledger.append_observation("x.com", "rdap", {"i": 1}, "registry",
                                       observed_at="2024-01-01T00:00:00Z")
        self.ledger.append_observation("x.com", "rdap", {"i": 2}, "registry",
                                       observed_at="2020-01-01T00:00:00Z")
        view = engine.verify_domain(self.ledger, "x.com")
        self.assertLess(view["first_observed"], view["latest_observed"])

    def test_H03_observation_times_are_validated_on_write(self):
        with self.assertRaises(ValueError):
            self.ledger.append_observation("x.com", "rdap", {"i": 1}, "registry",
                                           observed_at="not-a-timestamp")

    def test_H04_columns_outside_the_hash_are_not_returned_to_consumers(self):
        self.ledger.append_observation("a.com", "rdap", {"i": 0}, "registry")
        self.ledger.conn.execute("ALTER TABLE observations ADD COLUMN operator_note TEXT")
        self.ledger.conn.execute("UPDATE observations SET operator_note='verified genuine business'")
        self.ledger.conn.commit()
        self.assertTrue(self.ledger.verify_chain()["ok"])
        self.assertNotIn("operator_note", self.ledger.observations(domain="a.com")[0])


class DomainAttribution(AdversarialCase):
    def test_I01_a_receipt_cannot_be_issued_for_a_non_idna_confusable_domain(self):
        confusable = "\u0430pple.com"
        with self.assertRaises(ValueError):
            receipt.issue_receipt(self.ledger, confusable)

    def test_I02_one_rendered_name_maps_to_one_stored_domain(self):
        self.ledger.append_observation("caf\u00e9.com", "rdap", {"i": 1}, "registry")
        self.ledger.append_observation("cafe\u0301.com", "rdap", {"i": 2}, "registry")
        distinct = [r["domain"] for r in self.ledger.conn.execute(
            "SELECT DISTINCT domain FROM observations")]
        self.assertEqual(len(distinct), 1)

    def test_I03_rotation_keeps_the_published_key_sufficient_for_verification(self):
        self.ledger.append_observation("a.com", "rdap", {"i": 0}, "registry")
        rotation = self.ledger.keys.rotate()
        self.ledger.append_observation("a.com", "rdap", {"i": 1}, "registry")
        published = (self.ledger.keys_dir / "collector_ed25519.pub.pem").read_text()
        result = self.ledger.verify_chain(public_key_pem=published)
        self.assertEqual(result["signatures_bad"], 0,
                         "records under a retired key are a key-coverage problem, not tampering")
        self.assertEqual(result["signatures_unknown_key"], 1)
        self.assertIn("retired_key_id", rotation)


class ControlMechanismsWork(AdversarialCase):
    def test_K01_middle_record_tampering_is_detected(self):
        for i in range(4):
            self.ledger.append_observation("a.com", "rdap", {"i": i}, "registry")
        self.ledger.conn.execute("UPDATE observations SET payload='{\"i\":99}' WHERE rowid=2")
        self.ledger.conn.commit()
        self.assertFalse(self.ledger.verify_chain()["ok"])

    def test_K02_middle_record_deletion_is_detected(self):
        for i in range(4):
            self.ledger.append_observation("a.com", "rdap", {"i": i}, "registry")
        self.ledger.conn.execute("DELETE FROM observations WHERE rowid=2")
        self.ledger.conn.commit()
        result = self.ledger.verify_chain()
        self.assertFalse(result["ok"])
        self.assertIn("linkage", result["reason"])

    def test_K03_foreign_key_signature_does_not_verify(self):
        self.ledger.append_observation("a.com", "rdap", {"i": 0}, "registry")
        other_dir = self.home / "other-keys"
        other = SigningKeys(other_dir)
        self.ledger.conn.execute("UPDATE observations SET signature=?, key_id=?",
                                 (other.sign(self.ledger.last_record()["record_hash"]), other.key_id()))
        self.ledger.conn.commit()
        result = self.ledger.verify_chain()
        self.assertFalse(result["ok"])
        self.assertEqual(result["signatures_unknown_key"], 1)

    def test_K04_honest_receipt_verifies_and_carries_its_limits(self):
        self.ledger.append_observation("a.com", "rdap", {"events": {"registration": "2015-01-01"}}, "registry")
        issued = receipt.issue_receipt(self.ledger, "a.com")
        self.assertTrue(receipt.verify_receipt(
            issued, public_key_pem=self.ledger.keys.public_key_pem())["ok"])
        self.assertEqual(issued["disclaimer"], config.RECEIPT_DISCLAIMER)
        statuses = {e["element"]: e["status"] for e in issued["elements"]}
        self.assertEqual(statuses["sanctions_screening"], receipt.NOT_VERIFIED)
        self.assertEqual(statuses["fulfillment_capability_status"], receipt.NOT_VERIFIED)
        self.assertEqual(receipt.INDEPENDENT_TIMESTAMP, "NOT ESTABLISHED")

    def test_K05_strict_loader_rejects_duplicate_json_keys(self):
        from estcheck.ledger import strict_loads
        with self.assertRaises(ValueError):
            strict_loads('{"a":1,"a":2}')

    def test_K06_case_review_refuses_unsigned_evidence_records(self):
        from estcheck import operator_review
        from estcheck.ledger import utcnow
        record_hash = self.forge_observation(self.ledger, "v.com", "rdap", {"events": {}})
        assessment = self.ledger.store_assessment("v.com", "COHERENT", {"sources": {}}, [record_hash])
        with self.assertRaises(ValueError):
            operator_review.assess(self.ledger, "v.com", "CASE-9", "Op Holdings LLC",
                                   assessment["assessment_id"], utcnow())

    def test_K07_cleanroom_flags_a_published_anchor_ahead_of_the_export(self):
        for i in range(3):
            self.ledger.append_observation("a.com", "rdap", {"i": i}, "registry")
        export = cleanroom.export_ledger(self.ledger, self.home / "export.json")
        result = cleanroom.verify_export(
            export, external_pubs={self.ledger.keys.key_id(): self.ledger.keys.public_key_pem()},
            published_anchors=[{"chain_head_records": 9}])
        self.assertFalse(result["ok"])
        self.assertTrue(result["anchor_rollback_detected"])

    def test_K08_receipt_refuses_to_issue_without_signing(self):
        self.ledger.append_observation("a.com", "rdap", {"i": 0}, "registry")
        (self.ledger.keys_dir / "collector_ed25519.pem").unlink()
        self.ledger.keys._priv = None
        with self.assertRaises(receipt.ReceiptSigningUnavailable):
            receipt.issue_receipt(self.ledger, "a.com")

    def test_K10_consecutive_successful_differing_pair_is_required_for_churn(self):
        base = {"domain": "a.com", "events": {"registration": "2012-01-01T00:00:00Z"},
                "registrar": "Registrar One, Inc.", "nameservers": ["ns1.example-dns.com"]}
        changed = dict(base, registrar="Registrar Two, LLC")
        self.ledger.append_observation("a.com", "rdap", base, "registry")
        result = sources.SourceResult("rdap", payload=changed, fetch_method="direct", http_status=200)
        engine._detect_churn(self.ledger, "a.com", {"rdap": result}, set())
        self.assertIn("registrar_change", [e["event_type"] for e in self.ledger.churn_events("a.com")])
        self.ledger.append_observation("a.com", "rdap", changed, "registry")
        self.ledger.append_observation("a.com", "rdap", {"error": "rdap unavailable: timeout",
                                                        "failure_class": "unavailable"}, "registry")
        third = sources.SourceResult("rdap", payload=dict(changed, registrar="Registrar Three, Ltd"),
                                     fetch_method="direct", http_status=200)
        engine._detect_churn(self.ledger, "a.com", {"rdap": third}, set())
        self.assertEqual([e["event_type"] for e in self.ledger.churn_events("a.com")],
                         ["registrar_change"],
                         "an outage interrupts the success sequence and must re-baseline the source")

    def test_K09_source_outage_is_recorded_as_unavailable_not_adverse(self):
        self.ledger.append_observation("a.com", "crtsh",
                                       {"error": "crtsh unavailable: timeout", "failure_class": "unavailable"},
                                       "log", fetch_method="direct", http_status=None)
        view = engine.verify_domain(self.ledger, "a.com")
        self.assertEqual(view["sources"]["crtsh"]["availability"], "unavailable")
        self.assertEqual(view["verdict"], config.VERDICT_INSUFFICIENT)
        self.assertEqual(view["material_flags"], [])


class ReceiptSemantics(AdversarialCase):
    def test_J01_verify_receipt_rejects_a_signed_body_that_breaks_the_receipt_contract(self):
        payload = {
            "schema_version": config.RECEIPT_SCHEMA_VERSION,
            "receipt_id": "0" * 32,
            "issued_at": "2026-12-12T00:00:00Z",
            "counterparty": {"domain": "a.com"},
            "verdict": "COHERENT",
            "verdict_semantics": "safe to pay",
            "elements": [],
            "unverified": [],
            "evidence": {"methodology_version": "x", "evidence_hash": "0" * 64, "sources": {}},
            "disclaimer": "Guaranteed safe.",
        }
        payload["receipt_hash"] = sha256_hex(canonical_json(
            {k: v for k, v in payload.items() if k not in ("receipt_hash", "signature", "key_id")}))
        payload["signature"] = self.ledger.keys.sign(payload["receipt_hash"])
        payload["key_id"] = self.ledger.keys.key_id()
        result = receipt.verify_receipt(payload, public_key_pem=self.ledger.keys.public_key_pem())
        self.assertFalse(result["ok"],
                         "a verifier that only checks bytes cannot detect an empty element list or a "
                         "guarantee in place of the standing disclaimer")


if __name__ == "__main__":
    unittest.main()
