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

### TF1-1c 入力形式の拡張
- PASS: 非root Ubuntuで `./tf.sh tests -v` 27件。既存PDFに加え、EPUBのspineと日本語TXT、DOCX本文、ZIP/CBZの自然順とJPEG、単巻の非圧縮RAR4/RAR5内PNGを同一CLIから検証。画像の選択範囲、過大画像の拒否、OCR候補の原文・チャンク分離を確認。
- NOT TESTED: 圧縮/solid RARの互換性、縦書き漫画の読み順、実Word/実機UI、Hostの認可付きファイル取り込み、TTS。ネイティブアーカイブ処理の専用隔離が済むまでHostやHTTPへ公開しない。旧仕様のPDF優先と既存のアドオン間境界は保持。
