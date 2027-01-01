"""Voices the server makes by itself: a narrator for a book that has none, and "auto cast" for its main people.

One server job per book. The LLM part (what kind of voice fits each person) runs for everybody first and the voice
making after that, so the GPU changes hands once. Every finished voice is on the shelf and cast at once: a stopped,
failed or interrupted run keeps what it made, and starting again goes on with the people who still have no voice.
A person who already has a voice is never touched. No book text or caption is logged.
"""
import hashlib
import logging
import threading
import time
import uuid

import sqlalchemy as sa

from .. import generate, jobs
from ..delegation import DelegationError, DelegationUnavailable
from ..speakers.ai import AIError, AIUnavailable, HostAI
from ..speakers.roster import EXTRAS
from . import profile, tables as t
from .direction import COLORS
from .service import DEFAULT_SAMPLE, CvError, _design_seeds

log = logging.getLogger("taleforge.cv.auto")
KIND = "autocast"
MAX_PEOPLE = 40          # of one press; "the rest" takes the next ones
COVER = 0.9              # one press goes on until this share of the spoken lines has a voice
MIN_LINES = 3            # fewer lines than this stay with the narrator: a passer-by does not need an own voice
CANDIDATES = 2           # SonicForge keeps the better one by its own checks
NARRATOR_NAME = "ナレーター"
NARRATOR_CAPTION = "35歳の女性。落ち着いた自然な声。穏やかな速さで話す。抑揚を抑えた端正な話し方。"
EXTRA_GENDER = dict(zip(EXTRAS, ("male", "female", None)))      # many people in one: no single character to read
NEUTRAL = "落ち着いた自然な声。穏やかな速さで話す。親しみやすい話し方。"


def caption_of(p: dict) -> str:
    """The voice caption of a profile: who speaks (verified first, then the casting proposal) and how."""
    casting = p.get("casting") or {}
    age, gender = p.get("age") or casting.get("age"), p.get("gender") or casting.get("gender")
    who = {"male": "男性", "female": "女性"}.get(gender, "")
    head = (f"{age}歳の{who}。" if who else f"{age}歳の声。") if age else f"{who}の声。" if who else ""
    return head + (p.get("caption") or NEUTRAL)


def make_voice(cv, session, *, name: str, caption: str, seeds: list, shelf: str = "library", series_id: str | None = None) -> dict:
    """Design, check, register and shelve one voice in one SonicForge call. Returns {id, voice_id, name}."""
    cv_id = uuid.uuid4().hex
    answer = session.call("workflow_executors", "sonic.voice.cast", {
        "stage": "cast", "candidates": len(seeds), "seeds": seeds, "voice_name": name,
        "character": {"id": f"tf-{cv_id[:16]}", "name": name, "caption": caption, "ref_text": DEFAULT_SAMPLE}})
    voice_id, asset = str(answer.get("voice_id") or ""), str(answer.get("chosen_asset_id") or "")
    if not voice_id.startswith("voice:") or not asset.startswith("asset:"):
        raise DelegationError("no voice", code="invalid_sonic_response")
    sample = generate._pcm16(session.fetch({"asset_id": asset}, {"speak": DEFAULT_SAMPLE, "vary": True}))
    generate._write_atomic(cv._voice_dir(cv_id) / "sample.wav", sample)
    seed = next((c.get("seed") for c in answer.get("candidates") or []
                 if isinstance(c, dict) and c.get("asset_id") == asset and isinstance(c.get("seed"), int)), None)
    now = time.time()
    with cv.engine.begin() as c:
        c.execute(sa.insert(t.voices).values(
            id=cv_id, owner=cv.owner, name=name, shelf=shelf, series_id=series_id, method="description", description=caption,
            sample_text=DEFAULT_SAMPLE, voice_id=voice_id, rev=1, seed=seed, rights_basis="designed", rights_confirmed=1,
            note="", fake=1 if cv.fake else 0, created=now, updated=now))
    return {"id": cv_id, "voice_id": voice_id, "name": name}


def make_narrator(cv, session) -> str:
    """The narrator for somebody who has chosen none. One is enough: a second book reuses it."""
    seeds = _design_seeds({"narrator": "default"}, CANDIDATES, 0)
    return make_voice(cv, session, name=NARRATOR_NAME, caption=NARRATOR_CAPTION, seeds=seeds)["voice_id"]


class AutoCast:
    """`narrator(work_id)` -> the voice in use or ""; `set_narrator(voice_id)` keeps the one made here;
    `llm(authorization)` -> the model alias the user chose, or the best measured one; `busy(work_id)` -> narration or an export is using the cast now."""

    def __init__(self, cv, store, *, narrator, set_narrator, llm, busy):
        self.cv, self.store, self.owner = cv, store, cv.owner
        self.narrator, self.set_narrator, self.llm, self.busy = narrator, set_narrator, llm, busy
        self._lock = threading.Lock()
        self._runs: dict[str, dict] = {}

    # ------------------------------------------------------------ reading

    def running(self, work_id: str) -> bool:
        run = self._runs.get(work_id)
        return bool(run and run["thread"].is_alive())

    def targets(self, work_id: str) -> list[dict]:
        return self._targets(self.cv.cast_voices(work_id)["characters"])

    @staticmethod
    def _targets(everyone: list) -> list[dict]:
        return sorted((p for p in everyone if not p["cv"] and p["lines"] >= MIN_LINES), key=lambda p: -p["lines"])

    def _batch(self, everyone: list) -> list[dict]:
        """Who one press makes a voice for: the biggest parts first, until COVER of the lines are spoken by a voice."""
        people = self._targets(everyone)
        need = COVER * sum(p["lines"] for p in everyone) - sum(p["lines"] for p in everyone if p["cv"])
        out = []
        for p in people:
            if need <= 0:
                break
            out.append(p)
            need -= p["lines"]
        return (out or people)[:MAX_PEOPLE]

    def _job(self, work_id: str) -> dict | None:
        rows = jobs.for_work(self.store, self.owner, work_id, KIND)
        return max(rows, key=lambda j: j["created"]) if rows else None

    def _brief(self, work_id: str) -> dict:
        run, job = self._runs.get(work_id) or {}, self._job(work_id)
        out = {"state": "none", "phase": "", "done": 0, "total": 0, "now": "", "made": run.get("made", []),
               "skipped": run.get("skipped", []), "error": None}
        if self.running(work_id):
            return {**out, "state": "stopping" if run["stop"].is_set() else "running",
                    **{k: run[k] for k in ("phase", "done", "total", "now")}}
        if job is None:
            return out
        out.update(done=job["done"], total=job["total"])
        if job["state"] in ("queued", "running", "waiting", "interrupted"):   # its worker is gone, or it was stopped
            return {**out, "state": "interrupted"}
        if job["state"] == "failed":
            return {**out, "state": "failed", "error": {"code": (job["error"] or "voice_failed")[:80]}}
        return {**out, "state": "done"}

    def status(self, work_id: str) -> dict:
        self.cv.speakers._work(work_id)
        everyone = self.cv.cast_voices(work_id)["characters"]
        return {**self._brief(work_id), "targets": len(self._targets(everyone)), "next": len(self._batch(everyone))}

    def activity(self, work_id: str) -> dict | None:
        b = self._brief(work_id)
        state = {"running": "running", "stopping": "running", "interrupted": "paused", "failed": "failed"}.get(b["state"])
        if state is None:
            return None
        return {"state": state, "phase": b["phase"], "progress": b["done"] / b["total"] if b["total"] else None, "error": b["error"]}

    # ------------------------------------------------------------ running

    def start(self, work_id: str, max_people: int | None = None, host_auth: str | None = None) -> dict:
        cv = self.cv
        cv.speakers._work(work_id)
        with self._lock:
            if self.running(work_id) or self.busy(work_id) or cv.speakers.status(work_id)["state"] in ("queued", "running"):
                raise CvError("busy", status=409)
            people = self.targets(work_id)[:max_people] if max_people else self._batch(cv.cast_voices(work_id)["characters"])
            if not people:
                raise CvError("nothing_to_cast", status=409)
            session = cv._session(host_auth, "おまかせ配役")
            job = jobs.create(self.store, self.owner, work_id, KIND, f"{KIND}:{work_id}:{uuid.uuid4().hex}", "", total=len(people))
            jobs.transition(self.store, self.owner, job["id"], "running")
            run = {"stop": threading.Event(), "phase": "profiling", "done": 0, "total": len(people), "now": "", "made": [], "skipped": []}
            run["thread"] = threading.Thread(target=self._run, args=(work_id, job["id"], people, session, run), daemon=True,
                                             name=f"taleforge-autocast-{work_id[:8]}")
            self._runs[work_id] = run
            run["thread"].start()
        return self.status(work_id)

    def stop(self, work_id: str) -> dict:
        if self.running(work_id):
            self._runs[work_id]["stop"].set()
        return self.status(work_id)

    def wait(self, work_id: str, timeout: float = 30.0):
        run = self._runs.get(work_id)
        if run:
            run["thread"].join(timeout)

    def _profiles(self, work_id: str, people: list, session, run, stopped) -> dict:
        """A caption per person. Without an answer from the LLM the rhythm of the lines decides: casting goes on."""
        cv, out, usable = self.cv, {}, True
        ai = cv.speakers.ai if cv.fake else HostAI(
            cv.settings.host_url, session.host_job.authorization, transport=cv._host_transport, model=self.llm(session.host_job.authorization()) or profile.MODEL)
        try:
            for p in people:
                if stopped():
                    break
                run["now"] = p["name"]
                found = {"gender": EXTRA_GENDER[p["name"]]} if p["name"] in EXTRA_GENDER else None
                if usable and found is None:
                    try:
                        name, samples = profile.material(cv.speakers, work_id, p["id"])
                        found = profile.propose(ai, name, samples) if samples else None
                    except AIUnavailable:
                        usable = False        # asking again for each person would only add waiting
                    except (AIError, ValueError, KeyError):
                        pass
                out[p["id"]] = caption_of(found or {"caption": (p.get("direction") or {}).get("caption")})
        finally:
            if not cv.fake:
                ai.close()
        return out

    def _run(self, work_id: str, job_id: str, people: list, session, run):
        cv, status, error = self.cv, "failed", "voice_failed"

        def stopped():
            return run["stop"].is_set() or session.cancel_requested()
        try:
            captions = self._profiles(work_id, people, session, run, stopped)
            if not self.narrator(work_id) and not stopped():
                run.update(phase="narrator", now="")
                session.progress(0, len(people), "designing")
                self.set_narrator(make_narrator(cv, session))
            run["phase"] = "voicing"
            sid = cv.speakers.repo.series_of(work_id)
            used: dict[str, int] = {}
            for i, p in enumerate(people):
                if stopped():
                    break
                run["now"] = p["name"]
                base = captions[p["id"]]
                nth = used[base] = used.get(base, -1) + 1      # people with the same caption get another colour of voice
                caption = base + COLORS[nth % len(COLORS)]
                seeds = _design_seeds({"for_person": {"work_id": work_id, "id": p["id"]}}, CANDIDATES, 0)
                reason = None
                try:
                    if p["shared_names"] or sum(q["name"] == p["name"] for q in people) > 1:
                        raise CvError("cast_conflict", status=409)
                    shelf = {"shelf": "series", "series_id": sid} if sid and not p["book_only"] else {}
                    made = make_voice(cv, session, name=p["name"][:60], caption=caption, seeds=seeds, **shelf)
                    cv.assign(work_id, p["id"], made["id"], expected=None)     # refused when somebody chose one meanwhile
                    run["made"].append({"character_id": p["id"], "name": p["name"], "cv_id": made["id"], "cv_name": made["name"]})
                except DelegationUnavailable:
                    raise
                except CvError as e:
                    reason = "shared_name" if e.code == "cast_conflict" else "voice_failed"
                except (DelegationError, ValueError, OSError):
                    reason = "voice_failed"
                if reason:
                    run["skipped"].append({"character_id": p["id"], "name": p["name"], "reason": reason})
                run["done"] = i + 1
                session.progress(i + 1, len(people), "designing")
            if run["done"] < len(people):
                seen = {x["character_id"] for x in run["made"] + run["skipped"]}
                run["skipped"] += [{"character_id": p["id"], "name": p["name"], "reason": "stopped"} for p in people if p["id"] not in seen]
                status, error = "canceled", None
            elif run["made"]:
                status, error = "succeeded", None
        except (DelegationError, CvError) as e:
            error = e.code
        except Exception as e:  # noqa: BLE001
            log.error("auto cast failed: %s", type(e).__name__)
        finally:
            to = {"succeeded": "succeeded", "canceled": "interrupted"}.get(status, "failed")
            try:
                jobs.transition(self.store, self.owner, job_id, to, error=error, done=run["done"])
            except jobs.JobError:
                pass
            session.finish(status, error=error)
