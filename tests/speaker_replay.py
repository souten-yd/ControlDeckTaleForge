"""Replays what a real model answered (tests/data/speakers/nijumenso-excerpt.json, made by tools/make_replay_fixture.py from the
2026-12-18 evaluation run) as answers in the format each stage of the pipeline asks for. Nothing here calls a model.
Stage is told by the system prompt; the lines asked about are read from the prompt."""
import json
import re
from pathlib import Path

from backend.speakers import prompts as P
from backend.speakers.ai import FakeAI

DATA = Path(__file__).parent / "data" / "speakers"
REVEAL = "ぼくは、あなたのむすこの壮一君じゃありません。お察しのとおり、あなた方が二十面相と呼んでいる盗賊です。"


def load():
    return json.loads((DATA / "nijumenso-excerpt.json").read_text(encoding="utf-8"))


class Replay:
    def __init__(self, fx=None):
        self.fx = fx or load()
        self.rec = self.fx["recorded"]
        self.cast = {c["name"]: c for c in self.fx["cast"]}
        self.stages = []

    def _ids(self, user):
        m = re.search(r"対象の台詞: ([^\n]*)", user)
        return re.findall(r"q\d{4,}", m.group(1)) if m else []

    def answer(self, messages, thinking):
        system, user = messages[0]["content"], messages[1]["content"]
        r = self.rec
        if system == P.K1:
            seen, out = [], []
            for q in self._ids(user):
                n = r[q]["persona"]
                if n not in seen and n in self.cast:
                    seen.append(n)
                    out.append(f"P\t{n}\t{'／'.join(self.cast[n]['aliases'][:3]) or '-'}\t{self.cast[n]['note'][:15]}\t1")
            self.stages.append("K1")
            return "\n".join(out) or "なし"
        if system in (P.K3_DISGUISE, P.K3_MERGE, P.C5_NEW):
            self.stages.append("none")
            return "なし"
        if system == P.QL2_NEW:
            self.stages.append("QL2")
            return "\n".join(f"{q}\t{r[q]['persona']}\t{r[q]['conf']}" for q in self._ids(user))
        if system == P.C5_WIDE or system == P.T_REJUDGE:
            self.stages.append("wide")
            return "UNKNOWN\t0.5"
        if system == P.D_SCAN:
            self.stages.append("D_scan")
            if REVEAL in user:
                return f"R\t壮一君\t二十面相\t{REVEAL}\tq0077"
            return "なし"
        if system == P.D_MERGE:
            self.stages.append("D_merge")
            return "壮一君\t二十面相\t0"
        if system.startswith(P.D_JUDGE[:20]):
            self.stages.append("D_judge")
            ids = re.findall(r"q\d{4,}", re.search(r"とされている）: ([^\n]*)", user).group(1))
            return "\n".join(f"{q}\t{'FAKE' if r[q]['speaker'] != r[q]['persona'] else 'REAL'}" for q in ids)
        if system == P.T_TRACK:
            self.stages.append("T")
            body = user.split("## 連なり")[1].split("## 直後")[0]
            ids = re.findall(r"⟦(q\d{4,})⟧", body)
            return "参加者\t二十面相,壮太郎\n" + "\n".join(f"{q}\t{r[q]['speaker']}" for q in ids)
        raise AssertionError("unexpected prompt: " + system[:40])


def fake_ai(fx=None) -> tuple[FakeAI, Replay]:
    rp = Replay(fx)
    return FakeAI(rp.answer), rp
