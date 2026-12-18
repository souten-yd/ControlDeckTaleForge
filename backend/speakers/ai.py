"""Host `ai.inference` client (text.generate). Always local_only with provenance: an imported book may be bought,
so a model answer without the Host's `execution_policy: local_only` and a provenance record is refused.

`POST {host}/api/v1/addon-runtime/{caller}/ai/complete` (ControlDeck addon_runtime/ai.py). Which model answers is the
Host's runtime policy (the gateway alias, e.g. `qwen4-35b-a3b`); TaleForge neither names a model nor holds a GPU.
Limits of the Host: max_tokens <= 8192, timeout_seconds <= 300.
"""
from dataclasses import dataclass, field
from typing import Callable, Protocol

import httpx

CALLER = "tale-forge"
MAX_TOKENS = 8192
MAX_TIMEOUT = 300


class AIError(Exception):
    def __init__(self, message, *, code="ai_error", retryable=False):
        super().__init__(message)
        self.code, self.retryable = code, retryable


class AIUnavailable(AIError):
    """No usable route right now (not configured, Host down, model busy). Retry later; progress is kept."""

    def __init__(self, message, *, code="ai_unavailable"):
        super().__init__(message, code=code, retryable=True)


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
                 caller: str = CALLER, transport: httpx.BaseTransport | None = None):
        self.base_url = (base_url or "").rstrip("/")
        self.credentials = credentials
        self.caller = caller
        self._client = httpx.Client(timeout=MAX_TIMEOUT + 15, follow_redirects=False, transport=transport)

    def complete(self, messages, *, max_tokens, thinking=False, timeout_seconds=120):
        if not self.base_url or self.credentials is None:
            raise AIUnavailable("Host AI is not configured", code="not_configured")
        body = {"capability": "text.generate", "messages": messages, "temperature": 0.0,
                "max_tokens": min(int(max_tokens), MAX_TOKENS), "timeout_seconds": min(int(timeout_seconds), MAX_TIMEOUT),
                "thinking": bool(thinking), "local_only": True, "require_provenance": True}
        try:
            r = self._client.post(f"{self.base_url}/api/v1/addon-runtime/{self.caller}/ai/complete", json=body,
                                  headers={"Authorization": self.credentials(), "X-Control-Deck-Addon-ID": self.caller})
        except httpx.HTTPError as e:
            raise AIUnavailable(f"Host unreachable: {type(e).__name__}", code="host_unreachable") from e
        if r.status_code in (502, 503, 504):
            raise AIUnavailable("the Host model is not available now", code=f"http_{r.status_code}")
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
        return AIResult(text=text.split("</think>")[-1], provenance=prov)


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
