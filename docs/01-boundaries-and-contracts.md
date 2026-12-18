# 境界・契約（設計案）

ControlDeck Add-on Platform v2 / Generic AI Media Gateway を正とする。manifest・schema・実ルート・実機capabilityを照合するまで、以下は実装目標であり存在しないAPIを保証しない。

```mermaid
flowchart TD
  U[Host embedded workspace] --> T[TaleForge core: Story / Timeline / durable orchestration]
  T --> H[ControlDeck generic control plane]
  H --> L[Local LLM / VLM]
  H --> S[SonicForge: Irodori / SFX / music]
  H --> M[MediaForge: image / video]
  S --> A[Scoped asset delivery]
  M --> A
  A --> T
  T --> P[Player / scoped export]
```

## 所有境界
TaleForge: 作品DB、解析、キャスト対応表、台本/タイムライン、派生物・ジョブ対応、合成/再生。ControlDeck: 認証/認可、Add-on lifecycle、Host jobs、AI routing、Broker、ファイルgrant、agent/workflow projection、署名検証。SonicForge: voice登録/権利/参照、TTS/音楽/SFX/音声asset。MediaForge: 画像/映像生成と各asset。所有者は変更せず、DB直接アクセス・service内部importを禁止。

## TF0契約確認タスク
- Host: docs/design-addon-platform-v2.md, plugin-sdk.md, backend/app/addons/schema.py, runtime gateway, tools/fake-addon, release_bundle.py。現行installed versionでmanifest、health、grant、host/actor identity、active-job refresh、disableを実測。
- SonicForge: addon.jsonの sonic.capabilities / sonic.voice.list / sonic.voice.cast（workflow）/ sonic.voice.create / sonic.generate.batch / sonic.inspect、sonic.speech.synthesize と対応schemas、Irodori routeの実際の選択/対応言語/voice ID/参照/asset exportを検証。呼出IDは確認済みだがTaleForgeからの委譲権限は未確認。
- MediaForge: 現行manifestとcapability、公開JSON schema、画像/映像jobとasset取得を調査し記録。未対応機能は無効。
- **決定（2026-12-18）: Add-on間の呼び出しはHostの汎用「委譲」の口だけを使う。** 隔離検証（旧#9）の結論は「現行Addon RuntimeにはSonicForgeを呼ぶ汎用の口が無い」。ControlDeck側で別チームが別PRとして作成中: manifest に `delegations`（呼ぶ相手のAdd-on・種別・contribution）を宣言 → 有効化のとき利用者が許可 → AddonはHost Jobの中から `POST /api/v1/addon-runtime/tale-forge/delegate/{addon}/{kind}/{contribution}`（本文 `{job_id, input, grant_ids?, local_only}`。kind は agent_tools / workflow_executors 等。ControlDeck v0.396・PR #1116 でマージ済み） を呼ぶ → Hostが持ち主の権限で既存の `execution.invoke` / asset取得を行う。TaleForge tokenを他Add-on宛に転送しない・直接loopbackを認証回避に使わない。物語固有のものはHostに入れない。TaleForgeの声を作る段（SonicForge `sonic.voice.cast`・`sonic.generate.batch`）の実機結合はこのHost PRのマージを待つ。それまでは偽のSonicForge（fake adapter）で試験する。TF-I01の解決条件はこのPRの番号と実機の正負試験。
- 宣言する委譲の対象（M0〜M1）: `sonic.voice.cast`（workflow）・`sonic.generate.batch`。CV スタジオ（2026-12-19）で `sonic.voice.list`・`sonic.voice.create`（agent）と Host の `audio.capture`（参照音声の録音）を `addon.json` に足した（Host で許可し直しが要る）。M0 は既定の声を選んで `generate.batch` だけで足りる。
- 読み辞書: ルビから取り出した（表記・読み）は SonicForge の既存 `/addon/v1/readings` へ渡す。辞書の正本は SonicForge、TaleForge は「作品→辞書ID」の対応だけを持つ。
- GPU: TaleForge自身はGPUを使わず、manifestに `resources.acquire` を書かない。LLM（M1）はHost `ai.inference` の `text.generate`（`local_only: true`・`require_provenance: true`。応答の `execution_policy` と来歴を確かめ、無ければ捨てる。モデルの指定はHostの実行設定で、実機の alias は `qwen4-35b-a3b`）、TTSはSonicForgeが借りる。分析（LLM）と生成（TTS）は段を分け、モデルの入れ替えを1回にする。
- 提案manifest ID tale-forge、navigation workspace、mobile embedded。loopback runtime portは空き/既存予約確認後に決定。未実装manifestを登録しない。workflow/agent IDsはTF1で実装した能力だけを公開・凍結する。公開APIはcapability/task/languageベース、モデルの指定は必須にしない。JSON schemasをschemas/に置く。

## Durable work
入場時にowner/Host job/operation key/input revisionを保存、受理済み外部job IDを永続化し、timeoutで安易に再送しない。親と子のjob ID/進捗所有権を分ける。段階ごとにlease admission/release（LLM/他Forgeは実行者が担当）。tokenはメモリのみ、正式なrefreshが失敗したらfail closed。復旧は同ownerの新鮮な認証とHost reconciliationのみ。cancelはqueued即時、runningは実行者停止確認後、lease解放。停止/再起動後に中断状態と実在のassetを照合。重複生成防止とatomic output commit、期限切れgrant/lease、無効化、token失効の負の試験を実施。生成物はprivate staging→検証→atomic publish。

## 提案レイアウト
backend/ (app/models, schemas, services, adapters, diagnostics), frontend/src + vendor Forge UI Kit, schemas/, tests/, scripts/, docs/, tf.sh（単一入口、計画のみ）, testharness.toml。coreのDBはSQLite、migrationを設計。FFmpegは検証した固定argvで利用、重いML依存は別環境に隔離する。署名付き配布・更新はHost generic feature機構へ。
