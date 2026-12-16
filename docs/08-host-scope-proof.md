# TF0-1: Hostサービス権限の隔離検証

対象: ControlDeck v0.394の公式ソース `506079d3d37f1e7bd24a9dc928cd35e930feb577`、SonicForge公式main `5be0bb4fa18afe3293213036090a0cf01d76afaa`、TaleForge #7 `1825531783a2d7b1906436421bbdc80fa454c767`。本番プロセスや設定・利用者資料は使用しない。

## 確認できた範囲

- ControlDeckを一時SQLite・一時レジストリ・一時許可フォルダで起動する既存FastAPI TestClientに合成試験を追加。Host由来の合成プリンシパル、登録/有効化、短寿命サービス認証、ファイルgrant取得、`/addon-runtime/{addon_id}/ai/complete` は実ルーター。推論・モデル登録・GPU受入・プロセス来歴は合成。モデル通信・対外通信・利用者秘密はなし。
- 63件合格（既存 `test_addon_runtime_ai.py` と `test_addon_runtime_files.py` の57件、合成経路の追加6件）。正規のgrantは隔離された架空文書だけ読め、厳格な `local_only: true` / `require_provenance: true` が揃うと合成来歴を得た。所有者/委任grant違いは読めず、別audience・期限切れ・Add-on無効化は拒否。管理外ループバックを送信前に拒否し、来歴が最初に確定できない、または推論前後で変化した場合は成功応答なし。
- `files.pick` のgrantはアドオン・所有者・委任一覧・kind・満了を拘束する。汎用 `ai.inference` はファイル取得権限でも、TaleForgeの作品へのアクセス許可でもない。推論が受け付けるのは既に権限を確認した呼び出し側が渡したテキストであり、自動的な作品ACL検証はしない。作品・原本版・page/range/digest・目的・取り消しの照合をTaleForge側で必ず行い、失敗時は本文を渡さない。
- Host来歴は管理下実行のプロセス・ファイルメタデータの連続性で、重み全体のハッシュ証明ではない。合成試験は実モデル・実プロセス・ネットワーク境界の証明ではない。開始後のトークン失効やファイルgrant取り消しで進行中推論の停止を保証しない。Add-on無効化後は新規入口を拒否した範囲のみ確認。

## SonicForgeの呼び出しと残る境界

- `addon.json`: ワークフローの `sonic.speech.synthesize`（`speech.tts.synthesize` 入力、job-reference応答）、`sonic.voice.cast`（声の候補作成）、エージェントの `sonic.voice.list`（許可済み音声の一覧）。配役台帳の保存とSonicForge側の音声作成は別操作。スキーマ上、公開宣言だけでは特定のIrodoriモデル・声の版・利用権の固定を証明しない。
- ControlDeckのworkflow executorは既存ワークフローのownerを解決し、SonicForge宛の短命トークンで流す。ユーザー向けagent invoke入口はHostユーザーセッションの権限を要する。現行Addon Runtimeは自己のHost操作・capability発見を用意するが、TaleForge自身のサービストークンからSonicForgeへの汎用で所有者を拘束した委譲入口は確認できない。TaleForgeトークン、HostセッションCookie、内部API/DBを転用しない。
- 次の設計は既存Host管理ワークフローを正規の権限下で利用できるかを先に確認し、不足する場合だけ別Host PR。対象SonicForge contribution・用途・owner/project/revision/parent job・期限をHost側で固定し、発行直前/実行時/資産公開時に再検証する。結果は明示的にTaleForgeへ引き渡された同一ownerの出力grantのみ取り込み、共有パス、URL自由入力、汎用転送、バックグラウンドの利用者資格情報保存には進まない。合成アダプターの準備までに留め、実音声の生成・配信を有効化しない。

## 既存回帰の再現

対象ControlDeckの隔離checkoutで、開発依存のあるPython 3.12 venvを使う。
```sh
cd backend
python -m pytest -q tests/test_addon_runtime_ai.py tests/test_addon_runtime_files.py
```
追加6件は本番テスト一覧から独立させた一時QAで実行。将来Host接続を提案するPRへ正式なテストとして移す。TaleForgeのソース・DB・UI/API・ランタイム・本番変更はこの文書に含めない。
