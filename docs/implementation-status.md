# 実装状況・証拠台帳

TF0-0 初期設計PR。第一弾をPDF AudioBook・LLM人物分析/統合・CV Studio・Irodoriに変更。

| 項目 | 状態 | 証拠/制約 |
|---|---|---|
| 空repo初期化 | 実施 | READMEのみ 1fd9849b11be4b61e29992ea73455c03b4674ad3 |
| 開発規約・設計・PR計画 | 文書化 | 本PR |
| 上流AGENTS/SDK/公開schema/抽出コード | 確認 | docs/05,06の参照先とblob SHA |
| 公開PDF抽出経路・Add-on間認可/asset | NOT TESTED | 実機/API調査が必要 |
| アプリ、CV Studio、TTS、PDF抽出 | 未実装 | TF0-1以降 |
| テスト/build/CI/実機/独立Opusレビュー | NOT TESTED | 文書のみ、CI原則不要 |
| 署名Release/マージ | 未実施 | マイルストーン未達 |

次: TF0-1。Hostの抽出・Gateway・SonicForgeへの正式なowner-scoped invocation/asset取得・voice.castの実測。依存不足は別PR。実装PR前に必要な契約を確定。

### TF1-1a 開発CLI（初期計画PRに積む分離スライス）
- PASS: Ubuntuで `./tf.sh tests -v` 5件（実Poppler、架空PDFの抽出、空白ページ、権利確認、入力境界）。原文をネットワークに送るコードなし。
- NOT TESTED: 縦書き・ルビ・OCR・章認識・実機Host連携・ソースgrants・Gateway・SonicForge・UI。TF0-1/TF0-2の公開契約・Host認可調査は並行して必要。
- 安全境界: 単一ユーザーのローカルCLIに限定。外部提供する解析器のサンドボックスを代替しない。ネットワーク公開しない。

### TF1-1b ローカルOCR候補
- PASS: 実Poppler + Tesseract。日本語横書き/英語画像、候補と原文の分離、無指定・埋込ページの非実行、無効ページ選択を合成CLI試験で確認。
- Host確認（導入v0.393、d07593b0の読み取りのみ）: `addon_runtime/gateway.py` は能力情報、`files.py` はgrantのメタ/内容を公開。汎用ランタイムに別アドオンのタスク実行またはPDF抽出専用のルートは確認できない。ControlDeckルーター外のユーザー用経路やSonicForgeへ資格情報を転用しない。次は隔離Hostでアクター付き合成ファイルgrantとlocal-only文字推論を確認し、SonicForge委譲は別途明示仕様を確定する。実利用データ/トークン/本番は未変更。
- NOT TESTED: 日本語縦書き、ルビ、章、bbox、回転、混在スキャン、復旧、長編負荷、UI、Irodori。

### TF1-2a ページ境界を保つ原文チャンク
- PASS: 合成CLI/単体計13件。日本語・結合文字・絵文字・空白を脱落なく再構成、段落境界優先、上限、ページ位置、未承認OCRの除外を確認。
- 未実装: OCRのユーザー承認を別revisionとして保存、認可scope付き取り込み、認証済みlocal-only Gatewayの呼び出し、原文範囲を根拠とする人物schemaと名寄せ。抽出・OCRのローカルCLIは外部サービスに転用しない。

### TF1-2b 人物・話者候補の合成契約
- PASS: 合成アダプター使用の17件（従来の抽出/OCR/チャンク13件と追加4件）。異なるowner・作品・原本版、期限・用途違い、local-onlyなし、座標/本文変更を推論前に拒否。原文にない引用と上限超過候補を拒否し、同名人物は自動統合しない。
- NOT TESTED: 実ControlDeckの認証・ファイルgrant・アクター伝播、信頼済みlocal-only推論、永続IDおよび統合/分割イベント、UI・人物精度・Irodori。合成Grant/clockは認証資料ではなく、実Hostから検証済みの値を取得するまではCLI/HTTPへ露出させない。

### TF1-4a CV Studioの配役台帳
- PASS: 合成音声IDと一時SQLiteで21件。本人・作品・版の照合、ナレーターと承認済み人物枠、権利確認済み日本語IrodoriのID/版、再オープン時の永続化、古い更新の拒否、配役変更履歴。
- installed ControlDeck v0.393 の `backend/app/addon_runtime/ai.py` には `ai.inference` 認可と `local_only` / `require_provenance` を指定できる `/complete` がある。これは独立したSonicForge呼び出し権限ではない。 `files.py` のファイルgrantも、TaleForgeの作品・音声認可を自動的に証明しない。登録・トークン発行、アクター紐付けと作品ACL、音声の正規の一覧と権利情報、認可付き別アドオン呼び出しを隔離Hostで確認するまで本番結合しない。
- NOT TESTED: 実Gateway呼び出し、実SonicForge音声一覧・試聴・発話、実UI。SQLiteに音声素材や認証トークンは保存しない。

- TF1 contextual-cast isolated backend contract: local-only gateway port, bounded JSON/verbatim evidence, separate reviewed canonical roster with aliases and reviewed speaker decisions, exact-scope/passage verification, unknown rather than implicit fallback, single render snapshot of cast IDs and revisions, separate performance tags. Only synthetic regression run; no production Host adapter, end-to-end LLM/CV, UI or EPUB acceptance in this slice.
