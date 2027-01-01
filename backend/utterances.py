"""Rule-based utterance splitting over the import result (text + chapters + ruby). No LLM.

Per chapter: paragraph (line) -> 「」『』 quotes (nesting counted; an unclosed quote runs to the end of
the line) -> narration / dialogue pieces -> over-long pieces split at sentence ends, then 、, then hard.
M0 gives every utterance to the narrator. Each utterance has a stable id from chapter, sequence and
text offset, so the same text always yields the same ids (resume depends on it).

`text` is the book text; `speak` is what the voice reads: ruby spans fully inside the utterance are
replaced by their readings (positions come from the import, so no guessing). Where a surface's
reading was settled by a person (`book["reading_dict"]`, TF-I08 (c)) it also applies to the same surface
written without ruby, anywhere in the book; ruby always wins over the dictionary.
"""
import hashlib
import re

from .ruby import char_class

MAX_CHARS = 120   # conservative single-take length; SonicForge's schema sets no text limit
OPEN = {"「": "」", "『": "』"}
CLOSE = frozenset(OPEN.values())
SENTENCE_END = re.compile(r"[。！？!?…]+[」』）)]*")
THOUGHT = re.compile(r"[（(][^（）()]+[）)]")      # a whole line in round brackets: what somebody thinks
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


def reading_dictionary(entries):
    """`book["reading_dict"]` -> {first char: [(surface, reading), ...]}, longest surface first.
    An entry is {"surface","reading","source","decided_by"}: the book's own dictionary of readings a
    person settled (source says how it was settled). It is the form a series ledger can later take over."""
    table = {}
    for e in entries or []:
        if e.get("surface") and e.get("reading"):
            table.setdefault(e["surface"][0], []).append((e["surface"], e["reading"]))
    for pairs in table.values():
        pairs.sort(key=lambda p: -len(p[0]))
    return table


def _whole_word(text, i, j):
    """text[i:j] is a whole run: the neighbours are not the same script as the edge they touch
    (the same rule that picks an implicit ruby base, so 風 never matches inside 台風)."""
    for edge, near in ((text[i], text[i - 1] if i > 0 else ""), (text[j - 1], text[j] if j < len(text) else "")):
        cls = char_class(edge)
        if cls and near and char_class(near) == cls:
            return False
    return True


def _apply_dictionary(text, a, b, table):
    if not table or a >= b:
        return text[a:b]
    out, i = [], a
    while i < b:
        for surface, reading in table.get(text[i], ()):
            j = i + len(surface)
            if j <= b and text.startswith(surface, i) and _whole_word(text, i, j):
                out.append(reading)
                i = j
                break
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def speak_text(text, s, e, ruby, dictionary=None):
    """Text of [s, e) as the voice reads it. Ruby spans fully inside are replaced by their reading and
    win over the dictionary; a span cut by the edge stays as written. Everywhere else the book's
    reading dictionary (see reading_dictionary) is applied, so a surface whose reading was settled
    reads the same where the book gave no ruby."""
    out, pos = [], s
    for r in sorted(ruby, key=lambda r: r["start"]):
        if r["end"] <= pos or r["start"] >= e:
            continue
        if r["start"] < pos:                      # begins before what is already consumed
            pos_end = min(r["end"], e)
            out.append(text[pos:pos_end])
            pos = pos_end
            continue
        out.append(_apply_dictionary(text, pos, r["start"], dictionary))
        if r["end"] <= e:
            out.append(r["reading"])
            pos = r["end"]
        else:
            out.append(text[r["start"]:e])
            pos = e
    out.append(_apply_dictionary(text, pos, e, dictionary))
    return "".join(out)


def reading_conflicts(text, ruby):
    """The words whose reading a person has to settle: {surface: [{"reading","count"}]}.

    Ruby always wins where it is given, so a word matters only when it also stands without ruby. Ruby set character by
    character is joined to the word first (一|ひと 人|り is 一人, not two readings of 一). A single character is never asked
    about: its reading changes with the word and the kana after it, and one reading for the whole book would be wrong."""
    words, cur, covered = {}, None, set()
    for r in sorted(ruby, key=lambda r: r["start"]):
        covered.update(range(r["start"], r["end"]))
        if cur and cur[1] == r["start"]:
            cur = [cur[0], r["end"], cur[2] + r["reading"]]
            continue
        if cur:
            _count(words, text, cur)
        cur = [r["start"], r["end"], r["reading"]]
    if cur:
        _count(words, text, cur)
    out = {}
    for surface, seen in words.items():
        if len(surface) < 2 or len(seen) < 2:
            continue
        at = text.find(surface)
        while at >= 0 and (at in covered or not _whole_word(text, at, at + len(surface))):
            at = text.find(surface, at + 1)
        if at >= 0:
            out[surface] = [{"reading": r, "count": n} for r, n in sorted(seen.items(), key=lambda x: -x[1])]
    return out


def _count(words, text, span):
    """One more reading of a word; the same sounds in the other kana, or spaced, are the same reading."""
    seen = words.setdefault(text[span[0]:span[1]], {})
    plain = _plain(span[2])
    reading = next((r for r in seen if _plain(r) == plain), span[2])
    seen[reading] = seen.get(reading, 0) + 1


def _plain(reading):
    return "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in reading if not c.isspace())


def readings_for(utterance, entries):
    """Dictionary entries (import's reading_entries) whose surface occurs in this utterance's text.
    Conflicting surfaces are listed with all candidates for a human; they are never guessed.
    SonicForge's dictionary API (/addon/v1/readings) is not a delegable contribution, so these are
    not pushed there yet (not connected); `speak` already carries the in-text ruby readings."""
    return [e for e in entries if e["surface"] in utterance["text"]]


def split_book(book, *, max_chars=MAX_CHARS):
    """book = import result dict. Returns utterance dicts in reading order across all chapters."""
    text, ruby = book["text"], book.get("ruby", [])
    dictionary = reading_dictionary(book.get("reading_dict"))
    out = []
    chapters = book["chapters"]
    ci = seq = 0
    for section, ch in enumerate(book.get("utterance_sections", chapters)):
        # A merge changes the playback chapter, never the original recording id.
        while ci + 1 < len(chapters) and ch["start"] >= chapters[ci + 1]["start"]:
            ci += 1
            seq = 0
        original_seq, pos, first_line = 0, ch["start"], True
        while pos < ch["end"]:
            nl = text.find("\n", pos, ch["end"])
            line_end = ch["end"] if nl < 0 else nl
            ls, le = _trim(text, pos, line_end)
            pos = line_end + 1
            if ls >= le:
                continue
            heading = first_line and " ".join(text[ls:le].split()) == " ".join(str(ch["title"]).split())
            first_line = False
            # A thought keeps its span (brackets included), so the ids of a book made before this stay the same.
            kinds = [("heading", ls, le)] if heading else [("thought", ls, le)] if THOUGHT.fullmatch(text, ls, le) \
                else _pieces(text, ls, le)
            for kind, ps, pe in kinds:
                ps, pe = _trim(text, ps, pe)
                for s, e in _split_long(text, ps, pe, max_chars):
                    s, e = _trim(text, s, e)
                    if s >= e or not READABLE.search(text[s:e]):
                        continue
                    out.append({"id": f"c{section + 1:03d}-u{original_seq + 1:05d}-p{s}", "chapter": ci, "seq": seq,
                                "start": s, "end": e, "kind": kind, "speaker": "narrator",
                                "text": text[s:e], "speak": speak_text(text, s, e, ruby, dictionary)})
                    seq += 1
                    original_seq += 1
    return out


def digest(utterances, extra=""):
    h = hashlib.sha256(extra.encode())
    for u in utterances:
        h.update(f"{u['id']}\0{u['speak']}\0".encode())
    return h.hexdigest()[:16]
