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
