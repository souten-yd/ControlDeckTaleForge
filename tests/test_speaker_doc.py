"""The unit of speaker analysis: a quote (one bracketed span), however many utterances M0 cut it into.
Purpose: ids stay M0's; a long quote is one unit; markers and positions agree; model evidence is checked against the text.
Fixture text is self-written (Aozora notation)."""
import unittest

from backend import utterances as utt
from backend.novel_import import import_bytes
from backend.speakers import attrib, doc as D

LONG = "これは長い台詞です。" * 20          # > 120 characters: M0 cuts it into several utterances
TEXT = ("題\r\n作者\r\n\r\n　朝だった。\r\n「" + LONG + "」と彼は言った。\r\n「はい」\r\n「いいえ」\r\n「では」\r\n"
        "　窓の外は雨。\r\n『二重の「入れ子」の台詞』\r\n")


def build():
    book = import_bytes(TEXT.encode(), ".txt")
    utts = utt.split_book(book)
    return book, utts, D.build(book, utts)


class Doc(unittest.TestCase):
    def test_a_long_quote_is_one_unit_with_all_its_pieces(self):
        book, utts, doc = build()
        dialogue = [u for u in utts if u["kind"] == "dialogue"]
        self.assertGreater(len(dialogue), len(doc.quotes))           # more utterances than quotes
        first = doc.quotes[0]
        self.assertGreater(len(first.utt_ids), 1)
        self.assertEqual([u["id"] for u in dialogue], [i for q in doc.quotes for i in q.utt_ids])   # M0 ids, in order
        self.assertEqual(len(doc.quotes), 5)
        self.assertEqual(doc.quotes[-1].text, "二重の「入れ子」の台詞")
        self.assertTrue(all(doc.by_utt[i] is q for q in doc.quotes for i in q.utt_ids))

    def test_markers_sit_before_the_opening_bracket_and_positions_map(self):
        book, utts, doc = build()
        for q in doc.quotes:
            mark = f"⟦{q.qid}⟧"
            self.assertEqual(doc.marked[q.m_start:q.m_start + len(mark)], mark)
            self.assertIn(doc.marked[q.m_start + len(mark)], "「『")
            self.assertEqual(doc.text[q.open], doc.marked[q.m_start + len(mark)])
            self.assertEqual(doc.marked[q.m_end - 1], doc.text[q.close - 1])
        for pos in (0, 5, len(doc.text) - 1, doc.quotes[2].open, doc.quotes[2].open + 3):
            self.assertEqual(doc.marked[D.to_marked(doc, pos)], doc.text[pos])
        self.assertEqual(D.MARK.sub("", doc.marked), doc.text)

    def test_chunks_cover_every_quote_once_and_runs_need_no_narration_between(self):
        book, utts, doc = build()
        ids = [i for ch in D.chunks(doc) for i in ch["ids"]]
        self.assertEqual(ids, [q.qid for q in doc.quotes])
        runs = D.find_runs(doc, 3)
        self.assertEqual([[q.qid for q in r] for r in runs], [["q0002", "q0003", "q0004"]])
        self.assertEqual(len(D.find_runs(doc, 2)), 1)

    def test_a_bracket_inside_a_sentence_is_pointed_out_to_the_judge(self):
        text = "　彼らは「恩知らず」として覚えた。\n「はい」と答えた。\n　彼は言った。「いや」\n「では」\n"
        doc = D.build({"text": text, "ruby": [], "chapters": [{"start": 0, "end": len(text), "title": ""}]})
        self.assertEqual([q.text for q in doc.quotes if D.inside_sentence(doc, q)], ["恩知らず"])
        ch = D.chunks(doc)[0]
        self.assertIn("q0001", D.inside_note(ch))
        self.assertNotIn("q0002", D.inside_note(ch))
        self.assertEqual(D.inside_note({**ch, "inside": []}), "")

    def test_evidence_is_checked_against_the_text(self):
        book, utts, doc = build()
        self.assertEqual(D.verify_quote(doc, "窓の外は雨。"), doc.text.index("窓の外は雨。"))
        self.assertIsNotNone(D.verify_quote(doc, "窓の 外は\n雨。"))        # whitespace is ignored
        self.assertIsNone(D.verify_quote(doc, "窓の外は晴れ。"))             # changed words are not accepted
        self.assertIsNone(D.verify_quote(doc, "雨。"))                      # too short to prove anything
        self.assertIsNone(D.verify_quote(doc, ""))

    def test_wide_context_marks_the_target_and_hides_other_markers(self):
        book, utts, doc = build()
        body, near = D.wide(doc, "q0003", {"q0002": "彼", "q0004": "彼女"})
        self.assertEqual(body.count("⟦TARGET⟧"), 1)
        self.assertNotIn("⟦q", body)
        self.assertIn("q0002\t彼", near)
        self.assertNotIn("q0003", near)


class Parsing(unittest.TestCase):
    def test_answer_lines_are_read_loosely_and_confidence_is_clamped(self):
        got = attrib.parse_lines("q0001\t昴\t0.9\n⟦q0002⟧\t灯\t1.7\nq0003,昴,0.5\nq0004\t灯\nゴミの行\nq0005\t  先生 \t0.3")
        self.assertEqual(got["q0001"], ("昴", 0.9))
        self.assertEqual(got["q0002"], ("灯", 1.0))
        self.assertEqual(got["q0003"], ("昴", 0.5))
        self.assertEqual(got["q0004"], ("灯", 0.5))
        self.assertEqual(got["q0005"], ("先生", 0.3))
        self.assertNotIn("ゴミの行", got)


if __name__ == "__main__":
    unittest.main()


class ChunkCutBound(unittest.TestCase):
    """塊は CHUNK_SIZE + CUT_REACH を超えて伸びない（目的）。

    根拠: 2026-12-19 の実測で、名前を揺らした坊っちゃんの塊の終わりから 1500 字以内に改行が無く、残り約 7.5 万字が
    1 つの塊になっていた（旧: 改行が遠いと本の終わりまで）。台詞の途中では切らず、括弧の外の「。」か「」」の直後で切る。
    """

    def test_long_paragraph_is_cut_outside_quotes(self):
        from backend.speakers import doc as D
        t = "あ" * 8100 + "「こんにちは。元気？」と言った。" + "い" * 80000
        cut = D._cut(t, 0, 8000)
        self.assertEqual(t[cut - 1], "」")
        self.assertLessEqual(cut, 8000 + D.CUT_REACH)

    def test_line_end_still_wins(self):
        from backend.speakers import doc as D
        self.assertEqual(D._cut("あ" * 8000 + "\n" + "b" * 10, 0, 8000), 8000)

    def test_never_grows_past_the_reach(self):
        from backend.speakers import doc as D
        t = "あ" * 7990 + "「" + "う" * 3000 + "」" + "え" * 50000
        self.assertEqual(D._cut(t, 0, 8000), 8000)
