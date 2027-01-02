"""Voices the server makes by itself: a narrator for a book that has none, and "auto cast" for its main people.

The production flow (backend/flow.py) carries it out as its `voices` step. The LLM part (what kind of voice fits each
person) runs for everybody first and the voice making after that, so the GPU changes hands once. Every finished voice
is on the shelf and cast at once: a stopped, failed or interrupted run keeps what it made, and going on makes voices
for the people who still have none. A voice a person chose is never replaced unless that person is named; a voice the
server chose may be made again ("redo"), and the old one stays on the shelf and in use until the new one is cast.
No book text or caption is logged.
"""
import collections
import logging
import threading
import time
import uuid

import sqlalchemy as sa

from .. import generate, jobs
from ..store import jobs as store_jobs
from ..delegation import DelegationError, DelegationUnavailable
from ..speakers.ai import AIError, AIUnavailable, HostAI
from ..speakers.roster import EXTRAS
from . import profile, tables as t
from .direction import COLORS
from .service import DEFAULT_SAMPLE, CvError, _design_seeds

log = logging.getLogger("taleforge.cv.auto")
KIND = "autocast"
MAX_PEOPLE = 40          # of one bundle (one Host Job, one pass of the LLM): the flow makes bundle after bundle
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
    `llm(authorization)` -> the model alias the user chose, or the best measured one."""

    def __init__(self, cv, store, *, narrator, set_narrator, llm):
        self.cv, self.store, self.owner = cv, store, cv.owner
        self.narrator, self.set_narrator, self.llm = narrator, set_narrator, llm
        self._runs: dict[str, dict] = {}

    # ------------------------------------------------------------ reading

    def running(self, work_id: str) -> bool:
        run = self._runs.get(work_id)
        return bool(run and run["active"])

    def targets(self, work_id: str) -> list[dict]:
        return self._targets(self.cv.cast_voices(work_id)["characters"])

    @staticmethod
    def _targets(everyone: list) -> list[dict]:
        return sorted((p for p in everyone if not p["cv"] and p["lines"] >= MIN_LINES), key=lambda p: -p["lines"])

    def _batch(self, everyone: list, within: dict | None = None, limit: int | None = MAX_PEOPLE) -> list[dict]:
        """Who gets a voice without being named: the biggest parts first, until COVER of the lines are spoken by a
        voice. Nobody once that share is reached (the small parts stay with the narrator unless they are named).
        `within` (character id -> lines): only the people who speak there, and COVER of those lines."""
        count = (lambda p: p["lines"]) if within is None else (lambda p: within.get(p["id"], 0))
        need = COVER * sum(count(p) for p in everyone) - sum(count(p) for p in everyone if p["cv"])
        out = []
        for p in sorted(self._targets(everyone), key=lambda p: -count(p)):
            if p.get("shared_names") or not count(p):   # which of them is meant cannot be told: left to a person
                continue
            if need <= 0:
                break
            out.append(p)
            need -= count(p)
        return out[:limit]

    def choose(self, work_id: str, *, people: list | None = None, redo: bool = False, max_people: int | None = None,
               within: dict | None = None, limit: int | None = MAX_PEOPLE) -> list[dict]:
        """Who a run makes a voice for. Named `people`: those of them without a voice, or with `redo` all of them (a
        person who is named gets a new voice even over one somebody chose). Unnamed: the usual choice, and with `redo`
        also everybody whose voice the server chose. `max_people`: the biggest parts without a voice, that many.
        `within`: see `_batch` (a run over some chapters makes the voices heard there, not the whole book's).
        `limit`: at most that many (None: all of them; the flow makes them in bundles of MAX_PEOPLE)."""
        everyone = self.cv.cast_voices(work_id)["characters"]
        if people is not None:
            named = set(people)
            return [p for p in everyone if p["id"] in named and (redo or not p["cv"])][:limit]
        if max_people:
            base = [p for p in self._targets(everyone) if within is None or within.get(p["id"])][:max_people]
        else:
            base = self._batch(everyone, within, None)
        again = [p for p in everyone if p["auto"] and (within is None or within.get(p["id"]))] if redo else []
        return (again + base)[:limit]

    def rate(self) -> float | None:
        """Measured seconds per person, from this installation's finished auto casts. None until one exists."""
        with self.store.engine.connect() as c:
            rows = c.execute(sa.select(store_jobs.c.created, store_jobs.c.updated, store_jobs.c.done).where(
                store_jobs.c.owner == self.owner, store_jobs.c.kind == KIND, store_jobs.c.state == "succeeded", store_jobs.c.done > 0)).all()
        spent, count = sum(u - c0 for c0, u, _ in rows), sum(d for _, _, d in rows)
        return spent / count if count and spent > 0 else None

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

    def execute(self, work_id: str, people: list, session, stop: threading.Event, on_made=None) -> tuple[str, str | None]:
        """Make and cast a voice for each of `people` (rows of `choose`) in this thread, with the Host Job of `session`.
        Returns ("succeeded" | "canceled" | "failed", error code). The session is closed here.
        `on_made(character_id)` is called as soon as a person has the new voice."""
        job = jobs.create(self.store, self.owner, work_id, KIND, f"{KIND}:{work_id}:{uuid.uuid4().hex}", "", total=len(people))
        jobs.transition(self.store, self.owner, job["id"], "running")
        run = {"stop": stop, "phase": "profiling", "done": 0, "total": len(people), "now": "", "made": [], "skipped": [], "active": True}
        self._runs[work_id] = run
        try:
            return self._run(work_id, job["id"], people, session, run, on_made)
        finally:
            run["active"] = False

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

    def _run(self, work_id: str, job_id: str, people: list, session, run, on_made=None):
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
            past = collections.Counter(h["name"] for h in cv.history(work_id))
            used: dict[str, int] = {}
            for i, p in enumerate(people):
                if stopped():
                    break
                run["now"] = p["name"]
                base = captions[p["id"]]
                nth = used[base] = used.get(base, -1) + 1      # people with the same caption get another colour of voice
                caption = base + COLORS[nth % len(COLORS)]
                old = p["cv"]["id"] if p.get("cv") else None
                # A voice made again must not come out the same: other seeds each time this person is cast anew.
                seeds = _design_seeds({"for_person": {"work_id": work_id, "id": p["id"]}}, CANDIDATES, past[p["name"]] if old else 0)
                reason = None
                try:
                    if p["shared_names"] or sum(q["name"] == p["name"] for q in people) > 1:
                        raise CvError("cast_conflict", status=409)
                    shelf = {"shelf": "series", "series_id": sid} if sid and not p["book_only"] else {}
                    made = make_voice(cv, session, name=p["name"][:60], caption=caption, seeds=seeds, **shelf)
                    # Refused when somebody chose another one meanwhile. Until here the person keeps the voice they had:
                    # a voice that could not be made changes nothing, and the old one stays on the shelf either way.
                    cv.assign(work_id, p["id"], made["id"], expected=old, auto=True)
                    run["made"].append({"character_id": p["id"], "name": p["name"], "cv_id": made["id"], "cv_name": made["name"]})
                    if on_made:
                        on_made(p["id"])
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
        return status, error
