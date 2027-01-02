"""Speaker analysis on a short self-written story: what the pipeline stores, how a person's fixes behave, how merges and splits
are undone, what resuming does. Purpose: the rules in docs/06 §3-§4 (and AGENTS: a person's fix is never overwritten, local_only
is mandatory, nothing runs twice after a stop). The model is a script that knows the truth (tests/speaker_story.py); the accuracy
against a real work is tests/test_speaker_replay.py.
"""
import tempfile
import unittest
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import Settings
from backend.speakers.ai import AIError, AIUnavailable, HostAI
from backend.store import Store
from tests import speaker_story as S
from tests import flow_help


class Base(unittest.TestCase):
    def make(self, **kw):
        self.ai, self.script = S.fake(**kw)
        self.app = create_app(self.settings, Store(self.settings.db_path), ai=self.ai)
        self.sv = self.app.state.speakers
        self.sv.backoff = 0
        self.sv.wait_limit = 0.05      # an outage that never ends must fail fast in tests (the real limit is 6 hours)
        self.c = TestClient(self.app)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.settings = Settings(data_dir=Path(self.tmp.name))
        self.make()
        self.wid = self.import_work()

    def tearDown(self):
        self.tmp.cleanup()

    def import_work(self, text=S.TEXT):
        r = self.c.put("/api/works/import", params={"name": "s.txt", "rights_confirmed": "true"}, content=text.encode())
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()["id"]

    def base(self, wid=None):
        return f"/api/works/{wid or self.wid}/speakers"

    def analyse(self, wid=None, **cfg):
        r = flow_help.analyse(self.c, wid or self.wid, **{"tracking": True, **cfg})
        self.assertEqual(r.status_code, 202, r.text)
        flow_help.wait(self.app, wid or self.wid)
        return self.c.get(self.base(wid) + "/analysis").json()

    def lines(self, wid=None, **q):
        out = self.c.get(self.base(wid) + "/lines", params={"limit": 1000, **q}).json()["lines"]
        return {ln["qid"]: ln for ln in out}

    def cast(self, include_merged=False):
        r = self.c.get(self.base() + "/characters", params={"include_merged": include_merged}).json()["characters"]
        return {c["name"]: c for c in r}


class Analysis(Base):
    def test_finished_run_stores_speakers_personas_and_calls(self):
        st = self.analyse()
        self.assertEqual(st["state"], "succeeded")
        self.assertGreater(st["calls"], 10)
        self.assertEqual(set(st["per_stage"]) >= {"K1", "K3_merge", "D_scan", "T_track"}, True)
        L = self.lines()
        self.assertEqual(len(L), len(S.QUOTES))
        names = {q: l["speaker"]["name"] for q, l in L.items()}
        # 昴 / スバル / 那月昴 are one person
        subaru = {q for q, p in zip(sorted(L), S.QUOTES) if p[2] == "昴"}
        self.assertEqual({names[q] for q in subaru}, {"那月昴"})
        # the old man is the thief クロ (true speaker), with the appearance kept as persona
        old = [l for l in L.values() if l["persona"]]
        self.assertEqual({(l["speaker"]["name"], l["persona"]["name"]) for l in old}, {("クロ", "老人")})
        self.assertEqual(len(old), 2)
        self.assertTrue(all(l["evidence"] for l in old))
        self.assertTrue(all(l["reveal_utt"] for l in old))
        self.assertEqual(st["summary"]["provenance"], {"fake": True})

    def test_guide_reaches_the_model_by_stage_and_is_recorded(self):
        from backend.speakers import hintbook
        st = self.analyse()
        self.assertEqual(st["summary"]["hintbook"], hintbook.VERSION)
        self.assertEqual(st["config"]["hintbook"], hintbook.VERSION)
        systems = []
        for request in self.ai.calls:
            system, user = request["messages"]
            self.assertEqual((system["role"], user["role"]), ("system", "user"))
            self.assertEqual(system["content"].count("【話者判定ヒントブック】"), 1)
            self.assertNotIn("【話者判定ヒントブック】", user["content"])
            systems.append(system["content"])
        for task in ("K1", "K3_MERGE", "QL2_NEW", "D_SCAN", "T_TRACK"):
            self.assertTrue(any(s.endswith(hintbook.SUFFIXES[task]) for s in systems), task)

    def test_only_person_extraction_gets_the_disguise_record_format(self):
        from backend.speakers import hintbook, prompts
        from tools import render_hintbook
        note = hintbook.SECTIONS["roles"][1]
        self.assertIn(note, prompts.K1)
        self.assertEqual([task for task, suffix in hintbook.SUFFIXES.items() if note in suffix], ["K1"])
        self.assertNotIn(note, hintbook.original(prompts.K1))
        self.assertEqual(hintbook.SECTIONS.keys(), render_hintbook.EXAMPLES.keys())

    def test_conflicting_exchange_readings_need_review_even_when_vote_keeps_speaker(self):
        from backend.speakers import prompts
        original = self.ai.answer

        def answer(messages, thinking):
            result = original(messages, thinking)
            if thinking and messages[0]["content"] == prompts.T_TRACK:
                return (result.replace("q0015\t昴", "q0015\t灯")
                        .replace("q0014\tクロ", "q0014\t未登録")
                        .replace("q0003\t昴", "q0003\tスバル")
                        .replace("q0010\tクロ", "q0010\t灯"))
            return result

        self.ai.answer = answer
        status = self.analyse()
        self.assertEqual(status["summary"]["tracking"]["conflicts"], 1)
        lines = self.lines()
        self.assertEqual(lines["q0015"]["speaker"]["name"], "那月昴")
        self.assertEqual(lines["q0015"]["needs_attention"], "low_confidence")
        self.assertEqual(lines["q0015"]["confidence"], 0.85)
        self.assertIsNone(lines["q0003"]["needs_attention"])
        self.assertIsNone(lines["q0014"]["needs_attention"])

    def test_unsure_lines_become_attention_lowest_first(self):
        self.analyse()
        att = self.c.get(self.base() + "/attention").json()
        confs = [l["confidence"] for l in att["lines"]]
        self.assertEqual(confs, sorted(confs))
        self.assertLess(confs[0], 0.9)
        self.assertEqual(att["total"], len(att["lines"]))
        self.assertTrue(all(l["needs_attention"] in ("unknown", "low_confidence", "neighbor_of_correction") for l in att["lines"]))

    def test_evidence_not_in_the_book_drops_the_disguise(self):
        self.make(evidence="これは本文にない作り話の一文です")
        self.wid = self.import_work()
        st = self.analyse()
        self.assertEqual(st["state"], "succeeded")
        self.assertEqual(st["summary"]["disguise"]["evidence_rejected"] >= 1, True)
        self.assertFalse([l for l in self.lines().values() if l["persona"]])
        self.assertIn("老人", {l["speaker"]["name"] for l in self.lines().values()})   # left as the model first said

    def test_verified_disguise_evidence_cannot_be_reused_for_other_characters(self):
        from backend.speakers import prompts
        original = self.ai.answer
        judged = []

        def answer(messages, thinking):
            system = messages[0]["content"]
            if system == prompts.D_MERGE:
                return "灯\tクロ\t0\n老人\t灯\t0\n那月昴\tクロ\t0\n老人\tクロ\t0"
            if system.startswith(prompts.D_JUDGE[:20]):
                judged.append(system)
            return original(messages, thinking)

        self.ai.answer = answer
        result = self.analyse()
        self.assertEqual(result["summary"]["disguise"]["pair_rejected"], 3)
        self.assertEqual(len(judged), 1)
        lines = self.lines()
        self.assertEqual([q for q, row in lines.items() if row["persona"]], ["q0010", "q0012"])
        self.assertEqual(lines["q0002"]["speaker"]["name"], "灯")
        self.assertEqual(lines["q0010"]["speaker"]["name"], "クロ")

    def test_k3_record_moves_lines_in_range_and_d_overrules(self):
        self.make(k3_record=("老人", "クロ"), reveal=False)
        self.wid = self.import_work()
        self.analyse()
        old = [l for l in self.lines().values() if l["persona"]]
        self.assertEqual({(l["speaker"]["name"], l["persona"]["name"], l["source"]) for l in old}, {("クロ", "老人", "K3dis")})

    def test_a_second_model_that_never_starts_does_not_stop_the_run(self):
        from unittest import mock
        from backend.speakers import llm
        from backend.speakers.ai import AIUnavailable

        class Dead:
            model = "dead"

            def complete(self, *a, **k):
                raise AIUnavailable("does not start", code="http_503")
        self.ai.second = Dead()
        with mock.patch.object(llm, "SECOND_WAIT_LIMIT", 0):
            st = self.analyse(tracking=False)
        self.assertEqual((st["state"], st["summary"]["second_error"], st["summary"]["readers"]), ("succeeded", "http_503", 1))

    def test_a_second_model_makes_the_first_pass_and_the_chosen_one_reads_after_it(self):
        other = type(self.ai)(self.ai.answer)
        other.model, self.ai.second = "other", other
        st = self.analyse(tracking=False)
        self.assertEqual((st["state"], st["summary"]["readers"]), ("succeeded", 2))
        per = st["per_stage"]
        self.assertTrue({"C5_r0", "C8_C5_r0"} <= set(per))
        self.assertEqual(len(other.calls), sum(v["calls"] for s, v in per.items() if s.startswith("C5_")))
        self.assertFalse(any(c["thinking"] for c in other.calls))

    def test_tracking_off_skips_its_calls(self):
        st = self.analyse(tracking=False)
        self.assertNotIn("T_track", st["per_stage"])
        self.assertEqual(st["config"]["tracking"], False)

    def test_estimate_marks_what_is_measured(self):
        e = self.c.get(self.base() + "/analysis/estimate").json()
        by = {s["stage"]: s for s in e["stages"]}
        self.assertEqual(by["disguise"]["basis"], "evaluation_2026-12-18")
        self.assertIsNone(by["cast"]["seconds"])           # nothing measured yet: no invented number
        self.assertIsNone(e["seconds"])
        self.assertEqual(self.c.get(self.base() + "/analysis/estimate").json()["stages"][-1]["calls"], 0)
        self.analyse()
        e2 = self.c.get(self.base() + "/analysis/estimate").json()
        self.assertEqual({s["basis"] for s in e2["stages"] if s["calls"]} <= {"measured", "evaluation_2026-12-18"}, True)

    def test_unknown_work_and_owner_scope(self):
        self.assertEqual(self.c.get("/api/works/nope/speakers/analysis").status_code, 404)
        self.assertEqual(self.c.get("/api/works/nope/speakers/lines").status_code, 404)


class Resume(Base):
    def baseline_calls(self):
        self.analyse()
        return len(self.ai.calls)

    def test_outage_then_resume_repeats_no_call_and_gives_the_same_result(self):
        want = self.baseline_calls()
        want_lines = {q: (l["speaker"]["name"], l["persona"] and l["persona"]["name"]) for q, l in self.lines().items()}
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.settings = Settings(data_dir=Path(tmp.name))
        self.make(down_after=12)
        self.script.down = True
        self.wid = self.import_work()
        st = self.analyse()
        self.assertEqual(st["state"], "failed")
        self.assertTrue(st["can_resume"])
        self.assertIn("ai_unavailable", st["error"])
        done = st["calls"]
        self.assertGreater(done, 0)
        self.script.down = False
        run_id = st["run_id"]
        st2 = self.analyse()
        self.assertEqual(st2["run_id"], run_id)                 # the same run continued
        self.assertEqual(st2["state"], "succeeded")
        self.assertEqual(st2["calls"], want)                    # every call made exactly once in total
        got = {q: (l["speaker"]["name"], l["persona"] and l["persona"]["name"]) for q, l in self.lines().items()}
        self.assertEqual(got, want_lines)

    def test_a_resume_may_change_parallel_and_nothing_else_of_the_config(self):
        """Purpose: how many calls run at once is a speed knob (the model or the machine may change between a stop and a resume);
        the rest of the run's config, and the cached calls, stay."""
        self.make(down_after=12)
        self.script.down = True
        self.wid = self.import_work()
        st = self.analyse(parallel=2, tracking=False)
        self.assertEqual((st["state"], st["config"]["parallel"], st["config"]["tracking"]), ("failed", 2, False))
        self.script.down = False
        st2 = self.analyse(parallel=8, tracking=True)
        self.assertEqual(st2["run_id"], st["run_id"])
        self.assertEqual((st2["config"]["parallel"], st2["config"]["tracking"]), (8, False))   # tracking is not changed by a resume

    def test_status_tells_progress_and_that_a_stop_was_asked(self):
        """Purpose: the screen shows the remaining time and 「止める依頼を受けた」 from the server, not its own sums."""
        self.assertEqual(self.c.get(self.base() + "/analysis").json()["state"], "none")
        seen = {}
        inner = self.script.answer
        calls = {"n": 0}

        def watcher(messages, thinking):
            calls["n"] += 1
            if calls["n"] == 3:
                seen["running"] = self.c.get(self.base() + "/analysis").json()
            if calls["n"] == 5:
                seen["flow"] = self.c.post(f"/api/works/{self.wid}/flow/stop").json()
                seen["asked"] = self.c.get(self.base() + "/analysis").json()
            return inner(messages, thinking)
        self.ai.answer = watcher
        done = self.analyse()
        self.assertEqual((done["state"], done["stop_requested"]), ("interrupted", False))
        self.assertNotIn("progress", done)
        run = seen["running"]
        self.assertEqual((run["state"], run["stop_requested"]), ("running", False))
        self.assertEqual(set(run["progress"]), {"value", "rest_sec", "step", "steps"})
        self.assertTrue(0 <= run["progress"]["value"] < 1)
        self.assertTrue(seen["asked"]["stop_requested"])
        self.assertEqual((seen["flow"]["run"]["state"], seen["flow"]["run"]["step"]), ("stopping", "speakers"))

    def test_stop_keeps_what_is_cached(self):
        calls = {"n": 0}
        inner = self.script.answer

        def stopper(messages, thinking):
            calls["n"] += 1
            if calls["n"] == 5:
                self.app.state.flow.stop(self.wid)
            return inner(messages, thinking)
        self.ai.answer = stopper
        st = self.analyse()
        self.assertEqual(st["state"], "interrupted")
        self.assertTrue(st["can_resume"])
        self.ai.answer = inner
        st2 = self.analyse()
        self.assertEqual(st2["state"], "succeeded")

    def test_a_finished_text_is_not_analysed_again_unless_asked(self):
        self.analyse()
        n = len(self.ai.calls)
        st = self.analyse()
        self.assertEqual(st["state"], "succeeded")
        self.assertEqual(len(self.ai.calls), n)
        self.analyse(fresh=True)
        self.assertGreater(len(self.ai.calls), n)


class Fixes(Base):
    def setUp(self):
        super().setUp()
        self.analyse()
        self.L = self.lines()
        self.ids = {c["name"]: c["id"] for c in self.cast().values()}

    def fix(self, qid, speaker, **kw):
        r = self.c.put(self.base() + f"/lines/{self.L[qid]['utt_id']}", json={"speaker": speaker, **kw})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_a_fix_is_kept_by_reanalysis(self):
        q = "q0003"
        out = self.fix(q, self.ids["灯"])
        self.assertEqual(out["line"]["speaker"]["name"], "灯")
        self.assertTrue(out["line"]["human"])
        self.assertEqual(out["rebuild"]["lines"], 1)
        self.analyse(fresh=True)
        again = self.lines()
        self.assertEqual(again[q]["speaker"]["name"], "灯")
        self.assertTrue(again[q]["human"])
        self.assertEqual(again[q]["confidence"], 1.0)
        self.assertEqual(self.lines(human=True).keys(), {q})

    def test_neighbours_become_candidates_but_are_not_changed(self):
        before = {q: l["speaker"]["name"] for q, l in self.L.items()}
        out = self.fix("q0003", self.ids["灯"])
        after = self.lines()
        self.assertTrue(out["suspects"])
        for q, l in after.items():
            if q != "q0003":
                self.assertEqual(l["speaker"]["name"], before[q])      # nobody around was changed
        flagged = [q for q, l in after.items() if l["suspect_from"] == self.L["q0003"]["utt_id"]]
        self.assertTrue(flagged)
        self.assertTrue(all(after[q]["needs_attention"] for q in flagged))
        self.assertFalse(after["q0003"]["needs_attention"])

    def test_confirming_the_analysis_answer_marks_no_neighbours(self):
        """Purpose: 「AI の案のまま確定」 must not add work. Evaluation: the speaker stays the same -> nothing around is marked
        and the attention count only goes down (it went up before: 4 fixes left 15 of 15). Basis: docs/06 §3.3."""
        before = self.c.get(self.base() + "/attention").json()
        target = next(l for l in before["lines"])
        same = target["speaker"]["id"]
        out = self.fix(target["qid"], same)
        self.assertEqual((out["suspects"], out["suspect_quotes"]), ([], 0))
        after = self.c.get(self.base() + "/attention").json()
        self.assertEqual(after["quotes"], before["quotes"] - 1)
        self.assertFalse([q for q, l in self.lines().items() if l["suspect_from"]])
        # choosing the same person again over a person's own fix is also no news
        self.assertEqual(self.fix(target["qid"], same)["suspect_quotes"], 0)

    def test_a_changed_speaker_marks_neighbours_and_counts_them_in_quotes(self):
        out = self.fix("q0003", self.ids["灯"])
        flagged = {q for q, l in self.lines().items() if l["suspect_from"]}
        self.assertTrue(flagged)
        self.assertEqual(out["suspect_quotes"], len(flagged))

    def test_attention_is_counted_per_quote_not_per_utterance(self):
        """A quote cut into several utterances is one line to fix. Evaluation: totals in quotes equal the distinct qids."""
        for url in ("/attention", "/lines?attention=true"):
            r = self.c.get(self.base() + url).json()
            self.assertEqual(r["quotes"], len({l["qid"] for l in r["lines"]}))
            self.assertLessEqual(r["quotes"], r["total"])
        people = self.c.get(self.base() + "/characters").json()["characters"]
        self.assertEqual(sum(p["attention_quotes"] for p in people) + len({l["qid"] for l in self.lines().values()
                         if l["speaker"]["id"].startswith("_") and l["needs_attention"]}), self.c.get(self.base() + "/attention").json()["quotes"])

    def test_context_returns_narration_around_a_line_and_marks_the_target(self):
        """Purpose: 「文脈と一緒に見せる」. The pieces come in reading order, narration included, target marked once."""
        uid = self.L["q0003"]["utt_id"]
        r = self.c.get(self.base() + f"/lines/{uid}/context")
        self.assertEqual(r.status_code, 200, r.text)
        pieces = r.json()["pieces"]
        target = [p for p in pieces if p.get("target")]
        self.assertEqual([(p["kind"], p["text"]) for p in target], [("line", self.L["q0003"]["text"])])
        self.assertIn("narration", {p["kind"] for p in pieces})
        self.assertTrue(any(p["kind"] == "line" and not p["target"] for p in pieces))
        self.assertEqual(self.c.get(self.base() + "/lines/nope/context").status_code, 404)

    def test_series_of_a_work_and_analysis_state_on_the_shelf(self):
        self.assertEqual(self.c.get(f"/api/works/{self.wid}/series").json(), {"work_id": self.wid, "series_id": None, "series": None})
        sid = self.c.post("/api/series", json={"title": "灯台の町"}).json()["id"]
        self.c.put(f"/api/works/{self.wid}/series", json={"series_id": sid})
        got = self.c.get(f"/api/works/{self.wid}/series").json()
        self.assertEqual((got["series_id"], got["series"]["title"]), (sid, "灯台の町"))
        self.assertEqual(self.c.get("/api/works/nope/series").status_code, 404)
        want = self.c.get(self.base() + "/attention").json()["quotes"]
        for work in (self.c.get(f"/api/works/{self.wid}").json(), next(w for w in self.c.get("/api/works").json() if w["id"] == self.wid)):
            self.assertEqual(work["speakers"]["state"], "succeeded")
            self.assertEqual((work["speakers"]["attention"], work["speakers"]["stale"]), (want, False))

    def test_fix_adds_the_line_to_the_fingerprint_and_revert_gives_it_back(self):
        c0 = self.cast()["灯"]
        out = self.fix("q0003", self.ids["灯"])
        c1 = self.cast()["灯"]
        self.assertEqual(c1["fingerprint"]["example"], "ああ、すぐ行く")        # a fixed line is the example
        self.assertGreater(c1["human_lines"], c0["human_lines"])
        r = self.c.delete(self.base() + f"/lines/{self.L['q0003']['utt_id']}")
        self.assertEqual(r.status_code, 200, r.text)
        back = self.lines()["q0003"]
        self.assertFalse(back["human"])
        self.assertEqual(back["speaker"]["name"], "那月昴")
        self.assertTrue(back["needs_attention"])
        self.assertEqual(self.c.delete(self.base() + f"/lines/{self.L['q0003']['utt_id']}").status_code, 409)

    def test_fix_of_a_narration_utterance_or_unknown_person_is_refused(self):
        narr = [u for u in self.app.state.speakers._doc(self.wid)[0] if u["kind"] != "dialogue"][0]
        r = self.c.put(self.base() + f"/lines/{narr['id']}", json={"speaker": self.ids["灯"]})
        self.assertEqual(r.status_code, 404)
        r = self.c.put(self.base() + f"/lines/{self.L['q0003']['utt_id']}", json={"speaker": "zzz"})
        self.assertEqual(r.status_code, 404)

    def test_merge_and_split_are_reversible_and_report_the_cost(self):
        # the three spellings were merged by the analysis: members exist and can be split
        cast = self.cast(include_merged=True)
        member = cast["スバル"]
        self.assertEqual(member["merged_into"], cast["那月昴"]["id"])
        dry = self.c.post(self.base() + f"/characters/{member['id']}/split", params={"dry_run": True}).json()
        self.assertFalse(dry["applied"])
        self.assertEqual(dry["lines"], sum(1 for p in S.QUOTES if p[1] == "スバル"))
        self.assertEqual(self.cast(include_merged=True)["スバル"]["merged_into"], cast["那月昴"]["id"])   # nothing changed
        done = self.c.post(self.base() + f"/characters/{member['id']}/split").json()
        self.assertTrue(done["applied"])
        L = self.lines()
        moved = {q for q, l in L.items() if l["speaker"]["name"] == "スバル"}
        self.assertEqual(len(moved), dry["lines"])
        # merge them again: the same lines go back
        back = self.c.post(self.base() + "/characters/merge", json={"into": cast["那月昴"]["id"], "from": member["id"]}).json()
        self.assertEqual(back["lines"], dry["lines"])
        self.assertEqual({q for q, l in self.lines().items() if l["speaker"]["name"] == "那月昴"} >= moved, True)
        # a person cannot be merged into itself, and unknown ids are refused
        self.assertEqual(self.c.post(self.base() + "/characters/merge", json={"into": member["id"], "from": member["id"]}).status_code, 422)
        self.assertEqual(self.c.post(self.base() + "/characters/merge", json={"into": "x", "from": member["id"]}).status_code, 404)

    def test_rebuild_seconds_only_when_a_rate_was_measured(self):
        dry = self.c.post(self.base() + "/characters/merge", json={"into": self.ids["灯"], "from": self.ids["クロ"], "dry_run": True}).json()
        self.assertGreater(dry["lines"], 0)
        self.assertIsNone(dry["seconds"])
        self.sv.rate_fn = lambda wid: 2.0
        dry = self.c.post(self.base() + "/characters/merge", json={"into": self.ids["灯"], "from": self.ids["クロ"], "dry_run": True}).json()
        self.assertEqual(dry["seconds"], dry["lines"] * 2)

    def test_voice_policy_chooses_which_voice_reads_a_disguised_line(self):
        kuro = self.ids["クロ"]
        old = self.ids["老人"]
        L = self.lines()
        fake = [q for q, l in L.items() if l["persona"]]
        self.assertEqual({L[q]["voice_subject"] for q in fake}, {kuro})                    # default: the true voice
        dry = self.c.put(self.base() + f"/characters/{kuro}/voice-policy", json={"policy": "per_persona", "dry_run": True}).json()
        self.assertEqual(dry["lines"], len(fake))
        self.c.put(self.base() + f"/characters/{kuro}/voice-policy", json={"policy": "per_persona"})
        self.assertEqual({v["voice_subject"] for q, v in self.lines().items() if q in fake}, {old})
        self.c.put(self.base() + f"/characters/{kuro}/voice-policy", json={"policy": "appearance_then_identity"})
        L = self.lines()
        reveal = L[fake[0]]["reveal_utt"]
        order = {u["id"]: i for i, u in enumerate(self.sv._doc(self.wid)[0])}
        for q in fake:     # appearance before the reveal, the true person from it on
            want = old if order[L[q]["utt_id"]] < order[reveal] else kuro
            self.assertEqual(L[q]["voice_subject"], want)
        self.assertEqual(self.c.put(self.base() + f"/characters/{kuro}/voice-policy", json={"policy": "bogus"}).status_code, 422)
        plan = self.c.get(self.base() + "/voice-plan").json()
        self.assertIn("narrator", {s["id"] for s in plan["subjects"]} | {"narrator"})

    def test_a_person_added_by_hand_survives_reanalysis(self):
        c = self.c.post(self.base() + "/characters", json={"name": "店のねこ", "aliases": ["ミケ"]}).json()
        self.analyse(fresh=True)
        self.assertIn("店のねこ", self.cast())
        self.assertEqual(self.cast()["店のねこ"]["id"], c["id"])


class SeriesLedger(Base):
    def test_next_volume_starts_from_the_ledger(self):
        s = self.c.post("/api/series", json={"title": "灯台の町", "author": "架空 作者"}).json()
        self.c.put(f"/api/works/{self.wid}/series", json={"series_id": s["id"]})
        self.analyse()
        led = self.c.get(f"/api/series/{s['id']}/ledger").json()["characters"]
        by = {e["name"]: e for e in led}
        self.assertEqual(set(by) >= {"那月昴", "灯", "クロ"}, True)
        self.assertIn("スバル", by["那月昴"]["aliases"])
        self.assertIn("老人", by["クロ"]["personas"])
        self.assertTrue(by["那月昴"]["fingerprint"])
        # a person fixes a line: the fix goes to the ledger history
        L = self.lines()
        ids = {c["name"]: c["id"] for c in self.cast().values()}
        self.c.put(self.base() + f"/lines/{L['q0003']['utt_id']}", json={"speaker": ids["灯"]})
        self.c.post(self.base() + "/ledger/sync")
        led = {e["name"]: e for e in self.c.get(f"/api/series/{s['id']}/ledger").json()["characters"]}
        self.assertEqual(led["灯"]["corrections"], 1)
        # volume 2 (no 灯 in its text at first chunk would not matter): the ledger people enter the merge listing
        w2 = self.import_work(S.TEXT.replace("灯台の町", "灯台の町 二"))
        self.c.put(f"/api/works/{w2}/series", json={"series_id": s["id"]})
        self.script.seen.clear()
        self.analyse(w2)
        listing = next(u for u in self.script.seen if "[0]" in u)
        self.assertIn("灯", listing)
        self.assertEqual({c["name"] for c in self.c.get(self.base(w2) + "/characters").json()["characters"]} >= {"那月昴", "灯", "クロ"}, True)
        self.assertEqual(self.c.get("/api/series/none/ledger").status_code, 404)


class HostClient(unittest.TestCase):
    """The only way out to a model: Host ai.inference, always local_only with provenance."""

    def host(self, handler):
        return HostAI("http://host.test", lambda: "Bearer t", transport=httpx.MockTransport(handler))

    def test_request_is_local_only_with_provenance_and_nothing_else_is_sent_out(self):
        seen = {}

        def handler(request):
            seen["path"], seen["body"] = request.url.path, __import__("json").loads(request.content)
            seen["auth"] = request.headers["authorization"]
            return httpx.Response(200, json={"content": "x</think>答え", "capability": "text.generate",
                                             "execution_policy": "local_only", "provenance": {"model": "h"}})
        r = self.host(handler).complete([{"role": "user", "content": "a"}], max_tokens=99999, thinking=True, timeout_seconds=999)
        self.assertEqual(r.text, "答え")
        self.assertEqual(seen["path"], "/api/v1/addon-runtime/tale-forge/ai/complete")
        b = seen["body"]
        self.assertTrue(b["local_only"] and b["require_provenance"])
        self.assertEqual((b["capability"], b["temperature"], b["thinking"], b["max_tokens"], b["timeout_seconds"]),
                         ("text.generate", 0.0, True, 8192, 300))

    def test_answers_without_local_only_confirmation_or_provenance_are_refused(self):
        for body in ({"content": "a"}, {"content": "a", "execution_policy": "local_only"},
                     {"content": "a", "provenance": {"m": 1}}, {"content": "a", "execution_policy": "cloud", "provenance": {"m": 1}}):
            with self.assertRaises(AIError) as e:
                self.host(lambda req, b=body: httpx.Response(200, json=b)).complete([{"role": "user", "content": "a"}], max_tokens=5)
            self.assertEqual(e.exception.code, "local_only_not_confirmed")

    def test_busy_or_missing_host_is_retryable_not_fatal(self):
        with self.assertRaises(AIUnavailable):
            self.host(lambda req: httpx.Response(503)).complete([{"role": "user", "content": "a"}], max_tokens=5)
        with self.assertRaises(AIUnavailable) as e:
            HostAI().complete([{"role": "user", "content": "a"}], max_tokens=5)
        self.assertEqual(e.exception.code, "not_configured")
        with self.assertRaises(AIError) as e2:
            self.host(lambda req: httpx.Response(422)).complete([{"role": "user", "content": "a"}], max_tokens=5)
        self.assertFalse(e2.exception.retryable)


if __name__ == "__main__":
    unittest.main()
