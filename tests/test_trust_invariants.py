"""Metamorphic invariants of the trust layer.

Each test states a property that must hold for every artifact the system
produces, then exercises it with two related inputs rather than one fixed
example. Nothing here contacts a network or reads a real ledger.
"""

import json
import os
import pathlib
import tempfile
import unittest
from unittest import mock

from estcheck import anchor, cleanroom, config, engine, receipt, sources, trust, verdicts
from estcheck.ledger import Ledger, canonical_json, observation_hash, sha256_hex

FIELDS_WITHOUT_SIGNATURE = ("record_hash", "signature", "key_id", "signature_scheme")


def _result(name, payload, status=200):
    return sources.SourceResult(name, payload=payload, fetch_method="direct", http_status=status)


def _sources():
    return [
        mock.patch.object(sources, "rdap", lambda d: _result(
            "rdap", {"domain": d, "events": {"registration": "2012-01-01T00:00:00Z"},
                     "registrar": "Registrar One, Inc.", "nameservers": ["ns1.example-dns.com"]})),
        mock.patch.object(sources, "crtsh", lambda d: _result(
            "crtsh", {"domain": d, "cert_count": 1,
                      "first_cert": {"not_before": "2012-01-01", "issuer": "LE", "common_name": d},
                      "issuers": ["LE"]})),
        mock.patch.object(sources, "fetch_site", lambda d, fetcher=None: _result(
            "site", {"domain": d, "url": "https://" + d, "status": 200,
                     "content": "<p>Operated by Alpha Holdings LLC.</p><p>founded in 2015</p>"})),
        mock.patch.object(sources, "cfpb_complaints", lambda c, d: _result(
            "cfpb", {"company": c, "count": 0})),
        mock.patch.object(sources, "fdic_bankfind", lambda n: _result(
            "fdic", {"query": n, "found": True, "matches": [{"name": n, "cert": "1",
                                                             "state": "OH", "active": "1"}]})),
    ]


def published_keys(ledger):
    from cryptography.hazmat.primitives import serialization
    out = {}
    for key_id, pub in ledger.keys.keyring().items():
        out[key_id] = pub.public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    return out


class InvariantCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = pathlib.Path(self.tmp.name)
        os.environ["ESTCHECK_HOME"] = str(self.home)
        config.DEFAULT_HOME = self.home
        self.ledger = Ledger(db_path=self.home / "ledger.db")
        self.addCleanup(self.ledger.close)

    def observe(self, domain="alpha.com"):
        for patch in _sources():
            patch.start()
            self.addCleanup(patch.stop)
        return engine.observe_domain(self.ledger, domain)


class RecordAuthentication(InvariantCase):
    def test_altering_any_hashed_field_invalidates_the_record(self):
        self.ledger.append_observation("alpha.com", "rdap", {"i": 0}, "registry")
        original = self.ledger.last_record()
        mutations = {
            "observed_at": "2020-01-01T00:00:00Z",
            "domain": "beta.com",
            "source": "crtsh",
            "evidence_quality": "web",
            "provenance_class": config.PROVENANCE_ARCHIVED,
        }
        for field, value in mutations.items():
            with self.subTest(field=field):
                self.ledger.conn.execute(
                    f"UPDATE observations SET {field}=? WHERE rowid=1", (value,))
                self.ledger.conn.commit()
                result = self.ledger.verify_chain()
                self.assertFalse(result["ok"], f"rewriting {field} must not verify as ok")
                self.ledger.conn.execute(
                    f"UPDATE observations SET {field}=? WHERE rowid=1", (original[field],))
                self.ledger.conn.commit()

    def test_adding_a_column_cannot_strengthen_a_verified_record(self):
        self.ledger.append_observation("alpha.com", "rdap", {"i": 0}, "registry")
        self.assertTrue(self.ledger.verify_chain()["ok"])
        self.ledger.conn.execute("ALTER TABLE observations ADD COLUMN assertion TEXT")
        self.ledger.conn.execute("UPDATE observations SET assertion='identity verified'")
        self.ledger.conn.commit()
        result = self.ledger.verify_chain()
        self.assertTrue(result["ok"])
        row = self.ledger.observations(domain="alpha.com")[0]
        self.assertNotIn("assertion", row,
                         "an unsigned column must never reach a consumer as evidence")
        voucher = receipt.issue_receipt(self.ledger, "alpha.com")
        self.assertNotIn("identity verified", canonical_json(voucher))

    def test_removing_a_signature_never_improves_verification(self):
        self.observe()
        before = self.ledger.verify_chain()
        self.assertTrue(before["ok"])
        self.assertTrue(before["fully_authenticated"])
        self.ledger.conn.execute("UPDATE observations SET signature='' WHERE rowid=2")
        self.ledger.conn.commit()
        after = self.ledger.verify_chain()
        self.assertFalse(after["fully_authenticated"])
        self.assertLess(after["signatures_ok"], before["signatures_ok"])


class EvidenceEligibility(InvariantCase):
    def test_a_receipt_cannot_claim_more_authentication_than_its_evidence(self):
        self.ledger.append_observation("alpha.com", "rdap", {"i": 0}, "registry")
        issued = receipt.issue_receipt(self.ledger, "alpha.com")
        self.assertTrue(issued["evidence"]["authentication"]["all_cited_records_signed"])
        self.ledger.conn.execute("UPDATE observations SET signature='' WHERE rowid=1")
        self.ledger.conn.commit()
        with self.assertRaises(receipt.EvidenceNotAuthenticated):
            receipt.issue_receipt(self.ledger, "alpha.com")

    def test_an_outage_cannot_become_a_successful_observation(self):
        self.ledger.append_observation(
            "alpha.com", "rdap",
            {"failure_class": "circuit_open", "fetched_at": None}, "registry")
        view = engine.verify_domain(self.ledger, "alpha.com")
        outcome = view["sources"]["rdap"]["observation_outcome"]
        self.assertIn(outcome, engine.OBSERVATION_STATES)
        self.assertNotIn(outcome, ("substantive", "not_found_scoped"))
        self.assertEqual(view["substantive_observation_count"], 0)

    def test_duplicating_an_export_record_does_not_create_corroboration(self):
        self.observe()
        export = cleanroom.export_ledger(self.ledger, self.home / "export.json")
        pubs = published_keys(self.ledger)
        self.assertTrue(cleanroom.verify_export(export, external_pubs=pubs)["ok"])
        duplicated = json.loads(canonical_json(export))
        duplicated["observations"].append(dict(duplicated["observations"][0]))
        result = cleanroom.verify_export(duplicated, external_pubs=pubs)
        self.assertFalse(result["ok"], "a duplicated record must not verify as a longer history")


class StandaloneVerifier(InvariantCase):
    """verify_export.py imports nothing from EstCheck: it must agree with it."""

    def _setup(self, publish=True):
        self.observe()
        if publish:
            anchor.publish_anchor(self.ledger, repo_path=self.home / "repo")
        export = cleanroom.export_ledger(self.ledger, self.home / "export.json")
        key_path = self.home / "trusted.pem"
        key_path.write_text(self.ledger.keys.public_key_pem(), encoding="utf-8")
        return export, key_path

    def _run(self, export_path, key_path, *extra):
        import subprocess
        import sys
        proc = subprocess.run(
            [sys.executable, str(pathlib.Path(__file__).resolve().parents[1] / "verify_export.py"),
             str(export_path), "--public-key", str(key_path), *extra],
            capture_output=True, text=True)
        return proc.returncode, json.loads(proc.stdout)

    def test_standalone_verifier_agrees_on_a_valid_export(self):
        export, key_path = self._setup()
        code, result = self._run(self.home / "export.json", key_path)
        self.assertEqual(code, 0, result)
        self.assertTrue(result["ok"])
        self.assertTrue(result["fully_authenticated"])
        self.assertEqual(result["record_count"], export["record_count"])

    def test_standalone_verifier_rejects_tampering_and_truncation(self):
        export, key_path = self._setup()
        tampered = json.loads(canonical_json(export))
        tampered["observations"][0]["payload"] = json.dumps({"tampered": True})
        path = self.home / "tampered.json"
        path.write_text(json.dumps(tampered), encoding="utf-8")
        code, result = self._run(path, key_path)
        self.assertEqual(code, 1)
        self.assertFalse(result["ok"])

        truncated = json.loads(canonical_json(export))
        truncated["observations"] = truncated["observations"][:-1]
        path = self.home / "truncated.json"
        path.write_text(json.dumps(truncated), encoding="utf-8")
        code, result = self._run(path, key_path)
        self.assertEqual(code, 1, "an anchored head missing from the export must fail")

    def test_a_truncated_tail_without_an_anchor_is_undetectable_and_says_so(self):
        export, key_path = self._setup(publish=False)
        self.assertEqual(export["anchors"], [])
        truncated = json.loads(canonical_json(export))
        truncated["observations"] = truncated["observations"][:-1]
        path = self.home / "unanchored-truncated.json"
        path.write_text(json.dumps(truncated), encoding="utf-8")
        code, result = self._run(path, key_path)
        self.assertEqual(code, 0,
                         "without an anchor or a published head, a truncated tail verifies; "
                         "this is a documented limitation, not a property to rely on")
        self.assertTrue(any("omitted" in item for item in result["not_established"]))

    def test_standalone_verifier_rejects_a_foreign_key(self):
        export, _ = self._setup()
        other = Ledger(db_path=self.home / "other.db", keys_dir=self.home / "otherkeys")
        self.addCleanup(other.close)
        foreign = self.home / "foreign.pem"
        foreign.write_text(other.keys.public_key_pem(), encoding="utf-8")
        code, result = self._run(self.home / "export.json", foreign)
        self.assertEqual(code, 1)
        self.assertFalse(result["ok"])
        self.assertFalse(result["fully_authenticated"])

    def test_standalone_verifier_detects_a_rollback_against_published_heads(self):
        export, key_path = self._setup()
        heads = self.home / "heads"
        heads.mkdir()
        (heads / "2026-12-12.json").write_text(
            json.dumps({"chain_head": export["record_count"] + 5}), encoding="utf-8")
        code, result = self._run(self.home / "export.json", key_path, "--published-heads", str(heads))
        self.assertEqual(code, 1)
        self.assertTrue(result["published_rollback_detected"])


class ReceiptDependencies(InvariantCase):
    def test_a_receipt_replayed_against_a_cloned_key_ledger_fails(self):
        self.ledger.append_observation("alpha.com", "rdap", {"i": 0}, "registry")
        issued = receipt.issue_receipt(self.ledger, "alpha.com")
        self.assertTrue(receipt.verify_receipt(issued, ledger=self.ledger)["ok"])
        clone = Ledger(db_path=self.home / "clone.db", keys_dir=self.ledger.keys_dir)
        self.addCleanup(clone.close)
        clone.append_observation("alpha.com", "rdap", {"i": 7}, "registry")
        result = receipt.verify_receipt(issued, ledger=clone)
        self.assertFalse(result["ok"],
                         "a receipt must not verify against a different ledger with the same key")
        self.assertTrue(result["signature_only_ok"],
                        "the signature is still valid; only the dependency binding fails")
        self.assertFalse(result["properties"]["evidence_dependencies_valid"])

    def test_stripping_a_cited_signature_invalidates_a_stored_receipt(self):
        self.ledger.append_observation("alpha.com", "rdap", {"i": 0}, "registry")
        issued = receipt.issue_receipt(self.ledger, "alpha.com")
        self.ledger.conn.execute("UPDATE observations SET signature='' WHERE rowid=1")
        self.ledger.conn.commit()
        result = receipt.verify_receipt(issued, ledger=self.ledger)
        self.assertFalse(result["ok"],
                         "a receipt must not verify once the evidence it cites is unauthenticated")
        self.assertIn("legacy_unsigned", result["reason"])

    def test_case_control_refuses_a_receipt_whose_evidence_was_stripped(self):
        from estcheck import case_control as cc
        self.observe()
        issued = receipt.issue_receipt(self.ledger, "alpha.com")
        self.ledger.conn.execute("UPDATE observations SET signature='' WHERE rowid=1")
        self.ledger.conn.commit()
        result = receipt.verify_receipt(issued, ledger=self.ledger)
        self.assertFalse(result["ok"])
        with self.assertRaises(ValueError):
            cc.record_event(self.ledger, "UW-1", "attach", actor="a",
                            receipt_id=issued["receipt_id"])


class TrustAnchorPrecedence(InvariantCase):
    def test_an_artifact_cannot_substitute_its_own_trust_anchor(self):
        self.observe()
        export = cleanroom.export_ledger(self.ledger, self.home / "export.json")
        forged = json.loads(canonical_json(export))
        other_home = self.home / "attacker"
        other = Ledger(db_path=other_home / "ledger.db", keys_dir=other_home / "keys")
        self.addCleanup(other.close)
        other.append_observation("alpha.com", "rdap", {"i": 0}, "registry")
        forged_export = cleanroom.export_ledger(other, other_home / "forged.json")
        forged["observations"] = forged_export["observations"]
        forged["public_keys"] = forged_export["public_keys"]
        forged["head_hash"] = forged_export["head_hash"]
        forged["record_count"] = forged_export["record_count"]
        result = cleanroom.verify_export(forged, external_pubs=published_keys(self.ledger))
        self.assertFalse(result["ok"], "a supplied trust anchor must not be replaced by the artifact")
        self.assertEqual(result["verification_mode"], trust.MODE_EXTERNAL)
        self.assertTrue(result["properties"]["embedded_keys_ignored"])

    def test_missing_external_trust_never_reports_success(self):
        self.observe()
        export = cleanroom.export_ledger(self.ledger, self.home / "export.json")
        result = cleanroom.verify_export(export)
        self.assertFalse(result["ok"])
        self.assertEqual(result["verification_mode"], trust.MODE_UNKNOWN_ISSUER)
        self.assertEqual(result["status"], trust.STATUS_MISSING_TRUST)

    def test_an_anchor_cannot_be_published_from_a_broken_ledger(self):
        self.ledger.append_observation("alpha.com", "rdap", {"i": 0}, "registry")
        self.ledger.conn.execute("UPDATE observations SET payload='{\"i\":9}' WHERE rowid=1")
        self.ledger.conn.commit()
        with self.assertRaises(RuntimeError):
            self.ledger.add_anchor(1, self.ledger.last_record()["record_hash"], [])


class HistoricalState(InvariantCase):
    def test_an_older_backup_cannot_report_ordinary_success(self):
        self.ledger.append_observation("alpha.com", "rdap", {"i": 0}, "registry")
        older = self.home / "older.db"
        self.ledger.backup(older)
        self.ledger.append_observation("alpha.com", "rdap", {"i": 1}, "registry")
        self.ledger.append_observation("alpha.com", "rdap", {"i": 2}, "registry")
        refused = self.ledger.restore(older)
        self.assertFalse(refused["ok"],
                         "restoring a superseded state must not be ordinary success")
        self.assertTrue(refused["rollback"])
        self.assertFalse(refused["restored"])
        self.assertEqual(self.ledger.chain_head(), 3,
                         "the current state must survive a refused restore")

        authorised = self.ledger.restore(older, allow_rollback=True)
        self.assertTrue(authorised["restored"])
        self.assertTrue(authorised["rollback"],
                        "an authorised rollback must still be reported as a rollback")
        self.assertFalse(authorised["ok"],
                         "an authorised rollback must not look like an ordinary restore")
        self.assertTrue(list(self.home.glob("*.pre-restore-*.db")),
                        "the state being replaced must be preserved on disk")

    def test_restoring_the_current_state_is_successful(self):
        self.ledger.append_observation("alpha.com", "rdap", {"i": 0}, "registry")
        current = self.home / "current.db"
        self.ledger.backup(current)
        result = self.ledger.restore(current)
        self.assertTrue(result["ok"])
        self.assertFalse(result.get("rollback"))


class DecisionSemantics(InvariantCase):
    def test_an_unrecognised_verdict_cannot_be_accepted(self):
        allowed, reason = verdicts.acceptance_allowed("SOMETHING NEW", "accepted")
        self.assertFalse(allowed)
        self.assertIn("unrecognised", reason)
        self.assertEqual(verdicts.state_of("SOMETHING NEW"), verdicts.STATE_UNKNOWN)

    def test_an_abstention_cannot_be_accepted(self):
        for verdict in sorted(verdicts.ABSTENTIONS):
            with self.subTest(verdict=verdict):
                allowed, reason = verdicts.acceptance_allowed(verdict, "approved")
                self.assertFalse(allowed)
                self.assertIn("evidence gap", reason)

    def test_a_presentation_difference_is_not_a_state_difference(self):
        self.assertEqual(verdicts.state_of(config.VERDICT_COHERENT),
                         verdicts.state_of(verdicts.CASE_NAME_COMPLETE))
        self.assertEqual(verdicts.state_of(config.VERDICT_INSUFFICIENT),
                         verdicts.state_of(verdicts.CASE_INSUFFICIENT))


class TimeSemantics(InvariantCase):
    def test_issue_and_retrieval_are_recorded_as_separate_events(self):
        self.observe()
        issued = receipt.issue_receipt(self.ledger, "alpha.com")
        events = self.ledger.delivery_events(issued["receipt_id"])
        self.assertEqual([e["event_type"] for e in events], ["issued"])
        self.assertNotIn("T3_delivery", issued["evidence"]["authentication"])
        semantics = issued["time_semantics"]
        self.assertEqual(semantics["T1_observation"]["latest"], issued["evidence"]["latest_observed"])
        self.assertIn("issued_at", semantics["T2_issuance"])
        self.assertIn("not part of this signed artifact", semantics["T3_delivery"])
        self.assertIn("not part of this signed artifact", semantics["T4_decision"])
        self.ledger.add_api_key("delivery-key", "delivery test", rate_limit_per_minute=5)
        delivered = receipt.issue_receipt(self.ledger, "alpha.com", delivery_key="delivery-key")
        self.assertEqual([e["event_type"] for e in self.ledger.delivery_events(delivered["receipt_id"])],
                         ["issued"])
        status, _ = receipt.read_delivered_receipt(self.ledger, delivered["receipt_id"], None)
        self.assertEqual(status, 401)
        status, payload = receipt.read_delivered_receipt(self.ledger, delivered["receipt_id"], "delivery-key")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(payload)["receipt_id"], delivered["receipt_id"])
        events = self.ledger.delivery_events(delivered["receipt_id"])
        self.assertEqual([e["event_type"] for e in events], ["issued", "retrieved"])
        self.assertEqual(events[0]["event_at"] <= events[1]["event_at"], True,
                         "delivery events must be ordered in time")

    def test_delivery_events_cannot_be_a_counterparty_observation(self):
        self.observe()
        issued = receipt.issue_receipt(self.ledger, "alpha.com")
        before = self.ledger.chain_head()
        self.ledger.record_delivery_event(issued["receipt_id"], "retrieved", channel="api")
        self.assertEqual(self.ledger.chain_head(), before,
                         "an execution event must not become a ledger observation")
        with self.assertRaises(ValueError):
            self.ledger.record_delivery_event(issued["receipt_id"], "observed")


class CommandOutcome(InvariantCase):
    def test_successful_exit_corresponds_to_a_documented_outcome(self):
        self.observe()
        self.assertEqual(trust.exit_code_for(self.ledger.verify_chain()), trust.EXIT_OK)
        self.ledger.conn.execute("UPDATE observations SET payload='{\"i\":9}' WHERE rowid=1")
        self.ledger.conn.commit()
        self.assertEqual(trust.exit_code_for(self.ledger.verify_chain()), trust.EXIT_INTEGRITY)

    def test_signature_version_is_never_silently_assumed(self):
        self.ledger.append_observation("alpha.com", "rdap", {"i": 0}, "registry")
        row = self.ledger.last_record()
        self.assertEqual(row["signature_scheme"], trust.SIGNATURE_V2)
        self.assertFalse(trust.verify_artifact(
            self.ledger.keys.keyring()[row["key_id"]], trust.ARTIFACT_OBSERVATION,
            row["record_hash"], row["signature"], trust.SIGNATURE_V1))
        for artifact in ("receipt", "anchor", "case-event", "backup-manifest"):
            with self.subTest(artifact=artifact):
                self.assertFalse(trust.verify_artifact(
                    self.ledger.keys.keyring()[row["key_id"]], artifact,
                    row["record_hash"], row["signature"], trust.SIGNATURE_V2))


class DegradedOperation(InvariantCase):
    def test_a_broken_ledger_withholds_assessments_and_readiness(self):
        from estcheck.api import App
        self.observe()
        app = App()
        self.addCleanup(app.ledger.close)
        app.ledger = self.ledger
        status, body = app.check("alpha.com", api_key=None, allow_anon=True, client_ip="127.0.0.1")
        self.assertEqual(status, 200)
        stored_before = self.ledger.conn.execute(
            "SELECT COUNT(*) AS c FROM assessments").fetchone()["c"]
        self.ledger.conn.execute("UPDATE observations SET payload='{\"i\":99}' WHERE rowid=1")
        self.ledger.conn.commit()
        status, body = app.check("alpha.com", api_key=None, allow_anon=True, client_ip="127.0.0.1")
        self.assertEqual(status, 503, "an assessment must not be composed from unverified state")
        self.assertTrue(body["degraded"])
        self.assertEqual(body["status"], trust.STATUS_INTEGRITY_FAILURE)
        self.assertNotIn("verdict", body, "a withheld assessment must not leak a verdict")
        self.assertEqual(self.ledger.conn.execute(
            "SELECT COUNT(*) AS c FROM assessments").fetchone()["c"], stored_before,
            "no assessment may be stored from unverified state")


class LegacyHistory(InvariantCase):
    def test_classification_never_rewrites_or_promotes_history(self):
        for i in range(4):
            self.ledger.append_observation(f"d{i}.com", "rdap", {"i": i}, "registry")
        self.ledger.conn.execute(
            "UPDATE observations SET signature='', key_id='', signature_scheme=1 WHERE rowid <= 2")
        self.ledger.conn.commit()
        hashes_before = [r["record_hash"] for r in self.ledger.conn.execute(
            "SELECT record_hash FROM observations ORDER BY rowid")]
        report = self.ledger.classify_history()
        self.assertEqual(report["classes"].get("legacy_unsigned_prefix"), 2)
        self.assertEqual(report["classes"].get("authenticated"), 2)
        self.assertFalse(report["fully_authenticated"])
        hashes_after = [r["record_hash"] for r in self.ledger.conn.execute(
            "SELECT record_hash FROM observations ORDER BY rowid")]
        self.assertEqual(hashes_before, hashes_after,
                         "classification must not alter committed history")
        self.assertEqual([r["signature"] for r in self.ledger.conn.execute(
            "SELECT signature FROM observations WHERE rowid <= 2")], ["", ""],
            "legacy records must never be retroactively signed")

    def test_migration_is_additive_and_idempotent(self):
        self.ledger.append_observation("alpha.com", "rdap", {"i": 0}, "registry")
        before = self.ledger.conn.execute(
            "SELECT record_hash, signature FROM observations").fetchall()
        first = self.ledger._migrate()
        second = self.ledger._migrate()
        self.assertEqual(second["applied"], [], "a repeated migration must do nothing")
        after = self.ledger.conn.execute(
            "SELECT record_hash, signature FROM observations").fetchall()
        self.assertEqual([tuple(r) for r in before], [tuple(r) for r in after],
                         "migration must not rewrite stored records")
        self.assertIn("schema_version", first)


if __name__ == "__main__":
    unittest.main()
