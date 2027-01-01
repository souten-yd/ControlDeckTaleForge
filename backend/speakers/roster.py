"""Keeps the cast of a long book apart: what may be one person, what may not, whose alias a name is, who is present.

Measured 2027-01-01 on a book of 1.46 million characters: one request listed ~500 names, the grouping it returned joined
main characters who talk to each other (a fifth of the sampled lines went to the wrong person, at confidence 0.9+).
The per-chunk extraction already knew better: it had listed the two as different speakers of the same scene again and
again. So the extraction decides what a grouping may do, and a grouping nothing supports is asked about pair by pair.
Nothing here knows a book, a name or a genre.
"""
import collections
import functools
import itertools
import re

from . import prompts as P

PRONOUNS = frozenset("俺 おれ オレ 僕 ぼく ボク 私 わたし わたくし あたし あたくし わし ワシ 儂 拙者 我 我輩 吾輩 自分 彼 彼女 あいつ こいつ "
                     "語り手 主人公 ナレーター 男 女 少年 少女 人 声 本人 相手 誰か".split())
HONORIFIC = re.compile("(?:さん|さま|様|君|くん|ちゃん|殿下|殿|閣下|陛下|氏|先生|先輩|嬢|兄上|姉上|兄さん|姉さん|おじさん|おばさん)$")
TITLE = re.compile("(?:公爵|侯爵|伯爵|子爵|男爵|大将|中将|少将|准将|大佐|中佐|少佐|大尉|中尉|少尉|将軍|提督|隊長|団長|皇子|皇女|王子|王女|王太子)$")
BRACKET = re.compile("[（(]([^（）()]*)[）)]?")
WORD = re.compile("[一-龯々ぁ-ゖァ-ヺーA-Za-zＡ-Ｚａ-ｚ]")
JUNK = re.compile(r"^[\W\d_ー]*$|[0-9０-９][.．]")
TOGETHER_MIN, TOGETHER_RATIO = 2, 0.12      # listed side by side this often = two people
ALIAS_MIN = 2
OWNER_SHARE = 0.7                           # an alias said of several people belongs to one only when this much points there
VERIFY_BATCH = 12


@functools.lru_cache(maxsize=20000)
def base(name: str) -> str:
    """The name without honorific or title ("ハルカ殿下" -> "ハルカ"); the name itself when nothing else is left."""
    out = name
    for rx in (HONORIFIC, TITLE, HONORIFIC):
        cut = rx.sub("", out)
        out = cut if len(cut) >= 2 else out
    return out


def split_name(name: str) -> tuple[str, list[str]]:
    """"俺（ハヤト）" -> ("ハヤト", ["俺"]); "ミナ（本名）" -> ("ミナ", ["本名"]); emoticons go; "A／B" -> ("A", ["B"])."""
    inner = [x.strip() for x in BRACKET.findall(name)]
    outer = BRACKET.sub("", name).strip(" 　）)（(")
    words = [x for x in inner if len(WORD.findall(x)) >= 2 and len(WORD.findall(x)) >= len(x) * 0.7]
    parts = [x.strip() for x in re.split("[／/]", outer) if x.strip()]
    if not parts:
        return (words[0], words[1:]) if words else (name.strip(), [])
    extra = parts[1:]
    for w in words:
        if "の" in w:                       # "副官（ミナの副官）": the bracket says whose, so it is the better name
            if w.endswith(parts[0]):
                parts[0] = w
        else:
            extra.append(w)
    if parts[0] in PRONOUNS:
        real = next((x for x in extra if x not in PRONOUNS), None)
        if real:
            return real, [parts[0], *[x for x in extra if x != real]]
    return parts[0], [x for x in extra if x != parts[0]]


def tidy(rows: list[dict]) -> list[dict]:
    """The extraction's people with plain names. Two spellings of one chunk that become the same name are one row."""
    out = []
    for r in rows:
        people = collections.OrderedDict()
        for p in r["P"]:
            name, extra = split_name(p["name"])
            if not WORD.search(name):
                continue
            als = [a for x in [*p["aliases"], *extra] for a in (lambda s: [s[0], *s[1]])(split_name(x))
                   if a != name and not JUNK.search(a)]
            e = people.setdefault(name, {**p, "name": name, "aliases": [], "spoke": False})
            e["aliases"] += [a for a in als if a not in e["aliases"]]
            e["spoke"] = e["spoke"] or p["spoke"]
            e["desc"] = e["desc"] or p["desc"]
        out.append({**r, "P": list(people.values())})
    return out


def related_only(a: str, b: str) -> bool:
    """"ゲンゾウの妻" and "ゲンゾウ": named through the other, so not that person."""
    for x, y in ((a, b), (b, a)):
        head, of, rest = x.partition("の")
        if of and rest and len(base(y)) >= 2 and base(y) in head:
            return True
    return False


def tokens(name: str) -> list[str]:
    return [t for t in re.split("[・=＝ 　]", base(name)) if len(t) >= 2]


class Guard:
    """What the per-chunk extraction knows about pairs of names."""

    def __init__(self, rows: list[dict], text: str = ""):
        self.n, self.together, self.said = collections.Counter(), collections.Counter(), collections.Counter()
        self.text = text
        self.full = collections.defaultdict(set)      # a token -> the longer names that carry it
        for r in rows:
            names = sorted({p["name"] for p in r["P"] if p["spoke"]})
            self.n.update(names)
            self.together.update(itertools.combinations(names, 2))
            for p in r["P"]:
                self.said.update((a, p["name"]) for a in p["aliases"])
        for name in {*self.n, *(a for a, _ in self.said)}:
            parts = tokens(name)
            if len(parts) > 1:
                for t in parts:
                    self.full[t].add(name)

    def apart(self, a: str, b: str) -> bool:
        """Never one person: one is named through the other, or both keep being listed as speakers of the same chunk."""
        if a == b:
            return False
        if related_only(a, b):
            return True
        if self.sure(a, b):
            return False
        k = self.together[tuple(sorted((a, b)))]
        return k >= TOGETHER_MIN and k >= TOGETHER_RATIO * min(self.n[a] or k, self.n[b] or k)

    def sure(self, a: str, b: str) -> bool:
        """One person by the form of the names alone: the same but for a title, or the only full name that has this part."""
        if base(a) == base(b) and (a in (base(b), b) or b in (base(a), a)):
            return True
        for x, y in ((a, b), (b, a)):
            owners = {base(f) for f in self.full.get(base(x), ())}
            if len(owners) == 1 and base(y) in owners:
                return True
        return False

    def supported(self, a: str, b: str) -> bool:
        if self.sure(a, b):
            return True
        k = self.together[tuple(sorted((a, b)))]
        return a not in PRONOUNS and b not in PRONOUNS and self.said[a, b] + self.said[b, a] >= max(ALIAS_MIN, 2 * k + 1)

    def snippets(self, name: str, n: int = 2) -> str:
        out, at = [], -1
        for _ in range(n):
            at = self.text.find(name, at + 1)
            if at < 0:
                break
            out.append(self.text[max(0, at - 50):at + 90].replace("\n", " "))
            at += 2000
        return " … ".join(out) or "（本文にこの表記なし）"


def verify(call, pairs: list[tuple[dict, dict]], guard: Guard) -> set[int]:
    """Indices of the pairs the model confirms as one person. Silence or a broken answer confirms nothing."""
    yes = set()
    for i in range(0, len(pairs), VERIFY_BATCH):
        batch = pairs[i:i + VERIFY_BATCH]

        def who(e):
            return f"{e['name']}（別の呼ばれ方: {'、'.join(sorted(e['aliases'])[:5]) or '-'}）{' / '.join(e['desc'])}\n    本文: {guard.snippets(e['name'])}"
        body = "\n".join(f"[{k}]\n  A: {who(a)}\n  B: {who(b)}" for k, (a, b) in enumerate(batch))
        txt = call("K3_verify", P.K3_VERIFY, body + "\n\n各組を判定せよ。", max_tokens=20 * len(batch) + 60, label=f"pairs {i}")
        for k, v in re.findall(r"(?m)^\s*\[?(\d{1,3})\]?\s*[\t,|:：\s]\s*(同|別)", txt):
            if v == "同" and int(k) < len(batch):
                yes.add(i + int(k))
    return yes


def clean_aliases(cast: list[dict], guard: Guard, keep=()) -> None:
    """Each alias leads to one person or to nobody. An alias is dropped when it is somebody else's name, when it only
    relates to somebody ("…の妻"), or when it was said of several people and none of them clearly owns it."""
    mine = {c["name"]: {c["name"], *(m["name"] for m in c.get("members", []))} for c in cast}
    owner = {}
    for c in cast:
        for n in mine[c["name"]]:
            owner.setdefault(n, c["name"])
            owner.setdefault(base(n), c["name"])
    votes = collections.defaultdict(collections.Counter)
    for (alias, name), k in guard.said.items():
        if name in owner:
            votes[alias][owner[name]] += k
    for c in cast:
        fixed = set(keep.get(c["name"], ())) if keep else set()
        out = []
        for a in dict.fromkeys(c.get("aliases", [])):
            if a in fixed:
                out.append(a)
                continue
            if a == c["name"] or len(a) > 20 or JUNK.search(a) or not WORD.search(a):
                continue
            if owner.get(a, owner.get(base(a), c["name"])) != c["name"]:
                continue
            if a not in mine[c["name"]]:
                if any(related_only(a, x) for x in owner):
                    continue
                v = votes[a]
                if sum(v.values()) and v[c["name"]] < OWNER_SHARE * sum(v.values()):
                    continue
                if a in PRONOUNS and v[c["name"]] < 3:
                    continue
            out.append(a)
        c["aliases"] = out


# People without a name ("a soldier", "a shopkeeper") are many, and one line each. They are offered as three standing
# roles, so a line of theirs is not pressed on whoever with a name stands nearby, and so they can be given a voice.
EXTRAS = ("端役・男性", "端役・女性", "端役・その他")


def extras() -> list[dict]:
    notes = ("男性の", "女性の", "性別の分からない、または人でない")
    return [{"name": n, "aliases": ["端役"] if n == EXTRAS[2] else [], "note": f"一覧に無い、名前の無い{k}端役（兵士・店員・通行人・部下など）",
             "style": "", "speaks": True, "members": [], "extra": True, "weight": 0} for n, k in zip(EXTRAS, notes)]


ALWAYS = 4          # the people of the most chunks are always offered: a narrator may go unnamed for pages
MIN_LOCAL = 40      # a cast this small is given whole


def present(ch: dict, cast: list[dict]) -> list[dict]:
    """The people this chunk can be about: named in it or in its context, extracted from it, or always there.
    A listing of the whole cast of a long book makes the model pick people who are nowhere near the scene."""
    if len(cast) <= MIN_LOCAL:
        return cast
    text = ch["ctx"] + ch["body"]
    often = {c["name"] for c in sorted(cast, key=lambda c: -c.get("weight", 0))[:ALWAYS]}
    out = [c for c in cast if c["name"] in often or c.get("extra") or c.get("id") or
           ch.get("n") in c.get("chunks", ()) or any(len(n) >= 2 and n not in PRONOUNS and n in text for n in (c["name"], base(c["name"]), *tokens(c["name"]), *c.get("aliases", [])))]
    return out or cast
