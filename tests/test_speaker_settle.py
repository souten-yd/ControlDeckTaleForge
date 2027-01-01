"""目的: 読みが割れた台詞と、台詞の中身が答えと矛盾する台詞だけを、よく見て決め直すこと。一致した台詞と人の決めた台詞には触らないこと。
2 つ目のモデルは助けであって条件ではないこと（使えなくても解析は終わる）。根拠: docs/06 §3 の測定（2027-01）。本文は自作。"""
import unittest

from backend.speakers import attrib, habits, models
from backend.speakers.ai import AIResult
from backend.speakers.llm import Caller
from backend.speakers import doc as D

TEXT = "「ねえさま、おはようございます」\n　ミナが振り向いた。\n「ええ、おはよう」\n　ハヤトも顔を出す。\n「腹がへったぜ」\n"


def make_doc():
    book = {"text": TEXT, "chapters": [{"title": "", "start": 0, "end": len(TEXT)}], "ruby": []}
    from backend import utterances
    return D.build(book, utterances.split_book(book))


CAST = [{"name": "ミナ", "aliases": ["ねえさま"], "note": "", "style": "", "fingerprint": {"called": [["ねえさま", "ユイ"]]}},
        {"name": "ユイ", "aliases": [], "note": "", "style": ""}, {"name": "ハヤト", "aliases": [], "note": "", "style": ""}]


def rows(*names):
    return {f"q{i + 1:04d}": {"speaker": n, "conf": 0.95, "reason": "x", "surface": n} for i, n in enumerate(names)}


class Settle(unittest.TestCase):
    def run_it(self, others, mine, answer, fixed=()):
        asked = []

        def call(stage, system, user, **k):
            asked.append((k["label"], k["thinking"], user))
            return answer
        out = attrib.settle(call, make_doc(), CAST, others, mine, dict.fromkeys(fixed, "x"), 1)
        return asked, out

    def test_only_split_lines_are_asked(self):
        mine = rows("ユイ", "ミナ", "ハヤト")
        asked, out = self.run_it([rows("ユイ", "ユイ", "ハヤト")], mine, "q0002\tユイ\t0.95")
        self.assertEqual([a[:2] for a in asked], [("q0002", True)])
        self.assertIn("候補: ミナ、ユイ", asked[0][2])
        self.assertEqual((mine["q0002"]["speaker"], out["split"], out["changed"]), ("ユイ", 1, 1))
        self.assertEqual(mine["q0002"]["conf"], 0.95)               # measured: 16 of the 17 changes that mattered were right

    def test_an_unsure_line_is_looked_at_and_takes_the_confidence_of_the_closer_look(self):
        mine = rows("ユイ", "ミナ", "ハヤト")
        mine["q0003"]["conf"] = 0.7
        asked, _ = self.run_it([rows("ユイ", "ミナ", "ハヤト")], mine, "q0003\tハヤト\t0.95")
        self.assertEqual(([a[0] for a in asked], mine["q0003"]["conf"]), (["q0003"], 0.95))

    def test_a_line_that_calls_its_own_speaker_is_asked_though_all_agree(self):
        mine = rows("ミナ", "ミナ", "ハヤト")
        asked, out = self.run_it([rows("ミナ", "ミナ", "ハヤト")], mine, "q0001\tユイ\t0.9")
        self.assertEqual([a[0] for a in asked], ["q0001"])
        self.assertEqual((mine["q0001"]["speaker"], out["at_odds"]), ("ユイ", 1))

    def test_a_line_fixed_by_hand_is_never_asked(self):
        asked, _ = self.run_it([rows("ユイ", "ユイ", "ミナ")], rows("ユイ", "ミナ", "ハヤト"), "ユイ\t0.9", fixed=("q0002", "q0003"))
        self.assertEqual(asked, [])

    def test_lines_of_one_scene_are_decided_together(self):
        mine = rows("ユイ", "ミナ", "ハヤト")
        asked, out = self.run_it([rows("ユイ", "ユイ", "ミナ")], mine, "q0002\tユイ\t0.95\nq0003\tハヤト\t0.92")
        self.assertEqual((len(asked), out["split"], out["calls"]), (1, 2, 1))
        self.assertEqual([mine[q]["speaker"] for q in ("q0002", "q0003")], ["ユイ", "ハヤト"])
        self.assertNotIn("⟦q0001⟧", asked[0][2])                    # only the lines in question keep their marks

    def test_no_usable_answer_keeps_the_reading_and_marks_it(self):
        mine = rows("ユイ", "ミナ", "ハヤト")
        self.run_it([rows("ユイ", "ユイ", "ハヤト")], mine, "")
        self.assertEqual((mine["q0002"]["speaker"], mine["q0002"]["conf"]), ("ミナ", attrib.SPLIT_CONF))

    def test_at_odds(self):
        mina, yui = CAST[0], CAST[1]
        self.assertTrue(habits.at_odds(mina, "ねえさま、こちらです"))
        self.assertTrue(habits.at_odds(yui, "ユイ、こっちへ来て"))
        self.assertFalse(habits.at_odds(yui, "ユイは平気です"))
        self.assertFalse(habits.at_odds(yui, "ミナ、こっちへ来て"))


class Second(unittest.TestCase):
    def setUp(self):
        self.saved, models.MEASURED = models.MEASURED, ((r"alpha", .97, 500), (r"beta", .96, 100), (r"gamma", .91, 50), (r"slow", .98, 900))

    def tearDown(self):
        models.MEASURED = self.saved

    def test_the_quickest_good_measured_other_family(self):
        ms = [{"alias": a, "display_name": a, "loaded": False} for a in ("alpha-1", "alpha-2", "gamma", "slow", "beta", "delta")]
        self.assertEqual(models.second(ms, "alpha-1")["alias"], "beta")
        self.assertEqual(models.second(ms, "beta")["alias"], "alpha-1")
        self.assertEqual(models.second(ms, "delta")["alias"], "beta")
        self.assertIsNone(models.second(ms[:2], "alpha-1"))
        self.assertIsNone(models.second(ms, "gone"))

    def test_its_answers_are_cached_apart(self):
        class Repo(dict):
            def get_call(self, run, key):
                return self.get(key)

            def put_call(self, owner, work, run, key, stage, label, text, *rest):
                self[key] = text

        class One:
            def __init__(self, name):
                self.model, self.second = name, None

            def complete(self, *a, **k):
                return AIResult(self.model)
        first = One("a")
        self.assertIsNone(Caller(Repo(), first, "o", "w", "r").second_reader())
        first.second = One("b")
        call = Caller(Repo(), first, "o", "w", "r")
        for _ in range(2):
            self.assertEqual((call("s", "x", "y"), call.second_reader()("s", "x", "y")), ("a", "b"))
        self.assertEqual(call.cached_calls, 2)


if __name__ == "__main__":
    unittest.main()
