"""Run IDs typed as scene text must be refused; ordinary scene text must still work."""
import unittest

import generate


class RunIdGuardTests(unittest.TestCase):
    def test_bare_run_id_is_refused(self):
        with self.assertRaises(ValueError):
            generate.build_prompt("20261223T203844", include_cat=False)

    def test_run_id_inside_text_is_refused(self):
        with self.assertRaises(ValueError):
            generate.build_prompt("a lamplighter, see 20261223T204014 for the look", include_cat=False)

    def test_ordinary_scene_with_numbers_is_accepted(self):
        prompt = generate.build_prompt("a lamplighter on 3 steps at 2026 dusk", include_cat=False)
        self.assertIn("lamplighter", prompt)

    def test_scene_without_numbers_is_accepted(self):
        prompt = generate.build_prompt("one small cat on a windowsill", include_cat=False)
        self.assertIn("windowsill", prompt)


if __name__ == "__main__":
    unittest.main()
