"""Chapter detection over continuous text. Chapters tile [0, len(text)) with no gaps."""
import re

PATTERN = re.compile(
    r"(第[〇一二三四五六七八九十百千0-9０-９]+[章話回節部巻幕編]|序章|終章|プロローグ|エピローグ|あとがき|はしがき"
    r"|Chapter\s*\d+)(\s.{0,30})?")
FIXED_CHARS = 8000


def tile(text, starts, titles, method, parts=None):
    """Turn sorted start offsets into covering chapters; text before the first start becomes 冒頭."""
    starts = list(starts)
    titles = list(titles)
    parts = list(parts) if parts else [None] * len(starts)
    if not starts or text[:starts[0]].strip():
        starts.insert(0, 0)
        titles.insert(0, "冒頭")
        parts.insert(0, None)
    else:
        starts[0] = 0
    chapters = []
    for i, s in enumerate(starts):
        e = starts[i + 1] if i + 1 < len(starts) else len(text)
        chapters.append({"title": titles[i] or f"第{i + 1}章", "start": s, "end": e,
                         "method": method, "part": parts[i]})
    return chapters


def from_headings(text, headings):
    """Aozora headings: use 中 (chapter) if present, else 大, else 小; the 大 above becomes `part`."""
    for level in (2, 1, 3):
        chosen = sorted((h for h in headings if h["level"] == level), key=lambda h: h["start"])
        if chosen:
            break
    else:
        return None
    parts = []
    for h in chosen:
        above = [x for x in headings if x["level"] < level and x["start"] <= h["start"]]
        parts.append(max(above, key=lambda x: x["start"])["title"] if above else None)
    return tile(text, [h["start"] for h in chosen], [h["title"] for h in chosen], "aozora_heading", parts)


def from_pattern(text):
    starts, titles = [], []
    pos = 0
    for line in text.split("\n"):
        stripped = line.strip().lstrip("　")
        if (0 < len(stripped) <= 40 and PATTERN.fullmatch(stripped)
                and not stripped.endswith(("。", "」")) and "「" not in stripped):
            starts.append(pos)
            titles.append(stripped)
        pos += len(line) + 1
    return tile(text, starts, titles, "heading_pattern") if starts else None


def fixed(text, size=FIXED_CHARS):
    starts = [0]
    while True:
        cut = starts[-1] + size
        if cut >= len(text):
            break
        nl = text.find("\n", cut, cut + size // 5)
        cut = nl + 1 if nl >= 0 else cut
        if cut >= len(text):
            break
        starts.append(cut)
    return tile(text, starts, [f"区切り {i + 1}" for i in range(len(starts))], "fixed_size")


def detect(text, headings=()):
    """Best available chapters; `needs_review` is true when the cut was a size guess."""
    chapters = from_headings(text, headings) if headings else None
    chapters = chapters or from_pattern(text) or fixed(text)
    return chapters, chapters[0]["method"] == "fixed_size"
