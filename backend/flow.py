"""The production flow: from "who speaks" to the M4B as one run of the server (docs/08-production-flow.md).

One request names a range (from which step to which, which chapters or people, go on or do again); the server carries
the steps out one after another and the page only reads the state. The steps are the existing parts, called here and
nowhere else: SpeakerService (`speakers`), AutoCast (`voices`), Workspace.narrate (`narration`), the M4B (`export`).

Rules this file keeps:
- One line for all books. One book is worked on at a time; the others wait and hold nothing of the Host.
- The Host's token on the request opens one Host Job that all waiting books share (`hold`); each step opens its own
  Job from that one when it begins. Nothing of it is stored: after a restart a run is `paused` until the user goes on.
- "Do again" applies to the first step of the range only. What that redo has already done is written down with the
  run, so going on after a stop, a failure or a restart never does it twice.
- Nothing is removed before its replacement exists (labels, voices, chapter audio, the M4B).
No book text, name or token is logged.
"""
import json
import logging
import threading
import time
import uuid

import sqlalchemy as sa
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from . import jobs
from .cv.auto import MAX_PEOPLE, MIN_LINES
from .speakers import hintbook, pipeline
from .store import Store, flow_runs
from .workspace import WorkspaceError, first_target

log = logging.getLogger("taleforge.flow")
STEPS = ("speakers", "voices", "narration", "export")
PARTS = pipeline.PARTS[:4]                 # the parts of `speakers` a redo can begin at
UNITS = {"speakers": "chapters", "voices": "people", "narration": "utterances", "export": "chapters"}
ACTIVE = ("queued", "running", "stopping")
OPTIONS = {"tracking": (bool, None, None), "parallel": (int, 1, 8), "attention_threshold": (float, 0, 1),
           "batch_size": (int, 1, 50), "pause_ms": (int, 0, 3000), "max_people": (int, 1, 40)}
JOB_TITLES = {"speakers": "人物と声の判定", "voices": "おまかせ配役", "narration": ""}


class FlowError(Exception):
    def __init__(self, code: str, message: str = "", status: int = 422):
        super().__init__(message or code)
        self.code, self.message, self.status = code, message, status


def clean_range(body: dict | None, chapters: int) -> dict:
    """A FlowRange as it is kept: every key present, nothing unknown. Refuses what cannot be carried out."""
    body = body or {}
    frm, to, mode = body.get("from") or STEPS[0], body.get("to") or STEPS[-1], body.get("mode") or "continue"
    if frm not in STEPS or to not in STEPS or STEPS.index(frm) > STEPS.index(to) or mode not in ("continue", "redo"):
        raise FlowError("invalid_request")
    part = body.get("part")
    if part is not None and (part not in PARTS or frm != "speakers" or mode != "redo"):
        raise FlowError("invalid_request")
    picked = body.get("chapters") if body.get("chapters") is not None else "all"
    if picked not in ("all", "preview"):
        if not isinstance(picked, list) or not picked or any(
                not isinstance(i, int) or isinstance(i, bool) or not 0 <= i < chapters for i in picked):
            raise FlowError("invalid_request")
        picked = sorted(set(picked))
    people = body.get("people")
    if people is not None:
        if frm != "voices" or not isinstance(people, list) or not people or len(people) > 200 \
                or any(not isinstance(i, str) or not 0 < len(i) <= 64 for i in people):
            raise FlowError("invalid_request")
        people = list(dict.fromkeys(people))
    options = {}
    for key, value in (body.get("options") or {}).items() if isinstance(body.get("options"), dict) else ():
        kind, low, high = OPTIONS.get(key, (None, None, None))
        if kind is None or value is None:
            continue
        if isinstance(value, bool) != (kind is bool) or not isinstance(value, (int, float)) \
                or (kind is int and not isinstance(value, int)) or (low is not None and not low <= value <= high):
            raise FlowError("invalid_request")
        options[key] = value
    return {"from": frm, "to": to, "mode": mode, "part": part, "chapters": picked, "people": people,
            **({"options": options} if options else {})}


class Flow:
    """`hold(authorization)` -> `(authorization(), release())` of the Host Job all waiting books share, `open_job(work_id,
    authorization, title)` -> a Host Job of its own for one step, `speaker_ai(work_id, job)` -> what the analysis calls.
    All three are None without a Host route (fake mode, tests): the parts then use what they were built with."""

    def __init__(self, store: Store, owner: str, ws, speakers, cv, auto, *, hold=None, open_job=None, speaker_ai=None):
        self.store, self.owner, self.ws, self.speakers, self.cv, self.auto = store, owner, ws, speakers, cv, auto
        self.hold, self.open_job, self.speaker_ai = hold, open_job, speaker_ai
        self._lock = threading.Lock()
        self._cond = threading.Condition()
        self._line: list[str] = []           # work ids; the first one has its turn. Memory only, like the Host's key
        self._live: dict[str, dict] = {}     # work id -> {thread, stop, held, running}
        with store.engine.begin() as c:      # the server stopped under them: they wait for the user's one press
            c.execute(sa.update(flow_runs).where(flow_runs.c.state.in_(ACTIVE)).values(state="paused", updated=time.time()))

    # ------------------------------------------------------------ the row

    def _row(self, work_id: str) -> dict | None:
        with self.store.engine.connect() as c:
            r = c.execute(sa.select(flow_runs).where(flow_runs.c.owner == self.owner, flow_runs.c.work_id == work_id)).mappings().first()
        if r is None:
            return None
        return {**r, "range": json.loads(r["range"]), "detail": json.loads(r["detail"])}

    def _save(self, work_id: str, run_id: str | None = None, **values):
        """`run_id`: written by the thread that carries this run out, and only while the run is its own to move (a
        run the user has replaced, or one a restart has already put down as stopped, is left alone)."""
        if "detail" in values:
            values["detail"] = json.dumps(values["detail"])
        where = [flow_runs.c.owner == self.owner, flow_runs.c.work_id == work_id]
        if run_id:
            where += [flow_runs.c.id == run_id, flow_runs.c.state.in_(ACTIVE)]
        with self.store.engine.begin() as c:
            c.execute(sa.update(flow_runs).where(*where).values(updated=time.time(), **values))

    def _new_row(self, work_id: str, rng: dict):
        now = time.time()
        with self.store.engine.begin() as c:
            c.execute(sa.delete(flow_runs).where(flow_runs.c.owner == self.owner, flow_runs.c.work_id == work_id))
            c.execute(sa.insert(flow_runs).values(owner=self.owner, work_id=work_id, id=uuid.uuid4().hex, state="queued",
                                                  range=json.dumps(rng), step=None, error=None, detail="{}",
                                                  created=now, updated=now, started=None))

    def _forget(self, work_id: str, run_id: str | None = None):
        where = [flow_runs.c.owner == self.owner, flow_runs.c.work_id == work_id]
        if run_id:                            # by the run's own thread: see `_save`
            where += [flow_runs.c.id == run_id, flow_runs.c.state.in_(ACTIVE)]
        with self.store.engine.begin() as c:
            c.execute(sa.delete(flow_runs).where(*where))

    def _book(self, work_id: str) -> dict:
        return self.ws._plan(work_id)       # 404 for an unknown work

    # ------------------------------------------------------------ the line

    def _alive(self, work_id: str) -> dict | None:
        live = self._live.get(work_id)
        return live if live and live["thread"].is_alive() else None

    def active(self, work_id: str) -> bool:
        """Its turn has come and it is being worked on (a book that only waits in the line is not held)."""
        live = self._alive(work_id)
        return bool(live and live["running"])

    def position(self, work_id: str) -> int | None:
        with self._cond:
            return self._line.index(work_id) if work_id in self._line else None

    def line(self) -> dict:
        with self._cond:
            ids = list(self._line)
        out = []
        for i, work_id in enumerate(ids):
            row, work = self._row(work_id), self.store.get_work(self.owner, work_id)
            if row is None or work is None:
                continue
            out.append({"work_id": work_id, "title": work["title"], "position": i, "from": row["range"]["from"],
                        "to": row["range"]["to"], "state": row["state"]})
        return {"line": out}

    def _join(self, work_id: str, auth: str | None):
        """Put the book (its row is written) at the end of the line. Called under `_lock`."""
        # the Host Job is opened with the user's request, so a refusal is told at once and nothing has begun
        held = self.hold(auth) if self.hold and auth else None
        live = {"stop": threading.Event(), "held": held, "running": False}
        live["thread"] = threading.Thread(target=self._turn, args=(work_id, live), daemon=True, name=f"taleforge-flow-{work_id[:8]}")
        self._live[work_id] = live
        with self._cond:
            live["running"] = not self._line      # nobody ahead: it is being worked on from this moment (a second start is refused)
            self._line.append(work_id)
        live["thread"].start()

    def start(self, work_id: str, body: dict | None, auth: str | None = None) -> dict:
        """Ask for a range. Answers at once; the work begins when the books ahead are done. A book that still waits
        takes the new range and keeps its place; one that is being worked on refuses (stop it first)."""
        rng = clean_range(body, len(self._book(work_id)["per"]))
        with self._lock:
            live = self._alive(work_id)
            if (live and live["running"]) or self.ws.busy(work_id):    # also a one-line fix or an M4B being built
                raise FlowError("busy", status=409)
            if live and not live["stop"].is_set():
                self._new_row(work_id, rng)
            else:
                if live:
                    live["thread"].join(5)       # it was leaving the line
                old = self._row(work_id)
                self._new_row(work_id, rng)
                try:
                    self._join(work_id, auth)
                except Exception:
                    self._forget(work_id) if old is None else self._restore(old)
                    raise
        return self.state(work_id)

    def _restore(self, row: dict):
        with self.store.engine.begin() as c:
            c.execute(sa.delete(flow_runs).where(flow_runs.c.owner == self.owner, flow_runs.c.work_id == row["work_id"]))
            c.execute(sa.insert(flow_runs).values(**{**row, "range": json.dumps(row["range"]), "detail": json.dumps(row["detail"])}))

    def resume(self, work_id: str, auth: str | None = None) -> dict:
        """Go on with the run that stopped: the same range, what is done is passed over."""
        self._book(work_id)
        with self._lock:
            if self._alive(work_id):
                return self.state(work_id)
            if self.ws.busy(work_id):
                raise FlowError("busy", status=409)
            row = self._row(work_id)
            if row is None or row["state"] not in ("paused", "failed"):
                raise FlowError("nothing_to_resume", status=409)
            self._save(work_id, state="queued", error=None)
            try:
                self._join(work_id, auth)
            except Exception:
                self._save(work_id, state=row["state"], error=row["error"])
                raise
        return self.state(work_id)

    def start_many(self, work_ids: list, body: dict | None, auth: str | None = None) -> dict:
        """Several books in one request, in the order given. With a range each book is asked for it; without one each
        goes on with the run it has (or, with none, the whole flow). A book that cannot join is named and does not hold
        up the others; one that is being worked on stays as it is."""
        if body is not None and body.get("chapters") not in (None, "all", "preview"):
            raise FlowError("invalid_request")
        refused = []
        for work_id in dict.fromkeys(work_ids):
            try:
                if self.active(work_id):
                    continue
                row = self._row(work_id) if body is None else None
                if row and row["state"] in ("paused", "failed"):
                    self.resume(work_id, auth)
                elif not (row and row["state"] in ACTIVE):
                    self.start(work_id, body, auth)
            except Exception as e:   # a Host that refuses, a book deleted meanwhile
                log.warning("a book could not join the line: %s", type(e).__name__)
                refused.append({"work_id": work_id, "code": getattr(e, "code", None) or "flow_failed"})
        return {**self.line(), "refused": refused}

    def first(self, work_id: str) -> dict:
        """Move a waiting book to the head of those that wait. The book being worked on is not overtaken."""
        with self._cond:
            if work_id not in self._line[1:]:
                raise FlowError("not_waiting", status=409)
            self._line.remove(work_id)
            self._line.insert(1, work_id)
        return self.line()

    def stop(self, work_id: str) -> dict:
        """A waiting book leaves the line at once. One being worked on stops at the next safe point."""
        self._book(work_id)
        live = self._alive(work_id)
        if live:
            live["stop"].set()
            with self._cond:
                self._cond.notify_all()
            if live["running"]:
                row = self._row(work_id)
                if row and row["state"] == "running":
                    self._save(work_id, state="stopping")
            else:
                live["thread"].join(5)
        return self.state(work_id)

    def forget(self, work_id: str) -> dict:
        """Drop a run that has stopped. Nothing it made is removed."""
        self._book(work_id)
        with self._lock:
            if self._alive(work_id):
                raise FlowError("busy", status=409)
            self._forget(work_id)
        return self.state(work_id)

    def chapters_merged(self, work_id: str, renumber):
        """A chapter was joined onto the one before it: a run that waits or has stopped names its chapters by number."""
        with self._lock:
            row = self._row(work_id)
            if row and isinstance(row["range"]["chapters"], list):
                with self.store.engine.begin() as c:
                    c.execute(sa.update(flow_runs).where(flow_runs.c.owner == self.owner, flow_runs.c.work_id == work_id)
                              .values(range=json.dumps({**row["range"], "chapters": renumber(row["range"]["chapters"])})))

    def leave(self, work_id: str):
        """Before a book is deleted: out of the line if it only waits."""
        live = self._alive(work_id)
        if live and not live["running"]:
            self.stop(work_id)

    def wait(self, work_id: str, timeout: float = 60.0):
        live = self._live.get(work_id)
        if live:
            live["thread"].join(timeout)

    # ------------------------------------------------------------ carrying a run out

    def _turn(self, work_id: str, live: dict):
        try:
            with self._cond:
                self._cond.wait_for(lambda: self._line[0] == work_id or live["stop"].is_set())
                mine = not live["stop"].is_set()
                live["running"] = mine
            if not mine:                      # taken out before its turn: as if it had not been asked
                row = self._row(work_id)
                if row and row["started"] is None:
                    self._forget(work_id, row["id"])
                elif row:
                    self._save(work_id, row["id"], state="paused")
                return
            self._run(work_id, live)
        except Exception as e:  # noqa: BLE001  (the run stays resumable; never log book text)
            log.error("flow failed: %s", type(e).__name__)
            try:
                self._save(work_id, live.get("run"), state="failed", error=getattr(e, "code", None) or "internal_error")
            except Exception:  # noqa: BLE001
                pass
        finally:
            live["running"] = False
            with self._cond:
                self._line.remove(work_id)
                self._cond.notify_all()
            if live["held"]:
                live["held"][1]()

    def _run(self, work_id: str, live: dict):
        row = self._row(work_id)
        if row is None or self.store.get_book(self.owner, work_id) is None:
            return                            # deleted while it waited
        rng, stop, rid = row["range"], live["stop"], row["id"]
        live["run"] = rid
        self._save(work_id, rid, state="running", started=row["started"] or time.time(), error=None)
        while self.ws.busy(work_id) and not stop.wait(0.05):   # a one-line fix or an M4B of its own ends first
            pass
        self.ws.keep_finished(work_id)        # before anything changes who speaks: what can be heard now stays hearable
        for step in STEPS[STEPS.index(rng["from"]):STEPS.index(rng["to"]) + 1]:
            if stop.is_set():
                break
            self._save(work_id, rid, step=step)
            status, error = getattr(self, "_" + step)(work_id, rng, live)
            if status == "failed":
                self._save(work_id, rid, state="failed", error=error or "flow_failed")
                return
            if status == "canceled":
                stop.set()                    # also a cancel from the Host's own job list
                break
        else:
            self._save(work_id, rid, state="done", step=None)
            return
        self._save(work_id, rid, state="paused")

    def _note(self, work_id: str, live: dict, **values) -> dict:
        """Write down what the redo has done so far (read again by a run that goes on). Only into the run this thread
        carries out."""
        detail = {**self._row(work_id)["detail"], **values}
        self._save(work_id, live["run"], detail=detail)
        return detail

    def _open(self, work_id: str, live: dict, step: str):
        """A Host Job for this step, from the key the line holds. None without a Host route."""
        if live["held"] is None or self.open_job is None:
            return None
        return self.open_job(work_id, live["held"][0](), JOB_TITLES[step])

    def _indexes(self, work_id: str, rng: dict) -> list:
        """The chapters of the range that have something to read."""
        per = self._book(work_id)["per"]
        real = [i for i, us in enumerate(per) if us]
        if rng["chapters"] == "all":
            return real
        if rng["chapters"] == "preview":
            return first_target(per, self.ws.gen_settings(work_id))
        return [i for i in rng["chapters"] if i in real]

    def _speakers(self, work_id: str, rng: dict, live: dict):
        first, detail = rng["from"] == "speakers", self._row(work_id)["detail"]
        options = {k: v for k, v in rng.get("options", {}).items() if k in ("tracking", "parallel", "attention_threshold")}
        run = self.speakers.prepare(
            work_id, chapters=None if rng["chapters"] == "all" else self._indexes(work_id, rng),
            redo=first and rng["mode"] == "redo", part=rng["part"], config=options or None, own=detail.get("speakers_run"),
            trial=rng["chapters"] == "preview")
        if run is None:
            return "skipped", None
        self._note(work_id, live, speakers_run=run["id"])
        try:
            job = self._open(work_id, live, "speakers") if self.speaker_ai else None
        except Exception as e:  # noqa: BLE001
            jobs.transition(self.store, self.owner, run["job_id"], "cancelled" if jobs.get(
                self.store, self.owner, run["job_id"])["state"] == "queued" else "failed", error=getattr(e, "code", None))
            return "failed", getattr(e, "code", None) or "host_unreachable"
        if job is None:
            return self.speakers.execute(work_id, run, live["stop"])
        return self.speakers.execute(work_id, run, live["stop"], lambda: self.speaker_ai(work_id, job),
                                     lambda status, error: job.finish(status, error=error))

    def _within(self, work_id: str, rng: dict, picked: list | None = None) -> dict | None:
        """For a range over some chapters: who speaks there (character id -> lines). None for the whole book."""
        if rng["chapters"] == "all":
            return None
        return self.cv.lines_in(work_id, self._indexes(work_id, rng) if picked is None else picked)

    def _voices(self, work_id: str, rng: dict, live: dict):
        first, detail = rng["from"] == "voices", self._row(work_id)["detail"]
        redo = first and rng["mode"] == "redo"
        if redo and "voices_people" in detail:          # going on: the people this redo chose, less those it has done
            left = [i for i in detail["voices_people"] if i not in detail.get("voices_done", [])]
            people = self.auto.choose(work_id, people=left, redo=True, limit=None)
        else:
            people = self.auto.choose(work_id, people=rng["people"] if first else None, redo=redo, limit=None,
                                      max_people=rng.get("options", {}).get("max_people"), within=self._within(work_id, rng))
            if redo:
                self._note(work_id, live, voices_people=[p["id"] for p in people], voices_done=[])
        if not people:
            return "skipped", None

        def made(character_id):               # written at once: a server that stops now does not make this voice again
            if redo:
                self._note(work_id, live, voices_done=[*self._row(work_id)["detail"].get("voices_done", []), character_id])
        # Everybody the range needs, a bundle at a time: each has its own Host Job and can be stopped after.
        for at in range(0, len(people), MAX_PEOPLE):
            if live["stop"].is_set():
                return "canceled", None
            live["voices"] = (at, len(people))
            try:
                if self.cv.fake:
                    session = self.cv._session(None, "")
                else:
                    job = self._open(work_id, live, "voices")
                    if job is None:
                        return "failed", "not_configured"
                    session = self.cv.session_of(job)
            except Exception as e:  # noqa: BLE001
                return "failed", getattr(e, "code", None) or "host_unreachable"
            status, error = self.auto.execute(work_id, people[at:at + MAX_PEOPLE], session, live["stop"], made)
            if status != "succeeded":
                return status, error
        return "succeeded", None

    def _narration(self, work_id: str, rng: dict, live: dict):
        detail, options = self._row(work_id)["detail"], rng.get("options", {})
        chapters, mark = self._indexes(work_id, rng), None
        if rng["from"] == "narration" and rng["mode"] == "redo":
            mark = detail.get("take") or self._note(work_id, live, take=uuid.uuid4().hex)["take"]
            chapters = [i for i in chapters if not self.ws.redone(work_id, i, mark)]
        else:
            gs = self.ws.gen_settings(work_id)
            if gs is not None:
                states = self.ws._chapter_states(work_id, self._book(work_id), gs)[0]
                chapters = [i for i in chapters if states[i] != "done"]
        if not chapters:
            return "skipped", None
        try:
            job = None if self.ws.fake else self._open(work_id, live, "narration")
        except Exception as e:  # noqa: BLE001
            return "failed", getattr(e, "code", None) or "host_unreachable"
        return self.ws.narrate(work_id, chapters, live["stop"], job, mark=mark, batch_size=options.get("batch_size"),
                               pause_ms=options.get("pause_ms"))

    def _export(self, work_id: str, rng: dict, live: dict):
        detail = self._row(work_id)["detail"]
        again = rng["from"] == "export" and rng["mode"] == "redo" and not detail.get("export_done")
        try:
            self.ws.start_m4b(work_id, force=again, flow=True)
        except WorkspaceError as e:
            return ("skipped", None) if e.code == "nothing_to_export" else ("failed", e.code)
        self.ws.wait_m4b(work_id, None)              # an encoder that has begun is not cut: the file appears whole or not at all
        m, failure = self.ws.m4b_state(work_id), self.ws.m4b_failure(work_id)
        if m["state"] != "ready" or failure:
            return "failed", failure or "export_failed"
        self._note(work_id, live, export_done=True)
        return "succeeded", None

    # ------------------------------------------------------------ reading: the state of a book

    def _facts(self, work_id: str, d: dict | None = None, ov: dict | None = None) -> dict:
        """What the parts know about the book, read once. `d`, `ov`: the book's detail and the speakers' overview
        when the caller already has them."""
        d = d or self.ws.detail(work_id)
        per = self._book(work_id)["per"]
        states = ["none" if c["state"] == "running" else c["state"] for c in d["chapters"]]
        return {"d": d, "per": per, "states": states, "audio": [c["made"] for c in d["chapters"]],
                "changed": self.ws.changed_chapters(work_id, states),
                "sp": self.speakers.chapter_states(work_id), "ov": ov or self.speakers.overview(work_id),
                "cov": self.speakers.coverage(work_id), "people": self.cv.cast_voices(work_id, advice=False)["characters"]}

    def _steps(self, work_id: str, f: dict, row: dict | None) -> list:
        d, sp, ov, people = f["d"], f["sp"], f["ov"], f["people"]
        with_lines = [c for c in sp if c["lines"]]
        judged = sum(c["speakers"] == "done" for c in with_lines)
        stale = any(c["speakers"] == "stale" for c in with_lines)
        legacy = {"interrupted": "paused", "failed": "failed"}.get(ov["state"]) if judged < len(with_lines) else None
        status = self.speakers.status(work_id) if ov["state"] == "running" else None
        now = pipeline.STAGES.index(status["stage"]) if status and status["stage"] in pipeline.STAGES else -1
        tried = any(c["speakers"] == "trial" for c in with_lines)
        out = [{"id": "speakers", "state": legacy or ("stale" if stale else "done" if judged == len(with_lines)
                                                     else "partial" if judged or tried else "todo"),
                "done": judged, "total": len(with_lines), "unit": UNITS["speakers"], "attention": ov["attention"],
                "can_redo": f["cov"] is not None or tried,
                "parts": [{"id": p, "state": ("done" if i < now else "running" if i == now else "todo") if status
                           else "done" if judged and judged == len(with_lines) and not stale else "todo"} for i, p in enumerate(PARTS)]}]
        cast = [p for p in people if p["cv"] or p["lines"] >= MIN_LINES]
        voiced = sum(bool(p["cv"]) for p in cast)
        more = self.auto._batch(people)
        out.append({"id": "voices", "state": "todo" if not voiced and (more or f["cov"] is None) else "partial" if more else "done",
                    "done": voiced, "total": len(cast), "unit": UNITS["voices"],
                    "attention": sum(1 for p in cast if not p["cv"] and p["shared_names"]), "can_redo": voiced > 0})
        real = [i for i, us in enumerate(f["per"]) if us]
        read = sum(f["audio"][i] for i in real)
        finished = sum(f["states"][i] == "done" for i in real)
        out.append({"id": "narration", "state": "done" if real and finished == len(real) else "partial" if finished or f["changed"] else "todo",
                    "done": read, "total": sum(len(f["per"][i]) for i in real), "unit": UNITS["narration"],
                    "attention": sum(f["states"][i] == "failed" for i in real), "can_redo": finished > 0})
        m = d["m4b"]
        out.append({"id": "export", "state": {"ready": "done", "building": "running", "failed": "failed", "interrupted": "paused"}.get(
                        m["state"], "stale" if m.get("previous") else "todo"),
                    "done": finished if m["state"] == "ready" else 0, "total": len(real), "unit": UNITS["export"],
                    "attention": 0, "can_redo": m["state"] == "ready"})
        if row and row["step"] and row["state"] in ("running", "stopping", "paused", "failed"):
            step = next(s for s in out if s["id"] == row["step"])
            step["state"] = row["state"] if row["state"] in ("paused", "failed") else \
                "waiting" if self._wait(work_id, row, f) else "running"
        return out

    def _wait(self, work_id: str, row: dict, f: dict) -> dict | None:
        """Why the step in hand is not moving right now (the screen only shows it)."""
        if row["state"] not in ("running", "stopping"):
            return None
        if row["step"] == "speakers":
            st = self.speakers.status(work_id)
            if st.get("waiting"):
                return {"reason": "waiting_node", **st["waiting"]}
            if (st.get("llm") or {}).get("waking"):
                return {"reason": "waking_llm"}
        if row["step"] == "narration":
            return f["d"]["progress"]["wait"]
        return None

    def _progress(self, work_id: str, row: dict, f: dict) -> tuple:
        """How far the run is (0..1) and the seconds left when every step still to come has a measurement."""
        if row["state"] not in ("running", "stopping") or not row["step"]:
            return None, None
        rng = row["range"]
        steps = STEPS[STEPS.index(rng["from"]):STEPS.index(rng["to"]) + 1]
        inside, rest = 0.0, None
        if row["step"] == "speakers":
            p = self.speakers.status(work_id).get("progress") or {}
            inside, rest = p.get("value") or 0.0, p.get("rest_sec")
        elif row["step"] == "voices":
            b = self.auto._brief(work_id)
            before, total = (self._live.get(work_id) or {}).get("voices") or (0, b["total"])      # the bundles before this one
            done = before + b["done"] if self.auto.running(work_id) else before
            inside = done / total if total else 0.0
            rate = self.auto.rate()
            rest = round(rate * (total - done)) if rate else None
        elif row["step"] == "narration":
            p = f["d"]["progress"]
            inside = p["utterances_done"] / p["utterances_target"] if p["utterances_target"] else 0.0
            rest = p["eta_sec"]
        at = steps.index(row["step"])
        later = [s for s in steps[at + 1:] if s != "export"]      # the M4B is short beside the rest and has no measurement per chapter yet
        return round(min(0.99, (at + min(inside, 1.0)) / len(steps)), 4), None if later or rest is None else rest

    def _next(self, f: dict, steps: list, row: dict | None) -> dict:
        """What the main button does now."""
        if row and row["state"] in ("paused", "failed"):
            return {"range": row["range"], "reason": "resume"}
        todo = next((s for s in steps if s["state"] != "done" and not (s["id"] == "export" and not steps[2]["done"])), None)
        if todo is None:
            return {"range": None, "reason": "done"}
        rng = {"from": todo["id"], "to": STEPS[-1], "mode": "continue", "part": None, "chapters": "all", "people": None}
        if todo["id"] == "speakers" and todo["state"] == "todo" and not steps[1]["done"] and not steps[2]["done"]:
            return {"range": rng, "reason": "start"}
        real = [i for i, us in enumerate(f["per"]) if us]
        only_changed = todo["id"] == "narration" and f["changed"] and all(
            f["states"][i] == "done" or i in f["changed"] for i in real)
        return {"range": rng, "reason": "changed" if only_changed else "continue"}

    def summary(self, work_id: str, d: dict | None = None, ov: dict | None = None) -> dict:
        """The flow of a book without its chapters (the shelf reads this for every book at once)."""
        out = self.state(work_id, d, ov)
        return {k: out[k] for k in ("steps", "run", "next")}

    def state(self, work_id: str, d: dict | None = None, ov: dict | None = None) -> dict:
        f = self._facts(work_id, d, ov)
        d, row = f["d"], self._row(work_id)
        if row and row["state"] in ACTIVE and not self._alive(work_id):
            row = {**row, "state": "paused"}          # its thread is gone (it ended between the two reads, or was lost)
        steps = self._steps(work_id, f, row)
        run = None
        if row and row["state"] != "done":
            progress, eta = self._progress(work_id, row, f)
            run = {"id": row["id"], "state": row["state"], "range": row["range"], "step": row["step"],
                   "part": self._part(work_id, row), "ahead": (self.position(work_id) or 0) if row["state"] == "queued" else 0,
                   "progress": progress, "eta_sec": eta, "wait": self._wait(work_id, row, f),
                   "error": {"code": row["error"]} if row["state"] == "failed" else None, "started": row["started"]}
        return {"work_id": work_id, "steps": steps,
                "chapters": [{"index": c["index"], "title": c["title"], "part": c["part"], "speakers": f["sp"][i]["speakers"],
                              "narration": "changed" if i in f["changed"] and c["state"] == "none" else c["state"],
                              "playable": c["playable"], "outdated": c["outdated"],
                              "lines": f["sp"][i]["lines"], "utterances": c["utterances"]} for i, c in enumerate(d["chapters"])],
                "run": run, "next": self._next(f, steps, row)}

    def _part(self, work_id: str, row: dict) -> str | None:
        if row["step"] != "speakers" or row["state"] not in ("running", "stopping"):
            return None
        stage = self.speakers.status(work_id).get("stage")
        return stage if stage in PARTS else None

    def activity(self, work_id: str, title: str) -> dict | None:
        """The flow of this book as one item of the Activity tab. None when it has none to show."""
        row = self._row(work_id)
        if row is None or row["state"] == "done":
            return None
        state = row["state"] if self._alive(work_id) or row["state"] not in ACTIVE else "paused"
        item = {"kind": "flow", "id": f"flow-{work_id}", "work_id": work_id, "title": title,
                "state": "running" if state == "stopping" else state, "stopping": state == "stopping",
                "step": row["step"], "phase": row["step"] or "", "from": row["range"]["from"], "to": row["range"]["to"],
                "ahead": self.position(work_id) if state == "queued" else None, "progress": None, "wait": None,
                "error": {"code": row["error"]} if state == "failed" else None}
        if state in ("running", "stopping"):
            f = self._facts(work_id)
            item["progress"], item["wait"] = self._progress(work_id, row, f)[0], self._wait(work_id, row, f)
        return item

    # ------------------------------------------------------------ reading: what a range would do

    def plan(self, work_id: str, body: dict | None) -> dict:
        """What this range would do, what stays and what changes. Reads only what the server already has: no model,
        no Host, nothing is written. Seconds only where this installation has measured them."""
        f = self._facts(work_id)
        rng = clean_range(body, len(f["per"]))
        d, sp, people, notes = f["d"], f["sp"], f["people"], []
        steps = STEPS[STEPS.index(rng["from"]):STEPS.index(rng["to"]) + 1]
        redo = rng["mode"] == "redo"
        real = [i for i, us in enumerate(f["per"]) if us]
        picked = real if rng["chapters"] == "all" else first_target(f["per"], self.ws.gen_settings(work_id)) if rng["chapters"] == "preview" \
            else [i for i in rng["chapters"] if i in real]
        if rng["chapters"] == "preview":
            notes.append("preview_chapters")
        out, keeps, changes = [], {"human_lines": 0, "chosen_voices": 0, "audio": 0}, {"lines": 0, "voices": 0, "audio": 0}
        voices_run = False
        labels = self.speakers.repo.labels(work_id)
        keeps["human_lines"] = len({lb["qid"] for lb in labels if lb["human"]})
        chosen = {p["id"] for p in people if p["cv"] and not p["auto"]}
        keeps["audio"] = sum(f["states"][i] == "done" for i in real)          # chapters that can be heard
        earlier = False                       # a step before this one will change who speaks or in which voice
        for step in steps:
            first = step == rng["from"]
            item = {"id": step, "action": "skip", "count": 0, "unit": UNITS[step], "seconds": None, "basis": None}
            if step == "speakers":
                fresh = f["cov"] is None or f["cov"]["stale"]
                trial = fresh and rng["chapters"] == "preview"    # a first listen: the people are looked for in the opening only
                scope = [i for i in picked if sp[i]["lines"] and (
                    redo or (sp[i]["speakers"] != "trial" if trial else fresh or sp[i]["speakers"] in ("none", "trial")))]
                if trial and scope:
                    notes.append("trial_speakers")
                if f["cov"] and f["cov"]["stale"]:
                    notes.append("speakers_stale")
                if scope:
                    whole = rng["chapters"] == "all" and (redo or fresh)
                    item.update(action="run", count=len(scope), **self._speaker_seconds(work_id, rng, sp, scope, whole, notes, trial))
                    utts = {u["id"] for i in scope for u in f["per"][i]}
                    changes["lines"] = len({lb["qid"] for lb in labels if not lb["human"] and lb["utt_id"] in utts})
                    earlier = True
            elif step == "voices":
                who = self.auto.choose(work_id, people=rng["people"] if first else None, redo=first and redo, limit=None,
                                       max_people=rng.get("options", {}).get("max_people"),
                                       within=self._within(work_id, rng, picked))
                if earlier:                 # who gets a voice is known only after the analysis
                    notes.append("voices_depend_on_speakers")
                    item.update(action="run", count=len(who))
                if who:
                    rate = self.auto.rate()
                    item.update(action="run", count=len(who), seconds=round(rate * len(who)) if rate else None,
                                basis="measured" if rate else None)
                    changes["voices"] = len(who)
                    chosen -= {p["id"] for p in who}
                    earlier = True
                if not d["voice_id"]:
                    notes.append("narrator_will_be_made")
                voices_run = item["action"] == "run"
            elif step == "narration":
                again = first and redo
                todo = picked if again else [i for i in picked if f["states"][i] != "done"]
                count = sum(len(f["per"][i]) - (0 if again else f["audio"][i]) for i in todo)
                untouched = not any(f["audio"][i] or f["states"][i] == "done" for i in picked)
                if earlier and not untouched:          # which lines change is known only after the earlier steps
                    notes.append("audio_depends_on_earlier_steps")
                    changes["audio"] = None
                    item.update(action="run", count=count)
                if count and not voices_run and not (d["use_cast"] and any(p["cv"] for p in people)):
                    notes.append("narrator_only")      # nobody has a voice of their own: every line in the narrator's
                if earlier and not untouched:
                    pass
                elif count:
                    rate = self.ws._rate(work_id)
                    item.update(action="run", count=count, seconds=round(rate * count) if rate else None,
                                basis="measured" if rate else None)
                    changes["audio"] = len(todo)
                    if again:
                        keeps["audio"] -= sum(f["states"][i] == "done" for i in todo)
            else:
                after = {i for i in real if f["states"][i] == "done"} | (set(picked) if "narration" in steps else set())
                if after and len(after) < len(real):
                    notes.append("partial_export")     # an M4B of the chapters there are, not of the whole book
                if not after:
                    notes.append("nothing_to_export")
                elif (first and redo) or d["m4b"]["state"] != "ready" or any(s["action"] == "run" for s in out):
                    rate = self._export_rate()
                    item.update(action="run", count=len(after), seconds=round(rate * len(after)) if rate else None,
                                basis="measured" if rate else None)
            out.append(item)
        keeps["chosen_voices"] = len(chosen)
        running = [s for s in out if s["action"] == "run"]
        if not running:
            notes.append("nothing_to_do")
        total = None if not running or any(s["seconds"] is None for s in running) else sum(s["seconds"] for s in running)
        blocked = ("busy" if self.active(work_id) or self.ws.busy(work_id)
                   else "nothing_to_export" if steps[0] == "export" and "nothing_to_export" in notes
                   else "needs_speakers" if steps[0] == "voices" and f["cov"] is None and not any(p["lines"] for p in people)
                   else "nothing_to_do" if not running else None)
        return {"range": rng, "steps": out, "seconds": total, "keeps": keeps, "changes": changes,
                "notes": list(dict.fromkeys(notes)), "blocked": blocked}

    def _speaker_seconds(self, work_id: str, rng: dict, sp: list, scope: list, whole: bool, notes: list, trial: bool) -> dict:
        """Seconds of the analysis for these chapters: the parts that will really ask the model, the ones after the
        people for the share of the lines that is read (`SpeakerService.estimate`)."""
        runs = self.speakers.repo.runs_of(work_id)
        begin = rng["part"] or ("cast" if whole or trial or not runs else "attribution")
        if begin != "cast" and (not runs or runs[0]["config"].get("hintbook") != hintbook.VERSION):
            notes.append("earlier_parts_asked_again")      # the guide changed: their requests are not the ones answered before
            begin = "cast"
        share = 1.0 if whole else sum(sp[i]["lines"] for i in scope) / max(1, sum(c["lines"] for c in sp))
        est = self.speakers.estimate(work_id, {k: v for k, v in rng.get("options", {}).items() if k == "tracking"},
                                     share=share, begin=begin, trial=trial)
        asked = [s for s in est["stages"] if s["calls"]]
        if est["seconds"] is None:
            return {"seconds": None, "basis": None}
        return {"seconds": est["seconds"], "basis": "measured" if all(s["basis"] == "measured" for s in asked) else "estimate"}

    def _export_rate(self) -> float | None:
        """Measured seconds per chapter of an M4B, from this installation's finished builds. None until one exists."""
        j = jobs.jobs
        with self.store.engine.connect() as c:
            rows = c.execute(sa.select(j.c.created, j.c.updated, j.c.total).where(
                j.c.owner == self.owner, j.c.kind == "export", j.c.state == "succeeded", j.c.total > 1)).all()
        spent, count = sum(u - c0 for c0, u, _ in rows), sum(n for _, _, n in rows)
        return spent / count if count and spent > 0 else None


# ---------------------------------------------------------------- HTTP

class RangeIn(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    frm: str = Field(default="speakers", alias="from", max_length=20)
    to: str = Field(default="export", max_length=20)
    mode: str = Field(default="continue", max_length=20)
    part: str | None = Field(default=None, max_length=20)
    chapters: str | list[int] = "all"
    people: list[str] | None = Field(default=None, max_length=200)
    options: dict | None = None

    def body(self) -> dict:
        return self.model_dump(by_alias=True)


class LineIn(BaseModel):
    work_ids: list[str] = Field(min_length=1, max_length=200)
    range: RangeIn | None = None


def add(app: FastAPI, flow: Flow):
    path = "/api/works/{work_id}/flow"

    def host_auth(request: Request) -> str | None:
        # The Host proxy's short-lived token opens the Host Job the line shares; never stored or logged.
        return request.headers.get("authorization") if request.headers.get("x-control-deck-addon-id") == "tale-forge" else None

    @app.exception_handler(FlowError)
    async def flow_error(_request, e: FlowError):
        return JSONResponse({"detail": {"code": e.code, "message": e.message}}, status_code=e.status)

    @app.get(path)
    def state(work_id: str):
        return flow.state(work_id)

    @app.post(path + "/plan")
    def plan(work_id: str, body: RangeIn):
        return flow.plan(work_id, body.body())

    @app.post(path, status_code=202)
    async def start(work_id: str, body: RangeIn, request: Request):
        auth = host_auth(request)
        return await run_in_threadpool(lambda: flow.start(work_id, body.body(), auth))

    @app.post(path + "/resume", status_code=202)
    async def resume(work_id: str, request: Request):
        auth = host_auth(request)
        return await run_in_threadpool(lambda: flow.resume(work_id, auth))

    @app.post(path + "/stop")
    def stop(work_id: str):
        return flow.stop(work_id)

    @app.delete(path)
    def forget(work_id: str):
        return flow.forget(work_id)

    @app.get("/api/flow/line")
    def line():
        return flow.line()

    @app.post("/api/flow/line", status_code=202)
    async def start_many(body: LineIn, request: Request):
        auth = host_auth(request)
        return await run_in_threadpool(lambda: flow.start_many(body.work_ids, body.range.body() if body.range else None, auth))

    @app.post("/api/flow/line/{work_id}/first")
    def first(work_id: str):
        return flow.first(work_id)
