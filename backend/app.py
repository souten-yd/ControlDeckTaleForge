"""Resident entry point. HTTP surface is minimal until the import and job pieces land."""
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from . import jobs as jobs_mod
from .config import Settings
from .delegation import Delegation, HostDelegation
from .store import Store

VERSION = "0.0.1"


class WorkIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    rights_confirmed: bool  # the one-time "I may use this book" check


def create_app(settings: Settings, store: Store | None = None,
               delegation: Delegation | None = None) -> FastAPI:
    store = store or Store(settings.db_path)
    delegation = delegation or HostDelegation()
    jobs_mod.recover_after_restart(store)
    app = FastAPI(title="TaleForge", version=VERSION, docs_url=None, redoc_url=None)
    owner = settings.owner

    @app.get("/health")
    def health():
        return {"status": "ok", "version": VERSION}

    @app.get("/", response_class=HTMLResponse)
    def index():
        return "<!doctype html><meta charset=utf-8><title>TaleForge</title><p>TaleForge</p>"

    @app.get("/api/works")
    def list_works():
        return store.list_works(owner)

    @app.post("/api/works", status_code=201)
    def create_work(body: WorkIn):
        if not body.rights_confirmed:
            raise HTTPException(422, "rights_confirmed must be true")
        return store.create_work(owner, body.title)

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str):
        job = jobs_mod.get(store, owner, job_id)
        if job is None:
            raise HTTPException(404, "unknown job")
        return {**job, "children": jobs_mod.children(store, owner, job_id)}

    return app
