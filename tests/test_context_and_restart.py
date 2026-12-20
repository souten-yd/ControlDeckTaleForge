"""Too-long inputs, 429, and a restarting Host must not stop a speaker run or repeat the same request forever.

Purpose: on 2026-12-20 the game PC's model refused (400 context_length_exceeded) the same chunk every minute for 30
minutes; the Host restarted and failed the whole run (`internal_error: DelegationUnavailable`); a thinking chunk spent
5,000 and then 8,192 tokens only thinking.
Evaluation: HostAI over httpx.MockTransport (400 with a code, 429, a credential that cannot be rolled, an estimate over the
context) and Caller / with_halving with a scripted AI (halve then skip; thinking off once; nothing is sent twice).
Target: backend/speakers/ai.py, llm.py (Caller, degraded), doc.py (halve, with_halving), cast.k1 / attrib.ql2 call sites.
NOT covered: the real Host and model (the length that really fits; accuracy with thinking off is not measured).
Basis: ControlDeck production log 2026-12-20 20:20-20:51; fixture text is self-written.
"""
import threading
import unittest

import httpx

from backend.delegation import DelegationUnavailable
from backend.speakers import attrib, doc as D, llm
from backend.speakers.ai import AIContextExceeded, AIResult, AIUnavailable, HostAI, estimate_tokens

MSG = [{"role": "user", "content": "あ" * 100}]
CTX = {"detail": {"code": "context_length_exceeded", "n_prompt_tokens": 40000, "n_ctx": 32768, "upstream_status": 400}}


def host(handler, **kw):
    return HostAI("http://h.test", lambda: "Bearer t", transport=httpx.MockTransport(handler), **kw)


class HostAnswers(unittest.TestCase):
    def test_400_context_length_exceeded_is_its_own_error_with_the_numbers(self):
        with self.assertRaises(AIContextExceeded) as e:
            host(lambda r: httpx.Response(400, json=CTX), model="m").complete(MSG, max_tokens=5)
        self.assertEqual((e.exception.code, e.exception.n_prompt_tokens, e.exception.n_ctx, e.exception.retryable),
                         ("context_length_exceeded", 40000, 32768, False))

    def test_other_400_is_still_a_model_refusal(self):
        with self.assertRaises(Exception) as e:
            host(lambda r: httpx.Response(400, json={"detail": "bad"}), model="m").complete(MSG, max_tokens=5)
        self.assertEqual(e.exception.code, "model_rejected")

    def test_429_waits_as_advised_and_defaults_to_5_seconds(self):
        for headers, want in (({"Retry-After": "7"}, 7.0), ({}, 5.0)):
            with self.assertRaises(AIUnavailable) as e:
                host(lambda r, h=headers: httpx.Response(429, headers=h, json={})).complete(MSG, max_tokens=5)
            self.assertEqual((e.exception.code, e.exception.retry_after, e.exception.transient), ("http_429", want, True))

    def test_a_credential_that_cannot_be_rolled_while_the_host_restarts_is_a_wait_not_a_failure(self):
        def creds():
            raise DelegationUnavailable("down", code="host_unreachable")
        h = HostAI("http://h.test", creds, transport=httpx.MockTransport(lambda r: httpx.Response(200)))
        with self.assertRaises(AIUnavailable) as e:
            h.complete(MSG, max_tokens=5)
        self.assertTrue(e.exception.transient and e.exception.retryable)

        def refused():
            raise DelegationUnavailable("no", code="credential_401", status=401)
        with self.assertRaises(AIUnavailable) as e2:
            HostAI("http://h.test", refused).complete(MSG, max_tokens=5)
        self.assertFalse(e2.exception.transient)

    def test_an_input_that_surely_exceeds_the_context_is_not_sent(self):
        sent = []
        h = host(lambda r: sent.append(r) or httpx.Response(200), context_tokens=200)
        with self.assertRaises(AIContextExceeded) as e:
            h.complete([{"role": "user", "content": "あ" * 500}], max_tokens=100)
        self.assertTrue(e.exception.before_send and not sent)
        self.assertGreater(estimate_tokens(MSG), 100)


class Scripted:
    """complete() answers by a function of (messages, thinking); records calls."""
    def __init__(self, fn):
        self.fn, self.calls = fn, []

    def complete(self, messages, *, max_tokens, thinking=False, timeout_seconds=120):
        self.calls.append((sum(len(m["content"]) for m in messages), thinking))
        out = self.fn(messages, thinking)
        if isinstance(out, Exception):
            raise out
        return AIResult(text=out, provenance={"x": 1})


class Mem:
    def get_call(self, run, key):
        return None

    def put_call(self, *a):
        pass


def caller(ai):
    return llm.Caller(Mem(), ai, "o", "w", "r", stop=threading.Event(), backoff=0)


def chunk(n_quotes=8, line=400):
    body = "".join(f"⟦q{i:04d}⟧「せりふ{i}」と言った。{'あ' * line}\n" for i in range(1, n_quotes + 1))
    return {"n": 1, "ids": D.MARK.findall(body), "body": body, "ctx": "前の文脈" * 12}


class Splitting(unittest.TestCase):
    def test_halve_keeps_every_target_once_and_gives_the_second_half_the_first_as_context(self):
        ch = chunk()
        a, b = D.halve(ch)
        self.assertEqual(a["ids"] + b["ids"], ch["ids"])
        self.assertEqual(a["body"] + b["body"], ch["body"])
        self.assertTrue(b["ctx"].endswith(a["body"][-50:]))

    def test_a_too_long_chunk_is_halved_and_every_line_is_still_judged(self):
        ch = chunk()
        limit = len(ch["body"]) // 2 + 1000          # only a half (plus the prompt) fits

        def fn(messages, thinking):
            if sum(len(m["content"]) for m in messages) > limit:
                return AIContextExceeded()
            return "\n".join(f"{q}\t太郎\t0.9" for q in D.MARK.findall(messages[1]["content"].split("## 本文")[-1]))
        ai = Scripted(fn)
        c = caller(ai)
        got = attrib.ql2(c, [ch], [{"name": "太郎", "aliases": []}], 1, system="s", stage="QL")
        self.assertEqual({q for q, r in got.items() if r["speaker"] == "太郎"}, set(ch["ids"]))
        self.assertEqual((c.split_calls, c.too_long), (1, 1))
        self.assertFalse(c.unjudged)
        self.assertEqual(len(ai.calls), 3)             # the whole (refused once), then each half: nothing sent twice

    def test_what_cannot_be_cut_further_is_left_not_judged_and_the_run_goes_on(self):
        ch = chunk(2, 10)                              # shorter than MIN_SPLIT
        ai = Scripted(lambda m, t: AIContextExceeded())
        c = caller(ai)
        got = attrib.ql2(c, [ch], [], 1, system="s", stage="QL")
        self.assertTrue(all(r["speaker"] == "UNKNOWN" for r in got.values()))
        self.assertEqual(len(c.unjudged), 1)
        self.assertEqual(c.unjudged[0]["reason"], "context_length_exceeded")
        self.assertEqual(len(ai.calls), 2)             # as it is, then once without the read-only context; not again

    def test_a_call_that_is_not_splittable_returns_empty_and_is_counted(self):
        c = caller(Scripted(lambda m, t: AIContextExceeded()))
        self.assertEqual(c("S", "s", "u"), "")
        self.assertEqual(c.degraded()["unjudged"], 1)
        self.assertTrue(c.any_degraded())

    def test_empty_thinking_goes_thinking_off_then_halves_then_gives_up(self):
        ch = chunk()
        ai = Scripted(lambda m, t: "")
        c = caller(ai)
        from backend.speakers import cast as C
        out = C.disguise_candidates(c, [ch], 1)
        self.assertEqual(out, [])
        self.assertTrue(c.split_calls >= 1 and c.empty_retries >= 2)
        self.assertTrue(all(call[1] is False for i, call in enumerate(ai.calls) if i % 2 == 1))   # the resend is thinking off
        self.assertTrue(c.unjudged and c.degraded()["no_think_resends"] == c.empty_retries)

    def test_thinking_off_answer_is_used_when_it_comes(self):
        c = caller(Scripted(lambda m, t: "" if t else "なし"))
        self.assertEqual(c("K3_disguise", "s", "u", max_tokens=5000, thinking=True, splittable=True), "なし")
        self.assertEqual((c.empty_retries, c.split_calls), (1, 0))


class Batches(unittest.TestCase):
    def test_new_person_candidates_go_in_batches_and_a_too_long_batch_is_halved(self):
        names = [f"人{i}" for i in range(45)]
        sent = []

        def ask(batch, splittable):
            sent.append(len(batch))
            if len(batch) > 6:
                if splittable:
                    raise AIContextExceeded()
            return "\n".join(f"{n}\tADD" for n in batch)
        c = caller(Scripted(lambda m, t: ""))
        out = attrib._ask_batches(c, names, ask)          # noqa: SLF001
        self.assertEqual(sorted(x.split("\t")[0] for t in out for x in t.splitlines()), sorted(names))
        self.assertTrue(max(sent) <= attrib.NEW_BATCH)
        self.assertGreater(c.split_calls, 0)

    def test_the_resend_is_the_same_input_nothing_is_appended(self):
        ai = Scripted(lambda m, t: "" if t else "なし")
        caller(ai)("K3_disguise", "sys", "user", max_tokens=5000, thinking=True, splittable=True)
        self.assertEqual(ai.calls, [(len("sys") + len("user"), True), (len("sys") + len("user"), False)])


if __name__ == "__main__":
    unittest.main()
