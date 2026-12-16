"""Verify the actual ./tf.sh entrance with synthetic files only."""
from io import BytesIO
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from zipfile import ZipFile, ZIP_DEFLATED

import test_docx_import
from test_image_archive import rar4, rar5
import test_novel_import

CLI = Path(__file__).resolve().parents[1] / "tf.sh"


class BookIntake(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def run_cli(self, path, *args, rights=True):
        return subprocess.run([CLI, "extract", *(["--rights-confirmed"] if rights else []),
                               *args, path], capture_output=True, text=True, timeout=15)

    def parse(self, path, *args):
        result = self.run_cli(path, *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_txt_epub_and_docx_dispatch(self):
        txt = self.root / "book.TXT"
        txt.write_bytes("第一章、月が昇った。".encode("cp932"))
        self.assertEqual(self.parse(txt)["pages"][0]["text"], "第一章、月が昇った。")
        epub = test_novel_import.NovelImport.make_epub(self)
        self.assertEqual(self.parse(epub)["pages"][1]["text"], "第二章")
        docx = test_docx_import.DocxImport.make_document(self, self.root, "<w:p><w:r><w:t>第一章</w:t></w:r></w:p>")
        self.assertIn("第一章", self.parse(docx)["pages"][0]["text"])
        self.assertEqual(self.run_cli(txt, rights=False).returncode, 2)
        self.assertEqual(self.run_cli(epub, "--ocr-page", "1").returncode, 2)

    def raster(self, kind):
        from PIL import Image, ImageDraw, ImageFont
        img = Image.new("RGB", (950, 320), "white")
        draw = ImageDraw.Draw(img)
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 53)
        draw.text((30, 105), "A synthetic chapter.", font=font, fill="black")
        with BytesIO() as out:
            img.save(out, format=kind)
            return out.getvalue()

    def test_zip_review_manifest_selected_ocr_and_order(self):
        path = self.root / "book.cbz"
        with ZipFile(path, "w", ZIP_DEFLATED) as book:
            book.writestr("Folder/10.png", self.raster("PNG"))
            book.writestr("Folder/2.jpeg", self.raster("JPEG"))
            book.writestr("note.txt", "ignored")
        result = self.parse(path, "--chunk-chars", "100", "--ocr-language", "eng", "--ocr-page", "1")
        pages = result["pages"]
        self.assertEqual([p["member"] for p in pages], ["Folder/2.jpeg", "Folder/10.png"])
        self.assertEqual(result["chunking"]["chunks"], [])
        self.assertEqual(pages[0]["text"], "")
        self.assertNotIn("ocr", pages[1])
        self.assertEqual(pages[0]["ocr"]["status"], "review_required")
        self.assertIn("synthetic chapter", pages[0]["ocr"]["candidate"])
        self.assertEqual(self.run_cli(path, "--ocr-page", "3").returncode, 2)

    def test_rar_selected_ocr_png(self):
        import ctypes
        try:
            ctypes.CDLL("libarchive.so.13")
        except OSError:
            self.skipTest("libarchive unavailable")
        path = self.root / "book.rar"
        for pack in (rar4, rar5):
            with self.subTest(format=pack.__name__):
                path.write_bytes(pack(b"page02.png", self.raster("PNG")))
                info = self.parse(path, "--ocr-language", "eng", "--ocr-page", "1")
                self.assertEqual(info["source_format"], "rar")
                self.assertEqual(info["pages"][0]["review"], "needs_ocr")
                self.assertIn("synthetic chapter", info["pages"][0]["ocr"]["candidate"])
                path.write_bytes(pack(b"page02.png", self.raster("PNG"), flags=1))
                self.assertEqual(self.run_cli(path).returncode, 2)

    def test_large_or_broken_image_is_not_read_as_text(self):
        from PIL import Image
        path = self.root / "book.zip"
        img = Image.new("1", (8193, 1), 1)
        out = BytesIO()
        img.save(out, format="PNG")
        with ZipFile(path, "w") as book:
            book.writestr("large.png", out.getvalue())
        entry = self.parse(path, "--ocr-page", "1")["pages"][0]
        self.assertEqual(entry["ocr"]["status"], "failed")
        self.assertEqual(entry["text"], "")
