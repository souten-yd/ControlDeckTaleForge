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


class NovelImport(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def make_epub(self, href="first.xhtml", extra=None, first=None, spine=None):
        path = self.root / "book.epub"
        body = '<html xmlns="http://www.w3.org/1999/xhtml"><body>{}</body></html>'
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as book:
            book.writestr("mimetype", b"application/epub+zip")
            book.writestr("META-INF/container.xml", '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="Text/p.opf"/></rootfiles></container>')
            book.writestr("Text/p.opf", (
                '<package xmlns="http://www.idpf.org/2007/opf"><manifest>'
                '<item id="second" href="second.xhtml" media-type="application/xhtml+xml"/>'
                f'<item id="first" href="{href}" media-type="application/xhtml+xml"/>'
                '</manifest><spine>' + (spine or '<itemref idref="first"/><itemref idref="second"/>')
                + '</spine></package>'))
            book.writestr("Text/second.xhtml", body.format("<p>第二章</p>"))
            book.writestr("Text/first.xhtml", first or body.format(
                "<p>第一章</p><p><ruby>猫<rt>ねこ</rt></ruby>は<b>走る</b>。</p><script>bad()</script>"))
            if extra:
                book.writestr(*extra)
        return path

    def test_epub_spine_and_ruby(self):
        result = extract_novel(self.make_epub(), rights_confirmed=True, chunk_chars=64)
        self.assertEqual([p["text"] for p in result["pages"]], ["第一章\n\n猫は走る。", "第二章"])
        self.assertEqual(result["classification"], "local_only")

    def test_text_encodings_and_chunk_offsets(self):
        text = "第一章\r\n吾輩は猫である。\n" * 12
        for encoding in ("utf-8", "utf-8-sig", "utf-16", "cp932"):
            with self.subTest(encoding=encoding):
                path = self.root / "novel.TXT"
                path.write_bytes(text.encode(encoding))
                chunks = extract_novel(path, rights_confirmed=True, chunk_chars=64)["chunking"]["chunks"]
                self.assertEqual("".join(c["text"] for c in chunks), text)
                for chunk in chunks:
                    self.assertEqual(text[chunk["offset_start"]:chunk["offset_end"]], chunk["text"])

    def test_require_rights_and_refuse_symlink(self):
        true_path = self.root / "source.txt"
        true_path.write_text("小説")
        path = self.root / "linked.txt"
        path.symlink_to(true_path)
        for source, allowed in [(true_path, False), (path, True)]:
            with self.assertRaises(ExtractionError):
                extract_novel(source, rights_confirmed=allowed)

    def test_invalid_epub(self):
        for options in (
            {"href": "https://example.invalid/a.xhtml"},
            {"href": "%2E%2E/first.xhtml"},
            {"extra": ("../outside", "bad")},
            {"extra": ("META-INF/encryption.xml", "protected")},
            {"spine": '<itemref idref="first"/><itemref idref="first"/>'},
            {"first": '<?xml version="1.0"?><!DOCTYPE html><html/>'.encode("utf-16")},
            {"first": b"a" * (2 * 1024**2 + 1)},
        ):
            with self.subTest(keys=list(options)), self.assertRaises(ExtractionError):
                extract_novel(self.make_epub(**options), rights_confirmed=True)
