"""Run with python -m tools.render_hintbook > guide.html. Print locally on A4."""
from html import escape

from backend.speakers.hintbook import SECTIONS, VERSION

EXAMPLES = {
    "speaker": "「先生！」と生徒が叫んだ。振り返った先生は聞き手。生徒に割り当てる。",
    "kind": "「北口」の札を見た → NONE。同じ文字でも「北口」と読み上げたなら、読んだ人の声。",
    "exchange": "「待って」「もう一つ」と彼は続けた。二行を同じ人に戻し、次の応答まで確認する。",
    "review": "無記名の「はい」に候補が二人。直前の問いの宛先も不明なら、未確定のまま残す。",
    "identity": "姉と弟がともに「森さん」と呼ばれる。姓の一致だけで片方の声をもう片方へ移さない。",
    "new": "「店長を呼んで」は店長の発言ではない。店長自身の返事が出てから人物一覧を照合する。",
    "roles": "旅人が「私が隊長だ」と名乗る。変装の記録（D 行）に加え、名乗った隊長自身の人物記録（P 行）も確認する。",
    "mask": "「昨日の駅員は私だ」と告白。昨日の行動を確認し、今日の本物の駅員は元の配役を保つ。",
}


def render():
    assert EXAMPLES.keys() == SECTIONS.keys()
    print("""<!doctype html><html lang="ja"><meta charset="utf-8"><title>話者判定ヒントブック</title>
<style>
@page{size:A4;margin:0}*{box-sizing:border-box}body{margin:0;background:#dce1e5;color:#172b40;font:14px/1.75 'Noto Sans CJK JP',sans-serif}
main{margin:auto;width:210mm;min-height:297mm;position:relative;background:#fffdf8;padding:16mm 18mm;break-after:page}
main:last-child{break-after:auto;font-size:13px}main:last-child article{margin-top:10px;padding-top:9px}main:last-child section{margin-top:14px;padding:12px 18px}header,footer{display:flex;justify-content:space-between;color:#886631;font: bold 12px/1.8 sans-serif;letter-spacing:2px}
h1,h2{font-family:'Noto Serif CJK JP',serif}h1{font-size:32px;margin:16px 0 0}h2{margin:0;font-size:19px}b{color:#936d34;margin-right:16px}
p{margin:7px 0 10px}article{border-top:1px solid #d4c7ad;margin-top:17px;padding-top:13px}aside{background:#f3eee4;padding:8px 12px;font-size:13px;border-left:3px solid #b69455}
footer{position:absolute;bottom:13mm;left:18mm;right:18mm}section{background:#172b40;color:white;margin-top:24px;padding:18px 22px}
@media screen and (max-width:795px){main{width:100%;padding:6vw;min-height:auto}footer{position:static;margin-top:30px}}
</style>""")
    for page, (title, lead, keys) in enumerate([
        ("誰が話したのか", "かぎ括弧を見つけたら、声に出したか、誰に向けたか、直後に何が起きたかを読む。",
         ("kind", "speaker", "exchange", "review")),
        ("誰の声を引き継ぐか", "人物の呼び名が変わったら、同じ人と考える根拠と、別人だとわかる反証を一つずつ探す。",
         ("identity", "new", "roles", "mask")),
    ], 1):
        print(f'<main><header>TALEFORGE <span>話者判定ヒントブック</span></header><h1>{title}</h1><p>{lead}</p>')
        for key in keys:
            title, body = SECTIONS[key]
            print(f'<article><h2><b>{list(("kind","speaker","exchange","review","identity","new","roles","mask")).index(key)+1:02}</b>{title}</h2>'
                  f'<p>{escape(body)}</p><aside>{escape(EXAMPLES[key])}</aside></article>')
        if page == 2:
            print("""<section><h2>台本から直すとき</h2>話者名が違うなら人物の割り当てを確認。名前が正しく一行だけ声が違うなら、その行のCVを選び直して再生成する。全編で違うなら人物の配役を見直す。修正後は前後一行も続けて聴く。</section>
<p>各項目の本文を判定工程ごとに選んでLLMに渡します。色付きの作例と試聴の手順は読者向けです。</p>""")
        print(f'<footer>GUIDE  {VERSION}<span>0{page} / 02</span></footer></main>')
    print("</html>")


if __name__ == "__main__":
    render()
