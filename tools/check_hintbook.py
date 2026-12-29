"""Optional comparison with an isolated CPU llama-server on loopback. Synthetic scenes only.
Run python -m tools.check_hintbook. Measures first attribution, not the later correction stages.
"""
import json
import re
import time
import sys
import urllib.request

from backend.speakers import attrib, cast as names, hintbook, prompts

stories=[
('美緒と蓮だけが残った。\n「美緒、待って！」\n美緒は足を止め、振り返った。\n「なに？」と美緒が聞いた。\n「傘を忘れたよ」\n「あ、それと鍵も」と蓮は続けた。\n「ありがとう」と美緒が答えた。', ['蓮','美緒','蓮','蓮','美緒']),
('高橋直人と妹の高橋琴が店に入った。\n「兄さん、先生は？」\n「まだだよ」と直人が言った。\nそこへ教師の蓮が入ってきた。\n「二人とも、遅くなったね」\n「先生、昨日の宿題です」と琴は紙を渡した。\n蓮は紙の題名「遠い海」を読み、頷いた。', ['高橋琴','高橋直人','蓮','高橋琴','NONE']),
('客のいない店で、美緒と蓮は二人きりだった。\n「私、美緒と申します」と彼女は電話に出た。\n「はい」\n「明日ですね」と彼女は復唱し、受話器を置いた。\n「誰から？」と蓮が尋ねた。\n「琴からよ」\n二人は声を合わせて「やった！」と叫んだ。',['美緒','美緒','美緒','蓮','美緒','MULTI'])]
stories += [
('蓮と美緒が芝居の稽古をしていた。\n「蓮、もっと声を張って」と美緒が言った。\n「わかった」蓮は台本を開いた。\n「では、始めよう」と蓮は続けた。\n二人は同時に「出発だ！」と叫んだ。',['美緒','蓮','蓮','MULTI']),
('琴が店の看板「赤い屋根」を指さした。\n「ここだね、兄さん」と彼女は言った。\n直人が荷物を下ろすと、店から美緒が走り出た。\n「二人とも、ようこそ」と美緒は言い、\n「ずっと待ってたの」と付け足した。',['NONE','高橋琴','美緒','美緒']),
('美緒が蓮に尋ねた。\n「本を返した？」\n「まだだよ」\n「どうして？」\n「休館日だったんだ」と蓮が答えた。\n翌朝、琴は直人を起こした。\n「朝だよ、兄さん」',['美緒','蓮','美緒','蓮','高橋琴'])]
cast=[dict(name=n,aliases=a,note='') for n,a in [('美緒',[]),('蓮',['先生']),('高橋直人',['直人','兄さん']),('高橋琴',['琴'])]]


def check(guided, scenes=stories, people=cast):
    predictions = []
    def call(stage, system, user, **kw):
        payload = dict(messages=[dict(role='system', content=system if guided else hintbook.original(system)),
                                 dict(role='user', content=user)], temperature=0, max_tokens=kw['max_tokens'],
                       seed=42, stream=False)
        req = urllib.request.Request('http://127.0.0.1:19283/v1/chat/completions', json.dumps(payload).encode(),
                                     {'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=180) as response:
            return json.load(response)['choices'][0]['message']['content']

    total = correct = raw = 0
    start = time.monotonic()
    for j, (story, gold) in enumerate(scenes):
        ids = [f'q{i+1:04}' for i in range(len(gold))]
        it = iter(ids)
        marked = re.sub('「', lambda m: '⟦'+next(it)+'⟧「', story)
        rows = attrib.ql2(call, [dict(n=1, ids=ids, ctx='', body=marked)], people, 1,
                          system=prompts.QL2_NEW, stage='C5_r0')
        for qid, expected in zip(ids, gold):
            predicted = rows[qid]['speaker']
            total += 1
            raw += predicted == expected
            predictions.append(names.resolve(people, predicted) or predicted)
            if predictions[-1] == expected:
                correct += 1
            else:
                print(j, qid, expected, predicted)
    print(dict(guide=hintbook.VERSION if guided else 'off', raw=raw, resolved=correct, total=total,
               seconds=round(time.monotonic()-start, 2)), flush=True)


    return predictions


def compare_aliases():
    """Same cast, seed and dialogue. Change alternate occurrences of names, keeping the gold fixed."""
    replacements = {"美緒": "ミオ", "蓮": "レン", "直人": "ナオト", "琴": "コト"}
    people = [{**p, "aliases": [*p["aliases"], replacements[p["name"].removeprefix("高橋")]]} for p in cast]
    scenes = []
    for story, expected in stories:
        seen = set()

        def alternate(match):
            name = match[0]
            if name in seen:
                seen.remove(name)
                return name
            seen.add(name)
            return replacements[name]

        scenes.append((re.sub(r"美緒|蓮|(?<!高橋)直人|(?<!高橋)琴", alternate, story), expected))
    original = check(True, stories, people)
    variant = check(True, scenes, people)
    gold = [label for _, labels in stories for label in labels]
    paired = list(zip(gold, original, variant, strict=True))
    print(dict(changed_scenes=sum(a != b for a, b in zip(stories, scenes)),
               changed=sum(a != b for _, a, b in paired),
               lost=sum(a == g != b for g, a, b in paired), gained=sum(a != g == b for g, a, b in paired)))
    for answers in (original, variant):
        print(dict(unknown=answers.count("UNKNOWN"), multi=sum(g == a == "MULTI" for g, a in zip(gold, answers)),
                   false_multi=sum(g != a == "MULTI" for g, a in zip(gold, answers)), total_multi=gold.count("MULTI")))


if __name__ == '__main__':
    if "--aliases" in sys.argv:
        compare_aliases()
    else:
        check(False)
        check(True)
