"""People of a long book stay apart: names, guarded joins, aliases with one owner, who is offered for a scene, extras.
Purpose: a measured fault (2027-01-01): main characters were joined into one person at high confidence.
All names and sentences are self-written."""
import unittest

from backend import utterances as utt
from backend.speakers import cast as C, doc as D, roster as R


def person(name, *aliases, spoke=True, desc=""):
    return {"name": name, "aliases": list(aliases), "spoke": spoke, "desc": desc}


def rows(*chunks):
    return [{"n": i + 1, "P": list(c), "D": [], "ids": []} for i, c in enumerate(chunks)]


class Names(unittest.TestCase):
    def test_a_name_in_brackets_becomes_the_name_and_marks_are_dropped(self):
        self.assertEqual(R.split_name("俺（ハヤト）"), ("ハヤト", ["俺"]))
        self.assertEqual(R.split_name("ミナ（本名）")[0], "ミナ")
        self.assertEqual(R.split_name("ミナ／おミナ"), ("ミナ", ["おミナ"]))
        self.assertEqual(R.split_name("副官（ミナの副官）")[0], "ミナの副官")

    def test_rows_that_become_one_name_are_joined_within_the_chunk(self):
        got = R.tidy(rows([person("俺（ハヤト）", spoke=False), person("ハヤト", "ハヤ"), person("（＾＾）")]))[0]["P"]
        self.assertEqual([(p["name"], p["spoke"]) for p in got], [("ハヤト", True)])
        self.assertEqual(set(got[0]["aliases"]), {"俺", "ハヤ"})

    def test_named_through_somebody_is_not_that_person(self):
        self.assertTrue(R.related_only("ゲンゾウの妻", "ゲンゾウ"))
        self.assertTrue(R.related_only("ゲンゾウ", "ゲンゾウの妻"))
        self.assertFalse(R.related_only("ゲンゾウ", "ゲンゾウ殿"))


class Joins(unittest.TestCase):
    def setUp(self):
        self.rows = rows(*[[person("ミナ"), person("カナデ")]] * 3, [person("ハヤト・セガワ")], [person("ハヤト")],
                         [person("ミナ殿下")], [person("黒い騎士")], [person("トウマ")])
        self.guard = R.Guard(self.rows, "ミナとカナデは並んで歩いた。黒い騎士は兜を脱いだ。トウマだった。")

    def test_two_speakers_of_the_same_scenes_are_two_people(self):
        self.assertTrue(self.guard.apart("ミナ", "カナデ"))
        self.assertFalse(self.guard.apart("ミナ", "ミナ殿下"))

    def test_a_title_or_the_only_full_name_is_proof_enough(self):
        self.assertTrue(self.guard.sure("ミナ", "ミナ殿下"))
        self.assertTrue(self.guard.sure("ハヤト", "ハヤト・セガワ"))
        two = R.Guard(rows([person("ハヤト・セガワ")], [person("ハヤト・ミドウ")], [person("ハヤト")]))
        self.assertFalse(two.sure("ハヤト", "ハヤト・セガワ"))

    def merge(self, verdict):
        asked = []

        def call(stage, system, user, **_):
            if stage == "K3_verify":
                asked.append(user)
                return verdict
            no = {ln.split("] ")[1].split(" |")[0]: ln[1:ln.index("]")] for ln in user.splitlines() if ln.startswith("[")}
            if "トウマ" not in no or "黒い騎士" not in no:
                return ""
            return f"ミナ\t{no['ミナ']},{no['カナデ']}\nトウマ\t{no['トウマ']},{no['黒い騎士']}"
        cast = C.merge(call, self.rows, [], 2, guard=self.guard)
        return {c["name"]: {m["name"] for m in c["members"]} for c in cast}, asked

    def test_a_join_the_scenes_deny_is_refused_and_an_unsupported_one_is_asked(self):
        got, asked = self.merge("0\t同")
        self.assertIn("カナデ", got)
        self.assertIn("ミナ", got)
        self.assertEqual(len(asked), 1)
        self.assertNotIn("カナデ", asked[0].split("\n\n各組")[0].split("本文:")[0])
        self.assertEqual(sum(n in got for n in ("トウマ", "黒い騎士")), 1)

    def test_no_clear_answer_keeps_them_apart(self):
        for verdict in ("", "0\t別", "わかりません"):
            got, _ = self.merge(verdict)
            self.assertIn("トウマ", got)
            self.assertIn("黒い騎士", got)


class Aliases(unittest.TestCase):
    def test_an_alias_has_one_owner_or_none(self):
        rs = rows(*[[person("ミナ", "姫", "先生")]] * 4, *[[person("カナデ", "先生", "ミナ")]] * 4, [person("カナデ", "姫")])
        cast = [{"name": "ミナ", "aliases": ["姫", "先生", "ミナの妹"], "members": []},
                {"name": "カナデ", "aliases": ["姫", "先生", "ミナ"], "members": []}]
        R.clean_aliases(cast, R.Guard(rs))
        self.assertEqual([c["aliases"] for c in cast], [["姫"], []])

    def test_what_a_person_wrote_stays(self):
        cast = [{"name": "ミナ", "aliases": ["先生"], "members": []}]
        R.clean_aliases(cast, R.Guard(rows(*[[person("カナデ", "先生")]] * 4)), keep={"ミナ": ["先生"]})
        self.assertEqual(cast[0]["aliases"], ["先生"])


class Present(unittest.TestCase):
    def cast(self, n):
        return [{"name": f"人物{chr(0x4e00 + i)}役", "aliases": [], "weight": n - i, "chunks": [i]} for i in range(n)] + R.extras()

    def test_a_long_book_offers_the_people_of_the_scene(self):
        cast = self.cast(60)
        got = [c["name"] for c in R.present({"n": 50, "ctx": "", "body": cast[30]["name"] + "が来た。"}, cast)]
        self.assertEqual(set(got), {c["name"] for c in (*cast[:R.ALWAYS], cast[30], cast[50], *cast[60:])})

    def test_a_small_cast_is_given_whole(self):
        cast = self.cast(10)
        self.assertEqual(R.present({"ctx": "", "body": ""}, cast), cast)


class Thoughts(unittest.TestCase):
    def test_a_line_wholly_in_round_brackets_is_a_thought_with_a_speaker(self):
        text = "　朝だった。\n「おはよう」\n（眠い。まだ寝ていたい）\n「元気だね」\n　彼は笑った（少しだけ）。\n"
        book = {"text": text, "ruby": [], "chapters": [{"start": 0, "end": len(text), "title": ""}]}
        utts = utt.split_book(book)
        self.assertEqual([u["kind"] for u in utts if "眠い" in text[u["start"]:u["end"]]], ["thought"])
        self.assertNotIn("thought", [u["kind"] for u in utts if "少しだけ" in text[u["start"]:u["end"]]])
        doc = D.build(book, utts)
        self.assertEqual([q.thought for q in doc.quotes], [False, True, False])
        self.assertEqual(D.find_runs(doc, 2), [])       # an exchange does not pass through a thought


if __name__ == "__main__":
    unittest.main()
