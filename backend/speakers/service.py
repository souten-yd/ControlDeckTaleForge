"""What the API does with speaker analysis: start / stop / resume a run, read lines and the cast, fix a line, merge and
split people (reversible), choose a voice policy, keep a series ledger.

Rules this file keeps:
- A person's decision (human=1) is never replaced by analysis; re-analysis uses it as context.
- Fixing one line changes that line (all pieces of its quote) only. Lines around it become "needs attention" candidates;
  they are never changed by themselves.
- Merging / splitting people only moves a pointer (`merged_into`); every change reports how many lines would be read by a
  different voice, and the time if a rate has been measured.
"""
import hashlib
import logging
import threading
import uuid

from .. import jobs, utterances as utt
from ..store import Store
from . import cast as C, doc as D, hintbook, pipeline, progress as P, repo as R, voice
from .ai import AI, AIError
from .llm import WAIT_LIMIT, Caller, Stopped

log = logging.getLogger("taleforge.speakers")
SPECIAL = ("_unknown", "_multi", "_none")
NEIGHBOURS = 3
# Seconds per quote measured in the 2026-12-18 evaluation (Qwen4-35B-A3B, GPU): used only until this installation has its
# own measurements. Stages not listed have no number: the estimate says so instead of guessing.
EVAL_SEC_PER_QUOTE = {"disguise": 2.2, "tracking": 5.3}


class SpeakerError(Exception):
    def __init__(self, code: str, message: str = "", status: int = 422):
        super().__init__(message or code)
        self.code, self.message, self.status = code, message, status


class SpeakerService:
    def __init__(self, store: Store, owner: str, ai: AI, *, rate_fn=None, backoff: float = 3.0,
                 wait_limit: float = WAIT_LIMIT):
        self.store, self.owner, self.ai = store, owner, ai
        self.repo = R.Repo(store, owner)
        self.rate_fn = rate_fn or (lambda work_id: None)   # seconds per utterance when narration has been measured
        self.backoff, self.wait_limit = backoff, wait_limit   # waiting for a machine that cannot answer (llm.py)
        self._runs: dict[str, dict] = {}      # work id -> {stop, call, active}: the run being carried out (memory only)
        self._lock = threading.Lock()
        self.ensemble_lock = threading.Lock()
        self._docs: dict[str, tuple] = {}
        self._paces: dict[str, dict] = {}
        self._revs: dict[int, tuple] = {}
        self._llm: dict[str, tuple] = {}   # work id -> (what the run uses, the Host client): memory only

    def set_llm(self, work_id: str, info: dict, client=None):
        """Which model the run of this work uses (told by the app when it opens the Host Job)."""
        self._llm[work_id] = (info, client)

    # ------------------------------------------------------------ book / doc
    def _work(self, work_id):
        if self.store.get_work(self.owner, work_id) is None:
            raise SpeakerError("not_found", status=404)

    def _doc(self, work_id) -> tuple[list, D.Doc]:
        self._work(work_id)
        book = self.store.get_book(self.owner, work_id)
        if book is None:
            raise SpeakerError("not_found", status=404)
        key = (len(book["text"]), len(book.get("ruby") or []), tuple(c["start"] for c in book["chapters"]))
        hit = self._docs.get(work_id)
        if hit and hit[0] == key:
            return hit[1], hit[2]
        utts = utt.split_book(book)
        doc = D.build(book, utts)
        self._docs[work_id] = (key, utts, doc, book["chapters"])
        return utts, doc

    def _rev(self, utts, doc) -> str:
        hit = self._revs.get(id(doc))                # a Doc is built once per text and never changed
        if hit is None or hit[0] is not doc:
            if len(self._revs) > 50:
                self._revs.clear()
            hit = self._revs[id(doc)] = (doc, utt.digest([u for u in utts if u["id"] in doc.by_utt]))
        return hit[1]

    # ------------------------------------------------------------ running
    # The production flow (backend/flow.py) owns the line of books and the thread: `prepare` decides which run a request
    # means (a new one, the unfinished one, none), `execute` carries it out in the caller's thread.
    def alive(self, work_id) -> bool:
        r = self._runs.get(work_id)
        return bool(r and r["active"])

    @staticmethod
    def _inside(ranges, pos) -> bool:
        return any(s <= pos < e for s, e in ranges)

    def coverage(self, work_id) -> dict | None:
        """What the last finished analysis judged. None: nothing yet. `ranges`: None for the whole book, else the text
        ranges of the chapters it read (positions, so renumbered chapters keep their state). `stale`: the text has
        changed since."""
        utts, doc = self._doc(work_id)
        for run in self.repo.runs_of(work_id):
            if run["summary"] is not None and not run["config"].get("trial") \
                    and jobs.get(self.store, self.owner, run["job_id"])["state"] == "succeeded":
                return {"stale": run["input_rev"] != self._rev(utts, doc), "ranges": run["summary"].get("covered")}
        return None

    def trial(self, work_id) -> list | None:
        """The text ranges a trial judged (the opening, with the people looked for only there), for the text as it is
        now. A trial is not a judgement of the book: the first run over the whole book replaces it."""
        utts, doc = self._doc(work_id)
        for run in self.repo.runs_of(work_id):
            if run["summary"] is not None and jobs.get(self.store, self.owner, run["job_id"])["state"] == "succeeded":
                return run["config"]["scope"] if run["config"].get("trial") and run["input_rev"] == self._rev(utts, doc) else None
        return None

    def chapter_states(self, work_id) -> list[dict]:
        """Per chapter: its quotes and whether they are judged (none | trial | done | stale | empty)."""
        _utts, doc = self._doc(work_id)
        cov, trial = self.coverage(work_id), self.trial(work_id)
        n = len(self._docs[work_id][3])
        lines, judged, tried = [0] * n, [0] * n, [0] * n
        for q in doc.quotes:
            lines[q.chapter] += 1
            judged[q.chapter] += bool(cov and (cov["ranges"] is None or self._inside(cov["ranges"], q.open)))
            tried[q.chapter] += bool(trial and self._inside(trial, q.open))
        return [{"lines": lines[i], "speakers": "empty" if not lines[i] else "stale" if judged[i] == lines[i] and cov["stale"]
                 else "done" if judged[i] == lines[i] else "trial" if tried[i] == lines[i] else "none"} for i in range(n)]

    def prepare(self, work_id: str, *, chapters: list | None = None, redo: bool = False, part: str | None = None,
                config: dict | None = None, own: str | None = None, trial: bool = False) -> dict | None:
        """The run this request means, or None when there is nothing to judge.
        `chapters` (indexes; None: the whole book) limits what is judged. Without `redo` only what is not judged yet is
        read, and an unfinished run of the same text and range goes on. `redo` reads the range again in a new run; with
        `part` the answers of the parts before it are taken from the earlier runs (the same request gets the same
        answer, whichever model gave it; a request that has changed, e.g. by a new guide, is asked again).
        A run over some chapters always takes the people from the earlier runs when they are there.
        `own`: the run this caller made before (a stopped flow goes on with it).
        `trial`: a first listen to these chapters of a book nobody has judged yet (see `pipeline.analyze`). Ignored once
        the book has a judgement. The run over the whole book that follows takes the answers of the trial where its
        requests are the same ones."""
        utts, doc = self._doc(work_id)
        rev, runs = self._rev(utts, doc), self.repo.runs_of(work_id)
        if own:
            run = next((r for r in runs if r["id"] == own), None)
            job = jobs.get(self.store, self.owner, run["job_id"]) if run else None
            if job and job["state"] == "succeeded":
                return None
            if job and job["state"] in ("queued", "interrupted", "failed") and run["input_rev"] == rev:
                return self._again(run, config)
            redo = False                                 # its run is gone or the text changed: what is left is read
        book = self._docs[work_id][3]
        wanted = None if chapters is None else sorted(set(chapters))
        cov = self.coverage(work_id)
        trial = bool(trial and wanted is not None and (cov is None or cov["stale"]))
        tried = self.trial(work_id)
        if trial and not redo and tried and all(self._inside(tried, q.open) for q in doc.quotes if q.chapter in wanted):
            return None
        if not redo:
            job = jobs.get(self.store, self.owner, runs[0]["job_id"]) if runs else None
            if cov and not cov["stale"]:
                states = self.chapter_states(work_id)
                left = [i for i, st in enumerate(states) if st["speakers"] == "none" and (wanted is None or i in wanted)]
                if not left:
                    return None
                wanted = left
            scope = None if wanted is None else [[book[i]["start"], book[i]["end"]] for i in wanted]
            if job and job["state"] in ("queued", "interrupted", "failed") and runs[0]["input_rev"] == rev \
                    and runs[0]["config"].get("scope") == scope and bool(runs[0]["config"].get("trial")) == trial:
                return self._again(runs[0], config)
        else:
            scope = None if wanted is None else [[book[i]["start"], book[i]["end"]] for i in wanted]
        if scope is not None and not any(self._inside(scope, q.open) for q in doc.quotes):
            return None
        before = part if redo and part else None if trial else "attribution" if scope is not None else None
        cfg = {**pipeline.Config.from_dict(config).__dict__, "hintbook": hintbook.VERSION}
        if scope is not None:
            cfg["scope"] = scope
        if trial:
            cfg["trial"] = True
        if before and before != pipeline.PARTS[0] and runs:
            cfg["reuse"] = {"runs": [r["id"] for r in runs[:20]], "before": before}
        elif scope is None and not redo and cov is None and any(r["config"].get("trial") for r in runs[:20]):
            # the whole book after a trial: the same requests as ever, answered from the trial where it asked them too
            cfg["reuse"] = {"runs": [r["id"] for r in runs[:20] if r["config"].get("trial")], "before": "all"}
        job = jobs.create(self.store, self.owner, work_id, "analysis", f"analysis:{work_id}:{uuid.uuid4().hex}",
                          rev, total=len(pipeline.STAGES))
        return self.repo.create_run(work_id, job["id"], cfg, rev)

    def _again(self, run, config):
        """An unfinished run goes on with the switches it began with, except the two that do not change the answer."""
        if run["config"].get("hintbook") and run["config"]["hintbook"] != hintbook.VERSION:
            run = {**run, "config": {**run["config"], "hintbook": hintbook.VERSION}}
            self.repo.update_run(run["id"], config=run["config"])
        if config and config.get("parallel") is not None:
            # How many calls run at once is a speed knob, not part of the answer: a resume may change it
            # (the model or the machine may have changed since the run began).
            par = pipeline.Config.from_dict({"parallel": config["parallel"]}).parallel
            if run["config"].get("parallel") != par:
                run = {**run, "config": {**run["config"], "parallel": par}}
                self.repo.update_run(run["id"], config=run["config"])
        return run

    def execute(self, work_id: str, run: dict, stop: threading.Event, ai=None, finish=None) -> tuple[str, str | None]:
        """Carry out `run` in this thread. `ai`: what it calls (or a function that opens it: the model is chosen now,
        not when the book joined the line); None uses the service's own. `finish(status, error)` closes the Host Job.
        Returns ("succeeded" | "canceled" | "failed", error code)."""
        job_id = run["job_id"]
        if jobs.get(self.store, self.owner, job_id)["state"] in ("interrupted", "failed"):
            jobs.transition(self.store, self.owner, job_id, "queued")
        jobs.transition(self.store, self.owner, job_id, "running")
        self._llm.pop(work_id, None)
        self._runs[work_id] = {"stop": stop, "active": True}
        try:
            return self._run(work_id, run, stop, ai, finish)
        finally:
            self._runs[work_id]["active"] = False

    def analyse(self, work_id: str, config: dict | None = None, fresh: bool = False, *, stop=None, **scope) -> dict:
        """`prepare` and `execute` in one call, for callers with no line to keep (tools, tests)."""
        run = self.prepare(work_id, config=config, redo=fresh, **scope)
        if run is not None:
            self.execute(work_id, run, stop or threading.Event())
        return self.status(work_id)

    def _run(self, work_id, run, stop, ai=None, finish=None):
        job_id = run["job_id"]
        if ai is not None and not hasattr(ai, "complete"):
            try:
                ai = ai()
            except Exception as e:
                code = getattr(e, "code", None) or "host_unreachable"
                log.warning("the model could not be opened: %s", type(e).__name__)
                jobs.transition(self.store, self.owner, job_id, "failed", error=f"{code}: {type(e).__name__}")
                if finish is not None:
                    finish("failed", code)
                return "failed", code
        reuse = run["config"].get("reuse")
        if reuse:
            before = len(pipeline.PARTS) if reuse["before"] == "all" else pipeline.PARTS.index(reuse["before"])
            reuse = (reuse["runs"], lambda stage: pipeline.PARTS.index(pipeline.part_of(stage)) < before)
        call = Caller(self.repo, ai or self.ai, self.owner, work_id, run["id"], stop=stop, backoff=self.backoff,
                      wait_limit=self.wait_limit, use_hintbook=bool(run["config"].get("hintbook")), reuse=reuse)
        self._runs[work_id]["call"] = call
        outcome = ["failed", "speaker analysis failed"]

        def progress(stage):
            call.stage = stage
            self.repo.update_run(run["id"], stage=stage)
        try:
            utts, doc = self._doc(work_id)
            cfg = pipeline.Config.from_dict(run["config"])
            ranges = run["config"].get("scope")
            scope = None if ranges is None else {q.qid for q in doc.quotes if self._inside(ranges, q.open)}
            seeds, fixed, human_lines = self._seeds(work_id, doc)
            result = pipeline.analyze(call, doc, cfg, seeds, fixed, progress, human_lines,
                                      **({} if scope is None else {"scope": scope, "trial": bool(run["config"].get("trial"))}))
            if call.use_hintbook:
                result["stats"]["hintbook"] = hintbook.VERSION
            if call.any_degraded():
                result["stats"]["degraded"] = call.degraded()      # what was done to keep the run going (counts and stage names only)
            self._persist(work_id, run, doc, cfg, result, scope)
            jobs.transition(self.store, self.owner, job_id, "succeeded", done=len(pipeline.STAGES))
            outcome[:] = ["succeeded", None]
            self._sync_ledger(work_id)
        except Stopped:
            jobs.transition(self.store, self.owner, job_id, "interrupted")
            outcome[:] = ["canceled", None]
        except AIError as e:
            jobs.transition(self.store, self.owner, job_id, "failed", error=f"{e.code}: {str(e)[:120]}")
            outcome[1] = e.code
        except Exception as e:   # the run stays resumable; never log book text
            log.error("speaker analysis failed: %s", type(e).__name__)
            outcome[1] = type(e).__name__
            try:
                jobs.transition(self.store, self.owner, job_id, "failed", error=f"internal_error: {type(e).__name__}")
            except jobs.JobError:
                pass
        finally:
            if finish is not None:
                try:
                    finish(outcome[0], outcome[1])
                except Exception as e:  # closing the Host Job must not hide the run's own result
                    log.warning("closing the Host job failed: %s", type(e).__name__)
        return outcome[0], outcome[1]

    # ------------------------------------------------------------ seeds / persistence
    def _canon(self, chars: dict, cid):
        return voice.resolve_id(chars, cid)

    def _seeds(self, work_id, doc):
        """People known before the run: what a person made or edited, what they decided, and the series ledger."""
        chars = {c["id"]: c for c in self.repo.characters(work_id)}
        labels = self.repo.labels(work_id)
        used = set()
        for lb in labels:
            if lb["human"]:
                used |= {self._canon(chars, lb["speaker"]), self._canon(chars, lb.get("persona"))}
        seeds, names = [], {}
        for c in chars.values():
            if c.get("merged_into") or (c["origin"] == "auto" and c["id"] not in used):
                continue
            s = {"id": c["id"], "name": c["name"], "aliases": list(c["aliases"]), "note": c["note"], "speaks": True,
                 "members": [], "fingerprint": c["fingerprint"], "voice_policy": c["voice_policy"]}
            seeds.append(s)
            names[c["id"]] = c["name"]
        sid = self.repo.series_of(work_id)
        have = {s["name"] for s in seeds} | {a for s in seeds for a in s["aliases"]}
        for e in (self.repo.ledger(sid) if sid else []):
            if e["name"] not in have:
                seeds.append({"name": e["name"], "aliases": e["aliases"], "note": e["note"], "speaks": True, "members": [],
                              "fingerprint": e["fingerprint"], "voice_policy": e["voice_policy"], "ledger": True})
        fixed, human_lines = {}, {}
        for lb in labels:
            q = doc.by_utt.get(lb["utt_id"])
            nm = names.get(self._canon(chars, lb["speaker"])) if lb["human"] and q else None
            if nm:
                fixed[q.qid] = nm
                if q.text not in human_lines.setdefault(nm, []):
                    human_lines[nm].append(q.text)
        return seeds, fixed, human_lines

    def _persist(self, work_id, run, doc, cfg, result, scope=None):
        """`scope` (quote ids): a run over some chapters. Nobody is removed or rewritten and only the rows of those
        quotes are replaced, so every other line keeps its row and the person it points at."""
        old = self.repo.characters(work_id)
        labels_old = self.repo.labels(work_id)
        by_id = {c["id"]: c for c in old}
        keep = set(by_id) if scope is not None else set()
        if scope is None:
            for lb in labels_old:
                if lb["human"]:
                    for cid in (lb["speaker"], lb.get("persona")):
                        while cid in by_id and cid not in keep:
                            keep.add(cid)
                            cid = by_id[cid].get("merged_into")
            keep |= {c["id"] for c in old if c["origin"] != "auto"}
            keep |= {c["id"] for c in old if c.get("merged_into") in keep}
            self.repo.delete_characters(work_id, [c["id"] for c in old if c["id"] not in keep])
        known = {c["name"]: voice.resolve_id(by_id, c["id"]) for c in old} if scope is not None else {}
        n = max([int(c["id"][1:]) for c in old if c["id"][1:].isdigit()] + [0])
        rows, ids, taken = [], {}, {c["name"] for c in old if c["id"] in keep}
        for c in result["cast"]:
            if c.get("id"):
                cid, origin = c["id"], by_id[c["id"]]["origin"]
            elif c["name"] in known:
                cid, origin = known[c["name"]], None
            else:
                n += 1
                cid, origin = f"c{n:03d}", "ledger" if c.get("ledger") else "auto"
            ids[c["name"]] = cid
            if scope is not None and cid in by_id:
                continue
            rows.append({"id": cid, "name": c["name"], "aliases": c.get("aliases", []), "note": c.get("note", ""),
                         "fingerprint": c.get("fingerprint"), "voice_policy": c.get("voice_policy", "identity"),
                         "origin": origin, "merged_into": None})
            taken.add(c["name"])
        for c in result["cast"]:
            for m in c.get("members", []):
                if m["name"] in taken:
                    continue
                n += 1
                taken.add(m["name"])
                rows.append({"id": f"c{n:03d}", "name": m["name"], "aliases": m.get("aliases", []), "note": "", "origin": "auto",
                             "merged_into": ids[c["name"]]})
        self.repo.save_characters(work_id, rows)
        out = []
        for q in doc.quotes:
            r = result["rows"].get(q.qid)
            if r is None or (scope is not None and q.qid not in scope):
                continue
            sp = r["speaker"]
            speaker = pipeline.SPECIAL_IDS.get(sp) or ids.get(sp) or ids.get(C.resolve(result["cast"], sp) or "")
            if not speaker:
                speaker, r = "_unknown", dict(r, conf=0.0)
            persona = ids.get(r["persona"]) if r.get("persona") else None
            rq = doc.by_qid.get(r.get("reveal_qid") or "")
            attention = {"_unknown": "unknown", "_multi": "ensemble"}.get(speaker)
            if not attention and r["conf"] < cfg.attention_threshold:
                attention = "low_confidence"
            for uid in q.utt_ids:
                out.append({"utt_id": uid, "qid": q.qid, "idx": q.idx, "speaker": speaker, "surface": r.get("surface", ""),
                            "persona": persona if persona != speaker else None,
                            "reveal_utt": rq.utt_ids[0] if rq and persona else None, "conf": r["conf"],
                            "source": r.get("reason", ""), "evidence": result["evidence"].get(q.qid, []),
                            "attention": attention, "run_id": run["id"]})
        extra = {}
        if scope is None:
            self.repo.clear_auto_labels(work_id)
        else:
            before = self.coverage(work_id)        # read before this run has a summary of its own
            self.repo.clear_auto_labels(work_id, [uid for q in doc.quotes if q.qid in scope for uid in q.utt_ids])
            if not run["config"].get("trial") and (before is None or before["stale"] or before["ranges"] is not None):
                ranges = sorted([*(before["ranges"] if before and not before["stale"] else []), *run["config"]["scope"]])
                if not all(self._inside(ranges, q.open) for q in doc.quotes):
                    extra["covered"] = ranges
        self.repo.save_labels(work_id, out)
        stats = self.repo.call_stats(run["id"])
        if scope is not None:                      # the counts the shelf shows are of the whole book
            out = self.repo.labels(work_id)
        self.repo.update_run(run["id"], summary={**result["stats"], **extra, "attention": sum(1 for x in out if x["attention"]),
                                                 "attention_quotes": len({x["qid"] for x in out if x["attention"]}),
                                                 "lines": len(out), "calls": stats["calls"], "sec": stats["sec"],
                                                 "provenance": self.repo.provenance_sample(run["id"])})

    # ------------------------------------------------------------ status / estimate
    def status(self, work_id: str) -> dict:
        utts, doc = self._doc(work_id)
        runs = self.repo.runs_of(work_id)
        if not runs:
            return {"work_id": work_id, "state": "none", "estimate_available": True}
        run = runs[0]
        job = jobs.get(self.store, self.owner, run["job_id"])
        state = job["state"]
        if state in ("running", "queued") and not self.alive(work_id):
            state = "interrupted"
        stats = self.repo.call_stats(run["id"])
        idx = pipeline.STAGES.index(run["stage"]) if run["stage"] in pipeline.STAGES else -1
        r = self._runs.get(work_id)
        # A stop was asked and the run is still finishing the call in hand (it ends as `interrupted`).
        stop_requested = bool(state == "running" and r and r["stop"].is_set())
        out = {"work_id": work_id, "run_id": run["id"], "state": state, "stage": run["stage"], "stage_index": idx,
               "stages": list(pipeline.STAGES), "calls": stats["calls"], "seconds": stats["sec"], "per_stage": stats["stages"],
               "error": job.get("error"), "can_resume": state in ("interrupted", "failed"), "stop_requested": stop_requested,
               "stale": run["input_rev"] != self._rev(utts, doc), "config": run["config"], "summary": run["summary"],
               "provenance": self.repo.provenance_sample(run["id"])}
        if work_id in self._llm:
            info, client = self._llm[work_id]
            # Waking: the run is on, the model was stopped when it began, and no answer has come back yet. The Host
            # wakes it inside the first call, so this is a wait with a reason, not a failure.
            out["llm"] = {**info, "waking": bool(state == "running" and info.get("loaded_at_start") is False
                                                 and client is not None and not client.answered)}
        live = r.get("call") if r else None
        if live is not None and state == "running":
            if live.any_degraded():
                out["degraded"] = live.degraded()
        elif isinstance(run["summary"], dict) and run["summary"].get("degraded"):
            out["degraded"] = run["summary"]["degraded"]
        if state == "running":
            # The other machine cannot answer now (a game is on, its slot is full): the run waits and asks again by itself.
            out["waiting"] = r["call"].waiting() if r and r.get("call") else None
            made: dict = {}                         # the calls so far, by the part they belong to
            for name, v in stats["stages"].items():
                part = made.setdefault(pipeline.part_of(name), {"calls": 0, "sec": 0.0})
                part["calls"], part["sec"] = part["calls"] + v["calls"], part["sec"] + v["sec"]
            out["progress"] = P.compute(list(pipeline.STAGES), run["stage"], run["config"].get("tracking", False) is True,
                                        made, self.estimate(work_id, run["config"]))
        return out

    def brief(self, work_id: str) -> dict | None:
        """For the Activity tab: a running / stopped / failed analysis, with the wait reason. None when there is nothing to show."""
        runs = self.repo.runs_of(work_id)
        if not runs:
            return None
        job = jobs.get(self.store, self.owner, runs[0]["job_id"])
        state = job["state"]
        if state in ("running", "queued") and not self.alive(work_id):
            state = "interrupted"
        if state not in ("running", "queued", "interrupted", "failed"):
            return None
        info, client = self._llm.get(work_id, ({}, None))
        r = self._runs.get(work_id)
        waiting = bool(state == "running" and r and r.get("call") and r["call"].waiting())
        waking = bool(state == "running" and info.get("loaded_at_start") is False and client is not None and not client.answered)
        idx = pipeline.STAGES.index(runs[0]["stage"]) if runs[0]["stage"] in pipeline.STAGES else 0
        return {"state": {"running": "running", "queued": "queued", "interrupted": "paused", "failed": "failed"}[state],
                "phase": "" if state == "queued" else "waiting_node" if waiting else "waking" if waking else runs[0]["stage"] or "", "progress": idx / len(pipeline.STAGES) if state == "running" else None,
                "error": {"code": (job.get("error") or "analysis_failed").split(":")[0]} if state == "failed" else None}

    def overview(self, work_id: str) -> dict:
        """What the shelf shows per book: the analysis state and how many quotes need a person (one count per bracketed
        line, not per utterance)."""
        utts, doc = self._doc(work_id)
        runs = self.repo.runs_of(work_id)
        if not runs:
            return {"state": "none", "stale": False, "attention": 0, "lines": 0}
        run = runs[0]
        state = jobs.get(self.store, self.owner, run["job_id"])["state"]
        if state in ("running", "queued") and not self.alive(work_id):
            state = "interrupted"
        labels = self.repo.labels(work_id)
        return {"state": state, "stale": run["input_rev"] != self._rev(utts, doc), "attention": self._attention_quotes(labels),
                "lines": len({lb["qid"] for lb in labels})}

    @staticmethod
    def _attention_quotes(labels) -> int:
        return len({lb["qid"] for lb in labels if lb["attention"] and not lb["human"]})

    def _pace(self, run: dict) -> dict:
        """What a finished run over a whole book took, per part: seconds and calls for one quote. The seconds are
        the time the model was at work (calls that ran side by side are counted once, waits between calls not at
        all). A finished run never changes, so this is read once."""
        hit = self._paces.get(run["id"])
        if hit is None:
            spans, count = {}, {}
            for stage, end, sec in self.repo.call_times(run["id"]):
                part = pipeline.part_of(stage)
                spans.setdefault(part, []).append((end - sec, end))
                count[part] = count.get(part, 0) + 1
            quotes, hit = max(1, run["summary"].get("quotes") or 0), {}
            for part, ss in spans.items():
                busy, upto = 0.0, float("-inf")
                for a, b in sorted(ss):
                    busy += max(0.0, b - max(a, upto))
                    upto = max(upto, b)
                hit[part] = {"sec": busy / quotes, "calls": count[part] / quotes}
            self._paces[run["id"]] = hit
        return hit

    def _measured(self, work_id: str, tracking: bool) -> tuple:
        """({part: {sec, calls} per quote}, "measured" | "estimate") from the newest finished run over a whole book:
        one made with the guide in use now before an older one (other requests, usually another model), and this
        installation's newest one because it says most about the model and machine in use today. From another book it
        is an estimate. ({}, None) until there is one."""
        runs = [r for r in self.repo.finished_runs() if (r["summary"].get("quotes") or 0) > 0
                and not any(r["config"].get(k) for k in ("scope", "trial", "reuse"))]
        runs.sort(key=lambda r: (r["config"].get("hintbook") == hintbook.VERSION, r["created"]), reverse=True)
        if not runs:
            return {}, None
        pace = dict(self._pace(runs[0]))
        if tracking and "tracking" not in pace:      # that run did not follow the scenes: the newest one that did
            other = next((self._pace(r)["tracking"] for r in runs if "tracking" in self._pace(r)), None)
            if other:
                pace["tracking"] = other
        return pace, "measured" if runs[0]["work_id"] == work_id else "estimate"

    def estimate(self, work_id: str, config: dict | None = None, *, share: float | None = None, begin: str | None = None,
                 trial: bool | None = None) -> dict:
        """Calls and time per stage before starting (and, for a running analysis, of the run as it was asked).
        Seconds come from this installation's newest finished analysis, stretched to the quotes of this one (`_measured`).
        Until there is one: the mean of the calls made so far times an upper bound of the calls, and for the stages
        measured in the 2026-12-18 evaluation that number (marked as such); otherwise no number.
        `share` of the quotes is read (None: from `config["scope"]`, else the whole book), the parts before `begin`
        are not asked again, a `trial` looks for the people in its share only."""
        _utts, doc = self._doc(work_id)
        cfg = pipeline.Config.from_dict(config)
        config = config or {}
        n, k = len(doc.quotes), len(D.chunks(doc))
        if share is None:
            scope = config.get("scope")
            share = 1.0 if scope is None or not n else sum(self._inside(scope, q.open) for q in doc.quotes) / n
        if begin is None:
            begin = (config.get("reuse") or {}).get("before")
        first = pipeline.PARTS.index(begin) if begin in pipeline.PARTS else 0
        trial = bool(config.get("trial")) if trial is None else trial
        w = len(doc.marked) // D.CHUNK_SIZE + 1
        runs = len(D.find_runs(doc, 3))
        att = k + int(0.12 * n) + 1
        plan = {
            "cast": ("K1,K3", k + k + 4), "attribution": ("C5_", att * cfg.rounds),
            "style": ("C8_", att * cfg.rounds + int(0.05 * n)), "disguise": ("D_", 3 * w + 2 + n // 10 + 1),
            "tracking": ("T_", 2 * runs + int(0.3 * n)) if cfg.tracking else ("T_", 0),
        }
        pace, source = self._measured(work_id, cfg.tracking)
        out, total, unknown = [], 0.0, False
        for i, (stage, (prefix, calls)) in enumerate(plan.items()):
            part = share if stage != "cast" or trial else 1.0     # the people are looked for in the whole book
            if i < first or not calls:
                out.append({"stage": stage, "calls": 0, "seconds": 0 if calls else None, "basis": None})
                continue
            if stage in pace:
                sec, basis = pace[stage]["sec"] * n * part, source
                calls = max(1, round(pace[stage]["calls"] * n * part))
            else:
                per = None
                for pf in prefix.split(","):
                    per = per or self.repo.mean_call_seconds(pf)
                calls = max(1, round(calls * part))
                basis = "measured" if per else None
                sec = per * calls if per else None
                if sec is None and stage in EVAL_SEC_PER_QUOTE:
                    sec, basis = EVAL_SEC_PER_QUOTE[stage] * n * part, "evaluation_2026-12-18"
                if sec is None:
                    unknown = True
            total += sec or 0
            out.append({"stage": stage, "calls": calls, "seconds": None if sec is None else round(sec), "basis": basis})
        return {"quotes": n, "chunks": k, "tracking": cfg.tracking, "stages": out,
                "calls": sum(s["calls"] for s in out), "seconds": None if unknown else round(total),
                "note": "seconds are shown only where a measurement exists"}

    # ------------------------------------------------------------ reading
    def _state(self, work_id):
        utts, doc = self._doc(work_id)
        chars = {c["id"]: c for c in self.repo.characters(work_id)}
        labels = self.repo.labels(work_id)
        order = {u["id"]: i for i, u in enumerate(utts)}
        return utts, doc, chars, labels, order

    @staticmethod
    def _ref(chars, cid):
        if cid in SPECIAL:
            return {"id": cid, "name": {"_unknown": "不明", "_multi": "大勢", "_none": "台詞でない"}[cid]}
        c = chars.get(voice.resolve_id(chars, cid)) if cid else None
        return {"id": c["id"], "name": c["name"]} if c else None

    def chapter_names(self, work_id, index):
        utts, _, chars, labels, _ = self._state(work_id)
        ids = {u["id"] for u in utts if u["chapter"] == index}
        return {lb["utt_id"]: (ref["name"] if lb["speaker"] not in ("_unknown", "_none") else None)
                for lb in labels if lb["utt_id"] in ids and (ref := self._ref(chars, lb["speaker"]))}

    def _line(self, u, lb, chars, order):
        return {"utt_id": u["id"], "qid": lb["qid"], "idx": lb["idx"], "chapter": u["chapter"], "text": u["text"],
                "speaker": self._ref(chars, lb["speaker"]), "persona": self._ref(chars, lb.get("persona")),
                "reveal_utt": lb.get("reveal_utt"), "confidence": lb["conf"], "source": lb["source"], "human": lb["human"],
                "needs_attention": lb["attention"], "suspect_from": lb.get("suspect_from"), "evidence": lb["evidence"],
                "cv_ids": lb.get("cv_ids", []), "voice_subject": voice.subject(lb, chars, order)}

    def lines(self, work_id, *, quote_utt=None, chapter=None, attention=None, speaker=None, human=None, offset=0, limit=200) -> dict:
        utts, doc, chars, labels, order = self._state(work_id)
        quote = doc.by_utt.get(quote_utt)
        if quote_utt is not None and quote is None:
            raise SpeakerError("not_a_line", status=404)
        by = {u["id"]: u for u in utts}
        out = []
        for lb in labels:
            if quote and lb["utt_id"] not in quote.utt_ids:
                continue
            u = by.get(lb["utt_id"])
            if u is None:
                continue
            if chapter is not None and u["chapter"] != chapter:
                continue
            if attention is not None and bool(lb["attention"]) != attention:
                continue
            if human is not None and lb["human"] != human:
                continue
            if speaker and voice.resolve_id(chars, lb["speaker"]) != speaker:
                continue
            out.append((lb, u))
        total = len(out)
        page = out[max(0, offset):max(0, offset) + max(1, min(limit, 1000))]
        return {"total": total, "quotes": len({lb["qid"] for lb, _u in out}), "offset": offset,
                "lines": [self._line(u, lb, chars, order) for lb, u in page]}

    def attention(self, work_id, limit=200) -> dict:
        """Lines that need a person, lowest confidence first (unknown first of all)."""
        utts, doc, chars, labels, order = self._state(work_id)
        by = {u["id"]: u for u in utts}
        rows = [lb for lb in labels if lb["attention"] and not lb["human"] and lb["utt_id"] in by]
        rows.sort(key=lambda lb: (lb["speaker"] != "_unknown", lb["conf"], lb["idx"]))
        return {"total": len(rows), "quotes": len({lb["qid"] for lb in rows}),
                "ensembles": len({lb["qid"] for lb in rows if lb["speaker"] == "_multi"}),
                "lines": [self._line(by[lb["utt_id"]], lb, chars, order) for lb in rows[:max(1, min(limit, 1000))]]}

    nearby_cvs = staticmethod(lambda *args: ([], []))
    valid_ensemble = staticmethod(lambda ids: False)

    def context(self, work_id, utt_id, before=4, after=2) -> list:
        """The text around a quote, narration included, in reading order: `before` utterances ahead and `after` behind
        (a quote cut into pieces counts its pieces; it is shown once). Same chapter only, headings left out. Used to
        decide who speaks without opening the book."""
        utts, doc, chars, labels, order = self._state(work_id)
        q = doc.by_utt.get(utt_id)
        if q is None:
            raise SpeakerError("not_a_line", "this utterance is narration", status=404)
        first, last = order[q.utt_ids[0]], order[q.utt_ids[-1]]
        nearby, uncast = self.nearby_cvs(work_id, utts, chars, labels, order, q)
        by_utt = {lb["utt_id"]: lb for lb in labels}
        out = []
        for u in utts[max(0, first - before):last + after + 1]:
            if u["kind"] == "heading" or u["chapter"] != utts[first]["chapter"]:
                continue
            own = doc.by_utt.get(u["id"])
            if own is None:
                out.append({"kind": "narration", "text": u["text"]})
                continue
            if own.utt_ids[0] != u["id"]:
                continue
            lb = by_utt.get(u["id"])
            who = None
            if lb and lb["speaker"] not in SPECIAL:
                ref = self._ref(chars, lb.get("persona") or lb["speaker"])
                who = ref["name"] if ref else None
            piece = {"kind": "line", "text": own.text, "target": own.qid == q.qid}
            if piece["target"] and nearby:
                piece["nearby"] = nearby
            if piece["target"] and uncast:
                piece["nearby_uncast"] = uncast
            if who:
                piece["speaker"] = who
            out.append(piece)
        return out

    def series_of(self, work_id) -> dict:
        self._work(work_id)
        sid = self.repo.series_of(work_id)
        return {"work_id": work_id, "series_id": sid, "series": self.repo.get_series(sid) if sid else None}

    def characters(self, work_id, include_merged=False) -> dict:
        utts, doc, chars, labels, order = self._state(work_id)
        count, human, attn, personas, attn_q = {}, {}, {}, {}, {}
        for lb in labels:
            cid = voice.resolve_id(chars, lb["speaker"])
            count[cid] = count.get(cid, 0) + 1
            human[cid] = human.get(cid, 0) + (1 if lb["human"] else 0)
            attn[cid] = attn.get(cid, 0) + (1 if lb["attention"] else 0)
            if lb["attention"] and not lb["human"]:
                attn_q.setdefault(cid, set()).add(lb["qid"])
            if lb.get("persona"):
                personas.setdefault(cid, set()).add(voice.resolve_id(chars, lb["persona"]))
        out = []
        for c in chars.values():
            if c.get("merged_into") and not include_merged:
                continue
            kids = [k for k in chars.values() if k.get("merged_into") == c["id"]]
            out.append({"id": c["id"], "name": c["name"], "aliases": c["aliases"], "note": c["note"], "origin": c["origin"],
                        "merged_into": c.get("merged_into"), "voice_policy": c["voice_policy"], "fingerprint": c["fingerprint"],
                        "merged": [{"id": k["id"], "name": k["name"]} for k in kids], "lines": count.get(c["id"], 0),
                        "human_lines": human.get(c["id"], 0), "attention_lines": attn.get(c["id"], 0),
                        "attention_quotes": len(attn_q.get(c["id"], ())),
                        "personas": [self._ref(chars, p) for p in sorted(personas.get(c["id"], ()))]})
        return {"characters": out, "voice_policies": list(voice.POLICIES)}

    # ------------------------------------------------------------ what a change costs
    def _impact(self, work_id, before, after_chars, labels_after=None):
        """Utterances whose reading voice would differ: before/after = {utt_id: subject}."""
        utts = {u["id"]: u for u in self._doc(work_id)[0]}
        changed = [i for i in after_chars if before.get(i) != after_chars[i]]
        chars = sum(len(utts[i]["speak"]) for i in changed if i in utts)
        rate = self.rate_fn(work_id)
        return {"lines": len(changed), "chars": chars, "seconds": round(len(changed) * rate) if rate else None,
                "seconds_basis": "measured per utterance" if rate else None, "utt_ids": changed[:200]}

    def _subjects(self, labels, chars, order):
        return {lb["utt_id"]: tuple(lb.get("cv_ids", [])) or voice.subject(lb, chars, order) for lb in labels}

    # ------------------------------------------------------------ people: edit, merge, split, policy
    def create_character(self, work_id, name, aliases=(), note="") -> dict:
        self._work(work_id)
        chars = self.repo.characters(work_id)
        n = max([int(c["id"][1:]) for c in chars if c["id"][1:].isdigit()] + [0]) + 1
        row = {"id": f"c{n:03d}", "name": name, "aliases": list(aliases), "note": note, "origin": "human"}
        self.repo.save_characters(work_id, [row])
        return self.repo.character(work_id, row["id"])

    def update_character(self, work_id, cid, *, name=None, aliases=None, note=None) -> dict:
        c = self._char(work_id, cid)
        if name is not None:
            c["name"] = name
        if aliases is not None:
            c["aliases"] = list(aliases)
        if note is not None:
            c["note"] = note
        c["origin"] = "human"            # edited by a person: re-analysis keeps it
        self.repo.save_characters(work_id, [c])
        return c

    def _char(self, work_id, cid):
        c = self.repo.character(work_id, cid)
        if c is None:
            raise SpeakerError("unknown_character", status=404)
        return c

    def merge(self, work_id, into, frm, *, dry_run=False) -> dict:
        utts, doc, chars, labels, order = self._state(work_id)
        if into not in chars or frm not in chars:
            raise SpeakerError("unknown_character", status=404)
        if voice.resolve_id(chars, into) == voice.resolve_id(chars, frm) or frm == into:
            raise SpeakerError("already_same", "they are already one person")
        into = voice.resolve_id(chars, into)
        before = self._subjects(labels, chars, order)
        after_chars = {k: dict(v) for k, v in chars.items()}
        after_chars[frm]["merged_into"] = into
        after = self._subjects(labels, after_chars, order)
        impact = self._impact(work_id, before, after)
        if not dry_run:
            c = dict(chars[frm], merged_into=into)
            self.repo.save_characters(work_id, [c])
            self._refresh_fingerprints(work_id)
        return {**impact, "applied": not dry_run}

    def split(self, work_id, cid, *, dry_run=False) -> dict:
        """Undo a merge. Lines of the person it was merged into move back when the name the model wrote is this person's."""
        utts, doc, chars, labels, order = self._state(work_id)
        c = chars.get(cid)
        if c is None:
            raise SpeakerError("unknown_character", status=404)
        if not c.get("merged_into"):
            raise SpeakerError("not_merged", "this person is not merged into another")
        parent = c["merged_into"]
        names = {c["name"], *c["aliases"]}
        moved = [lb for lb in labels if not lb["human"] and lb["speaker"] == parent and lb["surface"] in names]
        before = self._subjects(labels, chars, order)
        chars2 = {k: dict(v) for k, v in chars.items()}
        chars2[cid]["merged_into"] = None
        labels2 = [dict(lb, speaker=cid) if lb in moved else lb for lb in labels]
        after = self._subjects(labels2, chars2, order)
        impact = self._impact(work_id, before, after)
        if not dry_run:
            self.repo.save_characters(work_id, [dict(c, merged_into=None)])
            for lb in moved:
                self.repo.patch_labels(work_id, [lb["utt_id"]], speaker=cid)
            self._refresh_fingerprints(work_id)
        return {**impact, "applied": not dry_run}

    def set_voice_policy(self, work_id, cid, policy, *, dry_run=False) -> dict:
        if policy not in voice.POLICIES:
            raise SpeakerError("invalid_policy")
        utts, doc, chars, labels, order = self._state(work_id)
        if cid not in chars:
            raise SpeakerError("unknown_character", status=404)
        before = self._subjects(labels, chars, order)
        chars2 = {k: dict(v) for k, v in chars.items()}
        chars2[cid]["voice_policy"] = policy
        impact = self._impact(work_id, before, self._subjects(labels, chars2, order))
        if not dry_run:
            self.repo.save_characters(work_id, [dict(chars[cid], voice_policy=policy)])
        return {**impact, "applied": not dry_run}

    def voice_plan(self, work_id) -> dict:
        """Utterances per voice subject (what the casting step will need voices for)."""
        utts, doc, chars, labels, order = self._state(work_id)
        subjects = {}
        for lb in labels:
            s = voice.subject(lb, chars, order)
            subjects[s] = subjects.get(s, 0) + 1
        return {"subjects": [{"id": s, "name": (chars[s]["name"] if s in chars else s), "lines": n} for s, n in
                             sorted(subjects.items(), key=lambda kv: -kv[1])]}

    # ------------------------------------------------------------ fixing one line
    def correct(self, work_id, utt_id, *, speaker, persona="__keep__", cv_ids=None) -> dict:
        """A person decides who speaks the quote that holds `utt_id` (all its pieces). `speaker`: a character id or
        _unknown/_multi/_none. `persona`: the appearance (a character id), None for none, omitted to keep."""
        utts, doc, chars, labels, order = self._state(work_id)
        q = doc.by_utt.get(utt_id)
        if q is None:
            raise SpeakerError("not_a_line", "this utterance is narration", status=404)
        if cv_ids is not None:
            if speaker != "_multi":
                raise SpeakerError("invalid_ensemble", status=422)
            persona = None
        if speaker not in SPECIAL and speaker not in chars:
            raise SpeakerError("unknown_character", status=404)
        if persona not in (None, "__keep__") and persona not in chars:
            raise SpeakerError("unknown_character", status=404)
        speaker = speaker if speaker in SPECIAL else voice.resolve_id(chars, speaker)
        if persona not in (None, "__keep__"):
            persona = voice.resolve_id(chars, persona)
        mine = {lb["utt_id"]: lb for lb in labels if lb["qid"] == q.qid}
        before = self._subjects(labels, chars, order)
        old = next(iter(mine.values()), None)
        new_persona = (old.get("persona") if old else None) if persona == "__keep__" else persona
        if new_persona == speaker:
            new_persona = None
        rows = []
        for uid in q.utt_ids:
            cur = mine.get(uid)
            auto_sp = cur["auto_speaker"] if cur and cur["human"] else (cur["speaker"] if cur else None)
            auto_pe = cur["auto_persona"] if cur and cur["human"] else (cur.get("persona") if cur else None)
            rows.append({"utt_id": uid, "qid": q.qid, "idx": q.idx, "speaker": speaker, "surface": "", "persona": new_persona,
                         "reveal_utt": cur.get("reveal_utt") if cur and new_persona else None, "conf": 1.0, "source": "human",
                         "cv_ids": cv_ids or [], "evidence": [], "attention": None, "suspect_from": None, "human": True,
                         "auto_speaker": auto_sp, "auto_persona": auto_pe, "run_id": cur["run_id"] if cur else None})
        with self.ensemble_lock:
            if cv_ids is not None and not self.valid_ensemble(cv_ids):
                raise SpeakerError("invalid_ensemble", status=422)
            self.repo.save_labels(work_id, rows)
        self.repo.add_correction(work_id, q.utt_ids[0], old["speaker"] if old else None, speaker,
                                 old.get("persona") if old else None, new_persona, q.text)
        labels2 = self.repo.labels(work_id)
        after = self._subjects(labels2, chars, order)
        impact = self._impact(work_id, before, {i: after[i] for i in q.utt_ids if i in after})
        # Only a changed speaker casts doubt on the lines around it. Confirming what the analysis said (or choosing the
        # same person again) tells nothing new about the neighbours; marking them anyway made every fix add work.
        changed = old is None or voice.resolve_id(chars, old["speaker"]) != speaker
        suspects = self._mark_suspects(work_id, doc, chars, labels2, q, {old["speaker"] if old else None, speaker}, utt_id) if changed else []
        self._refresh_fingerprints(work_id)
        line = next(lb for lb in self.repo.labels(work_id) if lb["utt_id"] == utt_id)
        by = {u["id"]: u for u in utts}
        asked = set(suspects)
        return {"line": self._line(by[utt_id], line, chars, order), "rebuild": impact, "suspects": suspects,
                "suspect_quotes": len({lb["qid"] for lb in labels2 if lb["utt_id"] in asked})}

    def _mark_suspects(self, work_id, doc, chars, labels, q, speakers, utt_id) -> list:
        """Neighbours (the same exchange, or +-3 quotes) that an analysis gave to one of the two people involved become
        candidates for attention. Nothing about them is changed except the mark."""
        eff = {voice.resolve_id(chars, s) for s in speakers if s}
        runs = {x.qid for r in D.find_runs(doc, 2) if q.qid in {m.qid for m in r} for x in r}
        near = {x.qid for x in doc.quotes if abs(x.idx - q.idx) <= NEIGHBOURS} | runs
        near.discard(q.qid)
        picked = [lb for lb in labels if lb["qid"] in near and not lb["human"] and voice.resolve_id(chars, lb["speaker"]) in eff]
        self.repo.patch_labels(work_id, [lb["utt_id"] for lb in picked], suspect_from=utt_id)
        for lb in picked:
            if not lb["attention"]:
                self.repo.patch_labels(work_id, [lb["utt_id"]], attention="neighbor_of_correction")
        return [lb["utt_id"] for lb in picked]

    def revert(self, work_id, utt_id) -> dict:
        """Give the line back to the analysis (what it said before a person changed it)."""
        utts, doc, chars, labels, order = self._state(work_id)
        q = doc.by_utt.get(utt_id)
        mine = [lb for lb in labels if q and lb["qid"] == q.qid]
        if not mine or not mine[0]["human"]:
            raise SpeakerError("not_corrected", "this line was not fixed by a person", status=409)
        before = self._subjects(labels, chars, order)
        for lb in mine:
            sp = lb["auto_speaker"] or "_unknown"
            self.repo.patch_labels(work_id, [lb["utt_id"]], speaker=sp, persona=lb["auto_persona"], human=0, source="analysis",
                                   conf=0.0 if sp == "_unknown" else min(lb["conf"], 0.5),
                                   attention="unknown" if sp == "_unknown" else "low_confidence")
        self.repo.add_correction(work_id, q.utt_ids[0], mine[0]["speaker"], mine[0]["auto_speaker"], mine[0].get("persona"),
                                 mine[0]["auto_persona"], q.text)
        after = self._subjects(self.repo.labels(work_id), chars, order)
        self._refresh_fingerprints(work_id)
        return {"rebuild": self._impact(work_id, before, {i: after[i] for i in q.utt_ids if i in after})}

    # ------------------------------------------------------------ fingerprints follow the labels
    def _refresh_fingerprints(self, work_id):
        utts, doc, chars, labels, order = self._state(work_id)
        auto, hum = {}, {}
        for lb in labels:
            q = doc.by_qid.get(lb["qid"])
            if q is None or lb["utt_id"] != q.utt_ids[0] or lb["speaker"] in SPECIAL:
                continue
            cid = voice.resolve_id(chars, lb["speaker"])
            if lb["human"]:
                hum.setdefault(cid, []).append(q.text)
            elif lb["conf"] >= C.FP_MIN_CONF:
                auto.setdefault(cid, []).append(q.text)
        changed, people = [], {cid: c for cid, c in chars.items() if not c.get("merged_into")}
        name = {cid: c["name"] for cid, c in people.items()}
        fps = C.fingerprints(list(people.values()), *({name[i]: t for i, t in x.items() if i in name} for x in (auto, hum)))
        for cid, c in people.items():
            fp = fps.get(c["name"])
            if fp != c.get("fingerprint") and (fp or hum.get(cid)):
                changed.append(dict(c, fingerprint=fp))
        if changed:
            self.repo.save_characters(work_id, changed)

    # ------------------------------------------------------------ series ledger
    def create_series(self, title, author="") -> dict:
        return self.repo.create_series(title, author)

    def list_series(self) -> list:
        return self.repo.list_series()

    def set_series(self, work_id, series_id) -> dict:
        self._work(work_id)
        if series_id and self.repo.get_series(series_id) is None:
            raise SpeakerError("unknown_series", status=404)
        self.repo.set_work_series(work_id, series_id)
        return {"work_id": work_id, "series_id": series_id}

    def ledger(self, series_id) -> dict:
        if self.repo.get_series(series_id) is None:
            raise SpeakerError("unknown_series", status=404)
        return {"series": self.repo.get_series(series_id), "characters": self.repo.ledger(series_id)}

    def _sync_ledger(self, work_id):
        """After a finished run: people, aliases, disguises, speaking style and what people fixed go to the series
        ledger, so the next volume starts from them."""
        sid = self.repo.series_of(work_id)
        if not sid:
            return
        self.sync_ledger(work_id, sid)

    def sync_ledger(self, work_id, sid=None) -> dict:
        sid = sid or self.repo.series_of(work_id)
        if not sid:
            raise SpeakerError("no_series", "this work is not in a series")
        utts, doc, chars, labels, order = self._state(work_id)
        have = {e["name"]: e for e in self.repo.ledger(sid)}
        n_lines = {}
        personas = {}
        for lb in labels:
            cid = voice.resolve_id(chars, lb["speaker"])
            n_lines[cid] = n_lines.get(cid, 0) + 1
            if lb.get("persona"):
                personas.setdefault(cid, set()).add(chars[voice.resolve_id(chars, lb["persona"])]["name"])
        fixes = {}
        for cr in self.repo.corrections(work_id):
            cid = voice.resolve_id(chars, cr["new_speaker"])
            fixes.setdefault(cid, []).append({"work_id": work_id, "utt_id": cr["utt_id"], "text": cr["text"],
                                              "from": (chars.get(voice.resolve_id(chars, cr["old_speaker"]), {}) or {}).get("name"),
                                              "to": (chars.get(cid) or {}).get("name"), "at": cr["at"]})
        out = []
        for cid, c in chars.items():
            if c.get("merged_into") or (not n_lines.get(cid) and c["origin"] == "auto"):
                continue
            e = have.get(c["name"], {"name": c["name"], "aliases": [], "personas": [], "history": [], "corrections": 0})
            members = [k for k in chars.values() if k.get("merged_into") == cid]
            al = sorted(set(e["aliases"]) | set(c["aliases"]) | {m["name"] for m in members} | {a for m in members for a in m["aliases"]})
            hist = [h for h in e["history"] if h.get("work_id") != work_id] + fixes.get(cid, [])
            out.append({"name": c["name"], "aliases": [a for a in al if a != c["name"]], "note": c["note"] or e.get("note", ""),
                        "fingerprint": c["fingerprint"] or e.get("fingerprint"), "voice_policy": c["voice_policy"],
                        "personas": sorted(set(e["personas"]) | personas.get(cid, set())), "history": hist,
                        "corrections": len(hist)})
        self.repo.save_ledger(sid, out)
        return {"series_id": sid, "characters": len(out)}
