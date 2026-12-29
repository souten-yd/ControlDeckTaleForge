"""Robust reading of what a model answers (2026-12-20, Radiance on the game PC; evaluation 2026-12-19 sections E-F).
Purpose: three shapes seen in real answers must not turn a right answer into UNKNOWN or an empty cast change:
(a) the answer copies a whole line of the cast listing ("壮一君（別名: …）\\t0.98") instead of the name;
(b) a thinking call whose body is empty (it used up max_tokens thinking) is asked again once with the larger budget;
(c) the confidence is separated by blanks ("NEW:橋のほとりの人 0.75") or `|` instead of a tab.
Subject: backend/speakers/cast.py (clean_name, split_name_conf, resolve), attrib.py (parse_lines, _wide_judge), tracking.py,
llm.py (Caller), service.py (a resume may change `parallel`).
Basis: the answer shapes are the stored answers of the evaluation (~/ControlDeck-評価/話者判定/tf_cache_steamospc_radiance); the
fixture names come from public-domain Aozora works. No model is called."""
import threading
import unittest

from backend.speakers import attrib, cast as C, tracking
from backend.speakers.ai import AIResult
from backend.speakers.llm import Caller

ECHO = "壮一君（別名: おとうさんのむすこ、ぼく、壮一、壮一君／壮一、長男）"
CAST = [{"name": "壮一君", "aliases": ["ぼく", "壮一", "長男"], "note": "", "style": ""},
        {"name": "二十面相", "aliases": ["賊"], "note": "", "style": ""},
        {"name": "小林少年", "aliases": ["小林芳雄"], "note": "", "style": ""}]


class Names(unittest.TestCase):
    def test_conflicting_merge_component_does_not_swallow_other_people(self):
        people = C.parse_people("\n".join(f"P\t{name}\t-" for name in ["澪", "船長", "遥", "助手", "空", "空さん"]))
        rows = [{"n": 1, "P": people}]
        lines = ["澪\t0,1", "遥\t1,2", "助手\t2,3", "空\t[4],[5]"]
        for order in [lines, lines[::-1]]:
            result = C.merge(lambda *a, **kw: "\n".join(order), rows, rounds=1)
            self.assertEqual({p["name"] for p in result}, {"澪", "船長", "遥", "助手", "空"})
            self.assertEqual(C.resolve(result, "空さん"), "空")

    def test_automatic_merging_keeps_distinct_manual_ids(self):
        seeds = [{"id": "c1", "name": "東"}, {"id": "c2", "name": "東さん"}]
        result = C.merge(lambda *a, **kw: "東\t0,1", [], seeds=seeds)
        self.assertEqual([(p["name"], p["id"]) for p in result], [("東", "c1"), ("東さん", "c2")])
        result = C.merge(lambda *a, **kw: "東\t0,1", [], seeds=[{"name": "東"}, seeds[1]])
        self.assertEqual([(p["name"], p["id"]) for p in result], [("東さん", "c2")])

    def test_distinct_components_cannot_claim_the_same_name(self):
        names = ["空", "澪", "杏", "遥"]
        rows = [{"n": 1, "P": C.parse_people("\n".join(f"P\t{name}\t-" for name in names))}]
        for answer in ["空\t1,2", "空\t0,1\n空\t2,3", "船長\t0,1\n船長\t2,3"]:
            result = C.merge(lambda *a, **kw: answer, rows)
            self.assertEqual([p["name"] for p in result], names)

    def test_bad_indices_cannot_rename_or_merge_people(self):
        rows = [{"n": 1, "P": C.parse_people("P\t遥\t-\nP\t澪\t-")}]
        for idx in ("0,0", "0,1,99", "0歳、1人", "-1,0", "[0,1", "0,1]"):
            result = C.merge(lambda *a, **kw: "誤り\t" + idx, rows, rounds=1)
            self.assertEqual([p["name"] for p in result], ["遥", "澪"])

    def test_missing_person_separator_recovers_only_names_attested_in_the_target(self):
        chunk = dict(n=1, ids=["q0001"], ctx="前の章の海斗。", body="澪が船長を呼んだ。⟦q0001⟧「戻って」")
        answer = ("P澪<TAB>船長／- 説明<TAB>q0001 1\nP船長<TAB>澪<TAB>0\n"
                  "P海斗<TAB>-<TAB>1\nP見知らぬ人<TAB>-<TAB>1\nP澪<TAB>不足\n"
                  "P<TAB>水夫<TAB>船員<TAB>説明<TAB>1")
        call = caller(Scripted([answer]))
        row, = C.k1(call, None, [chunk], 1)
        self.assertEqual(row["P"], [
            dict(name="澪", aliases=[], desc="", spoke=True),
            dict(name="船長", aliases=[], desc="", spoke=False),
            dict(name="水夫", aliases=["船員"], desc="説明", spoke=True),
        ])

    def test_two_disguise_detections_must_agree_on_the_speaking_roles_and_reveal(self):
        people = C.parse_people("P\t駅の係員\t案内人\nP\t旅人\t-")
        d = C.parse_disguise("D\t案内人\t旅人\tq0001\tq0003")[0]
        rows = [{"n": 1, "ids": ["q0001", "q0003"], "P": people, "D": [d]}]
        match = dict(d, apparent="係員")
        self.assertEqual(C.separate_roles(rows, [(1, match)]), {("駅の係員", "旅人")})
        for candidates in ([], [(2, d)], [(1, dict(d, reveal="q0001"))], [(1, dict(d, true="友人"))]):
            self.assertFalse(C.separate_roles(rows, candidates))
        people.append(dict(people[0], name="別の係員"))
        self.assertFalse(C.separate_roles(rows, [(1, match)]))
        people.pop()
        people[0]["spoke"] = False
        self.assertFalse(C.separate_roles(rows, [(1, d)]))

    def test_alias_bridge_cannot_erase_a_protected_role_across_merge_rounds(self):
        people = C.parse_people("P\t駅の係員\t-\nP\t旅人\t-\nP\t案内人\t-")
        rows = [{"n": 1, "P": people}]
        answers = iter(["旅人\t0,1\n駅員\t0,2\n旅人\t2,1", "旅人\t0,1"])
        result = C.merge(lambda *a, **kw: next(answers), rows, separate={("駅の係員", "旅人")})
        self.assertEqual({p["name"] for p in result}, {"駅員", "旅人"})
        self.assertEqual(C.resolve(result, "案内人"), "駅員")
        self.assertEqual(C.resolve(result, "駅の係員"), "駅員")
        self.assertEqual(C.resolve(result, "旅人"), "旅人")

    def test_tabs_copied_literally_or_missing_before_a_japanese_name(self):
        self.assertEqual(attrib.parse_lines("q0001<TAB>蓮<TAB>1.0\nq0002琴 0.95\nq0003蓮<1.0"),
                         {"q0001": ("蓮", 1.), "q0002": ("琴", .95), "q0003": ("蓮", 1.)})

    def test_explicit_chorus_marker_after_the_names(self):
        self.assertEqual(attrib.parse_lines("q0001美緒と蓮 MULTI 1.0\nq0002 美緒と蓮 0.8"),
                         {"q0001": ("MULTI", 1.), "q0002": ("美緒と蓮", .8)})

    def test_shared_alias_does_not_depend_on_cast_order(self):
        people = [{"name": "東山", "aliases": ["先生", "西田"]}, {"name": "西田", "aliases": ["先生"]}]
        for order in (people, people[::-1]):
            self.assertEqual(C.resolve(order, "西田"), "西田")
            self.assertIsNone(C.resolve(order, "先生"))
            self.assertIsNone(C.resolve_loose(order, "先生"))

    def test_guide_does_not_reuse_a_pre_guide_response(self):
        from backend.speakers import prompts, hintbook
        repo = MemCalls()
        old = Caller(repo, Scripted(["旧"]), "o", "w", "r", use_hintbook=False)
        self.assertEqual(old("K1", prompts.K1, "本文"), "旧")
        fresh = caller(Scripted(["新"]), repo)
        self.assertEqual(fresh("K1", prompts.K1, "本文"), "新")
        self.assertEqual(fresh("K1", hintbook.original(prompts.K1), "本文"), "旧")
        self.assertEqual(fresh.cached_calls, 1)

    def test_a_copied_listing_line_is_cut_to_the_name_and_resolves(self):
        self.assertEqual(C.clean_name(ECHO), "壮一君")
        self.assertEqual(C.clean_name("- 二十面相（別名: 賊）怪人"), "二十面相")
        self.assertEqual(C.clean_name("小林少年"), "小林少年")
        self.assertEqual(C.clean_name("木下虎吉（コック）"), "木下虎吉（コック）")     # an ordinary bracket stays
        self.assertEqual(C.resolve(CAST, ECHO), "壮一君")
        self.assertEqual(C.resolve(CAST, "- 二十面相（別名: 賊）"), "二十面相")
        self.assertIsNone(C.resolve(CAST, "知らない人（別名: 誰か）"))

    def test_name_and_confidence_in_every_separator(self):
        self.assertEqual(C.split_name_conf(f"{ECHO}\t0.98"), ("壮一君", 0.98))
        self.assertEqual(C.split_name_conf("NEW:橋のほとりの人 0.75"), ("NEW:橋のほとりの人", 0.75))
        self.assertEqual(C.split_name_conf("小林少年 | 0.9"), ("小林少年", 0.9))
        self.assertEqual(C.split_name_conf("小林少年,1.7"), ("小林少年", 1.0))
        self.assertEqual(C.split_name_conf("ジョバンニ"), ("ジョバンニ", None))
        self.assertEqual(C.split_name_conf("二十面相 の手下 0.8"), ("二十面相 の手下", 0.8))
        self.assertEqual(C.split_name_conf(""), ("", None))

    def test_chunk_lines_with_blank_or_pipe_separators(self):
        got = attrib.parse_lines("q0170 | 生徒の一人 | 0.95\nq0171 NEW:橋のほとりの人 0.75\nq0172\t" + ECHO + "\t0.98\nq0173\t小林少年")
        self.assertEqual(got["q0170"], ("生徒の一人", 0.95))
        self.assertEqual(got["q0171"], ("NEW:橋のほとりの人", 0.75))
        self.assertEqual(got["q0172"], ("壮一君", 0.98))
        self.assertEqual(got["q0173"], ("小林少年", 0.5))

    def test_wide_judge_reads_a_copied_line_and_a_blank_separated_confidence(self):
        for answer, want in ((f"{ECHO}\t0.98", ("q1", "壮一君", 0.98)), ("NEW:橋のほとりの人 0.75", ("q1", "NEW:橋のほとりの人", 0.75)),
                             ("", ("q1", "UNKNOWN", 0.5)), ("小林少年", ("q1", "小林少年", 0.5))):
            doc = type("D", (), {"by_qid": {}})()
            import backend.speakers.doc as D
            orig = D.wide
            D.wide = lambda *a, **k: ("本文", "近く")
            try:
                self.assertEqual(attrib._wide_judge(lambda *a, **k: answer, doc, CAST, "q1", {}, "C5_wide0"), want)    # noqa: SLF001
            finally:
                D.wide = orig

    def test_tracking_lines_with_a_copied_listing_line(self):
        got = tracking._parse(f"参加者\t壮一君,二十面相\nq0001\t{ECHO}\nq0002 二十面相（別名: 賊）", CAST)    # noqa: SLF001
        self.assertEqual(got, {"q0001": "壮一君", "q0002": "二十面相"})

    def test_disguise_and_merge_names_are_cleaned(self):
        self.assertEqual(C.parse_disguise(f"D\t{ECHO}\t二十面相\tq0001\t-")[0]["apparent"], "壮一君")


class Scripted:
    """An AI that answers from a list and records the budget of each call."""
    def __init__(self, answers):
        self.answers, self.calls = list(answers), []

    def complete(self, messages, *, max_tokens, thinking=False, timeout_seconds=120):
        self.calls.append((max_tokens, thinking))
        return AIResult(text=self.answers.pop(0), provenance={"x": 1})


class MemCalls:
    def __init__(self):
        self.rows = {}

    def get_call(self, run, key):
        return self.rows.get(key)

    def put_call(self, owner, work, run, key, stage, label, response, *a):
        self.rows[key] = response


def caller(ai, repo=None):
    return Caller(repo or MemCalls(), ai, "o", "w", "r", stop=threading.Event(), backoff=0)


class EmptyThinking(unittest.TestCase):
    def test_empty_thinking_body_is_asked_again_once_with_thinking_off(self):
        ai = Scripted(["", "なし"])
        c = caller(ai)
        self.assertEqual(c("K3_disguise", "s", "u", max_tokens=5000, thinking=True), "なし")
        self.assertEqual(ai.calls, [(5000, True), (5000, False)])   # 2026-12-20: a larger budget was also all thinking
        self.assertEqual((c.new_calls, c.empty_retries), (1, 1))

    def test_still_empty_is_left_not_judged_after_exactly_one_more_call(self):
        ai = Scripted(["", "", "never"])
        self.assertEqual(caller(ai)("T_track_think", "s", "u", max_tokens=7000, thinking=True), "")
        self.assertEqual(len(ai.calls), 2)

    def test_no_second_call_without_thinking_or_when_answered(self):
        for kw, answers in (({"max_tokens": 60, "thinking": False}, [""]),
                            ({"max_tokens": 5000, "thinking": True}, ["なし"])):
            ai = Scripted(answers)
            caller(ai)("S", "s", "u", **kw)
            self.assertEqual(len(ai.calls), 1, kw)

    def test_the_answer_of_the_second_call_is_kept_for_a_resume_and_an_old_empty_one_is_asked_again(self):
        repo = MemCalls()
        ai = Scripted(["", "なし"])
        caller(ai, repo)("K3_disguise", "s", "u", max_tokens=5000, thinking=True)
        again = Scripted(["unused"])
        self.assertEqual(caller(again, repo)("K3_disguise", "s", "u", max_tokens=5000, thinking=True), "なし")
        self.assertEqual(again.calls, [])                     # cached: not asked again
        repo2 = MemCalls()
        for k in ("a",):
            repo2.rows = {}
        c = caller(Scripted(["x"]), repo2)
        import hashlib, json
        key = hashlib.sha256(json.dumps(["s", "u", 5000, True], ensure_ascii=False).encode()).hexdigest()
        repo2.rows[key] = ""                                  # an empty thinking answer kept by an older run
        self.assertEqual(c("K3_disguise", "s", "u", max_tokens=5000, thinking=True), "x")


if __name__ == "__main__":
    unittest.main()
