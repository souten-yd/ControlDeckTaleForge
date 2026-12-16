# 第一弾 PDF AudioBook / CV Studio

## 1. パイプライン
```mermaid
flowchart TD
 A[PDF / scoped grant] --> B[権利確認・原本保存]
 B --> C[テキスト抽出・OCR・VLM補完]
 C --> D[原文照合・章/段落/ルビ]
 D --> E[場面・発話分割]
 E --> F[LLM Gateway: 人物候補・話者・根拠]
 F --> G[名寄せ・分離・全体整合]
 G --> H[Story Bible / 読み辞書]
 H --> I[CV Studio: Irodori声の候補と配役]
 I --> J[SonicForge: 音声生成・ASR QA]
 J --> K[章結合・M4B / WAV]
 K --> L[再生・しおり・原文同期]
```

## 2. PDF抽出
既存ControlDeck Knowledgeのpdf_ingest.py/docextract.pyに抽出・chunk resume・OCR・ページrender・読順整理が存在。内部import禁止。まず正式公開の抽出/取得契約を調査し、利用可能なら既存経路で取得。なければ汎用Host APIの別PRまたは独立した許諾済み軽量抽出adapterを比較し採用。Knowledge DBへの直接アクセスは禁止。LLM Gatewayのvisionは低品質/読順不確実なページに限定しローカルのみ。PDF抽出を全ページLLMに任せない。
- 埋込テキスト優先、文字欠落/化け/画像ページはOCR、縦書き/段組み/右左順・ルビを評価。ページ番号/柱/脚注/挿絵の扱いを明示。ルビは原文と発音を分離。
- ページごとにbbox・offset・抽出方式・confidence・revisionを保持し、原画横並び修正、再抽出時diff。推測文を原文に混入させない。疑わしい頁は確認待ち。
- 原本digest、ページ単位チェックポイント、上限・timeout・メモリ/ディスク・暗号化PDF/破損・権利の診断。抽出全体の欠落/重複検査。修正内容の版管理。

## 3. 人物分析・統合
LLM Gatewayを唯一のLLM/VLM入口とし、保護原作はlocal_only。構造化schemaで結果を検証、抽出された原文位置を必須にする。長編を全量プロンプトにせず、章/場面のbounded chunkと関連人物情報を渡す。文脈の重複は出力でdedupe、モデルの判断を原文と混同しない。
1. 会話/地の文/独白/引用/手紙等をspanに分割。
2. 章ごとの人物候補（名前、代名詞、肩書、年齢/性格/口調の根拠、場面）と発話候補。unknown保持。
3. 全巻で安定したCharacter IDに名寄せ。表記揺れ・別名・改名・同名異人・成長を時点別に扱う。merge/splitは可逆イベント、手動承認を優先。同名だけで自動統合しない。
4. 既存人物DBに対する差分候補と話者の再割当。全体レビューで矛盾/低信頼を表示。人手編集を保護し該当spanのみ再解析。
5. 原文カバレッジ、根拠が無い人物属性、未確定話者、未来情報混入を検査。シリーズDBと巻別時点を分離。

NovelExpanderのunit_segmenter/candidate_builder/llm_labeler/post_resolve、NovelConverterのcharacter_builder/global_consistency/speaker_segmenterを候補比較。採用前に権利と品質・性能測定。独自LLM/TTS基盤は持ち込まない。

## 4. CV Studio（Character Voice Studio）
キャラクター一覧（人物名・別名・根拠・性格/口調・声の状態）とナレーター。LLMは声の日本語説明文/短い試聴文を提案、ユーザーが編集。年齢・性別等は架空人物の原文根拠を示し推測と区別。原作にない情報を確定しない。
- 既存SonicForge声一覧を選択、権利済み参照音声の登録導線、Irodori voice design候補1〜6本（既定3）、試聴比較、候補採点/選択、承認登録。SonicForge voice IDを保存し全巻で再利用。
- 確認済み公開schema sonic.voice.cast: stage design/preset/cast/synth。designは候補生成、presetはchosen assetの登録、castは両方、synthはvoice_idと最大20行・ASR gate。synthの同期時間上限と取消を実測し、長編は細分化/再開。SonicForgeが既に担う採点と検査を再実装しない。
- 既存声はsonic.voice.listの対応感情を参照。参照音声/候補を無断で複製しない。感情の対応範囲は実capabilityに従う。声の変更は紐づく音声だけstale、作品全体の一括置換は確認。人物統合の際にvoice conflictを解決。
- ナレーターと登場人物の声を別管理。地の文を人物声にしない。作品辞書（固有名詞/ルビ/読み）をSonicForgeの読み辞書機能と整合。音声生成には明示ja、固定voice ID、実Irodoriの検証、無断別TTS fallbackなし。

## 5. 生成・QA・配信
TaleForge durable parent jobが各章/発話を管理。voice.cast synth（20行以内）とgenerate.batch（schema上最大50 items、speech_check auto/report）を実測で選択。認可・timeout・job結果・asset exportの契約を先に検証。ASR文字照合/長さ比/混入/読み違いを活用、無音/clip/音量チェック、試聴の確認。ASRは聴感の代替ではない。失敗のみ再試行（上限あり）、原文は変更せず読み修正・句読点の扱いを版管理。キャッシュkeyはsource span revision/voice binding revision/辞書/設定/engine revision/owner。生成済音声を再利用し、再開時にasset digest確認。
章WAV→M4B（表紙、章タイトル、作者、時間、原文位置と時刻のmap）。音量差/間/音質を確認。プレイヤーは章移動、速度、しおり、再開、原文同期。scope付きexport。MediaForge不要でTF1完遂。後続の音響/映像用timelineは拡張可能な形に留める。

## 6. 追加確認した上流
- [ControlDeck docextract.py](https://github.com/souten-yd/ControlDeck/blob/main/backend/app/knowledge/docextract.py) blob 989acc4e78ce1fe6a3763b5ee6f4ee39681d822d
- [ControlDeck pdf_ingest.py](https://github.com/souten-yd/ControlDeck/blob/main/backend/app/knowledge/pdf_ingest.py) blob 86c12ce8b1b206427297dbfbbf95890f47db548d
- [ControlDeck gateway.py](https://github.com/souten-yd/ControlDeck/blob/main/backend/app/addon_runtime/gateway.py) blob 49ff7d8a41f854e09a94f0c2d5ec2272f0ac0589
- [SonicForge voice-cast-request](https://github.com/souten-yd/ControlDeckSonicForge/blob/main/schemas/voice-cast-request.json) blob 412c8298f3e7dabd7f08dfff7a23b4ebe38aaf3d
- [SonicForge generate-batch-request](https://github.com/souten-yd/ControlDeckSonicForge/blob/main/schemas/generate-batch-request.json) blob 27df712ebc63ba959cf2a74e4cca39e76db33183
確認はソース/公開schemaの範囲。実機への適用、Add-on間の正式委譲、抽出公開経路、音質は未検証。

## 7. TF1-1a ローカル抽出の先行実装
Host連携前に、利用者自身が起動するCLIのみで、権利確認済みDRM-free PDFの埋込テキストをPopplerで抽出する。HTTP、共有、外部送信、OCRは提供しない。固定実行ファイル・上限付き私有作業領域を使い、原本SHAとページ別文字列のオフセット、抽出元/版、要確認状態を標準出力へ返す。CLIのローカル結果をホスト共有素材とみなさない。画像ページは要OCR、文字順・ルビ・縦書きは未確認扱いとする。

## 8. TF1-1b 開発用OCR候補
利用者が明示した最大8ページのうち、埋込テキストが空のページだけをラスタ化し、ローカルTesseractで候補を作る。標準は日本語横書き、画像長辺は最大1800px。候補は原文欄に混ぜず人間が確認する。部分的に文字のあるスキャン、縦書き、回転、実文書の評価、承認保存と再実行は後続。

## 9. TF1-2a ページを跨がない原文チャンク
開発CLIで明示した場合のみ、埋込テキストの範囲を上限付きで分割する。区切りは優先順に段落、行、句点、強制位置。原文の削除・置換・正規化は行わない。コードポイント位置と原本SHAを用いて再構成・照合できる。未承認OCR候補を混ぜない。場面・話者の推定や外部送信は行わない。

## 10. TF1-2b 隔離の人物・話者候補契約
合成アダプターのみで、認証済みと仮定したアクター・作品・原本rev・チャンクを期限付きgrantに束縛する。照合とlocal-only指定を満たす場合だけ推論ポートを呼ぶ。候補には原文の完全一致範囲が必要。名前一致はレビュー候補に留め、同名統合・話者確定はしない。実Host認可の代用や本番LLMの実装ではない。

## 11. TF1-4a 配役台帳（隔離）
独立SQLiteに人物ID、ナレーター枠と用途限定の音声ID・版を保存する。所有者・作品・原本版を照合し、承認済み/日本語/Irodoriの音声だけを配役候補として扱う。カタログと作品スコープは信頼済みアダプターから受け、ユーザー入力から権限を作らない。上書きは期待版の照合が必要。人物選定・声試作・実TTSはこのスライスに含まない。

### 文脈、人物、配役の分離
ローカル推論には発話の前後の連続した許可済み抜粋と、レビュー済み人物ID・呼称を渡し、人物候補、別称候補、発話帰属候補とその原文位置を得る。呼称一致だけでは統合しない。原文に存在することと発話者の意味的根拠は別で、後者をレビューして承認するまで確定しない。語り手と話者未確定は別。配役は発話文字列や別称ではなく確定人物IDでキャスト台帳から引き、声ID・改訂・配役版を固定する。演技タグは別フィールドとし声を置換しない。推論不能時は外部に逃がさない。
