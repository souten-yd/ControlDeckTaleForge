"""Import an authorized local PDF, novel or image archive into a review manifest."""
import argparse
import json
import os
from pathlib import Path

from backend.extract import ExtractionError, MAX_OCR_PAGES, extract
from backend.novel_import import extract_novel

ARCHIVES = {".zip", ".rar", ".cbz", ".cbr"}
NOVELS = {".epub", ".txt", ".docx"}


def import_source(source, pages, language, chunk_chars):
    suffix = source.suffix.lower()
    if suffix == ".pdf":
        return extract(source, pages, language, chunk_chars)
    if suffix in NOVELS:
        if pages:
            raise ExtractionError("OCR page selection is for PDF or image archives only")
        return extract_novel(source, rights_confirmed=True, chunk_chars=chunk_chars)
    if suffix in ARCHIVES:
        from backend.archive_import import extract_archive
        return extract_archive(source, pages, language, chunk_chars)
    raise ExtractionError("Choose PDF, EPUB, TXT, DOCX, ZIP/CBZ or RAR/CBR")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rights-confirmed", required=True, action="store_true")
    parser.add_argument("--ocr-page", type=int, action="append", default=[])
    parser.add_argument("--ocr-language", choices=("jpn", "eng"), default="jpn")
    parser.add_argument("--chunk-chars", type=int)
    parser.add_argument("book", type=Path)
    args = parser.parse_args()
    if os.geteuid() == 0:
        parser.exit(2, "Do not run book extraction as root\n")
    if (len(args.ocr_page) > MAX_OCR_PAGES or len(set(args.ocr_page)) != len(args.ocr_page)
            or any(page < 1 for page in args.ocr_page)):
        parser.exit(2, "Specify at most 8 distinct, positive OCR pages\n")
    if args.chunk_chars is not None and not 64 <= args.chunk_chars <= 4000:
        parser.exit(2, "Chunk limit must be between 64 and 4000 code points\n")
    if not args.book.is_absolute():
        parser.exit(2, "Specify an absolute book path\n")
    try:
        result = import_source(args.book, args.ocr_page, args.ocr_language, args.chunk_chars)
    except (ExtractionError, OSError) as error:
        parser.exit(2, f"{error if isinstance(error, ExtractionError) else 'Local I/O failed'}\n")
    print(json.dumps(result, ensure_ascii=False))
