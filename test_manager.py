import io, json, shutil, tempfile, unittest, zipfile
from pathlib import Path
from PIL import Image
from deandos_manager import docx_import, content, media, config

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
        title, meta, md, media = docx_import.parse_docx(self.docx)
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
        docx_import.STATE_DIR = self.tmp / "state"
        result = docx_import.import_docx(cfg, "blog", "story.docx", self.docx.read_bytes())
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
        docx_import.STATE_DIR = self.tmp / "state"
        a = docx_import.import_docx(cfg, "blog", "story.docx", self.docx.read_bytes())
        b = docx_import.import_docx(cfg, "blog", "story.docx", self.docx.read_bytes())
        self.assertNotEqual(a["path"], b["path"])

    def test_blocks_are_separated(self):
        title, meta, md, media = docx_import.parse_docx(self.docx)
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
        title, meta, md, media = docx_import.parse_docx(path)
        self.assertNotIn("ignore me", md)
        self.assertEqual(meta["category"], "Life")

    def test_scan_flags_missing_alt(self):
        site = self.tmp / "scan"
        (site / "src/content/recipes").mkdir(parents=True)
        (site / "src/content/recipes/x.md").write_text("---\ntitle: X\ndate: 2026-01-01\nimage: /a.webp\n---\nbody\n")
        rows = content.scan_entries(site)
        self.assertTrue(rows[0]["missing_alt"])


class TestMedia(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.site = self.tmp / "site"
        (self.site / "src/content/blog").mkdir(parents=True)
        (self.site / "src/img/blog").mkdir(parents=True)
        self.cfg = {"site_path": str(self.site)}
        self.png = io.BytesIO()
        Image.new("RGB", (80, 60), (10, 200, 90)).save(self.png, "PNG")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_upload_requires_alt_text(self):
        with self.assertRaises(ValueError):
            media.upload_content_image(self.cfg, "blog", "my-post", "hero", "a.png", self.png.getvalue(), "")

    def test_upload_gets_seo_filename_and_webp(self):
        out = media.upload_content_image(self.cfg, "blog", "My Post!", "hero", "a.png", self.png.getvalue(), "A green square")
        self.assertEqual(out["url"], "/assets/img/blog/blog-my-post-hero.webp")
        self.assertTrue((self.site / "src/img/blog/blog-my-post-hero.webp").exists())

    def test_second_upload_does_not_overwrite(self):
        a = media.upload_content_image(self.cfg, "blog", "p", "hero", "a.png", self.png.getvalue(), "x")
        b = media.upload_content_image(self.cfg, "blog", "p", "hero", "a.png", self.png.getvalue(), "x")
        self.assertNotEqual(a["url"], b["url"])

    def test_rename_rewrites_references_and_alt(self):
        entry = self.site / "src/content/blog/post.md"
        entry.write_text("---\ntitle: P\nimage: /assets/img/blog/old-name.webp\nimageAlt: old alt\n---\nbody\n")
        (self.site / "src/img/blog/old-name.webp").write_bytes(self.png.getvalue())
        out = media.replace_image(self.cfg, "/assets/img/blog/old-name.webp", "b.png", self.png.getvalue(),
                                  "rename", "blog-p-hero", "A green square")
        self.assertEqual(out["url"], "/assets/img/blog/blog-p-hero.webp")
        self.assertIn("/assets/img/blog/blog-p-hero.webp", entry.read_text())
        self.assertIn("imageAlt: A green square", entry.read_text())
        self.assertFalse((self.site / "src/img/blog/old-name.webp").exists())

    def test_in_place_keeps_name(self):
        (self.site / "src/img/blog/keep.png").write_bytes(self.png.getvalue())
        out = media.replace_image(self.cfg, "/assets/img/blog/keep.png", "b.png", self.png.getvalue(), "in-place")
        self.assertEqual(out["url"], "/assets/img/blog/keep.png")
        self.assertTrue((self.site / "src/img/blog/keep.png").exists())

    def test_list_counts_references(self):
        (self.site / "src/content/blog/post.md").write_text("---\nimage: /assets/img/blog/x.png\n---\n")
        (self.site / "src/img/blog/x.png").write_bytes(self.png.getvalue())
        items = media.list_media(self.cfg)
        self.assertEqual(items[0]["used_by"], 1)
        self.assertEqual(items[0]["width"], 80)


class TestSecurity(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.site = self.tmp / "site"
        (self.site / "src/img/blog").mkdir(parents=True)
        (self.site / "src/img/blog/secret.webp").write_bytes(b"x")
        self.cfg = {"site_path": str(self.site)}
        self.png = io.BytesIO()
        Image.new("RGB", (80, 60), (10, 200, 90)).save(self.png, "PNG")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_replace_rejects_path_traversal(self):
        (self.site / "outside.webp").write_bytes(b"keep")
        with self.assertRaises(ValueError):
            media.replace_image(self.cfg, "/assets/img/../../outside.webp", "a.png",
                                self.png.getvalue(), "rename", "x", "alt")
        self.assertTrue((self.site / "outside.webp").exists())

    def test_writes_need_token_and_local_origin(self):
        from deandos_manager import web
        from io import BytesIO
        from unittest import mock
        web.Handler.cfg = {"manager_port": 8798}
        web.Handler.token = "tok123"
        h = web.Handler.__new__(web.Handler)
        h.cfg = web.Handler.cfg
        h.token = web.Handler.token
        h.headers = {"X-Deandos-Token": "tok123"}
        self.assertTrue(h._write_ok())
        h.headers = {}
        self.assertFalse(h._write_ok())
        h.headers = {"X-Deandos-Token": "tok123", "Origin": "https://evil.example"}
        self.assertFalse(h._write_ok())
        h.headers = {"X-Deandos-Token": "tok123", "Origin": "http://127.0.0.1:8798"}
        self.assertTrue(h._write_ok())


if __name__ == "__main__":
    unittest.main()
