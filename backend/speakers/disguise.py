"""Disguise: the speaker is the true person (default voice), the persona is the appearance. Two steps.
1. K3 records (apparent name, true name, first line, line where it is revealed) re-assign the apparent person's lines in range.
2. The dedicated D stage: find passages that reveal "X is really Y" (the quoted evidence must be found in the book text,
   else the claim is dropped), then judge every line of the apparent person from the start of the book as REAL or FAKE with
   that evidence. D overrules step 1 where it decided."""
import collections
import re
from concurrent.futures import ThreadPoolExecutor

from . import cast as C
from . import doc as D
from . import prompts as P

WIN, OV = 4000, 400


def qnum(qid: str) -> int:
    return int(qid[1:])


def _qid(x, doc):
    m = re.search(r"q\d{4,}", x or "")
    return m.group(0) if m and m.group(0) in doc.by_qid else None


def apply_records(rows: dict, cast: list, records: list, doc: D.Doc) -> dict:
    """K3 disguise records. Returns a copy; changed rows get speaker=true person, persona=apparent, reveal_qid."""
    out = {q: dict(r) for q, r in rows.items()}
    order = sorted(out, key=qnum)
    group = lambda n: next(({c["name"], *c.get("aliases", [])} for c in cast if c["name"] == n), {n})
    for d in records:
        a = C.resolve_loose(cast, d["apparent"]) or re.split(r"[（(]", d["apparent"])[0]
        t = C.resolve_loose(cast, d["true"]) or re.split(r"[（(]", d["true"])[0]
        if a == t:
            continue
        mine = [q for q in order if out[q]["speaker"] in group(a)]
        if not mine:
            continue
        s0, e0 = _qid(d.get("start"), doc) or mine[0], _qid(d.get("reveal"), doc) or mine[-1]
        if qnum(e0) < qnum(s0):
            s0, e0 = e0, s0
        for q in mine:
            if qnum(s0) <= qnum(q) <= qnum(e0):
                out[q].update(persona=a, speaker=t, reason="K3dis", reveal_qid=_qid(d.get("reveal"), doc))
    return out


# ---------------------------------------------------------------- D stage
def _windows(t, first=0):
    out, pos = [], 0
    if first:
        end = first
        nl = t.find("\n", end)
        end = nl if 0 <= nl - end <= 1500 else end
        pos = end
    while pos < len(t):
        end = min(len(t), pos + WIN)
        nl = t.find("\n", end)
        end = len(t) if nl < 0 or nl - end > 1500 else nl
        out.append((max(0, pos - OV), end))
        pos = end
    return out


def scan(call, doc: D.Doc, par: int, stats: dict, spans=None) -> list[dict]:
    """`spans`: (start, end) in the marked text; only the windows that touch one are read (a run over some chapters)."""
    t = doc.marked
    ws = [(a, False) for a in _windows(t)] + [(a, False) for a in _windows(t, 2000)] + [(a, True) for a in _windows(t)]
    if spans is not None:
        ws = [w for w in ws if any(w[0][0] < e and s < w[0][1] for s, e in spans)]

    def one(aa):
        (s, e), th = aa
        txt = call("D_scan", P.D_SCAN, "## 本文\n" + t[s:e] + "\n\n上の本文の変装の明かしを出力せよ。",
                   max_tokens=4000 if th else 700, thinking=th, label=f"window {s}{' think' if th else ''}")
        rows = []
        for ln in txt.splitlines():
            c = [x.strip() for x in ln.split("\t")]
            if c[0] == "R" and len(c) >= 4 and c[1] and c[2] and c[1] != c[2]:
                ev = D.MARK.sub("", c[3])
                rows.append({"apparent": c[1], "true": c[2], "evidence": ev, "near": _qid(c[4] if len(c) > 4 else "", doc),
                             "pos": D.verify_quote(doc, ev)})
        return rows
    with ThreadPoolExecutor(par) as ex:
        res = list(ex.map(one, ws))
    out, seen = [], set()
    for rows in res:
        for r in rows:
            if r["pos"] is None:
                stats["evidence_rejected"] += 1       # the quote is not in the book: the claim becomes nothing
                continue
            if r["evidence"][:30] in seen:
                continue
            seen.add(r["evidence"][:30])
            out.append(r)
    return out


def consolidate(call, cands: list, cast: list) -> list[dict]:
    if not cands:
        return []
    lst = "\n".join(f"- {c['name']}（別名: {'、'.join(c.get('aliases', [])[:8]) or 'なし'}）" for c in cast)
    listing = "\n".join(f"[{i}] {c['apparent']} | {c['true']} | {c['evidence']}" for i, c in enumerate(cands))
    txt = call("D_merge", P.D_MERGE, f"## 人物一覧\n{lst}\n\n## 候補\n{listing}\n\n整理せよ。", max_tokens=1500)
    out = []
    for ln in txt.splitlines():
        c = [x.strip() for x in ln.split("\t")]
        if len(c) >= 3 and c[0] != "なし":
            idx = [int(x) for x in re.findall(r"\d+", c[2]) if int(x) < len(cands)]
            if idx:
                out.append({"apparent": c[0], "true": c[1], "cand": idx})
    return out


def run(call, doc: D.Doc, cast: list, base: dict, par: int, spans=None) -> tuple[dict, list, dict]:
    """`base`: qid -> row (speakers before K3 records). Returns (verdicts qid -> [(A, T, 'FAKE'|'REAL')], records, stats).
    A record: {A, T, evidence: [{quote, pos}], reveal_qid}."""
    stats = collections.Counter()
    cands = scan(call, doc, par, stats, spans)
    # A model can reuse the same evidence indices for unrelated pairs. A quote
    # appearing in the text does not establish a disguise for every speaker.
    sources = [(C.resolve_loose(cast, d["apparent"]), C.resolve_loose(cast, d["true"])) for d in cands]
    recs = []
    for r in consolidate(call, cands, cast):
        a, t = C.resolve_loose(cast, r["apparent"]), C.resolve_loose(cast, r["true"])
        if not a or not t or a == t:
            continue
        matched = [cands[i] for i in dict.fromkeys(r["cand"]) if sources[i] == (a, t)]
        if not matched:
            stats["pair_rejected"] += 1
            continue
        evs = [{"quote": d["evidence"], "pos": d["pos"]} for d in matched]
        near = next((d["near"] for d in matched if d["near"]), None)
        recs.append({"A": a, "T": t, "evidence": evs, "near": near})
    merged = collections.OrderedDict()
    for r in recs:
        e = merged.setdefault((r["A"], r["T"]), {"A": r["A"], "T": r["T"], "evidence": [], "near": r["near"]})
        e["evidence"] += [x for x in r["evidence"] if x not in e["evidence"]]
        e["near"] = e["near"] or r["near"]
    recs = list(merged.values())
    order = [q.qid for q in doc.quotes]
    verdict = {}
    for r in recs:
        a, t = r["A"], r["T"]
        grp = lambda n: next(({c["name"], *c.get("aliases", [])} for c in cast if c["name"] == n), {n})
        mine = [q for q in order if q in base and base[q]["speaker"] in grp(a)]
        if not mine:
            continue
        batches, cur = [], []
        for q in mine:
            if cur and doc.by_qid[q].open - doc.by_qid[cur[0]].open > 3500:
                batches.append(cur)
                cur = []
            cur.append(q)
        if cur:
            batches.append(cur)
        evp = sorted(r["evidence"], key=lambda e: e["pos"])[:2]
        ev = "\n".join("・" + e["quote"] + "\n（前後）" + doc.text[max(0, e["pos"] - 900):e["pos"] + 700].replace("\n\n", "\n") for e in evp)
        evpos = min(e["pos"] for e in evp)
        r["reveal_qid"] = r["near"] or (D.quote_at_or_after(doc, evpos).qid if D.quote_at_or_after(doc, evpos) else None)

        def judge(b, a=a, t=t, ev=ev, evpos=evpos):
            s, e = max(0, doc.by_qid[b[0]].open - 1200), min(len(doc.text), doc.by_qid[b[-1]].open + 1500)
            ms, me = D.to_marked(doc, s), D.to_marked(doc, e)
            where = ("あとの部分（約 %d 字あと）" % max(0, evpos - e) if evpos > e else ("前の部分（この本文より前）" if evpos < s else "この本文の中"))
            txt = call("D_judge", P.D_JUDGE.format(A=a, T=t, EV=ev, WHERE=where),
                       "## 本文\n" + doc.marked[ms:me] + f"\n\n対象の台詞（{a} とされている）: {', '.join(b)}\n上の対象の台詞を 1 行ずつ判定せよ。",
                       max_tokens=25 * len(b) + 60, label=f"{a}>{t} {b[0]}")
            got = {}
            for ln in txt.splitlines():
                m = re.match(r"\s*⟦?(q\d{4,})⟧?\s*[\t,|:： ]\s*(FAKE|REAL)", ln)
                if m:
                    got[m.group(1)] = m.group(2)
            return {q: got.get(q) for q in b}
        with ThreadPoolExecutor(par) as ex:
            outs = list(ex.map(judge, batches))
        # range: from the batch nearest the reveal outwards while FAKE continues (two all-REAL batches end it);
        # a person who is mostly the real one (>= 15 lines and twice the disguiser's) is limited to 3500 before / 4000 after the reveal.
        # The disguiser's lines count the ones judged FAKE here too (their lines still sit under the apparent name in `base`).
        cen = lambda b: (doc.by_qid[b[0]].open + doc.by_qid[b[-1]].open) / 2
        k0 = min(range(len(batches)), key=lambda k: abs(cen(batches[k]) - evpos))
        anyfake = lambda k: any(v == "FAKE" for v in outs[k].values())
        keep = {k0}
        for step in (-1, 1):
            k, miss = k0 + step, 0
            while 0 <= k < len(batches):
                if anyfake(k):
                    miss = 0
                    keep.add(k)
                else:
                    miss += 1
                    if miss >= 2:
                        break
                k += step
        n_fake = sum(v == "FAKE" for k in keep for v in outs[k].values())
        nT = sum(1 for q in order if q in base and base[q]["speaker"] in grp(t)) + n_fake
        mis = len(mine) >= 2 * max(nT, 1) and len(mine) >= 15
        for k, o in enumerate(outs):
            if k not in keep:
                continue
            for q, v in o.items():
                if not v or (mis and not (evpos - 3500 <= doc.by_qid[q].open <= evpos + 4000)):
                    continue
                verdict.setdefault(q, []).append((a, t, v))
    stats["records"] = len(recs)
    return verdict, recs, dict(stats)


def apply_verdicts(rows: dict, pre: dict, verdict: dict, recs: list) -> dict:
    """`rows`: after K3 records; `pre`: before. FAKE -> true person (persona = appearance); REAL puts back what the
    model first said when a K3 record had moved the line."""
    out = {q: dict(r) for q, r in rows.items()}
    reveal = {(r["A"], r["T"]): r.get("reveal_qid") for r in recs}
    for q, vs in verdict.items():
        fake = [v for v in vs if v[2] == "FAKE"]
        r = out[q]
        if fake:
            a, t, _ = fake[0]
            r.update(speaker=t, persona=a, reason="D", reveal_qid=reveal.get((a, t)))
        elif r.get("reason") == "K3dis":
            back = pre[q]
            r.update(speaker=back["speaker"], reason=back["reason"], persona=None, reveal_qid=None)
    return out
