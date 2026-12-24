import json
"""Pairwise comparisons and Bradley-Terry scores. Uses synthetic pairs; never writes the real pair store."""
import random
import unittest

from deandos_manager import taste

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


class ReliabilityTests(unittest.TestCase):
    def test_agreement_hidden_below_twenty_held_out_pairs(self):
        rows, _ = _synthetic(n_pairs=40)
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
        self.assertIsNone(result["held_out_agreement_pct"])
        self.assertIn("of 20", result["message"])

    def test_status_hides_a_stale_low_sample_agreement(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            scores = Path(tmp) / "scores.json"
            scores.write_text('{"comparisons": 16, "images": 30, "held_out_agreement_pct": 50, "held_out_decisive": 4, "fitted_at": "x", "scores": {}}', encoding="utf-8")
            saved = (pairs._load_pairs, pairs.SCORES)
            pairs._load_pairs, pairs.SCORES = (lambda: []), scores
            try:
                last = pairs.status()["last_fit"]
            finally:
                pairs._load_pairs, pairs.SCORES = saved
        self.assertIsNone(last["held_out_agreement_pct"])

    def test_scores_need_three_comparisons_to_show(self):
        files = [{"key": "a/candidate-00.png"}, {"key": "b/candidate-00.png"}, {"key": "c/candidate-00.png"}]
        scores = {"a/candidate-00.png": {"score": 0.4, "comparisons": 3},
                  "b/candidate-00.png": {"score": 0.9, "comparisons": 2}}
        pairs.attach_scores(files, scores)
        self.assertEqual((files[0]["pair_score"], files[0]["pair_comparisons"]), (0.4, 3))
        self.assertNotIn("pair_score", files[1])
        self.assertEqual(files[1]["pair_comparisons"], 2)
        self.assertEqual(files[2]["pair_comparisons"], 0)
        self.assertNotIn("pair_score", files[2])


class BlankImageTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        import generate
        from PIL import Image
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self._saved = (generate.CANDS, taste.CANDS, pairs._REAL)
        generate.CANDS = taste.CANDS = root
        pairs._REAL = {}
        rng = __import__("random").Random(1)
        scene = "a tree on a hill"
        self.real = ["20260101T000001/candidate-00.png", "20260101T000002/candidate-00.png"]
        self.blank = "20260101T000003/candidate-00.png"
        for key, img in ((self.real[0], None), (self.real[1], None), (self.blank, Image.new("L", (32, 32), 255))):
            folder = root / key.split("/")[0]
            folder.mkdir()
            (folder / "prompt.json").write_text(json.dumps({"context": scene}), encoding="utf-8")
            if img is None:
                img = Image.new("L", (32, 32))
                img.putdata([rng.randrange(256) for _ in range(32 * 32)])
            img.save(folder / "candidate-00.png")
        self.scene = scene

    def tearDown(self):
        import generate
        generate.CANDS, taste.CANDS, pairs._REAL = self._saved
        self.tmp.cleanup()

    def test_blank_image_is_refused(self):
        with self.assertRaises(ValueError):
            pairs.record(self.blank, self.real[0], "left")

    def test_next_pair_never_offers_a_blank_image(self):
        import tempfile
        from pathlib import Path
        saved = pairs.PAIRS
        with tempfile.TemporaryDirectory() as tmp:
            pairs.PAIRS = Path(tmp) / "pairs.jsonl"
            try:
                for _ in range(10):
                    r = pairs.next_pair()
                    self.assertTrue(r["ok"])
                    self.assertNotIn(self.blank, (r["left"], r["right"]))
            finally:
                pairs.PAIRS = saved

    def test_attach_scores_leaves_images_below_three_unscored(self):
        files = [{"key": self.real[0]}]
        pairs.attach_scores(files, {self.real[0]: {"score": 0.2, "comparisons": 2}})
        self.assertNotIn("pair_score", files[0])
        self.assertEqual(files[0]["pair_comparisons"], 2)


if __name__ == "__main__":
    unittest.main()
