"""Resident entry point: the workspace page and its API (import, marks, narration, listening, M4B)."""
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from . import jobs as jobs_mod
from . import ui
from .host import LineKey
from .config import Settings
from .cv import routes as cv_routes
from .cv.auto import AutoCast, make_narrator
from .cv.service import CvError, CvService
from .delegation import Delegation, FakeSonicForge, HostDelegation
from .novel_import import MAX_BYTES
from .speakers import routes as speaker_routes
from .speakers import models as speaker_models
from .speakers.ai import AI, HostAI
from .speakers.service import SpeakerError, SpeakerService
from .store import Store
from .workspace import Workspace, WorkspaceError

VERSION = "0.6.0"
GRACE_SEC = 0.8     # a start request may wait this long for a quick finish; the work never depends on the request


class WorkIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    rights_confirmed: bool  # the one-time "I may use this book" check


class TitleIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)


class AttentionIn(BaseModel):
    id: str = Field(min_length=1, max_length=300)
    reading: str | None = Field(default=None, max_length=100)
    same_kind: bool = False


class NarrationIn(BaseModel):
    voice_id: str | None = Field(default=None, min_length=1, max_length=200)
    use_cast: bool | None = None


class LineEdit(BaseModel):
    chapter: int = Field(ge=0)
    revision: str = Field(max_length=120)
    line: str = Field(max_length=120)
    voice_id: str | None = Field(default=None, max_length=200)
    reset: bool = False


class GenerateIn(BaseModel):
    edit: LineEdit | None = None
    rebuild_line: str | None = Field(default=None, min_length=1, max_length=120)
    scope: str = "first"                       # "first" (default: one chapter) | "all"
    voice_id: str | None = Field(default=None, max_length=200)
    batch_size: int | None = Field(default=None, ge=1, le=50)
    pause_ms: int | None = Field(default=None, ge=0, le=3000)


class ListeningPoint(BaseModel):
    book_end: bool | None = None
    anchor: int = Field(ge=0)
    chapter: int = Field(ge=0)
    offset: float = Field(ge=0, le=86400, allow_inf_nan=False)
    seconds: float = Field(ge=0, le=86400, allow_inf_nan=False)


class ListeningIn(BaseModel):
    position: ListeningPoint | None = None
    marks: list[ListeningPoint] | None = Field(default=None, max_length=200)
    volume: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    speed: float | None = Field(default=None, ge=.5, le=3, allow_inf_nan=False)
    size: int | None = Field(default=None, ge=14, le=36)
    continuous: bool | None = None


class PrefsIn(BaseModel):
    expert: bool | None = None
    locale: str | None = Field(default=None, max_length=5)
    narrator_voice_id: str | None = Field(default=None, max_length=200)
    llm_model: str | None = Field(default=None, max_length=96)   # alias of a local LLM of ControlDeck; "" = the best measured one


def create_app(settings: Settings, store: Store | None = None,
               delegation: Delegation | None = None, ai: AI | None = None) -> FastAPI:
    store = store or Store(settings.db_path)
    delegation = delegation or (FakeSonicForge() if settings.fake_sonic else HostDelegation())
    jobs_mod.recover_after_restart(store)   # running narration / analysis / export jobs become `interrupted` (resumable)
    app = FastAPI(title="TaleForge", version=VERSION, docs_url=None, redoc_url=None)
    owner = settings.owner
    ws = Workspace(settings, store, delegation)
    app.state.workspace = ws
    speakers = SpeakerService(store, owner, ai or HostAI(), rate_fn=ws._rate)
    app.state.speakers = speakers

    line_key = LineKey(lambda auth: ws._open_host_job(None, auth, kind="人物と声の判定の順番待ち"))

    def host_ai(work_id: str, auth: str | None):
        """The speaker run calls the Host's ai.inference with the credential of its own Host Job (the same
        machinery as narration). Without a Host route (tests, fake mode, a direct call) the service's own AI is used."""
        if ai is not None or ws.fake or not auth or not settings.host_url:
            return None

        def factory():
            # The Host Job is opened with the user's request, so a refusal is told at once.
            job = ws._open_host_job(work_id, auth, kind="人物と声の判定")
            return lambda: pick(job), lambda status, error: job.finish(status, error=error)

        def later():
            # Somebody is ahead: no Job of its own until its turn (LineKey).
            authorization, release = line_key.hold(auth)
            opened = []

            def turn():
                opened.append(ws._open_host_job(work_id, authorization(), kind="人物と声の判定", detached=True))
                release()
                return pick(opened[0])

            def finish(status, error):
                release()
                for job in opened:
                    job.finish(status, error=error)
            return turn, finish

        def pick(job):
            # The model the user chose (settings). Read the list once with the job's credential: a model that is gone
            # falls back to the default, one that cannot think is never asked to, a stopped one is woken by the Host.
            choice = ws.llm_choice(job.authorization() if job else None)
            wanted = choice["selected"] or choice["recommended"]
            picked = next((m for m in choice["models"] if m["alias"] == wanted), None)
            alias = wanted if picked or choice["source"] != "host" else ""
            loaded = picked["loaded"] if picked else (any(m["loaded"] for m in choice["models"]) if choice["source"] == "host" else None)
            host = HostAI(settings.host_url, job.authorization, transport=ws._host_transport, model=alias or None,
                          thinking_supported=picked["thinking"] if picked else True,
                          context_tokens=picked["context_tokens"] if picked else None)
            other = speaker_models.second(choice["models"], alias)
            if other:
                host.second = HostAI(settings.host_url, job.authorization, transport=ws._host_transport, model=other["alias"],
                                     thinking_supported=other["thinking"], context_tokens=other["context_tokens"])
            speakers.set_llm(work_id, {"alias": alias, "display_name": picked["display_name"] if picked else "",
                                       "removed": choice["removed"], "thinking": picked["thinking"] if picked else None,
                                       "loaded_at_start": loaded}, host)
            return host
        factory.later = later
        return factory
    speaker_routes.add(app, speakers, host_ai)
    def cast_narrator(target, voice_id):
        try:
            if target == "default":
                ws.set_ui_prefs({"narrator_voice_id": voice_id})
            else:
                ws.set_narration(target, voice_id, None)
        except WorkspaceError as exc:
            return exc.code
        return None

    cv = CvService(settings, store, delegation, speakers, rate_fn=ws._rate, effective_cast=ws.effective_cast, cast_narrator=cast_narrator)
    app.state.cv = cv
    speakers.valid_ensemble = cv.valid_ensemble
    ws.make_narrator_fn = lambda job: make_narrator(cv, cv.session_of(job))
    auto = AutoCast(cv, store, narrator=lambda w: ws.work_prefs(w)["voice_id"] or ws.default_voice(),
                    set_narrator=lambda v: ws.set_ui_prefs({"narrator_voice_id": v}),
                    llm=lambda auth: (lambda c: c["selected"] or c["recommended"])(ws.llm_choice(auth)), busy=ws.busy)
    app.state.autocast = auto
    ws.casting_fn = auto.running

    def nearby_cvs(work_id, utts, chars, labels, order, quote):
        edits = ws.work_prefs(work_id)["edits"]
        overrides = {u["id"]: edit["voice"] for u in utts
                     if edits and (edit := edits.get(ws._span(u))) and edit.get("voice")}
        return cv.nearby_cvs(work_id, utts, chars, labels, order, quote, overrides)

    speakers.nearby_cvs = nearby_cvs
    ws.speaker_names_fn = speakers.chapter_names
    ws.voice_map_fn, ws.cv_voices_fn = cv.voice_map, cv.shelves
    cv_routes.add(app, cv)
    cv_routes.add_auto(app, auto)
    ws.resume_after_restart()               # imports that were being read are read again from the kept file
    page = ui.build_page()

    @app.exception_handler(WorkspaceError)
    async def workspace_error(_request, e: WorkspaceError):
        return JSONResponse({"detail": {"code": e.code, "message": e.message}}, status_code=e.status)

    @app.exception_handler(CvError)
    async def cv_error(_request, e: CvError):
        return JSONResponse({"detail": {"code": e.code, "message": e.message}}, status_code=e.status)

    @app.exception_handler(SpeakerError)
    async def speaker_error(_request, e: SpeakerError):
        return JSONResponse({"detail": {"code": e.code, "message": e.message}}, status_code=e.status)

    def html(view: str) -> HTMLResponse:
        return HTMLResponse(ui.page_for(page, view), headers={"Cache-Control": "no-store"})

    @app.get("/health")
    def health():
        # Host の Add-on 契約 2.0（AddonHealthReport は extra=forbid）: 決まった項目だけを返す。版は setup の detail に載せる
        return {"status": "healthy", "contract_version": "2.0",
                "setup": [{"id": "core", "label": "TaleForge core", "state": "ok", "detail": f"version {VERSION}"}]}

    @app.get("/", response_class=HTMLResponse)
    def index():
        return html("create")

    @app.get("/settings", response_class=HTMLResponse)
    @app.get("/settings/", response_class=HTMLResponse)
    def settings_page():
        return html("settings")

    @app.get("/api/ui/preferences")
    def get_prefs():
        return ws.ui_prefs()

    @app.put("/api/ui/preferences")
    def put_prefs(body: PrefsIn):
        return ws.set_ui_prefs(body.model_dump(exclude_none=True))

    @app.get("/api/llm-models")
    async def llm_models(request: Request):
        # The Host proxy's short-lived token reads the list (ai.inference); it is not stored or logged.
        auth = request.headers.get("authorization") if request.headers.get("x-control-deck-addon-id") == "tale-forge" else None
        return await run_in_threadpool(lambda: ws.llm_choice(auth))

    @app.get("/api/voices")
    def voices():
        return ws.voices()

    @app.get("/api/works")
    def list_works():
        return [{**w, "speakers": speakers.overview(w["id"])} for w in ws.list()]

    @app.post("/api/works", status_code=201)
    def create_work(body: WorkIn):
        if not body.rights_confirmed:
            raise HTTPException(422, "rights_confirmed must be true")
        return store.create_work(owner, body.title)

    @app.put("/api/works/import", status_code=201)
    async def import_work(request: Request, name: str, rights_confirmed: bool = False):
        """The file is the raw request body (no multipart parser needed); `name` carries the suffix."""
        if not rights_confirmed:
            raise WorkspaceError("rights_required")
        chunks, size = [], 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > MAX_BYTES:
                raise WorkspaceError("too_large", status=413)
            chunks.append(chunk)
        # The request only hands the file over: reading it is a job of the server (a closed page loses nothing).
        # A short book is usually read within the grace and answered as before; otherwise 202 and the import's state.
        def begin():
            started = ws.start_import(name[:300], b"".join(chunks), True)
            st = ws.wait_import(started["id"], GRACE_SEC)
            if st["state"] == "failed":
                ws.dismiss_import(st["id"])
                raise WorkspaceError(st["error"]["code"])
            return ({**ws.detail(st["work_id"]), "speakers": speakers.overview(st["work_id"])}, 201) if st["state"] == "done" \
                else ({"import": st}, 202)
        out, status = await run_in_threadpool(begin)
        return JSONResponse(out, status_code=status)

    @app.get("/api/imports")
    def list_imports():
        return {"imports": ws.imports()}

    @app.get("/api/imports/{import_id}")
    def get_import(import_id: str):
        return ws.import_status(import_id)

    @app.delete("/api/imports/{import_id}")
    def dismiss_import(import_id: str):
        return ws.dismiss_import(import_id)

    @app.get("/api/activity")
    def activity():
        """Everything that is going on or waiting for the user, wherever the screen is: imports, narration, speaker
        analysis, M4B, voices being made. Read-only and built from the server's own state."""
        items = ws.activity_items()
        for w in store.list_works(owner):
            if store.get_book(owner, w["id"]) is None:
                continue
            st = speakers.brief(w["id"])
            if st:
                items.append({"kind": "analysis", "id": f"analysis-{w['id']}", "work_id": w["id"], "title": w["title"], **st})
            st = auto.activity(w["id"])
            if st:
                items.append({"kind": "autocast", "id": f"autocast-{w['id']}", "work_id": w["id"], "title": w["title"], **st})
        items.sort(key=lambda i: i.get("ahead") or 0)     # the books in the line, in the order they will be read
        items += cv.activity_items()
        return {"items": items, "running": sum(1 for i in items if i["state"] in ("running", "queued")),
                "attention": sum(1 for i in items if i["state"] in ("failed", "waiting_choice"))}

    @app.get("/api/works/{work_id}")
    def get_work(work_id: str):
        return {**ws.detail(work_id), "speakers": speakers.overview(work_id)}

    @app.put("/api/works/{work_id}/title")
    def rename_work(work_id: str, body: TitleIn):
        return ws.rename_work(work_id, body.title)

    @app.delete("/api/works/{work_id}")
    def delete_work(work_id: str):
        if speakers.position(work_id):      # waiting in the line for its speaker analysis: it leaves first
            speakers.stop(work_id)
        ws.delete_work(work_id)
        cv.forget_work(work_id)
        return {"deleted": work_id}

    @app.post("/api/works/{work_id}/attention")
    def resolve_attention(work_id: str, body: AttentionIn):
        return ws.resolve_attention(work_id, body.id, reading=body.reading, same_kind=body.same_kind)

    @app.put("/api/works/{work_id}/chapters/{index}")
    def rename_chapter(work_id: str, index: int, body: TitleIn):
        return ws.rename_chapter(work_id, index, body.title)

    @app.post("/api/works/{work_id}/chapters/{index}/merge")
    def merge_chapter(work_id: str, index: int):
        return ws.merge_chapter(work_id, index)

    @app.put("/api/works/{work_id}/narration")
    def narration(work_id: str, body: NarrationIn):
        return ws.set_narration(work_id, body.voice_id, body.use_cast)

    @app.post("/api/works/{work_id}/generate")
    def generate_work(work_id: str, body: GenerateIn, request: Request):
        # The Host proxy puts a short-lived service token on every request it forwards. It is used only to
        # open the Host Job for this run (never stored, never logged).
        auth = request.headers.get("authorization")
        if request.headers.get("x-control-deck-addon-id") != "tale-forge":
            auth = None
        if body.rebuild_line is not None:
            if body.edit or body.scope != "chapter":
                raise WorkspaceError("invalid_request")
            return ws.start(work_id, "chapter", rebuild_line=body.rebuild_line, host_auth=auth)
        if body.edit:
            return ws.start(work_id, "chapter", edit=body.edit.model_dump(), host_auth=auth)
        return ws.start(work_id, body.scope, voice_id=body.voice_id, batch_size=body.batch_size,
                        pause_ms=body.pause_ms, host_auth=auth)

    @app.post("/api/works/{work_id}/stop")
    def stop_work(work_id: str):
        return ws.stop(work_id)

    @app.put("/api/works/{work_id}/listening")
    def listening(work_id: str, body: ListeningIn):
        return ws.save_listening(work_id, body.model_dump(exclude_none=True))

    @app.get("/api/works/{work_id}/chapters/{index}/script")
    def chapter_script(work_id: str, index: int):
        return JSONResponse(ws.script(work_id, index), headers={"Cache-Control": "private, no-store"})

    @app.get("/api/works/{work_id}/chapters/{index}/audio")
    def chapter_audio(work_id: str, index: int, rev: str | None = None):
        path = ws.chapter_audio(work_id, index)
        if rev is not None and rev != path.stem:
            raise WorkspaceError("cast_conflict", status=409)
        return FileResponse(path, media_type="audio/wav",
                            headers={"Cache-Control": "private, no-store"})

    @app.post("/api/works/{work_id}/m4b")
    def start_m4b(work_id: str):
        return {**ws.start_m4b(work_id), "speakers": speakers.overview(work_id)}

    @app.get("/api/works/{work_id}/m4b")
    def m4b(work_id: str):
        path, title = ws.m4b(work_id)
        return FileResponse(path, media_type="audio/mp4", headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": f"attachment; filename=\"audiobook.m4b\"; filename*=UTF-8''{quote(title)}.m4b"})

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str):
        job = jobs_mod.get(store, owner, job_id)
        if job is None:
            raise HTTPException(404, "unknown job")
        return {**job, "children": jobs_mod.children(store, owner, job_id)}

    return app
