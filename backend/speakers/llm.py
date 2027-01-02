"""The one door to the model: every call is cached per run in the database (a stopped or crashed run resumes
exactly where it was: the cached calls are free), counted, timed, and checked for the stop flag first.

When the model cannot answer for a while (the Host answers 502/503/504 with Retry-After because the other machine is
busy playing a game, or the connection was cut in the middle of an answer), the call WAITS and asks again: the same
chunk again from its start, never the chunks already cached. It waits as the Host advises (Retry-After, 1..300 s per
wait; 3 s growing to 60 s when it gave no advice) up to `wait_limit` (6 hours) in total for that one call, and stops
at once when the user stops the run. `waiting()` tells the state to show. 4xx and other non-retryable errors are not
waited for."""
import hashlib
import json
import threading
import time

from . import hintbook
from .ai import AI, AIContextExceeded, AIEmptyAnswer, AIError, AIUnavailable, NeedsSplit

MAX_TOKENS = 8192
THINK_TIMEOUT, PLAIN_TIMEOUT = 300, 120
WAIT_LIMIT = 6 * 3600       # seconds one call may wait for a machine that cannot answer
SECOND_WAIT_LIMIT = 600     # the second reader is a help: a model that does not start is given up after this, not after hours
MIN_WAIT = 1.0              # never ask again sooner than this, whatever the Host advised
# A thinking call whose answer body is empty (it spent the whole budget thinking) is sent ONCE again with thinking off
# (2026-12-20 measured on the game PC: a larger budget of 8192 was also spent entirely on thinking, so it does not help).
# Still empty -> the caller halves the chunk; nothing left to halve -> the line is "not judged" and the run goes on.
# Thinking off may change accuracy (not measured): it is used only for the chunks that came back empty, and counted.
MAX_ONE_WAIT = 300          # a single wait is at most this long, so the machine is asked again often enough


class Stopped(Exception):
    """The user stopped the run; what is cached is kept."""


class Caller:
    def __init__(self, repo, ai: AI, owner: str, work_id: str, run_id: str, *, stop: threading.Event | None = None,
                 backoff: float = 3.0, on_call=None, wait_limit: float = WAIT_LIMIT, use_hintbook: bool = True,
                 reuse=None):
        self.repo, self.ai, self.owner, self.work_id, self.run_id = repo, ai, owner, work_id, run_id
        # (earlier run ids, stage -> bool): an answer one of those runs got for the very same request is taken as it is
        # when the stage is one this run does not make again ("redo from the attribution on" keeps the people).
        self.reuse_runs, self.reuse_stage = reuse or ((), None)
        self.use_hintbook = use_hintbook
        self.stop, self.backoff, self.on_call = stop or threading.Event(), backoff, on_call
        self.wait_limit = wait_limit
        self._waits: dict[int, dict] = {}     # thread id -> the wait in progress
        self.stage = ""
        self.new_calls = 0
        self.empty_retries = 0   # thinking calls sent again with thinking off because the body was empty (how many chunks)
        self.split_calls = 0     # chunks divided in half (too long for the context, or still empty)
        self.too_long = 0        # requests the model refused / would refuse for length
        self.unjudged: list[dict] = []   # {stage, label, reason}: left "not judged" so that the run goes on
        self.cached_calls = 0
        self._lock = threading.Lock()

    def waiting(self) -> dict | None:
        """The wait in progress (the soonest retry among the parallel calls), or None. For the status the screen reads."""
        now = time.monotonic()
        with self._lock:
            ws = list(self._waits.values())
        if not ws:
            return None
        w = min(ws, key=lambda x: x["until"])
        return {"retry_in_sec": max(0, round(w["until"] - now)), "reason": w["code"], "attempt": w["attempt"],
                "waited_sec": round(max(now - x["since"] for x in ws)), "limit_sec": round(self.wait_limit)}

    def _wait(self, e: AIError, attempt: int, started: float, limit: float) -> None:
        """Sleep before asking again (raises `e` when waiting cannot help or the limit is spent; Stopped on stop)."""
        advised = getattr(e, "retry_after", None)
        delay = min(MAX_ONE_WAIT, max(MIN_WAIT, advised)) if advised is not None else min(60.0, self.backoff * 2 ** (attempt - 1))
        now = time.monotonic()
        if now - started + delay > limit:
            raise e
        tid = threading.get_ident()
        with self._lock:
            self._waits[tid] = {"until": now + delay, "since": self._waits.get(tid, {}).get("since", now),
                                "code": e.code, "attempt": attempt}
        if self.stop.wait(delay):
            raise Stopped()

    def _send(self, messages, max_tokens: int, thinking: bool, started: float, ai=None):
        """One call to the model; waits and asks again when the machine cannot answer (see the module doc)."""
        attempt = 0
        while True:
            try:
                return (ai or self.ai).complete(messages, max_tokens=max_tokens, thinking=thinking,
                                        timeout_seconds=THINK_TIMEOUT if thinking else PLAIN_TIMEOUT)
            except AIError as e:
                attempt += 1
                if self.stop.is_set():
                    raise Stopped() from e
                if not e.retryable or (isinstance(e, AIUnavailable) and not e.transient):
                    raise
                self._wait(e, attempt, started, min(self.wait_limit, SECOND_WAIT_LIMIT) if ai else self.wait_limit)

    def second_reader(self):
        """The same door with another model behind it (None when the run has only one): its answers are cached apart."""
        other = getattr(self.ai, "second", None)
        return SecondReader(self, other) if other is not None else None

    def degraded(self) -> dict:
        """What was done to keep the run going (for the record and the screen): counts only, never book text."""
        with self._lock:
            return {"no_think_resends": self.empty_retries, "split": self.split_calls, "too_long": self.too_long,
                    "unjudged": len(self.unjudged), "unjudged_items": list(self.unjudged[:50])}

    def any_degraded(self) -> bool:
        return bool(self.empty_retries or self.split_calls or self.too_long or self.unjudged)

    def note(self, field: str) -> None:
        with self._lock:
            setattr(self, field, getattr(self, field) + 1)

    def __call__(self, stage: str, system: str, user: str, *, max_tokens: int = 900, thinking: bool = False,
                 label: str = "", splittable: bool = False, ai=None) -> str:
        """`splittable`: the caller can halve its chunk, so a request that cannot be answered as it is (too long for the
        context, or empty) raises NeedsSplit for it to divide. Otherwise such a request is left "not judged": it returns
        an empty answer (never sent again, never cached) and is counted, so one chunk never stops the whole run."""
        try:
            reply = self._call(stage, system, user, max_tokens=max_tokens, thinking=thinking, label=label, ai=ai)
            # Some models echo the schema separator literally. Preserve the raw reply in the cache.
            return reply.replace("<TAB>", "\t")
        except NeedsSplit as e:
            if isinstance(e, AIContextExceeded):
                self.note("too_long")
            if splittable:
                raise
            with self._lock:
                self.unjudged.append({"stage": stage, "label": label, "reason": e.code})
            return ""

    def _call(self, stage: str, system: str, user: str, *, max_tokens: int, thinking: bool, label: str, ai=None) -> str:
        if self.stop.is_set():
            raise Stopped()
        if not self.use_hintbook:
            system = hintbook.original(system)
        max_tokens = min(max_tokens, MAX_TOKENS)
        key = hashlib.sha256(json.dumps([system, user, max_tokens, thinking, *([ai.model] if ai else [])], ensure_ascii=False).encode()).hexdigest()
        hit = self.repo.get_call(self.run_id, key)
        if hit is None and self.reuse_runs and self.reuse_stage(stage):
            hit = self.repo.get_call_of(self.reuse_runs, key)
        if hit is not None and not (thinking and not hit.strip()):   # an empty thinking answer kept by an older run is asked again
            with self._lock:
                self.cached_calls += 1
            return hit
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        t0, started = time.time(), time.monotonic()
        try:
            res = self._send(messages, max_tokens, thinking, started, ai)
            # Every thinking stage asks for a non-empty answer (`なし` when there is nothing), so an empty body means the
            # model used up max_tokens thinking. Ask again, once, with thinking off; still empty -> NeedsSplit.
            if thinking and not res.text.strip():
                res = self._send(messages, max_tokens, False, started, ai)
                self.note("empty_retries")
                if not res.text.strip():
                    raise AIEmptyAnswer()
        finally:
            with self._lock:
                self._waits.pop(threading.get_ident(), None)
        sec = time.time() - t0
        self.repo.put_call(self.owner, self.work_id, self.run_id, key, stage, label, res.text, sec,
                           len(system) + len(user), len(res.text), thinking, res.provenance)
        with self._lock:
            self.new_calls += 1
        if self.on_call:
            self.on_call(stage)
        return res.text


class SecondReader:
    def __init__(self, caller: Caller, ai):
        self.caller, self.ai = caller, ai

    def note(self, field: str) -> None:
        self.caller.note(field)

    def __call__(self, *args, **kwargs) -> str:
        return self.caller(*args, ai=self.ai, **kwargs)
