"""The first book of a new user, and auto cast.

Purpose: with no voice anywhere, "make" still works (the server makes one narrator first); auto cast gives the main
people their own voices as one server job; a credential never expires under a long delegated call.
Evaluation: a recording fake Host (httpx.MockTransport) whose credentials really expire, and FakeSonicForge.
Target: backend/cv/auto.py, backend/workspace.py (_prepare_narrator), backend/host.py (keep_alive), backend/cv/routes.py.
Basis: production on 2027-01-01 had no voice, so every start answered voice_required; one line takes 5-10 s and a Host
credential lives 10 min. NOT covered: real SonicForge voices (docs/implementation-status). Fixture text is self-written.
"""
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import httpx
from fastapi.testclient import TestClient

from backend import host as host_mod
from backend.app import create_app
from backend.config import Settings
from backend.cv import auto
from backend.delegation import DelegationError, DelegationUnavailable, FakeSonicForge
from backend.host import HostRuntime
from backend.speakers.ai import AIUnavailable, FakeAI
from backend.store import Store
from tests.test_cv_studio import Base, profile_answer
from tests.test_host_wiring import BASE, BOOK, FakeHost, wav_bytes
from tests import flow_help

TALK = "掛け合い\n架空 作者\n\n第一章　港［＃「第一章　港」は中見出し］\n\n" + "".join(
    f"　波の音がした。\n「{i}番目の船が来たね」\n「{i}番目の船だ」\n" for i in range(1, 5)) + "「おーい」\n"


class VoiceHost(FakeHost):
    """Also answers `sonic.voice.cast`, and refuses a credential that has run out, as ControlDeck does."""

    def __init__(self, *, refuse_cast=False, **kw):
        super().__init__(**kw)
        self.refuse_cast, self.casts, self.expiry = refuse_cast, [], {}

    def token(self):
        name, exp = super().token()
        self.expiry[f"Bearer {name}"] = exp
        return name, exp

    def __call__(self, r):
        if r.url.path != f"{BASE}/jobs" and self.expiry.get(r.headers["authorization"], 0) <= time.time():
            return httpx.Response(401, json={"detail": {"code": "expired", "message": "expired"}})
        if r.url.path.endswith("/sonic.voice.cast"):
            self.casts.append(json.loads(r.content)["input"])
            if self.refuse_cast:
                return httpx.Response(403, json={"detail": {"code": "delegation_not_approved", "message": "no"}})
            return httpx.Response(200, json={"delegation": {"local_only": True}, "result": {
                "voice_id": "voice:made", "chosen_asset_id": "asset:c1", "candidates": [{"asset_id": "asset:c1", "seed": 7}]}})
        return super().__call__(r)


class FirstBook(unittest.TestCase):
    HEAD = {"X-Control-Deck-Addon-ID": "tale-forge", "Authorization": "Bearer user"}

    def start(self, host):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = Settings(data_dir=Path(tmp.name), host_url="http://host.test")
        app = create_app(settings, Store(settings.db_path))
        ws = app.state.workspace
        ws._host_transport = app.state.cv._host_transport = httpx.MockTransport(host)
        c = TestClient(app)
        wid = c.put("/api/works/import", params={"name": "b.txt", "rights_confirmed": "true"}, content=BOOK.encode()).json()["id"]
        r = flow_help.narrate(c, wid, headers=self.HEAD)
        self.assertEqual(r.status_code, 202, r.text)
        flow_help.wait(app, wid)
        return c, wid

    def test_a_narrator_is_made_once_and_the_book_is_read(self):
        host = VoiceHost()
        c, wid = self.start(host)
        d = c.get(f"/api/works/{wid}").json()
        self.assertEqual((d["state"], d["voice_id"]), ("done", "voice:made"), d["progress"])
        self.assertEqual(c.get("/api/ui/preferences").json()["narrator_voice_id"], "voice:made")
        self.assertEqual([v["name"] for v in c.get("/api/cv/voices").json()["voices"]], [auto.NARRATOR_NAME])
        second = c.put("/api/works/import", params={"name": "c.txt", "rights_confirmed": "true"}, content=BOOK.encode()).json()["id"]
        flow_help.narrate(c, second, "preview", headers=self.HEAD)
        flow_help.wait(c.app, second)
        self.assertEqual(len(host.casts), 1)
        self.assertTrue(c.get(f"/api/works/{second}").json()["chapters_done"])

    def test_a_refusal_is_shown_with_its_reason(self):
        c, wid = self.start(VoiceHost(refuse_cast=True))
        p = c.get(f"/api/works/{wid}").json()["progress"]
        self.assertEqual((p["state"], p["error"]["code"]), ("failed", "delegation_not_approved"))
        run = flow_help.flow(c, wid)["run"]
        self.assertEqual((run["state"], run["step"], run["error"]), ("failed", "narration", {"code": "delegation_not_approved"}))

    def test_credential_is_rolled_while_a_long_call_is_running(self):
        host = VoiceHost(expires_in=2)
        with mock.patch.object(host_mod, "KEEP_ALIVE_SEC", 0.2), mock.patch.object(host_mod, "REFRESH_BEFORE_SEC", 1):
            job = HostRuntime("http://host.test", transport=httpx.MockTransport(host)).open_job("Bearer user", "x")
            time.sleep(3)                    # a delegated call that outlives the first credential
            self.assertEqual(job.fetch_audio({"asset_id": "asset:1"}, {}), wav_bytes())
            job.finish("succeeded")
            used = host.tokens
            time.sleep(1.5)
            self.assertEqual(host.tokens, used, "a finished job must not keep rolling its credential")


class AutoCasting(Base):
    def setUp(self):
        super().setUp()
        self.auto = self.app.state.autocast
        self.sv.ai = FakeAI(lambda *_: profile_answer())
        self.wid = self.book(TALK)
        self.a = self.person(self.wid, "澪", [0, 2, 4, 6])
        self.b = self.person(self.wid, "遥人", [1, 3, 5, 7])
        self.passer = self.person(self.wid, "通行人", [8])
        self.path = f"/api/works/{self.wid}/autocast"

    def run_auto(self, wid=None, **body):
        self.assertEqual(flow_help.autocast(self.c, wid or self.wid, **body).status_code, 202)
        flow_help.wait(self.app, wid or self.wid)
        return self.ok(self.c.get(f"/api/works/{wid or self.wid}/autocast"))

    def cast(self):
        rows = self.ok(self.c.get(f"/api/works/{self.wid}/speakers/cast-voices"))["characters"]
        return {r["id"]: r["cv"] and r["cv"]["id"] for r in rows}

    def test_main_people_get_different_voices_and_a_passer_by_does_not(self):
        self.assertEqual(self.ok(self.c.get(self.path))["targets"], 2)
        st = self.run_auto()
        self.assertEqual((st["state"], st["done"], st["total"], st["targets"], st["skipped"]), ("done", 2, 2, 0, []))
        cast = self.cast()
        self.assertTrue(cast[self.a] and cast[self.b] and cast[self.a] != cast[self.b])
        self.assertIsNone(cast[self.passer])
        calls = [c["body"] for c in self.fake.calls if c["contribution"] == "sonic.voice.cast"]
        self.assertEqual(len({c["character"]["caption"] for c in calls}), 2, "the same profile must not give the same voice")
        self.assertTrue(all(c["local_only"] for c in self.fake.calls))
        # nobody is left: asking again makes nothing and says so before it is pressed
        plan = self.ok(self.c.post(f"/api/works/{self.wid}/flow/plan", json={"from": "voices", "to": "voices"}))
        self.assertEqual((plan["steps"][0]["action"], plan["notes"]), ("skip", ["nothing_to_do"]))
        sent = len(self.fake.calls)
        self.run_auto()
        self.assertEqual(len(self.fake.calls), sent)
        self.assertIsNone(flow_help.flow(self.c, self.wid)["run"])

    def test_one_press_covers_most_of_the_lines_and_then_the_step_is_done(self):
        def row(name, lines, cv=None):
            return {"id": name, "name": name, "lines": lines, "cv": cv}
        who = [row("主", 50), row("友", 30), row("師", 12), row("客", 5), row("犬", 3), row("影", 1)]
        names = lambda people: [p["name"] for p in self.auto._batch(people)]
        self.assertEqual(names(who), ["主", "友", "師"])                       # 92 of 101 lines
        for p in who[:3]:
            p["cv"] = {"id": "x"}
        # the share is reached: the step is done. The small parts get a voice when they are named (or by `max_people`).
        self.assertEqual(names(who), [])
        who[3]["shared_names"] = ["客"]
        who[0]["cv"] = None
        self.assertEqual(names(who), ["主"])
        self.assertEqual(len(names([row(str(i), 10) for i in range(300)])), auto.MAX_PEOPLE)

    def test_nameless_extras_get_a_voice_without_asking_for_a_character(self):
        from backend.speakers.roster import EXTRAS
        wid = self.book(TALK)
        cid = self.person(wid, EXTRAS[0], [0, 1, 2, 3])
        self.sv.ai = FakeAI(lambda *_: self.fail("an extra is many people: nothing to profile"))
        self.run_auto(wid)
        self.assertEqual([m["character_id"] for m in self.ok(self.c.get(f"/api/works/{wid}/autocast"))["made"]], [cid])
        caption = [c["body"] for c in self.fake.calls if c["contribution"] == "sonic.voice.cast"][-1]["character"]["caption"]
        self.assertTrue(caption.startswith("男性の声。"))

    def test_a_chosen_voice_is_kept(self):
        mine = self.designed(name="選んだ声")["id"]
        self.ok(self.c.put(f"/api/works/{self.wid}/speakers/characters/{self.a}/voice", json={"cv_id": mine}))
        self.run_auto()
        self.assertEqual(self.cast()[self.a], mine)

    def test_without_an_answer_from_the_model_casting_goes_on(self):
        def down(*_):
            raise AIUnavailable("off", code="http_503")
        self.sv.ai = FakeAI(down)
        self.assertEqual(len(self.run_auto()["made"]), 2)

    def test_one_failed_voice_does_not_lose_the_others(self):
        real, n = self.fake.call, []

        def call(addon, kind, contribution, body, **kw):
            if contribution == "sonic.voice.cast":
                n.append(1)
                if len(n) == 1:
                    raise DelegationError("x", code="voice_design_failed")
            return real(addon, kind, contribution, body, **kw)
        with mock.patch.object(self.fake, "call", call):
            st = self.run_auto()
        self.assertEqual((st["state"], len(st["made"]), [s["reason"] for s in st["skipped"]], st["targets"]), ("done", 1, ["voice_failed"], 1))
        self.assertEqual(self.run_auto()["targets"], 0)       # starting again goes on with the one left

    def test_unreachable_sonicforge_fails_with_its_reason(self):
        self.fake.unavailable = True
        st = self.run_auto()
        self.assertEqual((st["state"], st["error"]["code"]), ("failed", "not_configured"))
        item = next(i for i in self.ok(self.c.get("/api/activity"))["items"] if i.get("work_id") == self.wid)
        self.assertEqual((item["kind"], item["state"], item["step"], item["error"]), ("flow", "failed", "voices", {"code": "not_configured"}))

    def test_stop_keeps_what_is_made_and_narration_waits(self):
        gate, reached, real = threading.Event(), threading.Event(), self.fake.call

        def call(addon, kind, contribution, body, **kw):
            if contribution == "sonic.voice.cast":
                reached.set()
                gate.wait(10)
            return real(addon, kind, contribution, body, **kw)
        with mock.patch.object(self.fake, "call", call):
            flow_help.autocast(self.c, self.wid)
            self.assertTrue(reached.wait(10))
            self.code(flow_help.narrate(self.c, self.wid), 409, "busy")
            self.code(flow_help.autocast(self.c, self.wid), 409, "busy")
            self.code(self.c.delete(f"/api/works/{self.wid}"), 409, "busy")
            self.assertEqual(self.ok(self.c.post(f"/api/works/{self.wid}/flow/stop"))["run"]["state"], "stopping")
            self.assertEqual(self.ok(self.c.get(self.path))["state"], "stopping")
            gate.set()
            flow_help.wait(self.app, self.wid)
        st = self.ok(self.c.get(self.path))
        self.assertEqual((st["state"], len(st["made"]), st["targets"], [s["reason"] for s in st["skipped"]]), ("interrupted", 1, 1, ["stopped"]))
        self.ok(self.c.delete(f"/api/works/{self.wid}"))

    def test_after_a_restart_it_is_interrupted_and_can_go_on(self):
        from backend import jobs
        j = jobs.create(self.ws.store, "local", self.wid, "autocast", "autocast:x", "", total=2)
        jobs.transition(self.ws.store, "local", j["id"], "running")
        again = TestClient(create_app(self.settings, Store(self.settings.db_path), self.fake))
        self.assertEqual(again.get(self.path).json()["state"], "interrupted")
        again.app.state.speakers.ai = self.sv.ai
        flow_help.autocast(again, self.wid)
        flow_help.wait(again.app, self.wid)
        self.assertEqual(again.get(self.path).json()["state"], "done")


if __name__ == "__main__":
    unittest.main()
