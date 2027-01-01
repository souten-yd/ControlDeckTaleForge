"""目的: 台詞の取り違えで最も多い「呼ばれた人を話し手にする」を防ぐ材料（誰が誰を何と呼ぶか・その人だけの言い方）が、
確かな台詞から正しく集まり、判定の依頼文に必ず載ること。根拠: 実際の本の外れの分析（2027-01、docs/06 §3）。本文は自作。"""
import unittest

from backend.speakers import attrib, cast as C, doc as D, habits


def person(name, *aliases, **k):
    return {"name": name, "aliases": list(aliases), "note": "", "style": "", **k}


CAST = [person("ハヤト", "ハヤくん"), person("ミナ", "ねえさま"), person("ユイ"), person("端役・男性", extra=True)]
LINES = {
    "ハヤト": ["俺は行くぜ、ミナ", "ユイ、そこは頼むぜ", "俺がやる", "まかせとけ、俺に", "行くぜ", "もう行くぜ"],
    "ミナ": ["ハヤト、遅いわよ", "わたしは知らないわよ", "わたしの勝ちよ", "ユイ、ハヤトを見ていて", "もう寝るわよ、ハヤト"],
    "ユイ": ["ねえさま、ユイも行きます", "ハヤくんは優しいです", "ねえさま、これを", "ユイは平気です", "ユイはねえさまとハヤくんにお茶です", "ハヤくん、ねえさまが"],
}


class Habits(unittest.TestCase):
    def setUp(self):
        self.h = habits.collect(CAST, LINES)

    def test_who_calls_whom_what(self):
        self.assertIn(["ねえさま", "ミナ"], self.h["ユイ"]["calls"])
        self.assertIn(["ねえさま", "ユイ"], self.h["ミナ"]["called"])
        self.assertEqual(self.h["ミナ"]["calls"][0], ["ハヤト", "ハヤト"])

    def test_self_reference_by_pronoun_and_by_name(self):
        self.assertEqual(self.h["ハヤト"]["self"], ["俺"])
        self.assertEqual(self.h["ユイ"]["self"], ["ユイ"])

    def test_phrases_are_the_ones_others_do_not_say(self):
        self.assertTrue(any("ぜ" in x for x in self.h["ハヤト"]["phrases"]))
        self.assertTrue(any("わよ" in x for x in self.h["ミナ"]["phrases"]))
        self.assertFalse(any("ぜ" in x for p in ("ミナ", "ユイ") for x in self.h[p]["phrases"]))

    def test_a_name_two_people_share_is_nobodys_mark(self):
        cast = [person("ミナ", "先生"), person("ゲンゾウ", "先生"), person("ユイ")]
        h = habits.collect(cast, {"ユイ": ["先生、はい"] * 5, "ミナ": ["ええ"] * 5})
        self.assertEqual(h["ユイ"]["calls"], [])

    def test_the_style_reaches_every_listing_the_judges_read(self):
        """2027-01 まで、塊ごとの判定の一覧だけが話し方を捨て、話し方のための段が同じ依頼の繰り返しになっていた。"""
        cast = [dict(c) for c in CAST]
        rows = {f"q{i}": {"speaker": n, "conf": .95} for i, (n, _) in enumerate((n, t) for n, ts in LINES.items() for t in ts)}
        texts = dict(zip(rows, (t for ts in LINES.values() for t in ts)))
        self.assertEqual(C.add_fingerprints(cast, rows, texts), 3)
        task = D.chunk_task({"n": 1, "ids": ["q0001"], "ctx": "", "body": ""}, cast)
        for text in (task, C.listing(cast)):
            self.assertIn("「ねえさま」と呼ぶのはおもにユイ", text)

    def test_the_text_is_the_same_in_every_process(self):
        """続きの実行は依頼文が同じときだけ保存済みの答えを使える。集合の順序で並びが変わると全部やり直しになる（2027-01-02 に実測で発見）。"""
        import json
        import subprocess
        import sys
        code = ("import sys,json;sys.path.insert(0,'.');from backend.speakers import cast as C;c,l=json.loads(sys.argv[1]);"
                "print(json.dumps(C.fingerprints(c,l,{'ハヤト':['俺と僕','僕と俺']})))")
        got = {subprocess.run([sys.executable, "-c", code, json.dumps([CAST, LINES])], capture_output=True, text=True, check=True,
                              env={"PYTHONHASHSEED": str(seed)}).stdout for seed in range(4)}
        self.assertEqual(len(got), 1)

    def test_few_lines_give_nothing(self):
        self.assertIsNone(C.fingerprints(CAST, {"ユイ": ["はい", "いいえ"]})["ユイ"])

    def test_a_fingerprint_stored_before_still_reads(self):
        self.assertIn("俺", C.style_text({"first_person": ["俺"], "endings": ["だぜ"], "example": "x", "lines": 3}))


class FormatWords(unittest.TestCase):
    def test_a_word_of_the_format_is_not_a_person(self):
        self.assertEqual(attrib.group_answer("タブ", CAST), "UNKNOWN")
        self.assertEqual(attrib.group_answer("NEW:人物名", CAST), "UNKNOWN")
        self.assertEqual(attrib.group_answer("タブ", [person("タブ")]), "タブ")


if __name__ == "__main__":
    unittest.main()
