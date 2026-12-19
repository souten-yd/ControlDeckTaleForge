# TaleForge 基本仕様

状態: TF0設計提案（2026-12-18 改訂）。第一弾（M0）は**文字の小説（TXT・青空文庫形式、EPUB・ルビ付き）→ 章・ルビの取り出し → ナレーター1声（SonicForge Irodori-TTS）→ 章つきM4B**。段階は M0 ナレーター1声 → M1 人物ごとの声（Host `ai.inference` の話者判定・CV Studio）→ M2 埋込テキストPDF → M3 スキャンPDF・縦書き・複数巻。PDFを先頭に置かない（スキャンPDF・縦書き・OCRは最難関で、最初の1冊が最後になるため）。漫画・映像は共通モデルを活かして後続拡張する。詳細は02-roadmap.md、06-audiobook-cv-studio.md。

## 作業の形
時間のかかる作業はすべてサーバーのジョブ（開始 → ジョブ → 状態）。画面は操作の IF で、閉じても・移っても・読み直しても作業は続く（AGENTS「作業はサーバー側・画面は操作の IF」、04「作業はサーバー側」）。

## 目的
原作を変更せず忠実に朗読する。地の文はナレーター、会話・独白はキャラクター別。巻を跨いで人物、固有名詞の読み、声、時点情報を維持。人間の修正を優先。単一朗読とフルキャストを用意。脚色・要約は別モードとして後続で扱い、原文忠実モードに混ぜない。

## 共通データ
Work/Edition/Chapter/SourceRef（原本digest、page/bbox、原文offset、権利/owner/revision）、Scene/Utterance（順序、原文/読み、種別、話者候補・根拠・信頼度・承認）、Character（安定ID、別名、関係、根拠、時点別属性）、VoiceBinding（SonicForge voice ID/版/言語/権利）、Pronunciation（読み/版）、RenderPlan/Clip/Timeline/JobLink/AssetRef（状態/依存/hash/provenance）。原本不変、派生版を明示。原文の欠落・重複を検知。unknownを勝手に確定しない。手動修正を再解析で上書きしない。

## 出力・再生
章WAVとM4B（章目次・表紙・メタデータ）、再生位置としおり。セグメント単位で再生成し、変更のない音声を再利用。MP3等は後続。原作位置・読み・音声を対応付ける。

## 境界・権利
日本語VoiceはSonicForge Irodoriのみ。ControlDeck GatewayでLLM/VLM、必要な公開OCR/抽出能力を利用。TaleForgeは監督・作品DB・編集・長編ジョブ管理に専念。他Forge内部やDB/venvを共有しない。原作・派生物・参照音声はlocal-onlyをサーバー強制。権利のある素材を対象にし、DRM解除・無断クローン・無断外部送信は対象外。

## 後続
漫画CBZ/画像/PDF→コマ・吹き出し・OCR・読む順番→ボイスコミック→SonicForgeのBGM/SFX→原画維持2.5D・口パク・瞬き→MediaForge画像/映像・カラー化・アニメ化。小説の挿絵・ビジュアルノベルも後続。視覚情報が落ちる漫画朗読では別モードを表示。コマ間を強制補間しない。VisualProfile/Panelを後から加法拡張。FrameDeck/NAS連携は正式API/grant検証後に独立PR。
