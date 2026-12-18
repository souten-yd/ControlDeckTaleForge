"""Builds tests/data/speakers/nijumenso-excerpt.json, the fixture of the speaker-analysis accuracy regression test.

Inputs (the 2026-12-18 evaluation, ~/ControlDeck-評価/話者判定/): gold/gold.jsonl (answers made by hand for a public-domain
work: Edogawa Ranpo, 怪人二十面相, Aozora Bunko) and results/DT_orig8_V4.jsonl (what Qwen4-35B-A3B answered in the real run
of the adopted flow). Only the first 84 lines (q0001-q0084; the text is the matching start of the book) are kept: the stretch
holds a disguise (a "son" who is the thief, revealed at q0077), a long two-person exchange and narration-free runs.

What is "recorded": per line, the name the model gave before the disguise stage (`persona` when the disguise stage moved the
line, else `speaker`), the final speaker, and its confidence. The test turns them back into model answers in the format each
stage expects (tests/speaker_replay.py) and runs the real pipeline over them. Usage:
  python3 tools/make_replay_fixture.py ~/ControlDeck-評価/話者判定 tests/data/speakers/nijumenso-excerpt.json
"""
import json
import sys
from pathlib import Path

# The evaluation's automatic cast names -> the name in the hand-made cast / gold ("accept").
GOLD_NAME = {"二十面相": "二十面相", "壮二君": "羽柴壮二", "壮太郎": "羽柴壮太郎", "近藤老人": "近藤老人", "壮一君": "羽柴壮一"}
N = 84


def main(src: Path, out: Path):
    gold = {}
    for line in open(src / "gold/gold.jsonl", encoding="utf-8"):
        g = json.loads(line)
        if g["id"].startswith("nijumenso:q") and int(g["id"][-4:]) <= N:
            gold[g["id"].split(":")[1]] = g["accept"]
    rec = {}
    for line in open(src / "results/DT_orig8_V4.jsonl", encoding="utf-8"):
        r = json.loads(line)
        if r["id"].startswith("nijumenso:q") and int(r["id"][-4:]) <= N:
            rec[r["id"].split(":")[1]] = {"speaker": r["speaker"], "persona": r.get("persona") or r["speaker"], "conf": r["conf"]}
    casts = {c["name"]: c for c in json.load(open(src / "cast/nijumenso.cast.json", encoding="utf-8"))["characters"]}
    cast = []
    for name, gname in GOLD_NAME.items():
        g = casts[gname]
        cast.append({"name": name, "gold": gname, "aliases": [a for a in [gname, *g.get("aliases", [])] if a != name],
                     "note": g.get("note", "")})
    out.write_text(json.dumps({"work": "怪人二十面相（江戸川乱歩・青空文庫）の冒頭 84 台詞", "lines": N, "cast": cast,
                               "gold": gold, "recorded": rec}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(len(gold), "gold lines,", len(rec), "recorded,", len(cast), "people")


if __name__ == "__main__":
    main(Path(sys.argv[1]).expanduser(), Path(sys.argv[2]))
