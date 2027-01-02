"""Database access of speaker analysis (SQLAlchemy Core, parameterised, scoped by owner)."""
import json
import time
import uuid

import sqlalchemy as sa

from ..store import Store
from . import tables as t


def _j(v):
    return json.dumps(v, ensure_ascii=False)


def _load(v, default):
    return json.loads(v) if v else default


class Repo:
    def __init__(self, store: Store, owner: str):
        self.engine, self.owner = store.engine, owner
        self._labels: dict[str, tuple] = {}         # work id -> (mark, rows); see `labels`

    # ------------------------------------------------------------ runs and calls
    def create_run(self, work_id, job_id, config, input_rev) -> dict:
        row = {"id": uuid.uuid4().hex, "owner": self.owner, "work_id": work_id, "job_id": job_id,
               "config": _j(config), "input_rev": input_rev, "stage": "", "summary": None,
               "created": time.time(), "updated": time.time()}
        with self.engine.begin() as c:
            c.execute(sa.insert(t.runs).values(**row))
        return self._run(row)

    @staticmethod
    def _run(r):
        r = dict(r)
        r["config"], r["summary"] = _load(r["config"], {}), _load(r.get("summary"), None)
        return r

    def get_run(self, run_id):
        with self.engine.connect() as c:
            r = c.execute(sa.select(t.runs).where(t.runs.c.owner == self.owner, t.runs.c.id == run_id)).mappings().first()
        return self._run(r) if r else None

    def runs_of(self, work_id):
        with self.engine.connect() as c:
            rows = c.execute(sa.select(t.runs).where(t.runs.c.owner == self.owner, t.runs.c.work_id == work_id)
                             .order_by(t.runs.c.created.desc())).mappings().all()
        return [self._run(r) for r in rows]

    def delete_run(self, run_id):
        """Only for a run that never began (no calls, no labels)."""
        with self.engine.begin() as c:
            c.execute(sa.delete(t.runs).where(t.runs.c.owner == self.owner, t.runs.c.id == run_id))

    def update_run(self, run_id, **values):
        for k in ("summary", "config"):
            if k in values:
                values[k] = _j(values[k])
        with self.engine.begin() as c:
            c.execute(sa.update(t.runs).where(t.runs.c.owner == self.owner, t.runs.c.id == run_id)
                      .values(updated=time.time(), **values))

    def get_call(self, run_id, key):
        with self.engine.connect() as c:
            r = c.execute(sa.select(t.calls.c.response).where(t.calls.c.run_id == run_id, t.calls.c.key == key)).first()
        return r[0] if r else None

    def get_call_of(self, run_ids, key):
        """The newest answer any of these runs (of this owner) kept for the request `key`."""
        with self.engine.connect() as c:
            r = c.execute(sa.select(t.calls.c.response).where(t.calls.c.owner == self.owner, t.calls.c.run_id.in_(list(run_ids)),
                                                              t.calls.c.key == key).order_by(t.calls.c.id.desc()).limit(1)).first()
        return r[0] if r else None

    def put_call(self, owner, work_id, run_id, key, stage, label, response, sec, chars_in, chars_out, thinking, prov):
        with self.engine.begin() as c:
            c.execute(sa.delete(t.calls).where(t.calls.c.run_id == run_id, t.calls.c.key == key))
            c.execute(sa.insert(t.calls).values(owner=owner, work_id=work_id, run_id=run_id, key=key, stage=stage,
                                                label=label[:80], response=response, sec=sec, chars_in=chars_in,
                                                chars_out=chars_out, thinking=int(thinking), provenance=_j(prov),
                                                created=time.time()))

    def call_stats(self, run_id) -> dict:
        """Calls and seconds per stage (only calls that really went to the model are stored)."""
        with self.engine.connect() as c:
            rows = c.execute(sa.select(t.calls.c.stage, sa.func.count(), sa.func.sum(t.calls.c.sec),
                                       sa.func.sum(t.calls.c.chars_in), sa.func.sum(t.calls.c.chars_out),
                                       sa.func.sum(t.calls.c.thinking))
                             .where(t.calls.c.owner == self.owner, t.calls.c.run_id == run_id)
                             .group_by(t.calls.c.stage)).all()
        stages = {s: {"calls": n, "sec": round(sec or 0, 1), "chars_in": ci or 0, "chars_out": co or 0, "thinking_calls": th or 0}
                  for s, n, sec, ci, co, th in rows}
        return {"stages": stages, "calls": sum(v["calls"] for v in stages.values()),
                "sec": round(sum(v["sec"] for v in stages.values()), 1)}

    def finished_runs(self, limit: int = 40) -> list:
        """The owner's runs whose job succeeded, of every book, newest first."""
        from ..store import jobs
        with self.engine.connect() as c:
            rows = c.execute(sa.select(t.runs).join(jobs, jobs.c.id == t.runs.c.job_id)
                             .where(t.runs.c.owner == self.owner, jobs.c.state == "succeeded", t.runs.c.summary.is_not(None))
                             .order_by(t.runs.c.created.desc()).limit(limit)).mappings().all()
        return [self._run(r) for r in rows]

    def call_times(self, run_id) -> list:
        """(stage, end, seconds) of every call of a run that went to the model."""
        with self.engine.connect() as c:
            return [tuple(r) for r in c.execute(sa.select(t.calls.c.stage, t.calls.c.created, t.calls.c.sec).where(
                t.calls.c.owner == self.owner, t.calls.c.run_id == run_id))]

    def mean_call_seconds(self, stage_prefix: str):
        """Mean seconds of the calls this installation really made in stages starting with `stage_prefix`; None if none."""
        with self.engine.connect() as c:
            r = c.execute(sa.select(sa.func.avg(t.calls.c.sec), sa.func.count())
                          .where(t.calls.c.owner == self.owner, t.calls.c.stage.like(stage_prefix + "%"))).first()
        return float(r[0]) if r and r[1] else None

    def provenance_sample(self, run_id):
        with self.engine.connect() as c:
            r = c.execute(sa.select(t.calls.c.provenance).where(t.calls.c.run_id == run_id)
                          .order_by(t.calls.c.id.desc()).limit(1)).first()
        return _load(r[0], None) if r else None

    # ------------------------------------------------------------ characters
    @staticmethod
    def _char(r):
        r = dict(r)
        r["aliases"] = _load(r["aliases"], [])
        r["fingerprint"] = _load(r.get("fingerprint"), None)
        return r

    def characters(self, work_id) -> list[dict]:
        with self.engine.connect() as c:
            rows = c.execute(sa.select(t.characters).where(t.characters.c.owner == self.owner,
                                                           t.characters.c.work_id == work_id)
                             .order_by(t.characters.c.created, t.characters.c.id)).mappings().all()
        return [self._char(r) for r in rows]

    def character(self, work_id, cid):
        return next((c for c in self.characters(work_id) if c["id"] == cid), None)

    def save_characters(self, work_id, chars: list[dict]):
        """Upsert by id."""
        now = time.time()
        with self.engine.begin() as c:
            for ch in chars:
                values = {"owner": self.owner, "work_id": work_id, "id": ch["id"], "name": ch["name"],
                          "aliases": _j(ch.get("aliases", [])), "note": ch.get("note", ""),
                          "fingerprint": _j(ch["fingerprint"]) if ch.get("fingerprint") else None,
                          "voice_policy": ch.get("voice_policy", "identity"), "merged_into": ch.get("merged_into"),
                          "origin": ch.get("origin", "auto"), "created": ch.get("created", now)}
                c.execute(sa.delete(t.characters).where(t.characters.c.work_id == work_id, t.characters.c.id == ch["id"]))
                c.execute(sa.insert(t.characters).values(**values))

    def delete_characters(self, work_id, ids):
        with self.engine.begin() as c:
            for i in ids:
                c.execute(sa.delete(t.characters).where(t.characters.c.owner == self.owner,
                                                        t.characters.c.work_id == work_id, t.characters.c.id == i))

    # ------------------------------------------------------------ labels
    @staticmethod
    def _label(r):
        r = dict(r)
        r["evidence"] = _load(r.get("evidence"), [])
        r["human"] = bool(r["human"])
        # Also surface existing high-confidence crowd predictions without reanalysis.
        if not r["human"] and r["speaker"] == "_multi":
            r["attention"] = "ensemble"
        return r

    def ensembles(self, work_id, conn=None):
        if conn is None:
            with self.engine.connect() as c:
                return self.ensembles(work_id, c)
        out = {}
        e = t.ensemble.c
        for uid, cid in conn.execute(sa.select(e.utt_id, e.cv_id).where(
                e.owner == self.owner, e.work_id == work_id).order_by(e.cv_id)):
            out.setdefault(uid, []).append(cid)
        return out

    def labels_mark(self, work_id, conn=None) -> tuple:
        """Changes whenever a label of this book does: every write stamps `updated` with the time, a removal changes
        the count (as does an ensemble row, which is only written together with its label)."""
        if conn is None:
            with self.engine.connect() as c:
                return self.labels_mark(work_id, c)
        lb, e = t.labels.c, t.ensemble.c
        return (*conn.execute(sa.select(sa.func.count(), sa.func.max(lb.updated)).where(lb.owner == self.owner, lb.work_id == work_id)).one(),
                conn.execute(sa.select(sa.func.count()).where(e.owner == self.owner, e.work_id == work_id)).scalar())

    def labels(self, work_id) -> list[dict]:
        """The rows are the caller's own (copies): the shelf reads them for every book every few seconds, so the
        decoded rows are kept for as long as `labels_mark` says nothing was written."""
        with self.engine.connect() as c:
            mark = self.labels_mark(work_id, c)
            hit = self._labels.get(work_id)
            if hit is None or hit[0] != mark:
                rows = c.execute(sa.select(t.labels).where(t.labels.c.owner == self.owner, t.labels.c.work_id == work_id)
                                 .order_by(t.labels.c.idx, t.labels.c.utt_id)).mappings().all()
                groups = self.ensembles(work_id, c)
                hit = self._labels[work_id] = (mark, [{**self._label(r), "cv_ids": groups.get(r["utt_id"], [])} for r in rows])
        return [{**r, "evidence": list(r["evidence"]), "cv_ids": list(r["cv_ids"])} for r in hit[1]]

    def label(self, work_id, utt_id):
        with self.engine.connect() as c:
            r = c.execute(sa.select(t.labels).where(t.labels.c.owner == self.owner, t.labels.c.work_id == work_id,
                                                    t.labels.c.utt_id == utt_id)).mappings().first()
        return self._label(r) if r else None

    def save_labels(self, work_id, rows: list[dict]):
        """Upsert; a row a person has decided is never replaced by analysis (the caller filters, this guards)."""
        now = time.time()
        with self.engine.begin() as c:
            for r in rows:
                cur = c.execute(sa.select(t.labels.c.human).where(t.labels.c.work_id == work_id,
                                                                  t.labels.c.utt_id == r["utt_id"])).first()
                if cur is not None and cur[0] and not r.get("human"):
                    continue
                v = {"owner": self.owner, "work_id": work_id, "utt_id": r["utt_id"], "qid": r["qid"], "idx": r["idx"],
                     "speaker": r["speaker"], "surface": r.get("surface", ""), "persona": r.get("persona"),
                     "reveal_utt": r.get("reveal_utt"), "conf": r["conf"], "source": r["source"],
                     "evidence": _j(r.get("evidence") or []), "attention": r.get("attention"),
                     "suspect_from": r.get("suspect_from"), "human": int(bool(r.get("human"))),
                     "auto_speaker": r.get("auto_speaker"), "auto_persona": r.get("auto_persona"),
                     "run_id": r.get("run_id"), "updated": now}
                c.execute(sa.delete(t.labels).where(t.labels.c.work_id == work_id, t.labels.c.utt_id == r["utt_id"]))
                c.execute(sa.insert(t.labels).values(**v))
                if r.get("human"):
                    e = t.ensemble.c
                    c.execute(sa.delete(t.ensemble).where(e.owner == self.owner, e.work_id == work_id,
                                                          e.utt_id == r["utt_id"]))
                    for cid in r.get("cv_ids", []):
                        c.execute(sa.insert(t.ensemble).values(owner=self.owner, work_id=work_id,
                                                              utt_id=r["utt_id"], cv_id=cid))

    def patch_labels(self, work_id, utt_ids, **values):
        if not utt_ids:
            return
        with self.engine.begin() as c:
            if values.get("human") == 0:
                e = t.ensemble.c
                c.execute(sa.delete(t.ensemble).where(e.owner == self.owner, e.work_id == work_id,
                                                      e.utt_id.in_(list(utt_ids))))
            c.execute(sa.update(t.labels).where(t.labels.c.owner == self.owner, t.labels.c.work_id == work_id,
                                                t.labels.c.utt_id.in_(list(utt_ids))).values(updated=time.time(), **values))

    def clear_auto_labels(self, work_id, utt_ids=None):
        """`utt_ids`: only these (a run over some chapters leaves every other row as it is)."""
        q = sa.delete(t.labels).where(t.labels.c.owner == self.owner, t.labels.c.work_id == work_id, t.labels.c.human == 0)
        with self.engine.begin() as c:
            if utt_ids is None:
                c.execute(q)
            for i in range(0, len(utt_ids or ()), 500):
                c.execute(q.where(t.labels.c.utt_id.in_(list(utt_ids[i:i + 500]))))

    # ------------------------------------------------------------ corrections
    def add_correction(self, work_id, utt_id, old_speaker, new_speaker, old_persona, new_persona, text):
        with self.engine.begin() as c:
            c.execute(sa.insert(t.corrections).values(owner=self.owner, work_id=work_id, utt_id=utt_id,
                                                      old_speaker=old_speaker, new_speaker=new_speaker,
                                                      old_persona=old_persona, new_persona=new_persona,
                                                      text=text[:40], at=time.time()))

    def corrections(self, work_id) -> list[dict]:
        with self.engine.connect() as c:
            rows = c.execute(sa.select(t.corrections).where(t.corrections.c.owner == self.owner,
                                                            t.corrections.c.work_id == work_id)
                             .order_by(t.corrections.c.id)).mappings().all()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------ series ledger
    def create_series(self, title, author="") -> dict:
        row = {"id": uuid.uuid4().hex, "owner": self.owner, "title": title, "author": author, "created": time.time()}
        with self.engine.begin() as c:
            c.execute(sa.insert(t.series).values(**row))
        return row

    def list_series(self) -> list[dict]:
        with self.engine.connect() as c:
            return [dict(r) for r in c.execute(sa.select(t.series).where(t.series.c.owner == self.owner)
                                               .order_by(t.series.c.created)).mappings().all()]

    def get_series(self, series_id):
        with self.engine.connect() as c:
            r = c.execute(sa.select(t.series).where(t.series.c.owner == self.owner, t.series.c.id == series_id)).mappings().first()
        return dict(r) if r else None

    def set_work_series(self, work_id, series_id):
        with self.engine.begin() as c:
            c.execute(sa.delete(t.series_works).where(t.series_works.c.owner == self.owner, t.series_works.c.work_id == work_id))
            if series_id:
                c.execute(sa.insert(t.series_works).values(owner=self.owner, work_id=work_id, series_id=series_id))

    def series_of(self, work_id):
        with self.engine.connect() as c:
            r = c.execute(sa.select(t.series_works.c.series_id).where(t.series_works.c.owner == self.owner,
                                                                      t.series_works.c.work_id == work_id)).first()
        return r[0] if r else None

    def ledger(self, series_id) -> list[dict]:
        with self.engine.connect() as c:
            rows = c.execute(sa.select(t.series_characters).where(t.series_characters.c.owner == self.owner,
                                                                  t.series_characters.c.series_id == series_id)
                             .order_by(t.series_characters.c.name)).mappings().all()
        out = []
        for r in rows:
            r = dict(r)
            r["aliases"], r["personas"] = _load(r["aliases"], []), _load(r["personas"], [])
            r["fingerprint"], r["history"] = _load(r.get("fingerprint"), None), _load(r["history"], [])
            out.append(r)
        return out

    def save_ledger(self, series_id, entries: list[dict]):
        now = time.time()
        with self.engine.begin() as c:
            for e in entries:
                c.execute(sa.delete(t.series_characters).where(t.series_characters.c.series_id == series_id,
                                                               t.series_characters.c.name == e["name"]))
                c.execute(sa.insert(t.series_characters).values(
                    series_id=series_id, name=e["name"], owner=self.owner, aliases=_j(e.get("aliases", [])),
                    note=e.get("note", ""), fingerprint=_j(e["fingerprint"]) if e.get("fingerprint") else None,
                    voice_policy=e.get("voice_policy", "identity"), personas=_j(e.get("personas", [])),
                    corrections=e.get("corrections", 0), history=_j(e.get("history", [])), updated=now))
