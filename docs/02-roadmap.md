# 第一弾 AudioBook ロードマップ

1 PR = 独立スライス。各PRで上流契約・既存コード・品質・実機証拠を記録。TF0-0は計画だけ。未検証の必須項目はdraftで保持。

| PR | 実装範囲・受入条件 |
|---|---|
| TF0-0 | 規約、PDF優先の第一弾仕様、CV Studio、境界、受入計画（本PR） |
| TF0-1 | Host Gateway/公開抽出経路、SonicForge voice.cast・generate・asset授受の契約スパイク。owner-scoped実HTTP、負の認可試験、必要なら別Host汎用PR |
| TF0-2 | 軽量core・独立data dir・health・tf.sh・testharness・fake adapters、永続Job/owner-scoped DB/grant |
| TF1-1 | PDF取込、テキスト抽出→OCR→必要箇所のみGateway VLM。縦書き、段組み、ルビ、章、原文位置、確認UI、ページ再開 |
| TF1-2 | 文章/場面分割、LLM Gatewayの人物候補抽出、話者候補、人物別根拠と暫定ID、golden fixture |
| TF1-3 | 全巻人物名寄せ・統合/分割/別名、話者再割当、Story Bible、読み辞書、手動修正ロック、全体整合レビュー |
| TF1-4 | CV Studio：候補設計・試聴・比較・登録・配役、ナレーター、感情参照、SonicForge voice.cast/list/create、読み辞書、voice ID固定 |
| TF1-5 | Irodori-TTS実合成、batch/ASR QA、失敗のみ再試行、チェックポイント、区間キャッシュ・取消・再起動 |
| TF1-6 | 章WAV/M4B章・表紙、音声結合/検証、再生位置・原文同期、scoped export |
| TF1-7 | Forge UI Kit、installed-host実ブラウザ、日英/明暗/320/1280/Expert、長編実機聴取、性能評価、署名配布、契約凍結 |
| TF1-1c | DRMなしのEPUB/TXT/DOCX入力とZIP/RARの画像ページ取り込み。画像OCR候補と原文の分離 |
| TF2 | 漫画のコマ・吹き出し・話者・ボイスコミック |
| TF3 | SonicForge音響ドラマ（BGM/SE） |
| TF4 | 原画維持の2.5D・口パク・瞬き |
| TF5 | MediaForge彩色・挿絵・ビジュアルノベル |
| TF6 | 絵コンテ、動画、原作照合、部分再生成 |
| TF7 | FrameDeck/NAS・先行生成・シリーズ連携 |

TF1完成条件: DRM-free日本語PDF（埋込/スキャン/縦書き各fixture）から原文確認、人物統合、配役、実Irodori、M4B生成、再生・復旧を通し、品質/負荷を評価。MediaForgeはTF1の必須依存にしない。未達でリリースしない。
