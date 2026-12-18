"""The one door to the model: every call is cached per run in the database (a stopped or crashed run resumes
exactly where it was: the cached calls are free), counted, timed, and checked for the stop flag first."""
import hashlib
import json
import threading
import time

from .ai import AI, AIError

MAX_TOKENS = 8192
THINK_TIMEOUT, PLAIN_TIMEOUT = 300, 120


class Stopped(Exception):
    """The user stopped the run; what is cached is kept."""


class Caller:
    def __init__(self, repo, ai: AI, owner: str, work_id: str, run_id: str, *, stop: threading.Event | None = None,
                 retries: int = 2, backoff: float = 3.0, on_call=None):
        self.repo, self.ai, self.owner, self.work_id, self.run_id = repo, ai, owner, work_id, run_id
        self.stop, self.retries, self.backoff, self.on_call = stop or threading.Event(), retries, backoff, on_call
        self.stage = ""
        self.new_calls = 0
        self.cached_calls = 0
        self._lock = threading.Lock()

    def __call__(self, stage: str, system: str, user: str, *, max_tokens: int = 900, thinking: bool = False,
                 label: str = "") -> str:
        if self.stop.is_set():
            raise Stopped()
        max_tokens = min(max_tokens, MAX_TOKENS)
        key = hashlib.sha256(json.dumps([system, user, max_tokens, thinking], ensure_ascii=False).encode()).hexdigest()
        hit = self.repo.get_call(self.run_id, key)
        if hit is not None:
            with self._lock:
                self.cached_calls += 1
            return hit
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        t0, attempt = time.time(), 0
        while True:
            try:
                res = self.ai.complete(messages, max_tokens=max_tokens, thinking=thinking,
                                       timeout_seconds=THINK_TIMEOUT if thinking else PLAIN_TIMEOUT)
                break
            except AIError as e:
                attempt += 1
                if not e.retryable or attempt > self.retries or self.stop.is_set():
                    raise
                time.sleep(self.backoff * attempt)
        sec = time.time() - t0
        self.repo.put_call(self.owner, self.work_id, self.run_id, key, stage, label, res.text, sec,
                           len(system) + len(user), len(res.text), thinking, res.provenance)
        with self._lock:
            self.new_calls += 1
        if self.on_call:
            self.on_call(stage)
        return res.text
