# 品質・受入手順

AGENTS.mdとControlDeck/MediaForge/SonicForgeの受入規約に従う。文書PRは設計整合レビューのみ（実機試験の成功とは別）。将来 tf.sh tests run --suite backend|e2e|all、tf.sh doctor、tf.sh ui-check、tf.sh release-check を単一入口へ実装する。先行抽出CLIの合成試験は `tf.sh tests`。testharness統合および他の受入コマンドは未実装。ControlDeckのtestharnessを版固定し利用し、既存suite/fixtureを探してから追加。CIは原則 workflow_dispatch。試験はisolated temp data dir/別port/架空・許諾素材、GPU試験は明示opt-in。

## 評価
| 領域 | 受入証拠 |
|---|---|
| 入力 | golden sourceへの文字・順序・ルビ・章対応。欠落/重複なし、archive traversal/bomb/破損/巨大入力拒否 |
| 話者 | 人手ラベル付きfixtureでmacro F1・unknown率・誤確定率・引用/独白/別名・時点越境を比較。低信頼は確認待ち |
| TTS | Irodori実capability・正しいvoice binding・同じ声/読み・参照権利・非対応言語拒否。日本語長文/短文の人手聴取、無音/音割れ/文字抜け、ASR補助（聴取の代替ではない） |
| 音声出力 | ffprobe等で非空・codec/長さ/章・表紙・音量、再生位置、区間再生成で他clip不変 |
| 漫画 | 人手コマ/順序/吹き出し/話者ラベル、OCR誤り率、ページ間の混入・手修正保持 |
| Host | token audience/期限/actor隔離、grant漏洩防止、親子job、cancel/disable/refresh/再起動、GPU lease lifecycle、未準備依存の説明 |
| UI | installed Host real browser、320/1280、日英/明暗/Expert切入、再接続/戻る/停止、safe area、Claudeの磨き込み |
| 効果/性能 | 同一fixture/モデル/設定で旧方式と比較し、CPU/RAM/VRAM、wall time、LLM回数、TTS RTF、キャッシュヒット、長編完走を計測。改善の根拠なしに複雑化しない |
| 配布 | Ed25519正/負署名、artifact digest/size/identity、危険展開、downgrade、更新前後health、rollback、実データを使わない移行試験 |

閾値はbaseline取得後に合意し、都合の良いfixtureに合わせて後付けしない。機械検査のみで品質を保証しない。診断はjob詰まり、依存不在、credential/lease失効、破損asset、owner不一致、DB/ディスク不足を対象にする。重い診断はオンデマンド。

## 受入・マージ
1. exact PR head・依存version/SHA・マシン・実施commandを記録。
2. 集中→回帰（main比新規失敗0）→build→実機HTTP→ブラウザ/音声→性能。該当なしとNOT TESTEDを区別する。
3. Opusの実差分レビュー・Claudeの実画面評価、必要な修正、必要時のみ手動CI。Host依存を先にマージし再実行。
4. PASS/FAIL/NOT TESTED、ログ/計測、残課題、merge recommendationを実装状況とPRへ記録。未検証必須項目があればdraftのまま、強制マージ禁止。マージ後main smoke、リリースは別工程。

将来の短縮指示: 「TF受入確認」は上記を実行して報告（マージしない）。「TF受入マージ」は最新headで再受入し推奨YESのみマージ、main smoke。まだ実行手順や実機環境が揃っていなければNOT TESTEDで停止。
