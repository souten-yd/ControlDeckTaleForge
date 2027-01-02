"""Narration job: book -> chapter -> batch, one `sonic.generate.batch` delegation per batch.

Rules: every delegated call is local_only (imported books may be purchased); default is the first
chapter only; resume skips succeeded batches and only the missing utterances of a failed batch are
sent again; finished audio is written (atomically) before the job is marked done.
`fetch_audio(item, utterance) -> bytes` receives one result item of the batch answer (asset id / grant)
and returns WAV bytes. The real receiver is wired at the live integration (see docs/implementation-status).
"""
from array import array
import sys
import hashlib
import math
import io
import os
import subprocess
from pathlib import Path
import tempfile
import wave
from dataclasses import dataclass, field, replace
from typing import Callable

from . import jobs, utterances
from .audio_package import package
from .delegation import DelegationError, DelegationUnavailable
from .store import Store

ADDON, KIND, CONTRIBUTION = "sonic-forge", "agent_tools", "sonic.generate.batch"
BATCH_MAX = 50  # SonicForge schema maxItems
# One line takes 5-10 s on the real machine and one Host call may last 600 s: a full 50 would run into that limit, and
# progress and "stop" only move between batches. 12 lines are about a minute or two.
BATCH_DEFAULT = 12


@dataclass(frozen=True)
class GenerateSettings:
    narrator_voice_id: str
    batch_size: int = BATCH_DEFAULT
    max_chars: int = utterances.MAX_CHARS
    pause_ms: int = 350
    quality: str = "balanced"
    # utterance id -> voice id for the lines a cast character reads (CV studio). Everything else: the narrator.
    voices: dict = field(default_factory=dict)
    takes: dict = field(default_factory=dict)
    # utterance id -> the mark of the run that read its chapter again (the flow's "redo"). Empty unless somebody asked.
    redo: dict = field(default_factory=dict)

    def __post_init__(self):
        if not self.narrator_voice_id:
            raise ValueError("narrator_voice_id is required (an unset voice changes between utterances)")
        if not 1 <= self.batch_size <= BATCH_MAX:
            raise ValueError("batch_size must be 1-50")


def voice_of(u, s: GenerateSettings) -> str | tuple[str, ...]:
    return s.voices.get(u["id"]) or s.narrator_voice_id


def _voice_key(voice):
    # Mix revisions invalidate the combined clip and its chapter but retain individual takes.
    return f"ensemble-v2:{voice}" if isinstance(voice, tuple) else voice


def _cast_key(us, s: GenerateSettings) -> str:
    """What the cast adds to a key over these utterances. Empty without a cast, so keys made before stay valid."""
    pairs = [f"{u['id']}={_voice_key(s.voices[u['id']])}" for u in us if s.voices.get(u["id"])]
    pairs.extend(f"take:{u['id']}={s.takes[u['id']]}" for u in us if u["id"] in s.takes)
    pairs.extend(f"redo:{u['id']}={s.redo[u['id']]}" for u in us if u["id"] in s.redo)
    return hashlib.sha256("\0".join(pairs).encode()).hexdigest()[:12] if pairs else ""


def _tag(u, s: GenerateSettings):
    # the audio key holds the voice that reads this utterance: a changed cast remakes only the lines it touches
    take = s.takes.get(u["id"], "") + (f"/{s.redo[u['id']]}" if u["id"] in s.redo else "")
    return hashlib.sha256(f"{u['speak']}\0{_voice_key(voice_of(u, s))}\0{s.quality}{take}".encode()).hexdigest()[:8]


def audio_path(root: Path, work_id: str, u, s: GenerateSettings) -> Path:
    return root / work_id / "audio" / f"{u['id']}-{_tag(u, s)}.wav"


def chapter_path(root: Path, work_id: str, ci: int, us, s: GenerateSettings) -> Path:
    key = utterances.digest(us, f"{s.narrator_voice_id}{s.quality}{s.pause_ms}{_cast_key(us, s)}")
    return root / work_id / "chapters" / f"c{ci + 1:03d}-{key}.wav"


def _write_atomic(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tf-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def pcm_frames(clip: wave.Wave_read) -> int:
    """Read a fresh clip's duration. A pipe WAV can declare 0xffffffff data bytes."""
    frames = clip.getnframes()
    width = clip.getnchannels() * clip.getsampwidth()
    if frames <= 0x10000000 and frames != 0xffffffff // width:
        return frames
    # Stream in bounded blocks, even when the header claims several GiB.
    size = 0
    while block := clip.readframes(65536):
        size += len(block)
    return size // width


def _check_wav(data: bytes):
    try:
        with wave.open(io.BytesIO(data), "rb") as w:
            if pcm_frames(w) < w.getframerate() // 50 or w.getsampwidth() != 2:
                raise ValueError("empty or non-PCM16 audio")
    except (wave.Error, EOFError) as e:
        raise ValueError("not a WAV") from e


def _pcm16(data: bytes) -> bytes:
    """PCM16 WAV as is; anything else the engine may return (float WAV, other codecs) is converted once
    to PCM16 mono at its own rate (ffmpeg, fixed argv, no files). A conversion that fails is an item failure."""
    try:
        _check_wav(data)
        return data
    except ValueError:
        pass
    return _convert_pcm16(data)


def _convert_pcm16(data: bytes, channels=1, rate=None) -> bytes:
    target = ["-ar", str(rate)] if rate else []
    try:
        out = subprocess.run(["/usr/bin/ffmpeg", "-nostdin", "-v", "error", "-i", "pipe:0", "-map", "0:a:0",
                              "-c:a", "pcm_s16le", "-ac", str(channels), *target, "-f", "wav", "pipe:1"], input=data, timeout=120,
                             capture_output=True, check=True, env={"PATH": "/usr/bin", "LC_ALL": "C"}).stdout
    except (subprocess.SubprocessError, OSError) as e:
        raise ValueError("audio could not be converted") from e
    _check_wav(out)
    return out


def assemble_chapter(parts: list[Path], out: Path, pause_ms: int):
    fmt, frames_out = None, bytearray()
    for p in parts:
        with wave.open(str(p), "rb") as w:
            params = (w.getnchannels(), w.getsampwidth(), w.getframerate())
            if fmt is None:
                fmt = params
            elif fmt != params:
                raise ValueError("utterance audio formats differ")
            if frames_out:
                frames_out += b"\0" * (fmt[0] * fmt[1] * (fmt[2] * pause_ms // 1000))
            frames_out += w.readframes(w.getnframes())
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(fmt[0]); w.setsampwidth(fmt[1]); w.setframerate(fmt[2])
        w.writeframes(bytes(frames_out))
    _write_atomic(out, buf.getvalue())


def _begin(store, owner, job) -> bool:
    """Move a job to running. False when there is nothing to do (already succeeded)."""
    st = job["state"]
    if st == "succeeded":
        return False
    if st in ("failed", "interrupted"):
        jobs.transition(store, owner, job["id"], "queued")
        st = "queued"
    if st != "queued":
        raise jobs.JobError(f"job is {st}")
    jobs.transition(store, owner, job["id"], "running")
    return True


def _finish(store, owner, job_id, ok, error=None, done=None):
    jobs.transition(store, owner, job_id, "succeeded" if ok else "failed", error=error, done=done)


def _take(data: bytes, *, target=None):
    """Validate one voice before caching or mixing, including streamed WAVs."""
    try:
        with wave.open(io.BytesIO(data), "rb") as clip:
            fmt = clip.getnchannels(), clip.getframerate()
            if clip.getsampwidth() != 2 or fmt[0] not in (1, 2) or not 8000 <= fmt[1] <= 48000:
                raise ValueError("invalid voice format")
            n = clip.getnframes()
            pcm = clip.readframes(n)
    except (wave.Error, EOFError) as exc:
        raise ValueError("invalid voice audio") from exc
    width = 2 * fmt[0]
    if len(pcm) % width or (n != 0xffffffff // width and len(pcm) != n * width):
        raise ValueError("truncated voice")
    if len(pcm) // width < fmt[1] // 50 or not any(pcm):
        raise ValueError("empty or silent voice")
    if target and fmt != target:
        return _take(_convert_pcm16(data, *target))
    return fmt, pcm


def _usable_part(path):
    try:
        _take(path.read_bytes())
        return True
    except (ValueError, OSError):
        return False


def mix_voices(paths):
    """Align starts, zero-pad shorter voices, and use one bounded gain for the entire take."""
    source_energy = 0
    total = array("i")
    fmt = None
    for path in paths:
        fmt, pcm = _take(path.read_bytes(), target=fmt)
        samples = array("h")
        samples.frombytes(pcm)
        if sys.byteorder != "little":
            samples.byteswap()
        if len(samples) > len(total):
            total.extend(array("i", [0]) * (len(samples) - len(total)))
        for i, sample in enumerate(samples):
            total[i] += sample
            source_energy += sample * sample
    energy = sum(x * x for x in total)
    peak = max(map(abs, total), default=0)
    if not peak:
        raise ValueError("silent ensemble")
    # Equal-power summing for unrelated voices. Don't amplify correlated voices
    # or cancellation, and leave about 1 dB of peak headroom for AAC encoding.
    gain = min(1 / math.sqrt(len(paths)), math.sqrt(source_energy / (len(paths) * energy)), 29200 / peak)
    mixed = array("h", (round(sample * gain) for sample in total))
    if sys.byteorder != "little":
        mixed.byteswap()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setnchannels(fmt[0])
        out.setframerate(fmt[1])
        out.setsampwidth(2)
        out.writeframes(mixed.tobytes())
    return buf.getvalue()


def _run_batch(store, owner, work_id, delegation, fetch_audio, s, root, host_job_id, bjob, chunk, should_stop):
    """An ensemble can span several Host requests. None signals a stop between requests."""
    if not _begin(store, owner, bjob):
        return True, None
    pending, mixes, errors = [], [], []
    for u in chunk:
        dest = audio_path(root, work_id, u, s)
        if dest.exists():
            continue
        voice = voice_of(u, s)
        parts = []
        for vid in voice if isinstance(voice, tuple) else [voice]:
            part = audio_path(root, work_id, u, replace(s, voices={u["id"]: vid}))
            parts.append(part)
            if not part.exists() or not _usable_part(part):
                pending.append((u, vid, part))
        if len(parts) > 1:
            mixes.append((dest, parts))
    for start in range(0, len(pending), s.batch_size):
        if start and should_stop and should_stop():
            jobs.transition(store, owner, bjob["id"], "interrupted")
            return None
        group = pending[start:start + s.batch_size]
        items = [{"task": "speech.tts.synthesize", "input": {"text": u["speak"], "voice_id": vid},
                  "quality": s.quality, "content_language": "ja", "output": {"format": "wav"}}
                 for u, vid, _ in group]
        try:
            answer = delegation.call(ADDON, KIND, CONTRIBUTION, {"items": items},
                                     job_id=host_job_id, local_only=True)
        except DelegationError as e:
            _finish(store, owner, bjob["id"], False, error=f"{e.code}: {e}"[:300])
            if isinstance(e, DelegationUnavailable):
                raise
            return False, e.code
        results = answer.get("items") if isinstance(answer, dict) else None
        for i, (u, _, part) in enumerate(group):
            item = results[i] if isinstance(results, list) and i < len(results) and isinstance(results[i], dict) else {}
            if item.get("status") != "succeeded":
                errors.append(str((item.get("error") or {}).get("code") or item.get("status") or "no_result"))
                continue
            try:
                data = _pcm16(fetch_audio(item, u))
                if isinstance(voice_of(u, s), tuple):
                    _take(data)
                _write_atomic(part, data)
            except (ValueError, OSError, DelegationError) as e:
                errors.append(f"audio_{type(e).__name__}")
    for dest, parts in mixes:
        if all(part.exists() for part in parts):
            try:
                _write_atomic(dest, mix_voices(parts))
            except (ValueError, OSError, wave.Error, EOFError) as e:
                errors.append(f"mix_{type(e).__name__}")
    if errors:
        done = sum(audio_path(root, work_id, u, s).exists() for u in chunk)
        _finish(store, owner, bjob["id"], False, error=f"{len(chunk)-done}/{len(chunk)} items failed: {sorted(set(errors))}"[:300], done=done)
        return False, errors[0]
    _finish(store, owner, bjob["id"], True, done=len(chunk))
    return True, None


def select_chapters(book, chapters) -> list[int]:
    n = len(book["chapters"])
    if chapters == "first":
        return [0]
    if chapters == "all":
        return list(range(n))
    if not chapters or any(not isinstance(i, int) or not 0 <= i < n for i in chapters):
        raise ValueError("unknown chapter index")
    return sorted(set(chapters))


def run(store: Store, owner: str, work_id: str, delegation, fetch_audio: Callable, settings: GenerateSettings,
        root: Path, host_job_id: str, chapters="first", should_stop: Callable[[], bool] | None = None,
        progress: Callable[[int, int], None] | None = None,
        on_chapter: Callable[[int], None] | None = None) -> dict:
    """Generate narration for the selected chapters (default: the first one only). Safe to call again.

    `should_stop` is asked before every batch. When it answers true the run pauses: the batch in
    flight has already finished and is kept, the chapter and the book become `interrupted`, and
    calling `run` again with the same selection continues from the next batch.
    `progress(done, total)` (utterances of the selected chapters) is called after every batch.
    `on_chapter(index)` is called when a chapter's audio is complete (before the next chapter begins)."""
    book = store.get_book(owner, work_id)
    if book is None:
        raise jobs.JobError("book not imported")
    us = utterances.split_book(book, max_chars=settings.max_chars)
    sel = select_chapters(book, chapters)
    book_key = utterances.digest(us, f"{settings.narrator_voice_id}{settings.quality}{settings.batch_size}{_cast_key(us, settings)}")
    bjob = jobs.create(store, owner, work_id, "book", f"book:{work_id}:{book_key}:{sel}", book_key, total=len(sel))
    started_book = _begin(store, owner, bjob)
    report, aborted, stopped = [], None, False
    total_utts = sum(1 for u in us if u["chapter"] in sel)
    done_utts = 0
    for ci in sel:
        if should_stop and should_stop():
            stopped = True
            break
        cus = [u for u in us if u["chapter"] == ci]
        ckey = utterances.digest(cus, f"{settings.narrator_voice_id}{settings.quality}{settings.batch_size}{_cast_key(cus, settings)}")
        chunks = [cus[i:i + settings.batch_size] for i in range(0, len(cus), settings.batch_size)]
        cjob = jobs.create(store, owner, work_id, "chapter", f"chapter:{work_id}:{ci}:{ckey}", ckey,
                           parent_id=bjob["id"], total=len(chunks))
        c_started = _begin(store, owner, cjob)
        failed = 0
        for bi, chunk in enumerate(chunks):
            if aborted:
                failed += 1
                continue
            if should_stop and should_stop():
                stopped = True
                break
            bk = utterances.digest(chunk, f"{settings.narrator_voice_id}{settings.quality}{_cast_key(chunk, settings)}")
            batch = jobs.create(store, owner, work_id, "batch", f"batch:{work_id}:{ci}:{bi}:{bk}", bk,
                                parent_id=cjob["id"], total=len(chunk))
            try:
                outcome = _run_batch(store, owner, work_id, delegation, fetch_audio, settings, root,
                                     host_job_id, batch, chunk, should_stop)
                if outcome is None:
                    stopped = True
                    break
                ok, _ = outcome
            except DelegationUnavailable as e:
                ok, aborted = False, f"{e.code}: {e}"
            failed += 0 if ok else 1
            if ok:
                done_utts += len(chunk)
            if progress:
                progress(done_utts, total_utts)
        if stopped:
            if c_started:
                jobs.transition(store, owner, cjob["id"], "interrupted")
            break
        out = None
        if not failed and chunks:
            out = chapter_path(root, work_id, ci, cus, settings)
            try:
                if not out.exists():
                    assemble_chapter([audio_path(root, work_id, u, settings) for u in cus], out, settings.pause_ms)
            except (ValueError, OSError, wave.Error):
                failed, out = 1, None
        if out is not None and on_chapter:
            on_chapter(ci)
        if c_started:
            _finish(store, owner, cjob["id"], not failed, error=None if not failed else f"{failed} batch(es) failed",
                    done=len(chunks) - failed)
        report.append({"chapter": ci, "title": book["chapters"][ci]["title"], "ok": not failed,
                       "batches": len(chunks), "failed_batches": failed, "utterances": len(cus),
                       "audio": str(out) if out else None})
    good = sum(r["ok"] for r in report)
    if started_book and stopped:
        jobs.transition(store, owner, bjob["id"], "interrupted", done=good)
    elif started_book:
        _finish(store, owner, bjob["id"], good == len(sel), error=None if good == len(sel) else (aborted or "chapter failed"), done=good)
    return {"book_job": bjob["id"], "chapters": report, "aborted": aborted, "stopped": stopped}


def export_m4b(store: Store, owner: str, work_id: str, output: Path, title: str, settings: GenerateSettings,
               root: Path) -> int:
    """Chapter-marked M4B from every chapter whose audio is complete, in book order. Returns chapter count."""
    book = store.get_book(owner, work_id)
    if book is None:
        raise jobs.JobError("book not imported")
    us = utterances.split_book(book, max_chars=settings.max_chars)
    parts = []
    for ci, ch in enumerate(book["chapters"]):
        p = chapter_path(root, work_id, ci, [u for u in us if u["chapter"] == ci], settings)
        if p.exists():
            parts.append((ch["title"], p))
    if not parts:
        raise ValueError("no finished chapter to export")
    package(output, title, parts)
    return len(parts)
