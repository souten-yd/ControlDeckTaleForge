"""Cast of the whole book: per-chunk extraction (K1), name merging across the book (K3, up to 3 rounds),
disguise records, speaking-style fingerprints (C8). A cast entry is
{name, aliases, note, style, speaks, members:[{name, aliases}], id?, fingerprint?}; `members` are the names that
were merged into it (kept so a merge can be undone)."""
import collections
import re
from concurrent.futures import ThreadPoolExecutor

from . import doc as D
from . import prompts as P

FIRST_PERSON = re.compile(r"(おれ|俺|僕|ぼく|わたくし|わたし|私|あたし|わし|あたくし|ワタシ|ボク|オレ)")
FP_MIN_LINES, FP_MIN_CONF = 3, 0.9
NOTE_MAX = 140


def cast_note(c: dict) -> str:
    return ((c.get("note") or "") + (c.get("style") or ""))[:NOTE_MAX]


def listing(cast: list) -> str:
    return "\n".join(f"- {c['name']}（別名: {'、'.join(c.get('aliases', [])) or 'なし'}）{cast_note(c)}" for c in cast)


# A model sometimes copies a whole line of the cast listing ("- 壮一君（別名: ぼく、壮一）note") instead of the name.
_LISTING_ECHO = re.compile(r"\s*[（(]\s*別名\s*[:：].*$", re.S)
_CONF = r"(?:0?\.\d+|[01](?:\.\d+)?)"
_NAME_CONF = re.compile(rf"^(?P<name>.+?)[\s|,\t<]+(?P<conf>{_CONF})\s*$")


def clean_name(sp: str) -> str:
    """The one place that turns an answered name into a name: no list bullet, and no copied "（別名: …）" tail."""
    sp = (sp or "").strip()
    sp = re.sub(r"^[-・*]\s+", "", sp)
    return _LISTING_ECHO.sub("", sp).strip()


def split_name_conf(text: str) -> tuple[str, float | None]:
    """`name<sep>0.9` with a tab, `|`, `,` or only blanks as the separator -> (clean name, confidence).
    No confidence in the text -> (clean name, None)."""
    text = (text or "").strip()
    m = _NAME_CONF.match(text)
    if not m:
        return clean_name(text), None
    try:
        return clean_name(m.group("name")), min(float(m.group("conf")), 1.0)
    except ValueError:
        return clean_name(text), None


def _matches(cast, sp):
    name = clean_name(sp)
    exact = {c["name"] for c in cast if c["name"] == name}
    return exact or {c["name"] for c in cast if name in c.get("aliases", [])}


def ambiguous(cast, sp):
    return len(_matches(cast, sp)) > 1


def resolve(cast: list, sp: str) -> str | None:
    matches = _matches(cast, sp)
    return next(iter(matches)) if len(matches) == 1 else None


def resolve_loose(cast: list, n: str) -> str | None:
    """Exact name/alias, else a name/alias of two or more characters contained in (or containing) `n`.
    A bracketed part ("木下虎吉（コック）") is tried when the whole does not match."""
    def one(x):
        x = re.split(r"[（(]", clean_name(x))[0].strip()
        r = resolve(cast, x)
        if r:
            return r
        if len(x) < 2 or ambiguous(cast, x):
            return None
        matches = {c["name"] for c in cast
                   if any(len(y) >= 2 and (y in x or x in y) for y in [c["name"], *c.get("aliases", [])])}
        return next(iter(matches)) if len(matches) == 1 else None
    r = one(n)
    if r:
        return r
    m = re.search(r"[（(]([^）)]+)[）)]", n)
    return one(m.group(1)) if m else None


# ---------------------------------------------------------------- K1: people of each chunk
def parse_people(txt: str, *, body: str = "") -> list[dict]:
    out = []
    for line in txt.splitlines():
        c = [x.strip() for x in line.split("\t")]
        # Some models join P to a name, then mix notes and quote ids into the remaining columns.
        # Trust only a name attested in this chunk, never infer aliases from damaged columns.
        if len(c) >= 3 and re.fullmatch(r"P[一-龯々ぁ-ゖァ-ヺー・]{1,40}", c[0]):
            name = c[0][1:]
            if name in body and any(c[1:]):
                out.append({"name": name, "aliases": [], "desc": "", "spoke": c[-1] != "0"})
        elif c[0] == "P" and len(c) >= 3 and c[1]:
            out.append({"name": c[1], "aliases": [a for a in re.split(r"[／/、]", c[2]) if a and a != "-"],
                        "desc": c[3] if len(c) > 3 else "", "spoke": (c[4] == "1") if len(c) > 4 else True})
    return out


def k1(call, doc: D.Doc, chunks: list, par: int) -> list[dict]:
    def run(ch, splittable):
        txt = call("K1", P.K1, D.chunk_task(ch, None) + "\n\n上の本文の人物（P 行）と変装（D 行）を出力せよ。",
                   max_tokens=1500, label=f"chunk {ch['n']}", splittable=splittable)
        return {"n": ch["n"], "P": parse_people(txt, body=ch["body"]), "D": parse_disguise(txt), "ids": ch["ids"]}

    def join(parts):
        return {"n": parts[0]["n"], "P": [p for x in parts for p in x["P"]],
                "D": [d for x in parts for d in x["D"]], "ids": [i for x in parts for i in x["ids"]]}

    def one(ch):
        return D.with_halving(call, ch, run, join)
    with ThreadPoolExecutor(par) as ex:
        return list(ex.map(one, chunks))


def parse_disguise(txt: str) -> list[dict]:
    out = []
    for line in txt.splitlines():
        c = [x.strip() for x in line.split("\t")]
        if c[0] == "D" and len(c) >= 3:
            out.append({"apparent": clean_name(c[1]), "true": clean_name(c[2]), "start": c[3] if len(c) > 3 else "-",
                        "reveal": c[4] if len(c) > 4 else "-"})
    return out


def disguise_candidates(call, chunks: list, par: int) -> list[tuple[int, dict]]:
    """K3's per-chunk disguise look (thinking). K1 alone cannot establish a disguise."""
    def run(ch, splittable):
        txt = call("K3_disguise", P.K3_DISGUISE, D.chunk_task(ch, None) + "\n\n上の本文の変装・なりすましを出力せよ。",
                   max_tokens=5000, thinking=True, label=f"chunk {ch['n']}", splittable=splittable)
        return [(ch["n"], d) for d in parse_disguise(txt)]

    def one(ch):
        return D.with_halving(call, ch, run, lambda parts: [x for p in parts for x in p])
    with ThreadPoolExecutor(par) as ex:
        return [x for r in ex.map(one, chunks) for x in r]


def consolidate_disguise(call, cands: list) -> list[dict]:
    cand = [(n, d) for n, d in cands if d["apparent"] and d["true"] and d["apparent"] != d["true"]]
    out = []
    if cand:
        lines = "\n".join(f"{n} | {d['apparent']} | {d['true']} | {d['start']} | {d['reveal']}" for n, d in cand)
        txt = call("K3_disguise_merge", P.K3_DIS_MERGE, lines + "\n\n整理せよ。", max_tokens=800)
        for line in txt.splitlines():
            c = [x.strip() for x in line.split("\t")]
            if len(c) >= 4 and c[0] != "なし":
                out.append({"apparent": clean_name(c[0]), "true": clean_name(c[1]), "start": c[2], "reveal": c[3]})
    return out


# ---------------------------------------------------------------- K3: one cast for the book
def separate_roles(rows, candidates):
    """Keep two speaking roles distinct only when both extractions agree at a known reveal."""
    by_chunk = collections.defaultdict(list)
    for n, d in candidates:
        by_chunk[n].append(d)
    pairs = set()
    for row in rows:
        if not row.get("D") or row["n"] not in by_chunk:
            continue
        people = [p for p in row["P"] if p["spoke"]]
        ids = set(row["ids"])

        def roles(d):
            return (resolve_loose(people, d["apparent"]), resolve_loose(people, d["true"]), d["reveal"])

        confirmed = {roles(d) for d in by_chunk[row["n"]]}
        for d in row["D"]:
            a, t, q = roles(d)
            if a and t and a != t and q in ids and (a, t, q) in confirmed:
                pairs.add((a, t))
    return pairs


def _merge_indices(numbers: str, size: int) -> list[int]:
    """Reject a malformed group as a whole. Numbers in explanations are not character indices."""
    numbers = numbers.strip()
    if re.fullmatch(r"\[[^\[\]]+\]", numbers):
        numbers = numbers[1:-1]
    indices = []
    for token in re.split("[,、，]", numbers):
        token = token.strip()
        if not re.fullmatch(r"(?:\d{1,8}|\[\d{1,8}\])", token):
            return []
        i = int(token.strip("[]"))
        if i >= size:
            return []
        indices.append(i)
    return list(dict.fromkeys(indices))


def _guarded(call, ents: list, proposals: list, guard) -> list:
    """The proposed groups reduced to the joins that hold: refused when the extraction kept the names apart, taken when
    the names or the extraction support them, asked about pair by pair otherwise. Joins the form of the names already
    proves are added. Returned groups do not overlap."""
    from . import roster

    names = [{e["name"], *(m["name"] for m in e["members"])} for e in ents]
    parent = list(range(len(ents)))

    def find(x):
        while parent[x] != x:
            x = parent[x]
        return x

    def apart(i, j):
        return any(guard.apart(a, b) for a in names[i] for b in names[j])

    def join(i, j):
        i, j = find(i), find(j)
        if i != j and not apart(i, j):
            parent[j] = i
            names[i] |= names[j]
    at = {e["name"]: i for i, e in enumerate(ents)}
    for i, e in enumerate(ents):
        for full in {f for t in {roster.base(e["name"]), e["name"]} for f in {t, *guard.full.get(t, ())}}:
            if full in at and at[full] != i and guard.sure(e["name"], full):
                join(at[full], i)
    ask = []
    for _, idx in proposals:
        head = max(idx, key=lambda i: len(ents[i]["chunks"]))
        for i in idx:
            if find(i) == find(head) or apart(find(i), find(head)):
                continue
            if any(guard.supported(a, b) for a in names[find(i)] for b in names[find(head)]):
                join(head, i)
            else:
                ask.append((head, i))
    yes = roster.verify(call, [(ents[a], ents[b]) for a, b in ask], guard) if ask else set()
    for k in sorted(yes):
        join(*ask[k])
    groups = collections.defaultdict(list)
    for i in range(len(ents)):
        groups[find(i)].append(i)
    # The name readers see most is the one shown; between equals, the one the model called the most formal.
    formal = {name for name, _ in proposals}
    return [(max((ents[i] for i in g), key=lambda e: (len(e["chunks"]), e["name"] in formal))["name"], g)
            for g in groups.values() if len(g) > 1]


def merge(call, rows: list, seeds: list | None = None, rounds: int = 3, *, separate=(), guard=None) -> list[dict]:
    """Pool the people of all chunks, then ask the model to group names of one person (thinking), up to 3 rounds
    while it still finds groups. `seeds` are people known before (series ledger / a person's earlier edits): they
    enter the listing as ordinary entries and keep their name and id when a group contains them.
    `guard` (roster.Guard): what the extraction knows about pairs; it refuses a join, or has it confirmed first."""
    pool = collections.OrderedDict()
    for r in rows:
        for p in r["P"]:
            e = pool.setdefault(p["name"], {"name": p["name"], "aliases": set(), "desc": [], "chunks": [], "spoke": False,
                                            "members": [{"name": p["name"], "aliases": []}], "seed": None})
            e["aliases"] |= set(p["aliases"])
            e["chunks"].append(r["n"])
            e["spoke"] |= p["spoke"]
            e["members"][0]["aliases"] = sorted(e["aliases"])
            if p["desc"] and p["desc"] not in e["desc"] and len(e["desc"]) < 3:
                e["desc"].append(p["desc"])
    ents = [e for e in pool.values() if e["spoke"]]
    for s in seeds or []:
        hit = next((e for e in ents if e["name"] == s["name"]), None)
        if hit:
            hit["seed"] = s
            hit["aliases"] |= set(s.get("aliases", []))
        else:
            ents.append({"name": s["name"], "aliases": set(s.get("aliases", [])), "desc": [s.get("note", "")[:30]] if s.get("note") else [],
                         "chunks": [], "spoke": True, "members": [], "seed": s})
    for _ in range(rounds):
        def line(i, e):
            return f"[{i}] {e['name']} | {'、'.join(sorted(e['aliases'])[:6]) or '-'} | {' / '.join(e['desc'])} | {','.join(map(str, sorted(set(e['chunks']))[:8])) or '-'}"
        txt = call("K3_merge", P.K3_MERGE, "\n".join(line(i, e) for i, e in enumerate(ents)) + "\n\n上の一覧を名寄せせよ。",
                   max_tokens=12000, thinking=True)
        parent = list(range(len(ents)))

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x
        # Retain original members across rounds, including groups renamed by the model.
        roles = [{e["name"], *(m["name"] for m in e["members"])} for e in ents] if separate else []
        rep, proposed_names = {}, collections.defaultdict(set)
        proposals = []
        for ln in txt.splitlines():
            c = ln.split("\t")
            if len(c) < 2:
                continue
            proposed = clean_name(c[0])
            idx = _merge_indices(c[1], len(ents))
            if proposed and len(idx) > 1:
                proposals.append((proposed, idx))
        if guard:
            proposals = _guarded(call, ents, proposals, guard)
        for proposed, idx in proposals:
            if separate:
                roots = {find(j) for j in idx}
                names = {proposed}.union(*(roles[j] for j in roots))
                if any(a in names and t in names for a, t in separate):
                    continue
                roles[find(idx[0])] = names
            for j in idx:
                proposed_names[j].add(proposed)
                parent[find(j)] = find(idx[0])
            rep[find(idx[0])] = proposed
        groups = collections.defaultdict(list)
        for i in range(len(ents)):
            groups[find(i)].append(i)
        # The service keys character ids by name. Reserve each name for one component only.
        owners = collections.defaultdict(set)
        for i, entry in enumerate(ents):
            owners[entry["name"]].add(find(i))
        for g in groups:
            if g in rep:
                owners[rep[g]].add(g)
        new = []
        for g, mem in groups.items():
            # A repeated index under competing names can connect an entire cast by transitivity.
            # Keep this component intact and still accept unrelated consistent groups.
            seeds_in = [ents[i]["seed"] for i in mem if ents[i]["seed"]]
            if (len({s["id"] for s in seeds_in if s.get("id")}) > 1
                    or (g in rep and len(owners[rep[g]]) > 1)
                    or any(len(proposed_names[i]) > 1 for i in mem)):
                new.extend(ents[i] for i in mem)
                continue
            names = [ents[i]["name"] for i in mem]
            seeds_in.sort(key=lambda s: not s.get("id"))
            name = (seeds_in[0]["name"] if seeds_in else
                    rep.get(g) or max(names, key=lambda n: sum(len(ents[i]["chunks"]) for i in mem if ents[i]["name"] == n)))
            al = set(names)
            for i in mem:
                al |= ents[i]["aliases"]
            al.discard(name)
            new.append({"name": name, "aliases": al, "desc": sum((ents[i]["desc"] for i in mem), [])[:3],
                        "chunks": sum((ents[i]["chunks"] for i in mem), []), "spoke": True,
                        "members": [m for i in mem for m in ents[i]["members"]],
                        "seed": seeds_in[0] if seeds_in else None})
        if len(new) == len(ents):
            break
        ents = new
    out = []
    for e in ents:
        item = {"name": e["name"], "aliases": sorted(e["aliases"]), "note": " / ".join(e["desc"])[:60], "style": "",
                "speaks": True, "members": [m for m in e["members"] if m["name"] != e["name"]], "weight": len(set(e["chunks"])),
                "chunks": sorted(set(e["chunks"]))}
        if e["seed"]:
            for k in ("id", "fingerprint", "voice_policy", "ledger"):
                if e["seed"].get(k):
                    item[k] = e["seed"][k]
        out.append(item)
    return out


# ---------------------------------------------------------------- C8: speaking-style fingerprints
def fingerprint(quotes: list[str], human: list[str] | None = None) -> dict | None:
    """First person and sentence endings of one person from lines known to be theirs; None when too few lines.
    Lines a person fixed by hand count as certain and are the preferred example."""
    human = human or []
    qs = list(quotes) + list(human)
    if len(qs) < FP_MIN_LINES:
        return None
    fp = collections.Counter(m for q in qs for m in FIRST_PERSON.findall(q)).most_common(2)
    end = collections.Counter(re.sub(r"[。！？!?…、 　]+$", "", q)[-2:] for q in qs).most_common(3)
    ex = (human[-1] if human else sorted(qs, key=len)[len(qs) // 2])[:25]
    return {"first_person": [x for x, _ in fp], "endings": [x for x, _ in end if x], "example": ex, "lines": len(qs)}


def style_text(fp: dict | None) -> str:
    if not fp:
        return ""
    return f" 〔口調: 一人称={'/'.join(fp['first_person']) or '-'}、語尾={'/'.join(fp['endings'])}、例「{fp['example']}」〕"


def add_fingerprints(cast: list, rows: dict, quote_text: dict, human_lines: dict | None = None) -> int:
    """`rows`: qid -> {speaker (a cast name), conf}. Sets cast[i]['style'] and ['fingerprint']; returns how many people got one."""
    mine = collections.defaultdict(list)
    for qid, r in rows.items():
        if r["conf"] >= FP_MIN_CONF and qid in quote_text:
            mine[r["speaker"]].append(quote_text[qid])
    n = 0
    for c in cast:
        if c.get("extra"):
            continue
        fp = fingerprint(mine.get(c["name"], []), (human_lines or {}).get(c["name"]))
        if fp:
            c["fingerprint"], c["style"] = fp, style_text(fp)
            n += 1
    return n
