"""Host `ai.inference` client (text.generate). Always local_only with provenance: an imported book may be bought,
so a model answer without the Host's `execution_policy: local_only` and a provenance record is refused.

`POST {host}/api/v1/addon-runtime/{caller}/ai/complete` (ControlDeck addon_runtime/ai.py). Which model answers is the
Host's runtime policy unless the user chose one: `model` is an alias from `GET …/ai/models` (the local LLMs registered
in ControlDeck; the Host refuses anything else with 400/403). TaleForge holds no GPU and starts no model: a stopped
model is woken by the Host inside the call (admission + ensure_ready, about 90 s for a large one).
Limits of the Host: max_tokens <= 8192, timeout_seconds <= 300.
"""
import re
import time
from email.utils import parsedate_to_datetime
from dataclasses import dataclass, field
from typing import Callable, Protocol

import httpx

CALLER = "tale-forge"
MAX_TOKENS = 8192
MAX_TIMEOUT = 300
MODEL_ALIAS = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,95}")   # the Host's own pattern for `model`


class AIError(Exception):
    def __init__(self, message, *, code="ai_error", retryable=False):
        super().__init__(message)
        self.code, self.retryable = code, retryable


class AIUnavailable(AIError):
    """No usable route right now (Host down, model busy, the other machine is playing a game). Retry later; progress
    is kept. `retry_after` is the Host's own advice in seconds (Retry-After), None when it gave none. `transient` is
    False when waiting cannot help (nothing is configured): the caller must not wait hours for that."""

    def __init__(self, message, *, code="ai_unavailable", retry_after: float | None = None, transient: bool = True):
        super().__init__(message, code=code, retryable=True)
        self.retry_after, self.transient = retry_after, transient


def retry_after_seconds(value: str | None) -> float | None:
    """`Retry-After` is delta-seconds or an HTTP date; anything else is no advice. Clamped to 0..3600."""
    if not value or not value.strip():
        return None
    value = value.strip()
    try:
        sec = float(value)
    except ValueError:
        try:
            sec = parsedate_to_datetime(value).timestamp() - time.time()
        except (TypeError, ValueError):
            return None
    return max(0.0, min(sec, 3600.0)) if sec == sec else None


@dataclass
class AIResult:
    text: str
    provenance: dict = field(default_factory=dict)


class AI(Protocol):
    def complete(self, messages: list, *, max_tokens: int, thinking: bool = False,
                 timeout_seconds: int = 120) -> AIResult: ...


class HostAI:
    """`credentials()` returns the Authorization header value of the current Host service credential."""

    def __init__(self, base_url: str | None = None, credentials: Callable[[], str] | None = None, *,
                 caller: str = CALLER, transport: httpx.BaseTransport | None = None,
                 model: str | None = None, thinking_supported: bool = True):
        self.base_url = (base_url or "").rstrip("/")
        self.credentials = credentials
        self.caller = caller
        self.model = model or None                  # None: the Host's default choice
        self.thinking_supported = thinking_supported  # False: the chosen model cannot think, so it is never asked to
        self.answered = False                       # until the first answer the model may still be waking
        self._client = httpx.Client(timeout=MAX_TIMEOUT + 15, follow_redirects=False, transport=transport)

    def complete(self, messages, *, max_tokens, thinking=False, timeout_seconds=120):
        if not self.base_url or self.credentials is None:
            raise AIUnavailable("Host AI is not configured", code="not_configured", transient=False)
        # The first call may include waking the model (the Host waits up to 180 s for it): give it the full limit.
        timeout = MAX_TIMEOUT if not self.answered else min(int(timeout_seconds), MAX_TIMEOUT)
        body = {"capability": "text.generate", "messages": messages, "temperature": 0.0,
                "max_tokens": min(int(max_tokens), MAX_TOKENS), "timeout_seconds": timeout,
                "thinking": bool(thinking) and self.thinking_supported, "local_only": True, "require_provenance": True}
        if self.model:
            body["model"] = self.model
        try:
            r = self._client.post(f"{self.base_url}/api/v1/addon-runtime/{self.caller}/ai/complete", json=body,
                                  headers={"Authorization": self.credentials(), "X-Control-Deck-Addon-ID": self.caller})
        except httpx.HTTPError as e:
            raise AIUnavailable(f"Host unreachable: {type(e).__name__}", code="host_unreachable") from e
        if r.status_code in (502, 503, 504):
            raise AIUnavailable("the Host model is not available now", code=f"http_{r.status_code}",
                                retry_after=retry_after_seconds(r.headers.get("retry-after")))
        if self.model and r.status_code in (400, 403):
            # not (or no longer) a local LLM registered in ControlDeck; nothing else of this request can be wrong
            raise AIError("the chosen model was refused by the Host", code="model_rejected")
        if r.status_code != 200:
            raise AIError(f"Host refused the AI request ({r.status_code})", code=f"http_{r.status_code}")
        try:
            out = r.json()
            text = out["content"]
        except (ValueError, KeyError, TypeError) as e:
            raise AIError("malformed Host answer", code="invalid_host_response") from e
        prov = out.get("provenance")
        if out.get("execution_policy") != "local_only" or not isinstance(prov, dict) or not prov:
            raise AIError("Host did not confirm local_only with provenance", code="local_only_not_confirmed")
        if not isinstance(text, str):
            raise AIError("malformed Host answer", code="invalid_host_response")
        self.answered = True
        return AIResult(text=text.split("</think>")[-1], provenance=prov)


def host_models(base_url: str, authorization: str, *, caller: str = CALLER,
                transport: httpx.BaseTransport | None = None, timeout: float = 10.0) -> list[dict]:
    """The local LLMs the user may choose (`GET …/ai/models`, ControlDeck v0.410). The credential is used for this one
    request and kept nowhere. Raises AIUnavailable when the list cannot be read (an older Host, no permission, down)."""
    if not base_url or not authorization:
        raise AIUnavailable("Host AI is not configured", code="not_configured", transient=False)
    try:
        with httpx.Client(timeout=timeout, follow_redirects=False, transport=transport) as client:
            r = client.get(f"{base_url.rstrip('/')}/api/v1/addon-runtime/{caller}/ai/models",
                           headers={"Authorization": authorization, "X-Control-Deck-Addon-ID": caller})
    except httpx.HTTPError as e:
        raise AIUnavailable(f"Host unreachable: {type(e).__name__}", code="host_unreachable") from e
    if r.status_code != 200:
        raise AIUnavailable("the model list is not available", code=f"http_{r.status_code}")
    try:
        rows = r.json()["models"]
    except (ValueError, KeyError, TypeError) as e:
        raise AIUnavailable("malformed Host answer", code="invalid_host_response") from e
    out = []
    for m in rows if isinstance(rows, list) else []:
        if not isinstance(m, dict) or not MODEL_ALIAS.fullmatch(str(m.get("alias") or "")):
            continue
        ctx = m.get("context_tokens")
        out.append({"alias": m["alias"], "display_name": str(m.get("display_name") or m["alias"])[:120],
                    "runtime": str(m.get("runtime") or "")[:40], "loaded": m.get("loaded") is True,
                    "thinking": m.get("thinking") is True, "vision": m.get("vision") is True,
                    "context_tokens": int(ctx) if isinstance(ctx, (int, float)) and not isinstance(ctx, bool) else None})
    return out


class FakeAI:
    """Test double (clearly fake). `answer(messages, thinking)` returns the text; every call is recorded."""

    def __init__(self, answer: Callable[[list, bool], str], *, fail_at: int | None = None):
        self.answer, self.fail_at = answer, fail_at
        self.calls: list[dict] = []

    def complete(self, messages, *, max_tokens, thinking=False, timeout_seconds=120):
        self.calls.append({"messages": messages, "max_tokens": max_tokens, "thinking": thinking})
        if self.fail_at is not None and len(self.calls) == self.fail_at:
            raise AIUnavailable("fake outage")
        return AIResult(text=self.answer(messages, thinking), provenance={"fake": True})
