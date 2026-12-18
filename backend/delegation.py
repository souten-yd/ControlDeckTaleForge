"""Calls to other Add-ons go only through the Host delegation route (ControlDeck v0.396, PR #1116).

`POST {host}/api/v1/addon-runtime/{caller}/delegate/{target}/{kind}/{contribution}`
body `{job_id, input, grant_ids?, local_only?}`; answer `{"result": ..., "delegation": {...}}`.
Only from inside a Host Job, with the Host-issued service credential; one level deep; the Host
acts with the Job owner's permissions. TaleForge never learns another Add-on's URL.

Imported books may be purchased, so every call is local_only: the flag is always sent and the
Host's echo must confirm it.
"""
from typing import Callable, Protocol
from urllib.parse import quote

import httpx

CALLER = "tale-forge"
KINDS = frozenset({"commands", "quick_actions", "agent_tools", "workflow_executors"})
# Host service-side limit is 600 s per Job step; wait a little longer so the Host answers first.
CALL_TIMEOUT_SEC = 620.0


class DelegationError(Exception):
    def __init__(self, message, *, code="delegation_error", status=None):
        super().__init__(message)
        self.code = code
        self.status = status


class DelegationUnavailable(DelegationError):
    """The route cannot be used at all (not configured / unreachable): retrying other work is pointless."""


class Delegation(Protocol):
    def call(self, addon: str, kind: str, contribution: str, body: dict, *, job_id: str,
             grant_ids: tuple = (), local_only: bool = True) -> dict: ...


class HostDelegation:
    """`credentials()` returns the Authorization header value ("Bearer ...") of the current Host
    service credential (held in memory only; refreshed by the Host job machinery)."""

    def __init__(self, base_url: str | None = None, credentials: Callable[[], str] | None = None,
                 *, caller: str = CALLER, timeout: float = CALL_TIMEOUT_SEC,
                 transport: httpx.BaseTransport | None = None):
        self.base_url = (base_url or "").rstrip("/")
        self.credentials = credentials
        self.caller = caller
        self._client = httpx.Client(timeout=timeout, follow_redirects=False, transport=transport)

    def call(self, addon, kind, contribution, body, *, job_id, grant_ids=(), local_only=True):
        if not self.base_url or self.credentials is None:
            raise DelegationUnavailable("Host delegation is not configured", code="not_configured")
        if kind not in KINDS:
            raise DelegationError("unknown delegation kind", code="invalid_delegation_target")
        if not job_id:
            raise DelegationError("a Host job id is required", code="job_required")
        path = "/".join(quote(p, safe="") for p in (self.caller, "delegate", addon, kind, contribution))
        payload = {"job_id": job_id, "input": body, "local_only": True}  # never downgradable
        if grant_ids:
            payload["grant_ids"] = list(grant_ids)
        try:
            r = self._client.post(f"{self.base_url}/api/v1/addon-runtime/{path}", json=payload,
                                  headers={"Authorization": self.credentials(),
                                           "X-Control-Deck-Addon-ID": self.caller})
        except httpx.HTTPError as e:
            raise DelegationUnavailable(f"Host unreachable: {type(e).__name__}", code="host_unreachable") from e
        if r.status_code != 200:
            try:
                detail = r.json().get("detail", {})
            except ValueError:
                detail = {}
            detail = detail if isinstance(detail, dict) else {"message": str(detail)}
            code = str(detail.get("code") or f"http_{r.status_code}")
            cls = DelegationUnavailable if code in ("delegation_not_declared", "delegation_not_approved",
                                                     "delegation_caller_unavailable") else DelegationError
            raise cls(str(detail.get("message") or "delegation refused")[:300], code=code, status=r.status_code)
        try:
            out = r.json()
            echo, result = out["delegation"], out["result"]
        except (ValueError, KeyError, TypeError) as e:
            raise DelegationError("malformed Host answer", code="invalid_host_response") from e
        if not isinstance(echo, dict) or echo.get("local_only") is not True:
            raise DelegationError("Host did not confirm local_only", code="local_only_not_confirmed")
        return result


class FakeSonicForge:
    """Test double for SonicForge behind the Host route. Answers like the real generate.batch
    (per-item index/status/asset_id; one item failing does not fail the others). Clearly fake."""

    def __init__(self, fail_marker: str | None = None, unavailable: bool = False):
        self.calls: list[dict] = []   # {"addon","kind","contribution","body","job_id","grant_ids","local_only"}
        self.fail_marker = fail_marker  # items whose text contains this fail (set None to heal)
        self.unavailable = unavailable

    def call(self, addon, kind, contribution, body, *, job_id, grant_ids=(), local_only=True):
        if self.unavailable:
            raise DelegationUnavailable("Host delegation is not configured", code="not_configured")
        if addon != "sonic-forge":
            raise DelegationUnavailable("unknown add-on")
        self.calls.append({"addon": addon, "kind": kind, "contribution": contribution, "body": body,
                           "job_id": job_id, "grant_ids": tuple(grant_ids), "local_only": local_only})
        if contribution == "sonic.generate.batch":
            items = body.get("items", [])
            if not 1 <= len(items) <= 50:
                raise ValueError("batch must hold 1-50 items")
            out = []
            for i, it in enumerate(items):
                text = it.get("input", {}).get("text", "")
                if self.fail_marker and self.fail_marker in text:
                    out.append({"index": i, "task": it.get("task"), "status": "failed", "asset_id": None,
                                "error": {"code": "job_failed", "message": "fake failure"}})
                else:
                    out.append({"index": i, "task": it.get("task"), "status": "succeeded",
                                "asset_id": f"asset:fake-{abs(hash(text)) % 10**8}", "result": {"text": text}})
            ok = sum(x["status"] == "succeeded" for x in out)
            return {"fake": True, "items": out, "succeeded_count": ok, "requested_count": len(items),
                    "partial": ok != len(items)}
        raise DelegationUnavailable("contribution not faked")

    @staticmethod
    def fetch_audio(item, utterance) -> bytes:
        """A short PCM16 24 kHz mono tone whose length follows the text (stands in for the received audio)."""
        import io, math, struct, wave
        n = 2400 + 240 * min(len(utterance["speak"]), 50)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000)
            w.writeframes(b"".join(struct.pack("<h", int(3000 * math.sin(i / 20))) for i in range(n)))
        return buf.getvalue()
