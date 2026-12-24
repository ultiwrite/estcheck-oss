import json
import os
import random
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from estcheck import claims, cleanroom, config, verdict
from estcheck.ledger import Ledger

FIXTURES = Path(__file__).parent.parent / "fixtures"


def mutate(data: bytes, rng) -> bytes:
    b = bytearray(data)
    if not b:
        return bytes(rng.randbytes(8))
    op = rng.randrange(5)
    if op == 0 and len(b) > 1:
        i = rng.randrange(len(b))
        b[i] = rng.randrange(256)
    elif op == 1:
        i = rng.randrange(len(b))
        del b[i:i + rng.randrange(1, 20)]
    elif op == 2:
        i = rng.randrange(len(b))
        b[i:i] = rng.randbytes(rng.randrange(1, 20))
    elif op == 3:
        i = rng.randrange(len(b))
        b[i:i] = b[:rng.randrange(1, min(len(b), 50))]
    else:
        b = b[:rng.randrange(len(b) + 1)]
    return bytes(b)


class TestParserFuzz(unittest.TestCase):
    def setUp(self):
        self.rng = random.Random(20261202)
        self.html = (FIXTURES / "perfectgift.com.html").read_bytes()
        self.exportable = None
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        os.environ["ESTCHECK_HOME"] = tmp.name
        config.DEFAULT_HOME = Path(tmp.name)
        self.ledger = Ledger(db_path=Path(tmp.name) / "l.db")
        self.addCleanup(self.ledger.close)
        self.ledger.append_observation("a.com", "rdap", {"x": 1}, "registry")
        self.exportable = cleanroom.export_ledger(self.ledger, Path(tmp.name) / "e.json")

    def test_html_claims_parser_never_raises(self):
        for _ in range(300):
            doc = mutate(self.html, self.rng).decode("utf-8", errors="replace")
            c = claims.extract_claims(doc, "fuzz.com")
            self.assertIsInstance(c, dict)
            claims.extract_ucp_profile(doc, "fuzz.com")

    def test_oversized_html_bounded(self):
        big = "<p>" + "A" * (5 * 1024 * 1024) + " founded 1999</p>"
        c = claims.extract_claims(big, "big.com")
        self.assertIsInstance(c, dict)

    def test_verdict_signals_never_raise_on_garbage(self):
        garbage = [None, 123, "abc", [], {}, "19", "20261", {"founded_year": "x"}, [1, 2]]
        for g in garbage:
            try:
                verdict.founding_year_signal(g, g if isinstance(g, str) else None, g if isinstance(g, dict) else None)
                verdict.issuer_signal(g if isinstance(g, (str, type(None))) else None, None)
                verdict.co_occurrence_severity(g if isinstance(g, list) else ["nameserver_change"])
            except Exception as e:
                self.fail(f"verdict function raised {type(e).__name__} on {g!r}")

    def test_export_verifier_never_raises_on_mutated_export(self):
        raw = json.dumps(self.exportable).encode()
        for _ in range(200):
            mutated = mutate(raw, self.rng).decode("utf-8", errors="replace")
            try:
                data = json.loads(mutated)
            except json.JSONDecodeError:
                continue
            if not isinstance(data, dict):
                continue
            res = cleanroom.verify_export(data)
            self.assertIn("ok", res)

    def test_ledger_chain_survives_fuzzed_payloads(self):
        for i in range(50):
            if self.rng.random() < 0.5:
                try:
                    payload = json.loads(mutate(json.dumps({"x": i, "junk": "y" * 100}).encode(), self.rng).decode("utf-8", errors="replace"))
                except json.JSONDecodeError:
                    payload = {"fuzz": "unparseable"}
            else:
                payload = {"fuzz": mutate(b"abc", self.rng).hex()}
            self.ledger.append_observation(f"fuzz{i}.com", "rdap", payload, "registry")
        res = self.ledger.verify_chain()
        self.assertTrue(res["ok"])
        self.assertEqual(res["checked"], 51)


if __name__ == "__main__":
    unittest.main()
