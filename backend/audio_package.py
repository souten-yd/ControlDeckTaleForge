"""Explicit local packaging of same-format PCM WAV chapters.

M4B: per-chapter AAC, stream-copy concat (TF1 host wiring). A single `.wav` output keeps the 128 MiB cap."""
import argparse
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import wave

MAX_BYTES = 128 * 1024 * 1024
MAX_CHAPTERS = 999
MAX_CHAPTER_BYTES = 2 * 1024 ** 3     # one chapter of source WAV (about 11 h at 24 kHz mono)
MAX_BOOK_BYTES = 24 * 1024 ** 3       # all source WAV of one book (about 5 days of speech)
CHAPTER_ENCODE_TIMEOUT = 900
FFMPEG = "/usr/bin/ffmpeg"
FFPROBE = "/usr/bin/ffprobe"


def metadata(s):
    if not s or chr(92) in s or len(s) > 160 or any(ord(c) < 32 or ord(c) == 127 for c in s):
        raise ValueError("title must be 1–160 characters without controls or backslashes")
    return "".join("\\" + c if c in "\\=;#" else c for c in s)


def _check_wav_stream(source, path_size, max_bytes):
    with wave.open(source, "rb") as wav:
        channels, width, rate = wav.getnchannels(), wav.getsampwidth(), wav.getframerate()
        if channels not in (1, 2) or width != 2 or not 8000 <= rate <= 48000:
            raise ValueError("expected mono/stereo PCM16, 8–48 kHz")
        frames = wav.getnframes()
        if frames < rate // 50 or frames * channels * width > path_size:
            raise ValueError("sub-20ms or truncated chapter")
        return (channels, width, rate), frames


def _open_regular(path: Path):
    if not path.is_absolute():
        raise ValueError("chapter path must be absolute")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    f = os.fdopen(fd, "rb")
    st = os.fstat(f.fileno())
    os.set_blocking(fd, True)   # O_NONBLOCK only guards against opening a FIFO; the child reads this fd
    if not stat.S_ISREG(st.st_mode):
        f.close()
        raise ValueError("expected regular WAV files")
    return f, st.st_size


def _ffmpeg(args, *, stdin=None, cwd: Path, timeout: int):
    subprocess.run([FFMPEG, "-nostdin" if stdin is None else "-y", "-v", "error", *args], timeout=timeout,
                   check=True, cwd=cwd, stdin=stdin, env={"PATH": "/usr/bin", "LC_ALL": "C", "HOME": str(cwd)},
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _duration_ms(path: Path, cwd: Path) -> int:
    out = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         timeout=60, check=True, cwd=cwd, capture_output=True,
                         env={"PATH": "/usr/bin", "LC_ALL": "C", "HOME": str(cwd)}).stdout.decode().strip()
    ms = round(float(out) * 1000)
    if ms <= 0:
        raise ValueError("encoded chapter has no length")
    return ms


def package(output, title, chapters):
    """`.wav`: the chapters joined as one PCM WAV (small books; at most 128 MiB).
    `.m4b`: every chapter is encoded to AAC on its own (bounded memory and time per chapter), the AAC
    files are joined by stream copy, and the chapter marks come from the measured AAC lengths. No total
    size cap beyond MAX_BOOK_BYTES of source audio."""
    if not output.is_absolute() or output.suffix not in (".wav", ".m4b"):
        raise ValueError("output must be an absolute .wav or .m4b path")
    limit = MAX_CHAPTERS if output.suffix == ".m4b" else 64
    if not 1 <= len(chapters) <= limit:
        raise ValueError(f"expected 1–{limit} chapters")
    title = metadata(title)
    with tempfile.TemporaryDirectory(prefix=".tf-audio-", dir=output.parent) as work:
        folder = Path(work)
        if output.suffix == ".wav":
            result = _join_wav(folder, chapters)
        else:
            result = _encode_and_join(folder, title, chapters)
        os.link(result, output, follow_symlinks=False)


def _join_wav(folder: Path, chapters) -> Path:
    total, fmt = 0, None
    joined = folder / "input.wav"
    with wave.open(str(joined), "wb") as out:
        for _label, path in chapters:
            source, size = _open_regular(Path(path))
            with source:
                total += size
                if total > MAX_BYTES:
                    raise ValueError("expected regular WAV files totaling at most 128 MiB")
                params, frames = _check_wav_stream(source, size, MAX_BYTES)
                if fmt is None:
                    fmt = params
                    out.setparams((*fmt, 0, "NONE", "not compressed"))
                if fmt != params:
                    raise ValueError("chapter PCM formats differ")
                source.seek(0)
                with wave.open(source, "rb") as wav:
                    remaining = frames
                    while remaining:
                        chunk = wav.readframes(min(remaining, 8192))
                        if not chunk:
                            raise ValueError("truncated chapter")
                        out.writeframesraw(chunk)
                        remaining -= len(chunk) // (fmt[0] * fmt[1])
    return joined


def _encode_and_join(folder: Path, title: str, chapters) -> Path:
    fmt, total, parts = None, 0, []
    for i, (label, path) in enumerate(chapters):
        label = metadata(label)
        source, size = _open_regular(Path(path))
        with source:
            total += size
            if size > MAX_CHAPTER_BYTES or total > MAX_BOOK_BYTES:
                raise ValueError("chapter audio is too large")
            params, _frames = _check_wav_stream(source, size, MAX_CHAPTER_BYTES)
            if fmt is None:
                fmt = params
            if fmt != params:
                raise ValueError("chapter PCM formats differ")
            source.seek(0)
            os.lseek(source.fileno(), 0, os.SEEK_SET)   # the child reads the descriptor, not Python's buffer
            aac = folder / f"c{i:04d}.m4a"
            _ffmpeg(["-f", "wav", "-i", "pipe:0", "-map", "0:a:0", "-map_metadata", "-1", "-c:a", "aac",
                     "-b:a", "96k", "-f", "mp4", str(aac)], stdin=source, cwd=folder, timeout=CHAPTER_ENCODE_TIMEOUT)
        parts.append((label, aac, _duration_ms(aac, folder)))
    listing = folder / "chapters.txt"
    listing.write_text("".join(f"file '{p.name}'\n" for _l, p, _d in parts), encoding="utf-8")
    tags, position = [";FFMETADATA1", f"title={title}"], 0
    for label, _p, ms in parts:
        tags.extend(("[CHAPTER]", "TIMEBASE=1/1000", f"START={position}", f"END={position + ms}", f"title={label}"))
        position += ms
    tags_path = folder / "chapters.ffmeta"
    tags_path.write_text("\n".join(tags) + "\n", encoding="utf-8")
    result = folder / "book.m4b"
    _ffmpeg(["-protocol_whitelist", "file", "-f", "concat", "-safe", "0", "-i", str(listing),
             "-protocol_whitelist", "file", "-f", "ffmetadata", "-i", str(tags_path), "-map", "0:a:0",
             "-map_metadata", "1", "-map_chapters", "1", "-c", "copy", "-f", "mp4", str(result)],
            cwd=folder, timeout=600)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--rights-confirmed", action="store_true", required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--title", required=True)
    p.add_argument("--chapter", nargs=2, action="append", metavar=("TITLE", "WAV"), required=True)
    a = p.parse_args()
    try:
        package(a.output, a.title, a.chapter)
    except (ValueError, OSError, wave.Error, EOFError, subprocess.SubprocessError) as e:
        p.exit(2, f"Packaging failed: {type(e).__name__}\n")
    print(json.dumps({"chapters": len(a.chapter), "format": a.output.suffix[1:]}))


if __name__ == "__main__":
    main()
