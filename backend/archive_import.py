"""Convert local image-archive metadata into the common review manifest."""
import hashlib
from pathlib import Path
import tempfile

from backend.extract import ExtractionError, execute, ocr_failed, recognize_raster
from backend.image_archive import ImageArchiveError, inspect_archive, read_archive_pages

# Run the decoder as a bounded child. Fixed names only; never use a member path.
# Normalize to a static grayscale PNG, with no metadata, before invoking OCR.
DECODE = """
import sys
import warnings
from PIL import Image, ImageOps
Image.MAX_IMAGE_PIXELS = 16_000_000
warnings.simplefilter("error", Image.DecompressionBombWarning)
with Image.open("selected.img", formats=(sys.argv[1],)) as source:
    w, h = source.size
    if (min(w,h) < 1 or max(w,h) > 8192
            or w*h > Image.MAX_IMAGE_PIXELS or getattr(source,"n_frames",1) != 1):
        raise ValueError("unsupported raster")
    source.load()
    source = ImageOps.exif_transpose(source)
    source.thumbnail((1800,1800))
    rgba = source.convert("RGBA")
    canvas = Image.new("RGB", rgba.size, "white")
    canvas.paste(rgba, mask=rgba.getchannel("A"))
    canvas.convert("L").save(sys.stdout.buffer, format="PNG")
"""


def archive_ocr(page, payload, language):
    kind = "PNG" if page.mime_type == "image/png" else "JPEG"
    with tempfile.TemporaryDirectory(prefix="tf-image-") as temp:
        root = Path(temp)
        (root / "selected.img").write_bytes(payload)
        try:
            execute("/usr/bin/python3", ["-I", "-c", DECODE, kind], root / "raster.png", root)
        except ExtractionError:
            return ocr_failed(language)
        return recognize_raster(root, "raster.png", language)


def extract_archive(source, ocr_pages, language, chunk_chars):
    try:
        archive = inspect_archive(source, rights_confirmed=True)
        selected = (read_archive_pages(source, ocr_pages, expected_sha256=archive.sha256,
                                       rights_confirmed=True) if ocr_pages else {})
    except ImageArchiveError as error:
        raise ExtractionError(str(error)) from None
    entries = []
    for i, page in enumerate(archive.pages, 1):
        entry = {"page": i, "member": page.name, "media_type": page.mime_type,
                 "declared_size": page.size, "text": "", "offset_start": 0, "offset_end": 0,
                 "method": "archive_image", "review": "needs_ocr"}
        if i in selected:
            _, data = selected[i]
            entry["image_sha256"] = hashlib.sha256(data).hexdigest()
            entry["ocr"] = archive_ocr(page, data, language)
        entries.append(entry)
    result = {"schema": 1, "classification": "local_only", "rights": "user_attested",
              "source_format": "rar" if source.suffix.lower() in (".rar", ".cbr") else "zip",
              "source_sha256": archive.sha256, "pages": entries}
    if chunk_chars is not None:
        result["chunking"] = {"offset_unit": "unicode_code_point", "max_chars": chunk_chars,
                              "source": "embedded_text", "chunks": []}
    return result
