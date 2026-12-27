"""Font Generator UI/endpoint wiring guards (standing UI rules: DOM order,
stable ids/routes, one primary job per section, Settings defaults reused).
"""
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent


class FontgenUiTests(unittest.TestCase):
    def setUp(self):
        self.v6 = (HERE / "taste_app_v6.html").read_text(encoding="utf-8")
        self.app = (HERE / "taste_app.py").read_text(encoding="utf-8")
        self.library = (HERE / "font_library.py").read_text(encoding="utf-8")

    def test_rail_entry_and_route(self):
        self.assertIn('<a href="#fontgen">Text Font Generator</a>', self.v6)
        self.assertIn("const fontgen=h==='fontgen'", self.v6)
        self.assertIn("show('fontgenView', fontgen)", self.v6)
        self.assertIn("loadFontgen()", self.v6)

    def test_three_cards_in_dom_order(self):
        ids = ['id="fontgenView"', 'id="fgReviewCard"', 'id="fgPreviewCard"']
        pos = [self.v6.index(i) for i in ids]
        self.assertEqual(pos, sorted(pos))
        self.assertIn('#fontgenView{width:100%;max-width:960px;display:flex;flex-direction:column;gap:var(--s2)}', self.v6)

    def test_review_glyph_actions_have_responsive_nonclipping_layout(self):
        self.assertIn('.fg-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));', self.v6)
        self.assertIn('.fg-glyph .foot{padding:6px 8px;border-top:1px solid var(--line);display:grid;', self.v6)
        self.assertIn('.fg-glyph .foot .btn{width:100%;min-width:0;min-height:32px;', self.v6)
        self.assertIn('.fg-glyph .hint{padding:0 9px 10px;font-size:12px!important;', self.v6)
        self.assertIn('.fg-glyph .busy-spin{width:14px;height:14px;', self.v6)
        self.assertIn('@media (min-width:768px) and (max-width:1024px)', self.v6)
        self.assertIn('.fg-grid{grid-template-columns:repeat(2,minmax(0,1fr))}', self.v6)
        self.assertIn('@media (max-width:767px)', self.v6)
        self.assertIn('.fg-grid{grid-template-columns:minmax(0,1fr);gap:7px}', self.v6)
        self.assertIn('body:has(#fontgenView:not(.hidden)){grid-template-columns:176px minmax(0,1fr)!important}', self.v6)
        self.assertIn('body:has(#fontgenView:not(.hidden)) #rightPanel{display:none}', self.v6)
        self.assertIn('body:has(#fontgenView:not(.hidden)) .nav{display:flex;', self.v6)

    def test_controls_and_actions(self):
        for cid in ('fgFamily', 'fgPrompt', 'fgCharset', 'fgStyle', 'fgVariant', 'fgCreateVariant',
                    'fgStart', 'fgFailed', 'fgFlaggedSummary',
                    'fgStop', 'fgNew', 'fgArchive', 'fgBar', 'fgProgress', 'fgGrid',
                    'fgCompile', 'fgSample', 'fgPreview', 'fgSize', 'fgDlTtf', 'fgDlWoff2',
                    'fgCopyCss', 'fgExport'):
            self.assertIn(f'id="{cid}"', self.v6, cid)
        self.assertIn("fgRegenerate(", self.v6)
        self.assertIn("fgApprove(", self.v6)
        self.assertIn("fgGlyphAction(", self.v6)
        self.assertIn("async function fgRegenerateFlagged()", self.v6)
        self.assertIn("fgStartLib(flagged)", self.v6)
        self.assertIn("Regenerate all flagged images</button>", self.v6)
        self.assertIn('role="status" aria-live="polite" aria-atomic="true"', self.v6)
        self.assertIn("Regenerating…", self.v6)
        self.assertIn("s.approvable<=0", self.v6)
        self.assertIn("Approve all generated (${s.approvable||0})", self.v6)
        self.assertNotIn("s.done-1", self.v6)
        self.assertIn("retry queue ${runIndex} of ${runTotal}", self.v6)
        self.assertIn("CPU fallback can extend this", self.v6)
        self.assertIn("Started ${r.queue_len??r.total??0} glyph(s)", self.v6)
        self.assertIn("g.status==='needs_review'&&g.image_url", self.v6)
        self.assertNotIn("g.image_url?`<button class=\"btn\" onclick=\"event.stopPropagation();fgApprove", self.v6)
        self.assertIn("Regenerate required", self.v6)
        self.assertIn("async function fgApprove(ch)", self.v6)
        self.assertIn("horizontal mirror", self.v6)
        self.assertIn("SHA-256 verification", self.v6)
        self.assertIn("if(g.approved&&!FG.state.compiled)", self.v6)
        self.assertIn("g.status==='waiting_mirror'", self.v6)
        self.assertIn("Waiting for ${esc(g.mirror_from||'paired glyph')} approval to mirror", self.v6)
        self.assertIn("Mirrored from approved ${esc(g.mirror_from)}", self.v6)
        self.assertIn("for separate review", self.v6)
        self.assertIn("font_variant:$('fgVariant').value", self.v6)
        self.assertIn("font-weight:${variant.weight}", self.v6)
        self.assertIn("font-style:${variant.italic?'italic':'normal'}", self.v6)
        self.assertIn("@font-face{font-family:'SquiggyFontGen'", self.v6)
        # Owner feedback controls: style presets, progress/Finished, empty preview
        for cid in ('fgStyle', 'fgStyleHint', 'fgProgressCard', 'fgPhaseBadge',
                    'fgPhaseText', 'fgProgressBig', 'fgRunLog', 'fgFinishedRow',
                    'fgFinishedDownload'):
            self.assertIn(f'id="{cid}"', self.v6, cid)
        self.assertIn("/api/fontgen/styles", self.v6)
        self.assertIn("Finished — your font is ready to download", self.v6)
        self.assertIn("Font not completed yet, will preview once completed", self.v6)
        self.assertIn('id="fgSavedCard"', self.v6)
        self.assertIn('id="fgSavedList"', self.v6)
        self.assertIn('id="fgApplyStyle"', self.v6)
        self.assertIn('id="fgLegacyStyleNote"', self.v6)
        self.assertIn('id="fgTheme"', self.v6)
        self.assertIn("extra_prompt:", self.v6)
        self.assertLess(self.v6.index('id="fgSavedCard"'), self.v6.index("Create · 1"))
        self.assertIn('+ Start a new font library', self.v6)
        old_html = (HERE / "taste_app.html").read_text(encoding="utf-8")
        self.assertIn('id="expFontLib"', old_html)
        self.assertIn('exportFontgen()', old_html)
        self.assertIn("Font Generator</span>", old_html)
        self.assertIn('id="fgReadyRow"', self.v6)
        self.assertIn('id="fgApproveAllBtn"', self.v6)
        review_start = self.v6.index('id="fgReviewCard"')
        preview_start = self.v6.index('id="fgPreviewCard"')
        self.assertTrue(review_start < self.v6.index('id="fgApproveAllBtn"') < preview_start)
        self.assertTrue(review_start < self.v6.index('id="fgFailed"') < self.v6.index('id="fgGrid"'))
        self.assertIn("fgApproveAllBtn').disabled", self.v6)
        self.assertIn('id="fgProgressCompile"', self.v6)
        self.assertIn('id="fgCompileIssues"', self.v6)
        self.assertIn('id="fgRecompileBtn"', self.v6)
        self.assertIn('id="fgCompileReason"', self.v6)
        self.assertIn('id="fgCompileLog"', self.v6)
        self.assertIn('id="fgDownloadCard"', self.v6)
        self.assertIn('id="fgHowCard"', self.v6)
        self.assertIn('Ready To Download · 5', self.v6)
        self.assertIn('Font not completed yet, will preview once completed', self.v6)
        self.assertIn('id="fgDlTtf"', self.v6)
        self.assertIn('id="fgDlWoff2"', self.v6)
        self.assertLess(self.v6.index('id="fgHowCard"'), self.v6.index('id="fgSavedCard"'))
        self.assertLess(self.v6.index('id="fgPreviewCard"'), self.v6.index('id="fgDownloadCard"'))
        self.assertNotIn('id="fgDlTtf" href="#"', self.v6)
        # Scene house style controls are hidden from this page (code-side only)
        self.assertNotIn('id="fgAnchor"', self.v6)
        self.assertNotIn("Active house style", self.v6)
        self.assertNotIn("cat, neighbourhood", self.v6)

    def test_settings_defaults_reused(self):
        self.assertIn("set.default_steps", self.v6)
        self.assertIn("set.default_size", self.v6)
        self.assertIn("Settings card 1", self.v6)

    def test_all_endpoints_present(self):
        for route in ('/api/fontgen/status', '/api/fontgen/glyph', '/api/fontgen/file',
                      '/api/fontgen/create', '/api/fontgen/start', '/api/fontgen/stop',
                      '/api/fontgen/variant', '/api/fontgen/regenerate', '/api/fontgen/approve', '/api/fontgen/apply-style',
                      '/api/fontgen/compile', '/api/fontgen/archive', '/api/export/fontgen'):
            self.assertIn(route, self.app, route)
        self.assertIn("font_library.bulk_job_summaries()", self.app)
        self.assertIn("font_library.bulk_job_detail(jid)", self.app)
        self.assertIn("/api/fontgen/styles", self.app)
        self.assertIn("font_library.resume_pending()", self.app)
        self.assertIn("font_library.create_variant(", self.app)
        self.assertIn("font_library.FONT_VARIANTS.items()", self.app)
        self.assertIn("def english_ascii_check(", self.library)
        self.assertIn("ASCII_SHAPE_COMPONENTS", self.library)


if __name__ == "__main__":
    unittest.main()
