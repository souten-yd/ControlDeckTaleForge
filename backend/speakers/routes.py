"""HTTP API of speaker analysis (the screen is built separately). All under /api/works/{id}/speakers, owner-scoped."""
from fastapi import FastAPI, Request
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from . import voice


class AnalysisIn(BaseModel):
    tracking: bool | None = None                    # exchange tracking (default off)
    attention_threshold: float | None = Field(default=None, ge=0, le=1)
    parallel: int | None = Field(default=None, ge=1, le=8)
    fresh: bool = False                             # false: continue an unfinished run of the same text


class LineIn(BaseModel):
    work_ids: list[str] = Field(min_length=1, max_length=200)


class CorrectIn(BaseModel):
    cv_ids: list[str] | None = Field(default=None, min_length=2, max_length=8)
    speaker: str = Field(min_length=1, max_length=64)        # character id, or _unknown / _multi / _none
    persona: str | None = Field(default=None, max_length=64)  # appearance (character id) when disguised
    clear_persona: bool = False                              # true: the line is not disguised


class CharacterIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    aliases: list[str] | None = Field(default=None, max_length=100)
    note: str | None = Field(default=None, max_length=400)


class MergeIn(BaseModel):
    into: str = Field(min_length=1, max_length=64)
    frm: str = Field(min_length=1, max_length=64, alias="from")
    dry_run: bool = False


class PolicyIn(BaseModel):
    policy: str = Field(max_length=40)
    dry_run: bool = False


class SeriesIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    author: str = Field(default="", max_length=200)
    work_id: str | None = Field(default=None, max_length=64)   # put this book into the new series (one request, not two)


class WorkSeriesIn(BaseModel):
    series_id: str | None = Field(default=None, max_length=64)


def add(app: FastAPI, sv, host_ai=None):
    """`host_ai(work_id, authorization)` returns an `ai_factory` for SpeakerService.start (None: the service's own AI)."""
    base = "/api/works/{work_id}/speakers"

    @app.get(base + "/analysis")
    def status(work_id: str):
        return sv.status(work_id)

    @app.get(base + "/analysis/estimate")
    def estimate(work_id: str, tracking: bool = False):
        return sv.estimate(work_id, {"tracking": tracking})

    @app.post(base + "/analysis")
    async def start(work_id: str, body: AnalysisIn, request: Request):
        cfg = body.model_dump(exclude_none=True, exclude={"fresh"})
        # The Host proxy's short-lived token opens the Host Job of this run (as for narration); never stored or logged.
        auth = request.headers.get("authorization") if request.headers.get("x-control-deck-addon-id") == "tale-forge" else None
        factory = host_ai(work_id, auth) if host_ai else None
        return await run_in_threadpool(lambda: sv.start(work_id, cfg, body.fresh, ai_factory=factory))

    @app.post("/api/speakers/line")
    async def start_many(body: LineIn, request: Request):
        """Read several books one after another. Each gets its own Host Job from this one request."""
        auth = request.headers.get("authorization") if request.headers.get("x-control-deck-addon-id") == "tale-forge" else None
        return await run_in_threadpool(lambda: sv.start_many(body.work_ids, (lambda w: host_ai(w, auth)) if host_ai else None))

    @app.post(base + "/analysis/stop")
    def stop(work_id: str):
        return sv.stop(work_id)

    @app.get(base + "/lines")
    def lines(work_id: str, quote_utt: str | None = None, chapter: int | None = None, attention: bool | None = None, speaker: str | None = None,
              human: bool | None = None, offset: int = 0, limit: int = 200):
        return sv.lines(work_id, quote_utt=quote_utt, chapter=chapter, attention=attention, speaker=speaker, human=human, offset=offset, limit=limit)

    @app.get(base + "/attention")
    def attention(work_id: str, limit: int = 200):
        return sv.attention(work_id, limit)

    @app.put(base + "/lines/{utt_id}")
    def correct(work_id: str, utt_id: str, body: CorrectIn):
        persona = None if body.clear_persona else (body.persona if body.persona is not None else "__keep__")
        return sv.correct(work_id, utt_id, speaker=body.speaker, persona=persona, cv_ids=body.cv_ids)

    @app.delete(base + "/lines/{utt_id}")
    def revert(work_id: str, utt_id: str):
        return sv.revert(work_id, utt_id)

    @app.get(base + "/characters")
    def characters(work_id: str, include_merged: bool = False):
        return sv.characters(work_id, include_merged)

    @app.post(base + "/characters", status_code=201)
    def create_character(work_id: str, body: CharacterIn):
        return sv.create_character(work_id, body.name or "名無し", body.aliases or [], body.note or "")

    @app.put(base + "/characters/{cid}")
    def update_character(work_id: str, cid: str, body: CharacterIn):
        return sv.update_character(work_id, cid, name=body.name, aliases=body.aliases, note=body.note)

    @app.post(base + "/characters/merge")
    def merge(work_id: str, body: MergeIn):
        return sv.merge(work_id, body.into, body.frm, dry_run=body.dry_run)

    @app.post(base + "/characters/{cid}/split")
    def split(work_id: str, cid: str, dry_run: bool = False):
        return sv.split(work_id, cid, dry_run=dry_run)

    @app.put(base + "/characters/{cid}/voice-policy")
    def policy(work_id: str, cid: str, body: PolicyIn):
        return sv.set_voice_policy(work_id, cid, body.policy, dry_run=body.dry_run)

    @app.get(base + "/voice-plan")
    def voice_plan(work_id: str):
        return {**sv.voice_plan(work_id), "policies": list(voice.POLICIES)}

    @app.get(base + "/lines/{utt_id}/context")
    def context(work_id: str, utt_id: str):
        return {"pieces": sv.context(work_id, utt_id)}

    @app.get("/api/works/{work_id}/series")
    def work_series(work_id: str):
        return sv.series_of(work_id)

    @app.put("/api/works/{work_id}/series")
    def set_series(work_id: str, body: WorkSeriesIn):
        return sv.set_series(work_id, body.series_id)

    @app.post(base + "/ledger/sync")
    def sync_ledger(work_id: str):
        return sv.sync_ledger(work_id)

    @app.get("/api/series")
    def list_series():
        return sv.list_series()

    @app.post("/api/series", status_code=201)
    def create_series(body: SeriesIn):
        if body.work_id:
            sv._work(body.work_id)
        made = sv.create_series(body.title, body.author)
        if body.work_id:
            sv.set_series(body.work_id, made["id"])
        return made

    @app.get("/api/series/{series_id}/ledger")
    def ledger(series_id: str):
        return sv.ledger(series_id)
