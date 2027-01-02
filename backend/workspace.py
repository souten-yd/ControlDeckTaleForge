"""What the workspace screen reads and does: work summaries, "needs attention" marks, one-line fixes,
and the narration runner (start / stop after the current batch / continue).

Nothing here stops the user: import problems become marks that can be fixed one at a time, and the
book can be narrated before they are. Progress is read from the durable job tree and the files on
disk, so a reloaded page (or a restarted server) shows the same state.
"""
import bisect
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
import wave
from pathlib import Path

import sqlalchemy as sa

from . import generate, jobs, utterances
from .config import Settings
from .delegation import DelegationError, FakeSonicForge, HostDelegation
from .host import HostError, HostRuntime
from .speakers.ai import MODEL_ALIAS, AIUnavailable, host_models
from .speakers import models as speaker_models
from .novel_import import MAX_BYTES, ImportError_, import_bytes
from .store import Store, imports as imports_table

log = logging.getLogger("taleforge.workspace")
KEPT = ("id", "start", "speaker", "voice", "ensemble", "edited")     # what a kept reading says about each of its lines

FAKE_VOICES = [{"id": "fake-narrator-1", "name": "偽の声 A（試験用）"},
               {"id": "fake-narrator-2", "name": "偽の声 B（試験用）"}]
WARNING_KINDS = frozenset({"gaiji_unresolved", "stray_ruby_bar", "ruby_without_base",
                           "heading_target_missing", "heading_close_without_open"})
MAX_ATTENTION = 300
CONTEXT = 36
TITLE_MAX = 160


class WorkspaceError(Exception):
    def __init__(self, code: str, message: str = "", status: int = 422):
        super().__init__(message or code)
        self.code, self.message, self.status = code, message, status


def clean_title(value: str, fallback: str = "無題") -> str:
    """One line, no controls or backslashes (the M4B metadata writer refuses them)."""
    out = "".join(c for c in str(value) if ord(c) >= 32 and ord(c) != 127 and c != "\\")
    return " ".join(out.split())[:TITLE_MAX] or fallback


def guess_title(name: str, result: dict) -> str:
    """Aozora text files start with the title line; otherwise the file name without its suffix."""
    if result.get("format") == "txt":
        first = result["text"].lstrip("\n").split("\n", 1)[0].strip(" 　\t")
        if 0 < len(first) <= 40 and not first.endswith(("。", "」")):
            return clean_title(first)
    return clean_title(Path(name).stem)


def _context(text: str, start: int, end: int) -> dict:
    ls = text.rfind("\n", 0, start) + 1
    le = text.find("\n", end)
    le = len(text) if le < 0 else le
    return {"before": text[max(ls, start - CONTEXT):start], "mark": text[start:end],
            "after": text[end:min(le, end + CONTEXT)]}


def _chapter_at(chapters: list, pos: int) -> int:
    for i, c in enumerate(chapters):
        if c["start"] <= pos < c["end"]:
            return i
    return max(0, len(chapters) - 1)


def attention_items(book: dict) -> list[dict]:
    """Marks from the import, in reading order. Each can be settled on its own; none blocks narration."""
    text, chapters = book["text"], book["chapters"]
    resolved = set(book.get("resolved") or [])
    choices = {e["surface"]: e["reading"] for e in book.get("reading_dict") or []}
    items = []
    if book.get("chapters_need_review"):
        items.append({"id": "chapters", "kind": "chapters_guessed", "pos": -1, "chapter": None,
                      "count": len(chapters)})
    surfaces = utterances.reading_conflicts(text, book.get("ruby") or [])
    first_at = {}
    for r in sorted(book.get("ruby") or [], key=lambda r: r["start"]):
        for surface in surfaces:
            if text.startswith(surface, r["start"]):
                first_at.setdefault(surface, (r["start"], r["start"] + len(surface)))
    for surface, readings in surfaces.items():
        s, e = first_at.get(surface, (0, 0))
        items.append({"id": f"reading:{surface}", "kind": "reading_conflict", "pos": s,
                      "chapter": _chapter_at(chapters, s), "surface": surface, "readings": readings,
                      "chosen": choices.get(surface), "context": _context(text, s, e)})
    for w in book.get("warnings") or []:
        kind, _, at = str(w).partition("@")
        if kind not in WARNING_KINDS or not at.isdigit():
            continue
        pos = min(int(at), max(0, len(text) - 1))
        items.append({"id": str(w), "kind": kind, "pos": pos, "chapter": _chapter_at(chapters, pos),
                      "context": _context(text, pos, min(len(text), pos + 1))})
    for it in items:
        it["resolved"] = it["id"] in resolved or bool(it.get("chosen"))
    items.sort(key=lambda it: it["pos"])
    return items[:MAX_ATTENTION]


FIRST_MIN_UTTERANCES = 5


def first_target(per: list, settings: generate.GenerateSettings | None = None) -> list[int]:
    """"First chapter" for the listener: a text often opens with a title block that is cut as its own
    short chapter (冒頭). Those are taken along until the first chapter with a real body."""
    real = [i for i, us in enumerate(per) if us]
    out = []
    count = 0
    for i in real[:max(1, len(real) - 1)]:
        out.append(i)
        count += len(per[i])
        if count >= FIRST_MIN_UTTERANCES:
            break
    if not out or not settings or not settings.voices:
        return out

    def has_cast(i):
        return any(u["kind"] == "dialogue" and generate.voice_of(u, settings) != settings.narrator_voice_id
                   for u in per[i])

    # Preview one more chapter only when it adds a character voice. Never
    # turn a trial into the entire book or chase dialogue through a long prologue.
    if not any(has_cast(i) for i in out):
        rest = (i for i in range(out[-1] + 1, len(per)) if per[i])
        following = next(rest, None)
        if following is not None and next(rest, None) is not None and has_cast(following):
            out.append(following)
    return out


class Workspace:
    def __init__(self, settings: Settings, store: Store, delegation, *, fetch_audio=None):
        self.settings, self.store, self.owner = settings, store, settings.owner
        self.root = settings.works_dir
        self.fake = settings.fake_sonic
        self.delegation = delegation
        self.fetch_audio = fetch_audio or (FakeSonicForge.fetch_audio if self.fake else _no_receiver)
        self._lock = threading.Lock()
        self._narrator_lock = threading.Lock()
        self._runs: dict[str, dict] = {}
        self._plans: dict[str, dict] = {}
        self._imports: dict[str, threading.Thread] = {}
        self._exports: dict[str, threading.Thread] = {}
        self._keep_lock = threading.Lock()
        self._kepts: dict[Path, tuple] = {}          # description file -> (mtime, lines); see `_kept`
        self._keeper: threading.Thread | None = None

    # ------------------------------------------------------------ voices / settings

    def ui_prefs(self) -> dict:
        saved = self.store.get_prefs(self.owner, "ui")
        return {"expert": bool(saved.get("expert", False)), "locale": str(saved.get("locale", "")),
                "narrator_voice_id": str(saved.get("narrator_voice_id", "")),
                "llm_model": str(saved.get("llm_model", ""))}   # "" = the best measured one, else ControlDeck's default

    def set_ui_prefs(self, value: dict) -> dict:
        cur = self.ui_prefs()
        for key in ("expert", "locale", "narrator_voice_id", "llm_model"):
            if key in value and isinstance(value[key], type(cur[key])):
                cur[key] = value[key]
        cur["locale"] = cur["locale"] if cur["locale"] in ("", "ja", "en") else ""
        cur["narrator_voice_id"] = cur["narrator_voice_id"].strip()[:200]
        cur["llm_model"] = cur["llm_model"] if MODEL_ALIAS.fullmatch(cur["llm_model"]) else ""
        self.store.set_prefs(self.owner, "ui", cur)
        return cur

    def default_voice(self) -> str:
        return (self.ui_prefs()["narrator_voice_id"] or self.settings.narrator_voice_id
                or (FAKE_VOICES[0]["id"] if self.fake else ""))

    def voices(self) -> dict:
        """Saved CVs plus any legacy default. Importing a SonicForge voice runs in CV Studio."""
        saved = [{"id": v["voice_id"], "name": v["name"], "cv_id": v["id"]} for v in self.cv_voices_fn()["voices"]] if self.cv_voices_fn else []
        if self.fake:
            return {"source": "fake", "voices": FAKE_VOICES + saved, "default": self.default_voice()}
        vid = self.default_voice()
        base = [{"id": vid, "name": ""}] if vid and all(v["id"] != vid for v in saved) else []
        return {"source": "default", "voices": base + saved, "default": vid}

    def work_prefs(self, work_id: str) -> dict:
        saved = self.store.get_prefs(self.owner, f"work:{work_id}")
        return {"edits": saved.get("edits", {}), "chapter": saved.get("chapter"),
                "use_cast": saved.get("use_cast"), "voice_id": str(saved.get("voice_id") or ""), "batch_size": int(saved.get("batch_size") or generate.BATCH_DEFAULT),
                "pause_ms": int(saved.get("pause_ms") if saved.get("pause_ms") is not None else 350),
                "scope": saved.get("scope") if saved.get("scope") in ("first", "all", "chapter", "chapters") else "first",
                # what the production flow adds: the chapters of its last run, and the chapters read again (text ranges
                # with the mark of the run that finished them; see `narrate`)
                "targets": saved.get("targets") or [], "redo": saved.get("redo") or []}

    def set_narration(self, work_id: str, voice_id: str | None, use_cast: bool | None) -> dict:
        """Change the render plan without altering character bindings or deleting cached audio."""
        self._book(work_id)
        with self._lock:
            self._require_idle(work_id)
            wp = self.work_prefs(work_id)
            if voice_id is not None:
                if not any(v["id"] == voice_id for v in self.voices()["voices"]):
                    raise WorkspaceError("voice_required")
                wp["voice_id"] = voice_id
            if use_cast is not None:
                wp["use_cast"] = use_cast
            self.store.set_prefs(self.owner, f"work:{work_id}", wp)
        return self.detail(work_id)

    def effective_cast(self, work_id: str, voices: dict) -> dict:
        gs = self.gen_settings(work_id, cast_voices=voices)
        if gs is None:
            return {} if self.work_prefs(work_id)["use_cast"] is False else voices
        return {i: v for i, v in gs.voices.items() if v != gs.narrator_voice_id}

    def gen_settings(self, work_id: str, *, cast_voices=None, pending=None) -> generate.GenerateSettings | None:
        """`pending`: (mark, text ranges) of a redo that is being made; it counts only for the run that makes it."""
        wp = self.work_prefs(work_id)
        voice = wp["voice_id"] or self.default_voice()
        if not voice:
            return None
        voices = {} if wp["use_cast"] is False else (self.voice_map_fn(work_id) if cast_voices is None else dict(cast_voices))
        takes = {}
        if wp["edits"]:
            for chapter in self._plan(work_id)["per"]:
                for u in chapter:
                    edit = wp["edits"].get(self._span(u))
                    if edit:
                        takes[u["id"]] = edit["take"]
                        if edit["voice"] and not isinstance(voices.get(u["id"]), tuple):
                            voices[u["id"]] = edit["voice"]
        marks = [*wp["redo"], *([[a, b, pending[0]] for a, b in pending[1]] if pending else [])]
        return generate.GenerateSettings(narrator_voice_id=voice, batch_size=wp["batch_size"], pause_ms=wp["pause_ms"],
                                         voices=voices, takes=takes, redo=self._redo_marks(work_id, marks) if marks else {})

    def _redo_marks(self, work_id: str, marks: list) -> dict:
        """utterance id -> mark, from text ranges (a later range wins). Kept with the plan until the book is edited."""
        plan = self._plan(work_id)
        key = tuple(map(tuple, marks))
        hit = plan.get("redo")
        if hit and hit[0] == key:
            return hit[1]
        flat = []
        for a, b, mark in marks:
            flat = [r for r in flat if r[1] <= a or r[0] >= b] + [(a, b, mark)]
        flat.sort()
        starts, out = [r[0] for r in flat], {}
        for chapter in plan["per"]:
            for u in chapter:
                i = bisect.bisect_right(starts, u["start"]) - 1
                if i >= 0 and u["start"] < flat[i][1]:
                    out[u["id"]] = flat[i][2]
        plan["redo"] = (key, out)
        return out

    @staticmethod
    def _range_of(us) -> list:
        return [min(u["start"] for u in us), max(u["end"] for u in us)]

    @staticmethod
    def _span(u):
        return f"{u['start']}:{u['end']}"

    speaker_names_fn = staticmethod(lambda work_id, index: {})

    def _listening(self, work_id, plan):
        saved = self.store.get_prefs(self.owner, f"listen:{work_id}")
        if not saved:
            return {}
        chapters = plan["book"]["chapters"]
        for point in [saved.get("position"), *saved.get("marks", [])]:
            if point:
                point["chapter"] = _chapter_at(chapters, point["anchor"])
        return saved

    def save_listening(self, work_id, patch):
        with self._lock:
            if self.store.get_work(self.owner, work_id) is None:
                raise WorkspaceError("not_found", status=404)
            plan = self._plan(work_id)
            for point in [patch.get("position"), *patch.get("marks", [])]:
                if point is None:
                    continue
                ci = point["chapter"]
                if ci >= len(plan["per"]) or not any(u["start"] == point["anchor"] for u in plan["per"][ci]):
                    raise WorkspaceError("invalid_request")
            saved = {**self._listening(work_id, plan), **patch}
            self.store.set_prefs(self.owner, f"listen:{work_id}", saved)
            return saved

    def _script_lines(self, work_id, index, gs) -> list:
        """The lines of a chapter as its audio (of `gs`) reads them. Raises when a line's audio cannot be read."""
        us = self._plan(work_id)["per"][index]
        names = self.speaker_names_fn(work_id, index)
        voices = {v["id"]: v["name"] for v in self.voices()["voices"]}
        lines, cursor = [], 0
        for u in us:
            with wave.open(str(generate.audio_path(self.root, work_id, u, gs)), "rb") as clip:
                rate = clip.getframerate()
                frames = generate.pcm_frames(clip)
            vid = generate.voice_of(u, gs)
            lines.append({"id": u["id"], "anchor": u["start"], "text": u["text"], "kind": u["kind"], "start": cursor / rate,
                          "can_correct": u["id"] in names, "speaker": names.get(u["id"]), "voice": " + ".join(voices.get(v) or "" for v in (vid if isinstance(vid, tuple) else [vid])),
                          "ensemble": isinstance(vid, tuple), "edited": u["id"] in gs.takes})
            cursor += frames + rate * gs.pause_ms // 1000
        return lines

    def script(self, work_id, index):
        """`outdated`: the chapter has no audio for what it is now (who speaks, in which voice); this is its last
        complete reading, kept until the new one is whole (`_keep`). It can be heard, not corrected line by line."""
        gs = self.gen_settings(work_id)
        try:
            path = self._chapter_file(work_id, index, gs)
        except WorkspaceError:
            kept = self._kept(work_id, index)
            if kept is None:
                raise
            names, by = self.speaker_names_fn(work_id, index), {line["id"]: line for line in kept[1]}
            return {"revision": kept[0].stem, "outdated": True, "lines": [
                {"id": u["id"], "anchor": u["start"], "text": u["text"], "kind": u["kind"], "start": by[u["id"]]["start"],
                 "can_correct": u["id"] in names, **{k: by[u["id"]][k] for k in ("speaker", "voice", "ensemble", "edited")}}
                for u in self._plan(work_id)["per"][index]]}
        try:
            lines = self._script_lines(work_id, index, gs)
        except (OSError, EOFError, wave.Error):
            raise WorkspaceError("chapter_failed", status=409)
        return {"revision": path.stem, "outdated": False, "lines": lines}

    # The last complete reading of a chapter stays until the next one is whole (docs/08, rule 3). A chapter file says
    # nothing about its lines once the cast has moved on, so what the player needs is written beside it when the
    # chapter is complete: `cNNN-<key>.json` next to `cNNN-<key>.wav`.

    def _keep(self, work_id: str, index: int, gs=None):
        """The chapter is complete for `gs` (None: for what it is now): describe that reading beside its file. The
        newest description marks the last complete reading. Files of other casts stay (a cast put back finds its
        chapter again, as ever); what a redo replaced is removed by `_drop_replaced`."""
        with self._keep_lock:
            us = self._plan(work_id)["per"][index]
            gs = gs or self.gen_settings(work_id)
            if not us or gs is None:
                return
            path = generate.chapter_path(self.root, work_id, index, us, gs)
            if not path.exists():
                return
            side = path.with_suffix(".json")
            try:
                if side.exists():
                    os.utime(side)
                else:
                    lines = self._script_lines(work_id, index, gs)
                    generate._write_atomic(side, json.dumps([{k: line[k] for k in KEPT} for line in lines], ensure_ascii=False).encode())
            except (OSError, EOFError, wave.Error, WorkspaceError):
                pass                                    # not described: it can be heard while it is the chapter's audio

    def keep_finished(self, work_id: str | None = None):
        """Describe every complete chapter that is not described yet (chapters made by an earlier version), of one
        book or of all: before the first change to who speaks, so that the reading can still be heard after it."""
        for wid in [work_id] if work_id else [w["id"] for w in self.store.list_works(self.owner)]:
            try:
                plan, gs = self._plan(wid), self.gen_settings(wid)
                if gs is None:
                    continue
                for index, us in enumerate(plan["per"]):
                    path = generate.chapter_path(self.root, wid, index, us, gs)
                    if us and not path.with_suffix(".json").exists() and path.exists():
                        self._keep(wid, index)
            except Exception as e:  # noqa: BLE001  (a book that cannot be read must not stop the others)
                log.warning("kept readings not written: %s", type(e).__name__)

    def keep_finished_soon(self):
        self._keeper = threading.Thread(target=self.keep_finished, daemon=True, name="taleforge-keep")
        self._keeper.start()

    def _kept_lines(self, side: Path) -> list | None:
        try:
            stamp = side.stat().st_mtime_ns
            hit = self._kepts.get(side)
            if hit is None or hit[0] != stamp:
                if len(self._kepts) > 4000:
                    self._kepts.clear()
                hit = self._kepts[side] = (stamp, json.loads(side.read_bytes()))
            return hit[1]
        except (OSError, ValueError):
            return None

    def _kept(self, work_id: str, index: int, names: list | None = None) -> tuple[Path, list] | None:
        """(file, lines) of the last complete reading of this chapter, when its text is still cut into the same lines
        (a chapter whose text was joined or cut anew has no earlier reading: its lines would not be the ones heard).
        `names`: the file names of the folder when the caller has them."""
        per = self._plan(work_id)["per"]
        if not 0 <= index < len(per) or not per[index]:
            return None
        folder, head = self.root / work_id / "chapters", f"c{index + 1:03d}-"
        try:
            names = names if names is not None else [e.name for e in folder.iterdir()]
        except OSError:
            return None
        def written(name):
            try:
                return (folder / name).stat().st_mtime_ns
            except OSError:
                return 0
        have = set(names)
        sides = [n for n in names if n.startswith(head) and n.endswith(".json") and n[:-5] + ".wav" in have]
        for name in sorted(sides, key=written, reverse=True) if len(sides) > 1 else sides:      # the newest reading first
            lines = self._kept_lines(folder / name)
            if lines and len(lines) == len(per[index]) and all(a["id"] == u["id"] for a, u in zip(lines, per[index])):
                return folder / (name[:-5] + ".wav"), lines
        return None

    def _kept_chapters(self, work_id: str, states: list) -> set:
        """The chapters without audio for what they are now that still have their last complete reading."""
        try:
            names = [e.name for e in (self.root / work_id / "chapters").iterdir()]
        except OSError:
            return set()
        heads = {n[:4] for n in names if n.endswith(".json")}
        return {i for i, st in enumerate(states) if st in ("none", "failed", "running") and f"c{i + 1:03d}" in heads
                and self._kept(work_id, i, names) is not None}

    def _retake(self, work_id, wp, edit):
        ci = edit["chapter"]
        if edit["revision"] != self.chapter_audio(work_id, ci, kept=False).stem:     # not a reading of an earlier cast
            raise WorkspaceError("cast_conflict", status=409)
        u = next((u for u in self._plan(work_id)["per"][ci] if u["id"] == edit["line"]), None)
        if not u:
            raise WorkspaceError("not_found", status=404)
        key = self._span(u)
        if edit["reset"]:
            wp["edits"].pop(key, None)
        else:
            vid = edit["voice_id"]
            if vid and isinstance(self.gen_settings(work_id).voices.get(u["id"]), tuple):
                raise WorkspaceError("cast_conflict", status=409)
            if vid and not any(v["id"] == vid for v in self.voices()["voices"]):
                raise WorkspaceError("voice_required")
            wp["edits"][key] = {"take": uuid.uuid4().hex, "voice": vid or wp["edits"].get(key, {}).get("voice")}
        wp["chapter"] = ci

    voice_map_fn = staticmethod(lambda work_id: {})   # CV studio: utterance id -> voice id of the cast (set by the app)
    cv_voices_fn = None                                # CV studio: the saved voices, offered to the narrator as well

    # ------------------------------------------------------------ import / edits

    def import_upload(self, name: str, data: bytes, rights_confirmed: bool) -> dict:
        if rights_confirmed is not True:
            raise WorkspaceError("rights_required")
        if len(data) > MAX_BYTES:
            raise WorkspaceError("too_large", status=413)
        suffix = Path(name).suffix.lower()
        if suffix not in (".txt", ".epub"):
            raise WorkspaceError("unsupported_format")
        try:
            result = import_bytes(data, suffix)
        except ImportError_ as e:
            msg = str(e)
            code = ("unknown_encoding" if "encoding" in msg else "no_text" if "No text" in msg
                    else "unsupported_format" if "Unsupported format" in msg else "import_failed")
            raise WorkspaceError(code) from e
        work = self.store.create_work(self.owner, guess_title(name, result))
        self.store.save_book(self.owner, work["id"], result)
        return self.detail(work["id"])

    # ------------------------------------------------------------ import as a job
    # The request only hands the file over. Reading it (encoding, ruby, chapters) runs on the server whether or not
    # the page is still there; a restart reads the kept file again.

    def _import_file(self, import_id: str, name: str) -> Path:
        return self.settings.data_dir / "imports" / f"{import_id}{Path(name).suffix.lower()}"

    @staticmethod
    def _import_public(r) -> dict:
        return {"id": r["id"], "name": r["name"], "state": r["state"], "work_id": r["work_id"],
                "error": {"code": r["error"]} if r["error"] else None, "created": r["created"]}

    def start_import(self, name: str, data: bytes, rights_confirmed: bool) -> dict:
        if rights_confirmed is not True:
            raise WorkspaceError("rights_required")
        if len(data) > MAX_BYTES:
            raise WorkspaceError("too_large", status=413)
        if Path(name).suffix.lower() not in (".txt", ".epub"):
            raise WorkspaceError("unsupported_format")
        now = time.time()
        row = {"id": uuid.uuid4().hex, "owner": self.owner, "name": name[:300], "state": "running", "work_id": None,
               "error": None, "created": now, "updated": now}
        generate._write_atomic(self._import_file(row["id"], name), data)
        with self.store.engine.begin() as c:
            c.execute(sa.insert(imports_table).values(**row))
        self._spawn_import(row["id"], row["name"])
        return self._import_public(row)

    def _spawn_import(self, import_id: str, name: str):
        t = threading.Thread(target=self._run_import, args=(import_id, name), daemon=True, name=f"taleforge-import-{import_id[:8]}")
        self._imports[import_id] = t
        t.start()

    def _run_import(self, import_id: str, name: str):
        path = self._import_file(import_id, name)
        values = {"state": "failed", "error": "import_failed"}
        try:
            detail = self.import_upload(name, path.read_bytes(), True)
            values = {"state": "done", "work_id": detail["id"], "error": None}
        except WorkspaceError as e:
            values["error"] = e.code
        except Exception as e:  # noqa: BLE001  (never log book text)
            log.error("import failed: %s", type(e).__name__)
        finally:
            with self.store.engine.begin() as c:
                c.execute(sa.update(imports_table).where(imports_table.c.id == import_id).values(updated=time.time(), **values))
            path.unlink(missing_ok=True)     # the book is in the database now (or could not be read at all)
            self._imports.pop(import_id, None)

    def wait_import(self, import_id: str, timeout: float = 30.0) -> dict:
        t = self._imports.get(import_id)
        if t:
            t.join(timeout)
        return self.import_status(import_id)

    def import_status(self, import_id: str) -> dict:
        with self.store.engine.connect() as c:
            r = c.execute(sa.select(imports_table).where(imports_table.c.owner == self.owner, imports_table.c.id == import_id)).mappings().first()
        if r is None:
            raise WorkspaceError("not_found", status=404)
        return self._import_public(r)

    def imports(self):
        """Imports still running, and failed ones nobody has dismissed yet."""
        with self.store.engine.connect() as c:
            rows = c.execute(sa.select(imports_table).where(imports_table.c.owner == self.owner, imports_table.c.state != "done")
                             .order_by(imports_table.c.created)).mappings().all()
        return [self._import_public(r) for r in rows]

    def dismiss_import(self, import_id: str) -> dict:
        st = self.import_status(import_id)
        if st["state"] == "running":
            raise WorkspaceError("busy", status=409)
        with self.store.engine.begin() as c:
            c.execute(sa.delete(imports_table).where(imports_table.c.owner == self.owner, imports_table.c.id == import_id))
        return {"dismissed": import_id}

    def resume_after_restart(self):
        """Imports that were being read when the server stopped are read again from the kept file."""
        with self.store.engine.begin() as c:
            rows = c.execute(sa.select(imports_table).where(imports_table.c.state == "running")).mappings().all()
            c.execute(sa.delete(imports_table).where(imports_table.c.state == "done", imports_table.c.updated < time.time() - 86400))
        for r in rows:
            if self._import_file(r["id"], r["name"]).exists():
                self._spawn_import(r["id"], r["name"])
            else:
                with self.store.engine.begin() as c:
                    c.execute(sa.update(imports_table).where(imports_table.c.id == r["id"]).values(state="failed", error="interrupted", updated=time.time()))

    def _book(self, work_id: str) -> dict:
        book = self.store.get_book(self.owner, work_id)
        if book is None:
            raise WorkspaceError("not_found", status=404)
        return book

    def _edit(self, work_id: str, change) -> dict:
        """Apply `change(book)` and save. Refused while narration is running (ids would shift under it)."""
        with self._lock:
            self._require_idle(work_id)
            book = self._book(work_id)
            change(book)
            self.store.save_book(self.owner, work_id, book)
            self._plans.pop(work_id, None)
        return self.detail(work_id)

    def resolve_attention(self, work_id: str, item_id: str, *, reading: str | None = None,
                          same_kind: bool = False) -> dict:
        def change(book):
            items = {it["id"]: it for it in attention_items(book)}
            item = items.get(item_id)
            if item is None:
                raise WorkspaceError("not_found", status=404)
            resolved = set(book.get("resolved") or [])
            if item["kind"] == "reading_conflict":
                if reading not in [r["reading"] for r in item["readings"]]:
                    raise WorkspaceError("invalid_request")
                # The book's reading dictionary (TF-I08 c): settles the surface everywhere, ruby-less too.
                # Shaped (surface, reading, source, decided_by) so a series ledger can take it over.
                book["reading_dict"] = [e for e in book.get("reading_dict") or [] if e["surface"] != item["surface"]] + [
                    {"surface": item["surface"], "reading": reading, "source": "ruby_conflict",
                     "decided_by": self.owner}]
            elif same_kind:
                resolved.update(i for i, it in items.items() if it["kind"] == item["kind"])
            else:
                resolved.add(item_id)
            book["resolved"] = sorted(resolved)
        # Marking does not move any text, so it is allowed while narration runs.
        book = self._book(work_id)
        change(book)
        self.store.save_book(self.owner, work_id, book)
        self._plans.pop(work_id, None)
        return self.detail(work_id)

    def rename_work(self, work_id: str, title: str) -> dict:
        if self.store.get_work(self.owner, work_id) is None:
            raise WorkspaceError("not_found", status=404)
        self.store.set_title(self.owner, work_id, clean_title(title))
        return self.detail(work_id)

    def rename_chapter(self, work_id: str, index: int, title: str) -> dict:
        def change(book):
            if not 0 <= index < len(book["chapters"]):
                raise WorkspaceError("not_found", status=404)
            book["chapters"][index]["title"] = clean_title(title, f"第{index + 1}章")
        return self._edit(work_id, change)

    def merge_chapter(self, work_id: str, index: int) -> dict:
        """Join chapter `index` onto the one before it (a wrongly detected cut)."""
        def change(book):
            ch = book["chapters"]
            if not 1 <= index < len(ch):
                raise WorkspaceError("not_found", status=404)
            # Preserve the recording boundaries even when later chapters move.
            if "utterance_sections" not in book:
                book["utterance_sections"] = [{k: c[k] for k in ("start", "end", "title")} for c in ch]
            ch[index - 1]["end"] = ch[index]["end"]
            del ch[index]

        def renumber(indexes):
            return sorted({i - 1 if i >= index else i for i in indexes})
        with self._lock:
            self._require_idle(work_id)
            book = self._book(work_id)
            change(book)
            self.store.save_book(self.owner, work_id, book)
            self._plans.pop(work_id, None)
            # What names a chapter by its number follows the chapters: the audio of the later ones (their lines did not
            # change, so it stays valid), and what a stopped run remembers. The audio of the chapter that was joined
            # away is of no chapter any more; the one it joined keeps its earlier file, so it shows as "changed".
            folder = self.root / work_id / "chapters"
            try:
                files = sorted(p for p in folder.iterdir() if re.fullmatch(r"c\d{3}-.+\.(wav|json)", p.name))
            except OSError:
                files = []
            for p in files:
                n = int(p.name[1:4]) - 1
                if n == index:
                    p.unlink(missing_ok=True)
                elif n > index:
                    os.replace(p, folder / f"c{n:03d}{p.name[4:]}")
            wp = self.work_prefs(work_id)
            wp["targets"] = renumber(wp["targets"])
            if isinstance(wp["chapter"], int):
                wp["chapter"] = renumber([wp["chapter"]])[0]
            self.store.set_prefs(self.owner, f"work:{work_id}", wp)
        self.chapters_merged_fn(work_id, renumber)
        return self.detail(work_id)

    chapters_merged_fn = staticmethod(lambda work_id, renumber: None)   # the production flow keeps chapter numbers too

    def delete_work(self, work_id: str) -> None:
        with self._lock:
            self._delete_work(work_id)

    def _require_idle(self, work_id: str) -> None:
        """Called under _lock before changing the audio or removing an export's inputs."""
        if self.busy(work_id) or self.flow_busy_fn(work_id):
            raise WorkspaceError("busy", status=409)

    flow_busy_fn = staticmethod(lambda work_id: False)   # the production flow is working on this book (not: waiting in the line)

    def busy(self, work_id: str) -> bool:
        export = self._exports.get(work_id)
        return self.running(work_id) or bool(export and export.is_alive())

    def _delete_work(self, work_id: str) -> None:
        self._require_idle(work_id)
        if not self.store.delete_work(self.owner, work_id):
            raise WorkspaceError("not_found", status=404)
        self._plans.pop(work_id, None)
        self._runs.pop(work_id, None)
        shutil.rmtree(self.root / work_id, ignore_errors=True)  # work_id came from our own table

    # ------------------------------------------------------------ reading state

    def _plan(self, work_id: str) -> dict:
        """Book + utterances per chapter, cached until the book is edited."""
        plan = self._plans.get(work_id)
        if plan is None:
            book = self._book(work_id)
            us = utterances.split_book(book)
            per = [[] for _ in book["chapters"]]
            for u in us:
                per[u["chapter"]].append(u)
            plan = {"book": book, "per": per, "names": {}}
            self._plans[work_id] = plan
        return plan

    def running(self, work_id: str) -> bool:
        run = self._runs.get(work_id)
        return bool(run and run["thread"].is_alive() and run["active"])

    def changed_chapters(self, work_id: str, states: list) -> set:
        """Chapters that have audio of an earlier cast or text but none for what they are now (they need reading again)."""
        try:
            have = {e.name[:4] for e in (self.root / work_id / "chapters").iterdir()}
        except OSError:
            return set()
        return {i for i, st in enumerate(states) if st in ("none", "failed") and f"c{i + 1:03d}" in have}

    def _chapter_states(self, work_id: str, plan: dict, gs) -> tuple[list[str], list[int]]:
        """Per chapter: state and the number of utterances whose audio is already on disk."""
        per = plan["per"]
        if gs is None:
            return ["empty" if not us else "none" for us in per], [0] * len(per)
        key = (gs.narrator_voice_id, gs.quality, gs.pause_ms, gs.batch_size,
               generate._cast_key([u for us in per for u in us], gs))   # the cast is part of what "done" means
        names = plan["names"].get(key)
        if names is None:
            names = {"audio": [[generate.audio_path(self.root, work_id, u, gs).name for u in us] for us in per],
                     "chapter": [generate.chapter_path(self.root, work_id, ci, us, gs) for ci, us in enumerate(per)],
                     "op": [f"chapter:{work_id}:{ci}:" + utterances.digest(
                         us, f"{gs.narrator_voice_id}{gs.quality}{gs.batch_size}{generate._cast_key(us, gs)}") for ci, us in enumerate(per)]}
            plan["names"] = {key: names}
        try:
            have = {e.name for e in (self.root / work_id / "audio").iterdir()}
        except OSError:
            have = set()
        by_op = {j["operation_key"]: j for j in jobs.for_work(self.store, self.owner, work_id, "chapter")}
        states, done = [], []
        for ci, us in enumerate(per):
            n = sum(1 for name in names["audio"][ci] if name in have)
            done.append(n)
            if not us:
                states.append("empty")
            elif names["chapter"][ci].exists():
                states.append("done")
            elif (by_op.get(names["op"][ci]) or {}).get("state") == "failed":
                states.append("failed")
            else:
                states.append("none")
        return states, done

    def _rate(self, work_id: str) -> float | None:
        """Measured seconds per utterance, from this work's finished batches. None until one exists."""
        spent = count = 0.0
        for j in jobs.for_work(self.store, self.owner, work_id, "batch"):
            if j["state"] == "succeeded" and j["done"] > 0 and j["updated"] > j["created"]:
                spent += j["updated"] - j["created"]
                count += j["done"]
        return spent / count if count and spent > 0 else None

    def detail(self, work_id: str) -> dict:
        work = self.store.get_work(self.owner, work_id)
        if work is None:
            raise WorkspaceError("not_found", status=404)
        plan = self._plan(work_id)
        book, per = plan["book"], plan["per"]
        gs = self.gen_settings(work_id)
        wp = self.work_prefs(work_id)
        states, done = self._chapter_states(work_id, plan, gs)
        run = self._runs.get(work_id)
        alive = self.running(work_id)
        scope = run["scope"] if alive else wp["scope"]
        real = [i for i, us in enumerate(per) if us]
        preview = first_target(per, gs)
        target = preview if scope == "first" else real
        if scope == "chapter" and wp["chapter"] in real:
            target = [wp["chapter"]]
        if scope == "chapters":
            target = [i for i in (run["targets"] if alive else wp["targets"]) if i in real]
        pending = [i for i in target if states[i] != "done"]
        if alive and run.get("left"):                  # chapters being read again still have their earlier audio
            pending = [i for i in run["left"] if i in real]
        if alive and pending:
            states[pending[0]] = "running"
        book_jobs = jobs.for_work(self.store, self.owner, work_id, "book")
        last = book_jobs[-1] if book_jobs else None
        error = None
        all_done = bool(real) and all(states[i] == "done" for i in real)
        if alive:
            state = "stopping" if run["stop"].is_set() else "running"
        elif all_done:
            state = "done"
        elif last is None:
            state = "idle"
        elif last["state"] in ("interrupted", "running", "waiting", "queued") and pending:
            state = "paused"
        elif last["state"] == "failed" and pending:
            state = "failed"
            m = re.match(r"([a-z][a-z0-9_]{2,63}): (.*)", last.get("error") or "", re.S)
            error = {"code": m.group(1) if m else "chapter_failed", "message": ""}
        else:
            state = "idle"
        if not alive and run and run.get("error") and pending and state in ("idle", "paused"):
            state, error = "failed", {"code": run["error"], "message": ""}
        rate = self._rate(work_id)
        total_u = sum(len(per[i]) for i in real)
        target_u = sum(len(per[i]) for i in target)
        target_done = sum(done[i] if states[i] != "done" else len(per[i]) for i in target)
        if alive and run.get("left"):
            target_done = target_u - sum(len(per[i]) for i in pending) + run.get("made", 0)
        all_left = sum(len(per[i]) - done[i] for i in real if states[i] != "done")
        waiting = next((j for j in jobs.for_work(self.store, self.owner, work_id) if j["state"] == "waiting" and j["kind"] in jobs.NARRATION), None)
        earlier = self._kept_chapters(work_id, states)
        preparing = alive and run.get("preparing")
        items = attention_items(book)
        chapters_done = sum(states[i] == "done" for i in real)
        summary_state = ("generating" if alive else "done" if all_done else "paused" if state == "paused"
                         else "failed" if state == "failed" else "partial" if chapters_done else "imported")
        return {
            "id": work_id, "title": work["title"], "created": work["created"], "state": summary_state,
            "format": book.get("format") or "", "chars": len(book["text"]), "ruby_count": len(book.get("ruby") or []),
            "chapters_total": len(real), "chapters_done": chapters_done, "utterances_total": total_u,
            "attention": sum(not it["resolved"] for it in items),
            "attention_items": [{k: v for k, v in it.items() if k != "pos"} for it in items],
            "chapters": [{"index": i, "title": c["title"], "part": c.get("part"), "chars": c["end"] - c["start"],
                          "anchor": per[i][0]["start"] if per[i] else None,
                          "utterances": len(per[i]), "made": len(per[i]) if states[i] == "done" else done[i],
                          "state": states[i], "playable": states[i] == "done" or i in earlier, "outdated": i in earlier}
                         for i, c in enumerate(book["chapters"])],
            "voice_id": gs.narrator_voice_id if gs else "",
            "use_cast": wp["use_cast"],
            "listening": self._listening(work_id, plan),
            "preview_chapters": len(preview),
            "voice_pinned": bool(wp["voice_id"]),
            "cast_lines": sum(v != gs.narrator_voice_id for v in gs.voices.values()) if gs else 0,
            "settings": {"batch_size": wp["batch_size"], "pause_ms": wp["pause_ms"]},
            "progress": {
                "state": state, "scope": scope,
                "chapter_now": pending[0] if pending else None,
                "chapters_done": sum(states[i] == "done" for i in target), "chapters_target": len(target),
                "utterances_done": target_done, "utterances_target": target_u,
                "eta_sec": round(rate * (target_u - target_done)) if rate and alive else None,
                "rest_sec": round(rate * all_left) if rate else None,
                "wait": {"reason": "preparing_voice"} if preparing else {"reason": waiting.get("wait_reason")} if waiting else None,
                "error": error,
            },
            "m4b_ready": chapters_done > 0 and not alive,
            "m4b": self.m4b_state(work_id) if not alive else {"state": "none", "error": None, "previous": self._m4b_old(work_id)},
            "fake_audio": self.fake,
        }

    def summary(self, work_id: str, d: dict | None = None) -> dict:
        d = d or self.detail(work_id)
        position = d["listening"].get("position")
        target = position["chapter"] if position else next((ch["index"] for ch in d["chapters"] if ch["utterances"]), None)
        playable = target is not None and d["chapters"][target]["playable"]
        return {k: d[k] for k in ("id", "title", "created", "state", "chars", "chapters_total", "chapters_done",
                                  "attention", "fake_audio")} | {"progress": d["progress"], "has_position": bool(position),
                                                              "playable": playable, "finished": bool(position and position.get("book_end"))}

    def list(self, with_detail: bool = False) -> list:
        """Newest first. `with_detail`: pairs (summary, detail), for a caller that reads more of each book."""
        out = []
        for w in self.store.list_works(self.owner):
            if self.store.get_book(self.owner, w["id"]) is not None:
                d = self.detail(w["id"])
                out.append((self.summary(w["id"], d), d) if with_detail else self.summary(w["id"], d))
        return out[::-1]

    # ------------------------------------------------------------ narration runner

    def start(self, work_id: str, scope: str = "chapter", *, host_auth: str | None = None, edit: dict | None = None,
              rebuild_line: str | None = None) -> dict:
        """Read one chapter again after a fix of one line (`edit`: another voice or take; `rebuild_line`: its speaker
        changed), or go on with such a run after a stop. Everything else is started by the production flow.
        `host_auth`: the Authorization value the Host put on this request (short-lived). It is used once,
        to open the Host Job; the run then holds only that job's own credential (memory only)."""
        if scope != "chapter":
            raise WorkspaceError("invalid_request")
        self._book(work_id)
        with self._lock:
            self._require_idle(work_id)
            wp = self.work_prefs(work_id)
            if rebuild_line is not None:
                ci = next((i for i, rows in enumerate(self._plan(work_id)["per"])
                           if any(u["id"] == rebuild_line and u["kind"] in ("dialogue", "thought") for u in rows)), None)
                if ci is None:
                    raise WorkspaceError("not_found", status=404)
                wp["chapter"] = ci
            elif edit:
                self._retake(work_id, wp, edit)
            elif wp["scope"] != "chapter" or wp["chapter"] not in range(len(self._plan(work_id)["per"])):
                raise WorkspaceError("invalid_request")
            wp["scope"] = scope
            if not wp["voice_id"]:
                wp["voice_id"] = self.default_voice()
            if not wp["voice_id"]:
                raise WorkspaceError("voice_required")
            host_job = None if self.fake else self._open_host_job(work_id, host_auth)
            self.store.set_prefs(self.owner, f"work:{work_id}", wp)
            gs = self.gen_settings(work_id)
            stop = threading.Event()
            thread = threading.Thread(target=self._run, args=(work_id, [wp["chapter"]], gs, stop, host_job), daemon=True,
                                      name=f"taleforge-narrate-{work_id[:8]}")
            self._runs[work_id] = {"thread": thread, "stop": stop, "scope": scope, "preparing": False, "error": None, "active": True}
            thread.start()
        return self.detail(work_id)

    def narrate(self, work_id: str, chapters: list, stop: threading.Event, host_job=None, *, mark: str | None = None,
                batch_size: int | None = None, pause_ms: int | None = None) -> tuple[str, str | None]:
        """The flow's `narration` step: read `chapters` (indexes) in this thread. Returns ("succeeded" | "canceled" |
        "failed", error code).
        `mark`: read them again although their audio exists ("redo"). The new audio is made under this mark and a
        chapter changes over to it when it is complete, so a run that is stopped, fails or is cut by a restart leaves
        every chapter it has not finished as it was; going on with the same mark uses what was already made."""
        per = self._plan(work_id)["per"]
        with self._lock:
            wp = self.work_prefs(work_id)
            wp["scope"], wp["targets"] = "chapters", list(chapters)
            if batch_size is not None:
                wp["batch_size"] = max(1, min(int(batch_size), generate.BATCH_MAX))
            if pause_ms is not None:
                wp["pause_ms"] = max(0, min(int(pause_ms), 3000))
            if not wp["voice_id"]:
                wp["voice_id"] = self.default_voice()
            make_voice = not wp["voice_id"]       # nobody has chosen a narrator yet: the run makes one first
            if make_voice and (self.make_narrator_fn is None or self.fake or host_job is None):
                return "failed", "voice_required"
            self.store.set_prefs(self.owner, f"work:{work_id}", wp)
            pending = (mark, [self._range_of(per[i]) for i in chapters]) if mark else None
            gs = None if make_voice else self.gen_settings(work_id, pending=pending)
            run = {"thread": threading.current_thread(), "stop": stop, "scope": "chapters", "targets": list(chapters),
                   "preparing": make_voice, "error": None, "active": True, "left": list(chapters) if mark else None, "made": 0}
            self._runs[work_id] = run
        try:
            return self._run(work_id, list(chapters), gs, stop, host_job, pending)
        finally:
            run["active"] = False

    def _keep_redo(self, work_id: str, index: int, mark: str):
        """A chapter read again is complete: from now on its new audio is the chapter's audio."""
        with self._lock:
            a, b = self._range_of(self._plan(work_id)["per"][index])
            wp = self.work_prefs(work_id)
            wp["redo"] = [r for r in wp["redo"] if r[1] <= a or r[0] >= b] + [[a, b, mark]]
            self.store.set_prefs(self.owner, f"work:{work_id}", wp)

    def _files_of(self, work_id: str, index: int) -> set:
        """The audio this chapter is made of right now: its own file and the files of its lines."""
        gs, us = self.gen_settings(work_id), self._plan(work_id)["per"][index]
        return {generate.chapter_path(self.root, work_id, index, us, gs), *(generate.audio_path(self.root, work_id, u, gs) for u in us)}

    def _drop_replaced(self, work_id: str, old: set):
        """A chapter was read again and changed over: its earlier audio is removed (a long book read again would
        otherwise keep every earlier reading). Only the files the chapter was made of a moment ago, and none that
        anything still uses: audio of another voice or take (a cast put back finds it again), of other chapters, and
        the M4Bs (files of their own) are not touched. A listener in the middle of the earlier file keeps the file
        that is open; the next request gets the new one."""
        gs, per = self.gen_settings(work_id), self._plan(work_id)["per"]
        used = {generate.audio_path(self.root, work_id, u, gs) for us in per for u in us}
        used |= {generate.chapter_path(self.root, work_id, ci, us, gs) for ci, us in enumerate(per)}
        for path in old - used:
            try:
                path.unlink(missing_ok=True)
                if path.parent.name == "chapters":
                    path.with_suffix(".json").unlink(missing_ok=True)      # what described it (`_keep`)
            except OSError:
                pass                                    # it stays: losing space is better than losing a run

    def redone(self, work_id: str, index: int, mark: str) -> bool:
        """Whether this chapter was already read again under `mark` (a stopped redo does not read it twice)."""
        us = self._plan(work_id)["per"][index]
        return bool(us) and all(r == mark for r in (self._redo_marks(work_id, self.work_prefs(work_id)["redo"]).get(u["id"]) for u in us))

    def _open_host_job(self, work_id: str | None, host_auth: str | None, kind: str = "", *, detached: bool = False):
        """One Host Job per run (always local_only). None when the Host route is not configured: the run
        then fails at the first batch with the existing named reason (not_configured)."""
        if not host_auth or not self.settings.host_url:
            return None
        work = self.store.get_work(self.owner, work_id) if work_id else None
        title = "TaleForge: " + (f"{kind}: " if kind and work_id else kind) + clean_title(work["title"] if work else "")
        try:
            return HostRuntime(self.settings.host_url, transport=self._host_transport).open_job(host_auth, title, detached=detached)
        except DelegationError as e:
            raise WorkspaceError(e.code, "the Host is not reachable", status=502) from e
        except HostError as e:
            raise WorkspaceError("host_job_refused", e.code, status=502 if (e.status or 0) >= 500 else 403) from e

    _host_transport = None  # tests inject an httpx.MockTransport

    # ------------------------------------------------------------ which LLM judges the speakers

    def llm_choice(self, authorization: str | None) -> dict:
        """The local LLMs of ControlDeck and the one in use. `authorization` is the credential of the request in hand
        (used once, kept nowhere). A saved model that ControlDeck no longer lists is given up for the default, and the
        answer says so once (`removed`). When the list cannot be read the saved choice is kept as it is."""
        saved = self.ui_prefs()["llm_model"]
        out = {"source": "unavailable", "models": [], "selected": saved, "recommended": "", "removed": None, "reason": None}
        if self.fake or not authorization or not self.settings.host_url:
            return {**out, "reason": "not_configured"}
        try:
            models = host_models(self.settings.host_url, authorization, transport=self._host_transport)
        except AIUnavailable as e:
            return {**out, "reason": e.code}
        if saved and all(m["alias"] != saved for m in models):
            self.set_ui_prefs({"llm_model": ""})
            out.update(selected="", removed=saved)
        return {**out, "source": "host", "recommended": speaker_models.recommend(models),
                "models": [{**m, "accuracy": speaker_models.accuracy(m)} for m in models]}

    def stop(self, work_id: str) -> dict:
        run = self._runs.get(work_id)
        if run and run["thread"].is_alive():
            run["stop"].set()
        return self.detail(work_id)

    def wait(self, work_id: str, timeout: float = 30.0) -> None:
        run = self._runs.get(work_id)
        if run:
            run["thread"].join(timeout)

    make_narrator_fn = None                            # CV studio: (host_job) -> voice id of a narrator made by the server

    def _prepare_narrator(self, work_id: str, host_job, pending=None):
        """The first book of a new user: no voice exists, so one is made and becomes the default narrator."""
        with self._narrator_lock:                      # two books started together share one narrator
            voice = self.default_voice()
            if not voice:
                host_job.progress(0, 1, "designing", force=True)
                voice = self.make_narrator_fn(host_job)
                self.set_ui_prefs({"narrator_voice_id": voice})
        with self._lock:
            wp = self.work_prefs(work_id)
            wp["voice_id"] = wp["voice_id"] or voice
            self.store.set_prefs(self.owner, f"work:{work_id}", wp)
            self._runs[work_id]["preparing"] = False
        return self.gen_settings(work_id, pending=pending)

    def _run(self, work_id: str, chapters: list, gs, stop: threading.Event, host_job=None, pending=None) -> tuple[str, str | None]:
        delegation, fetch_audio, job_id = self.delegation, self.fetch_audio, "fake-host-job"
        should_stop, progress = stop.is_set, None
        if self.fake:
            delegation = _Paced(self.delegation, self.settings.fake_delay_ms / 1000, stop)
        elif host_job is not None:
            delegation = HostDelegation(self.settings.host_url, host_job.authorization, transport=self._host_transport)
            fetch_audio, job_id = host_job.fetch_audio, host_job.id
            should_stop = lambda: stop.is_set() or host_job.cancel_requested()  # noqa: E731
            progress = host_job.progress
        else:
            job_id = ""
        run, per = self._runs[work_id], self._plan(work_id)["per"]
        kept = [0]

        def on_progress(done, total):
            run["made"] = max(0, done - kept[0])
            if progress:
                progress(done, total)

        def on_chapter(index):
            if pending:
                old = self._files_of(work_id, index)
                self._keep_redo(work_id, index, pending[0])
                self._drop_replaced(work_id, old)
                kept[0] += len(per[index])
                run["left"] = [i for i in run["left"] if i != index]
                run["made"] = 0
            self._keep(work_id, index, gs)          # this reading is the chapter's from now on; the one before it goes
        status, error, result, code = "failed", "narration failed", None, "chapter_failed"
        try:
            if gs is None:
                gs = self._prepare_narrator(work_id, host_job, pending)
            if should_stop():
                status = "canceled"
                return status, None
            r = generate.run(self.store, self.owner, work_id, delegation, fetch_audio, gs, self.root, job_id,
                             chapters=chapters, should_stop=should_stop, progress=on_progress, on_chapter=on_chapter)
            ok = all(c["ok"] for c in r["chapters"]) and not r["aborted"]
            status = "canceled" if r["stopped"] else "succeeded" if ok else "failed"
            error = (r["aborted"] or "a chapter failed")[:300]
            if r["aborted"]:
                code = r["aborted"].split(":")[0]
            elif not ok:
                code = self._batch_error(work_id, r["book_job"]) or code
            result = {"chapters": len(r["chapters"]), "ok": sum(1 for c in r["chapters"] if c["ok"])}
        except Exception as e:  # keep the tree resumable whatever happened; never log book text
            log.error("narration run failed: %s", type(e).__name__)
            error = type(e).__name__
            code = e.code if isinstance(e, DelegationError) else "voice_failed" if run["preparing"] else "internal_error"
            if run["preparing"]:      # no narration job exists yet to carry the reason: the screen reads it here
                run["error"] = error = code
            for j in jobs.for_work(self.store, self.owner, work_id):
                if j["state"] in ("running", "waiting") and j["kind"] in jobs.NARRATION:
                    try:
                        jobs.transition(self.store, self.owner, j["id"], "interrupted")
                    except jobs.JobError:
                        pass
        finally:
            run["active"] = False
            if host_job is not None:
                host_job.finish(status, result=result, error=error)
        return status, None if status != "failed" else code

    def _batch_error(self, work_id: str, book_job: str) -> str | None:
        """The named reason of the first batch that failed in this run (the code a delegation gave), if it has one."""
        for chapter in jobs.children(self.store, self.owner, book_job):
            for batch in jobs.children(self.store, self.owner, chapter["id"]):
                m = re.match(r"([a-z][a-z0-9_]{2,63}): ", batch.get("error") or "") if batch["state"] == "failed" else None
                if m:
                    return m.group(1)
        return None

    # ------------------------------------------------------------ results

    def chapter_audio(self, work_id: str, index: int, kept: bool = True) -> Path:
        """`kept`: when the chapter has no audio for what it is now, its last complete reading (see `script`)."""
        try:
            return self._chapter_file(work_id, index, self.gen_settings(work_id))
        except WorkspaceError:
            earlier = self._kept(work_id, index) if kept else None
            if earlier is None:
                raise
            return earlier[0]

    def _chapter_file(self, work_id, index, gs):
        plan = self._plan(work_id)
        if gs is None or not 0 <= index < len(plan["per"]):
            raise WorkspaceError("not_found", status=404)
        path = generate.chapter_path(self.root, work_id, index, plan["per"][index], gs)
        if not path.exists():
            raise WorkspaceError("not_found", status=404)
        return path

    # The M4B is built by a job (encoding a long book takes minutes); the download only serves the finished file.

    def _m4b_target(self, work_id: str):
        work = self.store.get_work(self.owner, work_id)
        plan = self._plan(work_id)
        gs = self.gen_settings(work_id)
        if work is None or gs is None:
            raise WorkspaceError("not_found", status=404)
        parts = [generate.chapter_path(self.root, work_id, ci, us, gs) for ci, us in enumerate(plan["per"])]
        ready = [item for ch, p in zip(plan["book"]["chapters"], parts, strict=True) if p.exists()
                 for item in (p.name, ch["title"])]
        if not ready:
            raise WorkspaceError("nothing_to_export", status=409)
        title = clean_title(work["title"])
        key = hashlib.sha256("\0".join([work["title"], *ready]).encode()).hexdigest()[:16]
        return (self.root / work_id / "export" / f"{key}.m4b").absolute(), title, gs, key

    def _m4b_job(self, work_id: str, key: str) -> dict | None:
        """The newest build of this set of chapters (a build asked again has a key of its own behind the same prefix)."""
        op = f"export:{work_id}:{key}"
        rows = [j for j in jobs.for_work(self.store, self.owner, work_id, "export")
                if j["operation_key"] == op or j["operation_key"].startswith(op + ":")]
        return max(rows, key=lambda j: j["created"]) if rows else None

    def _m4b_previous(self, work_id: str, current: Path | None) -> Path | None:
        """The M4B made last, when it is not the one for the chapters finished now: it stays until a new one is built."""
        try:
            files = [p for p in (self.root / work_id / "export").iterdir() if p.suffix == ".m4b" and p != current]
        except OSError:
            return None
        return max(files, key=lambda p: p.stat().st_mtime, default=None)

    def _m4b_old(self, work_id: str, current: Path | None = None) -> dict | None:
        old = current if current and current.exists() else self._m4b_previous(work_id, current)
        return {"at": old.stat().st_mtime} if old else None

    def m4b_state(self, work_id: str) -> dict:
        """none | building | ready | failed | interrupted, for the set of chapters finished right now. `previous`: an
        M4B of an earlier set can still be taken (`GET …/m4b?previous=true`) while the new one is not there."""
        try:
            out, _title, _gs, key = self._m4b_target(work_id)
        except WorkspaceError:
            return {"state": "none", "error": None, "previous": self._m4b_old(work_id)}
        job = self._m4b_job(work_id, key)
        t = self._exports.get(work_id)
        unfinished = bool(job and job["state"] in ("queued", "running"))
        if unfinished and t and t.is_alive():
            state, error = "building", None
        elif out.exists():
            return {"state": "ready", "error": None, "previous": None}
        elif job is None:
            state, error = "none", None
        elif job["state"] == "failed":
            state, error = "failed", {"code": (job.get("error") or "export_failed").split(":")[0]}
        else:
            state, error = "interrupted" if unfinished or job["state"] == "interrupted" else "none", None
        return {"state": state, "error": error, "previous": self._m4b_old(work_id, out)}

    def start_m4b(self, work_id: str, *, force: bool = False, flow: bool = False) -> dict:
        """`force`: build it again although it is there (the earlier file stays until the new one is complete).
        `flow`: called by the production flow, which holds this book itself."""
        with self._lock:
            if self.running(work_id) or (not flow and self.flow_busy_fn(work_id)):
                raise WorkspaceError("busy", status=409)
            out, title, gs, key = self._m4b_target(work_id)
            t = self._exports.get(work_id)
            if (force or not out.exists()) and not (t and t.is_alive()):
                again = force and out.exists()
                job = jobs.create(self.store, self.owner, work_id, "export",
                                  f"export:{work_id}:{key}" + (f":{uuid.uuid4().hex}" if again else ""), key, total=1)
                if job["state"] == "succeeded":          # its file was removed: a build of its own
                    job = jobs.create(self.store, self.owner, work_id, "export", f"export:{work_id}:{key}:{uuid.uuid4().hex}", key, total=1)
                if job["state"] == "running":            # left behind by a worker that is gone
                    jobs.transition(self.store, self.owner, job["id"], "interrupted")
                    job["state"] = "interrupted"
                if job["state"] in ("failed", "interrupted"):
                    jobs.transition(self.store, self.owner, job["id"], "queued")
                jobs.transition(self.store, self.owner, job["id"], "running")
                t = threading.Thread(target=self._run_m4b, args=(work_id, job["id"], out, title, gs), daemon=True,
                                     name=f"taleforge-m4b-{work_id[:8]}")
                self._exports[work_id] = t
                t.start()
        return self.detail(work_id)

    def _run_m4b(self, work_id: str, job_id: str, out: Path, title: str, gs):
        error = None
        try:
            out.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if out.exists():                             # built again: the earlier file is served until this one is whole
                again = out.parent / "again" / out.name
                shutil.rmtree(again.parent, ignore_errors=True)
                again.parent.mkdir(mode=0o700)
                generate.export_m4b(self.store, self.owner, work_id, again, title, gs, self.root)
                os.replace(again, out)
                shutil.rmtree(again.parent, ignore_errors=True)
            else:
                generate.export_m4b(self.store, self.owner, work_id, out, title, gs, self.root)   # appears only when complete
            for old in out.parent.glob("*.m4b"):         # the earlier M4B was kept for exactly this long
                if old != out:
                    old.unlink(missing_ok=True)
        except ValueError as e:
            error = "export_too_large" if "too large" in str(e) else "export_failed"
        except Exception as e:  # noqa: BLE001
            log.error("m4b export failed: %s", type(e).__name__)
            error = "export_failed"
        try:
            jobs.transition(self.store, self.owner, job_id, "failed" if error else "succeeded", error=error, done=0 if error else 1)
        except jobs.JobError:
            pass

    def wait_m4b(self, work_id: str, timeout: float | None = 60.0):
        t = self._exports.get(work_id)
        if t:
            t.join(timeout)

    def m4b_failure(self, work_id: str) -> str | None:
        """The reason the newest build for the chapters finished now failed (also one that was to replace a file that
        is still there), else None."""
        try:
            job = self._m4b_job(work_id, self._m4b_target(work_id)[3])
        except WorkspaceError:
            return None
        return (job.get("error") or "export_failed").split(":")[0] if job and job["state"] == "failed" else None

    def m4b(self, work_id: str, previous: bool = False) -> tuple[Path, str]:
        """The M4B of the chapters finished now; with `previous`, else the one made last (see `m4b_state`)."""
        work = self.store.get_work(self.owner, work_id)
        if work is None:
            raise WorkspaceError("not_found", status=404)
        try:
            out = self._m4b_target(work_id)[0]
        except WorkspaceError:
            if not previous:
                raise
            out = None
        if out is None or not out.exists():
            out = self._m4b_previous(work_id, out) if previous else None
        if out is None:
            raise WorkspaceError("m4b_not_ready", status=409)
        return out, clean_title(work["title"])

    # ------------------------------------------------------------ everything that is going on (the Activity tab)

    def activity_items(self):
        out = [{"kind": "import", "id": i["id"], "title": i["name"], "state": "running" if i["state"] == "running" else "failed",
                "progress": None, "error": i["error"]} for i in self.imports()]
        for w in self.list():
            p = w["progress"]
            if w["state"] in ("generating", "paused", "failed"):
                out.append({"kind": "narration", "id": w["id"], "work_id": w["id"], "title": w["title"],
                            "state": {"generating": "running", "paused": "paused", "failed": "failed"}[w["state"]],
                            "progress": p["utterances_done"] / p["utterances_target"] if p["utterances_target"] else None,
                            "error": p["error"], "stopping": p["state"] == "stopping"})
            m = self.m4b_state(w["id"]) if w["chapters_done"] and w["state"] != "generating" else {"state": "none"}
            if m["state"] in ("building", "failed", "interrupted"):
                out.append({"kind": "m4b", "id": f"m4b-{w['id']}", "work_id": w["id"], "title": w["title"],
                            "state": {"building": "running", "failed": "failed", "interrupted": "paused"}[m["state"]],
                            "progress": None, "error": m.get("error")})
        return out


class _Paced:
    """Fake only: wait a little per batch so progress, stop and continue can be watched on screen."""

    def __init__(self, inner, delay: float, stop: threading.Event):
        self.inner, self.delay, self.stop = inner, delay, stop

    def call(self, *args, **kwargs):
        if self.delay:
            time.sleep(self.delay)
        return self.inner.call(*args, **kwargs)


def _no_receiver(item, utterance) -> bytes:
    raise DelegationError("audio receiver is not connected yet", code="audio_receiver_not_connected")
