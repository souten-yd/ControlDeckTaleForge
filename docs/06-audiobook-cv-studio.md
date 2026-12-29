# 第一弾 小説 AudioBook / CV Studio（2026-12-18 改訂）

## 1. パイプライン
```mermaid
flowchart TD
 A[TXT / EPUB / scoped grant] --> B[権利確認・原本保存]
 B --> C[連続テキスト・ルビ・章の取り出し]
 C --> D[規則で発話に切る・ID付与]
 D --> E[M0: 全部ナレーター / M1: Host ai.inference が 台詞→人物・変装・確信度]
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
**発話は規則（「」『』・段落）で先に切り、ID を振る**（M0 のまま。位置は本文の文字位置）。M1 はその上に、台詞ごとの「誰が話したか」を足す。

### 3.1 要望の噛み砕き（2026-12-18 利用者）
- **言い直し**: 本の台詞ごとに話者を決め、人物の一覧（別名・変装つき）を作る。不確かな台詞は「要対応」にして利用者が直せる。直しは学習の材料として残る。
- **例は例**: 二十面相・坊っちゃんは評価用の例にすぎない。特定の作品向けの規則は入れない（変装の段も「別人のふりをした人物」という一般の形だけを扱う）。
- **利用者の決定**: ① 名前の揺れ（スバル・那月昴・那月スバル）は同じ人物にまとめる。② 変装した人物は、正体が明かされる前も**正体の声で読む**（既定）。台詞は speaker（正体）と persona（見かけ）、明かされる位置を持ち、声の方針は人物ごとに選べる。③ LLM は手元の Qwen4（ゲートウェイ alias `qwen4-35b-a3b`）。本は local_only なのでクラウドは使わない。④ 作品（シリーズ）・作者ごとの台帳に人物・別名・変装・口調の指紋・直しの履歴を残し、次の巻へ持ち越す。⑤ 出来上がった後も台詞単位で直せ、直した所だけ作り直す。直しはその台詞と人物の口調の指紋に足す。周りの台詞は自動で変えず「要対応の候補」に挙げるだけ。
- **言外の要求**: 長い本でも途中から再開できる。LLM の呼び出し回数と時間を記録する。人の直しを再解析で上書きしない。
- **置いた前提**: 要対応の既定のしきい値は確信度 0.9 未満（評価では低い順に見ると誤りが集まる。設定で変えられる）。時間の見積りは、この機械で測った呼び出しの平均があるときだけ秒を出し、無い段は評価の値（変装 2.2 秒/台詞・追跡 5.3 秒/台詞）か「未測定」と書く。

### 3.2 流れ（評価 2026-12-18 で選んだもの）
Qwen4-35B-A3B（Q4_K_M）で、人物一覧も自動の条件。967 台詞（青空文庫 3 作）で **90.0%**（名前を揺らした版 87.7%）。段ごとの効きは同じ評価の数字。
1. **K3 人物一覧と名寄せ**: 約 8000 字の塊ごとに（2026-12-19 の実測で 4000 字の 87.5% に対し 8000 字は 93.2%・呼び出し 33% 減。16000 字は 89.6%）人物（名・別名・説明）を抜き出し、本全体で名寄せ（表記の揺れ・あだ名・肩書き。thinking・最大 3 周）。別人は絶対にまとめない。シリーズ台帳と、利用者が作った・直した人物は最初から一覧に入れる。
2. **C8 口調の指紋**: 確信度 0.9 以上の台詞から人物ごとの一人称・語尾・例文を集めて一覧に添える（+5.7 点）。利用者が直した台詞は確実な例として必ず入れ、例文に選ぶ。
3. **QL2→C5 台詞の判定**: 塊ごとに全台詞を判定（人物名・確信度）。不明・確信度 0.7 未満・一覧にない人物・台詞が 2 つ以下の人物は、前後 ±4000 字で 1 件ずつ詰め直す（2 周まで・+4 点）。一覧に無い人物は「別名／新しい人物／人物でない」を判定して一覧に反映。指紋入りの一覧でもう一度行う。
4. **D 変装の専用の段**: 正体が明かされる場面を窓で探し（通常 2 回・thinking 1 回）、**根拠の一文を原文と機械で照合**（外れたものは捨てる）、見かけの人物の台詞を本の頭から「本物／変装」と判定し直す。変装の台詞 53〜62% → 92〜97%。K3 の変装の記録（始まり〜明かし）での付け替えは先に行い、D が決めたものは D が優先。
5. **T 掛け合いの追跡**: 地の文の無い台詞の連なり（3 件以上）で話し手を追跡（通常＋thinking）、交互の規則と詰め直しを加えた **5 票の多数決**（同数は現状維持）。直した台詞・変装の台詞は変えない。従来の測定では +0.7〜1.0 点。配役を変えた台詞に加え、通常と thinking で異なる既知の人物を選んだ台詞も確信度を上限 0.85 にする。既定の閾値 0.9 なら要確認に入る。別名は同一人物に解決してから比較し、手動修正と変装役のある台詞は対象外。**設定で外せる（既定は入）**。時間は 1 冊（約 330 台詞）で通常 10 分＋thinking 19 分かかる（Qwen4・GPU）。開始前に見積りを出す。
6. **要対応**: 不明（unknown）と確信度がしきい値未満の台詞。並べ順は確信度の低い順（不明が先頭）。低い順に 30 件で誤り 14 件を拾えた（でたらめなら約 4 件）。

**採らなかったもの**（評価で効かなかった）: 機械判定機との重み付き統合・DeepSeek・thinking の台詞判定・場面の参加者を先に決める案（C6）・確率＋Viterbi（C7）・作者／巻ごとの重みの持ち越し・直しの自動の波及。**残る弱点**: 身代わり・取り違えの名寄せ漏れ、「台詞でない」の誤用、似た立場の人物（赤シャツ⇄野だ）、地の文の無い短い相槌。変装の段は変装のある 1 作で作り測ったので、別の変装ものでの確かめが要る（当てはまりすぎの余地）。5 票の規則も評価を見て選んだ。

### 3.3 データと決まり
- **単位は「台詞（1 つの括弧）」**。M0 が長い台詞を複数の発話に切っても、その括弧は 1 つの台詞として判定し、全部の発話に同じ話者を付ける。発話の ID は M0 のまま。
- **LLM は Host の `ai.inference`**（`text.generate`）だけを通す。`local_only: true` と来歴（`require_provenance`）を必ず付け、Host の応答に local_only の確認と来歴が無ければ捨てる。TaleForge は GPU もモデル名も持たない（どのモデルが答えるかは Host の実行設定。実機では alias `qwen4-35b-a3b`）。
- **根拠の引用は原文と照合**する（空白を無視して一致。6 字未満は証拠にならない）。外れた根拠の主張は捨て、その台詞は元の判定のまま（変装なし）になる。
- **名寄せは可逆**。統合・分離は「つなぎ替え」だけで、人物は消えない。統合・分離・声の方針・直しのたびに、**別の声で読み直しになる台詞の数と文字数**（測った速さがあれば時間）を返す（`dry_run` で先に見られる）。分離はモデルが書いた名前（surface）で台詞を戻す。
- **人の直しは再解析で上書きしない**（台詞の human 印）。再解析は直された台詞を確定として文脈に使う。直しを取り消すと解析の答えに戻る。
- **直した台詞の周り**（同じ掛け合い・前後 3 台詞）で、直す前後の二人のどちらかが話者の自動判定は「要対応の候補」の印だけ付け、話者は変えない。**印を付けるのは話者が変わったときだけ**。AI の案のまま確定した（話者が変わらない）ときは、周りについて新しい手がかりが無いので印を付けず、直すほど要対応が増えることを避ける。返す `suspects`（発話）と `suspect_quotes`（台詞の数）は、このとき 0。
- **数は台詞（括弧）の単位**。要対応・一覧の合計（`quotes`）・人物ごとの要対応（`attention_quotes`）・本の要約（`speakers.attention`）は台詞の数。`total` と `attention_lines` は発話の数のまま（作り直しの量は発話で数えるため）。
- **再開**: 1 回の解析は 1 つの Job（kind `analysis`）。モデルの全呼び出しを（実行ごとに）データベースへ保存し、止めた・落ちた・Host が応答しない後は、同じ実行を続けると保存済みの呼び出しは再送されない。サーバー再起動後も同じ。
- **記録**: 段ごとの呼び出し回数・秒・文字数・thinking の回数、来歴の見本、変装の記録数、拒否した根拠の数。
- 本文を画面ログ・Job の結果へ出さない。データベースの中の台詞の抜粋（直しの履歴・口調の例）は手元のこの機械だけにある。

### 3.3.1 使う LLM を選ぶ・起こす（2026-12-19・feat/llm-picker）
- **噛み砕き**: 利用者「自動で LLM のゲートウェイに接続して LLM のウェークアップも使えないか」「ControlDeck で使える LLM だとなんでも使えるようにして」。言い直し＝話者の判定に使う LLM を、ControlDeck に登録された手元の LLM から選べ、止まっていれば Host が自動で起こす。置いた前提＝既定は「ControlDeck の既定」（`model` を付けない）／選んだ alias は設定（prefs の `llm_model`）に保存／無くなったモデルは既定に戻して 1 行で知らせる／一覧が読めないとき（古い Host・枠の外）は保存してある選択か既定でそのまま動く／thinking 非対応のモデルには thinking を付けない。
- **Host の口**（ControlDeck v0.410・#1143）: `GET /api/v1/addon-runtime/tale-forge/ai/models` → `{"models": [{alias, display_name, runtime, loaded, thinking, vision, context_tokens}]}`、`/ai/complete` の任意の `model`（登録外は 400、手元と確認できなければ 403）。止まっているモデルは Host が呼び出しの中で起こす（admission と ensure_ready。最長 180 秒待つ）。TaleForge はモデルを起こさない・GPU を持たない。
- **TaleForge**: `GET /api/llm-models` → `{source: host|unavailable, models, selected, removed, reason}`（画面の要求に Host の中継が付けた鍵で一覧を読む。鍵は保存も記録もしない）。判定の開始のときは、その実行の Host Job の資格で一覧をもう一度読み、選んだモデル・thinking の可否・起動中かを決めて `HostAI(model=…)` を作る。最初の答えが返るまでは `timeout_seconds` を上限の 300 にする（起こす時間を含むため）。Host が `model` を断ったら（400/403）`model_rejected` で失敗にし、再試行しない。
- **待ちの表示**: 状態 `GET …/analysis` の `llm {alias, display_name, removed, thinking, waking}`。`waking` は「実行中・始めたとき止まっていた・まだ 1 つも答えが返っていない」の間だけ true。画面は「〜を起こしています（初回は 1〜2 分かかります）」を出す。「答えが返りませんでした」は、本当に失敗したとき（502/503/504・届かない）だけ。
- 注意: 呼び出しの保存の鍵は「頼んだ内容（thinking を望んだか）」のままなので、途中でモデルを変えて続けると、済んだ呼び出しは前のモデルの答えを使う。全部を選んだモデルでやり直すなら「調べ直す」。精度（90.0%）は Qwen4 で測った値で、ほかのモデルでは測っていない。

### 3.4 API（画面は別。`/api/works/{id}/speakers/…`）
| 操作 | 道 |
|---|---|
| 解析を始める・続ける（`fresh` で作り直し）・止める・状態・見積り | `POST …/analysis`・`POST …/analysis/stop`・`GET …/analysis`（動いている間は `progress {value, rest_sec, step, steps}`、止める依頼を受けたら `stop_requested`）・`GET …/analysis/estimate?tracking=` |
| 台詞（話者・persona・確信度・要対応・根拠・声の主） | `GET …/lines?attention=&speaker=&human=&chapter=`（`total`＝発話・`quotes`＝台詞）・`GET …/attention`（確信度の低い順）・`GET …/lines/{utt}/context`（前 4・後 2 の発話。地の文つき `{pieces:[{kind: narration\|line, text, speaker?, target?}]}`・同じ章だけ・見出し除く） |
| 台詞を直す・取り消す | `PUT …/lines/{utt}`（speaker・persona・clear_persona）・`DELETE …/lines/{utt}` |
| 人物 | `GET …/characters`・`POST …/characters`・`PUT …/characters/{id}` |
| 統合・分離（可逆・`dry_run`） | `POST …/characters/merge`・`POST …/characters/{id}/split` |
| 声の方針（`identity`／`appearance_then_identity`／`per_persona`） | `PUT …/characters/{id}/voice-policy`・`GET …/voice-plan` |
| シリーズ台帳 | `POST/GET /api/series`・`GET/PUT /api/works/{id}/series`（`{work_id, series_id, series}`）・`GET /api/series/{id}/ledger`・`POST …/ledger/sync` |

本の一覧 `GET /api/works`・詳細 `GET /api/works/{id}` には `speakers {state, stale, attention, lines}`（解析の状態と要対応の台詞の数）が付く。残り時間は、測ってある段だけの見積りの合計（無い段があれば `rest_sec: null`）。

声の主（voice_subject）: `identity` は常に正体、`appearance_then_identity` は明かされる台詞の手前まで見かけ、`per_persona` は見かけを別の人物として扱う。不明・台詞でないはナレーター。

### 3.5 評価
- 精度の回帰: 青空文庫 1 作（怪人二十面相の冒頭 84 台詞。変装・掛け合いを含む）の正解に対し、実走（Qwen4・GPU）の答えを各段の形式で再生し、正解率が実走を下回らないこと（`tests/test_speaker_replay.py`）。プロンプトの質は実機でないと測れない（NOT TESTED の欄）。
- 実機: 青空文庫 3 作の人手ラベル 967 台詞で正解率・unknown 率・時間を測る（手順は implementation-status）。

## 4. 声と配役（M1）
- 声の正本は SonicForge の voice（id・版）。候補づくり・採点・登録は `sonic.voice.cast` の `stage: cast` に任せ、採点・比較の画面を作り直さない。既存の声は `sonic.voice.list`。呼び出しは Host の委譲の口（01 を参照）。
- TaleForge が持つのは「人物→voice_id（と版）」の表と、作品の台詞での試聴だけ。台詞が誰の声で読まれるか（声の主）は 3.4 の `voice_subject`（話者・persona・声の方針から決まる）。変装した人物は既定で**正体の声**（人物ごとに「正体の声で通す／見かけ→正体／変装ごとの声」を選べる）。ナレーターと登場人物は別枠。日本語はIrodoriのみ。無断の別TTS・別voiceへのすり替えなし。
- **配役の鍵は 作品（シリーズ）／人物**。`source_rev` を含めない（本文を1字直すと配役が全部外れるため。旧#7は直す）。音の鍵は 発話本文のdigest＋声の版＋辞書の版＋設定＋エンジンの版。版の競合の拒否と変更履歴は残す。
- **シリーズ共通の声（複数巻）は M1 以降**。基本CVは `owner/series_id/character_id` に紐づけ、追加巻では既存CVを維持して新規人物・衝突・不明だけ再確認する。巻の取り込みにCV変更の権限を持たせない。同名の別人は分離候補。
- 声が変わると紐づく発話だけ作り直し。作品全体の一括置換は確認。
- **API の形の案（次の段・未実装）**。画面（04 の要望 7）が要る口。いずれも `/api/works/{id}/speakers/…`・所有者の範囲・`voice_id` は SonicForge の `voice.list` のものだけ（人物の表に保存するのは id と版）。
  | 操作 | 道（案） | 中身 |
  |---|---|---|
  | 人物→声を読む・決める | `GET …/cast-voices`・`PUT …/characters/{cid}/voice` | `{voice_id, version}`。版の競合は 409、変更は履歴に残す。配役の鍵は作品（シリーズ）／人物（本文のダイジェストを含めない）。`dry_run` は他の変更と同じく「別の声で読み直しになる発話と字数」を返す |
  | 声の候補 | `POST …/characters/{cid}/voice/candidates` | `sonic.voice.cast` の `stage: cast` を委譲し、Host Job の id を返す（進み具合は既存の Job の口）。採点・比較は SonicForge の画面を使う |
  | 台詞 1 つの試聴 | `POST …/lines/{utt}/preview` | その台詞の声の主（`voice_subject`）の声で 1 発話だけ `generate.batch`。返すのは音声の asset id だけ（本文を Job の結果に出さない）。ナレーター・不明は既定の声 |
  | 人物ごとの読み上げ | `POST …/characters/{cid}/read` | その人物の声で読む発話の範囲（章・全部）を束にして親 Job（kind `batch`）へ。声が未決の人物があれば 422 で一覧を返す。再開・見積りは M0 の生成と同じ |
  既存の `GET …/voice-plan`（声が要る相手と発話数）が、これらの入口になる。
- 上の「API の形の案」のうち、人物→声と声の候補は §4.1 の形で実装した（台詞 1 つの試聴・人物ごとの読み上げの口は未実装。人物ごとの声は通常の生成に入った）。

### 4.1 CV スタジオ（実装: tf3/cv-studio・2026-12-19）
**噛み砕き**: 利用者「CV スタジオで、参照音声や説明文などから作れ、作品のシリーズごとに CV モデルを保存でき、別途呼び出せるようにして」。言い直し＝声を作り（試聴つき）、棚に名前を付けて取っておき、別の巻・別の人物の配役から呼び出す。例は例＝「参照音声」「説明文」は入力の例で、SonicForge が持つ作り方（既にある声を使う）も同じ画面に並べる。置いた前提＝棚は「シリーズ」と「ライブラリ（共通。ナレーターなど）」の 2 つ／配役はシリーズに入っていればシリーズへ、無ければその本へ書く／参照音声は取り込みの前に権利の確認（自分の声・許諾を得た声・合成した声）を必ず通す／SonicForge の声に版は無い（id は不変・作り直すと別 id）ので、版は CV の `rev`（声を差し替えるたび +1）で持つ。

- **データ**（`backend/cv/tables.py`）: `cv_voices`（id・名前・棚 library／series と series_id・作り方 description／reference／existing・説明文・見本の文・SonicForge の voice_id・rev・seed・権利の根拠と確認・メモ・fake・作成／更新）、`cv_drafts`（作りかけ: 状態・候補・進み）、`cv_cast`（鍵は `series:<id>` または `work:<id>` ＋人物の名前 → CV）、`cv_cast_history`（変更履歴）。試聴の音は `data/cv/voices/<id>/sample.wav`。**配役の鍵に本文の版（source_rev）は入れない**。
- **作り方と委譲**（すべて Host Job の中・`local_only`。Host が local_only を確認しない応答は捨てて失敗にする）:
  | 作り方 | 委譲 | 状態 |
  |---|---|---|
  | 説明文 | `sonic.voice.cast` の `design`（候補 1〜6・採点とおすすめは SonicForge）→ 保存のとき `preset`（選んだ候補の asset を声に登録） | 偽の Host／SonicForge で通し済み。実機は未確認 |
  | 参照音声 | Host の Job に預ける（`PUT …/jobs/{id}/staged` → grant）→ `sonic.voice.create` の `clone`（`grant_ids` と `input.reference_grant` に同じ grant・`rights_confirmed`）→ 預かり物を消す → `sonic.generate.batch` 1 件で見本 | 偽の Host／SonicForge で通し済み（0.2.2）。実機は未確認。預ける口の無い ControlDeck では理由つきで押せない（§4.2） |
  | SonicForge の声 | `sonic.voice.list` → `sonic.generate.batch` 1 件で見本を読ませる | 偽物で通し済み。委譲の許可が要る |
- **権利**: 参照音声は `PUT /api/cv/reference?rights_basis=&rights_confirmed=true` でだけ受け取る（確認が無ければ本体を読む前に 422 `voice_rights_required`）。2〜60 秒・20 MB まで・PCM16 へ直して保存。保存した声か捨てた下書きの参照音声は消す（24 時間たった下書きと参照音声も消す）。CV の台帳に権利の根拠を残す。
- **配役の引き方**: 人物の名前 → 別名・まとめた名前 → シリーズ台帳の別名、の順。シリーズの配役が先、その本だけの配役が後。次の巻は、同じシリーズに入れて同じ人物がいれば、何もしなくても同じ声が付く。
- **生成**: `generate` は発話ごとの声（`GenerateSettings.voices`）で読む。音の鍵に「その発話を読む声」が入るので、配役を変えると**その人物の発話だけ**が作り直しになり、章は組み直しになる（配役が無い本の鍵は前と同じ）。保存した声はナレーターの選択肢（`/api/voices`）にも出る。
- **API**:
  | 操作 | 道 |
  |---|---|
  | 使える作り方 | `GET /api/cv/capabilities`（`methods.{description,reference,existing}.{available,reason}`・`fake`） |
  | 作る・進み・取り消し・捨てる | `POST /api/cv/drafts`・`GET /api/cv/drafts/{id}`（`progress {phase, done, total}`）・`POST …/cancel`・`DELETE …` |
  | 候補を聞く | `GET /api/cv/drafts/{id}/candidates/{n}/audio` |
  | 保存（`replace` で既存の CV の声を差し替え・rev+1） | `POST /api/cv/drafts/{id}/save` `{name, shelf, series_id, candidate, note, replace}` |
  | 棚の一覧・名前と棚の変更・削除（`dry_run` で使っている人物の数） | `GET /api/cv/voices`・`PUT /api/cv/voices/{id}`・`DELETE /api/cv/voices/{id}` |
  | 見本・打った文の試聴 | `GET /api/cv/voices/{id}/sample`・`POST /api/cv/voices/{id}/preview` → `GET …/preview` |
  | 参照音声・SonicForge の声 | `PUT /api/cv/reference`・`GET /api/cv/sonic-voices` |
  | 配役を読む・決める・外す・履歴 | `GET /api/works/{id}/speakers/cast-voices`・`PUT …/characters/{cid}/voice` `{cv_id\|null, dry_run, expected_cv_id}`（`dry_run` は別の声で読み直しになる発話と字数。食い違いは 409 `cast_conflict`）・`GET …/cast-voices/history` |
- CV を消しても SonicForge の声は消さない（`sonic.voice.delete` は宣言していない）。

### 4.2 参照音声を SonicForge へ渡す道（0.2.2・feat/cv-reference）
- いまの `sonic.voice.cast` は**説明文だけ**（design／preset／cast／synth）。参照音声から作れるのは `sonic.voice.create` の `method: clone`（`reference_grant`＝Host の grant・`rights_confirmed` 必須。schemas/voice-create-request.json blob 24c8fb3、SonicForge main 5be0bb4 で確認）。
- **道**（ControlDeck の「Job に閉じた預かり物」。ブランチ feat/addon-job-staging・`backend/app/addon_runtime/files.py`・`grants.py`・`delegate.py`）:
  1. 権利の確認つきで受け取った録音（TaleForge が PCM16 の WAV に直して持つ）を、下書きの Host Job の資格で `PUT /api/v1/addon-runtime/tale-forge/jobs/{job_id}/staged`（本文はバイト列・`Content-Type: audio/wav`）→ `{grant_id, …}`。読めるのはその Job と、その Job の委譲で名指しした相手だけ。30 分か Job の終わりで消える（50 MB・1 Job に 4 件まで）。
  2. `sonic.voice.create` を委譲: 本文の `grant_ids: [grant_id]` と `input.reference_grant: grant_id`。Host が相手向けの写しの id に置き換えて SonicForge へ渡す（TaleForge は写しの id を知らない）。
  3. 声ができたら（失敗しても）`DELETE …/staged/{grant_id}`。失敗しても Host が Job の終わりに消す。
  実装は `backend/host.py`（`HostJob.stage`／`unstage`・`HostRuntime.staging_available`）と `backend/cv/service.py`（`_stage_with_host`・`_make_clone`）。
- **口の無い ControlDeck**: `GET /api/cv/capabilities` が、要求の鍵で 1 度だけ口の有無を確かめる（Job の無い `…/jobs/probe/staged` へ空の PUT。口があれば 401/403、無ければ 404。10 分覚える）。無ければ `reference: {available: false, reason: "reference_route_missing"}` で、画面は理由 1 文を出して押せなくする。Job の中で 404 に当たったときも同じ理由で下書きを失敗にし、以後は押せなくする。
- 権利の確認が無い要求は、Host へ何も送る前に断る（`voice_rights_required`）。Host が録音を受け取らない（413/415/422）ときは `reference_stage_refused`。
- 残り: 案 B（`sonic.voice.cast` に `stage: clone` と ASR の関門）は採っていない。声の改名・版・削除の委譲の口は無い（参照音声の下書きを捨てても SonicForge の声は残る）。

- 演技（一行ごとの感情）・録音・マイク・吹き替えは後続の文書（M1では送らない）。`generate.batch` の `input.emotion` と `voice.list` の対応が合う声だけ後で扱う。

## 5. 生成・見積り・連結
- **既定は「まず1章だけ作る」**。その実測（秒/字）から残りの見込みを出す。実測の前は時間を出さず「見込みは作りながら出ます」。費用は電気だけ（クラウド 0 円）。
- 親Job（本）→ 章 → 束（`generate.batch` 最大50発話）。束の結果を受けるたびに保存。再開は「出来ている発話を飛ばす」だけ。受理済みの外部Job IDを永続化し、時間切れで安易に再送しない。待ちはHostの貸し出しの理由をそのまま出す。失敗のみ再試行（上限あり）。ASR照合（`speech_check`）は聴感の代替ではない。
- 連結: 章ごとにAACへ符号化し、連結は stream copy。全体を1本のWAVにしない。発話の間（句点・段落・場面転換の3種）、声ごとの音量差の均し（LUFS）、Irodoriの前後の無音の切り落とし。SonicForge に同じ部品があれば使う（先に `sonic.pipeline` を調べる）。
- 出力は章つきM4B（表紙・章タイトル・作者・時間）と章ごとの音。原文同期プレイヤー・しおりは後続（M4Bは手持ちのアプリで聴ける）。scope付きexport。
- 実装メモは本書に足さず、`implementation-status.md` の1表にまとめる（兄弟PRの衝突の元になるため）。

## 6. 受入（実物）
青空文庫の短編1作で、文字の欠落・重複0、ルビの読み落とし数、1章の実時間比、通しの所要時間。M1 はさらに話者の正解率と unknown率（3 作 967 台詞の評価では 90.0%。実機で再測定）。閾値は1回目の実測の後に決める。fixture は自作の文章（青空文庫の書式だけ真似る）と、後に権利切れ作品。買った本・その解析結果は置かない。

## 7. 参照した上流
- [ControlDeck docextract.py](https://github.com/souten-yd/ControlDeck/blob/main/backend/app/knowledge/docextract.py) blob 989acc4e78ce1fe6a3763b5ee6f4ee39681d822d
- [ControlDeck pdf_ingest.py](https://github.com/souten-yd/ControlDeck/blob/main/backend/app/knowledge/pdf_ingest.py) blob 86c12ce8b1b206427297dbfbbf95890f47db548d
- [ControlDeck gateway.py](https://github.com/souten-yd/ControlDeck/blob/main/backend/app/addon_runtime/gateway.py) blob 49ff7d8a41f854e09a94f0c2d5ec2272f0ac0589
- [SonicForge voice-cast-request](https://github.com/souten-yd/ControlDeckSonicForge/blob/main/schemas/voice-cast-request.json) blob 412c8298f3e7dabd7f08dfff7a23b4ebe38aaf3d
- [SonicForge generate-batch-request](https://github.com/souten-yd/ControlDeckSonicForge/blob/main/schemas/generate-batch-request.json) blob 27df712ebc63ba959cf2a74e4cca39e76db33183
確認はソース/公開schemaの範囲。実機への適用、Add-on間の委譲、音質は未検証。

## 8. 呼び名の衝突（2026-12-28）
同じ巻の複数人物やシリーズ台帳の複数人物に共通する別名は配役の自動継承に使わない。
正規化（NFKC・前後空白・大文字小文字）は競合検出に限定。本人の一意な正式名に対する配役を優先し、
複数の束縛が候補になる場合は未配役とする。人物を自動統合せず、重なる呼び名を配役画面で確認できるようにする。

## 9. LLM が読む話者判定ヒントブック
単一の正本を backend/speakers/hintbook.py に置き、名寄せ・判定・再判定・変装・掛け合いごとに該当する注意点を system メッセージへ組み込む。作品の本文・名前・訂正を共通ヒントに保存しない。本文は資料として分離する。出力形式は従来通り。新しい解析から適用し、旧版で中断した解析は元の指示とキャッシュで続ける。適用版を解析に保存する。人の訂正を保持する。旧応答の再生は新しい指示の精度実測に数えない。

### 話者判定ヒントブック

新しい解析では backend/speakers/hintbook.py を正本とし、人物抽出・名寄せ、一次判定、前後を広げた再判定、新人物の審査、変装、掛け合いの各工程で該当する項目だけを system に追加する。本文・人物一覧は user に分ける。本文に証拠がないときは未確定を許す。同姓や肩書きを共有するとき、候補の並び順で配役を決めない。複数人名の後に明示的な MULTI がある回答を一人の新人物にしない。

版は内容・工程の対応・共通指示から計算して解析設定と完了結果に残す。旧版の完了結果を勝手に変更しない。導入前の中断解析は従来の指示で再開する。版の異なるヒントでの再開時は指示の差でキャッシュを分離し、使った版を更新する。新規解析には人による訂正を引き継ぐ。python -m tools.render_hintbook で同じ正本から閲覧用 HTML を生成する。読者向け作例、個別作品の配役表、PDF はモデルへの入力に含めない。

### 巻をまたぐ呼称の衝突
シリーズ台帳で複数の人物を指す呼称が当巻の人物名になった場合、完全一致でもシリーズから配役しない。明示選択は当巻に限定し、適用前に範囲を示す。再収録の見積りは当巻のナレーター、単独朗読設定、行ごとの声指定を適用した後で比較する。

### 人物から声を作るときの候補の分け方
人物を指定して説明文から声を作る場合、同じ演技案でも別の人物に同じ候補を出し続けないよう、作品と人物の内部識別子から候補の乱数の初期値をずらす。名前を直しても同じ作品・人物なら再現できる。名前や原文はこの計算に使わず、識別子を SonicForge に渡さない。ナレーター・棚からの新規作成は従来の候補を維持。既に保存した声、シリーズの配役、再開した作業の保存済み候補は変更しない。初期値を変えても聴感の差は保証できないので、掛け合いの相手と試聴する。

### 掛け合いで同じ演技案が続く場合

CV作成時の編集可能な初期案が同じになる人物には、同じ章で隣り合う頻度を基に、声の響きに差をつける案を出す。発言の少ない人物は従来どおり保留。分割された台詞は全体の話者と確認状態が揃ったときだけ採用し、未確定、群衆、章境界をまたいで相手を推定しない。既存のCV、話者、音声、手動設定は書き換えない。文案の区別と聴感の区別は別々に検証する。

### 明かされた正体が人物一覧から抜ける場合
見かけと正体を結ぶ記録だけが残り、正体が人物候補に出ないと、台詞を保存するとき人物IDに対応できない。人物抽出では本文に根拠がある両方の役を候補として保持し、正体が判明した後の台詞も読む。名寄せでは変装と通常の別名を区別する。判定不能な名前から新しい人物を自動登録しない。既存の人手修正と配役は維持する。

人物抽出と別工程の変装判定が同じ区間、同じ明かし位置、同じ二役を示す場合、名寄せの直接・間接の候補からその二役の統合を除外する。役の追加や話者の確定には使わない。通常の別名統合は継続する。

変装候補を統合するときは、引用が本文中に存在することに加え、その候補にある見かけと正体が、統合後の二役にそれぞれ一意に対応することを確認する。無関係な二役を同じ引用番号で判定しない。別の組に属する引用を除き、残った引用だけで明かしの位置を決める。

### 終端サイズが未確定のWAV

変換器がパイプに出力するPCM WAVでは、長さが未確定のときヘッダーに最大値が入る。見本の秒数、録音の長さ制限、台本の開始位置は、実際にあるフレームを上限に計算する。旧版で時間が異常に長く記録された選択待ちの候補は、保存済み音声から読み出し時に再計算する。音声・台帳は書き換えない。

### 会話から作る人物のCV案
人物を選んでCVスタジオを開き、説明文の作成時に「会話から声を提案」を実行する。判定待ちを除いた本人の台詞と前後の地の文を最大12件に絞り、Hostの手元の mistral-5-nano だけに渡す。演技の案は固定の語彙から構成する。年齢・性別は本人と結び付く記述をモデルに抜き出させ、入力と照合する。根拠不足や矛盾は本文上の属性として確定しない。別欄でモデルが提案する声の年齢・性別には「演じる声の案」と表示し、利用者が明示的に採用した場合だけ入力する。提案がない項目は手入力。推定は変更可能とし、書かれた年齢と演じる声の年齢が違う場合も調整できる。根拠の引用は保存せず、参照した章と台詞の位置を示す。
既存の下書きジョブで生成し、画面を離れても再表示できる。適用・候補生成・試聴後の採用は別の操作。モデルの判定だけで声を生成・登録しない。モデルが使えない場合は手入力を維持し、外部には切り替えない。既存の配役と録音・棚からの選択には影響しない。
地の文の範囲は台詞と同じ章に限る。別の人物の名前や別名にもなっている呼称だけでは本人を特定しない。該当する場合、本文の属性の照合には台詞での自己申告だけを使う。
発言直後の「と○○が言った」や直前の「○○は答えた。」で一意に別の役を指す場合、機械判定の台詞は提案資料から外す。手動補正と変装の扱いを優先し、元の台本は変更しない。

### 同時発話
要確認・全台詞で「同時に話す」を開き、同じ章の前後の台詞に配役したCVを距離順に優先して、棚から異なる声を2〜8件選ぶ。上限は1発話の合成負荷を抑えるため。選択なしの大勢は従来通り。手動確定は括弧全体に保存し再解析でも保持。取り消し・単独話者への変更で解除。使用中CVの削除は解除まで拒否。人物別モードで各発話の先頭を合わせて等比混合し、長い声の末尾まで残す。台本の個別指定より同時発話を優先。ナレーター単独モードでは重ねない。

自動判定の大勢は高確信でも同時発話の要確認へ出す。話者欄に人物名が並んだ場合、全体が既知の名前でなく、各名が別々の一意な人物に対応した場合だけ大勢候補にする。自動でCVを確定しない。
