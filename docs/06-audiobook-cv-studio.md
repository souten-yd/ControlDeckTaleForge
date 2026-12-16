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

## 12. TF1-4b シリーズ配役と場面別の演技

### 利用の流れ
1. CV Studio では1冊から開始でき、取り込み・分析・試聴・配役確定・M4B出力まで他の巻を必要としない。複数巻は任意で同じ作品に追加し、順序を登録する。取り込み・人物候補の状態は巻ごとに見える。
2. 選択して認可された巻から人物候補と根拠を集約する。追加巻の一致・反証・根拠不足を比べて候補の精度を上げる。巻数だけで信頼度を上げず、手動確定も上書きしない。別名・改名は統合候補、同名の別人は分離候補として表示。候補の根拠は巻・章・原文位置付き。同じ名前だけで統合せず、未確定の話者を勝手に配役しない。先の巻の情報は配役作業の裏付けに使えても、前巻の台詞や演技指示に混ぜない。
3. 人物とナレーターを別枠で、各人物の台詞・心の声などを数行試聴。全巻共通の配役を人が承認・固定する。短い試聴は固定前にも可、巻の一括生成は配役に必要な枠を確定してから。追加巻では既存CVを維持し、新規人物・衝突・不明な話者だけを再確認する。
4. 台詞・独白・地の文を分けて音声化する。台詞は人物の声、話者が確かな心の声も同じ人物の声。行動を説明する地の文はナレーターのまま。行動や文脈は、直後の台詞での息遣い・間・勢いを選ぶ手がかりにし、説明文を人物の台詞に変えたり、原文にない音を勝手に足したりしない。

### 永続化と音声合成の契約
- 基本CVは `owner / series_id / character_id` に紐づける。SonicForgeの `voice_id / voice_revision` を固定。既存の巻別 `source_rev` は本文・根拠の照合に維持し、配役のキーからだけ分離する。巻を取り込む操作にCV変更の権限は持たせない。
- 配役確定は複数巻の取り込みや再解析とは独立した操作。基本CVの変更は明示的に行い、変更前の版と音声を維持する。再生成する場合はその人物・対象巻を確認し、他の人物や巻を無断で無効化しない。移行時に既存の巻別CVが衝突したら、どちらかを黙って採用しない。
- 各発話に別レコードで `span_id / source_rev / speaker_id / mode / delivery` を持つ。演技は「穏やか」「怒り」「小声」や、間・強弱・速度などを候補にする。根拠付きの提案、手修正、未確定を区別。SonicForge/Irodoriが実際に許す項目だけ送信し、未対応の演技は同じ声の標準で読み、診断へ記録する。別voice IDや別TTSへの自動すり替えは行わない。
- 再生成キーに演技設定の版を含め、一行の演技編集はその行だけを再合成。固定された基本CV、演技版、原本版、読み辞書、エンジン版を音声の記録に残す。声の利用権・版は合成時にも照合し、使えなくなった声は無断で差し替えず停止する。
- 巻をシリーズに含めることは閲覧・推論の許可にならない。ControlDeckは巻・原本版ごとの認可、許可された用途、失効を毎回確認し、他の所有者・別シリーズ・権限のない巻を候補・試聴・合成に混ぜない。保護原文はローカル限定。

### 最初の受け入れ試験
- 合成3巻の同一人物（別名あり）で声ID・版が一致し、別人の同名は分かれ、3巻目を追加しても1〜2巻の配役は不変。
- 同じ人物の平静・怒り・心の声を試聴し、別人に聞こえないことを人が比較。ナレーターが動作説明を保ち、低信頼の発話・非対応の演技は診断に残る。
- 配役衝突、別所有者や未認可の巻、失効した声を拒否。再解析しても確定配役と手修正を保持し、演技だけ変更した一行で再生成範囲を確認する。
- 確認順は、隔離テスト → ControlDeckの認可とSonicForge実連携 → CV Studioで登録から試聴・固定・M4B出力まで。計画追加時点では実装・実音声試験・本番適用はいずれも未実施。

## 13. CVディレクター：声作り・録音・一行修正

**Project LABを参考にする部分**：ControlDeckの「声と立ち絵」の人物画面と同じく、今の声を聞く → 修正注文 → 候補比較 → 実際の台詞で試聴 → 採用、の順にする。候補は同じ試聴文で比較し、落ちた理由も表示。人物カードで立ち絵と現在の声を並べるが、立ち絵は任意で音声化の必須条件にしない。UXを参考にし、Project LAB内部APIやプロジェクトディレクトリをTaleForgeから直接読まない。

- **基本の声**：性別・年齢（または年代）・声色（明るい、低め、息混じり等）・普段の話し方・自由記述を編集できる。「未指定」を選べる。原文の人物設定、AIの推定、利用者が演出として指定した内容を混同しない。説明をSonicForgeのVoiceDesign向けに渡し、候補を試聴して採用するまで確定CVは変えない。
- **台詞一行の修正**：話者、読み・アクセント、間、話速、感情を確認して前後と試聴し、その行だけ再生成・採用・取り消し。読み辞書の変更と原文は別扱い。現行 `sonic.voice.cast/synth` の行はkey/text/seedだけなので感情をそこへ捏造して送らない。感情指定は `generate.batch` の `input.emotion` と音声が公開する `supports_emotion / emotion_choices` が合う場合に限定。未対応の設定を効くように表示しない。速度・間などをローカル後処理する場合は原音を保持し、実装・検証済みの手段だけ公開する。
- **音声の入口**：「既存の声」「AIで声を設計」「録音ファイルを選ぶ」「マイクで録る」。録音は用途を「参照声として配役候補にする」「この台詞の録音をそのまま採用」に分け、参照を作る操作と吹き替えを混同しない。利用権・本人の同意のある素材だけを明示確認し、保護された作品・録音を外部に送らない。
- **iPhone / PCの録音**：利用者の操作でマイク許可 → 録音中表示 → 停止 → 再生 → 録り直し／破棄／明示保存。保存前はアップロードしない。権限拒否・録音非対応ならファイル選択を残す。画面離脱や取消でトラックを停止。実機で受けられた形式のみ公称し、サーバー側は内容・長さと容量を検査してローカルで音声を正規化。参照声・台詞音声を作品/人物/行に束縛して認可し、参照の差し替えによる旧ファイル削除は現行版・生成履歴の参照がない場合だけに限る。

**追加の受け入れ**：合成1冊だけで登録・分析・配役固定・M4Bまで通過。1冊対3冊を同じ話者正解とモデルで比較し、正答・不明・誤統合を別々に記録。複数冊で改善が出ることを測り、保証とは書かない。PCとiPhone実機で録音・拒否時のファイル選択・録り直し・取消/離脱・権限のない音声拒否を確認。採用前の再試聴や一行修正で他の巻・台詞・基本CVが変わらないことを確認する。

参考：[Project LAB 人物画面](https://github.com/souten-yd/ControlDeck/blob/71559694db0e03d4f81cb9f8d172ab66d7ab675a/frontend/src/features/projectlab/cast/CastPerson.tsx)・[Project LAB 画面試験](https://github.com/souten-yd/ControlDeck/blob/71559694db0e03d4f81cb9f8d172ab66d7ab675a/frontend/e2e/project-lab-cast.spec.ts)・[SonicForge録音部品](https://github.com/souten-yd/ControlDeckSonicForge/blob/5be0bb4fa18afe3293213036090a0cf01d76afaa/frontend/src/audio.ts)・[音声生成schema](https://github.com/souten-yd/ControlDeckSonicForge/blob/5be0bb4fa18afe3293213036090a0cf01d76afaa/schemas/generate-batch-request.json)。
