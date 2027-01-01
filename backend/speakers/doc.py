"""The book as speaker analysis sees it: quotes (the unit that gets a speaker), a marked text, chunks, runs.

A quote is one bracketed span 「…」/『…』. M0's utterance splitter may cut a long quote into several
utterances; they all belong to one quote and share its speaker. The marked text carries `⟦q0001⟧` just before each
opening bracket, so the model can name a line without quoting it. Positions are code points of `book["text"]`.
"""
from dataclasses import dataclass, field
import bisect
import re

from .. import utterances as utt

MARK = re.compile(r"⟦(q\d{4,})⟧")
CHUNK_SIZE, CHUNK_CTX = 8000, 2000   # 2026-12-19 実測: 967 台詞で 4000 は 87.5%・8000 は 93.2%・16000 は 89.6%、呼び出しは 8000 で 33% 減（~/ControlDeck-評価/2026-12-19-TaleForge製品版の話者判定の実測.md）
WIDE = 4000                      # +-chars of context when a line is judged again
MAX_RUN_GAP_LINES = 2


@dataclass
class Quote:
    qid: str
    idx: int
    utt_ids: list
    chapter: int
    open: int          # position of the opening bracket
    start: int         # first character inside
    end: int           # end of the content (closing bracket excluded)
    close: int         # just after the closing bracket (== end when the quote is unclosed)
    text: str
    thought: bool = False   # a line in round brackets: thought, not said (never part of an exchange)
    m_start: int = 0   # marker position in the marked text
    m_end: int = 0     # position of `close` in the marked text


@dataclass
class Doc:
    text: str
    marked: str
    quotes: list
    by_qid: dict = field(default_factory=dict)
    by_utt: dict = field(default_factory=dict)
    _flat: tuple | None = None
    _opens: list | None = None
    _shift: list | None = None


def qid_of(n: int) -> str:
    return f"q{n:04d}"


def build(book: dict, utterances: list | None = None) -> Doc:
    text = book["text"]
    utterances = utterances if utterances is not None else utt.split_book(book)
    groups: list[list[dict]] = []
    prev = None
    for u in utterances:
        if u["kind"] not in ("dialogue", "thought"):
            prev = None
            continue
        gap = text[prev["end"]:u["start"]] if prev else ""
        cont = prev is not None and prev["chapter"] == u["chapter"] and prev["kind"] == u["kind"] and \
            not gap.strip(utt.TRIM + "\n") and not (u["kind"] == "thought" and "\n" in gap)
        if cont:
            groups[-1].append(u)
        else:
            groups.append([u])
        prev = u
    quotes = []
    for n, g in enumerate(groups, 1):
        a, b = g[0]["start"], g[-1]["end"]
        if g[0]["kind"] == "thought":
            quotes.append(Quote(qid_of(n), n, [u["id"] for u in g], g[0]["chapter"], a, a, b, b, text[a:b], True))
            continue
        o = a - 1
        while o > 0 and text[o] in utt.TRIM:
            o -= 1
        if text[o] not in utt.OPEN:
            o = a
        close = b + 1 if b < len(text) and text[b] in utt.CLOSE else b
        quotes.append(Quote(qid_of(n), n, [u["id"] for u in g], g[0]["chapter"], o, a, b, close, text[a:b]))
    out, last, shift = [], 0, 0
    for q in quotes:
        mark = f"⟦{q.qid}⟧"
        out.append(text[last:q.open])
        out.append(mark)
        q.m_start = q.open + shift
        shift += len(mark)
        q.m_end = q.close + shift
        last = q.open
    out.append(text[last:])
    d = Doc(text=text, marked="".join(out), quotes=quotes)
    d.by_qid = {q.qid: q for q in quotes}
    d.by_utt = {uid: q for q in quotes for uid in q.utt_ids}
    return d


CUT_REACH = 1500   # how far past CHUNK_SIZE a chunk may grow to end at a natural break


def _cut(t: str, pos: int, end: int) -> int:
    """Where a chunk that would end at `end` really ends: the next line end within CUT_REACH; else just after the next
    「。」 or 「」」 that is outside any 「」『』 within CUT_REACH; else at `end` itself.
    2026-12-19: the old rule took the whole rest of the book (75,000 characters in one chunk) when no line end came
    within 1500 characters (a long paragraph), so a chunk never grows past CHUNK_SIZE + CUT_REACH now."""
    if end >= len(t):
        return len(t)
    nl = t.find("\n", end, end + CUT_REACH)
    if nl >= 0:
        return nl
    depth = 0
    for ch in t[pos:end]:
        depth += ch in "「『"
        depth -= ch in "」』" and depth > 0
    for i in range(end, min(len(t), end + CUT_REACH)):
        ch = t[i]
        if ch in "「『":
            depth += 1
        elif ch in "」』":
            depth = max(0, depth - 1)
            if depth == 0 and ch == "」":
                return i + 1
        elif ch == "。" and depth == 0:
            return i + 1
    return end


def chunks(doc: Doc) -> list[dict]:
    """About 8000 characters each (CHUNK_SIZE), cut at a line end; the previous 2000 characters (CHUNK_CTX) are read-only context.
    Targets are the quotes whose marker starts inside the chunk body. Chunks without a quote are skipped."""
    t, out, pos, n = doc.marked, [], 0, 0
    while pos < len(t):
        end = _cut(t, pos, min(len(t), pos + CHUNK_SIZE))
        body, ctx = t[pos:end], t[max(0, pos - CHUNK_CTX):pos]
        ids = MARK.findall(body)
        if ids:
            n += 1
            out.append({"n": n, "ids": ids, "body": body, "ctx": ctx,
                        "inside": [q for q in ids if inside_sentence(doc, doc.by_qid[q])]})
        pos = end
    return out


NOTE_MAX = 140


def cast_note(c: dict) -> str:
    return (c.get("note") or "")[:NOTE_MAX] + (c.get("style") or "")


def cast_listing(cast: list) -> str:
    """The one way the people are shown to the model, with how they speak. (Until 2027-01 the per-chunk judge had a copy
    without the style, so the pass made to use the style asked the very same question again.)"""
    return "\n".join(f"- {c['name']}（別名: {'、'.join(c.get('aliases', [])) or 'なし'}）{cast_note(c)}" for c in cast)


def inside_sentence(doc: Doc, q: Quote) -> bool:
    """Narration touches the bracket on both sides (… は「…」として …): measured on hand-labelled lines, 5 of 7 such
    brackets were a term, a title or an emphasis that nobody says."""
    return not q.thought and doc.text[q.open - 1:q.open].strip(" \n\u3000。！？!?」』）)—―─…") != "" and \
        doc.text[q.close:q.close + 1].strip(" \n\u3000") != ""


def inside_note(ch: dict) -> str:
    """Tells the judge which brackets of this chunk stand inside a sentence ("" when none)."""
    here = [q for q in ch["ids"] if q in ch.get("inside", ())]
    return ("\n\n文の途中に置かれた括弧: " + ", ".join(here) + "。題名・語句の引用・強調・様子のたとえなら、誰の台詞でもないので NONE。"
            "実際に声に出した言葉なら、その話者。") if here else ""


def chunk_task(ch: dict, cast: list | None, label: str = "塊") -> str:
    head = "" if cast is None else "## 人物一覧\n" + cast_listing(cast) + "\n\n"
    return (f"# {label} {ch['n']}\n対象の台詞: {', '.join(ch['ids'])}\n\n{head}"
            f"## 直前の文脈（読むだけ・対象外）\n{ch['ctx']}\n\n## 本文\n{ch['body']}\n")


def wide(doc: Doc, qid: str, cur: dict, span: int = WIDE) -> tuple[str, str]:
    """Context of +-`span` characters around one quote with the target marked; the other markers are removed.
    Second value: the current speaker of up to 40 nearby quotes (a hint that may be wrong)."""
    t, q = doc.marked, doc.by_qid[qid]
    s = q.m_start
    lo, hi = max(0, s - span), min(len(t), s + span)
    near = [i for i in MARK.findall(t[lo:hi]) if i != qid]
    mlen = len(qid) + 2
    body = MARK.sub("", t[lo:s]) + "⟦TARGET⟧" + MARK.sub("", t[s + mlen:hi])
    return body, "\n".join(f"{i}\t{cur.get(i, '-')}" for i in near[:40])


def around(doc: Doc, ids: list, cur: dict, span: int) -> tuple[str, str]:
    """Like `wide` for several quotes of one scene: their own markers stay, and the hints leave them out."""
    t, keep = doc.marked, set(ids)
    lo, hi = max(0, doc.by_qid[ids[0]].m_start - span), min(len(t), doc.by_qid[ids[-1]].m_start + span)
    body = MARK.sub(lambda m: m.group(0) if m.group(1) in keep else "", t[lo:hi])
    near = [i for i in MARK.findall(t[lo:hi]) if i not in keep]
    return body, "\n".join(f"{i}\t{cur.get(i, '-')}" for i in near[:60])


def find_runs(doc: Doc, minlen: int = 3) -> list[list[Quote]]:
    """Quotes with no narration between them (only blank space and at most two line breaks)."""
    runs, cur = [], []
    for q in [*doc.quotes, None]:
        if q is None or q.thought:
            if len(cur) >= minlen:
                runs.append(cur)
            cur = []
            continue
        if cur:
            gap = doc.text[cur[-1].close:q.open]
            if not gap.strip(utt.TRIM + "\n") and gap.count("\n") <= MAX_RUN_GAP_LINES:
                cur.append(q)
                continue
            if len(cur) >= minlen:
                runs.append(cur)
        cur = [q]
    return runs


def verify_quote(doc: Doc, quote: str) -> int | None:
    """Position of `quote` in the book text, or None. Machine check of a model's evidence: whitespace is ignored
    on both sides, nothing else is normalised, and a quote shorter than 6 characters is never accepted."""
    q = re.sub(r"\s+", "", quote or "")
    if len(q) < 6:
        return None
    if doc._flat is None:
        idx = [i for i, ch in enumerate(doc.text) if not ch.isspace()]
        doc._flat = ("".join(doc.text[i] for i in idx), idx)
    flat, idx = doc._flat
    k = flat.find(q)
    return idx[k] if k >= 0 else None


def to_marked(doc: Doc, pos: int) -> int:
    """Position in the marked text of position `pos` of the book text."""
    if doc._opens is None:
        doc._opens = [q.open for q in doc.quotes]
        doc._shift = [0]
        for q in doc.quotes:
            doc._shift.append(doc._shift[-1] + len(q.qid) + 2)
    return pos + doc._shift[bisect.bisect_right(doc._opens, pos)]


def quote_at_or_after(doc: Doc, pos: int) -> Quote | None:
    """The first quote that opens at or after `pos` (text position)."""
    i = bisect.bisect_left([q.open for q in doc.quotes], pos)
    return doc.quotes[i] if i < len(doc.quotes) else None


HALF_CTX = 500        # the read-only context of a second half is kept short so that a half is always smaller than the whole
MIN_SPLIT = 600       # a chunk body shorter than this is not divided again
MAX_SPLIT_DEPTH = 3   # one chunk is divided at most into 8


def halve(ch: dict) -> list[dict]:
    """A chunk divided in half at the line end (else the 「。」/「」」) nearest the middle. Each half keeps its own targets;
    the second half's read-only context is the end of the first (the markers stay)."""
    body = ch["body"]
    mid = len(body) // 2
    cut = body.rfind("\n", 0, mid + 1)
    if cut < mid // 2:
        cut = max(body.rfind("。", 0, mid + 1), body.rfind("」", 0, mid + 1))
    cut = cut + 1 if cut >= mid // 2 else mid
    parts = [(body[:cut], ch["ctx"]), (body[cut:], (ch["ctx"] + body[:cut])[-HALF_CTX:])]
    out = []
    for b, c in parts:
        ids = MARK.findall(b)
        if ids:
            out.append({"n": ch["n"], "ids": ids, "body": b, "ctx": c,
                        "inside": ch.get("inside", [])})
    return out


def with_halving(call, ch: dict, run, combine, depth: int = 0):
    """`run(chunk, splittable)` makes the model call(s) for one chunk (it passes `splittable` to `call`). When the chunk
    cannot be answered as it is (too long / empty answer) it is divided in half and each half is done the same way
    (`combine` joins the halves' results); at the end of the cut the chunk is done once more without its read-only context,
    and if even that fails `call` leaves it "not judged" and the run goes on."""
    from .ai import NeedsSplit

    try:
        return run(ch, True)
    except NeedsSplit:
        halves = halve(ch) if depth < MAX_SPLIT_DEPTH and len(ch["body"]) >= MIN_SPLIT else []
        if len(halves) < 2:
            return run({**ch, "ctx": ""}, False)
        call.note("split_calls")
        return combine([with_halving(call, h, run, combine, depth + 1) for h in halves])
