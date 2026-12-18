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
