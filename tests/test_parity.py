"""TF-I08 (d): the TypeScript copy of the import / utterance rules gives the same result as Python.

Purpose: the demo (browser-only) and the real server must read a book the same way, so the screen
never shows marks, chapters or sounds the server would not produce.
Evaluation: the same bytes go through Python (the reference) and frontend/src/core (via tests/parity_runner.mjs);
book, title, utterances (ids, offsets, speak) and attention items must be equal. A difference is fixed
in the TypeScript copy; Python is the reference.
Fixtures: invented prose in Aozora notation and small invented EPUBs. TXT runs in node; EPUB needs a DOM,
so it runs in headless Chrome and is skipped (reported, not hidden) where no Chrome exists.
"""
import base64
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from backend import utterances
from backend.novel_import import import_bytes
from backend.workspace import attention_items, guess_title
from tests.test_novel_import import epub

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
ESBUILD = (ROOT / "node_modules" / "esbuild").exists()

FULL = """月影の宿
架空 太郎

-------------------------------------------------------
【テキスト中に現れる記号について】

《》：ルビ
（例）漢字《かんじ》
-------------------------------------------------------

［＃大見出し］上　旅立ち［＃大見出し終わり］
［＃中見出し］一［＃中見出し終わり］
　山の宿《やどや》の主人《あるじ》は、｜白髪頭《しらがあたま》を掻いた。風《かぜ》が鳴る。
「ようこそ」と彼は言った。『昔は「潮」の音だけが友だった』と続けた。
［＃改ページ］
二［＃「二」は中見出し］
　ドイツ《独逸》の旅人が来た。※［＃「木＋夭」、第3水準1-85-65］台風の夜、風《ふう》の便り。風が止んだ。明日《あした》と明日《あす》と明日。一《ひと》人《り》と一《いち》と一人。今日《きょう》と今日《キョウ》と今日。
　（長い　夜だった）
（括弧で始まる）が続く行。
　ＡＢＣ《えーびーしー》と｜《よみ》と《ひとり》と｜ばー。
　未完の《ルビ
「閉じない台詞
…
　""" + "とても長い一文が続きます、" * 14 + "終わりです。次の短い文です。" + """
　𠮷野《よしの》家の風。𠮷風の風《かぜ》。

底本：「月影の宿」架空出版
　　　2000（平成12）年1月1日発行
"""
PATTERN = "題名\n\n第一章　はじまり\n\n　朝が来た。\n「おはよう」\n\n第二章　ひるま\n\n　昼になった。\n\n第三章　よる\n\n　夜になった。\n"
NO_MARKS = "印の無い文章です。\n" + "海は静かだった。波の音がした。\n" * 800
DICT = [{"surface": "風", "reading": "かぜ", "source": "ruby_conflict", "decided_by": "local"},
        {"surface": "台風", "reading": "たいふう", "source": "ruby_conflict", "decided_by": "local"}]

EPUB_RUBY = epub({"c1": '<h2>第一章</h2><p>吾輩<ruby>吾輩<rp>(</rp><rt>わがはい</rt><rp>)</rp></ruby>は猫である。</p>'
                        '<p><ruby>風<rt>かぜ</rt></ruby>が吹く。<ruby>風<rt>ふう</rt></ruby>と風。</p>',
                  "c2": "<h2>第二章</h2><p>あいう\nえお</p>"}, ["c1", "c2"])
EPUB_NAV = epub({"a": "<p>あああ</p>", "b": "<p>いいい</p>", "c": "<p>ううう</p>"}, ["a", "b", "c"],
                nav='<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"><body>'
                    '<nav epub:type="toc"><ol><li><a href="a.xhtml">発端</a></li><li><a href="c.xhtml#x">結末</a></li></ol></nav>'
                    "</body></html>")
EPUB_SINGLE = epub({"a": "<h1>書名</h1><h2>一</h2><p>あ</p><h2>二</h2><p>い</p>"}, ["a"])

CASES = [
    {"name": "aozora_full", "filename": "full.txt", "data": FULL.encode("utf-8")},
    {"name": "aozora_dict", "filename": "full.txt", "data": FULL.encode("utf-8"), "reading_dict": DICT},
    {"name": "aozora_short_limit", "filename": "full.txt", "data": FULL.encode("utf-8"), "max_chars": 30},
    {"name": "pattern_chapters", "filename": "p.txt", "data": PATTERN.encode("utf-8")},
    {"name": "crlf_bom", "filename": "b.txt", "data": b"\xef\xbb\xbf" + PATTERN.replace("\n", "\r\n").encode("utf-8")},
    {"name": "shift_jis", "filename": "s.txt", "data": PATTERN.encode("cp932")},
    {"name": "utf16", "filename": "u.txt", "data": PATTERN.encode("utf-16")},
    {"name": "fixed_size_fallback", "filename": "long.txt", "data": NO_MARKS.encode("utf-8")},
    {"name": "no_text", "filename": "n.txt", "data": "\n \n".encode()},
    {"name": "epub_ruby", "filename": "r.epub", "data": EPUB_RUBY, "reading_dict": DICT[:1]},
    {"name": "epub_nav", "filename": "n.epub", "data": EPUB_NAV},
    {"name": "epub_single", "filename": "s.epub", "data": EPUB_SINGLE},
]


def python_side(case):
    suffix = Path(case["filename"]).suffix
    try:
        book = import_bytes(case["data"], suffix)
    except Exception as e:  # ImportError_ carries a code; the TS side must fail the same way
        return {"error": getattr(e, "code", None) or str(e)}
    if case.get("reading_dict"):
        book["reading_dict"] = case["reading_dict"]
    keys = ("format", "text", "ruby", "reading_entries", "chapters", "chapters_need_review", "warnings")
    us = utterances.split_book(book, **({"max_chars": case["max_chars"]} if case.get("max_chars") else {}))
    return {"book": {k: book[k] for k in keys}, "title": guess_title(case["filename"], book),
            "utterances": [{k: v for k, v in u.items() if k != "speaker"} for u in us],
            "attention": [{k: v for k, v in it.items() if k != "pos"} for it in attention_items(book)]}


def to_codepoints(ts):
    """The one accepted difference: TypeScript counts text offsets in UTF-16 units, Python in code points
    (they differ only after a character outside the BMP such as 𠮷). Convert the TypeScript offsets
    (ruby, chapters, utterances and their ids, `kind@pos` warnings) so everything else is compared as is."""
    text = ts["book"]["text"]
    cp, n = [], 0
    for ch in text:
        cp.extend([n] * (2 if ord(ch) > 0xFFFF else 1))
        n += 1
    cp.append(n)
    at = lambda i: cp[i] if i < len(cp) else i
    for r in ts["book"]["ruby"]:
        r["start"], r["end"] = at(r["start"]), at(r["end"])
    for c in ts["book"]["chapters"]:
        c["start"], c["end"] = at(c["start"]), at(c["end"])
    for u in ts["utterances"]:
        u["start"], u["end"] = at(u["start"]), at(u["end"])
        u["id"] = re.sub(r"-p\d+$", f"-p{u['start']}", u["id"])
    fix = lambda w: re.sub(r"@(\d+)$", lambda m: f"@{at(int(m.group(1)))}", w)
    ts["book"]["warnings"] = [fix(w) for w in ts["book"]["warnings"]]
    for it in ts["attention"]:
        it["id"] = fix(it["id"])
    return ts


@unittest.skipUnless(NODE and ESBUILD, "node and node_modules/esbuild are needed (symlink ControlDeck's frontend/node_modules)")
class Parity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as d:
            src = [{k: v for k, v in c.items() if k != "data"} | {"b64": base64.b64encode(c["data"]).decode()} for c in CASES]
            (Path(d) / "cases.json").write_text(json.dumps(src))
            run = subprocess.run([NODE, str(ROOT / "tests" / "parity_runner.mjs"), str(Path(d) / "cases.json"), str(Path(d) / "out.json")],
                                 capture_output=True, text=True, timeout=120, cwd=d)
            if run.returncode != 0:
                raise AssertionError(f"parity runner failed:\n{run.stderr[-2000:]}")
            out = json.loads((Path(d) / "out.json").read_text())
        cls.ts = {r["name"]: r for r in out["results"]}
        cls.epub_skipped = out["epub_skipped"]

    def test_every_case_matches(self):
        for case in CASES:
            with self.subTest(case["name"]):
                if case["filename"].endswith(".epub") and self.epub_skipped:
                    self.skipTest(f"EPUB not compared: {self.epub_skipped}")
                py, ts = python_side(case), self.ts[case["name"]]
                ts.pop("name")
                if "book" in ts:
                    to_codepoints(ts)
                if "error" in py or "error" in ts:
                    self.assertEqual(py.get("error") and "error", ts.get("error") and "error")  # both refuse (codes may be worded differently)
                    continue
                for part in ("book", "title", "utterances", "attention"):
                    self.assertEqual(py[part], ts[part], part)

    def test_the_fixtures_exercise_what_they_claim(self):
        """A parity test over inputs that never hit a rule proves nothing: check the reference side sees them."""
        py = python_side(CASES[0])
        kinds = {w.partition("@")[0] for w in py["book"]["warnings"]}
        self.assertTrue({"gaiji_unresolved", "stray_ruby_bar", "ruby_without_base"} <= kinds)
        self.assertTrue(any(e["conflict"] for e in py["book"]["reading_entries"]))
        self.assertGreater(len(py["book"]["chapters"]), 2)
        self.assertTrue(any(len(u["text"]) > 100 for u in py["utterances"]) or len(py["utterances"]) > 20)
        dict_py = python_side(CASES[1])
        self.assertTrue(any("かぜ" in u["speak"] and "風" in u["text"] and "《" not in u["text"] for u in dict_py["utterances"]))


if __name__ == "__main__":
    unittest.main()
