"""Settings fluid stack (roadmap 10.2): sticky jump-nav + single measured column.

Cards stack in DOM order (no shared-row grid), every existing control id is
kept, and jump links must not fight the v6 hash router (location.hash owns
page routing; jumpSet preventDefaults and scrolls instead).
"""
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent

CARD_IDS = ["settings-thumbs", "settings-appearance", "settings-generation",
            "settings-data", "settings-prompts", "settings-create-style",
            "settings-training"]

CONTROL_IDS = ["thumbRows", "themeLight", "themeDark", "devSteps", "devSize",
               "devGenSave", "memCheckBtn", "bkTaste", "bkStart", "tokRotate",
               "wordTags", "wordAdd", "checkTags", "checkAdd", "blankOn",
               "blankOff", "houseOn", "houseOff", "hsName", "hsBase", "hsNeg",
               "hsLooks", "hsAvoid", "hsTool", "hsSurface", "hsAdapter", "hsAdapterStrength", "hsSave", "hsSaveUse", "hsReset",
               "trDataset", "trGates", "trFeas"]


class SettingsLayoutTests(unittest.TestCase):
    def setUp(self):
        self.html = (HERE / "taste_app_v6.html").read_text(encoding="utf-8")

    def test_no_two_column_shared_row_grid(self):
        # A two-column Review grid is fine; the Settings *content cards* must
        # remain a single DOM-order stack without shared row tracks.
        self.assertNotIn("#settingsCards{display:grid;grid-template-columns", self.html)
        self.assertIn("#settingsCards{display:flex;flex-direction:column", self.html)
        self.assertIn("grid-template-columns:200px minmax(0,840px)", self.html)

    def test_jump_nav_and_card_anchor_ids(self):
        self.assertIn('id="settingsNav"', self.html)
        self.assertIn('id="settingsCards"', self.html)
        for cid in CARD_IDS:
            self.assertIn(f'id="{cid}"', self.html, cid)
            self.assertIn(f'href="#{cid}"', self.html, cid)
            self.assertIn(f"jumpSet(event,'{cid}')", self.html, cid)

    def test_narrow_pill_row_and_sticky_nav(self):
        # Jump-nav is contained in a card-like menu matching the rail tiles.
        self.assertIn("#settingsNav{position:sticky;top:0;display:flex;flex-direction:column;gap:2px;"
                      "background:var(--surface);border:1px solid var(--line);"
                      "border-radius:var(--r-card);padding:10px}", self.html)
        self.assertIn("#settingsNav a:hover{background:var(--bg)", self.html)
        self.assertIn("@media (max-width:900px)", self.html)
        self.assertIn("#settingsNav .setgroup{display:none}", self.html)

    def test_hash_router_guard(self):
        self.assertIn("h.startsWith('settings-')", self.html)
        self.assertIn("function jumpSet(ev,id)", self.html)
        self.assertIn("ev.preventDefault()", self.html)

    def test_existing_control_ids_kept(self):
        for cid in CONTROL_IDS:
            self.assertIn(f'id="{cid}"', self.html, cid)

    def test_cards_stack_in_dom_order(self):
        positions = [self.html.index(f'id="{cid}"') for cid in CARD_IDS]
        self.assertEqual(positions, sorted(positions))


if __name__ == "__main__":
    unittest.main()
