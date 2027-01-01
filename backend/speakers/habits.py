"""What tells one person's lines from another's in this book, counted from the lines we are sure of (no model call).

A list of a person's most frequent endings is the same for everybody ("です", "ます"). What separates people is what one
of them says and the others do not: how each calls the others, what each calls themself, turns of phrase of their own.
A name by which only one person calls somebody ("ねえさん") also stops the commonest mix-up: taking the person who is
called for the person who speaks."""
import collections
import re

MIN_USES, MIN_SHARE, MAX_PHRASES, MAX_CALLS = 3, 0.75, 4, 4
FIRST = re.compile(r"(?<![一-龯])(俺様|おれ|俺|オレ|僕|ぼく|ボク|わたくし|わたし|ワタシ|私|あたくし|あたし|わし|ワシ|儂|吾輩|我輩|拙者|余)(?=[はがのもをにとってらじだで、。…？！]|$)")
_CALL_END = r"(?=[、。！？!?…―─～〜\s]|$)"
_BREAK = re.compile(r"[、。！？!?…―─～〜　\s「」『』（）()]+")


def _names(c: dict) -> set:
    return {n for n in (c["name"], *c.get("aliases", [])) if len(n) >= 2}


def _phrases(text: str) -> set:
    """The ends (2-5 characters) and whole short pieces of each clause: where habits of speech sit."""
    out = set()
    for part in _BREAK.split(text):
        out.update(part[-n:] for n in range(2, 6) if len(part) >= n)
    return out


def _own(mine: dict, size: dict, who: str) -> list:
    """(Every set is sorted before use: the text goes into the request, and a stopped run finds its answers by it.)
    Things `who` says at least MIN_USES times and far more often per line than everybody else together."""
    rest = sum(size.values()) - size[who]
    out = []
    for x, per in mine.items():
        k, others = per[who], sum(per.values()) - per[who]
        if k < MIN_USES:
            continue
        rate, other = k / size[who], others / max(rest, 1)
        if rate / (rate + other) >= MIN_SHARE:
            out.append((k * rate / (rate + other), k, x))
    return sorted(out, reverse=True)


def collect(cast: list, lines: dict) -> dict:
    """lines: cast name -> texts that are surely theirs. Returns name -> {self, calls: [[form, person]], called: [[form, caller]], phrases}."""
    lines = {n: t for n, t in lines.items() if t}
    size = {n: len(t) for n, t in lines.items()}
    people = [c for c in cast if not c.get("extra")]
    owner = collections.defaultdict(set)
    for c in people:
        for n in _names(c):
            owner[n].add(c["name"])
    forms = [n for n, who in owner.items() if len(who) == 1]
    uses, ends, selfs = (collections.defaultdict(collections.Counter) for _ in range(3))
    text_of_names = re.compile("|".join(map(re.escape, sorted(forms, key=len, reverse=True)))) if forms else None
    for who, texts in lines.items():
        for t in texts:
            for x in sorted(set(FIRST.findall(t))):
                selfs[who][x] += 1
            for x in sorted(set(text_of_names.findall(t))) if text_of_names else ():
                uses[x][who] += 1
            for x in sorted(_phrases(t)):
                ends[x][who] += 1
    out = {n: {"self": [], "calls": [], "called": [], "phrases": []} for n in {*lines, *(c["name"] for c in people)}}
    for who in lines:
        me = [x for x, k in selfs[who].most_common(2) if k >= 2 and k * 5 >= sum(selfs[who].values())]
        own_name = [(per[who], x) for x, per in uses.items() if owner[x] == {who} and per[who] >= MIN_USES and per[who] * 8 >= size[who]]
        out[who]["self"] = ([max(own_name)[1]] if own_name else []) + me
        for _, k, x in _own(uses, size, who):
            target = next(iter(owner[x]))
            if target == who:
                continue
            if len(out[who]["calls"]) < MAX_CALLS:
                out[who]["calls"].append([x, target])
            # "only one person says it": what the called side is told. A plain name is used by many, so it never gets here.
            if x != target and uses[x][who] >= MIN_SHARE * sum(uses[x].values()):
                out[target]["called"].append([x, who])
        got = []
        for _, k, x in _own(ends, size, who):
            if any(n.endswith(x) for n in owner) or any(x in g or g in x for g in got) or re.fullmatch(r"[一-龯]+", x):
                continue
            got.append(x)
            if len(got) == MAX_PHRASES:
                break
        out[who]["phrases"] = got
    return out


def text(h: dict | None) -> str:
    """h: a fingerprint (one stored by an earlier version has no calls). Written for the model, next to the person's name."""
    if not h:
        return ""
    bits = []
    if h.get("first_person"):
        bits.append("自分のことは" + "／".join(f"「{x}」" for x in h["first_person"]))
    if h.get("calls"):
        bits.append("この人の呼び方 " + "、".join(f"「{x}」={who}" for x, who in h["calls"]))
    if h.get("called"):
        bits.append("、".join(f"「{x}」と呼ぶのはおもに{who}（この人自身は言わない）" for x, who in h["called"][:3]))
    if h.get("endings"):
        bits.append("口癖 " + "".join(f"「…{x}」" for x in h["endings"]))
    return f" 〔話し方: {'。'.join(bits)}〕" if bits else ""


def at_odds(c: dict, line: str) -> bool:
    """The line calls the very person it is given to: it opens by calling their name, or has a name only others use for them."""
    fp = c.get("fingerprint") or {}
    if any(x in line for x, _ in fp.get("called") or ()):
        return True
    head = _BREAK.split(line.lstrip("―─…　 "))[0]
    return head in _names(c) and len(line.strip()) > len(head) + 1
