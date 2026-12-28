"""Editable voice direction from the rhythm of reliable utterances. Never copy a quote into a caption."""
import collections
import re
from itertools import groupby


# Suggestions, never claims about a character's identity. Index 0 preserves the original direction.
COLORS = ("", "胸に響く深みのある声。", "明るく軽やかな声色。", "息を少し含んだ声。", "艶のある丸い声。", "芯の通った張りのある声。")


def directions(examples):
    """Return editable prompts and within-chapter exchanges in reading order."""
    groups = collections.defaultdict(dict)
    pairs = collections.Counter()
    prev = None
    for (chapter, qid), pieces in groupby(examples, key=lambda x: (x[4], x[1])):
        rows = list(pieces)
        person = rows[0][0]
        if not person or any(not trusted or who != person for who, _, _, trusted, _ in rows):
            prev = None
            continue
        groups[person][chapter, qid] = "".join(r[2] for r in rows)
        if prev and prev[0] == chapter and prev[1] != person:
            pairs[tuple(sorted((prev[1], person)))] += 1
        prev = chapter, person
    out = {}
    for person, quotes in groups.items():
        n = len(quotes)
        if n < 4:
            continue
        def share(pattern):
            return sum(bool(re.search(pattern, line)) for line in quotes.values()) / n

        tone = "歯切れよく、力のある響き。" if share("[！!]") >= .25 else (
            "柔らかく、語尾の余韻を残す声。" if share("[…‥]") >= .25 else "明瞭で、自然な響き。")
        pace = "短い返事にも抑揚をつける。" if share(r"^.{1,10}$") >= .5 else "文の切れ目に短い間を取る。"
        style = "丁寧で落ち着いた話し方。" if share(r"(です|ます|でした|ください)[。、！？!?…]*$") >= .3 else (
            "問いかけは語尾を軽く上げる。" if share("[？?]") >= .25 else "会話のテンポを保つ。")
        out[person] = {"caption": tone + pace + style, "quotes": n}
    # Assign the most frequent speakers first. With more neighbours than options,
    # minimize the number of turns that still repeat an identical prompt.
    neighbours = collections.defaultdict(dict)
    for (a, b), weight in pairs.items():
        if a in out and b in out and out[a]["caption"] == out[b]["caption"]:
            neighbours[a][b] = neighbours[b][a] = weight
    chosen = {}
    for person in sorted(neighbours, key=lambda p: -out[p]["quotes"]):
        cost = [0] * len(COLORS)
        for other, weight in neighbours[person].items():
            if other in chosen:
                cost[chosen[other]] += weight
        choice = min(range(len(cost)), key=cost.__getitem__)
        chosen[person] = choice
        out[person]["caption"] = COLORS[choice] + out[person]["caption"]
    return out, pairs
