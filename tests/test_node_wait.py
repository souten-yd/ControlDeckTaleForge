"""Waiting for a machine that cannot answer (the game PC is playing, its slot is full), instead of giving up.

Purpose: ControlDeck answers 503 + Retry-After (never falls back to the main PC) while the other machine is busy, which
can last tens of minutes. A speaker run must wait as advised and then do the same chunk again, show the wait, stop at
once when the user stops, and still fail fast on a real refusal (4xx).
Evaluation: HostAI over httpx.MockTransport (status, Retry-After, a cut connection) and Caller / SpeakerService with a
scripted AI; the waits are shortened by patching llm.MIN_WAIT (the logic is the same, only the clock is faster).
Target: backend/speakers/ai.py (retry_after_seconds, HostAI), llm.py (Caller._wait / waiting), service.py (status.waiting,
brief phase), pipeline.py (parallel default 1). NOT covered: a real ControlDeck + game PC; a wait of hours (limit is
tested with a small wait_limit). Basis: docs/node-wait.md. Fixture text is self-written.
"""
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import httpx

from backend.speakers import llm, pipeline
from backend.speakers.ai import AIError, AIResult, AIUnavailable, HostAI, retry_after_seconds
from tests import speaker_story as S
from tests.test_speaker_pipeline import Base
from tests import flow_help

OK = {"content": "答え", "execution_policy": "local_only", "provenance": {"model": "m"}}
MSG = [{"role": "user", "content": "a"}]


class StubRepo:
    def __init__(self):
        self.calls = {}

    def get_call(self, run_id, key):
        return self.calls.get(key)

    def put_call(self, owner, work_id, run_id, key, stage, label, text, *rest):
        self.calls[key] = text


class Scripted:
    """complete() raises / returns the items in order; the last one repeats."""

    def __init__(self, *items):
        self.items, self.n = list(items), 0

    def complete(self, messages, **kw):
        item = self.items[min(self.n, len(self.items) - 1)]
        self.n += 1
        if isinstance(item, Exception):
            raise item
        return AIResult(text=item, provenance={"fake": True})


def caller(ai, **kw):
    return llm.Caller(StubRepo(), ai, "o", "w", "r", **{"backoff": 0, **kw})


class HostAnswers(unittest.TestCase):
    def host(self, handler):
        return HostAI("http://host.test", lambda: "Bearer t", transport=httpx.MockTransport(handler))

    def test_retry_after_is_read_from_502_503_504(self):
        for status in (502, 503, 504):
            with self.assertRaises(AIUnavailable) as e:
                self.host(lambda req, s=status: httpx.Response(s, headers={"Retry-After": "42"})).complete(MSG, max_tokens=5)
            self.assertEqual((e.exception.retry_after, e.exception.code, e.exception.transient), (42.0, f"http_{status}", True))

    def test_retry_after_forms(self):
        self.assertEqual(retry_after_seconds("30"), 30.0)
        self.assertIsNone(retry_after_seconds(None))
        self.assertIsNone(retry_after_seconds("soon"))
        self.assertEqual(retry_after_seconds("-5"), 0.0)
        self.assertEqual(retry_after_seconds("999999"), 3600.0)
        self.assertGreater(retry_after_seconds("Wed, 21 Oct 2099 07:28:00 GMT"), 0)

    def test_a_cut_connection_is_unavailable_and_not_configured_is_not_waited_for(self):
        def cut(req):
            raise httpx.RemoteProtocolError("peer closed connection without sending complete message body")
        with self.assertRaises(AIUnavailable) as e:
            self.host(cut).complete(MSG, max_tokens=5)
        self.assertEqual((e.exception.code, e.exception.transient), ("host_unreachable", True))
        with self.assertRaises(AIUnavailable) as e2:
            HostAI().complete(MSG, max_tokens=5)
        self.assertFalse(e2.exception.transient)


@mock.patch.object(llm, "MIN_WAIT", 0.0)
class CallerWaits(unittest.TestCase):
    def test_waits_as_advised_then_repeats_the_same_chunk(self):
        ai = Scripted(AIUnavailable("busy", code="http_503", retry_after=0), AIUnavailable("busy", code="http_503", retry_after=0), "完了")
        c = caller(ai)
        self.assertEqual(c("s", "sys", "user"), "完了")
        self.assertEqual(ai.n, 3)                                  # far past the old 2 retries is fine; here 2 waits
        self.assertIsNone(c.waiting())                             # nothing is shown after it went through

    def test_many_failures_do_not_give_up_within_the_limit(self):
        ai = Scripted(*[AIUnavailable("busy", retry_after=0)] * 10, "完了")
        self.assertEqual(caller(ai)("s", "a", "b"), "完了")

    def test_retry_after_is_honoured_and_shown_while_waiting(self):
        ai = Scripted(AIUnavailable("busy", code="http_503", retry_after=2), "完了")
        c = caller(ai)
        with mock.patch.object(llm, "MIN_WAIT", 0.0):
            t = threading.Thread(target=lambda: c("s", "a", "b"))
            t.start()
            time.sleep(0.3)
            w = c.waiting()
            self.assertEqual((w["reason"], w["attempt"]), ("http_503", 1))
            self.assertTrue(1 <= w["retry_in_sec"] <= 2)
            t0 = time.time()
            t.join(5)
            self.assertFalse(t.is_alive())
        self.assertEqual(ai.n, 2)
        self.assertGreater(time.time() - t0 + 0.3, 1.9)            # it did not ask again before the advised 2 s

    def test_the_limit_ends_the_wait_with_the_original_error(self):
        c = caller(Scripted(AIUnavailable("busy", code="http_503", retry_after=0)), wait_limit=0.05)
        with self.assertRaises(AIUnavailable) as e:
            c("s", "a", "b")
        self.assertEqual(e.exception.code, "http_503")

    def test_stop_while_waiting_stops_at_once(self):
        stop = threading.Event()
        c = caller(Scripted(AIUnavailable("busy", retry_after=3600)), stop=stop)
        out = {}

        def run():
            try:
                c("s", "a", "b")
            except BaseException as e:   # noqa: BLE001
                out["e"] = e
        t = threading.Thread(target=run)
        t.start()
        time.sleep(0.2)
        self.assertIsNotNone(c.waiting())
        t0 = time.time()
        stop.set()
        t.join(3)
        self.assertFalse(t.is_alive())
        self.assertLess(time.time() - t0, 1)
        self.assertIsInstance(out["e"], llm.Stopped)

    def test_a_refusal_is_not_waited_for(self):
        for status in (400, 401, 403, 422):
            ai = HostAI("http://host.test", lambda: "Bearer t", transport=httpx.MockTransport(lambda req, s=status: httpx.Response(s)))
            c = caller(ai)
            with self.assertRaises(AIError) as e:
                c("s", "a", "b")
            self.assertFalse(e.exception.retryable)
            self.assertEqual(e.exception.code in (f"http_{status}", "model_rejected"), True)

    def test_not_configured_fails_at_once(self):
        with self.assertRaises(AIUnavailable) as e:
            caller(HostAI())("s", "a", "b")
        self.assertEqual(e.exception.code, "not_configured")

    def test_a_chunk_cut_in_the_middle_is_redone_alone_and_done_chunks_are_not(self):
        sent = []

        def handler(req):
            sent.append(req.content)
            if len(sent) == 2:                       # the 2nd request (the 2nd chunk) is cut by the game starting
                raise httpx.ReadError("node_aborted")
            return httpx.Response(200, json=OK)
        c = caller(HostAI("http://host.test", lambda: "Bearer t", transport=httpx.MockTransport(handler)))
        self.assertEqual(c("s", "sys", "chunk-1"), "答え")
        self.assertEqual(c("s", "sys", "chunk-2"), "答え")       # cut once, redone from its start
        self.assertEqual(c("s", "sys", "chunk-1"), "答え")       # already done: from the cache, no request
        self.assertEqual(len(sent), 3)
        self.assertEqual((sent[1], sent[2]) == (sent[1], sent[1]), True)   # the redo is the same chunk
        self.assertEqual((c.new_calls, c.cached_calls), (2, 1))


@mock.patch.object(llm, "MIN_WAIT", 0.0)
class RunWaits(Base):
    """Through the service: the run keeps `running`, says why it waits, continues by itself, and stops when asked."""

    def setUp(self):
        super().setUp()
        self.sv.wait_limit = 60

    def outage(self, *, after, n, retry_after=0):
        script, state = self.script, {"left": n}
        inner = script.answer

        def answer(messages, thinking):
            if script.n >= after and state["left"] > 0:
                state["left"] -= 1
                raise AIUnavailable("busy", code="http_503", retry_after=retry_after)
            return inner(messages, thinking)
        self.ai.answer = answer

    def test_a_run_waits_through_an_outage_and_finishes_by_itself(self):
        want = self.baseline()
        self.make()
        self.wid = self.import_work()
        self.outage(after=5, n=6)
        st = self.analyse()
        self.assertEqual(st["state"], "succeeded")
        self.assertEqual(st["calls"], want)                       # every call made exactly once in total
        self.assertNotIn("waiting", st)

    def baseline(self):
        st = self.analyse()
        return st["calls"]

    def test_status_and_activity_say_why_it_waits_and_stop_ends_it(self):
        self.outage(after=5, n=10 ** 6, retry_after=3600)
        self.sv.wait_limit = 10 ** 5
        flow_help.analyse(self.c, self.wid)
        st = {}
        for _ in range(100):
            st = self.c.get(self.base() + "/analysis").json()
            if st.get("waiting"):
                break
            time.sleep(0.05)
        self.assertEqual(st["state"], "running")
        self.assertEqual(st["waiting"]["reason"], "http_503")
        self.assertGreater(st["waiting"]["retry_in_sec"], 0)
        self.assertEqual(self.sv.brief(self.wid)["phase"], "waiting_node")
        t0 = time.time()
        self.c.post(f"/api/works/{self.wid}/flow/stop")
        flow_help.wait(self.app, self.wid, 5)
        self.assertLess(time.time() - t0, 3)
        st = self.c.get(self.base() + "/analysis").json()
        self.assertEqual(st["state"], "interrupted")             # progress kept, resumable
        self.assertTrue(st["can_resume"])

    def test_a_wait_past_the_limit_fails_the_run_and_keeps_it_resumable(self):
        self.outage(after=5, n=10 ** 6)
        self.sv.wait_limit = 0.1
        st = self.analyse()
        self.assertEqual(st["state"], "failed")
        self.assertTrue(st["can_resume"])
        self.assertIn("http_503", st["error"])


class ParallelDefault(unittest.TestCase):
    def test_default_is_one_unless_the_user_chose(self):
        self.assertEqual(pipeline.Config.from_dict(None).parallel, 1)
        self.assertEqual(pipeline.Config.from_dict({}).parallel, 1)
        self.assertEqual(pipeline.Config.from_dict({"parallel": 3}).parallel, 3)
        self.assertEqual(pipeline.Config.from_dict({"parallel": 99}).parallel, 8)


if __name__ == "__main__":
    unittest.main()
