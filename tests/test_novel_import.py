"""Text import: ruby is split from the body, chapters tile the text, encodings and unsafe input.

Purpose: the first book (M0) must not read ruby twice or lose the chapter structure.
Evaluation: offsets in `ruby`/`chapters` index the returned text exactly; readings never remain in text.
Fixtures: invented prose in Aozora notation (no real work's text).
"""
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
import zipfile

from backend.chapters import fixed
from backend.novel_import import ImportError_, import_bytes, import_novel
from backend.ruby import parse_aozora, reading_entries

ROOT = Path(__file__).resolve().parents[1]

AOZORA = """月影の宿
架空 太郎

-------------------------------------------------------
【テキスト中に現れる記号について】

《》：ルビ
（例）漢字《かんじ》
-------------------------------------------------------

［＃大見出し］上　旅立ち［＃大見出し終わり］
［＃中見出し］一［＃中見出し終わり］
　山の宿《やどや》の主人《あるじ》は、｜白髪頭《しらがあたま》を掻いた。
「ようこそ」と彼は言った。
［＃改ページ］
二［＃「二」は中見出し］
　ドイツ《独逸》の旅人が来た。※［＃「木＋夭」、第3水準1-85-65］

底本：「月影の宿」架空出版
　　　2000（平成12）年1月1日発行
"""


def epub(files, spine, nav=None, ncx=None):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml",
                   '<?xml version="1.0"?><container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0">'
                   '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
                   '</rootfiles></container>')
        items = "".join(f'<item id="{k}" href="{k}.xhtml" media-type="application/xhtml+xml"/>' for k in files)
        if nav:
            items += '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
            z.writestr("OEBPS/nav.xhtml", nav)
        if ncx:
            items += '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>'
            z.writestr("OEBPS/toc.ncx", ncx)
        refs = "".join(f'<itemref idref="{k}"/>' for k in spine)
        z.writestr("OEBPS/content.opf",
                   '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
                   f'<manifest>{items}</manifest><spine>{refs}</spine></package>')
        for k, body in files.items():
            z.writestr(f"OEBPS/{k}.xhtml",
                       '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" '
                       '"http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">\n'
                       f'<html xmlns="http://www.w3.org/1999/xhtml"><head><title>x</title></head><body>{body}</body></html>')
    return buf.getvalue()


class AozoraRuby(unittest.TestCase):
    def setUp(self):
        self.r = import_bytes(AOZORA.encode("utf-8"), ".txt")

    def test_no_reading_marks_left_in_text(self):
        for mark in ("《", "》", "｜", "［＃"):
            self.assertNotIn(mark, self.r["text"])

    def test_ruby_offsets_index_the_text_exactly(self):
        pairs = {(x["surface"], x["reading"]) for x in self.r["ruby"]}
        self.assertEqual(pairs, {("宿", "やどや"), ("主人", "あるじ"), ("白髪頭", "しらがあたま"), ("ドイツ", "独逸")})
        for x in self.r["ruby"]:
            self.assertEqual(self.r["text"][x["start"]:x["end"]], x["surface"])

    def test_implicit_base_is_the_preceding_same_script_run(self):
        # 山の宿《やどや》: 宿 is the kanji run before the bracket (の is hiragana)
        self.assertIn(("宿", "やどや"), {(x["surface"], x["reading"]) for x in self.r["ruby"]})

    def test_explicit_bar_takes_the_whole_base(self):
        self.assertIn("白髪頭を掻いた", self.r["text"])
        self.assertIn(("白髪頭", "しらがあたま"), {(x["surface"], x["reading"]) for x in self.r["ruby"]})

    def test_notation_block_annotations_and_colophon_removed_but_kept_apart(self):
        self.assertNotIn("テキスト中に現れる記号", self.r["text"])
        self.assertNotIn("改ページ", self.r["text"])
        self.assertIn("改ページ", [a["text"] for a in self.r["annotations"]])
        self.assertNotIn("底本", self.r["text"])
        self.assertTrue(self.r["colophon"].startswith("底本："))

    def test_unresolved_gaiji_is_flagged(self):
        self.assertTrue(any(w.startswith("gaiji_unresolved") for w in self.r["warnings"]))

    def test_dictionary_entries_and_conflicts(self):
        e = reading_entries([{"surface": "人気", "reading": "ひとけ"}, {"surface": "人気", "reading": "にんき"},
                             {"surface": "人気", "reading": "にんき"}, {"surface": "月", "reading": "つき"}])
        self.assertEqual((e[0]["reading"], e[0]["count"], e[0]["conflict"]), ("にんき", 2, True))
        self.assertFalse(e[-1]["conflict"])

    def test_ruby_without_base_is_dropped_with_warning(self):
        p = parse_aozora("、《よみ》だけ\n")
        self.assertEqual(p.ruby, [])
        self.assertNotIn("《", p.text)
        self.assertTrue(p.warnings)


class Chapters(unittest.TestCase):
    def test_aozora_headings_make_chapters_with_parts(self):
        r = import_bytes(AOZORA.encode("utf-8"), ".txt")
        ch = r["chapters"]
        self.assertEqual([c["title"] for c in ch], ["冒頭", "一", "二"])
        self.assertEqual({c["part"] for c in ch[1:]}, {"上 旅立ち"})
        self.assertFalse(r["chapters_need_review"])
        self.assertEqual((ch[0]["start"], ch[-1]["end"]), (0, len(r["text"])))
        for a, b in zip(ch, ch[1:]):
            self.assertEqual(a["end"], b["start"])
        self.assertTrue(r["text"][ch[1]["start"]:ch[1]["end"]].startswith("一"))

    def test_pattern_chapters_when_there_are_no_annotations(self):
        t = "題名\n\n第一章　出会い\n" + "あ" * 50 + "\n\n第二章\n" + "い" * 50 + "\n"
        r = import_bytes(t.encode(), ".txt")
        self.assertEqual([c["title"] for c in r["chapters"]], ["冒頭", "第一章　出会い", "第二章"])
        self.assertEqual({c["method"] for c in r["chapters"]}, {"heading_pattern"})

    def test_dialogue_line_is_not_taken_as_heading(self):
        r = import_bytes("「第一章」\nそれだけ。\n".encode(), ".txt")
        self.assertTrue(r["chapters_need_review"])

    def test_fixed_size_fallback_is_flagged_and_covers_text(self):
        t = ("あ" * 99 + "\n") * 200
        r = import_bytes(t.encode(), ".txt")
        self.assertTrue(r["chapters_need_review"])
        self.assertGreater(len(r["chapters"]), 1)
        self.assertEqual("".join(r["text"][c["start"]:c["end"]] for c in r["chapters"]), r["text"])
        self.assertEqual(sum(c["end"] - c["start"] for c in fixed("x" * 10)), 10)


class Encodings(unittest.TestCase):
    TEXT = "吾輩《わがはい》は猫である。\n名前はまだ無い。\n"

    def test_utf8_bom_utf16_cp932(self):
        for enc, name in (("utf-8", "utf-8"), ("utf-8-sig", "utf-8-sig"), ("utf-16", "utf-16"), ("cp932", "cp932")):
            with self.subTest(enc):
                r = import_bytes(self.TEXT.encode(enc), ".txt")
                self.assertEqual(r["encoding"], name)
                self.assertEqual(r["text"], "吾輩は猫である。\n名前はまだ無い。\n")
                self.assertEqual(r["ruby"][0]["reading"], "わがはい")

    def test_crlf_normalised(self):
        self.assertEqual(import_bytes("あ\r\nい\rう".encode(), ".txt")["text"], "あ\nい\nう")

    def test_undecodable_and_control_chars_refused(self):
        with self.assertRaises(ImportError_):
            import_bytes(b"\xff\xff\x81", ".txt")
        with self.assertRaises(ImportError_):
            import_bytes("あ\x00い".encode(), ".txt")


class Epub(unittest.TestCase):
    def test_ruby_elements_split_from_body(self):
        data = epub({"c1": '<h2>第一章</h2><p>吾輩<ruby>吾輩<rp>(</rp><rt>わがはい</rt><rp>)</rp></ruby>は'
                           '<ruby><rb>猫</rb><rb>様</rb><rt>ねこ</rt><rt>さま</rt></ruby>。</p>'
                           '<p>空&nbsp;白と改行\nの    扱い。</p>'}, ["c1"])
        r = import_bytes(data, ".epub")
        self.assertNotIn("わがはい", r["text"])
        self.assertNotIn("(", r["text"])
        self.assertEqual([(x["surface"], x["reading"]) for x in r["ruby"]],
                         [("吾輩", "わがはい"), ("猫", "ねこ"), ("様", "さま")])
        for x in r["ruby"]:
            self.assertEqual(r["text"][x["start"]:x["end"]], x["surface"])
        self.assertIn("吾輩吾輩は猫様。", r["text"])
        self.assertIn("白と改行の扱い", r["text"])  # newline between Japanese chars is not a space

    def test_japanese_line_wrap_does_not_insert_a_space(self):
        r = import_bytes(epub({"c": "<p>あいう\nえお</p>"}, ["c"]), ".epub")
        self.assertIn("あいうえお", r["text"])

    def test_nav_titles_define_chapters_and_extra_files_merge(self):
        nav = ('<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"><body>'
               '<nav epub:type="toc"><ol><li><a href="a.xhtml">発端</a></li><li><a href="c.xhtml#x">結末</a></li></ol></nav>'
               '</body></html>')
        data = epub({"a": "<p>あああ</p>", "b": "<p>いいい</p>", "c": "<p>ううう</p>"}, ["a", "b", "c"], nav=nav)
        r = import_bytes(data, ".epub")
        self.assertEqual([c["title"] for c in r["chapters"]], ["発端", "結末"])
        self.assertEqual({c["method"] for c in r["chapters"]}, {"epub_nav"})
        self.assertIn("いいい", r["text"][r["chapters"][0]["start"]:r["chapters"][0]["end"]])

    def test_ncx_titles(self):
        ncx = ('<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/"><navMap>'
               '<navPoint><navLabel><text>壱</text></navLabel><content src="a.xhtml"/></navPoint>'
               '<navPoint><navLabel><text>弐</text></navLabel><content src="b.xhtml"/></navPoint></navMap></ncx>')
        r = import_bytes(epub({"a": "<p>あ</p>", "b": "<p>い</p>"}, ["a", "b"], ncx=ncx), ".epub")
        self.assertEqual([c["title"] for c in r["chapters"]], ["壱", "弐"])

    def test_spine_documents_with_headings_when_no_nav(self):
        r = import_bytes(epub({"a": "<h1>序</h1><p>あ</p>", "b": "<h1>破</h1><p>い</p>"}, ["a", "b"]), ".epub")
        self.assertEqual([c["title"] for c in r["chapters"]], ["序", "破"])

    def test_single_file_epub_uses_repeated_headings(self):
        r = import_bytes(epub({"a": "<h1>書名</h1><h2>一</h2><p>あ</p><h2>二</h2><p>い</p>"}, ["a"]), ".epub")
        self.assertEqual([c["title"] for c in r["chapters"]], ["冒頭", "一", "二"])

    def test_entity_declarations_and_internal_subset_refused(self):
        for bad in ('<!DOCTYPE x [<!ENTITY e "boom">]><p>&e;</p>',):
            data = epub({"a": "<p>あ</p>"}, ["a"])
            z = zipfile.ZipFile(io.BytesIO(data))
            out = io.BytesIO()
            with zipfile.ZipFile(out, "w") as w:
                for n in z.namelist():
                    body = z.read(n)
                    if n == "OEBPS/a.xhtml":
                        body = ('<?xml version="1.0"?>' + bad).encode()
                    w.writestr(n, body, compress_type=zipfile.ZIP_STORED if n == "mimetype" else zipfile.ZIP_DEFLATED)
            with self.assertRaises(ImportError_):
                import_bytes(out.getvalue(), ".epub")

    def test_encrypted_and_traversal_and_garbage_refused(self):
        good = epub({"a": "<p>あ</p>"}, ["a"])
        out = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(good)) as z, zipfile.ZipFile(out, "w") as w:
            for n in z.namelist():
                w.writestr(n, z.read(n))
            w.writestr("META-INF/encryption.xml", "<x/>")
        with self.assertRaises(ImportError_):
            import_bytes(out.getvalue(), ".epub")
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as w:
            w.writestr("mimetype", "application/epub+zip")
            w.writestr("../evil", "x")
        with self.assertRaises(ImportError_):
            import_bytes(out.getvalue(), ".epub")
        with self.assertRaises(ImportError_):
            import_bytes(b"not a zip", ".epub")


class Entry(unittest.TestCase):
    def test_rights_must_be_confirmed_and_format_checked(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "a.txt"
            p.write_text("あ", encoding="utf-8")
            with self.assertRaises(ImportError_):
                import_novel(p, rights_confirmed=False)
            self.assertEqual(import_novel(p, rights_confirmed=True)["text"], "あ")
            (Path(d) / "a.docx").write_bytes(b"x")
            with self.assertRaises(ImportError_):
                import_novel(Path(d) / "a.docx", rights_confirmed=True)
            with self.assertRaises(ImportError_):
                import_novel(Path("rel.txt"), rights_confirmed=True)

    def test_symlink_refused(self):
        with tempfile.TemporaryDirectory() as d:
            real = Path(d) / "real.txt"
            real.write_text("あ", encoding="utf-8")
            link = Path(d) / "link.txt"
            link.symlink_to(real)
            with self.assertRaises(ImportError_):
                import_novel(link, rights_confirmed=True)

    def test_cli_summary_has_no_body(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "a.txt"
            p.write_text(AOZORA, encoding="utf-8")
            out = subprocess.run([str(ROOT / "tf.sh"), "import", "--rights-confirmed", str(p)],
                                 capture_output=True, timeout=30, check=True).stdout
            s = json.loads(out)
            self.assertNotIn("text", s)
            self.assertEqual(s["ruby_count"], 4)
            self.assertEqual(len(s["chapters"]), 3)
            denied = subprocess.run([str(ROOT / "tf.sh"), "import", str(p)], capture_output=True, timeout=30)
            self.assertNotEqual(denied.returncode, 0)


if __name__ == "__main__":
    unittest.main()
