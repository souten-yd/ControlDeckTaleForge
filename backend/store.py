"""SQLite store (SQLAlchemy Core, parameterised). Every query is scoped by owner."""
import json
from pathlib import Path
import time
import uuid

import sqlalchemy as sa

meta = sa.MetaData()

works = sa.Table(
    "works", meta,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("owner", sa.String, nullable=False),
    sa.Column("title", sa.String, nullable=False),
    sa.Column("classification", sa.String, nullable=False),  # always local_only for now
    sa.Column("created", sa.Float, nullable=False),
)

jobs = sa.Table(
    "jobs", meta,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("owner", sa.String, nullable=False),
    sa.Column("work_id", sa.String, sa.ForeignKey("works.id"), nullable=False),
    sa.Column("parent_id", sa.String, sa.ForeignKey("jobs.id")),
    sa.Column("kind", sa.String, nullable=False),            # book | chapter | batch
    sa.Column("state", sa.String, nullable=False),
    sa.Column("operation_key", sa.String, nullable=False),   # idempotency within an owner
    sa.Column("input_rev", sa.String, nullable=False),       # digest of the inputs this job read
    sa.Column("external_job_id", sa.String),                 # accepted remote job; never resent
    sa.Column("done", sa.Integer, nullable=False, default=0),
    sa.Column("total", sa.Integer, nullable=False, default=0),
    sa.Column("wait_reason", sa.String),
    sa.Column("error", sa.String),
    sa.Column("created", sa.Float, nullable=False),
    sa.Column("updated", sa.Float, nullable=False),
    sa.UniqueConstraint("owner", "operation_key"),
)


books = sa.Table(
    "books", meta,
    sa.Column("work_id", sa.String, sa.ForeignKey("works.id"), primary_key=True),
    sa.Column("owner", sa.String, nullable=False),
    sa.Column("body", sa.Text, nullable=False),  # import result as JSON (text, ruby, chapters, reading_entries)
)

prefs = sa.Table(
    "prefs", meta,
    sa.Column("owner", sa.String, primary_key=True),
    sa.Column("scope", sa.String, primary_key=True),  # "ui" or "work:<id>"
    sa.Column("body", sa.Text, nullable=False),
)

# An import is a job of its own: the uploaded bytes are kept until the book is read, so a closed page (or a restart)
# does not lose it. `work_id` is set when it is done.
imports = sa.Table(
    "imports", meta,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("owner", sa.String, nullable=False),
    sa.Column("name", sa.String, nullable=False),
    sa.Column("state", sa.String, nullable=False),          # running | done | failed
    sa.Column("work_id", sa.String),
    sa.Column("error", sa.String),
    sa.Column("created", sa.Float, nullable=False),
    sa.Column("updated", sa.Float, nullable=False),
)

# The production flow (backend/flow.py): the last run asked for a book. One row per book; what the run made is kept
# elsewhere (labels, voices, audio), so forgetting a row loses nothing.
flow_runs = sa.Table(
    "flow_runs", meta,
    sa.Column("owner", sa.String, primary_key=True),
    sa.Column("work_id", sa.String, primary_key=True),
    sa.Column("id", sa.String, nullable=False),
    sa.Column("state", sa.String, nullable=False),          # queued | running | stopping | paused | failed | done
    sa.Column("range", sa.Text, nullable=False),            # JSON: the FlowRange asked for (kept for "continue")
    sa.Column("step", sa.String),                           # the step it is at, or stopped at
    sa.Column("error", sa.String),
    sa.Column("detail", sa.Text, nullable=False),           # JSON: what a redo has already done, so going on does not do it twice
    sa.Column("created", sa.Float, nullable=False),
    sa.Column("updated", sa.Float, nullable=False),
    sa.Column("started", sa.Float),                         # when it first got its turn; null while it has only waited
)

BOOK_KEYS = ("text", "ruby", "chapters", "reading_entries")
# Kept when present: what the workspace needs to show and resolve "needs attention" marks.
BOOK_OPTIONAL = ("warnings", "chapters_need_review", "format", "source_sha256", "resolved", "reading_dict", "utterance_sections")


class Store:
    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.engine = sa.create_engine(f"sqlite:///{path}", future=True)
        from .speakers import tables as _speaker_tables  # noqa: F401  (registers the speaker tables on `meta`)
        meta.create_all(self.engine)

    def create_work(self, owner: str, title: str) -> dict:
        row = {"id": uuid.uuid4().hex, "owner": owner, "title": title,
               "classification": "local_only", "created": time.time()}
        with self.engine.begin() as c:
            c.execute(sa.insert(works).values(**row))
        return row

    def list_works(self, owner: str) -> list[dict]:
        with self.engine.connect() as c:
            rows = c.execute(sa.select(works).where(works.c.owner == owner)
                             .order_by(works.c.created)).mappings().all()
        return [dict(r) for r in rows]

    def get_work(self, owner: str, work_id: str) -> dict | None:
        with self.engine.connect() as c:
            r = c.execute(sa.select(works).where(works.c.owner == owner,
                                                 works.c.id == work_id)).mappings().first()
        return dict(r) if r else None

    def save_book(self, owner: str, work_id: str, result: dict) -> None:
        if self.get_work(owner, work_id) is None:
            raise KeyError("unknown work")
        body = json.dumps({**{k: result[k] for k in BOOK_KEYS},
                           **{k: result[k] for k in BOOK_OPTIONAL if k in result}}, ensure_ascii=False)
        with self.engine.begin() as c:
            c.execute(sa.delete(books).where(books.c.work_id == work_id, books.c.owner == owner))
            c.execute(sa.insert(books).values(work_id=work_id, owner=owner, body=body))

    def get_book(self, owner: str, work_id: str) -> dict | None:
        with self.engine.connect() as c:
            r = c.execute(sa.select(books.c.body).where(books.c.owner == owner,
                                                       books.c.work_id == work_id)).first()
        return json.loads(r[0]) if r else None

    def set_title(self, owner: str, work_id: str, title: str) -> None:
        with self.engine.begin() as c:
            c.execute(sa.update(works).where(works.c.owner == owner, works.c.id == work_id).values(title=title))

    def delete_work(self, owner: str, work_id: str) -> bool:
        """Remove a work with its book, jobs and prefs (files are removed by the caller)."""
        if self.get_work(owner, work_id) is None:
            return False
        from .speakers import tables as t
        with self.engine.begin() as c:
            for table in (t.calls, t.characters, t.ensemble, t.labels, t.corrections, t.runs, t.series_works):
                c.execute(sa.delete(table).where(table.c.owner == owner, table.c.work_id == work_id))
            c.execute(sa.delete(flow_runs).where(flow_runs.c.owner == owner, flow_runs.c.work_id == work_id))
            c.execute(sa.delete(prefs).where(prefs.c.owner == owner, prefs.c.scope.in_([f"work:{work_id}", f"listen:{work_id}"])))
            c.execute(sa.delete(books).where(books.c.owner == owner, books.c.work_id == work_id))
            # children before parents (batch -> chapter -> book)
            c.execute(sa.delete(imports).where(imports.c.owner == owner, imports.c.work_id == work_id))
            for kind in ("autocast", "export", "analysis", "batch", "chapter", "book"):
                c.execute(sa.delete(jobs).where(jobs.c.owner == owner, jobs.c.work_id == work_id,
                                                jobs.c.kind == kind))
            c.execute(sa.delete(works).where(works.c.owner == owner, works.c.id == work_id))
        return True

    def get_prefs(self, owner: str, scope: str) -> dict:
        with self.engine.connect() as c:
            r = c.execute(sa.select(prefs.c.body).where(prefs.c.owner == owner, prefs.c.scope == scope)).first()
        return json.loads(r[0]) if r else {}

    def set_prefs(self, owner: str, scope: str, value: dict) -> None:
        body = json.dumps(value, ensure_ascii=False)
        with self.engine.begin() as c:
            c.execute(sa.delete(prefs).where(prefs.c.owner == owner, prefs.c.scope == scope))
            c.execute(sa.insert(prefs).values(owner=owner, scope=scope, body=body))
