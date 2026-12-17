# 第一弾 小説 AudioBook / CV Studio（2026-12-18 改訂）

## 1. パイプライン
```mermaid
flowchart TD
 A[TXT / EPUB / scoped grant] --> B[権利確認・原本保存]
 B --> C[連続テキスト・ルビ・章の取り出し]
 C --> D[規則で発話に切る・ID付与]
 D --> E[M0: 全部ナレーター / M1: LLM Gatewayが ID→人物]
 E --> F[声: M0 既定の声 / M1 配役台帳 + voice.cast]
 F --> G[SonicForge generate.batch 束50・親Job→章→束]
 G --> H[章ごとAAC → M4B]
```
M0 は D の後、E を飛ばして全発話をナレーターで読む。

## 2. 取り込み（連続テキスト・ルビ・章）
- 本文は「連続した1本の文字列」＋「位置→章（M2以降はページ）の対応表」で持つ。ページ・章は根拠の表示用。ページ・章をまたぐ台詞や文を割らない。原文は変えない。
- **ルビ**: EPUB の `<ruby>`・`<rt>`、青空文庫形式の `《よみ》`・`｜` を（表記・読み・本文中の位置）に分けて取り出す。**本文には読みを残さない**（残すと「わがはい」を二度読む）。読みは作品の読み辞書として保存し、SonicForge `/addon/v1/readings` へ渡す形にする。辞書の正本は SonicForge。
- **章**: 青空文庫の `［＃…見出し］`、EPUB の spine/nav、「第◯章」等の見出し規則。見つからないときは N 字ごとの区切りを提案し、画面で直せる。章が「まず1章」と再開の単位を決める。
- 権利の確認は取り込みの1回だけ（チェック1つ）。DRM解除は対象外。
- M2: 埋込PDFは `pdftotext` の `-layout` 有無を自作PDFで比較して決める。M3: スキャンはHostの公開の読み取り口（PaddleOCR-VL等）で行い、TaleForgeはOCRエンジンを持たない。LLM/VLMへ全ページを任せない。ローカルTesseractは採らない（実測 語F1 0.47）。

## 3. 発話の分割と話者（M0 は分割だけ・M1 で話者）
- **発話は規則（「」『』・段落）で先に切り、ID を振る。** 位置は本文の文字位置。
- M1: LLM（Gateway、`local_only: true`・来歴つき）には **ID→人物（か unknown）だけ**を答えさせる。束は「前後の文脈つきの30〜60発話」。根拠の引用は `str.find` で原文と照合し、外れた1件だけ unknown に落とす（束ごと捨てない）。同名は候補にまとめるだけで自動統合しない。名寄せは可逆。1冊目の範囲は1冊内の別名だけ。統合/分離のたびに「作り直しになる行数と見込み時間」を出す。
- 話者が分からない行はナレーターが読み、「要対応」の印にする（止めない）。人手の修正は再解析で上書きしない。
- 守りは「Gatewayへ `local_only: true` を必ず付ける」「作品の持ち主をDBの層で確かめる」の2つ。チャンクごとのGrant（旧#5・#11）は作らない。
- 評価: 青空文庫2〜3作に人手の話者ラベル（数百発話）。NovelExpander/NovelConverter の部品の採否も同じセットで測る。

## 4. 声と配役（M1）
- 声の正本は SonicForge の voice（id・版）。候補づくり・採点・登録は `sonic.voice.cast` の `stage: cast` に任せ、採点・比較の画面を作り直さない。既存の声は `sonic.voice.list`。呼び出しは Host の委譲の口（01 を参照）。
- TaleForge が持つのは「人物→voice_id（と版）」の表と、作品の台詞での試聴だけ。ナレーターと登場人物は別枠。日本語はIrodoriのみ。無断の別TTS・別voiceへのすり替えなし。
- **配役の鍵は 作品（シリーズ）／人物**。`source_rev` を含めない（本文を1字直すと配役が全部外れるため。旧#7は直す）。音の鍵は 発話本文のdigest＋声の版＋辞書の版＋設定＋エンジンの版。版の競合の拒否と変更履歴は残す。
- **シリーズ共通の声（複数巻）は M1 以降**。基本CVは `owner/series_id/character_id` に紐づけ、追加巻では既存CVを維持して新規人物・衝突・不明だけ再確認する。巻の取り込みにCV変更の権限を持たせない。同名の別人は分離候補。
- 声が変わると紐づく発話だけ作り直し。作品全体の一括置換は確認。
- 演技（一行ごとの感情）・録音・マイク・吹き替えは後続の文書（M1では送らない）。`generate.batch` の `input.emotion` と `voice.list` の対応が合う声だけ後で扱う。

## 5. 生成・見積り・連結
- **既定は「まず1章だけ作る」**。その実測（秒/字）から残りの見込みを出す。実測の前は時間を出さず「見込みは作りながら出ます」。費用は電気だけ（クラウド 0 円）。
- 親Job（本）→ 章 → 束（`generate.batch` 最大50発話）。束の結果を受けるたびに保存。再開は「出来ている発話を飛ばす」だけ。受理済みの外部Job IDを永続化し、時間切れで安易に再送しない。待ちはHostの貸し出しの理由をそのまま出す。失敗のみ再試行（上限あり）。ASR照合（`speech_check`）は聴感の代替ではない。
- 連結: 章ごとにAACへ符号化し、連結は stream copy。全体を1本のWAVにしない。発話の間（句点・段落・場面転換の3種）、声ごとの音量差の均し（LUFS）、Irodoriの前後の無音の切り落とし。SonicForge に同じ部品があれば使う（先に `sonic.pipeline` を調べる）。
- 出力は章つきM4B（表紙・章タイトル・作者・時間）と章ごとの音。原文同期プレイヤー・しおりは後続（M4Bは手持ちのアプリで聴ける）。scope付きexport。
- 実装メモは本書に足さず、`implementation-status.md` の1表にまとめる（兄弟PRの衝突の元になるため）。

## 6. 受入（実物）
青空文庫の短編1作で、文字の欠落・重複0、ルビの読み落とし数、1章の実時間比、通しの所要時間。M1 はさらに話者の正解率と unknown率。閾値は1回目の実測の後に決める。fixture は自作の文章（青空文庫の書式だけ真似る）と、後に権利切れ作品。買った本・その解析結果は置かない。

## 7. 参照した上流
- [ControlDeck docextract.py](https://github.com/souten-yd/ControlDeck/blob/main/backend/app/knowledge/docextract.py) blob 989acc4e78ce1fe6a3763b5ee6f4ee39681d822d
- [ControlDeck pdf_ingest.py](https://github.com/souten-yd/ControlDeck/blob/main/backend/app/knowledge/pdf_ingest.py) blob 86c12ce8b1b206427297dbfbbf95890f47db548d
- [ControlDeck gateway.py](https://github.com/souten-yd/ControlDeck/blob/main/backend/app/addon_runtime/gateway.py) blob 49ff7d8a41f854e09a94f0c2d5ec2272f0ac0589
- [SonicForge voice-cast-request](https://github.com/souten-yd/ControlDeckSonicForge/blob/main/schemas/voice-cast-request.json) blob 412c8298f3e7dabd7f08dfff7a23b4ebe38aaf3d
- [SonicForge generate-batch-request](https://github.com/souten-yd/ControlDeckSonicForge/blob/main/schemas/generate-batch-request.json) blob 27df712ebc63ba959cf2a74e4cca39e76db33183
確認はソース/公開schemaの範囲。実機への適用、Add-on間の委譲、音質は未検証。
