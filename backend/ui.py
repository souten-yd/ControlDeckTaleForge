"""The workspace page. The built pieces (Forge UI Kit + TaleForge screen) are inlined into one HTML:
the embedded frame runs on an opaque origin, so the first document must be self-contained."""
from pathlib import Path
import re

FRONTEND = Path(__file__).resolve().parent.parent / "frontend"
FALLBACK = "<!doctype html><meta charset=utf-8><title>TaleForge</title><p>TaleForge</p>"


def build_page(frontend: Path = FRONTEND) -> str | None:
    """index.html with its <link>/<script src> replaced by the file contents; None if not built."""
    try:
        page = (frontend / "index.html").read_text("utf-8")

        def css(m):
            return "<style>" + (frontend / m.group(1)).read_text("utf-8") + "</style>"

        def js(m):
            return "<script>" + (frontend / m.group(1)).read_text("utf-8") + "</script>"

        page = re.sub(r'<link rel="stylesheet" href="([a-z./-]+\.css)">', css, page)
        return re.sub(r'<script src="([a-z./-]+\.js)"></script>', js, page)
    except OSError:
        return None


def page_for(page: str | None, view: str) -> str:
    if page is None:
        return FALLBACK
    return page.replace('data-start-view="create"', f'data-start-view="{view}"') if view == "settings" else page
