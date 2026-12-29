# 実装状況・証拠台帳

TF0-0 初期設計PR。第一弾（M0）を文字の小説（TXT・EPUB・ルビ）→ ナレーター1声 → M4B に改訂（2026-12-18）。PDF・人物ごとの声は M1 以降。

| 項目 | 状態 | 証拠/制約 |
|---|---|---|
| 空repo初期化 | 実施 | READMEのみ 1fd9849b11be4b61e29992ea73455c03b4674ad3 |
| 開発規約・設計・PR計画 | 文書化 | 本PR |
| 上流AGENTS/SDK/公開schema/抽出コード | 確認 | docs/05,06の参照先とblob SHA |
| 公開PDF抽出経路・Add-on間認可/asset | NOT TESTED | 実機/API調査が必要 |
| アプリ、CV Studio、TTS、PDF抽出 | 未実装 | TF0-1以降 |
| テスト/build/CI/実機/独立Opusレビュー | NOT TESTED | 文書のみ、CI原則不要 |
| 署名Release/マージ | 未実施 | マイルストーン未達 |

次: 骨組み（TF0-2）→ 取り込み（TF1-1）。Host委譲の口は別チームのControlDeck PR待ち（01参照）。

実装メモは各PRでこの表に1行ずつ足す（06 には書かない）。

### TF0-2 骨組み（ブランチ tf0/skeleton）
- PASS: `sh tf.sh tests` 14件（manifest の形・委譲先がSonicForgeの実在contribution・GPUリースなし、health、権利確認、所有者スコープ、Jobの木・冪等・状態遷移・外部Job IDは1回だけ・再起動で interrupted、委譲口の拒否と偽SonicForge、audio_package）。
- 構成: `addon.json`（`delegations` は Host委譲PRの形に合わせる暫定。Hostの schema が確定するまで登録しない）・`backend/`（`backend.xxx` パッケージに統一）・`tf.sh`（bootstrap/serve/doctor/tests/package-audio）。ポート 9150 は暫定（Host側の予約を確認してから確定）。
- NOT TESTED: 実Host登録、委譲の実機、画面（空のページのみ）、testharness統合。`audio_package` は試作のまま（TF1-6 で作り直し）。

### TF1-1 取り込み（ブランチ tf1/text-import）
- PASS: `sh tf.sh tests` 40件（うち取り込み 26件）。自作の青空文庫形式の文章と合成EPUBで、ルビの分離（本文に読みが残らない・位置が本文に一致）、暗黙/｜つきの親文字、見出し注記→章（部つき）、章の規則・固定長への後退、UTF-8/BOM/UTF-16/cp932、EPUB の `<ruby>`・`<rb>`対・nav/NCX・DOCTYPE・日本語の改行、ENTITY・暗号化・パス逸脱・symlink の拒否。
- 保存の形: `text`（読みなしの連続本文）・`ruby`（surface/reading/start/end）・`reading_entries`（作品の読み辞書。同じ表記で読みが割れたら conflict を立てて人が決める）・`chapters`（本文を隙間なく覆う。method と part）・`annotations`/`colophon`（本文から外したが捨てない）。
- NOT TESTED: 実在の青空文庫作品・実EPUB（本文を fixture に置かない決まりのため、手元実物の評価は別途）、SonicForge `/addon/v1/readings` への実送信、画面。外字（※［＃…］）は未解決のまま警告に残す。画像アーカイブ・RAR・DOCX は取り込まない（TF2）。

## TF1-3 発話の分割と生成の Job（tf1/utterances-and-jobs）
- `backend/utterances.py`: 規則で段落・「」『』・地の文に分け、長い発話は文→読点→強制で分ける（既定 120 字）。ID は章・連番・本文位置。ルビは `speak` に読みで入る。本の読みの辞書 `reading_dict`（表記・読み・出典・決めた人。TF-I08 (c)）は、ルビの無い同じ表記にも本全体で効く（ルビが優先・同じ文字種に挟まれた表記は対象外＝「台風」の中の「風」は読み替えない）。SonicForge の読み辞書の口（`/addon/v1/readings`）は委譲できる contribution ではないため**未接続**（`readings_for` で発話ごとに引けるだけ）。
- `backend/generate.py`: book → chapter → batch の Job。`sonic-forge` / `agent_tools` / `sonic.generate.batch` を束ごとに委譲（常に local_only）。既定は第 1 章だけ。済んだ束は飛ばし、失敗した束は欠けた発話だけ再送。章ごとに WAV 保存 → `export_m4b` で章つき M4B。
- 未実測・未接続: 音声の受け取り（`fetch_audio` は偽物のみ。実機で asset→grant の道を結ぶ）・Host Job の作成（`host_job_id` は呼び出し側から）・束の大きさと所要時間・`audio_package` の合計 128 MiB 上限（長編は TF1-6 で章ごと AAC へ）。

## TF1-7 画面 A（作る）・本棚（tf2/workspace-ui）
- PASS: `sh tf.sh tests` 73 件（うち画面の API 14 件: 1 枚の HTML・権利の確認・取り込みの結果と印が関門にならないこと・まず 1 章 → 続き → M4B・止めて続きから・失敗した所だけ再送・委譲の口が無いときの名前つきの失敗・声が未設定・印を 1 件ずつ・章の名前とつなぎ・本棚と所有者・好みの保存・再起動後の状態）。`sh tf.sh ui-build --check`（型・日英の辞書・キットの sha256・成果物の一致）。
- 実ブラウザ（Playwright・既存の chromium 1228・隔離データ・別ポート 19150・偽の SonicForge）: 320px と 1280px で、取り込み → 要対応を 2 件直す → まず 1 章 → 進み具合 → 聞く（`<audio>` が音声を読める）→ 続き → 止める → 続きから → 全部 → M4B のダウンロード → 本棚 → 再読み込み → 暗い色。横のはみ出し 0・console エラー 0。
- 足した API（`backend/app.py`・`backend/workspace.py`）: `/api/works/import`（本体をそのまま PUT）・`/api/works/{id}`・`…/attention`・`…/chapters/{i}`（名前）・`…/chapters/{i}/merge`・`…/generate`・`…/stop`・`…/chapters/{i}/audio`・`…/m4b`・`…/title`・DELETE・`/api/voices`・`/api/ui/preferences`。`generate.run` に `should_stop`（束の境目で止まり、同じ指定で呼ぶと続きから）。
- 取り込みの規則の写し: `frontend/src/core`（試し版用）。自作の 2 つの文章（見本 864 字・合成 3,504 発話）で、Python と本文・ルビ・章・発話の ID と読み・要対応が一致することを確かめた。規則を変えるときは両方を変える。自動の突き合わせ試験は `tests/test_parity.py`（TF-I08 d。TXT 9 件＋EPUB 3 件の fixture を Python と TypeScript に通して一致を確認。位置の単位だけは UTF-16 とコードポイントで違い、試験が換算して比べる）。
- NOT TESTED / 未接続: 実 Host の iframe の中（橋・nonce・theme の受け取りは SonicForge と同じキットの経路だが、TaleForge を Host に登録しての確認はまだ）・iPhone 実機・英語表示の実画面・実 SonicForge（音声の受け取りと Host Job が未接続のため、本番では「口が結ばれていません」の 1 文で止まる）・`host.file.pick` / `host.file.export`（いまはブラウザのファイル選択とダウンロード）・読みの選択の実音声での確認（`reading_dict` は `speak` に効くが、実 SonicForge での聞き比べは未実施）・長編の M4B（`audio_package` の 128 MiB 上限のまま）。
- 読みの辞書（TF-I08 c）: 読みが割れた表記で選んだ読みは `reading_dict`（表記・読み・出典・決めた人）に入り、ルビの無い同じ表記にも本全体で効く（ルビが優先）。選び直すと上書きし、`speak` が変わるので生成済みの音声の再利用の鍵も変わる。

## TF3 話者判定の裏側（tf3/speaker-analysis）
- 設計: 06 §3。評価（~/ControlDeck-評価/2026-12-18-小説の話者判定の手法比較.md）で選んだ流れを `backend/speakers/` へ移した。段ごとのファイル: `doc.py`（台詞＝括弧の単位・印つき本文・塊・連なり・根拠の照合）・`cast.py`（K1/K3 名寄せ・口調の指紋）・`attrib.py`（QL2/C5）・`disguise.py`（K3 の記録・D）・`tracking.py`（T と 5 票）・`pipeline.py`（全体）・`service.py`（API の中身）・`ai.py`（Host `ai.inference`）・`llm.py`（呼び出しの保存・再開）・`voice.py`（声の主）・`repo.py`/`tables.py`（保存）・`routes.py`。プロンプトは評価のものそのまま（`prompts.py`）。変えると精度が変わるので、実機で測り直してから。
- 移すとき変えたもの: 作品名・例（「怪盗」）を除いた／台詞の単位を M0 の発話 ID の上の「括弧」にした／D の入力を K3 の記録の前の答えにして D が K3 を覆せるようにし、「本物として大勢の場面に出る人物」の判定に D が変装と判定した件数を足した（変装だけの人物が誤判定されるため）／根拠の引用は原文に無ければ捨てる（評価では位置が取れないだけだった）／T の多数決は 5 票（V4）だけ・直した台詞と変装の台詞は変えない。K1 の D 行（K3 の変装の別の段が答えるため使わない）は出力させたままにしてある（評価と同じ。実機で省いて測る余地）。
- 呼び出し数の目安（1 冊 約 330 台詞・約 16 塊）: 人物 16＋変装の目 16（thinking）＋名寄せ最大 3＋整理 1、判定 2 パス×（塊＋詰め直し約 12%）×最大 2 周、D は窓の 3 周＋判定、T は連なり×2（片方 thinking）＋再判定。上限であり、秒は実機で測ってから `estimate` に出る（それまでは評価の変装 2.2 秒/台詞・追跡 5.3 秒/台詞だけ）。
- PASS（`TF_PYTHON=… ./tf.sh tests`）: 試験の目的・根拠は各ファイルの先頭。`test_speaker_doc`（単位・印・位置・根拠の照合・解析）、`test_speaker_pipeline`（自作の短い話で: 名前の揺れ・変装・根拠外れ・K3 の記録・要対応の順・追跡の切替・見積り・停止と再開で呼び出しの重複なし・直しが再解析で消えない・周りは候補だけ・指紋・統合/分離の可逆と作り直し数・声の方針・手で足した人物・シリーズ台帳・Host 窓口は local_only と来歴を必ず付け無ければ拒否）、`test_speaker_replay`（精度の回帰: 怪人二十面相 冒頭 84 台詞。再生した答えで実走の正解率を下回らない）。
- NOT TESTED: 実 Host の `ai.inference`・実 Qwen4（プロンプトの質・時間・来歴の中身）・3 作 967 台詞での再測定・別の変装ものでの変装の段・並列数（Host の受け入れ待ち）・長編（10 万字超）の呼び出し数と時間・画面。
- 実機の手順: (1) ControlDeck で Add-on の `ai.inference` を許可し、実行設定の text.generate が alias `qwen4-35b-a3b`（llama.cpp 等の手元ランタイム。来歴に対応するもの）を指すようにする。(2) TaleForge に Host の URL と Job の資格を結ぶ（`create_app(..., ai=HostAI(base_url, credentials))`。委譲と同じく未結線だと「口が結ばれていません」で止まる）。(3) 青空文庫の作品を取り込み、`GET …/analysis/estimate` で見積り→`POST …/analysis`。(4) 評価の正解（~/ControlDeck-評価/話者判定/gold）と `…/lines` を突き合わせ、正解率・unknown 率・呼び出し回数と秒（`GET …/analysis` の per_stage）を記録。(5) 止めて再開して呼び出しが重複しないこと。

## TF3 画面「人物と声」（tf3/speaker-ui）
- 設計: 04「画面 B」。実装: `frontend/src/cast/`（`api.ts` 口・`state.ts` 状態・`analysis.tsx` 解析の 1 枚と入口・`people.tsx` 人物・`lines.tsx` 台詞と 1 件ずつ直す・`page.tsx` 画面とシリーズ・`messages.ts` 日英）。試し版の役は `frontend/src/demo/cast.ts`（見本の文章に台本・ほかの本は簡単な規則。偽の解析と画面に明記）。見本の文章（自作）に第四〜六章を足した（名前の揺れ・変装・掛け合い・大勢）。
- 裏側（backend）は変えていない。本番の口は `/api/works/{id}/speakers/…` をそのまま呼ぶ。
- PASS: `./tf.sh ui-build --check`（型・日英の辞書・成果物の一致）、`./tf.sh tests` 113 件。
- 実ブラウザ（playwright-core・/usr/bin/google-chrome・試し版の 1 枚）: 1280px と 320px（明・暗）で、入口 → 見積り → 調べる → 止める → 続きから → 済み → まとめる（量の確認）→ 元に戻すの表示 → 分ける → 声の方針 → 1 件ずつ直す（決める・ほかの人・取り消す）→ 台詞の絞り込み → シリーズの台帳 → 本の見出しの印。横のはみ出し 0・console エラー 0。
- NOT TESTED: 本番の REST（実サーバー＋偽の AI での画面の通し）・実 Host の iframe・iPhone 実機・英語表示の実画面・数千台詞の本での一覧の速さ・解析の失敗の表示（試し版に失敗を起こす道が無い）。
- API への要望は 04「API に無く、画面が代わりにしていること」の 7 点。

## TF3 話者の口の追加（tf3/speaker-api）
- 画面（tf3/speaker-ui）の要望 6 点を埋めた。設計は 06 §3.3・§3.4、結果は 04「裏側への要望の結果」。足した口: `GET …/lines/{utt}/context`（地の文つき）・`GET /api/works/{id}/series`・本の一覧／詳細の `speakers`・`quotes`／`attention_quotes`／`suspect_quotes`（台詞の単位）・状態の `progress`（`backend/speakers/progress.py`）と `stop_requested`。
- 不具合: 話者が変わらない直し（AI の案のまま確定）でも周りに「候補」の印が付き、直すほど要対応が増えた。話者が変わったときだけ印を付ける。
- 画面側: `cast/api.ts`（口の写し。context・seriesOf は必須に）・`cast/progress.ts`（進み具合の計算。本番はサーバーの答えを使い、試し版だけがこれで同じ形を作る）・`demo/cast.ts`。画面の自前の件数の集計・進み具合の計算・地の文なしの前後の代用は外した（台詞の本文を発話から 1 つにまとめる表示用の処理は残る）。本棚に「話者の要対応 n 件」の印。
- 試し版と本番のずれの検出: `tests/test_cast_parity.py`（前後の文・進み具合の規則を完全一致、答えのキーの一致、直しの振る舞い）。試し版の「誰が話したか」の解析は偽物なので比べない。
- NOT TESTED: 実ブラウザでの本棚の印・止める依頼の表示（試し版の画面は未確認）、実 Host での通し、数千台詞の本での context／overview の速さ（本棚は本ごとに台詞を読むので、冊数が増えたら要測定）。
- 次の段（未実装）: 人物→voice_id・台詞 1 つの試聴・人物ごとの読み上げ。口の案は 06 §4。

## TF1 Host 結線（ブランチ tf1/host-wiring）
- 結線（`backend/host.py`・`workspace.py`・`generate.py`）: Host が画面の要求に付ける短命なトークンで **Host Job を 1 本**（`local_only: true`）開き、その Job 用の資格（メモリだけ・残り 5 分で正式な refresh）で `sonic.generate.batch` を委譲する。進捗は束ごとに Job へ（2Hz 以内）、Host 側の取り消しは 5 秒ごとに見て束の境目で止まる（終わりは succeeded / failed / canceled）。音声の受け取り `fetch_audio` は Host の委譲の成果物の口（ControlDeck の別 PR）を使う。PCM16 以外の WAV は ffmpeg で 1 度だけ PCM16 mono へ直す。M1 の HostAI と同じく `(base_url, credentials)` の渡し方。
- 長い本: `audio_package` の M4B は章ごとに AAC → ストリームコピーで結合（128 MiB・64 章の上限を外した。章 999・元音声 24 GiB・1 章 2 GiB）。単一 WAV の出力だけ 128 MiB のまま。
- 配布: `scripts/build_release_bundle.py`・`sign_release.py`・`verify_release.py`・`bundle_entrypoint.py`（SonicForge と同じ流儀）、`addon.json` 0.1.0、`doctor`/`provision`。手順は docs/07-release-and-install.md。
- PASS: `sh tf.sh tests`（M1 の分を含め 126 件。うち Host 結線 13 件: Job の local_only・資格の更新と fail closed・受け取りの経路・取り消し・Host 拒否・長編）。実ビルド（PyInstaller・smoke の起動）・署名・署名検証・Host の `_verify_downloaded_artifact`/`_safe_extract`/`_load_package` を通した。
- NOT TESTED: 実 Host への導入・実 SonicForge の音・Host の `/addon-runtime/.../delegate/.../assets` の実機（ControlDeck 側は偽の相手で試験済み）。

## TF3-3 CV スタジオ・声の棚・配役（ブランチ feat/cv-studio・2026-12-19）
- 設計: 06 §4.1・§4.2、04「画面 D」。実装: `backend/cv/`（`tables.py`・`service.py`・`routes.py`）、`backend/generate.py`（発話ごとの声）、`backend/workspace.py`（配役を生成の設定へ・保存した声をナレーターの選択肢へ）、`backend/delegation.py`（偽の SonicForge に voice.cast／voice.create／voice.list）、`frontend/src/cv/`（`api.ts`・`state.ts`・`studio.tsx`・`shelf.tsx`・`record.ts`・`messages.ts`）、`frontend/src/demo/cv.ts`（試し版の役）。`addon.json`: 委譲に `sonic.voice.list`・`sonic.voice.create`、Host の機能に `audio.capture` を足した。
- PASS: `tests/test_cv_studio.py` 23 件（説明文 → 候補 → 保存 → 棚／ほかの候補は別の seed／失敗に名前／改名・棚の移動・削除／打った文の試聴／SonicForge の声／作り直しで rev+1／捨てると残らない／再起動で running が failed に／**権利の確認無しは断る**・短い・長い・読めない録音／参照音声 → 声・録音を残さない／実 Host の道（MockTransport）: Job と委譲が local_only・**local_only を確認しない Host は失敗**・参照音声は名前つきで使えない・Host の鍵が無いと始まらない／配役: dry_run の数・**その人物の台詞だけその声で作られ、変えるとその台詞だけ作り直し**・**次の巻で自動で付く**（名前・台帳の別名）・シリーズ外の本には付かない・本を直しても外れない・外す・CV の削除・履歴・シリーズに無い本）。全体 `tf.sh tests` 161 件。`tf.sh ui-build --check`。
- 実ブラウザ（playwright-core・/usr/bin/google-chrome・1280px と 320px）: 実サーバー（隔離データ・別ポート 19151・偽の SonicForge）で 棚 → 説明文から作る → 進み → 候補を聞く（`<audio>` が読める）→ 保存 → 参照音声（確認の前は選べない → 確認 → ファイル → 声）→ SonicForge の声 → 詳細（打った文を読ませる）→ 暗い色。試し版で 話者を調べる → シリーズ → 人物の声を選ぶ → 新しく作る → 保存して割り当て（読み直しの量の確認）→ 棚から選ぶ → 「作る」の声の欄 → 棚。横のはみ出し 0・console エラーは favicon の 404 だけ。
- NOT TESTED: 実 Host・実 SonicForge（`voice.cast` design の所要が Host の 600 秒に収まるか・候補の asset の受け取り・`preset` の登録・`voice.list`／`voice.create` の許可）・**参照音声の実 Host の道（口が無い。06 §4.2）**・Host の橋での録音（`host.audio.record.*`）と iPhone 実機の録音・英語表示の実画面・実 Host の iframe・試し版と本番の CV の答えの突き合わせ試験（`test_cast_parity` に CV は未追加）・声の数が多いときの棚の速さ。
- 既知の制限: CV を消しても／参照音声の下書きを捨てても SonicForge の声は残る（`sonic.voice.delete` を宣言していない）。作り直し（`replace`）は古い声を SonicForge に残す。試聴の音は受け取った WAV のまま（小さく符号化していない。4〜10 秒で数百 KB）。台詞 1 つの試聴（本の台詞で）と人物ごとの読み上げの口は未実装。

## 話者の判定に使う LLM を選ぶ・起こす（ブランチ feat/llm-picker・2026-12-19）
- 設計: 06 §3.3.1、04「使う LLM」。実装: `backend/speakers/ai.py`（`HostAI` の `model`・`thinking_supported`・最初の呼び出しの時間・`host_models`）、`backend/workspace.py`（`llm_choice`・prefs の `llm_model`）、`backend/app.py`（`GET /api/llm-models`・`host_ai` の factory）、`backend/speakers/service.py`（状態の `llm`）、`frontend/src/library.tsx`（設定の欄）・`cast/analysis.tsx`（使う LLM の 1 行・起こしている表示）・`state.ts`・日英の辞書。
- PASS: `tests/test_llm_choice.py` 10 件（一覧は要求の鍵で読む・枠の外では unavailable／alias の形だけ保存／既定は model を送らない／**選んだ model が complete に渡る**・thinking 非対応には付けない・実行は Job の資格で一覧を読む／**一覧が取れないときは既定（保存済みの選択）で動く**／**消えた model は既定に戻り 1 回知らせる**（設定と開始の両方）／Host が断った model は `model_rejected`・再試行しない／**起こしている間は waking・起動中のモデルは waking にならない**・最初の呼び出しは 300 秒／504 は失敗の文言の側）。全体 171 件。`ui-build --check`。
- 実ブラウザ（playwright-core・Chrome・1280px と 320px）: 実サーバー（隔離データ・ポート 19152）＋偽の Host（19160・一覧と 8 秒かかる最初の complete）で、設定の欄（既定 → 選ぶ）→「人物と声」の「使う LLM」→ 調べる →「起こしています」→ 消える。横のはみ出し 0・console エラー 0。写しは /data1tb/ControlDeck/output/taleforge-llm-picker/。
- NOT TESTED: 実 Host（v0.410 の `/ai/models`・`model`・実際の起床の時間。中継の鍵で `/ai/models` が読めるか）・Qwen4 以外のモデルでの判定の精度・起床が 180 秒を超えたときの Host の答え（502/503 なら 2 回まで自動で再試行し、その後は失敗の文言）・英語表示の実画面・ほかの画面にいるときの下の帯（起こしている表示は「人物と声」の中だけ）。

## CV スタジオ: 参照音声を実 Host で通す（ブランチ feat/cv-reference・0.2.2・2026-12-19）
- 設計: 06 §4.2。実装: `backend/host.py`（`HostJob.stage`・`unstage`・`HostRuntime.staging_available`）、`backend/cv/service.py`（`_stage_with_host`・`_has_staging`・`_make_clone` で預ける → 委譲 → 消す・権利と入力の確認を Host へ聞く前に）、`backend/cv/routes.py`（capabilities が要求の鍵で口の有無を確かめる）、辞書（古い ControlDeck の文言・`reference_stage_refused`）。版 0.2.2。
- PASS: `tests/test_cv_studio.py` 27 件（足した 5 件: **預ける（Job の資格・audio/wav）→ 委譲の本文に grant_ids と reference_grant（同じ id）→ SonicForge には Host の写しの id が届く → 声 → 預かり物を消す → 保存**／**権利の確認が無ければ Host へ何も送らない**／**口の無い Host は capabilities で理由つき・Job を開かない**・答えを覚える／Job の中の 404 は下書きを `reference_route_missing` で失敗にして覚える／Host が録音を断ると `reference_stage_refused`）。全体 175 件。`ui-build --check`。
- NOT TESTED: 実 Host（feat/addon-job-staging はマージ前）・実 SonicForge の clone（参照音声の質・所要）・Host の橋での録音・画面の実ブラウザ（今回の画面の変更は文言だけ）。Host の口の形は wt-stage の `files.py`・`delegate.py` を読んで合わせた（`jobs.write` が要る・写しの id への置き換えは Host 側）。

## 作業はサーバー側・画面は操作の IF（ブランチ fix/server-side-jobs・0.2.3・2026-12-19）
- 決まり: AGENTS「作業はサーバー側・画面は操作の IF」。洗い出しの表と直しは 04「作業はサーバー側」。
- 実装: `backend/workspace.py`（取り込みのジョブ・M4B のジョブ・`activity_items`・再起動後の取り込みの読み直し）、`backend/store.py`（`imports` の表）、`backend/jobs.py`（kind `export`）、`backend/cv/service.py`（保存を下書きの続きの段に・`assign_to`・`drafts`・`context`・`discard`・試聴のジョブ・再起動で saving → 選択待ち）、`backend/app.py`（`/api/imports`・`/api/activity`・`POST …/m4b`・開始の口の猶予 0.8 秒）、`backend/speakers`（`brief`・`POST /api/series` の `work_id`）、画面（`state.ts`・`cv/state.ts`・`cv/studio.tsx`・`library.tsx` の状況・`create.tsx` の M4B）。データの移行は不要（新しい表 1 つ・既存の表は変えていない。下書きの追加の項目は `input` の JSON の中）。
- PASS: `tests/test_server_side_jobs.py` 12 件（取り込み: 長い読み取りは 202 ですぐ返り誰も見ていなくても終わる・**要求が切れても取り込まれる**・**再起動後にサーバーが読み直す**・失敗は消すまで見える／読み上げと M4B: 切れた要求で始まり続く・**再起動で中断 → 1 回で続きから**・M4B の中断と作り直し／話者の判定: 切れた要求で終わる・再起動で再開できる／声: **選択待ちで止まり、開き直した画面が見つける**・**選ぶ要求 1 つ（切れても）で登録・台帳・配役までサーバーが進める**・遅い保存は 202・登録の失敗と再起動は選択待ちへ戻る・試聴もジョブ／開始の口は作業が止まっていてもすぐ返る）。全体 187 件。`ui-build --check`。切断は ASGI を直に呼び、本文の後に http.disconnect・send が失敗する相手で模擬した。
- 実ブラウザ（playwright-core・Chrome・1280px と 320px・実サーバー 19153・偽の SonicForge・隔離データ）: 声づくり中にスタジオを離れる →「状況」に実行中 → 再読み込み →「選ぶのを待っています」→ 開くと候補と説明文が戻る → 保存 → 棚。読み上げ中に「状況」→ ページを閉じて 5 秒 → 開き直すと進んでいて終わりまで追う → M4B を作る → 受け取れる。横のはみ出し 0・console エラー 0。写しは /data1tb/ControlDeck/output/taleforge-server-side/。
- NOT TESTED: 実 Host（Host Job の鍵の寿命と長い待ち・iframe の作り直し）・iPhone 実機のスリープ・話者の判定の実ブラウザ（偽の SonicForge のサーバーには LLM が無い。サーバーの試験だけ）・長い EPUB の実測（どれだけで 202 になるか）・`/api/activity` の重さ（本ごとに状態を組み立てる。冊数が増えたら要測定）・英語表示。
- 既知の制限: 試聴の状態はメモリだけ（再起動で「無し」に戻る。音のファイルは残る）。登録の途中で再起動すると SonicForge に声だけ残ることがある（削除の委譲が無い）。Host が要る作業の再開は利用者の 1 回の操作が要る（Host の鍵の制約）。

## 別の機械が使えない間は待って続ける（ブランチ fix/wait-for-remote-node・0.2.6・2026-12-20）
- 背景: ControlDeck v0.425 の「この PC では動かさない」で、話者の判定はゲーム PC（Strata・並列 1・文脈 32K）へ回る。ゲーム中・応答なし・枠が 120 秒以上埋まっているときは Host が 503 + Retry-After を返す（推論 PC へは落とさない）。ゲームの間は何十分も続く。以前は 502/503/504 を 2 回（合計約 9 秒）だけ再試行して run を失敗にしていた。
- 実装: `backend/speakers/ai.py`（`retry_after_seconds`・`AIUnavailable.retry_after` / `transient`・502/503/504 の Retry-After を読む。接続切れ・応答の途中の切断は `host_unreachable`）、`backend/speakers/llm.py`（`Caller` が待って同じ塊をやり直す: Retry-After を尊重・1 回の待ちは 1〜300 秒・助言が無いときは 3 秒から倍々で最長 60 秒・1 つの呼び出しにつき合計 6 時間まで・止めたらすぐ `Stopped`＝中断・`waiting()`）、`backend/speakers/service.py`（状態の `waiting`、「状況」の phase `waiting_node`）、`pipeline.py`（`parallel` の既定を 2 → 1）、画面（`cast/analysis.tsx` の「別の機械が使えないため待っています（あと N 秒で再試行）」・状況の phase・並列の既定表示）。画面は状態を読むだけで、待ちも再試行もサーバーのスレッドが持つ（ページを移っても続く）。
- 待たないもの: 4xx（400・401・403・422）と `model_rejected`・`local_only_not_confirmed`・`not_configured`（待っても直らない）は今までどおり即失敗。6 時間を超えたら run は `failed`（進捗は保持・1 回の操作で続きから）。
- 途中で切れた塊（ゲームの開始で中断）: 切れた 1 塊の要求だけを最初から送り直す。済んだ塊は run のキャッシュから返り、Host へ送らない（`tests/test_node_wait.py`）。
- 並列: Host の `GET …/ai/models` には枠（slots）も「別の機械だけ」の印も無い（v0.425 の `addon_selectable_models` の項目は alias・display_name・runtime・loaded・thinking・vision・context_tokens だけ）。よって利用者が変えない限り `parallel` = 1。根拠: ControlDeck の実測（各ランタイムの同時実行数）で Strata は同時に呼んでも合計が伸びず、ゲーム PC の Strata は並列 1 で登録されている。2 以上は設定の「同時に呼ぶ数」で選べる。Host が枠を返すようになったら、それに合わせる（未対応）。
- PASS: `tests/test_node_wait.py` 15 件（Retry-After の 502/503/504 と日付形式・接続切れ・待って同じ塊をやり直す・助言の秒数を守る・待ちの表示・上限で元のエラー・止めたらすぐ止まる・4xx は待たない・設定なしは即失敗・切れた塊だけやり直す・run が待ちを越えて自動で終わる／止めると中断で再開可／上限超えは failed で再開可・並列の既定 1）。
- NOT TESTED: 実 ControlDeck とゲーム PC（実際の 503・node_aborted の形は推測。どの状態コードでも接続切れでも同じ扱い）・数十分〜6 時間の実待ち・実ブラウザの待ち表示（文言と状態の読みだけ。`ui-build --check` は通した）・Host の枠の情報（未提供）。

## 答えの受け取りを頑健に（ブランチ fix/speaker-robust-answers・0.2.7・2026-12-20）
- 背景: ゲーム PC の Radiance 版（qwen4-radiance-iq6r）の実測（~/ControlDeck-評価/2026-12-19-TaleForge製品版の話者判定の実測.md 節 E・F）で、受け取りの弱さが 3 つ見えた。(a) 広い判定が人物一覧の行をそのまま写した答え（「壮一君（別名: …）\t0.98」）を 35 件返し、一覧に引けず UNKNOWN になった（Strata も同じ入力で同じ形を返しうる）。(b) 思考ありの段で上限まで考えて本文が空の呼び出しが 7 件。(c) 区切りが空白（「NEW:橋のほとりの人 0.75」）で名前と確信度が読めなかった。例は見えた症状で、直しは受け取りの一般の形。
- 実装: `speakers/cast.py` に `clean_name`（箇条書きの印と「（別名: …）」以降を落とす）・`split_name_conf`（タブ・`|`・`,`・空白のどれでも名前と確信度に分ける）を置き、`resolve`・`resolve_loose` が使う。受け取りは全部これを通る: `attrib.parse_lines`・`_wide_judge`・新人物の判定（C5_new）・`tracking._parse`・T_rejudge・K3 の名寄せの代表名・変装の記録（K3_disguise・その整理）。`speakers/llm.py`: 思考ありで本文が空なら、Host の上限（8192）まで max_tokens を上げて 1 回だけ再送（`EMPTY_THINK_RETRIES`・`EMPTY_THINK_MAX_TOKENS`）。それでも空ならそのまま。すでに 8192 の呼び出し（K3_merge は 12000 を求めるが Host の上限で 8192）は上げる余地が無いので再送しない。再送の答えは元の鍵で保存する（再開で再送しない）。古い run が残した「思考ありで空」の保存は引き直す。思考ありの 3 段（K3_disguise・K3_merge・T_track_think）は、どれも「なし」などの空でない出力を求めるので、空＝上限切れと読める。
- 再開: `service.start` が、再開のときだけ `parallel` を受け取った値に変える（速さの調整で、答えには関わらない。それ以外の config は変えない）。モデルや機械を替えたあとの再開で並列を替えられる。
- PASS: `tests/test_speaker_robust_answers.py`（3 つの症状の実例の形・再送の回数と条件・保存・古い空の引き直し）・`tests/test_speaker_pipeline.py`（再開の parallel）。効果の測定は PR 本文。
- NOT TESTED: 実 Host での思考の再送（8192 に上げて本文が出るか）。

## 長さ超過・混雑・Host の再起動で止まらない（ブランチ fix/context-length-and-restart・0.2.8・2026-12-20）
- 背景: 本番（2026-12-20 20:20〜20:51）で、話者判定の 1 つの要求がゲーム PC の Radiance に 400 で毎分断られ（32 回）、ControlDeck が 502 にまとめたため理由が見えず、同じ要求を再送し続けた。20:46 の Host の再起動では Job の資格の更新が `DelegationUnavailable` で例外になり、run が `internal_error` で失敗した。思考ありの塊は、上限を 8192 に上げても全部思考で空だった（実測）。
- 実装: `speakers/ai.py`: 400 `context_length_exceeded`（ControlDeck v0.4xx 以降は `detail.code`・`n_prompt_tokens`・`n_ctx` つき）は `AIContextExceeded`（待たない・再送しない）。送る前に、入力の推定（1 字 = 1 トークン＋余裕）＋ max_tokens がモデルの文脈（Host の ai/models の `context_tokens`）を超えるなら送らない。429 は Retry-After（無ければ 5 秒）で待つ `AIUnavailable`。Job の資格を更新できない（Host の再起動）は待って再送（Host が拒否した 4xx だけ即失敗）。`speakers/llm.py`: 思考ありで空なら、上限を上げず `thinking=false` で 1 回だけ再送（空で返った塊だけ）。それでも空・長さ超過は `NeedsSplit`。`speakers/doc.py` の `with_halving`: 塊を半分に分けて（最大 3 段）再試行 → 切れない所は読むだけの文脈を外して 1 回 → それでも駄目なら「判定できなかった」（台詞は UNKNOWN のまま・run は続く）。塊の段（K1・K3 の変装・QL2/C5）で使う。ほかの呼び出しは、長さ超過・空なら即「判定できなかった」。件数（`no_think_resends`・`split`・`too_long`・`unjudged` と段の名前）を状態の `degraded` と run の summary に残し、画面の解析カードに出す（本文は出さない）。
- 注意: 思考を切ることの精度への影響は測っていない。空で返った塊にだけ使い、件数を出す。
- PASS: `tests/test_context_and_restart.py`（400 の code・429・資格・送る前の推定・半分に分ける・分けきれない・思考を切って再送）・`tests/test_speaker_robust_answers.py`（更新）。
- NOT TESTED: 実 Host・実モデル（本番の要求は本の中身なので再現していない）。実ブラウザの表示（`ui-build` は通した）。
- 追記（入力が膨らむ原因・2026-12-20・本番の保存の読み取り）: 入力が 7,641 → 19,726 → 43,037 トークンへ増えたのは、再送が前の思考・失敗した出力を付け足したからではない（`Caller` の再送は同じ `messages` を送る。試験で確認）。別々の要求だった。(1) 名寄せ K3_merge（本全体の人物一覧 26,319 字を 1 回・思考ありの上限 8192 を思考で使い切って空）が空のまま保存され、人物が統合されなかった。(2) そのため C5 の各要求に付く人物一覧が約 2 万字になり、C5_r0 の入力は 29,000〜31,700 字・C5_wide0 は約 28,500 字（1 字あたり 1 トークン前後）まで膨らんだ。(3) 失敗した要求は保存されないので特定できないが、新人物の判定（C5_new）は候補を全部 1 回の要求に入れていた（候補数に比例して増える）。これが最有力。0.2.8 は C5_new を 20 件ずつに分け、収まらなければ半分にする。人物一覧が大きいこと自体（K3_merge が空のまま）は未解決: 0.2.8 は空なら思考を切って 1 回再送するが、それでも空なら名寄せをしないまま進む（人物が多いほど後の段が重い）。

## 2026-12-28 tf3/book-casting 開発版
- 基準 TaleForge dbe2a36aac8cce0ef32776dd12930739999cee8e。参照 main は Host 0161bcea6ff960c25612534aafd520c13f668e71、SonicForge 5be0bb4fa18afe3293213036090a0cf01d76afaa、MediaForge 7a596aec9f51a8597d0b58231191c476ddcdc304。SonicForge batch の入力ごとの voice_id を使用。
- 名前でナレーターを試聴・作成・設定。人物別配役、冒頭試作から全編へ、章 WAV に同期した台本、一行の再収録と復元。再収録後は M4B を書き出し直す。解析には判定工程別ヒントを追加（docs/06）。自作例の HTML は python -m tools.render_hintbook、作品別の手元用確認表は tools/casting_guide.py で別途生成。出力はリポジトリに置かない。
- PASS ./tf.sh doctor、ui-build と ui-build --check。隔離 Chrome + fake worker、自作例、日本語 1280/390/320 px で配役・台本・一行変更を確認。設定で保存した声、単独/人物別の往復、変更後の人物名・CV 名も確認。
- 旧評価の保存回答で青空文庫 3 作 901/967、表記を揺らした条件で 843/967。ヒント追加前の変更途中で原文の保存応答を再生して 900/967、確信度 0.9 以上にも誤り 53/921。新しい指示での精度には流用しない。
- NOT TESTED 実 Host 認証後の CV 登録、実機 TTS・通し試聴、Qwen 新規推論の 967 件、Claude 画面確認・Opus 最終評価、実機導入。接続ブラウザなし、未認証 Host 401。既存の完了済み解析は自動更新されない。実機の版は変更せず。
- python -m tools.check_hintbook。ローカル llama-server の Gemma 4 E2B it Q4_0、CPU 6 スレッド、思考なし、seed 42、温度 0、自作 6 場面 29 件の一次判定（各条件 6 呼出）。共通の最終パーサでヒントなし 22 件→あり 24 件、別名解決込み 24 件（18.34 秒）→26 件（17.87 秒）。初期は両条件とも区切りの問題で 16 件全滅。修正後のヒント初版は改善なし。作例を見て指示と解析を調整した開発試験であり、独立評価や速度の優位性を示すものではない。
- PASS ./tf.sh tests 基準 229 件（56.001 秒）、最終 240 件（70.288 秒）。git diff --check 成功。

### 2026-12-28 台本での話者訂正と連続再生
- 0bd8f4a からの追加。上流 TaleForge main dbe2a36aac8cce0ef32776dd12930739999cee8e。Host、SonicForge、MediaForge の契約変更なし。既存の訂正シートを再利用し、個別収録と人物変更を区別。訂正後は同じ発話に戻る。変更で音声が古くなった場合は該当章を再構成する。取得時に渡された音声の版が一致しない場合は 409。未完成の章は飛ばさない。
- PASS ./tf.sh tests 241 件 60.585 秒、./tf.sh ui-build と ./tf.sh ui-build --check、git diff --check。長台詞末尾の発話から全体を選択して訂正し、対象発話だけが新しい声で委譲されることを確認。
- PASS ./tf.sh script-test（既存の Node Playwright と Chrome、テスト専用一時ディレクトリと自動割当の loopback ポート、fake SonicForge）。自作「月白の航路」で 320 px の台本から話者訂正→章を作り直して同じ位置に復帰→その行の CV だけを変更→次章。別途 390 px でも話者訂正と連続再生を実測。実機の音質や iOS の自動再生は未確認。
- NOT TESTED 実機の登録・試聴、Host 経由の全冊生成、レビュー・配布。インストール版 0.2.8 のまま。ブラウザ一覧は空で Host 未認証 401、委譲なしの声一覧 503。

## 2026-12-29 PR #34 鑑賞モード（0.3.0 候補）
- 基準 TaleForge main dbe2a36aac8cce0ef32776dd12930739999cee8e。Host・委譲・権限宣言の追加なし。作品別の listen 設定は既存 prefs の独立スコープ。位置としおりは原文の開始点と行内秒で保持。章統合時は章を引き直す。再収録後も元の行を使う。書き出した M4B 自体に台本の修正 UI が入るわけではない。
- 全画面（ブラウザ非対応時はアプリ内）、続き、最初から、目次、15 秒送り/戻し、速度、音量、文字サイズ、しおり、連続再生、章末と時間のスリープ、自動追従の再開。前後の章の音声は独立なので章境界には読み込み時間がある。中断時の急なブラウザ終了では最大数秒程度の巻き戻りがあり得る。再生位置はサーバー側、タイマーは画面の状態。
- PASS ./tf.sh tests 242 件 68.615 秒、./tf.sh doctor、ui-build と --check、./tf.sh script-test。320 px fake SonicForge で全画面、文字サイズ、速度、章末停止、しおり追加と移動、再読込後にライブラリから再開、先頭、目次、話者・声の訂正と章送り。日本語 390 / 1280 px の自作例でも描画確認。新しい保存 API の所有者分離・再起動・章統合・削除も確認。
- Linux x86_64 ビルドの試作 22,471,467 bytes。チェックサムと一時テスト鍵での署名検証に成功。隔離ポート・自作作品・偽の音声で展開後の実行ファイルも health 200、tests/script_player.mjs PASS。公開鍵を登録した正式版の署名ではない。リリース時には検証済み main から再ビルドする。
- NOT TESTED 実 Host の中での再生と実声の確認、指定モデルによる解析実行、iOS、英語・明暗の全組合せ。Claude/Opus は週次上限でレビュー未実施。マージ・タグ・リリース・導入は未実施。残作業は実機での受入、画面と全差分のレビュー、検証済み main の署名と公開検証。

### 2026-12-29 PR #34 章末と埋め込み表示
- 章末で停止したとき、残りわずかな末尾から再開する問題を修正。次の空でない章の先頭を保存。最終章後は「もう一度聴く」で冒頭に戻る。未完成の章への再開は本棚で案内しない。
- PASS ./tf.sh tests 242 件 62.562 秒、ui-build と --check、script-test、git diff --check。試験用の埋め込み画面を追加。ControlDeck EmbeddedAddonView の sandbox と一部のメッセージ契約を模し、権限のない全画面 API に依存せず、台本表示・再生・設定・訂正ボタンの前面表示を確認。320px 日本語明/英語暗、1280px 日本語暗/英語明の 4 条件。初回はテストで取得中に画面を閉じて失敗。前後文の表示と処理中の要求の終了を待つよう修正した。
- 更新後の Linux x86_64 試作 22,472,558 bytes。SHA-256 bf35584483a95be0d7ac573f74b2b7f451e0221b195a2a1182750b16d83527d4。一時鍵の署名検証、展開した実行ファイルの health 200、単独画面と上記 4 条件のブラウザ試験 PASS。
- 模擬 Host の自作例では 9 要求すべてで選択した Mistral 5 Nano のモデル指定・ヒント・local_only・出所要求を確認。NOT TESTED 実 Host 側のモデル実行、実声と実際の作品、実 Host iframe、モバイル実機。レビュー・公開は未実施。

### 2026-12-29 PR #34 Codex 代替レビュー

利用者の指示により今回に限り Claude の画面確認と Opus の差分評価を Codex が代行。GitHub の第三者承認は付けていない。配役解決、ヒントブックとモデルの指定、行別の再収録、再生位置、作品切り替え、書き出し、画面と試験を確認した。

- 高。3巻を使った共有呼称の誤継承を再現して修正。新しい配役は当巻だけに保存されることを確認。
- 中。ナレーターのみの変更予告は2行から0行へ修正。実変更0行と一致した。ナレーターと同じ声、1行の個別指定も確認。
- 中。章名変更でM4Bの古い目次が再利用された。再書き出し後の章題を ffprobe で検査し、音声生成の追加要求が0件であることを確認。
- 鑑賞画面では作品名・章名と現在行が区別でき、人物とCVが同じ行で読める。320pxで設定パネルを開いても対象行と閉じる操作を確認できる。訂正時は前後の文脈と候補を表示する。読み込み途中での台詞選択と遅れて届く作品情報の扱いを修正。
- 判定は実機受入待ち。認証済みブラウザ0件、Host 401、直接接続の音声一覧503。モデル選択は mistral-5-nano、一覧は not_configured。実際のモデル推論、2冊への実声の登録と試聴、実Host内での再生、iOS、正式署名・リリースは未実施。
- PASS 246試験 72.896秒。doctor、ui-build、ui-build --check、git diff --check。最終UIで script-test を3回連続で完走。320pxの単独画面と、320/1280px・日英・明暗・Expert切替の埋め込み4条件を各回で確認。
- Linux x86_64 の0.3.0試作は22,471,276 bytes、SHA-256 048dc153067cf21ef538f61777feae4a1046a8408a3a2d83e20bd3afad9e9125。チェックサムと一時テスト鍵の署名検証、展開後の health 200、模擬音声で単独・埋め込み試験に合格。

### 2026-12-29 名前の揺れと人物別の配役案

青空文庫3作の旧評価保存結果 tf_orig_c8000 と tf_pert_c8000 を既存の score2.py、各条件の自動人物表と置換対応表で再集計。967件の同じ発言IDを照合した。評価ラベルにはAIによる裁定があり、人手だけの独立評価や現行版のMistral実測とは異なる。

|作品|台詞|原文正解|表記変更後正解|正→誤|誤→正|人物別macro F1 原文→変更後|
|---|---:|---:|---:|---:|---:|---:|
|坊っちゃん|340|306|269|50|13|0.5094 → 0.4303|
|銀河鉄道の夜|293|274|272|10|8|0.7505 → 0.7490|
|怪人二十面相|334|321|302|23|4|0.8063 → 0.7870|
|計|967|901|843|83|25|0.7155 → 0.6892|

- F1は正解が一意の959件を対象に作品ごとの人物56人を等しく集計。正解側の不明・非発話・大勢は人物平均から除き、人物への誤割当は偽陽性に含めた。正しく対応した発言が0の人物は14人から15人へ増加。別名と正解表が機械的に対応しない場合も含む。
- 83件の悪化のうち暗黙の話者が59件。UNKNOWNは1→3件。UNKNOWNを除いた判定の誤りは65/966→121/964、確信度0.9以上でも54/923→91/885。全体の正解率だけでは少数役や高確信の誤りを見落とす。
- 配役案の完全一致が起きる場合、隣接する別人の台詞の回数を重みにして声の響きを分ける。既存の配役と音声に変更なし。分割台詞・章境界・要確認・再現性を試験。外部呼び出しは追加しない。ローカル確認表で聴き比べの優先順と人物へのリンクを追加。作品別の結果はリポジトリ外に保持。
- PASS 247件 64.578秒、ui-build --check、script-test、差分検査。Linux x86_64 試作 22,473,299 bytes、SHA-256 4479ac7143a406def6acbf85f9176482f3a68e229c7a23ea8033314b54b72f7c。チェックサム、一時テスト鍵の署名検証、展開後の health 200 と模擬音声の単独・埋め込み4条件に合格。実Host受入は未完了。

### 2026-12-29 人物の候補ごとに初期値を分離

- SonicForge v0.15.0 と main 5be0bb4 の voice-cast-request と voice_catalog の上限を照合。ControlDeck main 0161bce。API・権限・保存形式に変更なし。
- 同じ説明文で人物の変更、改名、別作品、最大の再抽選番号、ナレーターと人物を指定しない場合を検査。初期値に人物名を含めず、人物IDを委譲先に渡さない。main d61a6b2 からの回帰248件成功（68.483秒）。別PRの話者判定変更は含まない。
- 隔離したコピーと試験用の SonicForge で、同じ見本・年齢・性別のときに説明と候補の初期値が重複するケースを再現。人物別に変更後は検査した全役で重複なし。作品データ、個別の値、名前はリポジトリに残さない。実声・聴感、独立レビュー、配布は未実施。

### 2026-12-29 v0.3.0 実機スクリプト受入
利用者から本番適用後にLANで画面確認するとの指定があり、今回は実機のコード検査と隔離ブラウザ試験を先行。実装 1ab9905、Host 0161bcea、SonicForge 0.15.0。
- Linux実行ファイルを偽音声無効、別ポート、整合性検査済みのバックアップのコピーで起動。旧版との作品、章名、人物、配役、行数、設定の照合に合格。作品情報は非公開。Hostの安全展開、パッケージ検証、provision、doctor、既存の許可9件と委譲4件の照合に合格。マイク権限は追加せず。SonicForgeのhealthでIrodoriと音声検査はok。
- 本番の管理ゲートウェイ経由で自作例だけを実行。mistral-5-nano（Strata、応答 nemochonk-gsq-rco-iq3_s）、ローカル限定、温度0、思考オフ。tools/check_hintbook.pyの6場面を同じプロンプト生成・解析処理で比較。ヒントあり／なしとも生の名前27/29、別名解決後28/29。誤りは電話の短い相槌。ヒントの効果はこの例で確認できない。初回35.18秒、後続11回0.62～0.91秒。Add-onのジョブ経由の全工程評価、実声の配役、試聴、LAN上の実表示は適用後に確認。

### 2026-12-29 0.3.0 公開と本番反映

- PR #34をマージ。main d61a6b247848b99ea2062231ab08bb6ec4789d32で247件合格（66.889秒）、doctor、ui-build --check。Linux x86_64正式版でチェックサム、カタログ公開鍵での署名検証、Hostの展開・起動前検査、単独と埋め込み4条件、隔離コピーの移行に合格。
- タグ v0.3.0 とmainの一致、公開済み4資産のサイズとSHA-256を確認。22,473,454 bytes、アーカイブSHA-256 efb09d590624e3ebdeb0ccfb8dcc3393907976cd49195d9320bbcd238b645771。
- 本番Hostの機能更新CLIで0.2.8から更新、旧版と更新前データを保持。GitHub鍵束の警告が出たが公開物の取得完了。取得したアーカイブのハッシュ、health、登録、許可、既存データ、配信HTMLとmainの一致を確認。LANルートはHTTP 200。NOT TESTED ログイン後の実画面、実CV試聴と実作品全編の完走。

### 変装時の役を残すヒントの検証（0.3.0公開後の候補）
- 自作の tests/speaker_story.py を隔離して人物抽出から保存まで実行。推論のみ本番のローカルゲートウェイ、Mistral 5 Nano GSQ-RCO-IQ3_S、温度0、並列度1。昴、那月昴、スバルは同一人、怪盗クロはクロとして採点。原文と、スバル・那月昴を昴に統一した条件で比較した。
- 混在条件は正解12/16→16/16、不明3→0、誤割当1→0。呼出18回69.9秒→15回104.3秒。正体の声に揃った一方、見かけ側の役も名寄せされたため変装中の声の切替は要確認。
- 統一条件は正解11/16→14/16、不明3→0、誤割当2→2。呼出24回61.1秒→23回67.8秒。最後の2台詞は誤ったまま要確認に上がらなかった。
- 初案の一般的な注意を抽出と名寄せに加えた条件では10/16、12/16で不採用。出力形式を人物抽出だけに明記した。複数条件を同じ例で試しており独立評価ではない。同時に別の検査要求もあり、時間は待ちを含む。実作品への再解析や配役変更はしていない。
- 回帰248件64.759秒、ヒントの送信先と読者向け例の対応、印刷用HTMLの2ページ各4項目とフッター間隔を検査。別作品の評価とリリースは未実施。

### 2026-12-29 変装の名寄せと根拠の照合（PR #35、未配布）

- 同一の区間で人物抽出と変装抽出の双方が見かけの役・正体・正体が分かる発言に合意した場合、発言する両役を名寄せから保護する。変装の根拠も元の二人と照合する。
- 役を残すだけの中間版では、無関係な兄妹にも根拠が流用され混在条件の正解が5/16に落ちた。同じ回答を変装処理に再投入すると、照合により3組中2組を棄却し、補正対象は14発言から該当する3発言に絞られた。
- Mistral 5 Nanoで再推論。表記混在16/16（25回83.5秒）、統一14/16（23回68.1秒）。両方で見かけの役を保持。不明は各0。混在では正体を明かす発言にも仮の役名が付いた。統一の末尾2件は誤割当かつ警告なし。正解数は人物の同定だけを測定。
- 修正後に新規作成した駅での変装訓練の例では話者10/10（17回17.8秒）、変装中の第3・第5発言にだけ仮の役を保持。発言者が本文に明記された短い例であり、長編での精度は未検証。
- 回帰251件成功（62.231秒）。本番0.3.0と実作品は変更していない。実声の選定・切替と聴感は未検証。

### 2026-12-29 掛け合いで判定が割れたときの見落とし（PR #35）

表記統一例の末尾2件は初回確信度が各0.99。通常の追跡と長い文脈での思考ありの追跡が別の人物を選んでいたが、投票で配役を変えなかったため警告が出なかった。両方が異なる既知の人物を選べば確信度を最大0.85とする。別名解決後に比較し、手動修正・変装の役は保護。追加の推論はない。既定の閾値でMistral 5 Nanoを再実行し、正解14/16のまま、誤り2件のみ要確認（23回68.0秒）。同じ誤りに両方が一致すると検出できず、正解にも警告が出る可能性がある。別の84発言の記録再生で要確認0→0、全252試験成功（64.338秒）。実作品は再解析していない。

### 2026-12-29 v0.3.1 公開と導入

- 利用者の指定でPR #35・#36のOpus評価をCodexが代行。話者と変装の根拠の対応、手動修正の保護、名前変更時の候補再現性とSonicForgeの入力範囲を確認。統合ツリー253件成功、同じツリーのマージ後mainでも253件成功（64.333秒）。
- タグ v0.3.1 は 7ae4976ec41e4bc3ec729764e0ea11618abc3b59。Linux x86_64 の署名、Hostでの展開・起動、公開4資産のダイジェスト・サイズを検査。アーカイブSHA-256は 4978365618f1541848412f78df61a4dde098dc578b281bc9240b4ddb447ef2e3。
- 公式更新CLIで適用。配布物と導入済みバイナリが一致。LAN応答200、health 0.3.1、作品・配役・設定・選択待ちの音声に差分なし。稼働中の作業がないことを確認して更新前のバックアップと旧版0.3.0を保持。DB移行なし。問題時はHostの復旧手順で直前版へ戻す。

### 2026-12-29 CV候補の時間修正（未配布）

- パイプ出力のWAVを模擬し、空音声の拒否、正しい録音長、旧候補の再表示、データの不変を検査した。実データのコピーも隔離環境で全候補の実フレーム長と表示が一致し、音声のSHA-256に変化なし。既存の長さ情報を永続的に変更しない。
- 単独回帰254件成功（67.429秒）。空の長さ未確定WAVを拒否し、録音の秒数検査と旧候補一覧・個別取得を確認。

### 2026-12-29 人物ごとのCV説明案

- 人物の配役から説明文を作るときだけ、最大12発言とその前後を使って手元の Mistral 5 Nano を1回呼ぶ。根拠表示は抽出した範囲内。声の案を入力するまで既存値を保持。
- 自作の9場面で実モデルを実行し、声の説明を9件取得。本人の年齢明記4件、性別明記3件を照合。残りの5場面では本文の属性を確定せず、父親と娘、写真を見ながらの回想で他人や過去の年齢を転用しなかった。少数の開発例であり、未知の作品での正解率は未測定。
- ./tf.sh tests は260件成功。隔離した画面試験で、未入力、提案、再読み込み、明示適用、候補生成リクエストを確認。画面は自作例と模擬応答。実際の認証済み画面からの音声生成・聴感評価は未実施。
- 追加の章境界、同名、別名、手動・変装の優先を検証し、全262試験成功（78.425秒）。UI生成物照合と隔離画面試験も成功。ローカルの開発用バイナリを隔離起動して既存の作品・配役と設定の一致を確認。未署名、未配布。

### 2026-12-29 同時発話・ナレーター試聴（0.3.4 開発版）
- 目的は近傍のCVを聴いて選び、同じ台詞を複数の声で同時に読むこと。人物別の設定で同章前後各6台詞を優先。個別収録の声も参照。上限8、発話の開始を揃え等比混合。話者名だけで自動確定しない。CV未登録なら修正画面から作成できる。ナレーターは棚の説明とサンプルを比べて選択。全編生成が主操作で試作は対象章数を表示。
- 上流main確認 ControlDeck bcda5bdd、SonicForge 5be0bb4f、MediaForge 84a21abd。既存の local_only 委譲と音声キャッシュを再利用。台詞ごとの声の組合せを新表speaker_ensembleに保存。旧版はこの表を読まないため復旧は更新前のDBと作品をまとめて戻す。
- 旧回答をscore2.pyで再集計。3作967件（AI裁定あり）で原文901正解、名前を揺らした版843正解。MULTIを許す7件中、各6件と5件を検出、両条件とも誤検出0。現在の全工程の精度ではない。現行プロンプトと一致する保存回答は最初の呼出から不足し、全作品の再生はできなかった。
- .venv/bin/python -m tools.check_hintbook --aliases。Gemma 4 E2B it Q4_0、ローカルCPU 6スレッド、思考無、温度0、seed 42、各6呼出。自作6場面、固定人物表で一次判定の別名解決後を比較。修正前は原文24/29（20.38秒）、呼称混在25/29（20.19秒）。修正後は25/29（18.88秒）、26/29（20.61秒）。同時発話は両条件とも1/2から2/2、誤検出0。修正後の条件間で判定が変化したのは2件で正→誤0、誤→正1、不明各0。開発例での一次判定のみ。未知作品・実機の採用モデルや実行速度の改善は未確認。
- 模擬SonicForgeで3声、分割台詞、再起動、キャンセルに相当する修正の取消、バッチ上限、重複・削除拒否、台本、AACと章のffprobe検査。PCMの重なりと末尾は独立波形で検査。隔離ブラウザで高確信の大勢から前後の声を選び解消、未登録時にスタジオへ移動して復帰、台本で同時発話→再生成→単独に戻す。./tf.sh script-test（320/1280、日英、明暗、Expert切替の組合せ）、TypeScript、./tf.sh ui-build --check 成功。
- 隔離した旧バイナリ0.3.2で自作本と人物を保存し、開発バイナリ0.3.4で同じ人物IDと新表、health、integrity_checkを確認。未署名アーカイブ SHA256 5426994d0bad462bd35e8491122b1815b63d047f4b0ff1a12d4e42f0a1394e49。
- NOT TESTED Claude画面レビューとOpus最終評価（週次上限で実行不可）、実Host経由の音声合成・聴感、現行全工程の967件再推論、署名配布・本番反映。次は実Hostの隔離受入、差分と画面のレビュー、受入後にマージと配布。
- 最終 ./tf.sh tests は266件成功（70.935秒）。初回のデモ応答の不一致を修正後、全件で再検査。

### 2026-12-29 0.3.4開発版の追加受入
- 標準試聴文の既存の設計合成音声3件（48kHz、モノラル、各7.2秒、実フレーム345600）を読み取り、別環境で模擬委譲の応答として再生。単独3章、2声同時、3声同時の計5章を生成し、全PCMサンプルが該当する声の和に一定の利得を掛けた結果と丸め誤差以内で一致。元候補のバイト列は不変。章付きM4BはAAC 36.021秒、章開始は0、7.2、14.4、21.6、28.8秒。ffmpegで全編デコード成功。新規のHost経由TTS、発音や聴きやすさの人手評価は未確認。
- 同一入力で書き出したM4BをFFmpeg loudnormで7.2秒ずつ測定。単独は修正後−15.64、−15.64、−15.62 LUFS。2声は−19.46→−15.98、3声は−21.22→−16.45 LUFS。混合区間の真のピークは共に−1.16 dBTP。各条件1回の再生試験で、外部TTS要求0。利得変更の前後で5章の素材取得から章生成まで0.297秒→0.360秒。全作品で同じ効果を保証するものではない。
- 261章、15660台詞、360名の自作負荷試験。未確認947件中、同時発話27件。未確認一覧0.109秒、同時発話絞り込み0.081秒、最後の対象の近傍取得0.111秒、2声への修正0.434秒、章結合0.345秒。残り26件、結合後の配役一致。試験プロセス最大RSS 177680 KiB。GPU・LLM・実TTSを使わない作成済み判定での操作計測。
- 追加修正後の未署名ビルド SHA256 a16999538392b09f7709d19f9916fa6c551134d7e3718b535d169e05f9d84917。チェックサム照合と隔離した0.3.2から0.3.4への移行を再検査。実機運用版は0.3.2。ブラウザ接続不可、Hostモデル一覧は未認証で401。レビューと実機受入の条件は継続。
- ./tf.sh tests 268件成功（71.738秒）。./tf.sh script-test、./tf.sh ui-build --check、TypeScriptも成功。

### PR #40 独立レビュー後の受入
利用者承認により今回のPRのみClaude画面・Opus最終評価を2系統の独立レビューで代替。両者が修正後に受入可と判断。
- 画面は隔離ブラウザで再配役直後と再読み込み後の近傍候補一致、320/1280pxで確定操作、冒頭2章から残り1章、再生成後の台本を確認。200件超の内訳省略はコード確認。
- 音声側は無音・切断・周波数混在、同時発話の設定と解除による使用数とナレーター数の変化を再検査。関連75件成功。全体 ./tf.sh tests 269件成功（83.721秒）。script-test、ui-build --check、tsc成功。
- 未署名Linuxビルド e2eea84c3bc25615eccaf6c2956aa501078c563c5d74d16a981b90b528ee23b4 の隔離起動、旧版の作品・章・人物と設定の一致、Host権限と委譲の互換性、provision、smoke成功。署名配布はマージ後。新規Host合成・聴感、現行モデルでの全967台詞の再実行は未確認。

### 2026-12-30 v0.3.4 の配布と次の配役改善
- PR #40 マージ後のmain fe56a28cc6055d80b1ab2655eb00fede491d4a1e は検査したツリーと一致。269件成功（74.348秒）。Linux x86_64 署名検証、公開4ファイルのサイズ・digest、タグ、Hostの更新CLI、旧版0.3.2の保持、起動バイナリと配信JSの一致、health、LAN HTTP 200、DB整合性、更新直前の章・人物・設定の保持を確認。配布物 SHA256 abe035becb0209099afb1dc4ce056124869392eb38a3871172f4707279749a79。前日の試聴用下書きは実機更新直前の時点で既に一覧になく、原因未確認。新たなHost委譲での実合成・聴感は未確認。
- 次の変更は上流main ControlDeck 535d97ba、SonicForge 5be0bb4f、MediaForge 84a21abd を確認。前後各6台詞の既存CVを優先し、続いて未配役の人物から配役できる。明示的な選択が必要。個別の音声指定を使った発話や別章は候補外。DB変更・追加推論なし。
- ./tf.sh tests は270件成功（79.075秒）。./tf.sh ui-build --check、TypeScript、./tf.sh script-test 成功。隔離ブラウザで空の棚から2人物の声を作成・配役し、同時発話を確定し、再生成した台本に両名が表示されることを確認。既存の声の選択、作成画面から戻る操作、選択済みの声の保持も確認。画面は自作例と模擬SonicForge。隔離データで近傍の人物と並びを照合。Claude画面確認・Opus評価は未実施。#40の例外は本変更に適用しない。
