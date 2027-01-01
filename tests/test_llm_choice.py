"""Choosing the LLM that judges the speakers (any local LLM registered in ControlDeck), and waiting while it wakes.

Purpose: the model chosen in the settings reaches the Host's `ai/complete` as `model`; without a readable list the run
uses the Host's default; a chosen model that ControlDeck no longer lists falls back to the default and says so once;
a model that cannot think is never asked to; while a stopped model wakes inside the first call the status says
`waking` (a wait with a reason), and only a real refusal or timeout becomes a failure.
Evaluation: a recording fake Host (httpx.MockTransport) with `/ai/models` and `/ai/complete`.
Target: backend/speakers/ai.py (HostAI.model, host_models), backend/workspace.py (llm_choice, prefs), backend/app.py
(host_ai factory, /api/llm-models), backend/speakers/service.py (status.llm). Basis: ControlDeck addon_runtime/ai.py
(#1143: GET /ai/models -> {"models": [{alias, display_name, runtime, loaded, thinking, vision, context_tokens}]},
`model` on /ai/complete, 400/403 for a model that is not a registered local one). NOT covered: a real Host and the
real waking time. Fixture text is self-written.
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

from backend.app import create_app
from backend.config import Settings
from backend.speakers import models as speaker_models
from backend.speakers.ai import AIError, HostAI
from backend.store import Store

BOOK = "みなとの灯台\n架空 作者\n\n第一章　朝［＃「第一章　朝」は中見出し］\n\n　灯台守の朝は早い。\n「おはよう」と少女は言った。\n　海は静かだった。\n「いい天気」\n"
BASE = "/api/v1/addon-runtime/tale-forge"
HEAD = {"Authorization": "Bearer from-the-host-proxy", "X-Control-Deck-Addon-ID": "tale-forge"}
MODELS = [
    {"alias": "qwen4-35b-a3b", "display_name": "Qwen4 35B", "runtime": "llama.cpp", "loaded": True, "thinking": True, "vision": False, "context_tokens": 131072},
    {"alias": "small-4b", "display_name": "Small 4B", "runtime": "strata", "loaded": False, "thinking": False, "vision": False, "context_tokens": 32768},
]


class FakeHost:
    def __init__(self, models=MODELS, models_status=200, complete_status=200):
        self.models, self.models_status, self.complete_status = models, models_status, complete_status
        self.completes: list[dict] = []
        self.model_reads: list[str] = []
        self.finished: list[dict] = []
        self.gate = None            # a threading.Event: the first completion waits for it (the model is "waking")

    def __call__(self, r: httpx.Request) -> httpx.Response:
        path = r.url.path
        if path == f"{BASE}/jobs":
            return httpx.Response(201, json={"created": True, "job": {"id": "job-1"}, "access_token": "job-tok",
                                             "expires_at": int(time.time()) + 3600})
        if path == f"{BASE}/ai/models":
            self.model_reads.append(r.headers["authorization"])
            if self.models_status != 200:
                return httpx.Response(self.models_status, json={"detail": "Not Found"})
            return httpx.Response(200, json={"models": self.models})
        if path == f"{BASE}/ai/complete":
            first = not self.completes
            self.completes.append(json.loads(r.content))
            if first and self.gate is not None:
                self.gate.wait(10)
            if self.complete_status != 200:
                return httpx.Response(self.complete_status, json={"detail": "refused"})
            return httpx.Response(200, json={"content": "{}", "execution_policy": "local_only", "provenance": {"model": "m"}})
        if r.method == "PATCH":
            self.finished.append(json.loads(r.content))
            return httpx.Response(200, json={})
        return httpx.Response(200, json={"cancel_requested": False})


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        none = mock.patch.object(speaker_models, "MEASURED", ())     # no measured model: nothing is recommended, nobody reads twice
        none.start()
        self.addCleanup(none.stop)
        self.settings = Settings(data_dir=Path(self.tmp.name), host_url="http://host.test", narrator_voice_id="voice:n")
        self.host = FakeHost()
        self.app = create_app(self.settings, Store(self.settings.db_path))
        self.app.state.workspace._host_transport = httpx.MockTransport(lambda r: self.host(r))
        self.sv = self.app.state.speakers
        self.sv.backoff = 0
        self.sv.wait_limit = 0.05      # an outage that never ends must fail fast in tests (the real limit is 6 hours)
        self.c = TestClient(self.app)
        self.wid = self.c.put("/api/works/import", params={"name": "m.txt", "rights_confirmed": "true"}, content=BOOK.encode()).json()["id"]

    def choose(self, alias):
        return self.c.put("/api/ui/preferences", json={"llm_model": alias}).json()["llm_model"]

    def start(self):
        r = self.c.post(f"/api/works/{self.wid}/speakers/analysis", json={}, headers=HEAD)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def run_all(self):
        self.start()
        self.sv.wait(self.wid)
        return self.c.get(f"/api/works/{self.wid}/speakers/analysis").json()


class Choosing(Base):
    def test_the_list_is_read_with_the_request_credential_and_nothing_is_chosen_by_default(self):
        got = self.c.get("/api/llm-models", headers=HEAD).json()
        self.assertEqual((got["source"], got["selected"], got["removed"]), ("host", "", None))
        self.assertEqual([(m["alias"], m["display_name"], m["loaded"], m["thinking"], m["context_tokens"]) for m in got["models"]],
                         [("qwen4-35b-a3b", "Qwen4 35B", True, True, 131072), ("small-4b", "Small 4B", False, False, 32768)])
        self.assertEqual(self.host.model_reads, ["Bearer from-the-host-proxy"])
        # outside the Host (no token) the list is simply not available
        out = self.c.get("/api/llm-models").json()
        self.assertEqual((out["source"], out["reason"], out["models"]), ("unavailable", "not_configured", []))

    def test_only_a_well_formed_alias_is_saved(self):
        self.assertEqual(self.choose("qwen4-35b-a3b"), "qwen4-35b-a3b")
        self.assertEqual(self.choose("../etc/passwd"), "")
        self.assertEqual(self.choose(""), "")

    def test_default_sends_no_model(self):
        st = self.run_all()
        self.assertTrue(self.host.completes)
        self.assertTrue(all("model" not in b for b in self.host.completes))
        self.assertEqual((st["llm"]["alias"], st["llm"]["waking"]), ("", False))

    def test_the_chosen_model_reaches_the_host_and_one_that_cannot_think_is_never_asked_to(self):
        self.choose("small-4b")
        st = self.run_all()
        self.assertTrue(self.host.completes)
        self.assertEqual({b.get("model") for b in self.host.completes}, {"small-4b"})
        self.assertFalse(any(b["thinking"] for b in self.host.completes))
        self.assertTrue(all(b["local_only"] is True and b["require_provenance"] is True for b in self.host.completes))
        self.assertEqual((st["llm"]["alias"], st["llm"]["display_name"], st["llm"]["thinking"]), ("small-4b", "Small 4B", False))
        self.assertEqual(self.host.model_reads, ["Bearer job-tok"])      # read with the run's own Host Job credential
        # a model that can think is asked to where the pipeline wants it
        self.host.completes.clear()
        self.choose("qwen4-35b-a3b")
        self.c.post(f"/api/works/{self.wid}/speakers/analysis", json={"fresh": True}, headers=HEAD)
        self.sv.wait(self.wid)
        self.assertEqual({b.get("model") for b in self.host.completes}, {"qwen4-35b-a3b"})
        self.assertTrue(any(b["thinking"] for b in self.host.completes))

    def test_with_nothing_chosen_the_best_measured_model_is_used_and_a_choice_still_wins(self):
        from backend.speakers import models
        with mock.patch.object(models, "MEASURED", ((r"small", 0.97, 9), (r"qwen4", 0.96, 9))):
            got = self.c.get("/api/llm-models", headers=HEAD).json()
            self.assertEqual((got["selected"], got["recommended"], [m["accuracy"] for m in got["models"]]), ("", "small-4b", [0.96, 0.97]))
            self.run_all()
            self.assertEqual(self.host.completes[0]["model"], "small-4b")
            self.assertEqual({b.get("model") for b in self.host.completes}, {"small-4b", "qwen4-35b-a3b"})   # the other reads once more
            self.host.completes.clear()
            self.choose("qwen4-35b-a3b")
            self.c.post(f"/api/works/{self.wid}/speakers/analysis", json={"fresh": True}, headers=HEAD)
            self.sv.wait(self.wid)
            self.assertEqual(self.host.completes[0]["model"], "qwen4-35b-a3b")

    def test_a_model_nobody_measured_is_not_recommended(self):
        from backend.speakers import models
        row = {"alias": "new-9b", "display_name": "New 9B", "loaded": True}
        with mock.patch.object(models, "MEASURED", ((r"known", 0.9, 9),)):
            self.assertEqual(models.recommend([row]), "")
            self.assertIsNone(models.accuracy(row))
            self.assertEqual(models.recommend([row, {**row, "alias": "known-1", "loaded": False}]), "known-1")

    def test_without_a_readable_list_the_run_uses_what_was_saved_or_the_default(self):
        self.host.models_status = 404                       # a Host older than the model list
        got = self.c.get("/api/llm-models", headers=HEAD).json()
        self.assertEqual((got["source"], got["reason"], got["selected"]), ("unavailable", "http_404", ""))
        st = self.run_all()
        self.assertTrue(self.host.completes)
        self.assertTrue(all("model" not in b for b in self.host.completes))
        self.assertIn(st["state"], ("succeeded", "failed"))
        self.assertNotIn("http_404", json.dumps(st))        # the missing list is not the run's failure
        self.choose("qwen4-35b-a3b")                        # a saved choice is not thrown away just because the list is down
        self.assertEqual(self.c.get("/api/llm-models", headers=HEAD).json()["selected"], "qwen4-35b-a3b")

    def test_a_model_that_is_gone_falls_back_to_the_default_and_says_so_once(self):
        self.choose("retired-model")
        got = self.c.get("/api/llm-models", headers=HEAD).json()
        self.assertEqual((got["selected"], got["removed"]), ("", "retired-model"))
        self.assertEqual(self.c.get("/api/ui/preferences").json()["llm_model"], "")
        self.assertIsNone(self.c.get("/api/llm-models", headers=HEAD).json()["removed"])
        # the same at the start of a run: it runs on the default and the status carries the notice
        self.choose("retired-model")
        st = self.run_all()
        self.assertTrue(all("model" not in b for b in self.host.completes))
        self.assertEqual((st["llm"]["alias"], st["llm"]["removed"]), ("", "retired-model"))

    def test_a_model_the_host_refuses_is_a_named_failure_not_a_retry(self):
        self.choose("small-4b")
        self.host.complete_status = 400
        st = self.run_all()
        self.assertEqual(st["state"], "failed")
        self.assertTrue(st["error"].startswith("model_rejected"))
        self.assertEqual(len(self.host.completes), 1)


class Waking(Base):
    def test_a_stopped_model_is_waking_until_its_first_answer_and_a_loaded_one_never_is(self):
        self.choose("small-4b")                             # loaded: False
        self.host.gate = threading.Event()
        self.start()
        for _ in range(100):
            if self.host.completes:
                break
            time.sleep(0.05)
        st = self.c.get(f"/api/works/{self.wid}/speakers/analysis").json()
        self.assertEqual((st["state"], st["llm"]["waking"], st.get("error")), ("running", True, None))
        self.assertEqual(self.host.completes[0]["timeout_seconds"], 300)     # the first call has room for the wake
        self.host.gate.set()
        self.sv.wait(self.wid)
        st = self.c.get(f"/api/works/{self.wid}/speakers/analysis").json()
        self.assertFalse(st["llm"]["waking"])
        self.assertLess(min(b["timeout_seconds"] for b in self.host.completes[1:]), 300)   # later plain calls keep their own limit
        # a model that is already up
        self.choose("qwen4-35b-a3b")
        self.host.completes.clear()
        self.host.gate = threading.Event()
        self.c.post(f"/api/works/{self.wid}/speakers/analysis", json={"fresh": True}, headers=HEAD)
        for _ in range(100):
            if self.host.completes:
                break
            time.sleep(0.05)
        self.assertFalse(self.c.get(f"/api/works/{self.wid}/speakers/analysis").json()["llm"]["waking"])
        self.host.gate.set()
        self.sv.wait(self.wid)

    def test_a_timeout_or_refusal_is_a_failure_with_its_own_code(self):
        self.host.complete_status = 504
        st = self.run_all()
        self.assertEqual(st["state"], "failed")
        self.assertTrue(st["error"].startswith("http_504"))
        self.assertFalse(st["llm"]["waking"])


class Client(unittest.TestCase):
    def test_model_rejected_only_when_a_model_was_named(self):
        ai = HostAI("http://h", lambda: "Bearer t", transport=httpx.MockTransport(lambda r: httpx.Response(400, json={"detail": "x"})))
        with self.assertRaises(AIError) as cm:
            ai.complete([], max_tokens=10)
        self.assertEqual(cm.exception.code, "http_400")
        ai = HostAI("http://h", lambda: "Bearer t", model="gone", transport=httpx.MockTransport(lambda r: httpx.Response(403, json={"detail": "x"})))
        with self.assertRaises(AIError) as cm:
            ai.complete([], max_tokens=10)
        self.assertEqual((cm.exception.code, cm.exception.retryable), ("model_rejected", False))


if __name__ == "__main__":
    unittest.main()
