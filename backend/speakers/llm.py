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

from .ai import AI, AIError, AIUnavailable

MAX_TOKENS = 8192
THINK_TIMEOUT, PLAIN_TIMEOUT = 300, 120
WAIT_LIMIT = 6 * 3600       # seconds one call may wait for a machine that cannot answer
MIN_WAIT = 1.0              # never ask again sooner than this, whatever the Host advised
EMPTY_THINK_RETRIES = 1     # a thinking call whose answer body is empty (it spent the whole budget thinking) is sent again this many times...
EMPTY_THINK_MAX_TOKENS = MAX_TOKENS   # ...with this larger budget (the Host's own ceiling, 8192); no larger budget is possible -> not sent again
MAX_ONE_WAIT = 300          # a single wait is at most this long, so the machine is asked again often enough


class Stopped(Exception):
    """The user stopped the run; what is cached is kept."""


class Caller:
    def __init__(self, repo, ai: AI, owner: str, work_id: str, run_id: str, *, stop: threading.Event | None = None,
                 backoff: float = 3.0, on_call=None, wait_limit: float = WAIT_LIMIT):
        self.repo, self.ai, self.owner, self.work_id, self.run_id = repo, ai, owner, work_id, run_id
        self.stop, self.backoff, self.on_call = stop or threading.Event(), backoff, on_call
        self.wait_limit = wait_limit
        self._waits: dict[int, dict] = {}     # thread id -> the wait in progress
        self.stage = ""
        self.new_calls = 0
        self.empty_retries = 0   # thinking calls sent again because the body was empty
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

    def _wait(self, e: AIError, attempt: int, started: float) -> None:
        """Sleep before asking again (raises `e` when waiting cannot help or the limit is spent; Stopped on stop)."""
        advised = getattr(e, "retry_after", None)
        delay = min(MAX_ONE_WAIT, max(MIN_WAIT, advised)) if advised is not None else min(60.0, self.backoff * 2 ** (attempt - 1))
        now = time.monotonic()
        if now - started + delay > self.wait_limit:
            raise e
        tid = threading.get_ident()
        with self._lock:
            self._waits[tid] = {"until": now + delay, "since": self._waits.get(tid, {}).get("since", now),
                                "code": e.code, "attempt": attempt}
        if self.stop.wait(delay):
            raise Stopped()

    def _send(self, messages, max_tokens: int, thinking: bool, started: float):
        """One call to the model; waits and asks again when the machine cannot answer (see the module doc)."""
        attempt = 0
        while True:
            try:
                return self.ai.complete(messages, max_tokens=max_tokens, thinking=thinking,
                                        timeout_seconds=THINK_TIMEOUT if thinking else PLAIN_TIMEOUT)
            except AIError as e:
                attempt += 1
                if self.stop.is_set():
                    raise Stopped() from e
                if not e.retryable or (isinstance(e, AIUnavailable) and not e.transient):
                    raise
                self._wait(e, attempt, started)

    def __call__(self, stage: str, system: str, user: str, *, max_tokens: int = 900, thinking: bool = False,
                 label: str = "") -> str:
        if self.stop.is_set():
            raise Stopped()
        max_tokens = min(max_tokens, MAX_TOKENS)
        key = hashlib.sha256(json.dumps([system, user, max_tokens, thinking], ensure_ascii=False).encode()).hexdigest()
        hit = self.repo.get_call(self.run_id, key)
        if hit is not None and not (thinking and not hit.strip()):   # an empty thinking answer kept by an older run is asked again
            with self._lock:
                self.cached_calls += 1
            return hit
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        t0, started = time.time(), time.monotonic()
        try:
            res = self._send(messages, max_tokens, thinking, started)
            # Every thinking stage asks for a non-empty answer (`なし` when there is nothing), so an empty body means the
            # model used up max_tokens thinking. Ask again, once, with the larger budget; still empty -> as it is.
            for _ in range(EMPTY_THINK_RETRIES):
                if not thinking or res.text.strip() or max_tokens >= EMPTY_THINK_MAX_TOKENS:
                    break
                max_tokens_retry = EMPTY_THINK_MAX_TOKENS
                res = self._send(messages, max_tokens_retry, thinking, started)
                with self._lock:
                    self.empty_retries += 1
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
