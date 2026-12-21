import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE))
import headshot_ladder as h  # noqa: E402


class LadderTests(unittest.TestCase):
    spec = {"name": "t", "sources": ["crops/ref-054.png", "crops/ref-055.png"], "strengths": [0.35, 0.5, 0.65],
            "seeds": [11, 42], "size": "headshot", "steps": 8, "cfg_scale": 1.0, "prompt": "p", "negative": "n"}

    def test_plan_is_two_sources_three_strengths_two_seeds(self):
        items = h.plan(self.spec)
        self.assertEqual(len(items), 12)
        self.assertEqual({i["source"] for i in items}, {"054", "055"})
        self.assertEqual({i["strength"] for i in items}, {0.35, 0.5, 0.65})

    def test_finish_kwargs_default_empty_and_spec_override(self):
        self.assertEqual(h.finish_kwargs(self.spec), {})
        self.assertEqual(h.finish_kwargs({**self.spec, "finish": {"grain": 3.5}}), {"grain": 3.5})

    def test_source_path_prefers_spec_init_sources(self):
        spec = {**self.spec, "init_sources": {"054": "init/init2-054.png"}}
        self.assertTrue(str(h.source_path(spec, "054")).endswith("init/init2-054.png"))
        self.assertTrue(str(h.source_path(self.spec, "054")).endswith("init/init-054.png"))

    def test_dry_command_uses_headshot_shape_and_img2img(self):
        cmd = h.run_one(self.spec, h.plan(self.spec)[0], dry=True)
        self.assertIn("-i", cmd)
        self.assertEqual(cmd[cmd.index("-W") + 1], "512")
        self.assertEqual(cmd[cmd.index("-H") + 1], "560")
        self.assertIn("--backend", cmd)
        self.assertEqual(cmd[cmd.index("--backend") + 1], "cpu")


if __name__ == "__main__":
    unittest.main()
