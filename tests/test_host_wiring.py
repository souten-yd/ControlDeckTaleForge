"""Host wiring (TF1 host-wiring): one Host Job per run, the job-scoped credential, delegation of
`sonic.generate.batch`, receiving the audio through the Host, progress, cancel, and long-book M4B.

Purpose: the real-Host path behaves as the ControlDeck contract says, with the Host and SonicForge
replaced by a recording fake Host (httpx.MockTransport). Basis: ControlDeck addon_runtime jobs/delegate
(v0.396 #1116 plus the asset-fetch route), docs/01 "Durable work", AGENTS "境界・安全".
Target: backend/host.py, backend/workspace.py (_run/_open_host_job), backend/generate.py (_pcm16),
backend/audio_package.py (per-chapter AAC). NOT covered: a real Host and a real SonicForge (see the runbook).
Fixture text is self-written (Aozora notation).
"""
import io
import json
import math
import struct
import subprocess
import tempfile
import time
import unittest
import wave
from unittest import mock
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from backend import audio_package, generate
from backend.app import create_app
from backend.config import Settings
from backend.delegation import DelegationError, HostDelegation
from backend.host import HostRuntime
from backend.store import Store
from tests import flow_help

BOOK = "みなとの灯台\n架空 作者\n\n第一章　朝［＃「第一章　朝」は中見出し］\n\n　灯台守の朝は早い。\n「おはよう」と少女は言った。\n　海は静かだった。\n「いい天気」\n　風が鳴っていた。\n"
BASE = "/api/v1/addon-runtime/tale-forge"


def wav_bytes(n=4800, rate=24000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", int(3000 * math.sin(i / 20))) for i in range(n)))
    return buf.getvalue()


class FakeHost:
    """Records every request. Behaves like the ControlDeck runtime routes (status codes and shapes)."""

    def __init__(self, *, expires_in=600, cancel_after=None, asset_status=200):
        self.requests: list[httpx.Request] = []
        self.expires_in, self.cancel_after, self.asset_status = expires_in, cancel_after, asset_status
        self.tokens = 0
        self.job_updates: list[dict] = []
        self.control_calls = 0
        self.batches = 0

    def token(self):
        self.tokens += 1
        return f"tok-{self.tokens}", int(time.time()) + self.expires_in

    def __call__(self, r: httpx.Request) -> httpx.Response:
        self.requests.append(r)
        path, method = r.url.path, r.method
        assert r.headers["x-control-deck-addon-id"] == "tale-forge"
        if path == f"{BASE}/jobs" and method == "POST":
            body = json.loads(r.content)
            assert body["local_only"] is True
            t, exp = self.token()
            return httpx.Response(201, json={"created": True, "job": {"id": "hostjob-1"}, "access_token": t, "expires_at": exp})
        if path.endswith("/credential/refresh"):
            t, exp = self.token()
            return httpx.Response(200, json={"access_token": t, "expires_at": exp})
        if path == f"{BASE}/jobs/hostjob-1" and method == "PATCH":
            self.job_updates.append(json.loads(r.content))
            return httpx.Response(200, json={"id": "hostjob-1"})
        if path.endswith("/control"):
            self.control_calls += 1
            cancel = self.cancel_after is not None and self.batches >= self.cancel_after
            return httpx.Response(200, json={"cancel_requested": cancel, "status": "running"})
        if "/delegate/sonic-forge/agent_tools/sonic.generate.batch" in path:
            body = json.loads(r.content)
            assert body["job_id"] == "hostjob-1" and body["local_only"] is True
            self.batches += 1
            items = [{"index": i, "task": "speech.tts.synthesize", "status": "succeeded", "asset_id": f"asset:u{self.batches}-{i}"}
                     for i, _ in enumerate(body["input"]["items"])]
            return httpx.Response(200, json={"result": {"items": items}, "delegation": {"local_only": True}})
        if "/delegate/sonic-forge/assets/" in path:
            assert r.url.params["job_id"] == "hostjob-1"
            if self.asset_status != 200:
                return httpx.Response(self.asset_status, json={"detail": {"code": "asset_not_delegated", "message": "no"}})
            return httpx.Response(200, content=wav_bytes())
        return httpx.Response(404, json={"detail": {"code": "unexpected", "message": path}})


class HostClient(unittest.TestCase):
    def test_job_is_local_only_and_credential_rolls_before_it_expires(self):
        host = FakeHost(expires_in=100)  # under the 300 s margin: every use refreshes first
        job = HostRuntime("http://host.test", transport=httpx.MockTransport(host)).open_job("Bearer incoming", "t")
        self.assertEqual(job.id, "hostjob-1")
        self.assertEqual(host.requests[0].headers["authorization"], "Bearer incoming")
        self.assertEqual(job.authorization(), "Bearer tok-2")
        self.assertTrue(host.requests[-1].url.path.endswith("/credential/refresh"))
        self.assertNotIn("incoming", job.authorization())

    def test_refresh_refused_fails_closed(self):
        def handler(r):
            if r.url.path.endswith("/jobs"):
                return httpx.Response(201, json={"created": True, "job": {"id": "j"}, "access_token": "t",
                                                 "expires_at": int(time.time()) + 10})
            return httpx.Response(401, json={"detail": "expired"})
        job = HostRuntime("http://host.test", transport=httpx.MockTransport(handler)).open_job("Bearer a", "t")
        with self.assertRaises(DelegationError):
            job.authorization()

    def test_unconfigured_and_refused(self):
        with self.assertRaises(DelegationError):
            HostRuntime("").open_job("Bearer a", "t")
        h = HostRuntime("http://host.test", transport=httpx.MockTransport(
            lambda r: httpx.Response(403, json={"detail": {"code": "x", "message": "m"}})))
        with self.assertRaises(Exception) as cm:
            h.open_job("Bearer a", "t")
        self.assertEqual(cm.exception.code, "x")

    def test_fetch_audio_goes_through_the_host_route_only(self):
        host = FakeHost()
        job = HostRuntime("http://host.test", transport=httpx.MockTransport(host)).open_job("Bearer a", "t")
        self.assertEqual(job.fetch_audio({"asset_id": "asset:u1-0"}, {})[:4], b"RIFF")
        last = host.requests[-1]
        self.assertEqual(last.url.host, "host.test")
        self.assertEqual(last.url.path, f"{BASE}/delegate/sonic-forge/assets/asset:u1-0/content")
        with self.assertRaises(ValueError):
            job.fetch_audio({"asset_id": None}, {})
        host.asset_status = 404
        with self.assertRaises(DelegationError) as cm:
            job.fetch_audio({"asset_id": "asset:zzz"}, {})
        self.assertEqual(cm.exception.code, "asset_not_delegated")


class Narration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.host = FakeHost()
        self.settings = Settings(data_dir=Path(self.tmp.name), host_url="http://host.test", narrator_voice_id="voice:narrator")

    def app(self):
        app = create_app(self.settings, Store(self.settings.db_path))
        ws = app.state.workspace
        ws._host_transport = httpx.MockTransport(self.host)
        c = TestClient(app)
        wid = c.put("/api/works/import", params={"name": "m.txt", "rights_confirmed": "true"}, content=BOOK.encode()).json()["id"]
        ws.wait = lambda w: app.state.flow.wait(w)      # these tests wait for the book's flow
        return c, ws, wid

    def statuses(self):
        """The final status of each Host Job, in the order they were closed: the step's own Job, then the one the
        line holds (always `succeeded`: it only carries the key)."""
        return [u["status"] for u in self.host.job_updates if "status" in u]

    HEAD = {"Authorization": "Bearer from-the-host-proxy", "X-Control-Deck-Addon-ID": "tale-forge"}

    def test_one_chapter_end_to_end_through_the_host(self):
        c, ws, wid = self.app()
        r = flow_help.narrate(c, wid, batch_size=3, headers=self.HEAD)
        self.assertEqual(r.status_code, 202, r.text)
        ws.wait(wid)
        d = c.get(f"/api/works/{wid}").json()
        self.assertEqual(d["state"], "done")
        flow_help.export(c, wid, headers=self.HEAD)
        c.app.state.flow.wait(wid, 60)
        self.assertEqual(c.get(f"/api/works/{wid}/m4b").content[4:8], b"ftyp")
        # the run uses only the job's own credential; the user's request token opens the job and no more
        mine = {(r.method, r.url.path.rsplit("/", 1)[-1]) for r in self.host.requests
                if r.headers["authorization"] == "Bearer from-the-host-proxy"}
        self.assertEqual(mine, {("POST", "jobs")})
        # the key the line holds (tok-1) opens the step's own Job and does nothing else; the work uses that Job's key
        jobs = [r for r in self.host.requests if r.url.path == f"{BASE}/jobs"]
        self.assertEqual([(r.headers["authorization"], json.loads(r.content).get("detached")) for r in jobs[:2]],
                         [("Bearer from-the-host-proxy", None), ("Bearer tok-1", True)])
        work = [r.headers["authorization"] for r in self.host.requests if "/delegate/" in r.url.path]
        self.assertTrue(work and all(u == "Bearer tok-2" for u in work))
        # every request stayed on the Host origin
        self.assertEqual({r.url.host for r in self.host.requests}, {"host.test"})
        last = next(u for u in self.host.job_updates if u.get("result"))
        self.assertEqual((last["status"], last["result"]["ok"]), ("succeeded", 2))
        self.assertEqual(self.statuses()[:2], ["succeeded", "succeeded"])     # both Jobs are closed
        self.assertTrue(any("progress" in u for u in self.host.job_updates) or len(self.host.job_updates) == 1)

    def test_no_host_token_means_a_named_failure_not_a_silent_fake(self):
        c, ws, wid = self.app()
        flow_help.narrate(c, wid, "preview")  # no Authorization from a Host proxy
        ws.wait(wid)
        d = c.get(f"/api/works/{wid}").json()
        self.assertNotEqual(d["state"], "done")
        self.assertEqual([r for r in self.host.requests], [])

    def test_a_foreign_authorization_without_the_addon_header_is_not_used(self):
        c, ws, wid = self.app()
        flow_help.narrate(c, wid, "preview", headers={"Authorization": "Bearer user"})
        ws.wait(wid)
        self.assertEqual(self.host.requests, [])

    def test_cancel_from_the_host_stops_after_the_batch_and_reports_canceled(self):
        self.host.cancel_after = 1
        c, ws, wid = self.app()
        patcher = mock.patch("backend.host.CONTROL_POLL_SEC", 0)
        patcher.start()
        self.addCleanup(patcher.stop)
        flow_help.narrate(c, wid, batch_size=2, headers=self.HEAD)
        ws.wait(wid)
        self.assertEqual(self.statuses()[0], "canceled")
        self.assertEqual(flow_help.flow(c, wid)["run"]["state"], "paused")     # a cancel in the Host's list stops the flow too
        self.assertEqual(c.get(f"/api/works/{wid}").json()["progress"]["state"], "paused")

    def test_asset_refused_by_the_host_fails_the_batch_with_a_reason(self):
        self.host.asset_status = 404
        c, ws, wid = self.app()
        flow_help.narrate(c, wid, "preview", headers=self.HEAD)
        ws.wait(wid)
        self.assertEqual(self.statuses()[0], "failed")
        self.assertNotEqual(c.get(f"/api/works/{wid}").json()["state"], "done")

    def test_delegation_uses_the_job_credential_callable(self):
        host = FakeHost()
        job = HostRuntime("http://host.test", transport=httpx.MockTransport(host)).open_job("Bearer a", "t")
        d = HostDelegation("http://host.test", job.authorization, transport=httpx.MockTransport(host))
        out = d.call("sonic-forge", "agent_tools", "sonic.generate.batch", {"items": [{"task": "speech.tts.synthesize"}]},
                     job_id=job.id)
        self.assertEqual(out["items"][0]["asset_id"], "asset:u1-0")


class AudioNormalization(unittest.TestCase):
    def test_float_wav_is_converted_to_pcm16(self):
        src = subprocess.run(["/usr/bin/ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=0.5",
                              "-c:a", "pcm_f32le", "-f", "wav", "pipe:1"], capture_output=True, check=True).stdout
        out = generate._pcm16(src)
        with wave.open(io.BytesIO(out), "rb") as w:
            self.assertEqual(w.getsampwidth(), 2)
        with self.assertRaises(ValueError):
            generate._pcm16(b"not audio")


class LongBook(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)

    def chapter(self, name, seconds, rate=8000):
        p = self.root / name
        with wave.open(str(p), "wb") as w:
            w.setparams((1, 2, rate, 0, "NONE", ""))
            w.writeframes(b"\x00\x10" * int(rate * seconds))
        return p

    def probe(self, path):
        return json.loads(subprocess.check_output(["/usr/bin/ffprobe", "-v", "error", "-show_format", "-show_chapters",
                                                   "-of", "json", str(path)]))

    def test_more_than_64_chapters(self):
        paths = [self.chapter(f"c{i}.wav", .3) for i in range(70)]
        out = self.root / "b.m4b"
        audio_package.package(out, "長い本", [(f"章{i}", p) for i, p in enumerate(paths)])
        rep = self.probe(out)
        self.assertEqual(len(rep["chapters"]), 70)
        self.assertAlmostEqual(float(rep["format"]["duration"]), 70 * .3, delta=1.5)
        self.assertEqual(rep["chapters"][69]["tags"]["title"], "章69")

    def test_source_audio_over_128_mib_packs_into_one_m4b(self):
        # 2 chapters of ~76 MiB of 48 kHz stereo PCM16 (~7 min each): the old single-WAV join refused > 128 MiB
        files = []
        for i in (1, 2):
            p = self.root / f"big{i}.wav"
            with wave.open(str(p), "wb") as w:
                w.setparams((2, 2, 48000, 0, "NONE", ""))
                block = b"\x00\x00" * 2 * 48000
                for _ in range(400):
                    w.writeframesraw(block)
            files.append(p)
        self.assertGreater(sum(p.stat().st_size for p in files), 128 * 1024 * 1024)
        out = self.root / "big.m4b"
        audio_package.package(out, "大きな本", [("一", files[0]), ("二", files[1])])
        rep = self.probe(out)
        self.assertEqual(len(rep["chapters"]), 2)
        self.assertAlmostEqual(float(rep["format"]["duration"]), 400 * 2, delta=3)
        with self.assertRaises(ValueError):  # the single-WAV output keeps its cap
            audio_package.package(self.root / "big.wav", "x", [("一", files[0]), ("二", files[1])])
        self.assertFalse((self.root / "big.wav").exists())


if __name__ == "__main__":
    unittest.main()


class SpeakerAnalysisThroughTheHost(unittest.TestCase):
    """The speaker run reaches the Host's ai.inference with the credential of its own Host Job.

    Purpose: 2026-12-19 the production screen said 「手元の LLM を呼ぶ口…まだ結ばれていません」 — create_app built
    HostAI() with no base URL and no credential, so every analysis failed with not_configured. Narration had the
    Host Job wiring; the speaker run did not. Basis: ControlDeck addon_runtime ai.py (`/{addon}/ai/complete` needs
    ai.inference on the runtime credential) and the narration path above. Target: backend/app.py (host_ai),
    backend/speakers/routes.py, backend/speakers/service.py (ai_factory / finish).
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.host = FakeHost()
        self.ai_calls: list[httpx.Request] = []
        inner = self.host

        def handler(r: httpx.Request) -> httpx.Response:
            if r.url.path == f"{BASE}/ai/complete":
                inner.requests.append(r)
                self.ai_calls.append(r)
                return httpx.Response(200, json={"content": "{}", "capability": "text.generate",
                                                 "execution_policy": "local_only", "provenance": {"model": "m"}})
            return inner(r)
        self.handler = handler
        self.settings = Settings(data_dir=Path(self.tmp.name), host_url="http://host.test", narrator_voice_id="voice:narrator")

    def test_analysis_calls_the_host_ai_with_the_job_credential_and_closes_the_job(self):
        app = create_app(self.settings, Store(self.settings.db_path))
        app.state.workspace._host_transport = httpx.MockTransport(self.handler)
        c = TestClient(app)
        wid = c.put("/api/works/import", params={"name": "m.txt", "rights_confirmed": "true"}, content=BOOK.encode()).json()["id"]
        r = flow_help.analyse(c, wid, headers={"Authorization": "Bearer from-the-host-proxy", "X-Control-Deck-Addon-ID": "tale-forge"})
        self.assertEqual(r.status_code, 202, r.text)
        flow_help.wait(app, wid)
        self.assertTrue(self.ai_calls, "the run never reached the Host's ai.inference")
        self.assertTrue(all(a.headers["authorization"] == "Bearer tok-2" for a in self.ai_calls))   # the step's own Job
        self.assertEqual(self.host.requests[0].headers["authorization"], "Bearer from-the-host-proxy")
        self.assertEqual({q.url.host for q in self.host.requests}, {"host.test"})
        self.assertIn(self.host.job_updates[-1]["status"], ("succeeded", "failed"))   # the Host Job is closed either way
        status = c.get(f"/api/works/{wid}/speakers/analysis").json()
        self.assertNotIn("not_configured", json.dumps(status))

    def test_without_the_host_token_nothing_is_opened(self):
        app = create_app(self.settings, Store(self.settings.db_path))
        app.state.workspace._host_transport = httpx.MockTransport(self.handler)
        c = TestClient(app)
        wid = c.put("/api/works/import", params={"name": "m.txt", "rights_confirmed": "true"}, content=BOOK.encode()).json()["id"]
        flow_help.analyse(c, wid)
        flow_help.wait(app, wid)
        self.assertEqual(self.host.requests, [])
