"""CV studio: make a voice, listen, keep it on a shelf, cast it to a character.

A voice is made in SonicForge (through the Host delegation, always local_only) in one of three ways:

  description  `sonic.voice.cast` stage `design` makes candidates from a caption and scores them; the one the user
               keeps is registered with stage `preset` when the CV is saved
  reference    `sonic.voice.create` method `clone` from a recording the user confirmed the rights of. The recording
               is left with the Host for the draft's Job (`PUT …/jobs/{id}/staged` -> a short-lived grant), the grant
               travels in the delegation (`grant_ids` + `input.reference_grant`; the Host swaps in the copy SonicForge
               may read) and is removed afterwards. A Host without the staging route reports `reference_route_missing`.
  existing     a voice already in SonicForge (`sonic.voice.list`), heard once through `sonic.generate.batch`

TaleForge keeps: the CV ledger (name, shelf, how it was made, SonicForge voice id, rev, rights), a small sample, and
the cast (series + character name -> CV). The voice itself stays in SonicForge. Nothing here logs a caption, a name
or audio; errors carry codes only.
"""
import hashlib
import io
import json
import logging
import re
import shutil
import threading
import time
import unicodedata
import uuid
import wave
from pathlib import Path

import sqlalchemy as sa

from .. import generate
from ..config import Settings
from ..delegation import DelegationError, DelegationUnavailable, FakeSonicForge, HostDelegation
from ..host import HostError, HostRuntime
from ..speakers import voice
from ..store import Store
from . import profile, tables as t
from ..speakers.ai import AIError, HostAI
from .direction import directions

log = logging.getLogger("taleforge.cv")

SONIC = "sonic-forge"
METHODS = ("description", "reference", "existing")
RIGHTS = ("own_voice", "licensed", "synthetic")      # what the user may say about a recording
SHELVES = ("library", "series")
DEFAULT_SAMPLE = "こんにちは。今日はいい天気ですね。少し歩いて、それからお茶にしましょうか。"
SEEDS = (1101, 2202, 3303, 4404, 5505, 6606)          # SonicForge's own default seeds
MAX_CANDIDATES = 6
REFERENCE_MAX_BYTES = 20 * 1024 * 1024
REFERENCE_SEC = (2.0, 60.0)
DRAFT_TTL_SEC = 24 * 3600
STAGING_RECHECK_SEC = 600
JA = re.compile(r"[぀-ヿ㐀-鿿]")
NAME_MAX, NOTE_MAX, TEXT_MAX = 120, 400, 200


class CvError(Exception):
    def __init__(self, code: str, message: str = "", status: int = 422):
        super().__init__(message or code)
        self.code, self.message, self.status = code, message, status


def _clean(value, limit: int) -> str:
    return " ".join("".join(c for c in str(value or "") if ord(c) >= 32 and ord(c) != 127).split())[:limit]


def _seconds(data: bytes) -> float:
    with wave.open(io.BytesIO(data), "rb") as w:
        return generate.pcm_frames(w) / float(w.getframerate() or 1)


def _context(value) -> dict:
    """What the screen was doing when it began (kept with the draft so a reopened page continues): small and plain."""
    out = {}
    if isinstance(value, dict):
        if value.get("narrator"):
            out["narrator"] = str(value["narrator"])[:64]
        fp = value.get("for_person")
        if isinstance(fp, dict):
            out["for_person"] = {"work_id": str(fp.get("work_id") or "")[:64], "id": str(fp.get("id") or "")[:64],
                                 "name": _clean(fp.get("name"), NAME_MAX), "series_id": (str(fp["series_id"])[:64] if fp.get("series_id") else None)}
        if value.get("replace"):
            out["replace"] = str(value["replace"])[:64]
    return out


def _design_seeds(context: dict, count: int, variation: int) -> list[int]:
    """Keep shelf/narrator defaults. Give each book role a stable offset within SonicForge's signed 31-bit range."""
    person = context.get("for_person") or {}
    offset = 0
    if person.get("work_id") and person.get("id"):
        key = json.dumps([person["work_id"], person["id"]], separators=(",", ":")).encode()
        offset = int.from_bytes(hashlib.blake2s(key, digest_size=4).digest(), "big") % (2**31 - 2_000_000)
        offset += 1_000_000  # leave room for all 10,000 variations above the default range
    return [offset + s + 97 * variation for s in SEEDS[:count]]


class _Session:
    """One Host Job (or the fake) for one piece of work: the delegation, the audio receiver and the job id."""

    def __init__(self, delegation, fetch, job_id: str, host_job=None):
        self.delegation, self.fetch, self.job_id, self.host_job = delegation, fetch, job_id, host_job

    def call(self, kind: str, contribution: str, body: dict, grant_ids: tuple = ()) -> dict:
        out = self.delegation.call(SONIC, kind, contribution, body, job_id=self.job_id, grant_ids=grant_ids, local_only=True)
        if not isinstance(out, dict):
            raise DelegationError("malformed answer", code="invalid_sonic_response")
        return out

    def progress(self, done: int, total: int, phase: str):
        if self.host_job is not None:
            self.host_job.progress(done, total, phase)

    def cancel_requested(self) -> bool:
        return bool(self.host_job is not None and self.host_job.cancel_requested())

    def finish(self, status: str, error: str | None = None):
        if self.host_job is not None:
            self.host_job.finish(status, error=error)


class CvService:
    def __init__(self, settings: Settings, store: Store, delegation, speakers, *, rate_fn=None, effective_cast=None, default_voice=None, cast_narrator=None):
        self.settings, self.store, self.owner = settings, store, settings.owner
        self.engine = store.engine
        self.fake = settings.fake_sonic
        self.delegation = delegation
        self.speakers = speakers
        self.effective_cast = effective_cast or (lambda work_id, voices: voices)
        self.rate_fn = rate_fn or (lambda work_id: None)
        self.cast_narrator = cast_narrator
        self.default_voice = default_voice or (lambda work_id: "")
        self.root = settings.data_dir / "cv"
        self._threads: dict[str, threading.Thread] = {}
        self._lock = threading.Lock()
        # Turning a recording TaleForge holds into a Host grant SonicForge may read: the Host's job staging route.
        self.stage_reference = (lambda session, path: f"grant:fake-{path.stem}") if self.fake else self._stage_with_host
        self._staging: tuple[bool, float] | None = None   # (the Host has the route, when that was learnt)
        with self.engine.begin() as c:   # a draft that was being made when the server stopped has lost its worker
            c.execute(sa.update(t.drafts).where(t.drafts.c.state == "running")
                      .values(state="failed", error="interrupted", updated=time.time()))
            # registering was cut short: the draft waits for the choice again (the candidates are still on disk)
            c.execute(sa.update(t.drafts).where(t.drafts.c.state == "saving")
                      .values(state="ready", error="interrupted", updated=time.time()))
        self._previews: dict[str, dict] = {}    # cv id -> {state, error}: the typed-line preview being made (memory only)

    _host_transport = None  # tests inject an httpx.MockTransport

    # ------------------------------------------------------------ what can be used here

    def _stage_with_host(self, session: "_Session", path: Path) -> str:
        if session.host_job is None:
            raise DelegationUnavailable("no Host job", code="not_configured")
        try:
            grant = session.host_job.stage(path.read_bytes(), "audio/wav")    # uploads are always PCM16 WAV here
        except DelegationUnavailable as e:
            if e.code == "reference_route_missing":
                self._staging = (False, time.time())
            raise
        self._staging = (True, time.time())
        return grant

    def _has_staging(self, host_auth: str | None) -> bool:
        """An older ControlDeck has no staging route. Asked once in a while (with the request's own credential, kept
        nowhere); when it cannot be asked the last answer stands, and with no answer yet the way is offered."""
        if self.fake:
            return True
        known = self._staging
        if known and time.time() - known[1] < STAGING_RECHECK_SEC:
            return known[0]
        if host_auth and self.settings.host_url:
            got = HostRuntime(self.settings.host_url, transport=self._host_transport).staging_available(host_auth)
            if got is not None:
                self._staging = (got, time.time())
                return got
        return known[0] if known else True

    def capabilities(self, host_auth: str | None = None) -> dict:
        ready = self.fake or bool(self.settings.host_url)

        def way(ok, reason):
            return {"available": bool(ok), "reason": None if ok else reason}
        return {"fake": self.fake,
                "methods": {"description": way(ready, "not_configured"),
                            "reference": way(ready and self._has_staging(host_auth),
                                             "reference_route_missing" if ready else "not_configured"),
                            "existing": way(ready, "not_configured")},
                "rights": list(RIGHTS), "default_sample_text": DEFAULT_SAMPLE,
                "limits": {"candidates": MAX_CANDIDATES, "reference_seconds": list(REFERENCE_SEC),
                           "reference_bytes": REFERENCE_MAX_BYTES}}

    def _session(self, host_auth: str | None, title: str, *, timeout: float | None = None) -> _Session:
        if self.fake:
            return _Session(self.delegation, FakeSonicForge.fetch_audio, "fake-host-job")
        if not host_auth or not self.settings.host_url:
            raise CvError("not_configured", status=503)
        try:
            job = HostRuntime(self.settings.host_url, transport=self._host_transport).open_job(host_auth, f"TaleForge: {title}")
        except DelegationError as e:
            raise CvError(e.code, status=502) from e
        except HostError as e:
            raise CvError("host_job_refused", e.code, status=502 if (e.status or 0) >= 500 else 403) from e
        return self.session_of(job, timeout=timeout)

    def session_of(self, job, *, timeout: float | None = None) -> _Session:
        """Work that belongs to a Host Job already open (the narration that first needs a narrator)."""
        delegation = HostDelegation(self.settings.host_url, job.authorization, transport=self._host_transport,
                                    **({"timeout": timeout} if timeout else {}))
        return _Session(delegation, job.fetch_audio, job.id, job)

    def _speak(self, session: _Session, voice_id: str, text: str) -> bytes:
        """One line in one voice (`sonic.generate.batch` with a single item), as PCM16 WAV."""
        answer = session.call("agent_tools", "sonic.generate.batch", {"items": [{
            "task": "speech.tts.synthesize", "input": {"text": text, "voice_id": voice_id},
            "quality": "balanced", "content_language": "ja", "output": {"format": "wav"}}]})
        items = answer.get("items")
        item = items[0] if isinstance(items, list) and items and isinstance(items[0], dict) else {}
        if item.get("status") != "succeeded":
            raise DelegationError("preview failed", code=str((item.get("error") or {}).get("code") or "preview_failed"))
        return generate._pcm16(session.fetch(item, {"speak": text, "vary": True}))

    # ------------------------------------------------------------ files

    def _draft_dir(self, draft_id: str) -> Path:
        return self.root / "drafts" / draft_id

    def _voice_dir(self, cv_id: str) -> Path:
        return self.root / "voices" / cv_id

    def _upload(self, upload_id: str) -> tuple[Path, dict]:
        if not re.fullmatch(r"[0-9a-f]{32}", upload_id or ""):
            raise CvError("unknown_reference", status=404)
        path = self.root / "uploads" / f"{upload_id}.wav"
        try:
            info = json.loads(path.with_suffix(".json").read_text())
        except (OSError, ValueError) as e:
            raise CvError("unknown_reference", status=404) from e
        if not path.exists():
            raise CvError("unknown_reference", status=404)
        return path, info

    def put_reference(self, data: bytes, *, rights_basis: str, rights_confirmed: bool) -> dict:
        """Take in a recording to make a voice from. The rights are asked here, before anything is kept."""
        if rights_confirmed is not True or rights_basis not in RIGHTS:
            raise CvError("voice_rights_required")
        if not data:
            raise CvError("reference_unreadable")
        if len(data) > REFERENCE_MAX_BYTES:
            raise CvError("reference_too_large", status=413)
        try:
            wav = generate._pcm16(data)        # whatever the phone recorded becomes PCM16 mono once
            sec = _seconds(wav)
        except (ValueError, wave.Error, EOFError) as e:
            raise CvError("reference_unreadable") from e
        if sec < REFERENCE_SEC[0]:
            raise CvError("reference_too_short")
        if sec > REFERENCE_SEC[1]:
            raise CvError("reference_too_long")
        upload_id = uuid.uuid4().hex
        path = self.root / "uploads" / f"{upload_id}.wav"
        generate._write_atomic(path, wav)
        generate._write_atomic(path.with_suffix(".json"), json.dumps(
            {"rights_basis": rights_basis, "rights_confirmed": True, "seconds": round(sec, 2), "created": time.time()}).encode())
        return {"upload_id": upload_id, "seconds": round(sec, 2), "rights_basis": rights_basis}

    def _forget_upload(self, upload_id: str | None):
        if upload_id and re.fullmatch(r"[0-9a-f]{32}", upload_id):
            for suffix in (".wav", ".json"):
                (self.root / "uploads" / f"{upload_id}{suffix}").unlink(missing_ok=True)

    def _purge(self):
        """Drafts and recordings nobody saved are not kept (a recording is somebody's voice)."""
        limit = time.time() - DRAFT_TTL_SEC
        with self.engine.begin() as c:
            old = [r[0] for r in c.execute(sa.select(t.drafts.c.id).where(
                t.drafts.c.owner == self.owner, t.drafts.c.state.notin_(("running", "saving")), t.drafts.c.updated < limit))]
            if old:
                c.execute(sa.delete(t.drafts).where(t.drafts.c.owner == self.owner, t.drafts.c.id.in_(old)))
        for draft_id in old:
            shutil.rmtree(self._draft_dir(draft_id), ignore_errors=True)
        uploads = self.root / "uploads"
        if uploads.is_dir():
            for p in uploads.iterdir():
                try:
                    if p.stat().st_mtime < limit:
                        p.unlink()
                except OSError:
                    pass

    # ------------------------------------------------------------ drafts: making a voice

    def _draft(self, r) -> dict:
        inp = json.loads(r["input"])
        candidates = json.loads(r["candidates"])
        # Old pipe WAVs were counted as hours of audio. Restore their actual
        # duration in the response without rewriting a draft being saved.
        for cand in candidates:
            if cand.get("seconds", 0) < 3600:
                continue
            path = self._draft_dir(r["id"]) / f"cand-{int(cand['index'])}.wav"
            try:
                with wave.open(str(path), "rb") as clip:
                    cand["seconds"] = round(generate.pcm_frames(clip) / clip.getframerate(), 2)
            except (OSError, EOFError, wave.Error, ZeroDivisionError):
                # A completed or discarded draft may have lost its temporary file.
                continue
        return {"id": r["id"], "state": r["state"], "method": r["method"],
                "input": {k: inp.get(k) for k in ("name", "description", "sample_text", "candidates", "base_voice_id",
                                                  "rights_basis", "variation")},
                # where the screen was when it began (a person to cast, a CV to remake): a reopened page goes on from it
                "context": inp.get("context") or {}, "cv_id": inp.get("cv_id"), "assign_error": inp.get("assign_error"),
                "candidates": candidates, "profile": inp.get("profile"),
                "progress": {"phase": r["phase"], "done": r["done"], "total": r["total"]} if r["state"] == "running" else None,
                "error": {"code": r["error"]} if r["error"] else None, "created": r["created"], "updated": r["updated"]}

    def _draft_row(self, draft_id: str):
        with self.engine.connect() as c:
            r = c.execute(sa.select(t.drafts).where(t.drafts.c.owner == self.owner, t.drafts.c.id == draft_id)).mappings().first()
        if r is None:
            raise CvError("unknown_draft", status=404)
        return dict(r)

    def get_draft(self, draft_id: str) -> dict:
        return self._draft(self._draft_row(draft_id))

    def _patch_draft(self, draft_id: str, *, only_running=True, expect: str | None = None, **values) -> bool:
        for key in ("candidates", "input"):
            if key in values:
                values[key] = json.dumps(values[key], ensure_ascii=False)
        q = sa.update(t.drafts).where(t.drafts.c.owner == self.owner, t.drafts.c.id == draft_id)
        if expect:
            q = q.where(t.drafts.c.state == expect)
        elif only_running:                    # a cancelled draft is never brought back by its worker
            q = q.where(t.drafts.c.state == "running")
        with self.engine.begin() as c:
            return c.execute(q.values(updated=time.time(), **values)).rowcount > 0

    def start_draft(self, body: dict, host_auth: str | None = None) -> dict:
        method = body.get("method")
        if method not in METHODS:
            raise CvError("invalid_request")
        sample = _clean(body.get("sample_text"), 400) or DEFAULT_SAMPLE
        if not JA.search(sample):
            raise CvError("japanese_required")
        inp: dict = {"name": _clean(body.get("name"), NAME_MAX), "sample_text": sample, "context": _context(body.get("context"))}
        suggest = body.get("suggest") is True
        if suggest:
            person = inp["context"].get("for_person") or {}
            if (method != "description" or not person.get("id") or not person.get("work_id")
                    or inp["context"].get("narrator") or inp["context"].get("replace")):
                raise CvError("invalid_request")
            self.speakers._work(person["work_id"])
            inp["suggest"] = True
        elif method == "description":
            caption = _clean(body.get("description"), 1000)
            if not caption:
                raise CvError("description_required")
            if not JA.search(caption):
                raise CvError("japanese_required")
            n = body.get("candidates", 3)
            if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= MAX_CANDIDATES:
                raise CvError("invalid_request")
            variation = body.get("variation", 0)
            if not isinstance(variation, int) or isinstance(variation, bool) or not 0 <= variation <= 9999:
                raise CvError("invalid_request")
            inp.update(description=caption, candidates=n, variation=variation, rights_basis="designed",
                       seeds=_design_seeds(inp["context"], n, variation))
        elif method == "reference":
            # The rights were confirmed when the recording was taken in; without that record nothing is made.
            _path, info = self._upload(str(body.get("upload_id") or ""))
            if info.get("rights_confirmed") is not True or info.get("rights_basis") not in RIGHTS or body.get("rights_confirmed") is not True:
                raise CvError("voice_rights_required")
            inp.update(upload_id=body["upload_id"], rights_basis=info["rights_basis"],
                       reference_text=_clean(body.get("reference_text"), 1000))
        else:
            base = str(body.get("base_voice_id") or "")
            if not re.fullmatch(r"voice:[A-Za-z0-9._:-]{1,80}", base):
                raise CvError("invalid_request")
            inp.update(base_voice_id=base, rights_basis="sonicforge_voice")
        # asked only after the request itself is in order (the rights check comes before anything goes to the Host)
        way = self.capabilities(host_auth)["methods"][method]
        if not way["available"]:
            raise CvError(way["reason"], status=503 if way["reason"] == "not_configured" else 409)
        self._purge()
        session = self._session(host_auth, "会話から声を提案" if suggest else "声づくり")
        if body.get("discard"):               # the draft this one replaces ("make other candidates"): the server drops it
            try:
                self.discard_draft(str(body["discard"]), keep_upload=inp.get("upload_id"))
            except CvError:
                pass
        now = time.time()
        row = {"id": uuid.uuid4().hex, "owner": self.owner, "state": "running", "method": method,
               "input": json.dumps(inp, ensure_ascii=False), "candidates": "[]", "phase": "starting",
               "done": 0, "total": 0, "created": now, "updated": now}
        with self.engine.begin() as c:
            c.execute(sa.insert(t.drafts).values(**row))
        thread = threading.Thread(target=self._run_draft, args=(row["id"], method, inp, session), daemon=True,
                                  name=f"taleforge-cv-{row['id'][:8]}")
        with self._lock:
            self._threads[row["id"]] = thread
        thread.start()
        return self.get_draft(row["id"])

    def wait(self, draft_id: str, timeout: float = 30.0):
        """Tests and the short grace of a start request: join whatever worker this draft (or `preview:<cv>`) has."""
        thread = self._threads.get(draft_id)
        if thread:
            thread.join(timeout)

    def _alive(self, draft_id: str) -> bool:
        return self._draft_row(draft_id)["state"] == "running"

    def _store_candidate(self, draft_id: str, index: int, data: bytes) -> float:
        generate._write_atomic(self._draft_dir(draft_id) / f"cand-{index}.wav", data)
        return round(_seconds(data), 2)

    def _run_draft(self, draft_id: str, method: str, inp: dict, session: _Session):
        status, error = "failed", "voice_failed"
        try:
            if self.fake and self.settings.fake_delay_ms:      # fake only: leave time to see the progress and to cancel
                time.sleep(min(self.settings.fake_delay_ms * 4, 4000) / 1000)
            if inp.get("suggest"):
                self._patch_draft(draft_id, phase="profiling", total=1)
                person = inp["context"]["for_person"]
                try:
                    name, samples = profile.material(self.speakers, person["work_id"], person["id"])
                except KeyError:
                    raise CvError("unknown_character") from None
                if not samples:
                    raise CvError("profile_no_lines")
                if not self._alive(draft_id) or session.cancel_requested():
                    self._patch_draft(draft_id, state="canceled")
                    status, error = "canceled", None
                    return
                ai = self.speakers.ai if self.fake else HostAI(
                    self.settings.host_url, session.host_job.authorization, transport=self._host_transport, model=profile.MODEL)
                try:
                    suggestion = profile.propose(ai, name, samples)
                except AIError:
                    raise CvError("profile_unavailable") from None
                except ValueError:
                    raise CvError("profile_invalid") from None
                finally:
                    if not self.fake:
                        ai.close()
                if session.cancel_requested():
                    self._patch_draft(draft_id, state="canceled")
                if self._patch_draft(draft_id, state="suggested", phase="", input={**inp, "profile": suggestion}, error=None):
                    status, error = "succeeded", None
                else:
                    status, error = "canceled", None
                return
            if method == "description":
                cands = self._make_design(draft_id, inp, session)
            elif method == "reference":
                cands = self._make_clone(draft_id, inp, session)
            else:
                cands = self._make_existing(draft_id, inp, session)
            if session.cancel_requested():
                self._patch_draft(draft_id, state="canceled")
            if self._patch_draft(draft_id, state="ready", candidates=cands, phase="", error=None):
                status, error = "succeeded", None
            else:
                status = "canceled"
        except (DelegationError, CvError) as e:
            error = e.code
            self._patch_draft(draft_id, state="failed", error=e.code[:80])
        except Exception as e:  # noqa: BLE001  (never log a caption or audio)
            log.error("voice draft failed: %s", type(e).__name__)
            error = type(e).__name__
            self._patch_draft(draft_id, state="failed", error="voice_failed")
        finally:
            session.finish(status, error=error)
            with self._lock:
                self._threads.pop(draft_id, None)

    def _make_design(self, draft_id, inp, session) -> list:
        n = inp["candidates"]
        self._patch_draft(draft_id, phase="designing", done=0, total=n)
        session.progress(0, n * 2, "designing")
        answer = session.call("workflow_executors", "sonic.voice.cast", {
            "stage": "design", "candidates": n, "seeds": inp["seeds"],
            "character": {"id": f"tf-{draft_id[:16]}", "caption": inp["description"], "ref_text": inp["sample_text"]}})
        rows = [r for r in (answer.get("candidates") or []) if isinstance(r, dict) and r.get("status") == "ok"
                and str(r.get("asset_id") or "").startswith("asset:")]
        if not rows:
            raise DelegationError("no candidate", code="voice_design_failed")
        chosen = answer.get("chosen_asset_id")
        out = []
        self._patch_draft(draft_id, phase="receiving", done=0, total=len(rows))
        for i, r in enumerate(rows):
            if not self._alive(draft_id) or session.cancel_requested():
                break
            sec = self._store_candidate(draft_id, i + 1, generate._pcm16(session.fetch(r, {"speak": inp["sample_text"], "vary": True})))
            # SonicForge scored them (violations, ASR error rate) and chose one; TaleForge shows that, it does not re-score.
            out.append({"index": i + 1, "seed": r.get("seed"), "asset_id": r["asset_id"], "seconds": sec,
                        "recommended": r["asset_id"] == chosen, "checked": bool(r.get("checked")),
                        "issues": [str(v)[:40] for v in (r.get("violations") or [])][:6]})
            self._patch_draft(draft_id, done=i + 1, candidates=out)
            session.progress(n + i + 1, n * 2, "receiving")
        return out

    def _make_clone(self, draft_id, inp, session) -> list:
        path, _info = self._upload(inp["upload_id"])
        self._patch_draft(draft_id, phase="cloning", done=0, total=2)
        grant = self.stage_reference(session, path)
        body = {"name": inp["name"] or "TaleForge CV", "method": "clone", "languages": ["ja"],
                "reference_grant": grant, "rights_confirmed": True}
        if inp.get("reference_text"):
            body["reference_text"] = inp["reference_text"]
        try:
            answer = session.call("agent_tools", "sonic.voice.create", body, grant_ids=(grant,))
        finally:   # SonicForge has copied what it needs; the Host does not keep the recording for the rest of the Job
            if session.host_job is not None:
                session.host_job.unstage(grant)
        voice_id = str(answer.get("voice_id") or "")
        if not voice_id.startswith("voice:"):
            raise DelegationError("no voice id", code="invalid_sonic_response")
        self._patch_draft(draft_id, phase="previewing", done=1, voice_id=voice_id)
        return [self._heard(draft_id, inp, session, voice_id)]

    def _make_existing(self, draft_id, inp, session) -> list:
        self._patch_draft(draft_id, phase="previewing", done=0, total=1, voice_id=inp["base_voice_id"])
        return [self._heard(draft_id, inp, session, inp["base_voice_id"])]

    def _heard(self, draft_id, inp, session, voice_id) -> dict:
        sec = self._store_candidate(draft_id, 1, self._speak(session, voice_id, inp["sample_text"]))
        return {"index": 1, "seed": None, "asset_id": None, "seconds": sec, "recommended": True, "checked": False, "issues": []}

    def cancel_draft(self, draft_id: str) -> dict:
        self._draft_row(draft_id)
        self._patch_draft(draft_id, state="canceled")
        return self.get_draft(draft_id)

    def discard_draft(self, draft_id: str, *, keep_upload: str | None = None) -> dict:
        row = self._draft_row(draft_id)
        self._patch_draft(draft_id, state="canceled")
        with self.engine.begin() as c:
            c.execute(sa.delete(t.drafts).where(t.drafts.c.owner == self.owner, t.drafts.c.id == draft_id))
        shutil.rmtree(self._draft_dir(draft_id), ignore_errors=True)
        upload = json.loads(row["input"]).get("upload_id")
        if upload != keep_upload:
            self._forget_upload(upload)
        return {"discarded": draft_id}

    def drafts(self) -> list[dict]:
        """Voices being made: running, waiting for the choice, being registered, or failed. Newest first."""
        with self.engine.connect() as c:
            rows = c.execute(sa.select(t.drafts).where(t.drafts.c.owner == self.owner,
                                                       t.drafts.c.state.in_(("running", "ready", "suggested", "saving", "failed")))
                             .order_by(t.drafts.c.created.desc())).mappings().all()
        return [self._draft(dict(r)) for r in rows]

    def activity_items(self) -> list[dict]:
        out = []
        for d in self.drafts():
            p = d["progress"]
            out.append({"kind": "voice", "id": d["id"], "draft_id": d["id"],
                        "title": d["input"].get("name") or (d["context"].get("for_person") or {}).get("name") or "",
                        "state": {"running": "running", "saving": "running", "ready": "waiting_choice", "suggested": "waiting_choice", "failed": "failed"}[d["state"]],
                        "phase": "saving" if d["state"] == "saving" else (p or {}).get("phase") or "",
                        "progress": p["done"] / p["total"] if p and p["total"] and p["phase"] == "receiving" else None,
                        "error": d["error"]})
        return out

    def candidate_audio(self, draft_id: str, index: int) -> Path:
        self._draft_row(draft_id)
        path = self._draft_dir(draft_id) / f"cand-{int(index)}.wav"
        if not path.exists():
            raise CvError("not_found", status=404)
        return path

    # ------------------------------------------------------------ the ledger and its shelves

    def _row(self, cv_id: str) -> dict:
        with self.engine.connect() as c:
            r = c.execute(sa.select(t.voices).where(t.voices.c.owner == self.owner, t.voices.c.id == cv_id)).mappings().first()
        if r is None:
            raise CvError("unknown_cv", status=404)
        return dict(r)

    def _public(self, r: dict, used: dict | None = None) -> dict:
        return {"id": r["id"], "name": r["name"], "shelf": r["shelf"], "series_id": r["series_id"], "method": r["method"],
                "description": r["description"], "sample_text": r["sample_text"], "base_voice_id": r["base_voice_id"],
                "voice_id": r["voice_id"], "rev": r["rev"], "seed": r["seed"], "engine": r["engine"],
                "rights_basis": r["rights_basis"], "rights_confirmed": bool(r["rights_confirmed"]), "note": r["note"],
                "fake": bool(r["fake"]), "has_sample": (self._voice_dir(r["id"]) / "sample.wav").exists(),
                "used_by": (used or {}).get(r["id"], 0), "created": r["created"], "updated": r["updated"]}

    def _used(self) -> dict:
        with self.engine.connect() as c:
            rows = c.execute(sa.select(t.cast.c.cv_id, sa.func.count()).where(t.cast.c.owner == self.owner)
                             .group_by(t.cast.c.cv_id)).all()
            used = dict(rows)
            from ..speakers.tables import ensemble, labels
            e, l = ensemble.c, labels.c
            # Count each simultaneous quote once, even if split into multiple utterances.
            groups = sa.select(e.cv_id, e.work_id, l.qid).select_from(ensemble.join(labels, sa.and_(
                e.owner == l.owner, e.work_id == l.work_id, e.utt_id == l.utt_id
            ))).where(e.owner == self.owner).distinct().subquery()
            for cv, n in c.execute(sa.select(groups.c.cv_id, sa.func.count()).group_by(groups.c.cv_id)):
                used[cv] = used.get(cv, 0) + n
        return used

    def _series(self) -> list[dict]:
        return self.speakers.repo.list_series()

    def _check_shelf(self, shelf, series_id):
        if shelf not in SHELVES:
            raise CvError("invalid_request")
        if shelf == "library":
            return None
        if not series_id or self.speakers.repo.get_series(series_id) is None:
            raise CvError("unknown_series", status=404)
        return series_id

    def shelves(self) -> dict:
        """Every CV, with the series they can be shelved under (the screen groups them: library, then each series)."""
        with self.engine.connect() as c:
            rows = c.execute(sa.select(t.voices).where(t.voices.c.owner == self.owner).order_by(t.voices.c.created)).mappings().all()
        used = self._used()
        return {"voices": [self._public(dict(r), used) for r in rows][::-1],
                "series": [{"id": s["id"], "title": s["title"], "author": s["author"]} for s in self._series()],
                "fake": self.fake}

    def get(self, cv_id: str) -> dict:
        return self._public(self._row(cv_id), self._used())

    def save_draft(self, draft_id: str, body: dict, host_auth: str | None = None) -> dict:
        """The user's choice ends the wait: the draft goes on by itself from here (register the voice in SonicForge if
        it is not there yet, write the ledger, cast it to the character it was made for). The request only starts
        that; the page may leave. `replace` gives an existing CV this voice instead (rev + 1; its characters keep it).
        Returns the draft (`saving`, then `saved` with `cv_id`; back to `ready` with an error if registering failed)."""
        row = self._draft_row(draft_id)
        if row["state"] != "ready":
            raise CvError("draft_not_ready", status=409)
        inp, cands = json.loads(row["input"]), json.loads(row["candidates"])
        replace = body.get("replace")
        old = self._row(replace) if replace else None
        name = _clean(body.get("name"), NAME_MAX) or (old["name"] if old else "")
        if not name:
            raise CvError("name_required")
        shelf = body.get("shelf") or (old["shelf"] if old else "library")
        series_id = self._check_shelf(shelf, body.get("series_id") or (old["series_id"] if old and shelf == "series" else None))
        index = body.get("candidate") or next((c["index"] for c in cands if c.get("recommended")), cands[0]["index"] if cands else 0)
        cand = next((c for c in cands if c["index"] == index), None)
        if cand is None or not (self._draft_dir(draft_id) / f"cand-{cand['index']}.wav").exists():
            raise CvError("unknown_candidate", status=404)
        to = body.get("assign_to") if isinstance(body.get("assign_to"), dict) else None
        narrator = body.get("narrator")
        if narrator:
            if to or replace or narrator != (inp.get("context") or {}).get("narrator") or not self.cast_narrator:
                raise CvError("invalid_request")
            if narrator != "default":
                self.speakers._work(narrator)
        if to:
            self.speakers._work(str(to.get("work_id") or ""))     # 404 now, not after the voice is registered
        plan = {"narrator": narrator, "name": name, "shelf": shelf, "series_id": series_id, "candidate": cand["index"], "replace": old["id"] if old else None,
                "note": _clean(body.get("note"), NOTE_MAX) if body.get("note") is not None else (old["note"] if old else ""),
                "assign_to": {"work_id": str(to["work_id"]), "character_id": str(to.get("character_id") or "")} if to else None}
        # The Host Job for registering is opened with this request's credential; from here on only the job's own is used.
        session = self._session(host_auth, "声の登録") if row["method"] == "description" else None
        if not self._patch_draft(draft_id, expect="ready", state="saving", error=None, input={**inp, "save": plan}):
            if session:
                session.finish("canceled")
            raise CvError("draft_not_ready", status=409)
        thread = threading.Thread(target=self._run_save, args=(draft_id, session), daemon=True, name=f"taleforge-cv-save-{draft_id[:8]}")
        with self._lock:
            self._threads[draft_id] = thread
        thread.start()
        return self.get_draft(draft_id)

    def _run_save(self, draft_id: str, session):
        status, error = "failed", "voice_failed"
        try:
            row = self._draft_row(draft_id)
            inp, cands = json.loads(row["input"]), json.loads(row["candidates"])
            plan = inp["save"]
            cand = next(c for c in cands if c["index"] == plan["candidate"])
            source = self._draft_dir(draft_id) / f"cand-{cand['index']}.wav"
            voice_id = row["voice_id"]
            if row["method"] == "description":
                answer = session.call("workflow_executors", "sonic.voice.cast", {
                    "stage": "preset", "asset_id": cand["asset_id"], "voice_name": plan["name"],
                    **({"seed": cand["seed"]} if isinstance(cand.get("seed"), int) else {}),
                    "character": {"id": f"tf-{draft_id[:16]}", "name": plan["name"], "caption": inp["description"],
                                  "ref_text": inp["sample_text"]}})
                voice_id = str(answer.get("voice_id") or "")
            if not str(voice_id or "").startswith("voice:"):
                raise DelegationError("no voice id", code="invalid_sonic_response")
            old = self._row(plan["replace"]) if plan.get("replace") else None
            now = time.time()
            values = {"name": plan["name"], "shelf": plan["shelf"], "series_id": plan["series_id"], "method": row["method"],
                      "description": inp.get("description") or "", "sample_text": inp["sample_text"],
                      "base_voice_id": inp.get("base_voice_id"), "voice_id": voice_id, "seed": cand.get("seed"),
                      "rights_basis": inp["rights_basis"], "rights_confirmed": 1, "note": plan["note"],
                      "fake": 1 if self.fake else 0, "updated": now}
            cv_id = old["id"] if old else uuid.uuid4().hex
            with self.speakers.ensemble_lock, self.engine.begin() as c:
                if old:
                    from ..speakers.tables import ensemble
                    e = ensemble.c
                    groups = sa.select(e.work_id, e.utt_id).where(e.owner == self.owner, e.cv_id == cv_id)
                    duplicate = sa.select(e.cv_id).join(t.voices, e.cv_id == t.voices.c.id).where(
                        e.owner == self.owner, e.cv_id != cv_id, t.voices.c.voice_id == voice_id,
                        sa.tuple_(e.work_id, e.utt_id).in_(groups))
                    if c.execute(duplicate).first():
                        raise CvError("invalid_ensemble", status=409)
                generate._write_atomic(self._voice_dir(cv_id) / "sample.wav", source.read_bytes())
                if old:
                    c.execute(sa.update(t.voices).where(t.voices.c.owner == self.owner, t.voices.c.id == cv_id)
                              .values(rev=old["rev"] + 1, **values))
                else:
                    c.execute(sa.insert(t.voices).values(id=cv_id, owner=self.owner, rev=1, created=now, **values))
            done = {**inp, "cv_id": cv_id}
            if plan.get("narrator"):
                done["assign_error"] = self.cast_narrator(plan["narrator"], voice_id)
            if plan.get("assign_to"):      # "save and use for this person": the server casts it, not the page
                try:
                    self.assign(plan["assign_to"]["work_id"], plan["assign_to"]["character_id"], cv_id)
                except CvError as e:
                    done["assign_error"] = e.code
            self._patch_draft(draft_id, expect="saving", state="saved", input=done, error=None)
            shutil.rmtree(self._draft_dir(draft_id), ignore_errors=True)
            self._forget_upload(inp.get("upload_id"))       # the recording itself is not kept once the voice exists
            status, error = "succeeded", None
        except (DelegationError, CvError) as e:
            error = e.code
            self._patch_draft(draft_id, expect="saving", state="ready", error=e.code[:80])   # the choice can be made again
        except Exception as e:  # noqa: BLE001
            log.error("voice save failed: %s", type(e).__name__)
            error = type(e).__name__
            self._patch_draft(draft_id, expect="saving", state="ready", error="voice_failed")
        finally:
            if session is not None:
                session.finish(status, error=error)
            with self._lock:
                self._threads.pop(draft_id, None)

    def update(self, cv_id: str, body: dict) -> dict:
        r = self._row(cv_id)
        values: dict = {}
        if body.get("name") is not None:
            values["name"] = _clean(body["name"], NAME_MAX)
            if not values["name"]:
                raise CvError("name_required")
        if body.get("note") is not None:
            values["note"] = _clean(body["note"], NOTE_MAX)
        if body.get("shelf") is not None:
            values["shelf"] = body["shelf"]
            values["series_id"] = self._check_shelf(body["shelf"], body.get("series_id") or r["series_id"])
        if values:
            with self.engine.begin() as c:
                c.execute(sa.update(t.voices).where(t.voices.c.owner == self.owner, t.voices.c.id == cv_id)
                          .values(updated=time.time(), **values))
        return self.get(cv_id)

    def delete(self, cv_id: str, dry_run: bool = False) -> dict:
        """Remove a CV from the ledger. Characters that had it go back to the narrator's voice. The voice in
        SonicForge is left alone (other things may use it)."""
        self._row(cv_id)
        with self.speakers.ensemble_lock, self.engine.begin() as c:
            bound = c.execute(sa.select(t.cast.c.scope, t.cast.c.name).where(t.cast.c.owner == self.owner, t.cast.c.cv_id == cv_id)).all()
            from ..speakers.tables import ensemble
            if c.execute(sa.select(ensemble.c.cv_id).where(ensemble.c.owner == self.owner,
                                                          ensemble.c.cv_id == cv_id)).first():
                raise CvError("ensemble_in_use", status=409)
            if not dry_run:
                now = time.time()
                for scope, name in bound:
                    c.execute(sa.insert(t.cast_history).values(owner=self.owner, scope=scope, name=name, old_cv=cv_id, new_cv=None, at=now))
                c.execute(sa.delete(t.cast).where(t.cast.c.owner == self.owner, t.cast.c.cv_id == cv_id))
                c.execute(sa.delete(t.voices).where(t.voices.c.owner == self.owner, t.voices.c.id == cv_id))
        if not dry_run:
            shutil.rmtree(self._voice_dir(cv_id), ignore_errors=True)
        return {"id": cv_id, "characters": len(bound), "applied": not dry_run}

    def sample(self, cv_id: str) -> Path:
        self._row(cv_id)
        path = self._voice_dir(cv_id) / "sample.wav"
        if not path.exists():
            raise CvError("not_found", status=404)
        return path

    def preview(self, cv_id: str, text: str, host_auth: str | None = None) -> dict:
        """Hear a saved CV say a line the user typed. Started here, made by a worker; the audio is kept only as the
        latest preview of that CV. State: `preview_state`."""
        r = self._row(cv_id)
        text = _clean(text, TEXT_MAX)
        if not text:
            raise CvError("text_required")
        if (self._previews.get(cv_id) or {}).get("state") == "running":
            return self.preview_state(cv_id)
        session = self._session(host_auth, "声の試聴")
        self._previews[cv_id] = {"state": "running", "error": None, "at": time.time()}
        thread = threading.Thread(target=self._run_preview, args=(cv_id, r["voice_id"], text, session), daemon=True,
                                  name=f"taleforge-cv-preview-{cv_id[:8]}")
        with self._lock:
            self._threads[f"preview:{cv_id}"] = thread
        thread.start()
        return self.preview_state(cv_id)

    def _run_preview(self, cv_id, voice_id, text, session):
        code = None
        try:
            generate._write_atomic(self._voice_dir(cv_id) / "preview.wav", self._speak(session, voice_id, text))
        except DelegationError as e:
            code = e.code
        except Exception as e:  # noqa: BLE001
            log.error("voice preview failed: %s", type(e).__name__)
            code = "preview_failed"
        session.finish("failed" if code else "succeeded", error=code)
        self._previews[cv_id] = {"state": "failed" if code else "ready", "error": {"code": code} if code else None, "at": time.time()}

    def preview_state(self, cv_id: str) -> dict:
        self._row(cv_id)
        st = self._previews.get(cv_id)
        if st is None:      # nothing asked since the server started: what is on disk (if anything) is the latest
            return {"state": "ready" if (self._voice_dir(cv_id) / "preview.wav").exists() else "none", "error": None, "at": None}
        return dict(st)

    def preview_path(self, cv_id: str) -> Path:
        self._row(cv_id)
        path = self._voice_dir(cv_id) / "preview.wav"
        if not path.exists():
            raise CvError("not_found", status=404)
        return path

    def sonic_voices(self, host_auth: str | None = None) -> dict:
        """The voices SonicForge already has (`sonic.voice.list`), so one of them can be put on a shelf."""
        session = self._session(host_auth, "声の一覧", timeout=20.0)     # a read: it must not hold the request for long
        try:
            answer = session.call("agent_tools", "sonic.voice.list", {})
        except DelegationError as e:
            session.finish("failed", error=e.code)
            raise CvError(e.code, status=502 if not isinstance(e, DelegationUnavailable) else 409) from e
        session.finish("succeeded")
        with self.engine.connect() as c:
            mine = {r[0] for r in c.execute(sa.select(t.voices.c.voice_id).where(t.voices.c.owner == self.owner))}
        out = []
        for v in answer.get("voices") or []:
            if not isinstance(v, dict) or not str(v.get("voice_id") or "").startswith("voice:"):
                continue
            name = str(v.get("name") or "").strip()
            if name in (v["voice_id"], v["voice_id"][6:]) or name.startswith("voice:"):
                name = ""
            out.append({"voice_id": v["voice_id"], "name": name[:NAME_MAX], "method": str(v.get("method") or ""),
                        "description": str(v.get("description") or "")[:1000], "available": v.get("tts_available") is not False,
                        "created_at": v.get("created_at"), "on_shelf": v["voice_id"] in mine})
        return {"voices": out, "fake": self.fake}

    # ------------------------------------------------------------ the cast: series + character name -> CV

    def _scopes(self, work_id: str) -> list[str]:
        sid = self.speakers.repo.series_of(work_id)
        return ([f"series:{sid}"] if sid else []) + [f"work:{work_id}"]

    def _auto_bound(self, scopes: list[str]) -> set:
        """(scope, name, cv id) of the bindings the server chose by itself."""
        a = t.cast_auto.c
        with self.engine.connect() as c:
            return {tuple(r) for r in c.execute(sa.select(a.scope, a.name, a.cv_id).where(a.owner == self.owner, a.scope.in_(scopes)))}

    def _bindings(self, scopes: list[str]) -> dict:
        with self.engine.connect() as c:
            rows = c.execute(sa.select(t.cast).where(t.cast.c.owner == self.owner, t.cast.c.scope.in_(scopes))).mappings().all()
        return {(r["scope"], r["name"]): r["cv_id"] for r in rows}

    def _names(self, chars: dict, cid: str) -> list[str]:
        """The names a character goes by: its own, its aliases, and the people merged into it."""
        c = chars[cid]
        members = [k for k in chars.values() if k.get("merged_into") and voice.resolve_id(chars, k["id"]) == cid]
        out = [c["name"], *c["aliases"], *(m["name"] for m in members), *(a for m in members for a in m["aliases"])]
        return list(dict.fromkeys(n for n in out if n))

    @staticmethod
    def _name_key(name):
        return unicodedata.normalize("NFKC", name).strip().casefold()

    def _resolve(self, work_id: str, chars: dict, conflicts=None, local_only=None) -> dict:
        """A shared alias must never transfer another character's voice or overwrite their binding."""
        scopes = self._scopes(work_id)
        bind = self._bindings(scopes)
        if not bind and conflicts is None and local_only is None:
            return {}
        names = {cid: self._names(chars, cid) for cid, c in chars.items() if not c.get("merged_into")}
        owners, ledger, exact = {}, {}, {}
        primary_ids = {}
        for cid, variants in names.items():
            primary_ids.setdefault(chars[cid]["name"], set()).add(cid)
            for n in variants:
                owners.setdefault(self._name_key(n), set()).add(cid)
        if scopes[0].startswith("series:"):
            for e in self.speakers.repo.ledger(scopes[0][7:]):
                for n in (e["name"], *e["aliases"]):
                    ledger.setdefault(self._name_key(n), set()).add(e["name"])
                    exact.setdefault(n, set()).add(e["name"])
        out = {}
        for cid, variants in names.items():
            primary = chars[cid]["name"]
            shared = [n for n in variants if len(owners[self._name_key(n)]) > 1
                      or len(ledger.get(self._name_key(n), ())) > 1]
            if conflicts is not None and shared:
                conflicts[cid] = shared
            if len(primary_ids[primary]) != 1:
                continue
            ambiguous = len(ledger.get(self._name_key(primary), ())) > 1
            if ambiguous and local_only is not None:
                local_only.add(cid)
            for scope in (scopes[-1:] if ambiguous else scopes):
                if (scope, primary) in bind:
                    target, via = primary, "name"
                else:
                    possible = {}
                    for n in variants:
                        if n in shared:
                            continue
                        if (scope, n) in bind:
                            possible[n] = "alias"
                        if scope.startswith("series:"):
                            for key in exact.get(n, ()):
                                if len(ledger[self._name_key(key)]) == 1 and (scope, key) in bind and not (owners.get(self._name_key(key), set()) - {cid}):
                                    possible.setdefault(key, "ledger")
                    if not possible:
                        continue
                    if len(possible) != 1:
                        if conflicts is not None:
                            conflicts[cid] = list(possible)
                        break
                    target, via = next(iter(possible.items()))
                out[cid] = {"cv_id": bind[(scope, target)], "scope": scope, "name": target, "by": via}
                break
        return out

    def _cvs(self) -> dict:
        with self.engine.connect() as c:
            rows = c.execute(sa.select(t.voices).where(t.voices.c.owner == self.owner)).mappings().all()
        return {r["id"]: dict(r) for r in rows}

    def valid_ensemble(self, ids):
        cvs = self._cvs()
        return 2 <= len(ids) <= 8 and len({cvs[i]["voice_id"] for i in ids if i in cvs}) == len(ids)

    def nearby_cvs(self, work_id, utts, chars, labels, order, q, overrides):
        resolved = self._resolve(work_id, chars)
        chapter = utts[order[q.utt_ids[0]]]["chapter"]
        near, uncast = {}, {}
        by_voice = {v["voice_id"]: i for i, v in self._cvs().items()} if overrides else {}
        for lb in labels:
            distance = abs(lb["idx"] - q.idx)
            if not 1 <= distance <= 6 or lb["utt_id"] not in order or utts[order[lb["utt_id"]]]["chapter"] != chapter:
                continue
            subject = voice.subject(lb, chars, order)
            hit = resolved.get(subject) or {}
            if subject in chars and not hit.get("cv_id") and lb["utt_id"] not in overrides and not lb.get("cv_ids"):
                uncast[subject] = min(distance, uncast.get(subject, distance))
            single = by_voice.get(overrides[lb["utt_id"]]) if lb["utt_id"] in overrides else hit.get("cv_id")
            for cid in lb.get("cv_ids") or [single]:
                if cid:
                    near[cid] = min(distance, near.get(cid, distance))
        return sorted(near, key=near.get), sorted(uncast, key=uncast.get)

    def voice_map(self, work_id: str, _override: dict | None = None) -> dict:
        """utterance id -> SonicForge voice id, for the lines a cast character reads (everything else is the narrator).
        Empty, and cheap, when the book has no cast."""
        if _override is None and not self._bindings(self._scopes(work_id)) and not self.speakers.repo.ensembles(work_id):
            return {}
        _utts, _doc, chars, labels, order = self.speakers._state(work_id)
        resolved = self._resolve(work_id, chars)
        if _override is not None:
            resolved = {**resolved, **_override}
        cvs = self._cvs()
        out = {}
        for lb in labels:
            if lb.get("cv_ids"):
                out[lb["utt_id"]] = tuple(sorted(cvs[i]["voice_id"] for i in lb["cv_ids"]))
                continue
            hit = resolved.get(voice.subject(lb, chars, order))
            cv = cvs.get(hit["cv_id"]) if hit and hit.get("cv_id") else None
            if cv:
                out[lb["utt_id"]] = cv["voice_id"]
        return out

    def cast_voices(self, work_id: str, advice: bool = True) -> dict:
        """`advice=False` leaves out `direction` (how each person talks, read from every line): the shelf asks for
        every book every few seconds and only counts."""
        utts, _doc, chars, labels, order = self.speakers._state(work_id)
        conflicts, local_only = {}, set()
        resolved = self._resolve(work_id, chars, conflicts, local_only)
        cvs, lines = self._cvs(), {}
        simultaneous = 0
        for lb in labels:
            if lb.get("cv_ids"):
                simultaneous += 1
                continue
            s = voice.subject(lb, chars, order)
            lines[s] = lines.get(s, 0) + 1
        def examples():
            for lb in labels:
                if lb["utt_id"] in order:
                    u = utts[order[lb["utt_id"]]]
                    person = voice.subject(lb, chars, order)
                    yield (person if person in chars else None, lb["qid"], u["text"],
                           lb["human"] or not lb["attention"], u["chapter"])
        advice = directions(examples())[0] if advice else {}
        sid = self.speakers.repo.series_of(work_id)
        series = self.speakers.repo.get_series(sid) if sid else None
        rows, auto = [], self._auto_bound(self._scopes(work_id))
        for cid, c in chars.items():
            if c.get("merged_into"):
                continue
            hit = resolved.get(cid)
            cv = cvs.get(hit["cv_id"]) if hit else None
            rows.append({"id": cid, "name": c["name"], "lines": lines.get(cid, 0), "shared_names": conflicts.get(cid, []),
                         "direction": advice.get(cid), "book_only": cid in local_only or bool(hit and hit["scope"].startswith("work:")),
                         "cv": {"id": cv["id"], "name": cv["name"], "rev": cv["rev"], "shelf": cv["shelf"],
                                "series_id": cv["series_id"]} if cv else None,
                         "via": (hit["scope"].split(":")[0] if cv else None), "matched_by": hit["by"] if cv else None,
                         "auto": bool(cv and (hit["scope"], hit["name"], hit["cv_id"]) in auto)})
        rows.sort(key=lambda r: -r["lines"])
        return {"work_id": work_id, "scope": {"kind": "series" if sid else "work", "series_id": sid,
                                              "title": series["title"] if series else None},
                "characters": rows, "unassigned": sum(1 for r in rows if r["lines"] and not r["cv"]),
                "narrator_lines": len(utts) - simultaneous - sum(n for s, n in lines.items() if s in chars and resolved.get(s))}

    def lines_in(self, work_id: str, chapters) -> dict:
        """Character id -> the lines that person speaks in these chapters (indexes), counted as `cast_voices` does."""
        utts, _doc, chars, labels, order = self.speakers._state(work_id)
        chapters, out = set(chapters), {}
        for lb in labels:
            if lb.get("cv_ids") or lb["utt_id"] not in order or utts[order[lb["utt_id"]]]["chapter"] not in chapters:
                continue
            s = voice.subject(lb, chars, order)
            out[s] = out.get(s, 0) + 1
        return out

    def assign(self, work_id: str, cid: str, cv_id: str | None, *, dry_run: bool = False, expected: str | None = "__any__",
               auto: bool = False) -> dict:
        """Give a character a CV (or take it away). Written to the series when the book is in one, so the next volume
        gets it without asking. `dry_run` only counts the lines that would be read again in another voice.
        `auto`: the server chose it (auto cast); anything else is a person's choice and is remembered as one."""
        utts, _doc, chars, labels, order = self.speakers._state(work_id)
        if cid not in chars or chars[cid].get("merged_into"):
            raise CvError("unknown_character", status=404)
        if any(k != cid and not c.get("merged_into") and c["name"] == chars[cid]["name"] for k, c in chars.items()):
            raise CvError("cast_conflict", status=409)
        if cv_id is not None:
            self._row(cv_id)
        local_only = set()
        resolved = self._resolve(work_id, chars, local_only=local_only)
        cur = resolved.get(cid)
        if expected != "__any__" and (cur["cv_id"] if cur else None) != expected:
            raise CvError("cast_conflict", status=409)     # somebody changed it since the screen read it
        before = self.effective_cast(work_id, self.voice_map(work_id, {}))
        after = self.effective_cast(work_id, self.voice_map(work_id, {cid: {"cv_id": cv_id}}))
        by = {u["id"]: u for u in utts}
        changed = [i for i in set(before) | set(after) if before.get(i) != after.get(i)]
        rate = self.rate_fn(work_id)
        impact = {"lines": len(changed), "chars": sum(len(by[i]["speak"]) for i in changed if i in by),
                  "seconds": round(len(changed) * rate) if rate else None, "applied": not dry_run}
        if dry_run:
            return impact
        scopes = self._scopes(work_id)
        now = time.time()
        with self.engine.begin() as c:
            if cur:   # the row that answered (it may be under an alias, or in the book's own cast) is the one changed
                c.execute(sa.delete(t.cast).where(t.cast.c.owner == self.owner, t.cast.c.scope == cur["scope"],
                                                  t.cast.c.name == cur["name"]))
            scope, name = (cur["scope"], cur["name"]) if cur else (scopes[-1 if cid in local_only else 0], chars[cid]["name"])
            if cv_id is not None:
                c.execute(sa.insert(t.cast).values(owner=self.owner, scope=scope, name=name, cv_id=cv_id, updated=now))
            a = t.cast_auto.c
            c.execute(sa.delete(t.cast_auto).where(a.owner == self.owner, a.scope == scope, a.name == name))
            if auto and cv_id is not None:
                c.execute(sa.insert(t.cast_auto).values(owner=self.owner, scope=scope, name=name, cv_id=cv_id, at=now))
            c.execute(sa.insert(t.cast_history).values(owner=self.owner, scope=scope, name=name,
                                                       old_cv=cur["cv_id"] if cur else None, new_cv=cv_id, at=now))
        return impact

    def history(self, work_id: str) -> list[dict]:
        self.speakers._work(work_id)
        with self.engine.connect() as c:
            rows = c.execute(sa.select(t.cast_history).where(t.cast_history.c.owner == self.owner,
                                                             t.cast_history.c.scope.in_(self._scopes(work_id)))
                             .order_by(t.cast_history.c.id.desc()).limit(200)).mappings().all()
        return [{"scope": r["scope"].split(":")[0], "name": r["name"], "old_cv": r["old_cv"], "new_cv": r["new_cv"], "at": r["at"]} for r in rows]

    def forget_work(self, work_id: str):
        with self.engine.begin() as c:
            for table in (t.cast, t.cast_history, t.cast_auto):
                c.execute(sa.delete(table).where(table.c.owner == self.owner, table.c.scope == f"work:{work_id}"))

