# ControlDeck TaleForge

**物語に生命を吹き込む / Bring stories to life.**

第一弾は日本語のPDF小説をキャラクター別オーディオブックへ変換するControlDeck Add-on。LLM Gatewayで原文・人物・話者を分析し、CV Studioで配役を整え、SonicForgeのIrodori-TTSで音声化する。漫画・映像・MediaForge連携は後続段階。

現在の動作範囲は開発用ローカルCLI。ControlDeckの画面・音声化はまだ提供していません。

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

## 作品の取り込み（開発用CLI）
処理する権利があるローカルのファイルを、非rootのシェルで取り込みます。

```sh
./tf.sh extract --rights-confirmed --chunk-chars 1200 /absolute/path/book.epub
./tf.sh extract --rights-confirmed --ocr-page 2 /absolute/path/pages.cbr
./tf.sh tests -v
```

| 入力 | 取り込み方 |
|---|---|
| PDF | 埋め込み文字をページ順に取得。空ページだけ明示的にOCR候補化 |
| EPUB | DRMなし・XHTML本文をspine順。縦書きレイアウトや画像は再現しない |
| TXT | UTF-8（BOM可）、UTF-16（BOM必須）、CP932 |
| DOCX | Transitional Word形式の本文と表内の段落。ヘッダー、脚注、Wordのページ割りは対象外 |
| ZIP / CBZ、RAR / CBR | PNG / JPG / JPEGをフォルダ階層込みの自然順（2の次に10）で一覧化。選択ページだけOCR候補化 |

Python 3.11+、PDFはPoppler、RARはUbuntuの `libarchive13t64`（`libarchive.so.13`）、画像OCRは `python3-pil` とTesseract・言語データが必要。暗号化・複数巻・入れ子のアーカイブやDRM解除には対応しません。

出力JSONはローカルでのみ扱ってください。OCRは `ocr.candidate` に分離し、原文・チャンクへ自動採用しません。オフセットは `pages[].text` のUnicodeコードポイントで、元ファイルのバイト位置ではありません。画像ページのOCRは読み順・コマ・話者の認識を保証しません。
