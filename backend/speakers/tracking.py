"""Exchange tracking (T): in a run of 3+ lines with no narration between them, ask who the two (or three) speakers are and
who says each line (plain and thinking), compare with a strict alternation rule and a wide re-judging, then take a
5-way vote (analysis so far, tracker, thinking tracker, alternation, re-judge); ties keep the analysis so far.
Changes only lines nobody has fixed by hand and the disguise stage did not decide."""
import collections
import re
from concurrent.futures import ThreadPoolExecutor

from . import cast as C
from . import doc as D
from . import prompts as P
from . import roster as R

SPECIAL = ("MULTI", "NONE", "UNKNOWN")
MIN_RUN = 3


def _parse(txt, cast):
    got = {}
    for ln in txt.splitlines():
        m = re.match(r"\s*⟦?(q\d{4,})⟧?\s*[\t,|:： ]\s*(.+?)\s*$", ln)
        if m:
            name = C.clean_name(m.group(2))
            sp = re.split(r"[（(]", name)[0].strip()
            got[m.group(1)] = C.resolve(cast, sp) or name
    return got


def run(call, doc: D.Doc, cast: list, rows: dict, protected: set, par: int, scope: set | None = None) -> tuple[dict, set, dict]:
    """Returns ({qid: new speaker name}, conflicting qids, stats). `scope`: only the exchanges that hold one of these quotes."""
    runs = D.find_runs(doc, MIN_RUN)
    if scope is not None:
        runs = [rn for rn in runs if any(q.qid in scope for q in rn)]

    def lst_of(text):
        """The people around these lines (the whole cast when it is small)."""
        return "\n".join(f"- {c['name']}（別名: {'、'.join(c.get('aliases', [])[:6]) or 'なし'}）{(c.get('note') or '')[:60]}{c.get('style') or ''}"
                         for c in R.present({"ctx": "", "body": text}, cast))
    t = doc.marked
    base = {q: r["speaker"] for q, r in rows.items()}

    def track(rn):
        ids = [q.qid for q in rn]
        s, e = rn[0].m_start, rn[-1].m_end
        body = t[s:e]
        cb, ca = D.MARK.sub("", t[max(0, s - 1200):s]), D.MARK.sub("", t[e:e + 600])
        n = len(ids)
        here = lst_of(t[max(0, s - 2500):e + 1200] + "\n" + "\n".join(base.get(q) or "" for q in ids))
        txt = call("T_track", P.T_TRACK, f"## 人物一覧\n{here}\n\n## 直前の本文（参考）\n{cb}\n\n## 連なり\n{body}\n\n## 直後の本文（参考）\n{ca}\n\n上の連なりの台詞 {n} 件の話し手を出力せよ。",
                   max_tokens=30 * n + 100, label=f"run {ids[0]}")
        cb2, ca2 = D.MARK.sub("", t[max(0, s - 2500):s]), D.MARK.sub("", t[e:e + 1200])
        tx = call("T_track_think", P.T_TRACK, f"## 人物一覧\n{here}\n\n## 直前の本文（参考）\n{cb2}\n\n## 連なり\n{body}\n\n## 直後の本文（参考）\n{ca2}\n\n上の連なりの台詞 {n} 件の話し手を出力せよ。",
                  max_tokens=7000, thinking=True, label=f"run {ids[0]}")
        return ids, _parse(txt, cast), _parse(tx, cast)
    with ThreadPoolExecutor(par) as ex:
        tracked = list(ex.map(track, runs))
    sig, todo = {}, []
    for ids, got, got2 in tracked:
        bl = [base.get(q) for q in ids]
        top = [n for n, _ in collections.Counter(x for x in bl if x and x not in SPECIAL).most_common(2)]
        rule = None
        if len(top) == 2:
            best = None
            for ph in (0, 1):
                seq = [top[(i + ph) % 2] for i in range(len(ids))]
                sc = sum(a == b for a, b in zip(seq, bl))
                if best is None or sc > best[0]:
                    best = (sc, seq)
            rule = best[1]
        for i, q in enumerate(ids):
            l = got.get(q)
            sig[q] = {"base": bl[i], "llm": l, "llm2": got2.get(q), "rule": rule[i] if rule else None}
            if l is None:
                continue
            if rule is None:
                if l != bl[i] and C.resolve(cast, l):
                    todo.append(q)
            elif l != rule[i]:
                todo.append(q)

    def redo(q):
        body, near = D.wide(doc, q, base)
        txt = call("T_rejudge", P.T_REJUDGE, f"## 人物一覧\n{lst_of(near + body)}\n\n## 近くの台詞の現在の割り当て\n{near}\n\n## 本文\n{body}\n\n対象の台詞 ⟦TARGET⟧ の話者を出力せよ。",
                   max_tokens=60, label=q)
        name, _ = C.split_name_conf(txt.strip().splitlines()[0] if txt.strip() else "")
        return q, ((C.resolve(cast, re.split(r"[（(]", name)[0].strip()) or name) or None)
    with ThreadPoolExecutor(par) as ex:
        outs = dict(ex.map(redo, todo))
    changes, conflicts = {}, set()
    names = {c['name'] for c in cast} - set(SPECIAL)
    for q, s in sig.items():
        s["rejudge"] = outs.get(q) if outs.get(q) and C.resolve(cast, outs[q]) else None
        if q in protected:
            continue
        # The base and the alternation rule are correlated. A majority can
        # hide two incompatible readings of the very same exchange.
        if s["llm"] in names and s["llm2"] in names and s["llm"] != s["llm2"]:
            conflicts.add(q)
        c = collections.Counter(x for x in (s["base"], s["llm"], s["llm2"], s["rule"], s["rejudge"]) if x)
        top = c.most_common()
        if not top or (len(top) > 1 and top[0][1] == top[1][1]):
            continue
        new = top[0][0]
        if new != s["base"] and new not in SPECIAL and C.resolve(cast, new):
            changes[q] = C.resolve(cast, new)
    return changes, conflicts, {"conflicts": len(conflicts), "runs": len(runs), "rejudged": len(todo), "changed": len(changes)}
