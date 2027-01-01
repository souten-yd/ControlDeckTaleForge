"""A short self-written story (Aozora notation) with a scripted fake model that knows the truth of every line.
Features it exercises: one person written three ways (昴 / スバル / 那月昴), a run of lines with no narration, a person in
disguise (the old man who is really the thief クロ) revealed by a sentence of the book, and lines the model is unsure about.
No real work is used."""
import re

from backend.speakers import prompts as P
from backend.speakers.ai import AIUnavailable, FakeAI

REVEAL = "老人の正体は、怪盗クロだった。"
# (kind, ...): n = narration; q = line (name the model gives, true name, confidence, text)
PARTS = [
    ("n", "　朝の港に、那月昴《なつきすばる》が立っていた。"),
    ("q", "昴", "昴", 0.95, "今日は風が強いな"), ("n", "と昴は言った。"),
    ("n", "　妹の灯《あかり》が駆けてきた。"),
    ("q", "灯", "灯", 0.95, "お兄ちゃん、朝ごはんだよ"),
    ("q", "スバル", "昴", 0.95, "ああ、すぐ行く"),
    ("q", "灯", "灯", 0.95, "ねえ、スバル兄さん。昨日の船、見た？"),
    ("q", "スバル", "昴", 0.95, "見たとも。あれは古い帆船だった"),
    ("q", "灯", "灯", 0.95, "でも幽霊が出るって噂だよ"),
    ("q", "昴", "昴", 0.95, "馬鹿な。ぼくは信じないぞ"),
    ("q", "灯", "灯", 0.95, "じゃあ確かめに行こうよ"),
    ("q", "昴", "昴", 0.6, "……仕方ないな"),
    ("n", "　二人は骨董屋《こっとうや》をのぞいた。"),
    ("q", "老人", "クロ", 0.95, "いらっしゃい。珍しい時計があるよ"),
    ("q", "那月昴", "昴", 0.95, "ぼくは時計より、この古い地図が気になります"),
    ("q", "老人", "クロ", 0.9, "それは高いぞ。ひひひ"),
    ("n", "　店を出ると、灯が首をかしげた。"),
    ("q", "灯", "灯", 0.95, "あのおじいさん、変な声だったね"),
    ("n", "　その夜、地図の謎が解けた。" + REVEAL),
    ("q", "クロ", "クロ", 0.95, "ふふ、気づいたか。おれは怪盗クロだ。"),
    ("q", "昴", "昴", 0.95, "やはり変装だったのか"),
    ("q", "クロ", "クロ", 0.5, "さらばだ"),
]
TEXT = "灯台の町\r\n架空 作者\r\n\r\n" + "\r\n".join(
    p[1] if p[0] == "n" else "「" + p[4] + "」" for p in PARTS) + "\r\n"
# Lines after a narration part that closes the sentence ("と昴は言った。") sit on the same line in the real book:
TEXT = TEXT.replace("」\r\nと昴は言った。", "」と昴は言った。")
QUOTES = [p for p in PARTS if p[0] == "q"]
VARIANTS = ["昴", "スバル", "那月昴"]


class Script:
    """Answers in each stage's format from the truth above. Switches change what the 'model' does."""

    def __init__(self, *, merge=True, reveal=True, evidence=REVEAL, k3_record=None, down_after=None):
        self.merge, self.reveal, self.evidence, self.k3_record = merge, reveal, evidence, k3_record
        self.down_after, self.n, self.seen = down_after, 0, []
        self.down = False

    def ids(self, user):
        m = re.search(r"対象の台詞: ([^\n]*)", user)
        return re.findall(r"q\d{4,}", m.group(1)) if m else []

    def q(self, qid):
        return QUOTES[int(qid[1:]) - 1]

    def answer(self, messages, thinking):
        system, user = messages[0]["content"], messages[1]["content"]
        self.n += 1
        if self.down_after is not None and self.n > self.down_after and self.down:
            raise AIUnavailable("fake outage")
        if system == P.K1:
            self.seen.append(user)
            names = []
            for qid in self.ids(user):
                n = self.q(qid)[1]
                if n not in names:
                    names.append(n)
            if "昴" in names:
                names += [v for v in VARIANTS if v not in names]
            return "\n".join(f"P\t{n}\t-\t{n}の説明\t1" for n in names) or "なし"
        if system == P.K3_DISGUISE:
            return f"D\t{self.k3_record[0]}\t{self.k3_record[1]}\t-\tq0014" if self.k3_record else "なし"
        if system == P.K3_MERGE:
            self.seen.append(user)
            idx = {m.group(2): int(m.group(1)) for m in re.finditer(r"\[(\d+)\] ([^ |]+) \|", user)}
            ids = [idx[v] for v in VARIANTS if v in idx]
            return f"那月昴\t{','.join(map(str, ids))}" if self.merge and len(ids) >= 2 else "なし"
        if system == P.K3_VERIFY:
            pairs = re.findall(r"\[(\d+)\]\n  A: ([^（]+)[^\n]*\n[^\n]*\n  B: ([^（]+)", user)
            return "\n".join(f"{k}\t{'同' if {a, b} <= set(VARIANTS) else '別'}" for k, a, b in pairs)
        if system == P.K3_DIS_MERGE:
            return f"{self.k3_record[0]}\t{self.k3_record[1]}\t-\tq0014"
        if system == P.QL2_NEW:
            return "\n".join(f"{q}\t{self.q(q)[1] if self.q(q)[1] != '昴' or True else ''}\t{self.q(q)[3]}" for q in self.ids(user))
        if system in (P.C5_WIDE, P.T_REJUDGE):
            return "UNKNOWN\t0.5"
        if system == P.SETTLE:
            return "\n".join(f"{q}\tUNKNOWN\t0.5" for q in re.findall(r"⟦(q\d{4,})⟧", user))
        if system == P.C5_NEW:
            return "なし"
        if system == P.D_SCAN:
            if self.reveal and REVEAL in user:
                return f"R\t老人\tクロ\t{self.evidence}\tq0015"
            return "なし"
        if system == P.D_MERGE:
            return "老人\tクロ\t0"
        if system.startswith(P.D_JUDGE[:20]):
            ids = re.findall(r"q\d{4,}", re.search(r"とされている）: ([^\n]*)", user).group(1))
            return "\n".join(f"{q}\t{'FAKE' if self.q(q)[1] == '老人' else 'REAL'}" for q in ids)
        if system == P.T_TRACK:
            body = user.split("## 連なり")[1].split("## 直後")[0]
            return "参加者\t昴,灯\n" + "\n".join(f"{q}\t{self.q(q)[2]}" for q in re.findall(r"⟦(q\d{4,})⟧", body))
        raise AssertionError("unexpected prompt " + system[:30])


def fake(**kw) -> tuple[FakeAI, Script]:
    s = Script(**kw)
    return FakeAI(s.answer), s
