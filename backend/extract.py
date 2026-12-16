"""Local-only PDF text extraction; not an HTTP or multi-user parser."""
import argparse
import hashlib
import json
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
            raise ExtractionError("Poppler tools are not installed") from None
        except (subprocess.SubprocessError, OSError):
            raise ExtractionError("PDF rejected, damaged or extraction limit exceeded") from None


def extract(source):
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
    return {
        "schema": 1, "classification": "local_only", "rights": "user_attested",
        "source_sha256": hashlib.sha256(content).hexdigest(),
        "pages": [
            {"page": index, "offset_start": 0, "offset_end": len(page),
             "text": page, "method": "poppler_layout",
             "review": "check_reading_order" if page.strip() else "needs_ocr"}
            for index, page in enumerate(pages[:-1], 1)
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rights-confirmed", required=True, action="store_true")
    parser.add_argument("pdf", type=Path)
    args = parser.parse_args()
    if os.geteuid() == 0:
        parser.exit(2, "Do not run PDF extraction as root\n")
    try:
        result = extract(args.pdf)
    except (ExtractionError, OSError) as error:
        parser.exit(2, f"{error if isinstance(error, ExtractionError) else 'Local I/O failed'}\n")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
