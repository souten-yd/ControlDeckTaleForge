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
- Add-on間の呼び出しはHostが正式に許可するowner-scoped経路のみ。TaleForge tokenを他Add-on宛に転送しない。Hostに呼び出し・asset受け渡しの汎用委譲手段がなければ別Host PR（最小権限、actor/scope伝播、audience、失効、監査、負のテスト）を先に提案。直接loopbackを認証回避に使わない。
- 提案manifest ID tale-forge、navigation workspace、mobile embedded。loopback runtime portは空き/既存予約確認後に決定。未実装manifestを登録しない。workflow/agent IDsはTF1で実装した能力だけを公開・凍結する。公開APIはcapability/task/languageベース、モデルの指定は必須にしない。JSON schemasをschemas/に置く。

## Durable work
入場時にowner/Host job/operation key/input revisionを保存、受理済み外部job IDを永続化し、timeoutで安易に再送しない。親と子のjob ID/進捗所有権を分ける。段階ごとにlease admission/release（LLM/他Forgeは実行者が担当）。tokenはメモリのみ、正式なrefreshが失敗したらfail closed。復旧は同ownerの新鮮な認証とHost reconciliationのみ。cancelはqueued即時、runningは実行者停止確認後、lease解放。停止/再起動後に中断状態と実在のassetを照合。重複生成防止とatomic output commit、期限切れgrant/lease、無効化、token失効の負の試験を実施。生成物はprivate staging→検証→atomic publish。

## 提案レイアウト
backend/ (app/models, schemas, services, adapters, diagnostics), frontend/src + vendor Forge UI Kit, schemas/, tests/, scripts/, docs/, tf.sh（単一入口、計画のみ）, testharness.toml。coreのDBはSQLite、migrationを設計。FFmpegは検証した固定argvで利用、重いML依存は別環境に隔離する。署名付き配布・更新はHost generic feature機構へ。
