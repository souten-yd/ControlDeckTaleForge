"""Explicit local packaging of same-format PCM WAV chapters.

Prototype carried over from the audio-package branch; limits and the single-WAV join are
replaced in TF1-6 (per-chapter AAC, stream-copy concat, no 128 MiB cap)."""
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
MAX_CHAPTERS = 64
FFMPEG = "/usr/bin/ffmpeg"


def metadata(s):
    if not s or chr(92) in s or len(s) > 160 or any(ord(c) < 32 or ord(c) == 127 for c in s):
        raise ValueError("title must be 1–160 characters without controls or backslashes")
    return "".join("\\" + c if c in "\\=;#" else c for c in s)


def package(output, title, chapters):
    if not output.is_absolute() or output.suffix not in (".wav", ".m4b"):
        raise ValueError("output must be an absolute .wav or .m4b path")
    if not 1 <= len(chapters) <= MAX_CHAPTERS:
        raise ValueError("expected 1–64 chapters")
    title = metadata(title)
    total = 0
    position = 0
    fmt = None
    tags = [";FFMETADATA1", f"title={title}"]
    with tempfile.TemporaryDirectory(prefix=".tf-audio-", dir=output.parent) as work:
        folder = Path(work)
        joined = folder / "input.wav"
        with wave.open(str(joined), "wb") as out:
            for label, path in chapters:
                label = metadata(label)
                path = Path(path)
                if not path.is_absolute():
                    raise ValueError("chapter path must be absolute")
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                with os.fdopen(fd, "rb") as source:
                    st = os.fstat(source.fileno())
                    total += st.st_size
                    if not stat.S_ISREG(st.st_mode) or total > MAX_BYTES:
                        raise ValueError("expected regular WAV files totaling at most 128 MiB")
                    with wave.open(source, "rb") as wav:
                        params = (wav.getnchannels(), wav.getsampwidth(), wav.getframerate())
                        channels, width, rate = params
                        if channels not in (1, 2) or width != 2 or not 8000 <= rate <= 48000:
                            raise ValueError("expected mono/stereo PCM16, 8–48 kHz")
                        if fmt is None:
                            fmt = params
                            out.setparams((*fmt, 0, "NONE", "not compressed"))
                        if fmt != params:
                            raise ValueError("chapter PCM formats differ")
                        frames = wav.getnframes()
                        if frames < rate // 50 or frames * channels * width > st.st_size:
                            raise ValueError("sub-20ms or truncated chapter")
                        remaining = frames
                        while remaining:
                            n = min(remaining, 8192)
                            chunk = wav.readframes(n)
                            if len(chunk) != n * channels * width:
                                raise ValueError("truncated chapter")
                            out.writeframesraw(chunk)
                            remaining -= n
                        tags.extend(("[CHAPTER]", f"TIMEBASE=1/{rate}", f"START={position}",
                                     f"END={position + frames}", f"title={label}"))
                        position += frames
        result = joined
        if output.suffix == ".m4b":
            tags_path = folder / "chapters.ffmeta"
            tags_path.write_text("\n".join(tags) + "\n", encoding="utf-8")
            result = folder / "book.m4b"
            subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-protocol_whitelist", "file",
                            "-f", "wav", "-i", str(joined), "-protocol_whitelist", "file",
                            "-f", "ffmetadata", "-i", str(tags_path), "-map", "0:a:0",
                            "-map_metadata", "1", "-map_chapters", "1", "-c:a", "aac",
                            "-b:a", "96k", "-f", "mp4", str(result)], timeout=180, check=True, cwd=folder,
                           env={"PATH": "/usr/bin", "LC_ALL": "C", "HOME": str(folder)},
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        os.link(result, output, follow_symlinks=False)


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
