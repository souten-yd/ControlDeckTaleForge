"""Speaker analysis of several books: one request puts them in a line and the server reads them one after another.

Purpose: the user does not open each book to press 「調べ直す」 (2027-01-02 「作品を一個ずつ調べ直すのではなく、キューとして
投入できるように」). Evaluation: the real app with an AI that waits at a gate, so "its turn" and "waiting" can be observed:
order, never two at once, a failed book lets the next one begin, leaving the line keeps the earlier result, a restart shows
the waiting ones as resumable, the model is read when the turn comes, and the waiting books hold one Host Job together (the
Host allows 8 running ones per user). Target: backend/speakers/service.py (_take_turn,
start_many), backend/app.py (host_ai, activity). NOT covered: a real Host. Fixture text is self-written.
"""
import json
import tempfile
import threading
import unittest
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import Settings
from backend.delegation import FakeSonicForge
from backend.host import LineKey
from backend.speakers.ai import AIError, FakeAI
from backend.store import Store
from tests.test_host_wiring import BASE, FakeHost
from tests.test_server_side_jobs import BOOK, until


class Line(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.settings = Settings(data_dir=Path(self.tmp.name), fake_sonic=True)
        self.gate, self.lock = threading.Event(), threading.Lock()
        self.now, self.most, self.fail = 0, 0, 0
        self.addCleanup(lambda: [t.join(5) for t in threading.enumerate() if t.name.startswith("speakers-")])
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
        self.sv = self.app.state.speakers
        self.sv.backoff = 0
        self.c = TestClient(self.app)

    def books(self, n):
        out = []
        for i in range(n):
            r = self.c.put("/api/works/import", params={"name": f"b{i}.txt", "rights_confirmed": "true"}, content=BOOK.encode())
            self.assertEqual(r.status_code, 201, r.text)
            out.append(r.json()["id"])
        return out

    def state(self, w):
        return self.c.get(f"/api/works/{w}/speakers/analysis").json()

    def states(self, ids):
        return [self.state(w)["state"] for w in ids]

    def line(self, ids):
        r = self.c.post("/api/speakers/line", json={"work_ids": ids})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def finish(self, ids):
        self.gate.set()
        for w in ids:
            self.sv.wait(w)

    def test_several_books_are_read_one_after_another_with_nobody_watching(self):
        ids = self.books(3)
        got = self.line(ids)
        self.assertEqual([x["work_id"] for x in got["line"]], ids)
        self.assertEqual(got["refused"], [])
        self.assertEqual(self.states(ids), ["running", "queued", "queued"])
        self.assertEqual([self.state(w).get("ahead") for w in ids], [None, 1, 2])
        act = self.c.get("/api/activity").json()
        self.assertEqual([(i["state"], i["ahead"]) for i in act["items"]], [("running", None), ("queued", 1), ("queued", 2)])
        self.assertEqual(act["running"], 3)
        self.finish(ids)
        self.assertEqual(self.states(ids), ["succeeded"] * 3)
        self.assertEqual(self.most, 1)
        self.assertEqual(self.sv.line(), {"line": []})

    def test_pressing_each_book_joins_the_same_line_and_twice_is_once(self):
        a, b = self.books(2)
        for w in (b, a, a):
            self.c.post(f"/api/works/{w}/speakers/analysis", json={})
        self.line([a, b])
        self.assertEqual([x["work_id"] for x in self.sv.line()["line"]], [b, a])
        self.assertEqual([i["work_id"] for i in self.c.get("/api/activity").json()["items"]], [b, a])
        self.assertEqual(len(self.sv.repo.runs_of(a)), 1)

    def test_a_book_that_fails_or_cannot_start_does_not_hold_up_the_others(self):
        a, b = self.books(2)
        self.fail = 1
        got = self.line([a, "gone", b])
        self.assertEqual(got["refused"], [{"work_id": "gone", "code": "not_found"}])
        self.finish([a, b])
        self.assertEqual(self.states([a, b]), ["failed", "succeeded"])

    def test_leaving_the_line_keeps_what_was_there(self):
        a, b, c = self.books(3)
        self.gate.set()
        self.line([b])
        self.sv.wait(b)
        before = self.sv.repo.runs_of(b)[0]["id"]
        self.gate.clear()
        self.line([a, b, c])                                 # b was finished: asked again, so it is a new run
        self.assertEqual(self.states([a, b, c]), ["running", "queued", "queued"])
        st = self.c.post(f"/api/works/{b}/speakers/analysis/stop").json()
        self.assertEqual((st["state"], st["run_id"]), ("succeeded", before))
        self.assertEqual(self.state(c)["ahead"], 1)
        self.assertEqual(self.c.delete(f"/api/works/{c}").status_code, 200)   # a waiting book can be deleted
        self.finish([a])
        self.assertEqual(self.states([a, b]), ["succeeded", "succeeded"])
        self.assertEqual(self.sv.line(), {"line": []})

    def test_after_a_restart_the_waiting_books_are_resumable_in_one_request(self):
        ids = self.books(2)
        self.line(ids)
        old = self.sv
        self.boot()
        self.assertEqual(self.states(ids), ["interrupted", "interrupted"])
        self.assertTrue(self.state(ids[1])["can_resume"])
        for w in ids:                                        # the "previous process" ends
            old._runs[w]["stop"].set()
        with old._turn:
            old._turn.notify_all()
        self.gate.set()
        for w in ids:
            old.wait(w)
        self.line(ids)
        self.finish(ids)
        self.assertEqual(self.states(ids), ["succeeded", "succeeded"])
        self.assertEqual([len(self.sv.repo.runs_of(w)) for w in ids], [1, 1])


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
        c, sv = TestClient(app), app.state.speakers
        ids = [c.put("/api/works/import", params={"name": f"{i}.txt", "rights_confirmed": "true"}, content=BOOK.encode()).json()["id"]
               for i in range(10)]
        c.put("/api/ui/preferences", json={"llm_model": "first"})

        def jobs():
            """Host Jobs opened so far (body, token) and how many are still running. The Host allows 8 running ones."""
            opened = [(json.loads(q.content), q.headers["authorization"]) for q in host.requests
                      if q.method == "POST" and q.url.path == f"{BASE}/jobs"]
            return opened, len(opened) - sum(1 for u in host.job_updates if u.get("status"))
        r = c.post("/api/speakers/line", json={"work_ids": ids}, headers=self.AUTH)
        self.assertEqual((r.status_code, r.json()["refused"]), (200, []), r.text)
        opened, running = jobs()
        self.assertEqual((len(opened), running), (2, 2))     # the book being read, and one for all that wait
        until(self, lambda: asked)
        c.post(f"/api/works/{ids[9]}/speakers/analysis/stop", headers=self.AUTH)
        self.assertEqual(jobs()[1], 2)                       # others still wait
        c.put("/api/ui/preferences", json={"llm_model": "other"})
        gate.set()
        for w in ids:
            sv.wait(w)
        self.assertEqual((asked[0], asked[-1]), ("first", "other"))
        opened, running = jobs()
        self.assertEqual((len(opened), running), (10, 0))    # nine read, one shared; none left open
        later = opened[2:]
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
