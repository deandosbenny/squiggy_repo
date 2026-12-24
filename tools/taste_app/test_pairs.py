"""Pairwise comparisons and Bradley-Terry scores. Uses synthetic pairs; never writes the real pair store."""
import random
import unittest

import pairs


def _synthetic(n_items=8, n_pairs=160, seed=3):
    rnd = random.Random(seed)
    true = {f"20260101T0000{i:02d}/candidate-00.png": i for i in range(n_items)}  # higher index is better
    keys = list(true)
    rows = []
    for _ in range(n_pairs):
        a, b = rnd.sample(keys, 2)
        p = 1 / (1 + 2.718281828 ** (true[b] - true[a]))
        winner = "left" if rnd.random() < p else "right"
        rows.append({"left": a, "right": b, "winner": winner})
    return rows, true


class BradleyTerryTests(unittest.TestCase):
    def test_recovers_the_order_of_known_strengths(self):
        rows, true = _synthetic()
        scores = pairs._bradley_terry(rows)
        keys = list(true)
        agree = total = 0
        for i in range(len(keys)):
            for j in range(i + 1, len(keys)):
                a, b = keys[i], keys[j]
                if a not in scores or b not in scores:
                    continue
                total += 1
                agree += (scores[a] > scores[b]) == (true[a] > true[b])
        self.assertGreater(agree / total, 0.8)
        best = max(true, key=lambda k: true[k])
        self.assertEqual(max(scores, key=scores.get), best)

    def test_ties_and_both_bad_do_not_break_the_fit(self):
        rows = [{"left": "a", "right": "b", "winner": "tie"},
                {"left": "a", "right": "c", "winner": "both_bad"},
                {"left": "b", "right": "c", "winner": "left"}]
        scores = pairs._bradley_terry(rows)
        self.assertTrue(all(v > 0 for v in scores.values()))
        self.assertGreater(scores["b"], scores["c"])

    def test_fit_reports_agreement_on_held_out_pairs(self):
        rows, _ = _synthetic()
        saved = (pairs._load_pairs, pairs.SCORES)
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            pairs._load_pairs = lambda: rows
            pairs.SCORES = Path(tmp) / "scores.json"
            try:
                result = pairs.fit()
            finally:
                pairs._load_pairs, pairs.SCORES = saved
        self.assertTrue(result["ok"])
        self.assertGreaterEqual(result["held_out_agreement_pct"], 60)


class RecordTests(unittest.TestCase):
    def test_refuses_same_image_and_bad_winner(self):
        key = "20261223T230110/candidate-00.png"
        with self.assertRaises(ValueError):
            pairs.record(key, key, "left")
        with self.assertRaises(ValueError):
            pairs.record(key, "20261223T222046/candidate-00.png", "best")

    def test_refuses_keys_that_are_not_runs(self):
        with self.assertRaises(ValueError):
            pairs.record("../x.png", "20261223T222046/candidate-00.png", "left")


if __name__ == "__main__":
    unittest.main()
