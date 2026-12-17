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
