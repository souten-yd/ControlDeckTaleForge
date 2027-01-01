"""Line-by-line speaker attribution: QL2 (one call per ~8000-character chunk with the cast) and C5 (the lines the model
left unknown, was unsure of, or gave to a new person are judged again with +-4000 characters; up to 2 rounds).
Result rows: qid -> {speaker (cast name | MULTI | NONE | UNKNOWN), conf, reason, surface}."""
import collections
import re
from concurrent.futures import ThreadPoolExecutor

from . import cast as C
from . import doc as D
from . import habits
from . import prompts as P
from . import roster as R

SPECIAL = ("MULTI", "NONE", "UNKNOWN")
SETTLE_SPAN, SETTLE_GROUP, SETTLE_REACH = 2500, 8, 1500      # characters, lines, characters
LOW_CONF = 0.7           # judged again below this (not the "needs attention" threshold)


def parse_lines(txt: str) -> dict:
    """`q0001<sep>name<sep>0.9` per line (the separator may be a tab, `|`, `,`, `:` or only blanks). qid -> (name, conf)."""
    got = {}
    for ln in txt.splitlines():
        # A missing first separator is recoverable for a Japanese name next to a complete numeric id.
        ln = re.sub(r"^(\s*q\d{4,})(?=[一-龯々ぁ-ゖァ-ヺ])", r"\1\t", ln.replace("<TAB>", "\t"))
        m = re.match(r"\s*⟦?(q\d{4,})⟧?\s*[\t,|:：\s]\s*(.+?)\s*$", ln)
        if m:
            name, conf = C.split_name_conf(m.group(2))
            if re.fullmatch(r".+(?:と|、|＆|&).+\s+MULTI", name):
                name = "MULTI"
            if name:
                got[m.group(1)] = (name, 0.5 if conf is None else conf)
    return got


FORMAT_WORDS = {"タブ", "tab", "人物名", "話者", "話し手", "name", "speaker", "new", "不明", "-", "なし"}


def group_answer(name: str, cast: list | None) -> str:
    """Models sometimes return joined names instead of MULTI, or copy a word of the format ("タブ") where the name goes.
    Never split a known full name."""
    if name.removeprefix("NEW:").strip().lower() in FORMAT_WORDS and not (cast and C.resolve(cast, name)):
        return "UNKNOWN"
    if not cast or name in SPECIAL or not re.search("[と、＆&]", name):
        return name
    if C.resolve(cast, name) or C.ambiguous(cast, name):
        return name
    parts = re.split("[と、＆&]", name.removeprefix("NEW:"))
    people = {C.resolve(cast, part.strip()) for part in parts}
    if None not in people and len(people) == len(parts) and all(part.strip() for part in parts):
        return "MULTI"
    return name


def ql2(call, chunks: list, cast: list | None, par: int, *, system: str, stage: str) -> dict:
    def run(ch, splittable):
        n = len(ch["ids"])
        here = R.present(ch, cast) if cast else cast
        txt = call(stage, system, D.chunk_task(ch, here) + D.inside_note(ch) + f"\n\n上の対象の台詞 {n} 件について、1 行ずつ答えよ。",
                   max_tokens=40 * n + 100, label=f"chunk {ch['n']}", splittable=splittable)
        got = parse_lines(txt)
        return {q: {"speaker": group_answer(got.get(q, ("UNKNOWN", 0.0))[0], cast), "conf": got.get(q, ("UNKNOWN", 0.0))[1],
                    "reason": stage, "surface": got.get(q, ("UNKNOWN", 0.0))[0]} for q in ch["ids"]}

    def one(ch):
        return D.with_halving(call, ch, run, lambda parts: {q: r for p in parts for q, r in p.items()})
    out = {}
    with ThreadPoolExecutor(par) as ex:
        for r in ex.map(one, chunks):
            out.update(r)
    return out


def _wide_judge(call, doc, cast, qid, cur, stage):
    body, near = D.wide(doc, qid, cur)
    txt = call(stage, P.C5_WIDE,
               f"## 人物一覧\n{C.listing(R.present({'ctx': near, 'body': body}, cast))}\n\n## 近くの台詞の現在の割り当て\n{near}\n\n## 本文\n{body}\n\n対象の台詞 ⟦TARGET⟧ の話者を出力せよ。",
               max_tokens=60, label=qid)
    first = txt.strip().splitlines()[0] if txt.strip() else ""
    name, conf = C.split_name_conf(first)
    return qid, group_answer(name or "UNKNOWN", cast), (0.5 if conf is None else conf)


NEW_BATCH = 20   # candidates per request (the people list is repeated in each)


def _ask_batches(call, names: list, ask, depth: int = 0) -> list[str]:
    """`ask(names, splittable)` answers for these candidates. Batches of NEW_BATCH; one that is too long / empty is halved
    (down to one candidate); one that still cannot be answered is left "not judged" (the candidate stays as it was)."""
    from .ai import NeedsSplit

    out = []
    for i in range(0, len(names), NEW_BATCH):
        batch = names[i:i + NEW_BATCH]
        try:
            out.append(ask(batch, True))
        except NeedsSplit:
            if len(batch) < 2:
                out.append(ask(batch, False))      # call() leaves it not judged and counts it
                continue
            call.note("split_calls")
            mid = len(batch) // 2
            out += _ask_batches(call, batch[:mid], ask, depth + 1) + _ask_batches(call, batch[mid:], ask, depth + 1)
    return out


def c5(call, doc: D.Doc, chunks: list, cast: list, fixed: dict, par: int, *, rounds: int, stage: str = "C5") -> tuple[dict, list, list]:
    """Returns (rows, cast, history). `cast` entries may be added to / given aliases (a copy is changed).
    `fixed`: qid -> cast name a person decided; kept as is and used as context, never asked about."""
    cast = [dict(c, aliases=list(c.get("aliases", []))) for c in cast]
    hist, res = [], {}
    for rd in range(rounds):
        res = ql2(call, chunks, cast, par, system=P.QL2_NEW, stage=f"{stage}_r{rd}")
        for q, name in fixed.items():
            if q in res:
                res[q] = {"speaker": name, "conf": 1.0, "reason": "human", "surface": name}
        for q, r in res.items():
            if r["speaker"] not in SPECIAL and not r["speaker"].startswith("NEW:") and q not in fixed:
                n = C.resolve(cast, r["speaker"])
                r["speaker"] = n or "NEW:" + r["speaker"]
        cnt = collections.Counter(r["speaker"] for r in res.values())
        targets = [q for q, r in res.items() if q not in fixed and (
            r["speaker"] == "UNKNOWN" or r["conf"] < LOW_CONF or r["speaker"].startswith("NEW:")
            or (cnt[r["speaker"]] <= 2 and r["speaker"] not in ("MULTI", "NONE", *R.EXTRAS)))]
        cur = {q: r["speaker"] for q, r in res.items()}
        with ThreadPoolExecutor(par) as ex:
            outs = list(ex.map(lambda q: _wide_judge(call, doc, cast, q, cur, f"{stage}_wide{rd}"), targets))
        changed = 0
        for q, sp, cf in outs:
            r = res[q]
            if sp == "UNKNOWN":
                continue
            n = C.resolve(cast, sp) if not sp.startswith("NEW:") and sp not in ("MULTI", "NONE") else None
            nsp = (n or sp) if sp in ("MULTI", "NONE") else (n or (sp if sp.startswith("NEW:") else "NEW:" + sp))
            if nsp != r["speaker"]:
                changed += 1
            r.update(speaker=nsp, conf=cf, reason=f"{stage}_r{rd}", surface=sp.removeprefix("NEW:"))
        # new people: alias of someone / a really new person / not a person
        cands = collections.defaultdict(list)
        for q, r in res.items():
            if r["speaker"].startswith("NEW:"):
                cands[r["speaker"][4:]].append(q)
        cast_changed = 0
        if cands:
            parts = {}
            for n, ids in cands.items():
                body, _ = D.wide(doc, ids[0], {})
                k = body.find("⟦TARGET⟧")
                parts[n] = f"### 候補: {n}（台詞 {len(ids)} 件）\n{body[max(0, k - 400):k + 300]}"

            def ask(names, splittable):
                return call(f"{stage}_new", P.C5_NEW, f"## 現在の人物一覧\n{C.listing(cast)}\n\n" + "\n\n".join(parts[n] for n in names) + "\n\n各候補を判定せよ。",
                            max_tokens=60 * len(names) + 100, label=f"round {rd}", splittable=splittable)
            # All the candidates were one request: with many of them it grew past the model's context (2026-12-20, 43,037
            # tokens against 32,768) and was sent again every minute. They go in batches; a batch that cannot be answered is halved.
            txt = "\n".join(_ask_batches(call, list(parts), ask))
            for ln in txt.splitlines():
                c = [C.clean_name(x) for x in ln.split("\t")]
                if len(c) < 2 or c[0] not in cands:
                    continue
                if c[1] == "ALIAS" and len(c) > 2:
                    target = C.resolve(cast, c[2])
                    if C.ambiguous(cast, c[0]):
                        continue
                    for x in cast:
                        if x["name"] == target:
                            if c[0] not in x["aliases"]:
                                x["aliases"].append(c[0])
                                cast_changed += 1
                            break
                elif c[1] == "ADD" and not C.resolve(cast, c[0]) and not C.ambiguous(cast, c[0]):
                    cast.append({"name": c[0], "aliases": [], "note": (c[2] if len(c) > 2 else "")[:40], "style": "",
                                 "speaks": True, "members": []})
                    cast_changed += 1
                elif c[1] == "MOB" and C.resolve(cast, R.EXTRAS[0]):
                    sex = (c[2] if len(c) > 2 else "")[:1]
                    for q in cands[c[0]]:
                        res[q].update(speaker=R.EXTRAS[{"男": 0, "女": 1}.get(sex, 2)], surface=c[0])
                elif c[1] == "DROP":
                    for q in cands[c[0]]:
                        res[q].update(speaker="UNKNOWN", conf=0.0, reason=f"{stage}_drop")
        for r in res.values():
            if r["speaker"].startswith("NEW:"):
                n = C.resolve(cast, r["speaker"][4:])
                r["speaker"] = n or "UNKNOWN"
                if not n:
                    r["conf"] = 0.0
        hist.append({"round": rd, "targets": len(targets), "changed": changed, "cast_changed": cast_changed,
                     "unknown": sum(r["speaker"] == "UNKNOWN" for r in res.values())})
        if cast_changed == 0 and rd > 0:
            break
        if rd == 0 and cast_changed == 0 and changed == 0:
            break
    return res, cast, hist


SURE = 0.9
SPLIT_CONF = 0.85        # a line on which the readings differ and the closer look gave no answer is never "sure"


def settle(call, doc: D.Doc, cast: list, others: list, rows: dict, fixed: dict, par: int, stage: str = "C8_settle") -> dict:
    """`rows`: the reading we keep; `others`: other readings of the same lines (the first pass, by another model when there is one).
    Where one of them disagrees, the kept one is not sure, or the line calls the very person it is given to, a closer look (thinking, with the
    candidates named) decides. Changes `rows`; returns counts."""
    cur, who = {q: r["speaker"] for q, r in rows.items()}, {c["name"]: c for c in cast}
    heard = {q: [cur[q], *(o[q]["speaker"] for o in others if q in o)] for q in rows}
    odd = {q for q, s in cur.items() if s in who and habits.at_odds(who[s], doc.by_qid[q].text)}
    split = [q for q in rows if q not in fixed and (len(set(heard[q])) > 1 or q in odd or rows[q]["conf"] < SURE)]

    groups = []
    for q in sorted(split, key=lambda q: doc.by_qid[q].m_start):      # lines of one scene are decided together
        if groups and len(groups[-1]) < SETTLE_GROUP and doc.by_qid[q].m_start - doc.by_qid[groups[-1][0]].m_start < SETTLE_REACH:
            groups[-1].append(q)
        else:
            groups.append([q])

    def look(ids):
        body, near = D.around(doc, ids, cur, SETTLE_SPAN)
        asked = "\n".join(f"{q}\t候補: " + "、".join(dict.fromkeys(x for x in heard[q] if x != "UNKNOWN")) for q in ids)
        txt = call(stage, P.SETTLE,
                   f"## 人物一覧\n{C.listing(R.present({'ctx': near, 'body': body}, cast))}\n\n## 近くの台詞の現在の割り当て\n{near}"
                   f"\n\n## 本文\n{body}\n\n## 対象の台詞とこれまでに出た候補\n{asked}\n\n対象の台詞 {len(ids)} 件の話者を出力せよ。",
                   max_tokens=3000 + 400 * len(ids), thinking=True, label=ids[0])
        got, out = parse_lines(txt), []
        for q in ids:
            name, conf = got.get(q, ("", 0.0))
            name = group_answer(name, cast)
            out.append((q, name if name in ("MULTI", "NONE") else C.resolve(cast, name.removeprefix("NEW:")), conf))
        return out
    with ThreadPoolExecutor(par) as ex:
        outs = [x for part in ex.map(look, groups) for x in part]
    changed = 0
    for q, name, conf in outs:
        r = rows[q]
        if name is None:
            r["conf"] = min(r["conf"], SPLIT_CONF)
            continue
        if name == r["speaker"]:
            r["conf"] = conf                       # two looks at the line say the same: the closer one knows how sure it is
            continue
        changed += 1
        r.update(speaker=name, conf=conf, reason=stage, surface=name)
    return {"split": len(split), "calls": len(groups), "at_odds": len(odd), "changed": changed}
