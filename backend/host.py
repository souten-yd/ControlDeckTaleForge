"""The Host runtime API TaleForge uses while it narrates: one Host Job per run, the job-scoped service
credential (memory only, refreshed before it expires), progress, cancel, and receiving the audio that
SonicForge made (through the Host; TaleForge never learns SonicForge's URL).

Routes (ControlDeck `backend/app/addon_runtime`):
  POST  /api/v1/addon-runtime/tale-forge/jobs                         {title, local_only}  -> {job, access_token, expires_at}
  POST  /api/v1/addon-runtime/tale-forge/jobs/{id}/credential/refresh                       -> {access_token, expires_at}
  PATCH /api/v1/addon-runtime/tale-forge/jobs/{id}                    {phase, progress, status?}
  GET   /api/v1/addon-runtime/tale-forge/jobs/{id}/control                                  -> {cancel_requested}
  GET   /api/v1/addon-runtime/tale-forge/delegate/sonic-forge/assets/{asset}/content?job_id=   (Host PR: delegation asset fetch)
  PUT   /api/v1/addon-runtime/tale-forge/jobs/{id}/staged             audio bytes, Content-Type -> {grant_id, kind, name, size, expires_at}
  DELETE /api/v1/addon-runtime/tale-forge/jobs/{id}/staged/{grant}    (job staging: a small input kept for this Job only)

Books are always local_only: the Host Job is created with the flag and it cannot be lowered.
No token, book text or raw path is logged or returned in an error.
"""
import json
import threading
import time
from urllib.parse import quote

import httpx

from .delegation import CALLER, DelegationError, DelegationUnavailable

API = "/api/v1/addon-runtime"
REFRESH_BEFORE_SEC = 300      # Host tokens live ~10 min; refresh when less than this is left
ASSET_MAX_BYTES = 64 * 1024 * 1024   # the Host refuses more than this per asset as well
RESULT_MAX_BYTES = 12 * 1024         # the Host keeps a terminal result to 16 KiB
KEEP_ALIVE_SEC = 60.0                # how often a running job looks whether its credential needs rolling
CONTROL_POLL_SEC = 5.0               # how often a Host-side cancel is looked for
MIN_PROGRESS_GAP_SEC = 0.6           # the Host accepts job updates at 2 Hz at most


class HostError(Exception):
    def __init__(self, message, *, code="host_error", status=None):
        super().__init__(message)
        self.code, self.status = code, status


def _detail(r: httpx.Response) -> tuple[str, str]:
    try:
        d = r.json().get("detail", {})
    except (ValueError, AttributeError):
        d = {}
    if isinstance(d, dict):
        return str(d.get("code") or f"http_{r.status_code}"), str(d.get("message") or "")[:200]
    return f"http_{r.status_code}", str(d)[:200]


class HostRuntime:
    def __init__(self, base_url: str, *, transport: httpx.BaseTransport | None = None, timeout: float = 30.0):
        self.base_url = (base_url or "").rstrip("/")
        self._client = httpx.Client(timeout=timeout, follow_redirects=False, transport=transport)

    def _headers(self, authorization: str) -> dict:
        return {"Authorization": authorization, "X-Control-Deck-Addon-ID": CALLER}

    def open_job(self, incoming_authorization: str, title: str, *, detached: bool = False) -> "HostJob":
        """Create the Host Job for one narration run with the (short-lived) token the Host put on the
        user's request. The answer carries the job-scoped credential used from here on. `detached`: the token is
        that of a running Host Job, and a separate Job of the same user is wanted (LineKey)."""
        if not self.base_url or not incoming_authorization:
            raise DelegationUnavailable("Host runtime is not configured", code="not_configured")
        try:
            r = self._client.post(f"{self.base_url}{API}/{CALLER}/jobs",
                                  json={"title": title[:300], "local_only": True, **({"detached": True} if detached else {})},
                                  headers=self._headers(incoming_authorization))
        except httpx.HTTPError as e:
            raise DelegationUnavailable(f"Host unreachable: {type(e).__name__}", code="host_unreachable") from e
        if r.status_code != 201:
            code, msg = _detail(r)
            raise HostError(msg or "Host refused to create the job", code=code, status=r.status_code)
        try:
            body = r.json()
            job = body["job"]["id"]
            token, exp = body["access_token"], int(body["expires_at"])
        except (ValueError, KeyError, TypeError) as e:
            raise HostError("malformed Host answer", code="invalid_host_response") from e
        if body.get("created") is not True:
            raise HostError("Host did not create a new job", code="invalid_host_response")
        return HostJob(self, job, f"Bearer {token}", exp).keep_alive()


    def staging_available(self, authorization: str) -> bool | None:
        """Whether this Host has the job staging route (a recording can be handed to SonicForge). Asked without a
        Job: a Host that has the route refuses the made-up job id (401/403), one that lacks it answers 404.
        None when the Host cannot be asked."""
        if not self.base_url or not authorization:
            return None
        try:
            r = self._client.put(f"{self.base_url}{API}/{CALLER}/jobs/probe/staged", content=b"",
                                 headers={**self._headers(authorization), "Content-Type": "audio/wav"})
        except httpx.HTTPError:
            return None
        if r.status_code >= 500:
            return None
        return r.status_code not in (404, 405)


class LineKey:
    """One Host Job for all the books that wait for their turn. The Host lets a user have 8 running Jobs per Add-on, so a
    waiting book holds none: its own Job is opened from this one when its turn comes, long after the token of the user's
    request has expired. Opened by the first book that waits, closed when no book waits."""

    def __init__(self, open_job):
        self._open, self._lock, self._job, self._held = open_job, threading.Lock(), None, 0

    def hold(self, authorization: str):
        """Returns `(authorization(), release())`; `release` may be called more than once."""
        with self._lock:
            if self._job is None:
                self._job = self._open(authorization)
            self._held += 1
            job, held = self._job, [True]

        def release():
            with self._lock:
                if not held:
                    return
                held.clear()
                self._held -= 1
                if self._held:
                    return
                self._job = None
            job.finish("succeeded")
        return job.authorization, release


class HostJob:
    """One Host Job. Thread-safe. The credential is held in memory only."""

    def __init__(self, host: HostRuntime, job_id: str, authorization: str, expires_at: int):
        self.host, self.id = host, job_id
        self._auth, self._exp = authorization, expires_at
        self._lock = threading.Lock()
        self._last_update = 0.0
        self._last_control = 0.0
        self._cancel = False
        self.finished = False
        self._keeper_stopped = threading.Event()

    # -- credential

    def authorization(self) -> str:
        """The current Authorization value; rolled first when it is about to expire (heartbeat)."""
        with self._lock:
            if self._exp - time.time() < REFRESH_BEFORE_SEC:
                self._refresh_locked()
            return self._auth

    def keep_alive(self) -> "HostJob":
        """Roll the credential in the background until `finish`. One delegated call may last as long as the credential
        itself, and the Host never rolls one that has already expired: refreshing only between calls loses the run."""
        if self.finished or self._keeper_stopped.is_set():
            return self
        threading.Thread(target=self._keep, daemon=True, name=f"taleforge-hostjob-{self.id[:8]}").start()
        return self

    def _keep(self):
        while not self._keeper_stopped.wait(KEEP_ALIVE_SEC):
            try:
                self.authorization()
            except DelegationError:
                pass              # a Host that is restarting: asked again, and the next real call reports it

    def _refresh_locked(self):
        h = self.host
        try:
            r = h._client.post(f"{h.base_url}{API}/{CALLER}/jobs/{quote(self.id, safe='')}/credential/refresh",
                               headers=h._headers(self._auth))
        except httpx.HTTPError as e:
            raise DelegationUnavailable(f"Host unreachable: {type(e).__name__}", code="host_unreachable") from e
        if r.status_code != 200:   # fail closed: an expired or revoked credential is never replaced by anything else
            code, msg = _detail(r)
            raise DelegationUnavailable(msg or "credential refresh refused", code=f"credential_{code}", status=r.status_code)
        try:
            body = r.json()
            self._auth, self._exp = f"Bearer {body['access_token']}", int(body["expires_at"])
        except (ValueError, KeyError, TypeError) as e:
            raise DelegationError("malformed Host answer", code="invalid_host_response") from e

    # -- job state

    def _patch(self, body: dict):
        h = self.host
        r = h._client.patch(f"{h.base_url}{API}/{CALLER}/jobs/{quote(self.id, safe='')}", json=body,
                            headers=h._headers(self.authorization()))
        if r.status_code != 200:
            code, msg = _detail(r)
            raise HostError(msg or "Host job update refused", code=code, status=r.status_code)

    def progress(self, done: int, total: int, phase: str = "narrating", message: str | None = None, *, force=False):
        """Best effort: a failed or throttled progress update never stops the narration."""
        now = time.monotonic()
        if not force and now - self._last_update < MIN_PROGRESS_GAP_SEC:
            return
        self._last_update = now
        body = {"phase": phase, "progress": {"completed": max(0, done), "total": max(1, total)}}
        if message:
            body["message"] = message[:200]
        try:
            self._patch(body)
        except (HostError, DelegationError, httpx.HTTPError):
            pass

    def cancel_requested(self) -> bool:
        """True once the user cancelled this Host Job from the Host's job list (polled, not pushed)."""
        if self._cancel:
            return True
        now = time.monotonic()
        if now - self._last_control < CONTROL_POLL_SEC:
            return False
        self._last_control = now
        h = self.host
        try:
            r = h._client.get(f"{h.base_url}{API}/{CALLER}/jobs/{quote(self.id, safe='')}/control",
                              headers=h._headers(self.authorization()))
            if r.status_code == 200 and r.json().get("cancel_requested") is True:
                self._cancel = True
        except (httpx.HTTPError, ValueError, DelegationError):
            pass
        return self._cancel

    def finish(self, status: str, *, result: dict | None = None, error: str | None = None):
        """Terminal update (succeeded / failed / canceled). Never raises; the TaleForge job tree is the record."""
        self._keeper_stopped.set()
        if self.finished:
            return
        self.finished = True
        body: dict = {"phase": "finished", "status": status}
        if status == "failed":
            body["error"] = (error or "narration failed")[:1000]
        if result is not None and len(json.dumps(result).encode()) <= RESULT_MAX_BYTES:
            body["result"] = result
        try:
            self._patch(body)
        except (HostError, DelegationError, httpx.HTTPError):
            pass

    # -- staging: hand a small input (a reference recording) to the Host for this Job only

    def stage(self, data: bytes, content_type: str = "audio/wav") -> str:
        """Leave `data` with the Host and get a short-lived read grant bound to this Job (30 minutes, or until the Job
        ends). Only a delegation of this Job that lists the grant can read it. A Host without the route answers 404."""
        h = self.host
        try:
            r = h._client.put(f"{h.base_url}{API}/{CALLER}/jobs/{quote(self.id, safe='')}/staged", content=data,
                              headers={**h._headers(self.authorization()), "Content-Type": content_type})
        except httpx.HTTPError as e:
            raise DelegationUnavailable(f"Host unreachable: {type(e).__name__}", code="host_unreachable") from e
        if r.status_code in (404, 405):
            raise DelegationUnavailable("the Host has no staging route", code="reference_route_missing", status=r.status_code)
        if r.status_code != 201:
            raise DelegationError("the Host refused the recording", code="reference_stage_refused", status=r.status_code)
        try:
            grant = r.json()["grant_id"]
        except (ValueError, KeyError, TypeError) as e:
            raise DelegationError("malformed Host answer", code="invalid_host_response") from e
        if not isinstance(grant, str) or not grant.startswith("grant:"):
            raise DelegationError("malformed Host answer", code="invalid_host_response")
        return grant

    def unstage(self, grant_id: str) -> None:
        """Remove a staged input before the Job ends. Best effort: the Host removes it with the Job anyway."""
        h = self.host
        try:
            h._client.delete(f"{h.base_url}{API}/{CALLER}/jobs/{quote(self.id, safe='')}/staged/{quote(grant_id, safe=':')}",
                             headers=h._headers(self.authorization()))
        except (httpx.HTTPError, DelegationError):
            pass

    # -- audio

    def fetch_audio(self, item: dict, utterance: dict) -> bytes:
        """The bytes of the asset SonicForge reported for this utterance, through the Host."""
        asset = item.get("asset_id")
        if not isinstance(asset, str) or not asset.startswith("asset:"):
            raise ValueError("no asset id in the result item")
        h = self.host
        path = f"{API}/{CALLER}/delegate/sonic-forge/assets/{quote(asset, safe=':')}/content"
        try:
            with h._client.stream("GET", f"{h.base_url}{path}", params={"job_id": self.id},
                                  headers=h._headers(self.authorization())) as r:
                if r.status_code != 200:
                    r.read()
                    code, msg = _detail(r)
                    raise DelegationError(msg or "audio could not be received", code=code, status=r.status_code)
                chunks, total = [], 0
                for chunk in r.iter_bytes():
                    total += len(chunk)
                    if total > ASSET_MAX_BYTES:
                        raise ValueError("audio asset is too large")
                    chunks.append(chunk)
        except httpx.HTTPError as e:
            raise DelegationUnavailable(f"Host unreachable: {type(e).__name__}", code="host_unreachable") from e
        return b"".join(chunks)
