import io, json, shutil, tempfile, unittest, zipfile
from pathlib import Path
from PIL import Image
import manager

NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
      'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
      'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"')


def make_docx(path: Path):
    img = io.BytesIO()
    Image.new("RGB", (64, 40), (200, 120, 90)).save(img, "PNG")
    body = f'''<w:document {NS}><w:body>
<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>My Test Story</w:t></w:r></w:p>
<w:p><w:r><w:t>Category: Life</w:t></w:r></w:p>
<w:p><w:r><w:t>Tags: alpha, beta</w:t></w:r></w:p>
<w:p><w:r><w:t>Excerpt: A short test summary.</w:t></w:r></w:p>
<w:p><w:r><w:rPr><w:b/></w:rPr><w:t>Bold lead.</w:t></w:r><w:r><w:t xml:space="preserve"> Then plain text.</w:t></w:r></w:p>
<w:p><w:pPr><w:pStyle w:val="Heading2"/></w:pPr><w:r><w:t>Question section?</w:t></w:r></w:p>
<w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr></w:pPr><w:r><w:t>first item</w:t></w:r></w:p>
<w:p><w:r><w:drawing><wp:inline><wp:docPr id="1" name="pic" descr="A test image of a warm mug"/><a:graphic><a:graphicData><a:blip r:embed="rId1"/></a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>
</w:body></w:document>'''
    rels = ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/image1.png"/>'
            '</Relationships>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        z.writestr("word/document.xml", body)
        z.writestr("word/_rels/document.xml.rels", rels)
        z.writestr("word/media/image1.png", img.getvalue())


class TestDocx(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.docx = self.tmp / "story.docx"
        make_docx(self.docx)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_parse_title_metadata_and_body(self):
        title, meta, md, media = manager.parse_docx(self.docx)
        self.assertEqual(title, "My Test Story")
        self.assertEqual(meta["category"], "Life")
        self.assertEqual(meta["tags"], ["alpha", "beta"])
        self.assertEqual(meta["excerpt"], "A short test summary.")
        self.assertIn("## Question section?", md)
        self.assertIn("**Bold lead.**", md)
        self.assertIn("- first item", md)
        self.assertIn("![[[IMG0]]]", md)
        self.assertEqual(media[0][1], "A test image of a warm mug")

    def test_import_creates_draft_with_image_and_alt(self):
        site = self.tmp / "site"
        (site / "src/content/blog").mkdir(parents=True)
        cfg = {"site_path": str(site)}
        manager.STATE_DIR = self.tmp / "state"
        result = manager.import_docx(cfg, "blog", "story.docx", self.docx.read_bytes())
        self.assertTrue(result["ok"])
        target = site / result["path"]
        text = target.read_text()
        self.assertIn("draft: true", text)
        self.assertIn("image: /assets/img/blog/blog-my-test-story-hero.webp", text)
        self.assertIn("imageAlt: A test image of a warm mug", text)
        self.assertIn("![A test image of a warm mug](/assets/img/blog/blog-my-test-story-hero.webp)", text)
        self.assertTrue((site / "src/img/blog/blog-my-test-story-hero.webp").exists())
        self.assertNotIn("[[[IMG", text)

    def test_second_import_does_not_overwrite(self):
        site = self.tmp / "site2"
        (site / "src/content/blog").mkdir(parents=True)
        cfg = {"site_path": str(site)}
        manager.STATE_DIR = self.tmp / "state"
        a = manager.import_docx(cfg, "blog", "story.docx", self.docx.read_bytes())
        b = manager.import_docx(cfg, "blog", "story.docx", self.docx.read_bytes())
        self.assertNotEqual(a["path"], b["path"])

    def test_blocks_are_separated(self):
        title, meta, md, media = manager.parse_docx(self.docx)
        self.assertIn("**Bold lead.** Then plain text.\n\n## Question section?", md)
        self.assertIn("## Question section?\n\n- first item", md)

    def test_end_marker_ignores_template_notes(self):
        import zipfile as zf
        path = self.tmp / "marked.docx"
        with zf.ZipFile(self.docx) as src, zf.ZipFile(path, "w") as out:
            for name in src.namelist():
                data = src.read(name)
                if name == "word/document.xml":
                    data = data.decode().replace("</w:body>", '<w:p><w:r><w:t>=== END OF POST ===</w:t></w:r></w:p><w:p><w:r><w:t>Notes: ignore me</w:t></w:r></w:p></w:body>').encode()
                out.writestr(name, data)
        title, meta, md, media = manager.parse_docx(path)
        self.assertNotIn("ignore me", md)
        self.assertEqual(meta["category"], "Life")

    def test_scan_flags_missing_alt(self):
        site = self.tmp / "scan"
        (site / "src/content/recipes").mkdir(parents=True)
        (site / "src/content/recipes/x.md").write_text("---\ntitle: X\ndate: 2026-01-01\nimage: /a.webp\n---\nbody\n")
        rows = manager.scan_entries(site)
        self.assertTrue(rows[0]["missing_alt"])


if __name__ == "__main__":
    unittest.main()
