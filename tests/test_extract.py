"""Synthetic end-to-end CLI fixtures. Do not use real manuscripts."""
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

CLI = Path(__file__).resolve().parents[1] / "tf.sh"


def fixture():
    stream = b"BT /F1 14 Tf 20 100 Td (A synthetic chapter.) Tj ET"
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << /Font << /F1 6 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    body = b"%PDF-1.4\n"
    offsets = [0]
    for i, obj in enumerate(objs, 1):
        offsets.append(len(body))
        body += b"%d 0 obj\n" % i + obj + b"\nendobj\n"
    xref = len(body)
    body += b"xref\n0 7\n0000000000 65535 f \n"
    body += b"".join(b"%010d 00000 n \n" % x for x in offsets[1:])
    return body + b"trailer\n<< /Size 7 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % xref


class Extract(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "fixture.pdf"
        self.path.write_bytes(fixture())

    def call(self, *args):
        return subprocess.run([CLI, "extract", *args], capture_output=True, text=True, timeout=8)

    def test_embedded_text_and_blank_page(self):
        result = self.call("--rights-confirmed", self.path)
        self.assertEqual(result.returncode, 0, result.stderr)
        extracted = json.loads(result.stdout)
        self.assertEqual(extracted["source_sha256"], hashlib.sha256(fixture()).hexdigest())
        self.assertEqual(extracted["classification"], "local_only")
        pages = extracted["pages"]
        self.assertEqual([p["page"] for p in pages], [1, 2])
        self.assertEqual(pages[0]["text"].strip(), "A synthetic chapter.")
        self.assertEqual(pages[0]["offset_end"], len(pages[0]["text"]))
        self.assertEqual(pages[1]["review"], "needs_ocr")

    def test_needs_rights_confirmation(self):
        self.assertEqual(self.call(self.path).returncode, 2)

    def test_refuses_non_pdf_and_malformed_pdf(self):
        for data in (b"not a PDF", b"%PDF-1.4\nfailed"):
            self.path.write_bytes(data)
            res = self.call("--rights-confirmed", self.path)
            self.assertEqual(res.returncode, 2)
            self.assertEqual(res.stdout, "")
            self.assertNotIn(str(self.path), res.stderr)

    def test_refuses_symlink(self):
        link = self.path.with_name("link.pdf")
        link.symlink_to(self.path)
        self.assertEqual(self.call("--rights-confirmed", link).returncode, 2)

    def test_input_size_limit(self):
        with self.path.open("r+b") as input_file:
            input_file.truncate(32 * 1024**2 + 1)
        self.assertEqual(self.call("--rights-confirmed", self.path).returncode, 2)

    def test_local_ocr_keeps_candidate_separate(self):
        from PIL import Image, ImageDraw, ImageFont
        image = Image.new("RGB", (1000, 420), "white")
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 52)
        ImageDraw.Draw(image).text((55, 115), "A synthetic chapter.", fill="black", font=font)
        image.save(self.path, "PDF")
        plain = self.call("--rights-confirmed", self.path)
        self.assertNotIn("ocr", json.loads(plain.stdout)["pages"][0])
        checked = self.call("--rights-confirmed", "--ocr-page", "1", "--ocr-language", "eng", self.path)
        self.assertEqual(checked.returncode, 0, checked.stderr)
        page = json.loads(checked.stdout)["pages"][0]
        self.assertEqual(page["text"].strip(), "")
        self.assertEqual(page["review"], "needs_ocr")
        self.assertEqual(page["ocr"]["status"], "review_required")
        self.assertIn("synthetic chapter", page["ocr"]["candidate"])

    def test_ocr_does_not_replace_embedded_text(self):
        res = self.call("--rights-confirmed", "--ocr-page", "1", self.path)
        page = json.loads(res.stdout)["pages"][0]
        self.assertNotIn("ocr", page)
        self.assertEqual(page["text"].strip(), "A synthetic chapter.")

    def test_invalid_ocr_page_selection(self):
        for pages in (["0"], ["3"], ["2", "2"], [str(i) for i in range(1, 10)]):
            args = [arg for page in pages for arg in ("--ocr-page", page)]
            self.assertEqual(self.call("--rights-confirmed", *args, self.path).returncode, 2)

    def test_japanese_horizontal_ocr_candidate(self):
        from PIL import Image, ImageDraw, ImageFont
        image = Image.new("RGB", (1250, 600), "white")
        font = ImageFont.truetype("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", 68)
        ImageDraw.Draw(image).text((55, 135), "第一章　海辺の朝\n青い海を眺めた。", fill="black", font=font)
        image.save(self.path, "PDF")
        res = self.call("--rights-confirmed", "--ocr-page", "1", self.path)
        self.assertEqual(res.returncode, 0, res.stderr)
        page = json.loads(res.stdout)["pages"][0]
        self.assertEqual(page["ocr"]["status"], "review_required")
        self.assertIn("青い海", page["ocr"]["candidate"].replace(" ", ""))
        self.assertEqual(page["text"].strip(), "")

    def test_chunks_round_trip_cli_without_ocr_candidates(self):
        result = self.call("--rights-confirmed", "--chunk-chars", "64", "--ocr-page", "2",
                           "--ocr-language", "eng", self.path)
        self.assertEqual(result.returncode, 0, result.stderr)
        manifest = json.loads(result.stdout)
        chunking = manifest["chunking"]
        self.assertEqual(chunking["source"], "embedded_text")
        self.assertEqual(chunking["offset_unit"], "unicode_code_point")
        for entry in manifest["pages"]:
            chunks = [item for item in chunking["chunks"] if item["page"] == entry["page"]]
            self.assertEqual("".join(item["text"] for item in chunks), entry["text"] if entry["text"].strip() else "")
            for item in chunks:
                self.assertEqual(entry["text"][item["offset_start"]:item["offset_end"]], item["text"])
                self.assertLessEqual(len(item["text"]), 64)

    def test_chunk_bounds(self):
        for limit in ("0", "63", "4001"):
            self.assertEqual(self.call("--rights-confirmed", "--chunk-chars", limit, self.path).returncode, 2)
