"""Local-only casting review book. Read TaleForge's published API, never modify a work or send it outside."""
import collections
import html
import json
import os
from pathlib import Path
import sys
import unicodedata
from urllib.parse import quote
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.cv.direction import directions


def read(path):
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with client.open("http://127.0.0.1:9150/api/" + path, timeout=60) as r:
        return json.load(r)


def shared_names(people):
    owners = collections.defaultdict(set)
    for p in people:
        for name in [p["name"], *p["aliases"], *(m["name"] for m in p["merged"])]:
            key = unicodedata.normalize("NFKC", name).strip().casefold()
            if key:
                owners[key].add(p["id"])
    return {k: v for k, v in owners.items() if len(v) > 1}


def work_section(work, number):
    base = "works/" + quote(work["id"], safe="") + "/speakers/"
    people = read(base + "characters")["characters"]
    roles = read(base + "cast-voices")["characters"]
    shared = shared_names(people)
    by_id = {p["id"]: html.escape(p["name"]) for p in people}
    voices = {r["id"]: html.escape(r["cv"]["name"]) for r in roles if r["cv"]}
    by_quote = {}
    examples = []
    role_quotes = collections.defaultdict(set)
    offset = 0
    while True:
        page = read(base + f"lines?offset={offset}&limit=1000")
        for row in page["lines"]:
            key = row["qid"]
            item = by_quote.setdefault(key, [row["chapter"] + 1, (row["speaker"] or {}).get("id"), False])
            item[2] |= bool(row["needs_attention"])
            subject = row["voice_subject"]
            if subject in by_id:
                role_quotes[subject].add(key)
            examples.append((subject if subject in by_id else None, key, row["text"],
                             row["human"] or not row["needs_attention"], row["chapter"]))
        offset += len(page["lines"])
        if offset >= page["total"]:
            break
        if not page["lines"]:
            raise RuntimeError("incomplete speaker page")
    advice, pairs = directions(examples)
    count = collections.Counter({s: len(qids) for s, qids in role_quotes.items()})
    anchors = {s: f"role-{number}-{i}" for i, s in enumerate(count)}
    pending = collections.Counter(ch for ch, _, flag in by_quote.values() if flag)
    unknown = sum(s == "_unknown" for _, s, _ in by_quote.values())
    where = collections.defaultdict(list)
    for i, (ch, s, flag) in enumerate(by_quote.values(), 1):
        if flag:
            where[ch].append(f"通番 {i:,}　" + by_id.get(s, {"_multi": "大勢", "_none": "台詞以外"}.get(s, "話者未確定")))
    total = len(by_quote)
    top = sum(n for _, n in count.most_common(5))
    def names(ids):
        return " ／ ".join(sorted(by_id[i] for i in ids))
    def links(pair):
        return " ／ ".join(f'<a href="#{anchors[s]}">{by_id[s]}</a>' for s in pair)
    def role(s, n):
        conflicts = [html.escape(k) for k, v in shared.items() if s in v]
        tip = advice.get(s)
        hint = f'<details><summary>演技案 · {tip["quotes"]} 件</summary>{tip["caption"]}</details>' if tip else ""
        return (f'<tr id="{anchors[s]}"><td>{by_id[s]}</td><td>{n:,}</td><td>{voices.get(s,"未配役")}{hint}</td>'
                f'<td>{"、".join(conflicts) or "―"}</td></tr>')
    return f"""
<section><small>BOOK {number:02d}　/　{work['chapters_total']} 区分</small>
<h2>{html.escape(work['title'])}</h2>
<p class="stat">台詞 {total:,}　·　要確認 {sum(pending.values()):,}　·　話者不明 {unknown:,}</p>
<p>配役対象の台詞は延べ {sum(count.values()):,} 件、声を割り当てる人物は {len(count)} 人。上位 5 人で {top:,} 件を占めます。
まずナレーターと上位の人物を聞き比べ、次に掛け合いの相手を追加します。1 件だけの人物は {sum(n == 1 for n in count.values())} 人です。</p>
<h3>ナレーターと人物の声</h3>
<p>ナレーター案は、声量を一定に保ち、語尾を落ち着かせた明瞭な語り。台詞に入る前に短く間を取ります。
配役表の演技案は要確認を除いた台詞または手直し済みの台詞が 4 件以上ある場合に、その長さ・句読点・語尾から作りました。
声質・年齢・性別を推定したものではありません。掛け合う二人が似ていれば、片方の話速や響きを変えて聴き比べます。</p>
<h3>先に聴き比べる組み合わせ</h3>
<p>同じ章で別の人物の台詞が続いた回数です。要確認の発言を挟む場合は除きます。直接の会話とは限りません。演技案が重なる場合は響きの違いを提案しています。声を採用する前に実際の音で確認してください。</p>
<ol>{''.join(f'<li>{links(pair)}　·　{n:,} 回</li>' for pair,n in pairs.most_common(10))}</ol>
<h3>確認する順番</h3>
<p>要確認が多い章から並べました。章番号は冒頭を含む章一覧の位置、通番は本全体の台詞の順番です。分割された長台詞は 1 件として数えます。</p>
{''.join(f'<details><summary>章一覧の {ch} 番目　·　{n} 件</summary><p>' + '<br>'.join(where[ch]) + '</p></details>' for ch,n in pending.most_common()) or '<p>要確認なし。高確信の行も抽出して聴きます。</p>'}
<details><summary>重なる呼び名　{len(shared)} 種類</summary>
{''.join(f'<p><b>{html.escape(k)}</b>　{names(v)}</p>' for k,v in sorted(shared.items()))}</details>
<details open><summary>配役の確認表　台詞の多い順</summary>
<table><thead><tr><th>人物</th><th>台詞</th><th>CV</th><th>重複する呼び名</th></tr></thead>
<tbody>{''.join(role(s,n) for s,n in count.most_common())}</tbody></table></details></section>"""


GUIDE = """<!doctype html><html lang="ja"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline'">
<title>TaleForge　配役と再収録のヒントブック</title>
<style>
*{box-sizing:border-box}body{margin:auto;background:#f5f2ec;color:#242933;font:16px/1.85 system-ui,sans-serif;max-width:860px;padding:clamp(10px,3vw,36px)}
header,section{padding:clamp(16px,4vw,44px);border:1px solid #dcd6ca;border-radius:14px;margin-bottom:20px;background:#fffefa;overflow-wrap:anywhere}
a{color:#785221}tr:target{background:#faebcb;scroll-margin-top:25vh}header{background:#151f30;color:#f4eee3}h1,h2,h3{font-family:"Noto Serif CJK JP",serif;font-weight:500;line-height:1.5}
h1{font-size:clamp(23px,5vw,40px)}h2{margin-top:6px}h3{border-left:3px solid #ae8750;padding-left:12px;margin-top:1.6em}
small,.stat,b{color:#795624}small{letter-spacing:.14em}header small{color:#ebcd96}
details{padding:10px 0;border-top:1px solid #ded8ca}summary{cursor:pointer;font-weight:600}
table{width:100%;border-collapse:collapse;table-layout:fixed;font-size:14px}td,th{padding:8px 4px;border-bottom:1px solid #e0d7c9;text-align:left;vertical-align:top}
th:nth-child(2){width:17%}tr:nth-child(even){background:#f8f5ed}a{color:#f2d9a7}
@media print{header,section{background:white;color:black;border:0;padding:0}section{break-before:page}tr,h3{break-inside:avoid}h3{break-after:avoid}}
</style>
<header><small>TALEFORGE　/　DIRECTOR’S NOTES</small><h1>配役と再収録のヒントブック</h1>
<p>誰の台詞か。どの声で読むか。どう聞こえたか。違和感をこの順で切り分けると、直す範囲を小さくできます。</p>
<p>手元専用　·　作成時点の記録です。人物名を含むため共有に注意してください。</p></header>
<section><small>01　/　LISTEN</small><h2>直す前に、前後の二往復を聴く</h2>
<h3>話者が違う</h3><p>「美緒、待って」と言ったのは、多くの場合、美緒を呼び止めた人です。直後に「美緒は振り返った」とあっても同じです。呼びかけと発言者を分け、直前の行動や返事を確認します。人物と声の台詞一覧で話者を直します。</p>
<h3>話者は合っていて、声だけが違う</h3><p>一行だけなら台本でその行を押し「この行の声を直す」。CV を選んで試聴し、再収録します。何度も違うなら人物の配役を直します。シリーズ共通の配役は他の巻にも効くため、変更前に適用先と作り直す量を確認します。</p>
<h3>読む声は合っていて、発音や間がおかしい</h3><p>アクセントや息継ぎの崩れは同じ声で再収録。固有名詞の読みが繰り返し違うならルビと読み辞書を確認します。「生」のような多義語を本全体で一律に置き換えないでください。聞き比べは同じ音量で、直前の行から始めます。</p>
<h3>一人が二役に聞こえる</h3><p>本名、名字、愛称、役職を並べ、同じ場面に別人として出てこないか確認します。「先生」「兄さん」は複数人を指します。重複表は調査の入口です。呼び名だけで統合しません。変装は正体の声、見かけ別、正体判明後に切り替える方法から選び、判明の前後を聴きます。</p>
<h3>短い応酬と地の文</h3><p>「うん」「えっ」の往復で、途中の独白、第三者の割り込み、同じ人の連続発言を探します。会話の始まりと終わり、章境界、長い台詞を分けた継ぎ目も確認します。看板や手紙の引用には無理に個人を割り当てません。</p>
<h3>確信度の落とし穴</h3><p>青空文庫 3 作の旧モデルの保存結果では、名前の表記を変えると 967 件のうち正解から誤りに変わったものが 83 件、逆に正解になったものが 25 件ありました。83 件のうち 59 件は話者が明示されない台詞です。表記変更後は確信度 0.9 以上でも話者を判定した 885 件中 91 件が誤りでした。呼び名が切り替わった直後は、前後の発言に戻って、誰が何に答えたかを確認します。各主要人物について、最初の発言・短い返事・長台詞・終盤の発言を一つずつ聴きます。この評価を手元の作品の正解率には使えません。</p>
<h3>書き出し前の最終確認</h3><p>冒頭で声と間を確認し、残りの章を作ります。全章がそろってから M4B を作成。再収録後は改めて書き出し、章数、頭切れ、末尾の欠け、声量の差、章送り、修正行を再生して確認します。</p></section>"""


if __name__ == "__main__":
    books = sorted(read("works"), key=lambda w: -w["chars"])
    body = GUIDE + "".join(work_section(w, i) for i, w in enumerate(books, 1)) + "</html>"
    os.umask(0o077)
    with Path(sys.argv[1]).open("x", encoding="utf-8") as f:
        f.write(body)
