"""Aozora-bunko style text: ruby (《》・｜), heading annotations (［＃…］) -> plain text + side tables.

The returned text never contains ruby readings or annotations (reading them aloud twice is the
bug this exists to prevent). Ruby entries are (surface, reading, start, end) into that text.
"""
from dataclasses import dataclass, field
import re

NOTATION = re.compile(r"-{20,}\n【テキスト中に現れる記号について】.*?\n-{20,}\n", re.S)
HEADING_REF = re.compile(r"「(.+)」は(同行|窓)?(大|中|小)見出し")
HEADING_OPEN = re.compile(r"(?:同行|窓)?(大|中|小)見出し")
HEADING_CLOSE = re.compile(r"(?:同行|窓)?(大|中|小)見出し終わり")
LEVEL = {"大": 1, "中": 2, "小": 3}


@dataclass
class Parsed:
    text: str
    ruby: list = field(default_factory=list)         # {"surface","reading","start","end"}
    headings: list = field(default_factory=list)     # {"level","start","end","title"}
    annotations: list = field(default_factory=list)  # removed ［＃…］ : {"pos","text"}
    warnings: list = field(default_factory=list)
    colophon: str = ""                               # cut-off 底本 footer, kept out of narration


def char_class(ch):
    o = ord(ch)
    if (0x4E00 <= o <= 0x9FFF or 0x3400 <= o <= 0x4DBF or 0xF900 <= o <= 0xFAFF
            or 0x20000 <= o <= 0x2FFFF or ch in "々〆ヶ〇仝"):
        return "kanji"
    if 0x30A1 <= o <= 0x30FA or ch == "ー":
        return "kata"
    if ch.isascii() and ch.isalnum() or 0xFF10 <= o <= 0xFF19 or 0xFF21 <= o <= 0xFF3A or 0xFF41 <= o <= 0xFF5A:
        return "alpha"
    return None


def implicit_base_start(buf, line_start):
    """Index in buf where the run of same-class characters before 《 begins (or None)."""
    if len(buf) <= line_start:
        return None
    cls = char_class(buf[-1])
    if cls is None:
        return None
    i = len(buf) - 1
    while i - 1 >= line_start and char_class(buf[i - 1]) == cls:
        i -= 1
    return i


def strip_colophon(src):
    """Cut a trailing 底本 block (kept in .colophon) so it is not narrated."""
    m = None
    for m in re.finditer(r"\n+(?=底本[：:])", src):
        pass
    if m and m.start() > len(src) * 0.7:
        return src[:m.start()] + "\n", src[m.end():]
    return src, ""


def parse_aozora(src):
    src = NOTATION.sub("", src, count=1)
    src, colophon = strip_colophon(src)
    out = Parsed(text="", colophon=colophon)
    buf = []
    open_headings = []
    line_start = 0
    i, n = 0, len(src)
    while i < n:
        ch = src[i]
        if ch == "\n":
            buf.append(ch)
            line_start = len(buf)
            i += 1
        elif ch == "｜":
            j = src.find("《", i + 1)
            k = src.find("》", j + 1) if j >= 0 else -1
            nl = src.find("\n", i + 1)
            if j > i + 1 and k > j + 1 and (nl < 0 or k < nl) and "｜" not in src[i + 1:j]:
                base, reading = src[i + 1:j], src[j + 1:k]
                start = len(buf)
                buf.extend(base)
                out.ruby.append({"surface": base, "reading": reading, "start": start, "end": len(buf)})
                i = k + 1
            else:
                out.warnings.append(f"stray_ruby_bar@{len(buf)}")
                i += 1
        elif ch == "《":
            k = src.find("》", i + 1)
            nl = src.find("\n", i + 1)
            if k < 0 or (0 <= nl < k):
                buf.append(ch)
                i += 1
                continue
            reading = src[i + 1:k]
            s = implicit_base_start(buf, line_start)
            if s is None or not reading:
                out.warnings.append(f"ruby_without_base@{len(buf)}")
            else:
                out.ruby.append({"surface": "".join(buf[s:]), "reading": reading, "start": s, "end": len(buf)})
            i = k + 1
        elif src.startswith("［＃", i):
            k = src.find("］", i + 2)
            nl = src.find("\n", i)
            if k < 0 or (0 <= nl < k):
                buf.append(ch)
                i += 1
                continue
            ann = src[i + 2:k]
            handled_heading(out, buf, open_headings, ann, line_start)
            i = k + 1
            if (len(buf) == line_start) and (i >= n or src[i] == "\n"):
                i += 1  # an annotation-only line leaves no blank line behind
        else:
            if ch == "※":
                out.warnings.append(f"gaiji_unresolved@{len(buf)}")
            buf.append(ch)
            i += 1
    out.text = "".join(buf)
    for h in out.headings:
        h["title"] = " ".join(out.text[h["start"]:h["end"]].split())
    return out


def handled_heading(out, buf, open_headings, ann, line_start):
    pos = len(buf)
    m = HEADING_REF.fullmatch(ann)
    if m:
        target = m.group(1)
        text_line = "".join(buf[line_start:])
        at = text_line.rfind(target)
        if at >= 0:
            start = line_start + at
            out.headings.append({"level": LEVEL[m.group(3)], "start": start, "end": start + len(target)})
        else:
            out.warnings.append(f"heading_target_missing@{pos}")
        return
    m = HEADING_CLOSE.fullmatch(ann)
    if m:
        if open_headings:
            level, start = open_headings.pop()
            out.headings.append({"level": level, "start": start, "end": pos})
        else:
            out.warnings.append(f"heading_close_without_open@{pos}")
        return
    m = HEADING_OPEN.fullmatch(ann)
    if m:
        open_headings.append((LEVEL[m.group(1)], pos))
        return
    out.annotations.append({"pos": pos, "text": ann})


def reading_entries(ruby):
    """(surface, reading) -> count, most frequent first. Aozora marks only the first occurrence of a
    word; the dictionary applies the reading to every occurrence, so conflicting readings of one
    surface are all kept for a human to resolve rather than guessed."""
    counts = {}
    for r in ruby:
        key = (r["surface"], r["reading"])
        counts[key] = counts.get(key, 0) + 1
    entries = [{"surface": s, "reading": r, "count": c} for (s, r), c in counts.items()]
    surfaces = {}
    for e in entries:
        surfaces.setdefault(e["surface"], []).append(e)
    for e in entries:
        e["conflict"] = len(surfaces[e["surface"]]) > 1
    return sorted(entries, key=lambda e: (-e["count"], e["surface"], e["reading"]))
