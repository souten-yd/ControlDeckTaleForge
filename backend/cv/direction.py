"""Editable voice direction from the rhythm of reliable utterances. Never copy a quote into a caption."""
import collections
import re


def directions(examples):
    groups = collections.defaultdict(dict)
    for person, qid, text, trusted in examples:
        if trusted:
            quotes = groups[person]
            quotes[qid] = quotes.get(qid, "") + text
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
    return out
