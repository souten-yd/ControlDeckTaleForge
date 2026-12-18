import argparse
import json
from pathlib import Path
import sys

from .novel_import import ImportError_, import_novel, summary


def main():
    p = argparse.ArgumentParser(description="Import a TXT (Aozora notation) or EPUB novel; prints a summary.")
    p.add_argument("--rights-confirmed", action="store_true", required=True)
    p.add_argument("--with-text", action="store_true", help="include the full body, ruby and annotations")
    p.add_argument("book", type=Path)
    a = p.parse_args()
    try:
        result = import_novel(a.book, rights_confirmed=True)
    except ImportError_ as e:
        sys.exit(f"Import failed: {e}")
    print(json.dumps(result if a.with_text else summary(result), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
