"""Rule-based utterance splitting over the import result (text + chapters + ruby). No LLM.

Per chapter: paragraph (line) -> 「」『』 quotes (nesting counted; an unclosed quote runs to the end of
the line) -> narration / dialogue pieces -> over-long pieces split at sentence ends, then 、, then hard.
M0 gives every utterance to the narrator. Each utterance has a stable id from chapter, sequence and
text offset, so the same text always yields the same ids (resume depends on it).

`text` is the book text; `speak` is what the voice reads: ruby spans fully inside the utterance are
replaced by their readings (positions come from the import, so no guessing).
"""
import hashlib
import re

MAX_CHARS = 120   # conservative single-take length; SonicForge's schema sets no text limit
OPEN = {"「": "」", "『": "』"}
CLOSE = frozenset(OPEN.values())
SENTENCE_END = re.compile(r"[。！？!?…]+[」』）)]*")
READABLE = re.compile(r"\w")
TRIM = " \t　\r"


def _trim(text, s, e):
    while s < e and text[s] in TRIM:
        s += 1
    while e > s and text[e - 1] in TRIM:
        e -= 1
    return s, e


def _pieces(text, s, e):
    """Yield (kind, start, end) for one line: alternating narration and quoted dialogue (brackets excluded)."""
    i, mark, depth, dstart = s, s, 0, s
    while i < e:
        ch = text[i]
        if ch in OPEN:
            if depth == 0:
                if i > mark:
                    yield "narration", mark, i
                dstart = i + 1
            depth += 1
        elif ch in CLOSE and depth:
            depth -= 1
            if depth == 0:
                yield "dialogue", dstart, i
                mark = i + 1
        i += 1
    if depth:
        yield "dialogue", dstart, e
    elif mark < e:
        yield "narration", mark, e


def _split_long(text, s, e, limit):
    """Cut [s, e) into parts of at most `limit` chars: whole sentences packed together; a sentence
    longer than the limit is cut at 、, else hard."""
    if e - s <= limit:
        return [(s, e)]
    sentences, cur = [], s
    for m in SENTENCE_END.finditer(text, s, e):
        sentences.append((cur, m.end()))
        cur = m.end()
    if cur < e:
        sentences.append((cur, e))
    parts, start, end = [], None, None
    for ss, se in sentences:
        if se - ss > limit:
            if start is not None:
                parts.append((start, end))
                start = None
            parts.extend(_split_soft(text, ss, se, limit))
        elif start is not None and se - start > limit:
            parts.append((start, end))
            start, end = ss, se
        else:
            start, end = (ss if start is None else start), se
    if start is not None:
        parts.append((start, end))
    return parts


def _split_soft(text, s, e, limit):
    out = []
    while e - s > limit:
        cut = text.rfind("、", s, s + limit)
        cut = cut + 1 if cut > s else s + limit
        out.append((s, cut))
        s = cut
    out.append((s, e))
    return out


def speak_text(text, s, e, ruby):
    """Text of [s, e) with ruby spans fully inside replaced by their reading."""
    out, pos = [], s
    for r in sorted(ruby, key=lambda r: r["start"]):
        if r["start"] >= s and r["end"] <= e and r["start"] >= pos:
            out.append(text[pos:r["start"]])
            out.append(r["reading"])
            pos = r["end"]
    out.append(text[pos:e])
    return "".join(out)


def readings_for(utterance, entries):
    """Dictionary entries (import's reading_entries) whose surface occurs in this utterance's text.
    Conflicting surfaces are listed with all candidates for a human; they are never guessed.
    SonicForge's dictionary API (/addon/v1/readings) is not a delegable contribution, so these are
    not pushed there yet (not connected); `speak` already carries the in-text ruby readings."""
    return [e for e in entries if e["surface"] in utterance["text"]]


def split_book(book, *, max_chars=MAX_CHARS):
    """book = import result dict. Returns utterance dicts in reading order across all chapters."""
    text, ruby = book["text"], book.get("ruby", [])
    out = []
    for ci, ch in enumerate(book["chapters"]):
        seq, pos, first_line = 0, ch["start"], True
        while pos < ch["end"]:
            nl = text.find("\n", pos, ch["end"])
            line_end = ch["end"] if nl < 0 else nl
            ls, le = _trim(text, pos, line_end)
            pos = line_end + 1
            if ls >= le:
                continue
            heading = first_line and " ".join(text[ls:le].split()) == " ".join(str(ch["title"]).split())
            first_line = False
            kinds = [("heading", ls, le)] if heading else _pieces(text, ls, le)
            for kind, ps, pe in kinds:
                ps, pe = _trim(text, ps, pe)
                for s, e in _split_long(text, ps, pe, max_chars):
                    s, e = _trim(text, s, e)
                    if s >= e or not READABLE.search(text[s:e]):
                        continue
                    out.append({"id": f"c{ci + 1:03d}-u{seq + 1:05d}-p{s}", "chapter": ci, "seq": seq,
                                "start": s, "end": e, "kind": kind, "speaker": "narrator",
                                "text": text[s:e], "speak": speak_text(text, s, e, ruby)})
                    seq += 1
    return out


def digest(utterances, extra=""):
    h = hashlib.sha256(extra.encode())
    for u in utterances:
        h.update(f"{u['id']}\0{u['speak']}\0".encode())
    return h.hexdigest()[:16]
