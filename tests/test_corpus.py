import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from estcheck.evaluate import evaluate

CORPUS = Path(__file__).parent.parent / "fixtures" / "verdict_corpus.json"


class TestVerdictCorpus(unittest.TestCase):
    def test_corpus_all_pass(self):
        res = evaluate(CORPUS)
        self.assertEqual(res["passed"], res["corpus_size"],
                         msg=json.dumps(res["cases"], indent=1) if (json := __import__("json")) else "")
        self.assertEqual(res["false_positives_on_benign"], 0)

    def test_corpus_metrics_present(self):
        res = evaluate(CORPUS)
        for key in ("accuracy", "incoherent_detection", "abstention_rate", "corpus_size"):
            self.assertIn(key, res)


if __name__ == "__main__":
    unittest.main()
