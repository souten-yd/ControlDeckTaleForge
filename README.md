# ControlDeck TaleForge

**物語に生命を吹き込む / Bring stories to life.**

第一弾は日本語のPDF小説をキャラクター別オーディオブックへ変換するControlDeck Add-on。LLM Gatewayで原文・人物・話者を分析し、CV Studioで配役を整え、SonicForgeのIrodori-TTSで音声化する。漫画・映像・MediaForge連携は後続段階。

現在はTF0の設計段階。稼働する機能はまだない。

- [開発規約](AGENTS.md)
- [基本仕様](docs/00-master-spec.md)
- [境界・契約](docs/01-boundaries-and-contracts.md)
- [PRロードマップ](docs/02-roadmap.md)
- [品質・受入](docs/03-quality-and-acceptance.md)
- [UI/UX](docs/04-workspace-ux.md)
- [参照資産](docs/05-reference-audit.md)
- [第一弾 AudioBook / CV Studio 詳細設計](docs/06-audiobook-cv-studio.md)
- [実装状況](docs/implementation-status.md)
- [課題](docs/ISSUES.md)

## PDFテキスト抽出の開発用CLI
Ubuntuなどで Python 3.11+ と Poppler（`poppler-utils`）が必要。信頼でき、処理する権利のあるPDFのみを非rootのシェルで処理してください。

```sh
./tf.sh extract --rights-confirmed /absolute/path/book.pdf
./tf.sh tests -v
```

抽出結果は原文を含むローカルJSONです。共有ログやネットワークへ送らないでください。画像のみのページは `needs_ocr`、文字を取得したページも `check_reading_order` です。これは埋込テキスト検証用で、OCR・CV Studio・音声生成・ControlDeck連携は未提供です。

明示した空ページのみOCR候補を作るには、`tesseract-ocr` と `tesseract-ocr-jpn`（英語指定なら `tesseract-ocr-eng`）を用意して `--ocr-page 2` を指定します。候補は `ocr.candidate` に保存され、原文欄は変わりません。合成OCR試験にはPillow、DejaVu Sans、Noto Sans CJKが必要です。

原文をページごとの上限付きチャンクとして出す場合は `--chunk-chars 1200` を指定します（64〜4000 Unicodeコードポイント）。`chunking.chunks` の `page` と半開区間の `offset_start` / `offset_end` は同ページの `pages[].text` を参照します。候補OCRは混ぜず、空ページ・OCRのみのページはチャンク化しません。
