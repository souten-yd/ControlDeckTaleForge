"""HTTP API of the CV studio. Owner-scoped; the Host's short-lived token on a request only opens the Host Job."""
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from .service import REFERENCE_MAX_BYTES, CvError

AUDIO = {"Cache-Control": "private, no-store"}
GRACE_SEC = 0.8     # a start request may wait this long for a quick finish; the work never depends on the request


class DraftIn(BaseModel):
    suggest: bool = False
    method: str = Field(max_length=20)                      # description | reference | existing
    name: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    sample_text: str | None = Field(default=None, max_length=400)
    candidates: int = Field(default=3, ge=1, le=6)
    variation: int = Field(default=0, ge=0, le=9999)        # "make other candidates": other seeds, same caption
    upload_id: str | None = Field(default=None, max_length=64)
    reference_text: str | None = Field(default=None, max_length=1000)
    rights_confirmed: bool = False
    base_voice_id: str | None = Field(default=None, max_length=100)
    context: dict | None = None                              # {for_person: {work_id, id, name, series_id}, replace}
    discard: str | None = Field(default=None, max_length=64)  # the draft this one replaces


class SaveIn(BaseModel):
    narrator: str | None = Field(default=None, max_length=64)
    name: str | None = Field(default=None, max_length=120)
    shelf: str | None = Field(default=None, max_length=20)   # library | series
    series_id: str | None = Field(default=None, max_length=64)
    candidate: int | None = Field(default=None, ge=1, le=6)
    note: str | None = Field(default=None, max_length=400)
    replace: str | None = Field(default=None, max_length=64)  # give this CV the new voice instead of adding one
    assign_to: dict | None = None                             # {work_id, character_id}: cast it once it is saved


class VoiceIn(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=400)
    shelf: str | None = Field(default=None, max_length=20)
    series_id: str | None = Field(default=None, max_length=64)


class PreviewIn(BaseModel):
    text: str = Field(min_length=1, max_length=200)


class AssignIn(BaseModel):
    cv_id: str | None = Field(default=None, max_length=64)   # null: take the voice away
    dry_run: bool = False
    expected_cv_id: str | None = Field(default="__any__", max_length=64)


class AutoIn(BaseModel):
    max_people: int | None = Field(default=None, ge=1, le=40)       # None: as many as the book needs


def host_auth(request: Request) -> str | None:
    return request.headers.get("authorization") if request.headers.get("x-control-deck-addon-id") == "tale-forge" else None


def add(app: FastAPI, cv):
    @app.get("/api/cv/capabilities")
    async def capabilities(request: Request):
        auth = host_auth(request)     # asks the Host once in a while whether a recording can be handed over
        return await run_in_threadpool(lambda: cv.capabilities(auth))

    @app.get("/api/cv/voices")
    def voices():
        return cv.shelves()

    @app.get("/api/cv/voices/{cv_id}")
    def get_voice(cv_id: str):
        return cv.get(cv_id)

    @app.put("/api/cv/voices/{cv_id}")
    def update_voice(cv_id: str, body: VoiceIn):
        return cv.update(cv_id, body.model_dump(exclude_none=True))

    @app.delete("/api/cv/voices/{cv_id}")
    def delete_voice(cv_id: str, dry_run: bool = False):
        return cv.delete(cv_id, dry_run=dry_run)

    @app.get("/api/cv/voices/{cv_id}/sample")
    def sample(cv_id: str):
        return FileResponse(cv.sample(cv_id), media_type="audio/wav", headers=AUDIO)

    @app.post("/api/cv/voices/{cv_id}/preview")
    async def preview(cv_id: str, body: PreviewIn, request: Request):
        auth = host_auth(request)
        def begin():
            cv.preview(cv_id, body.text, auth)
            cv.wait(f"preview:{cv_id}", GRACE_SEC)     # a short line is usually ready at once
            return cv.preview_state(cv_id)
        return await run_in_threadpool(begin)          # {state: running | ready | failed}; the audio is read with GET

    @app.get("/api/cv/voices/{cv_id}/preview/state")
    def preview_state(cv_id: str):
        return cv.preview_state(cv_id)

    @app.get("/api/cv/voices/{cv_id}/preview")
    def preview_audio(cv_id: str):
        return FileResponse(cv.preview_path(cv_id), media_type="audio/wav", headers=AUDIO)

    @app.get("/api/cv/sonic-voices")
    async def sonic_voices(request: Request):
        auth = host_auth(request)
        return await run_in_threadpool(lambda: cv.sonic_voices(auth))

    @app.put("/api/cv/reference", status_code=201)
    async def reference(request: Request, rights_basis: str = "", rights_confirmed: bool = False):
        """The recording is the raw request body. Refused before a byte is read unless the rights are confirmed."""
        if not rights_confirmed:
            raise CvError("voice_rights_required")
        chunks, size = [], 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > REFERENCE_MAX_BYTES:
                raise CvError("reference_too_large", status=413)
            chunks.append(chunk)
        return await run_in_threadpool(lambda: cv.put_reference(b"".join(chunks), rights_basis=rights_basis, rights_confirmed=True))

    @app.post("/api/cv/drafts", status_code=201)
    async def start_draft(body: DraftIn, request: Request):
        auth = host_auth(request)
        return await run_in_threadpool(lambda: cv.start_draft(body.model_dump(exclude_none=True), auth))

    @app.get("/api/cv/drafts")
    def drafts():
        return {"drafts": cv.drafts()}

    @app.get("/api/cv/drafts/{draft_id}")
    def get_draft(draft_id: str):
        return cv.get_draft(draft_id)

    @app.post("/api/cv/drafts/{draft_id}/cancel")
    def cancel_draft(draft_id: str):
        return cv.cancel_draft(draft_id)

    @app.delete("/api/cv/drafts/{draft_id}")
    def discard_draft(draft_id: str):
        return cv.discard_draft(draft_id)

    @app.get("/api/cv/drafts/{draft_id}/candidates/{index}/audio")
    def candidate_audio(draft_id: str, index: int):
        return FileResponse(cv.candidate_audio(draft_id, index), media_type="audio/wav", headers=AUDIO)

    @app.post("/api/cv/drafts/{draft_id}/save", status_code=201)
    async def save_draft(draft_id: str, body: SaveIn, request: Request):
        auth = host_auth(request)
        def begin():
            cv.save_draft(draft_id, body.model_dump(exclude_none=True), auth)
            cv.wait(draft_id, GRACE_SEC)
            draft = cv.get_draft(draft_id)
            # Saved within the grace: the CV rides along (`draft.state` says which). Otherwise the screen reads the draft.
            return ({**cv.get(draft["cv_id"]), "draft": draft} if draft["state"] == "saved" else {"draft": draft}), draft["state"]
        out, state = await run_in_threadpool(begin)
        return JSONResponse(out, status_code=201 if state == "saved" else 202)

    base = "/api/works/{work_id}/speakers"

    @app.get(base + "/cast-voices")
    def cast_voices(work_id: str):
        return cv.cast_voices(work_id)

    @app.get(base + "/cast-voices/history")
    def cast_history(work_id: str):
        return {"history": cv.history(work_id)}

    @app.put(base + "/characters/{cid}/voice")
    def assign(work_id: str, cid: str, body: AssignIn):
        return cv.assign(work_id, cid, body.cv_id, dry_run=body.dry_run, expected=body.expected_cv_id)


def add_auto(app: FastAPI, auto):
    """Auto cast: start (answers at once) -> the server's job -> state. The page only reads."""
    path = "/api/works/{work_id}/autocast"

    @app.get(path)
    def state(work_id: str):
        return auto.status(work_id)

    @app.post(path)
    async def start(work_id: str, request: Request, body: AutoIn | None = None):
        auth, people = host_auth(request), (body or AutoIn()).max_people
        return await run_in_threadpool(lambda: auto.start(work_id, people, auth))

    @app.post(path + "/stop")
    def stop(work_id: str):
        return auto.stop(work_id)
