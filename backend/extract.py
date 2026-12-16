"""Local-only PDF text extraction; not an HTTP or multi-user parser."""
import hashlib
import os
from pathlib import Path
import re
import resource
import stat
import subprocess
import tempfile

MAX_PDF = 32 * 1024**2
MAX_TEXT = 8 * 1024**2
MAX_PAGES = 250
PDFINFO = "/usr/bin/pdfinfo"
PDFTOTEXT = "/usr/bin/pdftotext"
PDFTOPPM = "/usr/bin/pdftoppm"
TESSERACT = "/usr/bin/tesseract"
MAX_OCR_PAGES = 8


class ExtractionError(Exception):
    pass


def limits():
    # There is no concurrent Python thread in this developer CLI.
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_TEXT, MAX_TEXT))
    resource.setrlimit(resource.RLIMIT_CPU, (12, 12))
    resource.setrlimit(resource.RLIMIT_AS, (768 * 1024**2,) * 2)


def execute(program, args, output, cwd):
    with output.open("xb") as out:
        try:
            subprocess.run(
                [program, *args], stdout=out, stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL, cwd=cwd, check=True, timeout=15,
                env={"PATH": "/usr/bin", "LC_ALL": "C", "HOME": str(cwd)},
                preexec_fn=limits,
            )
        except FileNotFoundError:
            raise ExtractionError("The local extraction tool is not installed") from None
        except (subprocess.SubprocessError, OSError):
            raise ExtractionError("Local extraction failed or exceeded its limit") from None


def ocr_failed(language):
    return {"status": "failed", "method": "tesseract", "language": language,
            "candidate": ""}


def recognize_raster(root, raster_name, language):
    """OCR a private, fixed-name raster; text remains an unapproved candidate."""
    candidate = root / "ocr.txt"
    try:
        execute(TESSERACT, [raster_name, "stdout", "-l", language, "--psm", "3"],
                candidate, root)
        rendered = candidate.read_bytes().decode("utf-8")
        return {"status": "review_required" if rendered.strip() else "no_text",
                "method": "tesseract", "language": language, "candidate": rendered}
    except (ExtractionError, UnicodeError):
        return ocr_failed(language)
    finally:
        candidate.unlink(missing_ok=True)


def ocr_candidate(root, page, language):
    raster = root / "raster.png"
    try:
        execute(PDFTOPPM, ["-f", str(page), "-l", str(page), "-scale-to", "1800",
                           "-png", "-singlefile", "source.pdf"], raster, root)
        return recognize_raster(root, "raster.png", language)
    except ExtractionError:
        return ocr_failed(language)
    finally:
        raster.unlink(missing_ok=True)


def source_chunks(entries, maximum):
    """Partition each nonempty page exactly; offsets index Python Unicode strings."""
    for entry in entries:
        original = entry["text"]
        if not original.strip():
            continue
        index = 0
        while index < len(original):
            end = min(index + maximum, len(original))
            if end < len(original):
                floor = index + maximum // 2
                for delimiter in ("\n\n", "\n", "。", "！", "？"):
                    boundary = original.rfind(delimiter, floor, end)
                    if boundary >= 0:
                        end = boundary + len(delimiter)
                        break
            yield {"page": entry["page"], "offset_start": index, "offset_end": end,
                   "text": original[index:end], "review": entry["review"]}
            index = end


def extract(source, ocr_pages=(), language="jpn", chunk_chars=None):
    if not source.is_absolute():
        raise ExtractionError("Specify an absolute PDF path")
    try:
        fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        raise ExtractionError("Could not open input PDF") from None
    with os.fdopen(fd, "rb") as inp:
        meta = os.fstat(inp.fileno())
        if not stat.S_ISREG(meta.st_mode) or meta.st_size > MAX_PDF:
            raise ExtractionError("Input must be a regular PDF within 32 MiB")
        content = inp.read(MAX_PDF + 1)
    if len(content) > MAX_PDF or not content.startswith(b"%PDF-"):
        raise ExtractionError("Input is not a supported PDF")
    with tempfile.TemporaryDirectory(prefix="tf-pdf-") as temp:
        root = Path(temp)
        (root / "source.pdf").write_bytes(content)
        execute(PDFINFO, ["source.pdf"], root / "info", root)
        info = (root / "info").read_bytes()
        count = re.search(rb"(?m)^Pages:\s*([0-9]{1,8})\s*$", info)
        if not count or not 1 <= int(count[1]) <= MAX_PAGES:
            raise ExtractionError("Page limit exceeded or page count unavailable")
        if not re.search(rb"(?m)^Encrypted:[ \t]+no[ \t]*$", info):
            raise ExtractionError("Encrypted and DRM-protected PDFs are unsupported")
        execute(PDFTOTEXT, ["-layout", "-enc", "UTF-8", "source.pdf", "-"], root / "text", root)
        try:
            pages = (root / "text").read_bytes().decode("utf-8").split("\f")
        except UnicodeError:
            raise ExtractionError("Invalid UTF-8 extraction") from None
        if len(pages) != int(count[1]) + 1 or pages[-1] != "":
            raise ExtractionError("Extracted page boundaries do not match the PDF")
        if any(not 1 <= page <= len(pages) - 1 for page in ocr_pages):
            raise ExtractionError("OCR page outside PDF bounds")
        entries = []
        for index, page in enumerate(pages[:-1], 1):
            entry = {"page": index, "offset_start": 0, "offset_end": len(page),
                     "text": page, "method": "poppler_layout",
                     "review": "check_reading_order" if page.strip() else "needs_ocr"}
            if not page.strip() and index in ocr_pages:
                entry["ocr"] = ocr_candidate(root, index, language)
            entries.append(entry)
    result = {
        "schema": 1, "classification": "local_only", "rights": "user_attested",
        "source_sha256": hashlib.sha256(content).hexdigest(),
        "pages": entries,
    }
    if chunk_chars is not None:
        result["chunking"] = {"offset_unit": "unicode_code_point",
                              "max_chars": chunk_chars,
                              "source": "embedded_text",
                              "chunks": list(source_chunks(entries, chunk_chars))}
    return result
