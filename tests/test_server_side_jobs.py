"""Every piece of work runs on the server; the page only starts it, reads its state and shows the result (AGENTS
"作業はサーバー側"、2026-12-19 利用者の決まり).

Purpose: for each kind of work — import, speaker analysis, narration, M4B, making a voice (candidates -> choice ->
registering -> casting), the typed-line preview — a start request returns at once, the work finishes with nobody
reading its state, a request cut off after it was received does not stop it, and after a restart the work is either
resumed by the server (import) or shown as interrupted and resumable with one press (the rest).
Evaluation: the real app with FakeSonicForge; slow steps are gated so "still running" can be observed; a client that
disconnects is modelled by calling the ASGI app with a `receive` that reports http.disconnect and a `send` that fails.
Target: backend/workspace.py (import / M4B jobs, activity), backend/cv/service.py (save as a phase of the draft job,
preview job, drafts list), backend/app.py (/api/imports, /api/activity, POST m4b). Basis: AGENTS.md, docs/04 "作業はサーバー側".
NOT covered here: a real Host (the Host Job credential comes with the user's start request; a restarted server cannot
resume Host-bound work by itself — see docs/implementation-status). Fixture text is self-written.
"""
import asyncio
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from backend import workspace as workspace_mod
from backend.app import create_app
from backend.config import Settings
from backend.delegation import FakeSonicForge
from backend.speakers.ai import FakeAI
from backend.store import Store
from tests import flow_help

BOOK = """灯台の一巻
架空 作者

第一章　朝［＃「第一章　朝」は中見出し］

　灯台守の朝は早い。
「おはよう、父さん」と汐里は言った。
　父は笑った。
「よく眠れたか」
"""


class Gate(FakeSonicForge):
    """SonicForge that waits at the named contributions until released."""

    def __init__(self, hold=()):
        super().__init__()
        self.hold, self.entered, self.release = set(hold), threading.Event(), threading.Event()

    def call(self, addon, kind, contribution, body, **kw):
        if contribution in self.hold and not (contribution == "sonic.voice.cast" and body.get("stage") not in self.hold_stages):
            self.entered.set()
            self.release.wait(10)
        return super().call(addon, kind, contribution, body, **kw)

    hold_stages = ("design", "preset")


def until(test, what, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        got = what()
        if got:
            return got
        time.sleep(0.03)
    test.fail("timed out waiting")


class Base(unittest.TestCase):
    hold = ()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.settings = Settings(data_dir=Path(self.tmp.name), fake_sonic=True)
        self.fake = Gate(self.hold)
        self.fakes = [self.fake]
        # workers of a "previous process" are still threads here: let them end before the directory goes
        self.addCleanup(lambda: [t.join(5) for t in threading.enumerate() if t.name.startswith(("taleforge-", "speakers-"))
                                 and not t.name.startswith("taleforge-hostjob-")])   # a keeper of another test sleeps for a minute
        self.addCleanup(lambda: [f.release.set() for f in self.fakes])
        self.boot()

    def boot(self):
        """Also "the server restarted": a new app over the same data directory."""
        self.app = create_app(self.settings, Store(self.settings.db_path), self.fake,
                              ai=FakeAI(lambda messages, thinking: "{}"))
        self.ws, self.cv, self.sv = self.app.state.workspace, self.app.state.cv, self.app.state.speakers
        self.sv.backoff = 0
        self.sv.wait_limit = 0.05      # an outage that never ends must fail fast in tests (the real limit is 6 hours)
        self.c = TestClient(self.app)

    def book(self):
        r = self.c.put("/api/works/import", params={"name": "b.txt", "rights_confirmed": "true"}, content=BOOK.encode())
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()["id"]

    def kinds(self):
        return {(i["kind"], i["state"]) for i in self.c.get("/api/activity").json()["items"]}

    def cut_off(self, method, path, body=b"", query=b"", headers=()):
        """The request arrives whole, then the client is gone: nothing can be sent back to it."""
        sent = {"body": False}

        async def receive():
            if not sent["body"]:
                sent["body"] = True
                return {"type": "http.request", "body": body, "more_body": False}
            return {"type": "http.disconnect"}

        async def send(_message):
            raise OSError("the client went away")
        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "path": path,
                 "raw_path": path.encode(), "query_string": query, "scheme": "http", "server": ("test", 80), "client": ("c", 1),
                 "headers": [(b"host", b"test"), (b"content-length", str(len(body)).encode()), *headers]}
        try:
            asyncio.run(self.app(scope, receive, send))
        except Exception:   # noqa: BLE001  the server may raise for the lost client; the work must not care
            pass


class Import(Base):
    def setUp(self):
        super().setUp()
        self.gate, self.real = threading.Event(), workspace_mod.import_bytes
        self.addCleanup(self.gate.set)
        self.addCleanup(setattr, workspace_mod, "import_bytes", self.real)

    def slow(self):
        def held(data, suffix):
            self.gate.wait(10)
            return self.real(data, suffix)
        workspace_mod.import_bytes = held

    def test_a_slow_import_answers_at_once_and_finishes_with_nobody_watching(self):
        self.slow()
        t0 = time.time()
        r = self.c.put("/api/works/import", params={"name": "b.txt", "rights_confirmed": "true"}, content=BOOK.encode())
        self.assertLess(time.time() - t0, 3)
        self.assertEqual(r.status_code, 202, r.text)
        imp = r.json()["import"]
        self.assertEqual((imp["state"], imp["name"]), ("running", "b.txt"))
        self.assertIn(("import", "running"), self.kinds())
        self.assertEqual(self.c.get("/api/works").json(), [])
        self.gate.set()
        self.ws.wait_import(imp["id"])                       # nobody polled in between
        done = self.c.get(f"/api/imports/{imp['id']}").json()
        self.assertEqual(done["state"], "done")
        self.assertEqual(self.c.get(f"/api/works/{done['work_id']}").json()["title"], "灯台の一巻")
        self.assertEqual(self.c.get("/api/imports").json()["imports"], [])
        self.assertEqual(list((self.settings.data_dir / "imports").iterdir()), [])     # the upload is not kept

    def test_a_request_cut_off_after_the_upload_still_imports_the_book(self):
        self.slow()
        threading.Timer(0.3, self.gate.set).start()
        self.cut_off("PUT", "/api/works/import", BOOK.encode(), b"name=b.txt&rights_confirmed=true")
        until(self, lambda: self.c.get("/api/works").json())
        self.assertEqual(self.c.get("/api/works").json()[0]["title"], "灯台の一巻")

    def test_an_import_cut_by_a_restart_is_read_again_by_the_server(self):
        self.slow()
        imp = self.c.put("/api/works/import", params={"name": "b.txt", "rights_confirmed": "true"}, content=BOOK.encode()).json()["import"]
        workspace_mod.import_bytes = self.real               # the old worker is lost with the old process
        self.boot()
        self.ws.wait_import(imp["id"])
        self.assertEqual(self.c.get(f"/api/imports/{imp['id']}").json()["state"], "done")
        self.gate.set()

    def test_a_slow_import_that_fails_is_shown_until_dismissed(self):
        self.slow()
        imp = self.c.put("/api/works/import", params={"name": "b.txt", "rights_confirmed": "true"}, content=b"\n\n").json()["import"]
        self.gate.set()
        self.ws.wait_import(imp["id"])
        got = self.c.get("/api/imports").json()["imports"]
        self.assertEqual([(i["state"], i["error"]["code"]) for i in got], [("failed", "no_text")])
        self.assertIn(("import", "failed"), self.kinds())
        self.c.delete(f"/api/imports/{imp['id']}")
        self.assertEqual(self.c.get("/api/imports").json()["imports"], [])


class Narration(Base):
    hold = ("sonic.generate.batch",)

    def test_retake_survives_disconnect_restart_and_refreshes_only_this_chapter(self):
        self.fake.hold.clear()
        wid = self.book()
        path = f"/api/works/{wid}"
        flow_help.narrate(self.c, wid)
        flow_help.wait(self.app, wid)
        flow_help.export(self.c, wid)
        flow_help.wait(self.app, wid)
        self.assertEqual(self.c.get(path + "/m4b").status_code, 200)
        first = self.ws.chapter_audio(wid, 0)
        script = self.c.get(path + "/chapters/1/script").json()
        edit = {"chapter": 1, "line": script["lines"][1]["id"], "revision": script["revision"], "voice_id": "fake-narrator-2"}
        self.fake.hold.add("sonic.generate.batch")
        self.cut_off("POST", path + "/generate", json.dumps({"edit": edit}).encode(), headers=[(b"content-type", b"application/json")])
        self.assertTrue(self.fake.entered.wait(5))
        self.assertIn(("narration", "running"), self.kinds())
        self.assertEqual(self.c.put(path + "/narration", json={"use_cast": False}).status_code, 409)
        old = self.fake
        self.fake = Gate()
        self.fakes.append(self.fake)
        self.boot()
        self.assertEqual(self.c.get(path).json()["progress"]["scope"], "chapter")
        self.assertEqual(self.c.get(path).json()["progress"]["state"], "paused")
        self.c.post(path + "/generate", json={"scope": "chapter"})
        self.ws.wait(wid)
        old.release.set()
        self.assertEqual(self.ws.chapter_audio(wid, 0), first)
        self.assertEqual(self.c.get(path).json()["m4b"]["state"], "none")
        self.assertEqual(self.c.get(path + "/chapters/1/script").json()["lines"][1]["voice"], "偽の声 B（試験用）")
        self.assertEqual(len(self.fake.calls), 1)
        self.assertEqual(len(self.fake.calls[0]["body"]["items"]), 1)

    def test_narration_and_m4b_run_without_the_page_and_survive_a_cut_request_and_a_restart(self):
        wid = self.book()
        self.cut_off("POST", f"/api/works/{wid}/flow", json.dumps({"from": "narration", "to": "narration"}).encode(), headers=[(b"content-type", b"application/json")])
        self.assertTrue(self.fake.entered.wait(5), "the cut-off request did not start the run")
        self.assertEqual(self.kinds(), {("flow", "running")})     # one item for the book: its steps are not listed beside it
        # the server stops while the batch is in flight: the job is shown as stopped and one press continues it
        old = self.fake
        self.fake = Gate()
        self.fakes.append(self.fake)
        self.boot()
        old.release.set()
        self.assertEqual(self.c.get(f"/api/works/{wid}").json()["progress"]["state"], "paused")
        self.assertEqual(self.kinds(), {("flow", "paused")})
        self.assertEqual(flow_help.flow(self.c, wid)["next"]["reason"], "resume")
        self.assertEqual(self.c.post(f"/api/works/{wid}/flow/resume").status_code, 202)   # one press, the range is remembered
        flow_help.wait(self.app, wid)
        self.assertIsNone(flow_help.flow(self.c, wid)["run"])
        d = self.c.get(f"/api/works/{wid}").json()
        self.assertEqual((d["state"], d["m4b"]["state"]), ("done", "none"))
        # M4B: started by a request that is cut off, built anyway
        self.cut_off("POST", f"/api/works/{wid}/flow", json.dumps({"from": "export", "to": "export"}).encode(),
                     headers=[(b"content-type", b"application/json")])
        until(self, lambda: self.c.get(f"/api/works/{wid}").json()["m4b"]["state"] != "none")
        flow_help.wait(self.app, wid)
        self.assertEqual(self.c.get(f"/api/works/{wid}").json()["m4b"]["state"], "ready")
        self.assertEqual(self.c.get(f"/api/works/{wid}/m4b").content[4:8], b"ftyp")

    def test_an_m4b_build_cut_by_a_restart_is_interrupted_and_can_be_started_again(self):
        self.fake.hold = set()
        wid = self.book()
        flow_help.narrate(self.c, wid)
        flow_help.wait(self.app, wid)
        from backend import generate
        gate, real = threading.Event(), generate.export_m4b
        self.addCleanup(setattr, generate, "export_m4b", real)
        self.addCleanup(gate.set)
        generate.export_m4b = lambda *a, **k: (gate.wait(10), real(*a, **k))[1]
        flow_help.export(self.c, wid)
        until(self, lambda: self.c.get(f"/api/works/{wid}").json()["m4b"]["state"] == "building")
        self.assertEqual(self.kinds(), {("flow", "running")})
        generate.export_m4b = real
        self.boot()                                          # restart: the builder is gone
        self.assertEqual(self.c.get(f"/api/works/{wid}").json()["m4b"]["state"], "interrupted")
        self.assertEqual(self.kinds(), {("flow", "paused")})
        self.assertEqual(self.c.post(f"/api/works/{wid}/flow/resume").status_code, 202)
        flow_help.wait(self.app, wid)
        self.assertEqual(self.c.get(f"/api/works/{wid}").json()["m4b"]["state"], "ready")
        gate.set()


class Analysis(Base):
    def test_analysis_started_by_a_cut_request_finishes_and_a_restart_shows_it_resumable(self):
        wid = self.book()
        self.cut_off("POST", f"/api/works/{wid}/flow", json.dumps({"from": "speakers", "to": "speakers"}).encode(),
                     headers=[(b"content-type", b"application/json")])
        until(self, lambda: self.c.get(f"/api/works/{wid}/speakers/analysis").json()["state"] != "none")
        flow_help.wait(self.app, wid)
        self.assertEqual(self.c.get(f"/api/works/{wid}/speakers/analysis").json()["state"], "succeeded")
        # a run that the restart caught in the middle
        with self.app.state.speakers.store.engine.begin() as c:
            from backend.store import jobs
            c.execute(jobs.update().where(jobs.c.kind == "analysis").values(state="running"))
        self.boot()
        st = self.c.get(f"/api/works/{wid}/speakers/analysis").json()
        self.assertEqual((st["state"], st["can_resume"]), ("interrupted", True))
        self.assertIn(("analysis", "paused"), self.kinds())
        flow_help.analyse(self.c, wid)
        flow_help.wait(self.app, wid)
        self.assertEqual(self.c.get(f"/api/works/{wid}/speakers/analysis").json()["state"], "succeeded")


class Voices(Base):
    hold = ("sonic.voice.cast",)

    def start(self, **extra):
        r = self.c.post("/api/cv/drafts", json={"method": "description", "description": "30歳の女性。落ち着いた声。", **extra})
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    def test_the_draft_waits_for_the_choice_and_the_server_carries_on_from_it(self):
        wid = self.book()
        cid = self.c.post(f"/api/works/{wid}/speakers/characters", json={"name": "汐里"}).json()["id"]
        q = self.sv._doc(wid)[1].quotes[0]
        self.c.put(f"/api/works/{wid}/speakers/lines/{q.utt_ids[0]}", json={"speaker": cid})
        ctx = {"for_person": {"work_id": wid, "id": cid, "name": "汐里", "series_id": None}}
        d = self.start(name="汐里", context=ctx)
        self.assertEqual(d["state"], "running")
        self.assertIn(("voice", "running"), self.kinds())
        self.fake.release.set()
        self.cv.wait(d["id"])                                # nobody read the state while it was made
        # a page that comes back (or another device) finds it waiting for the choice, with where it came from
        (found,) = self.c.get("/api/cv/drafts").json()["drafts"]
        self.assertEqual((found["id"], found["state"], found["context"], len(found["candidates"])), (d["id"], "ready", ctx, 3))
        self.assertIn(("voice", "waiting_choice"), self.kinds())
        # the choice: one request, cut off. Registering in SonicForge, the ledger and the casting follow on the server.
        self.fake.release.clear(); self.fake.entered.clear()
        body = json.dumps({"name": "汐里の声", "candidate": 2, "assign_to": {"work_id": wid, "character_id": cid}}).encode()
        self.cut_off("POST", f"/api/cv/drafts/{d['id']}/save", body, headers=[(b"content-type", b"application/json")])
        self.assertTrue(self.fake.entered.wait(5))
        self.assertEqual(self.c.get(f"/api/cv/drafts/{d['id']}").json()["state"], "saving")
        self.assertEqual(self.c.get("/api/cv/voices").json()["voices"], [])
        self.fake.release.set()
        self.cv.wait(d["id"])
        done = self.c.get(f"/api/cv/drafts/{d['id']}").json()
        self.assertEqual((done["state"], done["assign_error"]), ("saved", None))
        (cv,) = self.c.get("/api/cv/voices").json()["voices"]
        self.assertEqual((cv["id"], cv["name"], cv["used_by"]), (done["cv_id"], "汐里の声", 1))
        cast = {r["name"]: r for r in self.c.get(f"/api/works/{wid}/speakers/cast-voices").json()["characters"]}
        self.assertEqual(cast["汐里"]["cv"]["id"], cv["id"])      # cast by the server, not by a second call of the page
        self.assertEqual(self.c.get("/api/cv/drafts").json()["drafts"], [])

    def test_a_slow_save_answers_202_and_a_failed_registration_returns_to_the_choice(self):
        d = self.start()
        self.fake.release.set(); self.cv.wait(d["id"])
        self.fake.release.clear()
        t0 = time.time()
        r = self.c.post(f"/api/cv/drafts/{d['id']}/save", json={"name": "声"})
        self.assertLess(time.time() - t0, 3)
        self.assertEqual((r.status_code, r.json()["draft"]["state"]), (202, "saving"))
        self.assertEqual(self.c.post(f"/api/cv/drafts/{d['id']}/save", json={"name": "声"}).json()["detail"]["code"], "draft_not_ready")
        self.fake.unavailable = True                          # SonicForge goes away before it answers
        orig = FakeSonicForge.call
        self.fake.release.set(); self.cv.wait(d["id"])
        back = self.c.get(f"/api/cv/drafts/{d['id']}").json()
        if back["state"] == "saved":                         # the held call had already passed the check: also fine
            return
        self.assertEqual((back["state"], bool(back["error"]), len(back["candidates"])), ("ready", True, 3))
        self.fake.unavailable = False
        self.assertIs(orig, FakeSonicForge.call)
        r = self.c.post(f"/api/cv/drafts/{d['id']}/save", json={"name": "声"})
        self.cv.wait(d["id"])
        self.assertEqual(self.c.get(f"/api/cv/drafts/{d['id']}").json()["state"], "saved")

    def test_a_restart_fails_a_running_draft_and_returns_a_saving_one_to_the_choice(self):
        running = self.start()
        self.assertTrue(self.fake.entered.wait(5))
        old = self.fake
        self.fake = Gate()
        self.fakes.append(self.fake)
        self.boot()
        old.release.set()
        got = self.c.get(f"/api/cv/drafts/{running['id']}").json()
        self.assertEqual((got["state"], got["error"]["code"], got["input"]["description"]), ("failed", "interrupted", "30歳の女性。落ち着いた声。"))
        self.assertIn(("voice", "failed"), self.kinds())
        d = self.start(discard=running["id"])                 # "make it again" drops the failed one on the server
        self.cv.wait(d["id"])
        self.assertEqual([x["id"] for x in self.c.get("/api/cv/drafts").json()["drafts"]], [d["id"]])
        self.cv._patch_draft(d["id"], expect="ready", state="saving")
        self.boot()
        got = self.c.get(f"/api/cv/drafts/{d['id']}").json()
        self.assertEqual((got["state"], got["error"]["code"], len(got["candidates"])), ("ready", "interrupted", 3))
        self.assertEqual(self.c.post(f"/api/cv/drafts/{d['id']}/save", json={"name": "声"}).status_code, 201)

    def test_the_typed_line_preview_is_a_job_too(self):
        d = self.start()
        self.fake.release.set(); self.cv.wait(d["id"])
        cv = self.c.post(f"/api/cv/drafts/{d['id']}/save", json={"name": "声"}).json()
        self.assertEqual(self.c.get(f"/api/cv/voices/{cv['id']}/preview/state").json()["state"], "none")
        self.fake.hold, self.fake.hold_stages = {"sonic.generate.batch"}, ()
        self.fake.release.clear()
        t0 = time.time()
        r = self.c.post(f"/api/cv/voices/{cv['id']}/preview", json={"text": "試しに読みます。"})
        self.assertLess(time.time() - t0, 3)
        self.assertEqual(r.json()["state"], "running")
        self.fake.release.set()
        self.cv.wait(f"preview:{cv['id']}")
        self.assertEqual(self.c.get(f"/api/cv/voices/{cv['id']}/preview/state").json()["state"], "ready")
        self.assertEqual(self.c.get(f"/api/cv/voices/{cv['id']}/preview").content[:4], b"RIFF")


class Quick(Base):
    def test_start_requests_answer_quickly_while_the_work_is_held(self):
        """Narration, analysis and M4B starts return while SonicForge is still busy (nothing waits in the request)."""
        self.fake.hold = {"sonic.generate.batch"}
        wid = self.book()
        t0 = time.time()
        self.assertEqual(flow_help.narrate(self.c, wid, "preview").json()["run"]["state"], "running")
        self.assertLess(time.time() - t0, 2)
        self.assertEqual(self.c.get("/api/activity").json()["running"], 1)
        self.fake.release.set()
        flow_help.wait(self.app, wid)


if __name__ == "__main__":
    unittest.main()
