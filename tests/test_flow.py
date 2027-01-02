"""The production flow (docs/08-production-flow.md): one request carries a book from "who speaks" to the M4B, any step
(and any part of the speaker analysis) can be done again, and the range (steps, chapters, people) can be chosen.

Purpose: the acceptance list of docs/08, one by one — redo -> stop -> go on -> done for every step and every part, with
the earlier result usable at each point; the run ends with nobody reading its state, survives a cut request and a
restart (one press, the range remembered); a speaker run over some chapters changes no line of the others; a voice
changed for one person reads only that person's lines again (counted at the fake worker); a 0.6.0 database opens and
stays openable by 0.6.0; several books share one line (order, head of the line, leaving) and one Host Job.
Found with a copy of real books (2027-01-02): a chapter whose speaker or voice changed still plays its last complete
reading (KeptReading); a range of chapters makes only the voices heard there and the whole book gets all of its voices
in one run (VoicesOfARange); the seconds of the analysis come from the newest finished run (SpeakerSeconds); the labels
kept for the shelf are never older than the last write (LabelsKept).
Evaluation: the real app with FakeSonicForge and a scripted model that knows the truth of the story
(tests/speaker_story.py, cut into three chapters here); a recording fake Host (httpx.MockTransport) for the Host Jobs.
Target: backend/flow.py, backend/speakers/service.py (prepare / execute / scope), backend/cv/auto.py (choose / execute),
backend/workspace.py (narrate / redo marks / M4B), backend/app.py (wiring, /api/activity).
Basis: docs/08, AGENTS.md (作業はサーバー側・Host の鍵を保存しない). NOT covered: a real Host, real models, the page.
The line tests were tests/test_speaker_line.py before the flow existed (the speaker line is now the flow's line).
Fixture text is self-written.
"""
import hashlib
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import httpx
import sqlalchemy as sa
from fastapi.testclient import TestClient

from backend import generate, jobs
from backend.app import create_app
from backend.config import Settings
from backend.delegation import DelegationError, FakeSonicForge
from backend.host import LineKey
from backend.speakers import pipeline
from backend.speakers.ai import AIError, FakeAI
from backend.store import Store
from tests import flow_help
from tests import speaker_story as S
from tests.test_cv_studio import profile_answer
from tests.test_host_wiring import BASE, FakeHost
from tests.test_server_side_jobs import BOOK, Base as Jobs, until

HEADS = ("　朝の港に", "　二人は骨董屋", "　その夜、地図")
TEXT = S.TEXT
for n, (head, title) in enumerate(zip(HEADS, ("港", "骨董屋", "夜"), strict=True)):
    name = f"第{'一二三'[n]}章　{title}"
    TEXT = TEXT.replace(head, f"\r\n{name}［＃「{name}」は中見出し］\r\n\r\n{head}")
# The calls the whole-book analysis of tests/speaker_story.py made in 0.6.0 (count, sha256 of every request in order),
# with and without tracking. Taken from the 0.6.0 code itself. They change only when a prompt or the order of the
# pipeline is changed on purpose: then take them again from the version before the change and say so in the commit.
CALLS_0_6_0 = {True: (28, "96399cbbb0942aaef4620c8d5795d7820c33c4bb555b87dae4b6a65245322778"),
               False: (22, "c5720c58c379f25cc969a5868a23f05dfd348a2145175089d31153ac4e726ba6")}

class Sonic(FakeSonicForge):
    """FakeSonicForge with a hook before every call (to stop a run at a known point, or to hold it)."""

    hook = None

    def call(self, addon, kind, contribution, body, **kw):
        if self.hook:
            self.hook(contribution, body)
        return super().call(addon, kind, contribution, body, **kw)


class Base(unittest.TestCase):
    text = TEXT

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(lambda: [t.join(5) for t in threading.enumerate() if t.name.startswith("taleforge-")])
        self.settings = Settings(data_dir=Path(self.tmp.name), fake_sonic=True, narrator_voice_id="voice:narrator")
        self.fake, self.script, self.on_ai = Sonic(), S.Script(), None
        self.boot()
        self.wid = self.book()

    def boot(self):
        """Also "the server restarted": a new app over the same data directory."""
        self.ai = FakeAI(self.answer)
        self.app = create_app(self.settings, Store(self.settings.db_path), self.fake, ai=self.ai)
        self.flow, self.ws, self.sv, self.cv = (getattr(self.app.state, k) for k in ("flow", "workspace", "speakers", "cv"))
        self.sv.backoff, self.sv.wait_limit = 0, 0.05
        self.c = TestClient(self.app)

    def answer(self, messages, thinking):
        if self.on_ai:
            self.on_ai()
        try:
            return self.script.answer(messages, thinking)
        except AssertionError:              # not a prompt of the speaker analysis: the voice profile of auto cast
            return profile_answer()

    def book(self, text=None, name="s.txt"):
        r = self.c.put("/api/works/import", params={"name": name, "rights_confirmed": "true"}, content=(text or self.text).encode())
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()["id"]

    def path(self, wid=None):
        return f"/api/works/{wid or self.wid}"

    def state(self, wid=None):
        r = self.c.get(self.path(wid) + "/flow")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def steps(self, wid=None):
        return {s["id"]: s["state"] for s in self.state(wid)["steps"]}

    def start(self, wid=None, **rng):
        r = self.c.post(self.path(wid) + "/flow", json=rng)
        self.assertEqual(r.status_code, 202, r.text)
        return r.json()

    def run_flow(self, wid=None, **rng):
        self.start(wid, **rng)
        self.flow.wait(wid or self.wid)
        return self.state(wid)

    def resume(self, wid=None):
        self.assertEqual(self.c.post(self.path(wid) + "/flow/resume").status_code, 202)
        self.flow.wait(wid or self.wid)
        return self.state(wid)

    def plan(self, wid=None, **rng):
        r = self.c.post(self.path(wid) + "/flow/plan", json=rng)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def labels(self, wid=None):
        return {lb["utt_id"]: lb for lb in self.sv.repo.labels(wid or self.wid)}

    def cast(self, wid=None):
        rows = self.c.get(self.path(wid) + "/speakers/cast-voices").json()["characters"]
        return {r["name"]: r for r in rows}

    def voice_of(self, name):
        cv = self.cast()[name]["cv"]
        return cv and cv["id"]

    def designed(self, name):
        d = self.c.post("/api/cv/drafts", json={"method": "description", "description": "30歳の女性。落ち着いた低めの声。"}).json()
        self.cv.wait(d["id"])
        r = self.c.post(f"/api/cv/drafts/{d['id']}/save", json={"name": name})
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    def choose(self, name, cv):
        cid = self.cast()[name]["id"]
        r = self.c.put(self.path() + f"/speakers/characters/{cid}/voice", json={"cv_id": cv["id"]})
        self.assertEqual(r.status_code, 200, r.text)

    def sent(self, since=0):
        """(voice, text) of every line the fake worker was asked to read, from call number `since` on."""
        return [(i["input"]["voice_id"], i["input"]["text"]) for c in self.fake.calls[since:]
                if c["contribution"] == "sonic.generate.batch" for i in c["body"]["items"]]

    def casts(self, since=0):
        return [c for c in self.fake.calls[since:] if c["contribution"] == "sonic.voice.cast" and c["body"].get("stage") == "cast"]

    def chapters(self, wid=None):
        """Indexes of the chapters that have lines to judge."""
        return [c["index"] for c in self.state(wid)["chapters"] if c["lines"]]

    def stop_at(self, n, contribution=None):
        """Ask the flow to stop when the n-th call from now arrives (of the model, or of the named SonicForge tool)."""
        seen = []

        def hit(*args):
            if contribution is None or (args and args[0] == contribution and (contribution != "sonic.voice.cast" or args[1].get("stage") == "cast")):
                seen.append(1)
                if len(seen) == n:
                    self.flow.stop(self.wid)
        if contribution is None:
            self.on_ai = hit
        else:
            self.fake.hook = hit

    def no_stop(self):
        self.on_ai = self.fake.hook = None


class Whole(Base):
    def test_one_request_carries_the_book_to_the_m4b_with_nobody_reading_its_state(self):
        plan = self.plan()
        self.assertEqual([(s["id"], s["action"]) for s in plan["steps"]],
                         [("speakers", "run"), ("voices", "run"), ("narration", "run"), ("export", "run")])
        self.assertEqual((plan["blocked"], plan["keeps"]), (None, {"human_lines": 0, "chosen_voices": 0, "audio": 0}))
        # the plan asked nobody and wrote nothing
        self.assertEqual((self.ai.calls, self.fake.calls, self.state()["run"]), ([], [], None))
        self.assertEqual(self.state()["next"]["reason"], "start")
        self.assertEqual(self.c.post(self.path() + "/flow", json={}).status_code, 202)
        self.flow.wait(self.wid)                        # nothing read the state in between
        st = self.state()
        self.assertEqual({s["id"]: s["state"] for s in st["steps"]}, dict.fromkeys(("speakers", "voices", "narration", "export"), "done"))
        self.assertEqual((st["run"], st["next"]), (None, {"range": None, "reason": "done"}))
        self.assertEqual({c["speakers"] for c in st["chapters"] if c["lines"]}, {"done"})
        self.assertEqual({c["narration"] for c in st["chapters"] if c["utterances"]}, {"done"})
        self.assertEqual(self.c.get(self.path() + "/m4b").content[4:8], b"ftyp")
        self.assertTrue(all(p["auto"] for p in self.cast().values() if p["cv"]))
        self.assertEqual(self.c.get("/api/activity").json()["items"], [])
        self.assertEqual(self.plan()["notes"], ["nothing_to_do"])
        # asking again does nothing again
        calls = len(self.ai.calls), len(self.fake.calls)
        self.run_flow()
        self.assertEqual((len(self.ai.calls), len(self.fake.calls)), calls)

    def test_the_whole_book_without_redo_asks_exactly_what_0_6_0_asked(self):
        """Purpose: the chapter range was added to the analysis; a run over the whole book must not notice it."""
        for tracking, want in CALLS_0_6_0.items():
            self.script = S.Script()
            self.boot()
            wid = self.book(S.TEXT)
            self.run_flow(wid, **{"from": "speakers", "to": "speakers", "options": {"tracking": tracking}})
            h = hashlib.sha256()
            for call in self.ai.calls:
                h.update(json.dumps(call, ensure_ascii=False, sort_keys=True, default=str).encode())
            self.assertEqual((len(self.ai.calls), h.hexdigest()), want, f"tracking={tracking}")

    def test_the_range_ends_where_it_was_told_to_and_the_next_press_goes_on(self):
        st = self.run_flow(to="voices")
        self.assertEqual(self.steps(), {"speakers": "done", "voices": "done", "narration": "todo", "export": "todo"})
        self.assertEqual(self.sent(), [])
        self.assertEqual((st["run"], st["next"]["reason"], st["next"]["range"]["from"]), (None, "continue", "narration"))
        first = self.run_flow(**{"from": "narration", "chapters": "preview"})
        done = [c["index"] for c in first["chapters"] if c["narration"] == "done"]
        self.assertTrue(done and len(done) < len([c for c in first["chapters"] if c["utterances"]]))
        self.assertEqual(self.steps()["narration"], "partial")
        self.assertEqual(self.steps()["export"], "done")        # an M4B of the chapters there are
        st = self.run_flow(**st["next"]["range"])
        self.assertEqual((self.steps()["narration"], self.steps()["export"], st["next"]["reason"]), ("done", "done", "done"))

    def test_the_plan_names_what_stands_in_the_way_and_the_shelf_gets_every_flow_in_one_reading(self):
        self.assertEqual(self.plan(**{"from": "export"})["blocked"], "nothing_to_export")
        self.assertEqual(self.plan(**{"from": "voices", "to": "voices"})["blocked"], "needs_speakers")
        one = self.chapters()[0]
        plan = self.plan(**{"from": "narration", "chapters": [one]})
        self.assertEqual((plan["blocked"], {"narrator_only", "partial_export"} <= set(plan["notes"])), (None, True))
        self.assertEqual((plan["changes"]["audio"], plan["keeps"]["audio"]), (1, 0))      # chapters
        self.run_flow()
        plan = self.plan()
        self.assertEqual((plan["blocked"], plan["notes"]), ("nothing_to_do", ["nothing_to_do"]))
        self.assertEqual(plan["keeps"]["audio"], len([c for c in self.state()["chapters"] if c["utterances"]]))
        other = self.book(BOOK, "other.txt")
        shelf = {w["id"]: w["flow"] for w in self.c.get("/api/works").json()}
        for wid in (self.wid, other):
            st = self.state(wid)
            self.assertEqual(shelf[wid], {k: st[k] for k in ("steps", "run", "next")})
        self.assertEqual((shelf[self.wid]["next"]["reason"], shelf[other]["next"]["reason"]), ("done", "start"))

    def test_a_request_cut_off_after_it_arrived_still_reaches_the_end(self):
        Jobs.cut_off(self, "POST", self.path() + "/flow", b"{}", headers=[(b"content-type", b"application/json")])
        until(self, lambda: self.state()["run"] is None and self.steps()["export"] == "done")

    def test_what_cannot_be_carried_out_is_refused_and_changes_nothing(self):
        bad = [{"from": "narration", "to": "speakers"}, {"from": "nope"}, {"mode": "again"}, {"chapters": [99]}, {"chapters": []},
               {"from": "voices", "mode": "redo", "part": "cast"}, {"part": "style"}, {"mode": "redo", "part": "tracking"},
               {"people": ["c1"]}, {"from": "voices", "people": []}, {"options": {"batch_size": 0}}, {"options": {"parallel": "2"}}]
        for body in bad:
            for url in ("/flow", "/flow/plan"):
                r = self.c.post(self.path() + url, json=body)
                self.assertEqual((r.status_code, r.json()["detail"]["code"] if r.status_code == 422 and "code" in r.json()["detail"] else "invalid_request"),
                                 (422, "invalid_request"), body)
        self.assertEqual(self.c.get("/api/works/nope/flow").status_code, 404)
        self.assertEqual(self.c.post("/api/works/nope/flow", json={}).status_code, 404)
        r = self.c.post(self.path() + "/flow/resume")
        self.assertEqual((r.status_code, r.json()["detail"]["code"]), (409, "nothing_to_resume"))
        self.assertEqual((self.state()["run"], self.ai.calls), (None, []))

    def test_a_step_that_fails_stops_the_flow_with_its_reason_and_one_press_goes_on(self):
        self.run_flow(to="voices")
        self.fake.unavailable = True
        st = self.run_flow(**{"from": "narration"})
        self.assertEqual((st["run"]["state"], st["run"]["step"], st["run"]["error"]), ("failed", "narration", {"code": "not_configured"}))
        self.assertEqual((self.steps()["narration"], self.steps()["export"], st["next"]["reason"]), ("failed", "todo", "resume"))
        item = self.c.get("/api/activity").json()["items"]
        self.assertEqual([(i["kind"], i["state"], i["step"]) for i in item], [("flow", "failed", "narration")])   # one item, not three
        self.fake.unavailable = False
        st = self.resume()
        self.assertEqual((st["run"], self.steps()["export"]), (None, "done"))

    def test_a_stopped_run_can_be_dropped_and_what_it_made_stays(self):
        self.stop_at(2, "sonic.generate.batch")
        st = self.run_flow(options={"batch_size": 2})
        self.no_stop()
        self.assertEqual((st["run"]["state"], st["run"]["step"], st["run"]["range"]["to"]), ("paused", "narration", "export"))
        made, labels = len(self.sent()), self.labels()
        self.assertGreater(made, 0)
        st = self.c.delete(self.path() + "/flow").json()
        self.assertEqual((st["run"], st["next"]["reason"]), (None, "continue"))
        self.assertEqual(self.labels(), labels)
        self.run_flow(**st["next"]["range"])
        total = sum(c["utterances"] for c in self.state()["chapters"])
        self.assertEqual(len(self.sent()), total)               # what was read before the stop was not read again

    def test_while_a_book_is_worked_on_a_second_start_is_refused_and_the_plan_says_so(self):
        gate, reached = threading.Event(), threading.Event()
        self.addCleanup(gate.set)
        self.on_ai = lambda: (reached.set(), gate.wait(10))
        st = self.start()
        self.assertEqual(st["run"]["state"], "running")
        self.assertTrue(reached.wait(5))
        st = self.state()
        self.assertEqual((st["run"]["step"], st["run"]["part"], self.steps()["speakers"]), ("speakers", "cast", "running"))
        self.assertEqual(st["steps"][0]["parts"][0], {"id": "cast", "state": "running"})
        r = self.c.post(self.path() + "/flow", json={"from": "narration"})
        self.assertEqual((r.status_code, r.json()["detail"]["code"]), (409, "busy"))
        self.assertEqual(self.plan()["blocked"], "busy")
        self.assertEqual(self.c.delete(self.path() + "/flow").status_code, 409)
        self.assertEqual(self.c.put(self.path() + "/narration", json={"use_cast": False}).status_code, 409)
        self.assertEqual(self.c.delete(self.path()).status_code, 409)
        self.assertEqual(self.c.post(self.path() + "/flow/stop").json()["run"]["state"], "stopping")
        self.on_ai = None
        gate.set()
        self.flow.wait(self.wid)
        self.assertEqual(self.state()["run"]["state"], "paused")


class RedoSpeakers(Base):
    def setUp(self):
        super().setUp()
        self.run_flow(to="speakers")
        self.first = self.sv.status(self.wid)
        quotes = self.sv._doc(self.wid)[1].quotes
        self.fixed = quotes[3].utt_ids[0]               # a line a person decided: 灯 instead of what the model said
        akari = self.cast()["灯"]["id"]
        self.assertEqual(self.c.put(self.path() + f"/speakers/lines/{self.fixed}", json={"speaker": akari}).status_code, 200)

    def judged(self):
        """Who speaks each line, by name (a whole-book redo numbers the people anew; the voices follow the names)."""
        names = {row["id"]: name for name, row in self.cast().items()}
        return {k: (names.get(lb["speaker"], lb["speaker"]), names.get(lb["persona"], lb["persona"]), lb["human"])
                for k, lb in self.labels().items()}

    def new_calls(self):
        """Parts in which the newest run really asked the model."""
        return {pipeline.part_of(s) for s in self.sv.status(self.wid)["per_stage"]}

    def test_every_part_can_be_done_again_stopped_and_gone_on_with(self):
        for part in ("cast", "attribution", "style", "disguise"):
            with self.subTest(part=part):
                before, run = self.judged(), self.sv.status(self.wid)["run_id"]
                plan = self.plan(**{"from": "speakers", "to": "speakers", "mode": "redo", "part": part})
                self.assertEqual((plan["steps"][0]["action"], plan["keeps"]["human_lines"]), ("run", 1))
                # done again in one go: how many calls this part and the later ones need
                n = len(self.ai.calls)
                st = self.run_flow(**{"from": "speakers", "to": "speakers", "mode": "redo", "part": part})
                need = len(self.ai.calls) - n
                self.assertEqual((st["run"], self.judged()), (None, before))
                order = pipeline.PARTS.index(part)
                self.assertTrue(all(pipeline.PARTS.index(p) >= order for p in self.new_calls()), self.new_calls())
                self.assertEqual(need == self.first["calls"], part == "cast")
                if need < 2:
                    continue                                    # nothing to stop in the middle of
                # done again, stopped in the middle
                n = len(self.ai.calls)
                self.stop_at(2)
                st = self.run_flow(**{"from": "speakers", "to": "speakers", "mode": "redo", "part": part})
                self.no_stop()
                self.assertEqual((st["run"]["state"], st["run"]["step"], st["run"]["range"]["part"]), ("paused", "speakers", part))
                self.assertEqual((st["next"]["reason"], self.steps()["speakers"]), ("resume", "paused"))
                self.assertEqual(self.judged(), before)         # the earlier judgement is still the book's judgement
                st = self.resume()
                self.assertEqual((st["run"], self.steps()["speakers"], self.judged()), (None, "done", before))
                self.assertEqual(len(self.ai.calls) - n, need)  # nothing was asked twice
                self.assertTrue(self.labels()[self.fixed]["human"])
                self.assertNotEqual(self.sv.status(self.wid)["run_id"], run)

    def test_a_fix_by_a_person_survives_and_is_used(self):
        self.assertEqual(self.labels()[self.fixed]["speaker"], self.cast()["灯"]["id"])
        self.run_flow(**{"from": "speakers", "to": "speakers", "mode": "redo"})
        lb = self.labels()[self.fixed]
        self.assertEqual((lb["speaker"], lb["human"]), (self.cast()["灯"]["id"], True))

    def test_a_changed_guide_asks_the_earlier_parts_again_and_the_plan_says_so(self):
        from backend.speakers import hintbook
        with mock.patch.object(hintbook, "VERSION", hintbook.VERSION + "-next"):
            plan = self.plan(**{"from": "speakers", "to": "speakers", "mode": "redo", "part": "style"})
            self.assertIn("earlier_parts_asked_again", plan["notes"])


class ChapterRange(Base):
    def rows(self, chapters):
        """The stored judgement of the lines of these chapters (everything the table holds)."""
        utts = {u["id"] for i in chapters for u in self.ws._plan(self.wid)["per"][i]}
        return {k: v for k, v in self.labels().items() if k in utts}

    def test_some_chapters_first_then_the_rest_and_no_line_outside_the_range_changes(self):
        one, two, three = self.chapters()
        plan = self.plan(**{"to": "speakers", "chapters": [two]})
        self.assertEqual((plan["steps"][0]["action"], plan["steps"][0]["count"]), ("run", 1))
        st = self.run_flow(**{"to": "speakers", "chapters": [two]})
        self.assertEqual([c["speakers"] for c in st["chapters"] if c["lines"]], ["none", "done", "none"])
        self.assertEqual((self.steps()["speakers"], st["next"]["reason"]), ("partial", "continue"))
        self.assertEqual(set(self.labels()), set(self.rows([two])))       # only the chosen chapter has a judgement
        self.assertTrue(self.rows([two]))
        # a person fixes one line there; the people are known from the whole book
        people = {name: row["id"] for name, row in self.cast().items()}
        self.assertTrue({"灯", "クロ"} <= set(people))
        fixed = sorted(self.rows([two]))[0]
        self.assertEqual(self.c.put(self.path() + f"/speakers/lines/{fixed}", json={"speaker": people["灯"]}).status_code, 200)
        kept = self.rows([two])
        # the rest: the chapter already judged is not read again
        n = len(self.ai.calls)
        st = self.run_flow(to="speakers")
        self.assertEqual({c["speakers"] for c in st["chapters"] if c["lines"]}, {"done"})
        self.assertEqual(self.rows([two]), kept)
        self.assertGreater(len(self.ai.calls), n)
        self.assertEqual({name: row["id"] for name, row in self.cast().items() if name in people}, people)   # the same people, the same ids
        # one chapter again: the others keep every row, and the fix stays
        own = sorted(self.rows([three]))[0]
        self.assertEqual(self.c.put(self.path() + f"/speakers/lines/{own}", json={"speaker": people["灯"]}).status_code, 200)
        before = self.rows([one, two])
        st = self.run_flow(**{"to": "speakers", "mode": "redo", "chapters": [three]})
        self.assertEqual((st["run"], self.rows([one, two])), (None, before))
        self.assertEqual((self.labels()[own]["speaker"], self.labels()[own]["human"]), (people["灯"], True))
        self.assertEqual(self.steps()["speakers"], "done")
        self.assertEqual(self.plan(**{"to": "speakers", "mode": "redo", "chapters": [one]})["keeps"]["human_lines"], 2)

    def test_narration_of_chosen_chapters_reads_only_those(self):
        self.run_flow(to="voices")
        chapters = [c for c in self.state()["chapters"] if c["utterances"]]
        pick = chapters[-1]
        st = self.run_flow(**{"from": "narration", "to": "narration", "chapters": [pick["index"]]})
        self.assertEqual(len(self.sent()), pick["utterances"])
        self.assertEqual([c["narration"] for c in st["chapters"] if c["utterances"]], ["none"] * (len(chapters) - 1) + ["done"])


# so much between the chapters that the book is read in several chunks
LONG = TEXT.replace("\r\n第二章", "\r\n" + "　波は静かに寄せては返していた。\r\n" * 600 + "\r\n第二章", 1) \
           .replace("\r\n第三章", "\r\n" + "　風は港の上を渡っていった。\r\n" * 600 + "\r\n第三章", 1)


class Trial(Base):
    """"Try the opening" of a book nobody has judged: it must not wait for the whole book."""
    text = LONG

    def asked(self, since=0, system=None):
        return [c["messages"] for c in self.ai.calls[since:] if system is None or c["messages"][0]["content"] == system]

    def test_the_opening_of_an_unjudged_book_is_judged_alone_and_the_whole_book_follows_the_usual_way(self):
        from backend.speakers import doc as D, prompts as P
        chunks = len(D.chunks(self.sv._doc(self.wid)[1]))
        self.assertGreaterEqual(chunks, 3)
        plan = self.plan(chapters="preview")
        self.assertIn("trial_speakers", plan["notes"])
        st = self.run_flow(chapters="preview")
        self.assertEqual(st["run"], None)
        with_lines = [c for c in st["chapters"] if c["lines"]]
        self.assertEqual([c["speakers"] for c in with_lines], ["trial", "none", "none"])
        self.assertEqual(len(self.asked(system=P.K1)), 1)       # the people were looked for in the opening only
        self.assertEqual((self.steps()["speakers"], st["steps"][0]["done"]), ("partial", 0))   # a trial is not a judgement
        self.assertEqual(with_lines[0]["narration"], "done")
        self.assertEqual((st["next"]["reason"], st["next"]["range"]["from"], st["next"]["range"]["chapters"]), ("continue", "speakers", "all"))
        first = self.labels()
        self.assertTrue(first)
        # asked again, the opening is not judged twice
        n = len(self.ai.calls)
        self.run_flow(chapters="preview")
        self.assertEqual(len(self.ai.calls), n)
        self.assertNotIn("trial_speakers", self.plan(chapters="preview")["notes"])
        # the whole book: the usual run, from its beginning
        read = len(self.sent())
        st = self.run_flow(**st["next"]["range"])
        self.assertEqual((st["run"], {c["speakers"] for c in st["chapters"] if c["lines"]}), (None, {"done"}))
        self.assertEqual(self.steps(), dict.fromkeys(("speakers", "voices", "narration", "export"), "done"))
        later = self.asked(n)
        judged = {k: (v["surface"], v["human"]) for k, v in self.labels().items()}
        # the same book judged in one go, with no trial before it
        self.script, trial_calls = S.Script(), self.ai.calls[:n]
        self.boot()
        other = self.book()
        self.run_flow(other, to="speakers")
        usual = [c["messages"] for c in self.ai.calls]
        speaker_calls = [m for m in later if not m[0]["content"].startswith("日本語の朗読")]     # (not the voice profiles)
        self.assertTrue(all(m in usual for m in speaker_calls))  # every request is one the usual run makes
        reused = [m for m in usual if m in [c["messages"] for c in trial_calls]]
        self.assertTrue(reused)                                 # and the ones the trial had made were answered from it
        self.assertEqual(len(speaker_calls), len(usual) - len(reused))
        self.assertEqual({k: (v["surface"], v["human"]) for k, v in self.labels(other).items()}, judged)
        self.assertGreater(read, 0)

    def test_a_book_that_is_judged_keeps_its_judgement_when_the_opening_is_asked_for(self):
        self.run_flow(to="speakers")
        n, labels = len(self.ai.calls), self.labels()
        plan = self.plan(chapters="preview")
        self.assertEqual((plan["steps"][0]["action"], "trial_speakers" in plan["notes"]), ("skip", False))
        self.run_flow(chapters="preview", to="narration")
        self.assertEqual((len(self.ai.calls) - len([c for c in self.ai.calls[n:] if c["messages"][0]["content"].startswith("日本語の朗読")]), self.labels()), (n, labels))


class MergedChapters(Base):
    def test_a_stopped_run_and_the_audio_follow_the_chapters_when_one_is_joined(self):
        """Purpose: a run names its chapters by number, and so do the chapter files; joining two chapters renumbers
        the ones after them. Going on must read the chapter that was asked for, and audio must stay with its chapter."""
        self.run_flow(to="voices")
        ch = [c for c in self.state()["chapters"] if c["utterances"]]
        second, third = ch[-2], ch[-1]
        self.run_flow(**{"from": "narration", "to": "narration", "chapters": [third["index"]]})
        file = self.ws.chapter_audio(self.wid, third["index"]).read_bytes()
        # a run for the last chapter, stopped before it began to read
        self.fake.unavailable = True
        st = self.run_flow(**{"from": "narration", "to": "narration", "mode": "redo", "chapters": [third["index"]]})
        self.fake.unavailable = False
        self.assertEqual((st["run"]["state"], st["run"]["range"]["chapters"]), ("failed", [third["index"]]))
        # the second chapter is joined onto the first: the last one moves up by one
        r = self.c.post(self.path() + f"/chapters/{second['index']}/merge")
        self.assertEqual(r.status_code, 200, r.text)
        st = self.state()
        now = [c for c in st["chapters"] if c["utterances"]]
        self.assertEqual(now[-1]["index"], third["index"] - 1)
        self.assertEqual(st["run"]["range"]["chapters"], [third["index"] - 1])
        # the audio of the last chapter is still its audio; the chapter before it never had any and is not "changed"
        self.assertEqual((now[-1]["narration"], now[-2]["narration"]), ("done", "none"))
        self.assertEqual(self.ws.chapter_audio(self.wid, now[-1]["index"]).read_bytes(), file)
        n = len(self.fake.calls)
        st = self.resume()
        self.assertEqual(st["run"], None)
        self.assertEqual(len(self.sent(n)), third["utterances"])                 # the chapter that was asked for, not its neighbour
        self.assertEqual([c["narration"] for c in st["chapters"] if c["utterances"]][-2:], ["none", "done"])
        self.assertEqual(now[-2]["utterances"], ch[-3]["utterances"] + second["utterances"])


class RedoVoices(Base):
    def setUp(self):
        super().setUp()
        self.run_flow(to="voices")
        self.mine = self.designed("選んだ声")
        self.choose("灯", self.mine)
        self.auto = sorted(name for name, p in self.cast().items() if p["auto"])
        self.assertGreaterEqual(len(self.auto), 2)
        self.assertFalse(self.cast()["灯"]["auto"])

    def shelf(self):
        return {v["id"] for v in self.c.get("/api/cv/voices").json()["voices"]}

    def test_voices_the_server_chose_are_made_again_one_by_one_and_a_chosen_one_is_kept(self):
        before, shelf = {name: self.voice_of(name) for name in self.cast()}, self.shelf()
        plan = self.plan(**{"from": "voices", "to": "voices", "mode": "redo"})
        self.assertEqual((plan["steps"][0]["count"], plan["changes"]["voices"], plan["keeps"]["chosen_voices"]), (len(self.auto), len(self.auto), 1))
        n = len(self.fake.calls)
        self.stop_at(1, "sonic.voice.cast")
        st = self.run_flow(**{"from": "voices", "to": "voices", "mode": "redo"})
        self.no_stop()
        self.assertEqual((st["run"]["state"], st["run"]["step"]), ("paused", "voices"))
        now = {name: self.voice_of(name) for name in self.cast()}
        changed = [name for name in now if now[name] != before[name]]
        self.assertEqual(len(changed), 1)                       # the one that was finished is in use at once
        self.assertIn(changed[0], self.auto)
        self.assertEqual(now["灯"], self.mine["id"])
        self.assertTrue(shelf <= self.shelf())                  # the earlier voices are still on the shelf
        st = self.resume()
        self.assertEqual(st["run"], None)
        after = {name: self.voice_of(name) for name in self.cast()}
        self.assertTrue(all(after[name] != before[name] for name in self.auto))
        self.assertEqual(after[changed[0]], now[changed[0]])    # not made a second time
        self.assertEqual(len(self.casts(n)), len(self.auto))
        self.assertEqual((after["灯"], self.cast()["灯"]["auto"]), (self.mine["id"], False))
        self.assertTrue(shelf <= self.shelf())

    def test_each_new_voice_is_written_down_with_the_run_as_soon_as_it_is_cast(self):
        """Purpose: a server that stops in the middle of a redo goes on with the others; it does not make again the
        voices it had finished (they would come out different a second time)."""
        noted = []

        def watch(contribution, body):
            if contribution == "sonic.voice.cast" and body.get("stage") == "cast":
                noted.append(list(self.flow._row(self.wid)["detail"]["voices_done"]))
        self.fake.hook = watch
        self.run_flow(**{"from": "voices", "to": "voices", "mode": "redo"})
        self.no_stop()
        self.assertEqual([len(x) for x in noted], list(range(len(self.auto))))      # before the next voice is asked for
        self.assertTrue(set(noted[-1]) < {self.cast()[name]["id"] for name in self.auto})

    def test_a_person_who_is_named_gets_a_new_voice_even_over_a_chosen_one(self):
        cid, others = self.cast()["灯"]["id"], {name: self.voice_of(name) for name in self.auto}
        st = self.run_flow(**{"from": "voices", "to": "voices", "mode": "redo", "people": [cid]})
        self.assertEqual(st["run"], None)
        self.assertNotEqual(self.voice_of("灯"), self.mine["id"])
        self.assertTrue(self.cast()["灯"]["auto"])
        self.assertIn(self.mine["id"], self.shelf())
        self.assertEqual({name: self.voice_of(name) for name in self.auto}, others)

    def test_a_voice_that_cannot_be_made_leaves_the_earlier_one(self):
        before = {name: self.voice_of(name) for name in self.auto}

        def refuse(contribution, body):
            if contribution == "sonic.voice.cast" and body.get("stage") == "cast":
                raise DelegationError("x", code="voice_design_failed")
        self.fake.hook = refuse
        st = self.run_flow(**{"from": "voices", "to": "voices", "mode": "redo"})
        self.no_stop()
        self.assertEqual((st["run"]["state"], st["run"]["step"]), ("failed", "voices"))
        self.assertEqual({name: self.voice_of(name) for name in self.auto}, before)


class RedoNarration(Base):
    def setUp(self):
        super().setUp()
        self.run_flow()
        self.per = self.ws._plan(self.wid)["per"]
        self.real = [i for i, us in enumerate(self.per) if us]

    def files(self):
        return {i: self.ws.chapter_audio(self.wid, i) for i in self.real}

    def root_files(self, folder):
        return {p.name for p in (self.ws.root / self.wid / folder).iterdir()}

    def test_one_changed_voice_reads_only_that_persons_lines_again(self):
        akari = self.cast()["灯"]
        want = sorted(q[4] for q in S.QUOTES if q[2] == "灯")
        n = len(self.fake.calls)
        voice = self.designed("別の声")
        self.choose("灯", voice)
        st = self.state()
        changed = [c["index"] for c in st["chapters"] if c["narration"] == "changed"]
        self.assertTrue(changed)
        self.assertEqual((st["next"]["reason"], st["next"]["range"]["from"], self.steps()["narration"]), ("changed", "narration", "partial"))
        n = len(self.fake.calls)
        plan = self.plan(**st["next"]["range"])
        self.assertEqual((plan["steps"][0]["count"], plan["changes"]["audio"]), (len(want), len(changed)))   # lines, chapters
        st = self.run_flow(**st["next"]["range"])
        self.assertEqual((st["run"], st["next"]["reason"]), (None, "done"))
        self.assertEqual(sorted(text for _voice, text in self.sent(n)), want)          # nobody else was read again
        self.assertEqual({v for v, _text in self.sent(n)}, {voice["voice_id"]})
        self.assertTrue(akari["auto"])

    def test_chapters_read_again_keep_their_earlier_audio_until_each_is_complete(self):
        last = self.real[-1]
        script = self.c.get(self.path() + f"/chapters/{last}/script").json()
        line = next(ln for ln in script["lines"] if ln["kind"] == "narration")
        edit = {"chapter": last, "line": line["id"], "revision": script["revision"], "voice_id": "fake-narrator-2"}
        self.assertEqual(self.c.post(self.path() + "/generate", json={"edit": edit}).status_code, 200)   # a take of one line, by hand
        self.ws.wait(self.wid)
        self.run_flow(**{"from": "export"})
        before, total = self.files(), sum(len(self.per[i]) for i in self.real)
        plan = self.plan(**{"from": "narration", "mode": "redo"})
        self.assertEqual((plan["steps"][0]["count"], plan["changes"]["audio"], plan["keeps"]["audio"]), (total, len(self.real), 0))
        audio = self.root_files("audio")
        n = len(self.fake.calls)
        first = len(self.per[self.real[0]])
        self.stop_at(-(-first // 2) + 1, "sonic.generate.batch")       # the first chapter is complete, the next one is not
        st = self.run_flow(**{"from": "narration", "mode": "redo", "options": {"batch_size": 2}})
        self.no_stop()
        self.assertEqual((st["run"]["state"], st["run"]["step"]), ("paused", "narration"))
        now = self.files()
        self.assertNotEqual(now[self.real[0]], before[self.real[0]])    # complete: its new audio is the chapter's audio
        self.assertEqual({i: now[i] for i in self.real[1:]}, {i: before[i] for i in self.real[1:]})
        self.assertTrue(all(p.exists() for p in now.values()))
        self.assertFalse(before[self.real[0]].exists())         # and the audio it replaced is gone (a long book would fill the disk)
        self.assertEqual({c["narration"] for c in st["chapters"] if c["utterances"]}, {"done"})       # every chapter can be heard
        self.assertEqual(self.c.get(self.path() + "/m4b?previous=true").content[4:8], b"ftyp")      # and the M4B made before
        made = len(self.sent(n))
        self.boot()                                             # even a restart in between
        self.assertEqual(self.state()["run"]["state"], "paused")
        st = self.resume()
        self.assertEqual((st["run"], self.steps()), (None, dict.fromkeys(("speakers", "voices", "narration", "export"), "done")))
        after = self.files()
        self.assertTrue(all(after[i] != before[i] for i in self.real))
        self.assertEqual(after[self.real[0]], now[self.real[0]])        # not read a second time
        self.assertEqual(len(self.sent(n)), total)              # every line once: what was made before the stop was used
        self.assertGreater(made, first)
        lines = self.c.get(self.path() + f"/chapters/{last}/script").json()["lines"]
        self.assertEqual([ln["id"] for ln in lines if ln["edited"]], [line["id"]])       # the take by hand is still there
        # the earlier reading is removed, file by file; what the redo did not replace stays (the narrator's reading of
        # the line that got a take by hand: putting the voice back finds it again)
        self.assertFalse(any(p.exists() for p in before.values()))
        extra = self.root_files("chapters") - {p.name for p in after.values()} - {p.with_suffix(".json").name for p in after.values()}
        # only the one from before the take by hand (its file and what describes it)
        self.assertEqual(({name[:4] for name in extra}, len({name.rsplit(".", 1)[0] for name in extra})), ({f"c{last + 1:03d}"}, 1))
        left = self.root_files("audio") & audio
        self.assertEqual((len(left), len(self.root_files("audio"))), (1, total + 1))
        self.assertTrue(next(iter(left)).startswith(line["id"] + "-"))
        self.assertEqual(self.c.get(self.path() + "/m4b").content[4:8], b"ftyp")
        # asking for a redo again is a new redo, not the finished one
        n = len(self.fake.calls)
        self.run_flow(**{"from": "narration", "to": "narration", "mode": "redo", "chapters": [last]})
        self.assertEqual(len(self.sent(n)), len(self.per[last]))


class KeptReading(RedoNarration):
    """Rule 3 for the chapters: once a chapter could be heard, it can be heard until its next reading is whole."""

    def change_voice(self):
        self.choose("灯", self.designed("別の声"))
        return [c["index"] for c in self.state()["chapters"] if c["narration"] == "changed"]

    def heard(self, i):
        script = self.c.get(self.path() + f"/chapters/{i}/script").json()
        audio = self.c.get(self.path() + f"/chapters/{i}/audio", params={"rev": script["revision"]})
        self.assertEqual(audio.status_code, 200, audio.text)
        return script, audio.content

    def test_a_chapter_whose_voice_changed_plays_its_last_reading_until_the_new_one_is_whole(self):
        before = {i: (self.heard(i), self.files()[i]) for i in self.real}
        self.assertFalse(any(before[i][0][0]["outdated"] for i in self.real))
        changed = self.change_voice()
        self.assertTrue(changed)
        st, d = self.state(), self.c.get(self.path()).json()
        for source in (st["chapters"], d["chapters"]):
            self.assertEqual({c["index"]: (c["playable"], c["outdated"]) for c in source if c["utterances"]},
                             {i: (True, i in changed) for i in self.real})
        self.assertTrue(next(w for w in self.c.get("/api/works").json() if w["id"] == self.wid)["playable"])
        for i in changed:
            script, audio = self.heard(i)
            (was, was_audio), file = before[i]
            self.assertEqual((script["outdated"], script["revision"], audio), (True, file.stem, was_audio))
            keys = ("id", "anchor", "text", "kind", "start", "speaker", "voice", "ensemble", "edited")
            self.assertEqual([[ln[k] for k in keys] for ln in script["lines"]], [[ln[k] for k in keys] for ln in was["lines"]])
            # heard, not corrected line by line: a take belongs to the reading that is the chapter's now
            r = self.c.post(self.path() + "/generate", json={"edit": {"chapter": i, "revision": script["revision"],
                                                                      "line": script["lines"][0]["id"], "voice_id": "fake-narrator-2"}})
            self.assertEqual((r.status_code, r.json()["detail"]["code"]), (404, "not_found"))
        # a stop in the middle of the new reading: the chapters it has not finished still play the earlier one
        first = len(self.per[changed[0]])
        self.stop_at(1, "sonic.generate.batch")
        st = self.run_flow(**{"from": "narration", "options": {"batch_size": 50}})
        self.no_stop()
        self.assertEqual(st["run"]["state"], "paused")
        self.assertTrue(all(c["playable"] for c in st["chapters"] if c["utterances"]), first)
        st = self.resume()
        self.assertEqual({(c["playable"], c["outdated"]) for c in st["chapters"] if c["utterances"]}, {(True, False)})
        for i in changed:
            script, audio = self.heard(i)
            self.assertEqual((script["outdated"], script["revision"] != before[i][1].stem), (False, True))

    def test_chapters_made_by_an_earlier_version_are_described_at_the_start_and_before_a_flow(self):
        folder = self.ws.root / self.wid / "chapters"

        def forget():
            for p in folder.glob("*.json"):
                p.unlink()
        self.assertEqual(len(list(folder.glob("*.json"))), len(self.real))
        forget()
        self.boot()                                       # the first start of this version over such a folder
        self.ws._keeper.join(10)
        self.assertEqual({p.stem for p in folder.glob("*.json")}, {p.stem for p in self.files().values()})
        forget()                                          # and whatever the start missed: a flow looks before it changes anything
        st = self.run_flow(**{"from": "voices", "to": "voices", "mode": "redo"})
        self.assertIsNone(st["run"])
        changed = [c for c in st["chapters"] if c["narration"] == "changed"]
        self.assertTrue(changed)
        self.assertTrue(all(c["playable"] and c["outdated"] for c in changed))
        self.assertTrue(self.heard(changed[0]["index"])[0]["outdated"])

    def test_a_chapter_joined_to_another_has_no_earlier_reading_and_the_later_ones_keep_theirs(self):
        changed = self.change_voice()
        self.assertGreaterEqual(len(changed), 2)
        one, two = changed[:2]
        later = self.heard(two)
        self.assertTrue(later[0]["outdated"])
        r = self.c.post(self.path() + f"/chapters/{one}/merge")       # joined onto the chapter before it
        self.assertEqual(r.status_code, 200, r.text)
        chapters = {c["index"]: c for c in self.state()["chapters"]}
        joined, moved = chapters[one - 1], chapters[two - 1]
        self.assertEqual((joined["playable"], joined["outdated"], joined["narration"]), (False, False, "changed"))
        self.assertEqual(self.c.get(self.path() + f"/chapters/{one - 1}/script").status_code, 404)
        self.assertEqual((moved["playable"], moved["outdated"]), (True, True))
        script, audio = self.heard(two - 1)               # the same reading under its new number
        self.assertEqual((script["lines"], script["revision"][4:], audio), (later[0]["lines"], later[0]["revision"][4:], later[1]))


class VoicesOfARange(Base):
    def setUp(self):
        super().setUp()
        self.run_flow(to="speakers")

    def speaking_in(self, chapter):
        ids = {u["id"] for u in self.ws._plan(self.wid)["per"][chapter]}
        chars = {c["id"]: c["name"] for c in self.cast().values()}
        return {chars[lb["speaker"]] for uid, lb in self.labels().items() if uid in ids and lb["speaker"] in chars}

    def test_a_range_of_chapters_makes_only_the_voices_heard_there(self):
        first = self.chapters()[0]
        there, everyone = self.speaking_in(first), {n for n, p in self.cast().items() if p["lines"] >= 3}
        self.assertTrue(there and there < everyone, (there, everyone))
        rng = {"from": "voices", "to": "voices", "chapters": [first]}
        self.assertLess(self.plan(**rng)["steps"][0]["count"], self.plan(**{"from": "voices", "to": "voices"})["steps"][0]["count"])
        n = len(self.fake.calls)
        planned = self.plan(**rng)["steps"][0]["count"]
        st = self.run_flow(**rng)
        self.assertIsNone(st["run"])
        voiced = {name for name, p in self.cast().items() if p["cv"]}
        self.assertTrue(voiced and voiced <= there, (voiced, there))
        self.assertEqual((len(self.casts(n)), len(voiced)), (planned, planned))
        # the opening of a book asked for the same way (the first listen): the people of its chapters, not the cast of the book
        self.assertLessEqual(self.plan(**{"from": "voices", "to": "narration", "chapters": "preview"})["steps"][0]["count"], len(there))

    def test_the_whole_book_gets_its_voices_bundle_after_bundle_in_one_run(self):
        want = self.plan(**{"from": "voices", "to": "voices"})["steps"][0]
        self.assertGreaterEqual(want["count"], 3)
        with mock.patch("backend.flow.MAX_PEOPLE", 2):
            self.stop_at(2, "sonic.voice.cast")           # in the first bundle: the run stops before the second one
            st = self.run_flow(**{"from": "voices", "to": "narration"})
            self.no_stop()
            self.assertEqual((st["run"]["state"], st["run"]["step"], self.steps()["voices"]), ("paused", "voices", "paused"))
            self.assertFalse(self.sent())                 # nothing was read with half of the voices
            st = self.resume()
        self.assertEqual((st["run"], self.steps()["voices"], self.steps()["narration"]), (None, "done", "done"))
        self.assertEqual(sum(bool(p["cv"]) for p in self.cast().values()), want["count"])
        bundles = jobs.for_work(self.flow.store, self.flow.owner, self.wid, "autocast")
        self.assertGreaterEqual(len([j for j in bundles if j["state"] == "succeeded"]), -(-want["count"] // 2) - 1)
        self.assertTrue(all(j["total"] <= 2 for j in bundles))


class SpeakerSeconds(Base):
    """The seconds shown before a press come from the newest finished analysis, for the quotes of this one."""

    def setUp(self):
        super().setUp()
        self.run_flow(to="speakers")

    def clock(self, wid, rows):
        """Rewrite what the newest run of `wid` measured: every call took no time, except `rows` (stage -> [(end, sec)])."""
        from backend.speakers import tables as t
        run = self.sv.repo.runs_of(wid)[0]
        with self.flow.store.engine.begin() as c:
            c.execute(sa.update(t.calls).where(t.calls.c.run_id == run["id"]).values(sec=0.0, created=1.0))
            for stage, times in rows.items():
                ids = [r[0] for r in c.execute(sa.select(t.calls.c.id).where(t.calls.c.run_id == run["id"], t.calls.c.stage.like(stage + "%")))]
                self.assertGreaterEqual(len(ids), len(times), stage)
                for i, (end, sec) in zip(ids, times):
                    c.execute(sa.update(t.calls).where(t.calls.c.id == i).values(created=end, sec=sec))
        self.sv._paces.clear()
        return run

    def seconds(self, wid=None, **rng):
        step = self.plan(wid, **{"to": "speakers", "mode": "redo", **rng})["steps"][0]
        return step["seconds"], step["basis"]

    def test_the_time_is_the_newest_runs_time_at_work_stretched_to_the_quotes_asked_for(self):
        # two calls of the first part ran side by side (10 s each, 5 s apart): 15 s at work, not 20; the wait before the
        # last part is nobody's time
        self.clock(self.wid, {"K1": [(100.0, 10.0)], "K3": [(105.0, 10.0)], "C5": [(200.0, 40.0)], "D_": [(900.0, 30.0)]})
        self.assertEqual(self.seconds(), (85, "measured"))
        self.assertEqual(self.seconds(part="attribution"), (70, "measured"))
        self.assertEqual(self.seconds(part="disguise"), (30, "measured"))
        chapters, sp = self.chapters(), {c["index"]: c["lines"] for c in self.state()["chapters"]}
        share = sp[chapters[0]] / sum(sp.values())
        got, basis = self.seconds(chapters=[chapters[0]])         # the people are there already: the later parts, for its lines
        self.assertEqual((basis, abs(got - 70 * share) <= 1), ("measured", True), (got, share))
        est = self.sv.estimate(self.wid)
        self.assertEqual(est["seconds"], 85)
        self.assertTrue(all(s["calls"] <= 30 for s in est["stages"]))      # the calls of that run, not an upper bound
        # another book has no run of its own: the same pace for its quotes, said to be an estimate
        other = self.book(S.TEXT + S.TEXT.replace("灯", "灯"), name="t.txt")
        quotes = lambda wid: self.sv.estimate(wid)["quotes"]  # noqa: E731
        got, basis = self.seconds(other)
        self.assertEqual((basis, abs(got - 85 * quotes(other) / quotes(self.wid)) <= 1), ("estimate", True), got)
        # a run that is not the newest is not the measure any more
        self.run_flow(to="speakers", mode="redo")
        self.clock(self.wid, {"K1": [(100.0, 7.0)]})
        self.assertEqual(self.seconds(), (7, "measured"))


class LabelsKept(Base):
    def test_the_labels_read_for_the_shelf_are_never_older_than_the_last_write(self):
        self.run_flow(to="speakers")
        repo = self.sv.repo
        first = repo.labels(self.wid)
        first[0]["speaker"] = "changed by the reader of the rows"
        again = repo.labels(self.wid)
        self.assertNotEqual(again[0]["speaker"], first[0]["speaker"])          # the rows are the caller's own
        with mock.patch.object(repo.engine, "connect", wraps=repo.engine.connect) as opened:
            repo.labels(self.wid)
        self.assertEqual(opened.call_count, 1)
        from backend.speakers.repo import Repo
        other = Repo(Store(self.settings.db_path), self.flow.owner)           # somebody else writing the same database
        target = again[1]
        other.patch_labels(self.wid, [target["utt_id"]], attention="low_confidence")
        self.assertEqual(repo.labels(self.wid)[1]["attention"], "low_confidence")
        other.clear_auto_labels(self.wid, [target["utt_id"]])
        self.assertNotIn(target["utt_id"], {lb["utt_id"] for lb in repo.labels(self.wid)})
        before = self.c.get("/api/works").json()[0]["speakers"]["lines"]
        other.clear_auto_labels(self.wid)
        now = self.c.get("/api/works").json()[0]
        self.assertEqual((now["speakers"]["lines"] < before, now["flow"]["steps"][1]["total"]), (True, 0))


class RedoExport(Base):
    def test_the_m4b_is_built_again_and_the_earlier_one_can_be_taken_meanwhile(self):
        self.run_flow()
        old, made = self.ws.m4b(self.wid)[0].read_bytes(), self.ws.m4b(self.wid)[0].stat().st_mtime_ns
        gate, reached, real = threading.Event(), threading.Event(), generate.export_m4b
        self.addCleanup(gate.set)

        def slow(*a, **k):
            reached.set()
            gate.wait(10)
            return real(*a, **k)
        with mock.patch.object(generate, "export_m4b", slow):
            self.assertEqual(self.plan(**{"from": "export", "mode": "redo"})["steps"][0]["action"], "run")
            st = self.start(**{"from": "export", "mode": "redo"})
            self.assertTrue(reached.wait(5))
            self.assertEqual((self.state()["run"]["step"], self.steps()["export"]), ("export", "running"))
            self.assertEqual(self.c.get(self.path() + "/m4b").content, old)
            self.assertEqual(self.c.post(self.path() + "/flow/stop").json()["run"]["state"], "stopping")
            gate.set()
            self.flow.wait(self.wid)
        # a build that has begun is not cut: the file is whole, and the stop is kept to
        path = self.ws.m4b(self.wid)[0]
        self.assertEqual(path.read_bytes()[4:8], b"ftyp")
        self.assertGreater(path.stat().st_mtime_ns, made)       # it is the new file
        self.assertEqual([p.name for p in path.parent.iterdir()], [path.name])
        self.assertEqual(self.steps()["export"], "done")
        self.assertIn(st["run"]["state"], ("queued", "running"))
        self.assertEqual(self.state()["run"], None)             # the range ended with this step: nothing is left to stop

    def test_after_a_chapter_changed_the_earlier_m4b_stays_until_the_new_one_is_built(self):
        self.run_flow()
        self.choose("灯", self.designed("別の声"))
        self.run_flow(**{"from": "narration", "to": "narration"})
        self.assertEqual(self.steps()["export"], "stale")
        self.assertEqual(self.c.get(self.path() + "/m4b").status_code, 409)
        self.assertEqual(self.c.get(self.path() + "/m4b?previous=true").content[4:8], b"ftyp")
        st = self.state()
        self.assertEqual((st["next"]["reason"], st["next"]["range"]["from"]), ("continue", "export"))
        self.run_flow(**st["next"]["range"])
        self.assertEqual(self.steps()["export"], "done")
        self.assertEqual(self.c.get(self.path() + "/m4b").content[4:8], b"ftyp")
        self.assertEqual(len(list((self.ws.root / self.wid / "export").glob("*.m4b"))), 1)


class Restart(Base):
    def test_after_a_restart_one_press_goes_on_with_the_range_it_had(self):
        gate, reached = threading.Event(), threading.Event()
        self.addCleanup(gate.set)

        def hold(contribution, _body):
            if contribution == "sonic.generate.batch":
                reached.set()
                gate.wait(10)
        self.fake.hook = hold
        self.start(chapters="preview")
        self.assertTrue(reached.wait(10))
        old, asked, cast = self.fake, len(self.ai.calls), len(self.casts())
        self.fake = Sonic()
        self.boot()                                             # the worker of the "previous process" is still held
        st = self.state()
        self.assertEqual((st["run"]["state"], st["run"]["step"], st["run"]["range"]["chapters"], st["run"]["range"]["to"]),
                         ("paused", "narration", "preview", "export"))
        self.assertEqual((st["next"]["reason"], self.steps()["narration"]), ("resume", "paused"))
        self.assertEqual([(i["kind"], i["state"]) for i in self.c.get("/api/activity").json()["items"]], [("flow", "paused")])
        st = self.resume()
        gate.set()
        old.hook = None
        self.assertEqual((st["run"], self.steps()["export"]), (None, "done"))
        self.assertEqual((len(self.ai.calls), len(self.casts())), (0, 0))       # who speaks and the voices were not done again
        self.assertTrue(asked and cast)
        self.assertEqual(self.c.get(self.path() + "/m4b").content[4:8], b"ftyp")


class OlderDatabase(Base):
    def columns(self):
        with self.ws.store.engine.connect() as c:
            names = [r[0] for r in c.execute(sa.text("select name from sqlite_master where type='table'"))]
            return {n: sorted(r[1] for r in c.execute(sa.text(f"pragma table_info({n})"))) for n in names}

    def test_a_0_6_0_database_opens_and_the_tables_of_0_6_0_are_untouched(self):
        self.run_flow(to="voices")
        self.choose("灯", self.designed("選んだ声"))
        self.run_flow(**{"from": "narration"})
        now = self.columns()
        new = sorted(set(now) - set(self.baseline))
        self.assertEqual(new, ["cv_cast_auto", "flow_runs"])
        self.assertEqual({k: v for k, v in now.items() if k in self.baseline}, self.baseline)
        files, labels = {i: self.ws.chapter_audio(self.wid, i) for i in (1, 2, 3)}, self.labels()
        # as 0.6.0 left it: without the two tables, and without what the flow keeps with a book
        with self.ws.store.engine.begin() as c:
            c.execute(sa.text("drop table flow_runs"))
            c.execute(sa.text("drop table cv_cast_auto"))
        wp = self.ws.work_prefs(self.wid)
        self.ws.store.set_prefs("local", f"work:{self.wid}", {k: v for k, v in wp.items() if k not in ("targets", "redo")} | {"scope": "all"})
        self.boot()
        st = self.state()
        self.assertEqual({s["id"]: s["state"] for s in st["steps"]}, dict.fromkeys(("speakers", "voices", "narration", "export"), "done"))
        self.assertEqual((st["run"], self.labels()), (None, labels))
        self.assertEqual({i: self.ws.chapter_audio(self.wid, i) for i in (1, 2, 3)}, files)
        # a voice of an earlier version counts as chosen by a person: a redo without names makes none again
        self.assertFalse(any(p["auto"] for p in self.cast().values()))
        plan = self.plan(**{"from": "voices", "to": "voices", "mode": "redo"})
        self.assertEqual((plan["steps"][0]["action"], plan["keeps"]["chosen_voices"]), ("skip", len([p for p in self.cast().values() if p["cv"]])))

    @property
    def baseline(self):
        """The tables of 0.6.0 with their columns, written out by the 0.6.0 code itself. The flow only adds tables: a
        column added to or taken from one of these would stop 0.6.0 from opening the database after a step back."""
        return json.loads((Path(__file__).parent / "data" / "schema-0.6.0.json").read_text())


class Line(unittest.TestCase):
    """Several books: one line, one at a time. The model waits at a gate so "its turn" and "waiting" can be seen."""
    RANGE = {"from": "speakers", "to": "speakers"}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.settings = Settings(data_dir=Path(self.tmp.name), fake_sonic=True)
        self.gate, self.lock = threading.Event(), threading.Lock()
        self.now, self.most, self.fail = 0, 0, 0
        self.addCleanup(lambda: [t.join(5) for t in threading.enumerate() if t.name.startswith("taleforge-")])
        self.addCleanup(self.gate.set)
        self.boot()

    def boot(self):
        def answer(messages, thinking):
            with self.lock:
                self.now += 1
                self.most = max(self.most, self.now)
            self.gate.wait(10)
            with self.lock:
                self.now -= 1
                if self.fail:
                    self.fail -= 1
                    raise AIError("refused", code="model_rejected")
            return "{}"
        self.app = create_app(self.settings, Store(self.settings.db_path), FakeSonicForge(), ai=FakeAI(answer))
        self.sv, self.flow = self.app.state.speakers, self.app.state.flow
        self.sv.backoff = 0
        self.c = TestClient(self.app)

    def books(self, n):
        out = []
        for i in range(n):
            r = self.c.put("/api/works/import", params={"name": f"b{i}.txt", "rights_confirmed": "true"}, content=BOOK.encode())
            self.assertEqual(r.status_code, 201, r.text)
            out.append(r.json()["id"])
        return out

    def run_of(self, w):
        return self.c.get(f"/api/works/{w}/flow").json()["run"]

    def states(self, ids):
        return [(self.run_of(w) or {"state": None})["state"] for w in ids]

    def analysis(self, ids):
        return [self.c.get(f"/api/works/{w}/speakers/analysis").json()["state"] for w in ids]

    def line(self, ids, rng=RANGE):
        r = self.c.post("/api/flow/line", json={"work_ids": ids, **({"range": rng} if rng else {})})
        self.assertEqual(r.status_code, 202, r.text)
        return r.json()

    def order(self):
        return [x["work_id"] for x in self.c.get("/api/flow/line").json()["line"]]

    def finish(self, ids):
        self.gate.set()
        for w in ids:
            self.flow.wait(w)

    def test_several_books_are_worked_on_one_after_another_with_nobody_watching(self):
        ids = self.books(3)
        got = self.line(ids)
        self.assertEqual([(x["work_id"], x["position"], x["from"], x["to"]) for x in got["line"]],
                         [(w, i, "speakers", "speakers") for i, w in enumerate(ids)])
        self.assertEqual(got["refused"], [])
        until(self, lambda: self.states(ids) == ["running", "queued", "queued"])
        self.assertEqual([self.run_of(w)["ahead"] for w in ids], [0, 1, 2])
        act = self.c.get("/api/activity").json()
        self.assertEqual([(i["kind"], i["state"], i["ahead"]) for i in act["items"]],
                         [("flow", "running", None), ("flow", "queued", 1), ("flow", "queued", 2)])
        self.assertEqual(act["running"], 3)
        self.finish(ids)
        self.assertEqual(self.analysis(ids), ["succeeded"] * 3)
        self.assertEqual(self.states(ids), [None] * 3)
        self.assertEqual(self.most, 1)                          # never two at once
        self.assertEqual(self.c.get("/api/flow/line").json(), {"line": []})

    def test_pressing_each_book_joins_the_same_line_and_twice_is_once(self):
        a, b = self.books(2)
        for w in (b, a, a):
            r = self.c.post(f"/api/works/{w}/flow", json=self.RANGE)
            self.assertEqual(r.status_code, 202, r.text)
        self.line([a, b])                                       # b is being worked on: it stays as it is
        self.assertEqual(self.order(), [b, a])
        self.assertEqual([i["work_id"] for i in self.c.get("/api/activity").json()["items"]], [b, a])
        # a book that still waits takes a new range and keeps its place
        self.c.post(f"/api/works/{a}/flow", json={"from": "speakers", "to": "voices"})
        self.assertEqual((self.order(), self.run_of(a)["range"]["to"], self.run_of(a)["state"]), ([b, a], "voices", "queued"))
        self.finish([a, b])
        self.assertEqual(len(self.sv.repo.runs_of(a)), 1)

    def test_a_book_that_fails_or_cannot_start_does_not_hold_up_the_others(self):
        a, b = self.books(2)
        self.fail = 1
        got = self.line([a, "gone", b])
        self.assertEqual(got["refused"], [{"work_id": "gone", "code": "not_found"}])
        self.finish([a, b])
        self.assertEqual(self.analysis([a, b]), ["failed", "succeeded"])
        self.assertEqual(self.states([a, b]), ["failed", None])

    def test_leaving_the_line_keeps_what_was_there_and_a_waiting_book_can_go_first(self):
        a, b, c, d = self.books(4)
        self.gate.set()
        self.line([b])
        self.flow.wait(b)
        before = self.sv.repo.runs_of(b)[0]["id"]
        self.gate.clear()
        self.line([a, b, c, d], {"from": "speakers", "to": "speakers", "mode": "redo"})
        until(self, lambda: self.states([a, b, c, d]) == ["running", "queued", "queued", "queued"])
        st = self.c.post(f"/api/works/{b}/flow/stop").json()
        self.assertEqual((st["run"], self.sv.repo.runs_of(b)[0]["id"]), (None, before))    # as if it had not been asked
        self.assertEqual(self.analysis([b]), ["succeeded"])
        self.assertEqual((self.order(), self.run_of(d)["ahead"]), ([a, c, d], 2))
        # to the head of those that wait; the book being worked on is not overtaken
        self.assertEqual([x["work_id"] for x in self.c.post(f"/api/flow/line/{d}/first").json()["line"]], [a, d, c])
        self.assertEqual(self.c.post(f"/api/flow/line/{a}/first").status_code, 409)
        self.assertEqual(self.c.post(f"/api/flow/line/{b}/first").status_code, 409)
        self.assertEqual(self.c.put(f"/api/works/{c}/narration", json={"use_cast": False}).status_code, 200)   # waiting holds nothing
        self.assertEqual(self.c.delete(f"/api/works/{c}").status_code, 200)               # a waiting book can be deleted
        self.finish([a, d])
        self.assertEqual(self.analysis([a, b, d]), ["succeeded"] * 3)
        self.assertEqual(self.c.get("/api/flow/line").json(), {"line": []})

    def test_after_a_restart_the_books_are_stopped_and_one_request_puts_them_back(self):
        ids = self.books(2)
        self.line(ids)
        until(self, lambda: self.states(ids) == ["running", "queued"])
        old = self.flow
        self.boot()
        self.assertEqual(self.states(ids), ["paused", "paused"])
        self.assertEqual(self.c.get("/api/flow/line").json(), {"line": []})
        for w in ids:                                           # the "previous process" ends
            old.stop(w)
        self.gate.set()
        for w in ids:
            old.wait(w)
        self.assertEqual(self.states(ids), ["paused", "paused"])
        self.line(ids, None)                                    # no range: each goes on with the one it had
        self.finish(ids)
        self.assertEqual((self.states(ids), self.analysis(ids)), ([None, None], ["succeeded", "succeeded"]))
        self.assertEqual([len(self.sv.repo.runs_of(w)) for w in ids], [1, 1])

    def test_a_line_of_chosen_chapters_is_refused(self):
        a, = self.books(1)
        r = self.c.post("/api/flow/line", json={"work_ids": [a], "range": {"chapters": [0]}})
        self.assertEqual((r.status_code, r.json()["detail"]["code"]), (422, "invalid_request"))


class LineThroughTheHost(unittest.TestCase):
    AUTH = {"Authorization": "Bearer from-the-host-proxy", "X-Control-Deck-Addon-ID": "tale-forge"}

    def test_waiting_books_share_one_host_job_and_the_model_is_read_at_its_turn(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        host, gate, asked = FakeHost(), threading.Event(), []
        self.addCleanup(gate.set)

        def handler(r):
            if r.url.path == f"{BASE}/ai/complete":
                asked.append(json.loads(r.content).get("model"))
                gate.wait(10)
                return httpx.Response(200, json={"content": "{}", "execution_policy": "local_only", "provenance": {"model": "m"}})
            if r.url.path.endswith("/ai/models"):
                return httpx.Response(200, json={"models": [
                    {"alias": a, "display_name": a, "runtime": "x", "loaded": True, "thinking": True, "vision": False,
                     "context_tokens": 65536} for a in ("first", "other")]})
            return host(r)
        settings = Settings(data_dir=Path(tmp.name), host_url="http://host.test", narrator_voice_id="voice:n")
        app = create_app(settings, Store(settings.db_path))
        app.state.workspace._host_transport = httpx.MockTransport(handler)
        c, flow = TestClient(app), app.state.flow
        ids = [c.put("/api/works/import", params={"name": f"{i}.txt", "rights_confirmed": "true"}, content=BOOK.encode()).json()["id"]
               for i in range(10)]
        c.put("/api/ui/preferences", json={"llm_model": "first"})

        def jobs():
            """Host Jobs opened so far (body, token) and how many are still running. The Host allows 8 running ones."""
            opened = [(json.loads(q.content), q.headers["authorization"]) for q in host.requests
                      if q.method == "POST" and q.url.path == f"{BASE}/jobs"]
            return opened, len(opened) - sum(1 for u in host.job_updates if u.get("status"))
        r = c.post("/api/flow/line", json={"work_ids": ids, "range": {"from": "speakers", "to": "speakers"}}, headers=self.AUTH)
        self.assertEqual((r.status_code, r.json()["refused"]), (202, []), r.text)
        until(self, lambda: asked)
        opened, running = jobs()
        self.assertEqual((len(opened), running), (2, 2))     # one for the whole line, one for the book being read
        self.assertEqual(opened[0][1], "Bearer from-the-host-proxy")
        c.post(f"/api/works/{ids[9]}/flow/stop", headers=self.AUTH)
        self.assertEqual(jobs()[1], 2)                       # others still wait
        c.put("/api/ui/preferences", json={"llm_model": "other"})
        gate.set()
        for w in ids:
            flow.wait(w)
        self.assertEqual((asked[0], asked[-1]), ("first", "other"))
        opened, running = jobs()
        self.assertEqual((len(opened), running), (10, 0))    # nine read, one shared; none left open
        later = opened[1:]
        self.assertTrue(all(b.get("detached") and b["local_only"] for b, _ in later))
        self.assertTrue(all(tok.startswith("Bearer tok-") for _, tok in later))   # never the request's expired token

    def test_when_the_last_waiting_book_leaves_the_shared_job_closes(self):
        opened, closed = [], []

        class Job:
            def authorization(self):
                return "Bearer t"

            def finish(self, status):
                closed.append(status)
        key = LineKey(lambda auth: opened.append(auth) or Job())
        (_, one), (_, two) = key.hold("a"), key.hold("b")
        one(); one()
        self.assertEqual((opened, closed), (["a"], []))
        two()
        self.assertEqual(closed, ["succeeded"])
        key.hold("c")[1]()
        self.assertEqual((opened, closed), (["a", "c"], ["succeeded"] * 2))


if __name__ == "__main__":
    unittest.main()
