"""Durable job tree: book -> chapter -> batch (a batch is one generate.batch call, <= 50 items).

Rules (docs/01 "Durable work"): an accepted external job id is stored once and never
resent; results are saved as they arrive; resuming only skips what is already done.
"""
import time
import uuid

import sqlalchemy as sa

from .store import Store, jobs

KINDS = ("book", "chapter", "batch", "analysis", "export", "autocast")   # export: the M4B of the finished chapters
NARRATION = frozenset({"book", "chapter", "batch"})   # the tree of one narration run
TERMINAL = frozenset({"succeeded", "failed", "cancelled"})
ALLOWED = {
    "queued": {"running", "cancelled"},
    "running": {"waiting", "succeeded", "failed", "cancelled", "interrupted"},
    "waiting": {"running", "cancelled", "failed"},   # waiting = Host lease / queue wait
    "interrupted": {"queued", "failed", "cancelled"},  # after a restart, before reconciliation
    "failed": {"queued"},                              # explicit retry of a failed batch only
}


class JobError(Exception):
    pass


def create(store: Store, owner: str, work_id: str, kind: str, operation_key: str,
           input_rev: str, parent_id: str | None = None, total: int = 0) -> dict:
    """Idempotent: the same (owner, operation_key) returns the existing job."""
    if kind not in KINDS:
        raise JobError("unknown job kind")
    if store.get_work(owner, work_id) is None:
        raise JobError("unknown work")
    now = time.time()
    with store.engine.begin() as c:
        old = c.execute(sa.select(jobs).where(jobs.c.owner == owner,
                                              jobs.c.operation_key == operation_key)).mappings().first()
        if old:
            return dict(old)
        if parent_id is not None and c.execute(sa.select(jobs.c.id).where(
                jobs.c.owner == owner, jobs.c.id == parent_id)).first() is None:
            raise JobError("unknown parent job")
        row = {"id": uuid.uuid4().hex, "owner": owner, "work_id": work_id, "parent_id": parent_id,
               "kind": kind, "state": "queued", "operation_key": operation_key,
               "input_rev": input_rev, "done": 0, "total": total, "created": now, "updated": now}
        c.execute(sa.insert(jobs).values(**row))
    return row


def get(store: Store, owner: str, job_id: str) -> dict | None:
    with store.engine.connect() as c:
        r = c.execute(sa.select(jobs).where(jobs.c.owner == owner, jobs.c.id == job_id)).mappings().first()
    return dict(r) if r else None


def children(store: Store, owner: str, job_id: str) -> list[dict]:
    with store.engine.connect() as c:
        rows = c.execute(sa.select(jobs).where(jobs.c.owner == owner, jobs.c.parent_id == job_id)
                         .order_by(jobs.c.created)).mappings().all()
    return [dict(r) for r in rows]


def for_work(store: Store, owner: str, work_id: str, kind: str | None = None) -> list[dict]:
    """All jobs of one work (optionally one kind), oldest update first."""
    q = sa.select(jobs).where(jobs.c.owner == owner, jobs.c.work_id == work_id)
    if kind:
        q = q.where(jobs.c.kind == kind)
    with store.engine.connect() as c:
        return [dict(r) for r in c.execute(q.order_by(jobs.c.updated)).mappings().all()]


def transition(store: Store, owner: str, job_id: str, state: str, *, wait_reason: str | None = None,
               error: str | None = None, done: int | None = None) -> dict:
    with store.engine.begin() as c:
        cur = c.execute(sa.select(jobs).where(jobs.c.owner == owner, jobs.c.id == job_id)).mappings().first()
        if cur is None:
            raise JobError("unknown job")
        if state not in ALLOWED.get(cur["state"], ()):
            raise JobError(f"cannot move {cur['state']} -> {state}")
        values = {"state": state, "updated": time.time(),
                  "wait_reason": wait_reason if state == "waiting" else None,
                  "error": error if state == "failed" else None}
        if done is not None:
            values["done"] = done
        c.execute(sa.update(jobs).where(jobs.c.id == job_id).values(**values))
    return get(store, owner, job_id)


def record_external(store: Store, owner: str, job_id: str, external_id: str) -> None:
    """Remember the remote job that accepted this work. Set once; a different id is refused."""
    with store.engine.begin() as c:
        cur = c.execute(sa.select(jobs.c.external_job_id).where(
            jobs.c.owner == owner, jobs.c.id == job_id)).first()
        if cur is None:
            raise JobError("unknown job")
        if cur[0] not in (None, external_id):
            raise JobError("external job id already recorded")
        c.execute(sa.update(jobs).where(jobs.c.id == job_id).values(external_job_id=external_id,
                                                                    updated=time.time()))


def recover_after_restart(store: Store) -> int:
    """Running/waiting jobs have lost their worker: mark interrupted for reconciliation."""
    with store.engine.begin() as c:
        r = c.execute(sa.update(jobs).where(jobs.c.state.in_(("running", "waiting")))
                      .values(state="interrupted", updated=time.time(), wait_reason=None))
    return r.rowcount
