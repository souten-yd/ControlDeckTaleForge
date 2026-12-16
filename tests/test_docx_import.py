from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    from backend.novel_import import ExtractionError, extract_novel
finally:
    sys.path.pop(0)


class DocxImport(unittest.TestCase):
    def make_document(self, root, body, *, target="word/document.xml", target_mode="Internal"):
        path = Path(root) / "novel.docx"
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as book:
            book.writestr("[Content_Types].xml", (
                '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                '<Override PartName="/word/document.xml" '
                'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                '</Types>'))
            book.writestr("_rels/.rels", (
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="r1" Type="http://schemas.openxmlformats.org/'
                'officeDocument/2006/relationships/officeDocument" '
                f'Target="{target}" TargetMode="{target_mode}"/></Relationships>'))
            book.writestr("word/document.xml", (
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                f'<w:body>{body}</w:body></w:document>'))
        return path

    def test_order_breaks_and_revision_text(self):
        with tempfile.TemporaryDirectory() as root:
            path = self.make_document(root, (
                '<w:p><w:r><w:t>第一章</w:t></w:r></w:p>'
                '<w:p><w:r><w:t>猫</w:t><w:tab/><w:br/></w:r>'
                '<w:del><w:r><w:t>旧</w:t></w:r></w:del>'
                '<w:ins><w:r><w:t>走る。</w:t></w:r></w:ins></w:p>'))
            pages = extract_novel(path, rights_confirmed=True, chunk_chars=64)["pages"]
            self.assertEqual(pages[0]["text"], "第一章\n猫\t\n走る。\n")
            self.assertEqual(pages[0]["method"], "docx_body")

    def test_refuse_external_document_or_altchunk(self):
        with tempfile.TemporaryDirectory() as root:
            for options, body in (
                ({"target": "https://example.invalid/a.docx", "target_mode": "External"}, ""),
                ({}, '<w:p><w:r><w:t>一章</w:t></w:r></w:p><w:altChunk/>'),
            ):
                with self.assertRaises(ExtractionError):
                    extract_novel(self.make_document(root, body, **options), rights_confirmed=True)
