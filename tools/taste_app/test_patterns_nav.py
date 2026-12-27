"""Pattern Studio restoration guards: v6 nav/route exists and embeds reveal hidden cards."""
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent


class PatternsNavTests(unittest.TestCase):
    def test_v6_nav_links_to_patterns(self):
        html = (HERE / "taste_app_v6.html").read_text(encoding="utf-8")
        self.assertIn('href="#patterns"', html)
        self.assertIn("patterns:['studio','Repeating Pattern Studio']", html)

    def test_embed_reveals_display_none_targets(self):
        html = (HERE / "taste_app.html").read_text(encoding="utf-8")
        self.assertIn("target.style.display=''", html)
        # the studio card itself stays hidden in the full old page until embedded/opened
        self.assertIn('<div class="card" id="studio" style="display:none">', html)


if __name__ == "__main__":
    unittest.main()
