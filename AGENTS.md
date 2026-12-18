# AGENTS.md — TaleForge 開発規約（必須）

人間・AI開発者共通。作業再開時は本書、docs/00-master-spec.md、01-boundaries-and-contracts.md、02-roadmap.md、03-quality-and-acceptance.md、implementation-status.md、ISSUES.md、対象仕様、mainの実装・既存試験を読む。設計変更は仕様を先に更新。進捗・失敗・未検証・次の作業を必ず記録する。

## 上流と優先順位
Host契約の正は現行 ControlDeck の実装と対象実機。次いで本書とTaleForge基本仕様、機能仕様、ロードマップ。SonicForge/MediaForge の公開契約・実装を照合する。古いサンプルと矛盾したら止め、差分と互換性ゲートを記録する。参照リポジトリと確認したblob SHAは docs/05-reference-audit.md。毎作業で関連する上流の最新 main を確認する。

## 境界・安全
- 本体・他Forgeの内部Python/JS、DB、venv、runtime registryをimport/共有しない。HTTP、宣言型Add-on v2、公開スキーマのみ。Forge UI Kitは正本SonicForgeから版固定の配布物を取り込む例外であり、forkしない。
- ControlDeckには物語固有のルート・依存・文言を入れない。汎用Host不足は根拠を示して別repo/別PR、先にHost側を検証・マージし再受入。未実装を推測で迂回しない。
- 非root、shell=True禁止、固定argv、パラメータ化SQL、realpath許可ルート、symlink/zip-slip/zip bomb対策。入力を命令とみなさない。全API/WSで権限、所有者、対象scopeを検査。重要/破壊操作の監査。秘密・本文・raw host pathをログやJob結果へ出さない。
- Hostファイルはasset:/grant: IDのみ、Host session Cookie/利用者Authorizationを転送しない。短命audience-bound service token、introspection、正式なrefreshのみ。永続tokenを作らない。
- 権利・データ分類を入口で明示し、派生物にも継承。local_onlyはサーバー強制。原作・未公開素材・参照音声を外部LLM/RunPod/外部TTSに送らない。権利確認済みの音声だけを使用。開発・スクリーンショットには架空/許諾fixtureのみ。
- coreは軽量Python 3.11+/FastAPI/Pydantic v2/SQLAlchemy 2、独自のvenv・data dir。重いOCR等は必要性を実測後に別worker/venv。GPU実行者がBroker leaseを取得/更新/解放し推定処理時間を申告。別サービスのleaseを横取りしない。異種段階を跨ぐlease保持禁止。
- asyncイベントループで同期DB/HTTP/大きなI/Oを待たない。DB sessionを外部往復中に保持しない。worker障害はcoreから分離。エラーを握り潰さず状態・再試行方法を返す。
- 全生成物にsource revision・lineage・model/engine/version・license・QA・digestを記録。fakeはfakeと明示。権利、互換性、品質、実測で確認できない機能は利用不可を明示する。

## 第一弾の守り（2026-12-18）
- 1冊目（M0: 文字の小説をナレーター1声でM4B）が通るまで、通しの道に乗らないPRを作らない。
- fixtureは自作の文章（青空文庫の書式を真似る）か著作権切れの作品だけ。買った本・その解析結果を置かない。
- OCR・TTS・採点・読み辞書のエンジンを持たない（Host・SonicForgeの公開の口を使う）。

## UI
- SonicForgeのForge UI Kit（正本 frontend/kit）を版固定して利用、変更は正本へ別PR。React/TypeScript、日英辞書、Host theme/locale/route/safe area/動き抑制、opaque iframeに従う。localStorage/sessionStorage/cookieを自前利用しない。サーバー設定を正とする。
- 作る・ライブラリ・状況、設定は歯車。主要操作2ステップ以内、主操作一つ。普段の操作のみ表示し、詳細は単一のエキスパート。隠れた設定は無断適用しない。要対応/停止/権限/失敗は常に可視。node graphを主UIにしない。
- mobile: embedded を目標に320pxで専用設計、PC 1280px、日英、明暗、Expert切/入、safe area。待機理由・順番・見込みの不確かさ・中止、再接続、画面遷移後の進捗保持。破壊操作のみ確認、完了通知はtoast。
- UI変更は隔離データ/別ポートのfake workerで実ブラウザ確認。Claudeが実画面をブラッシュアップ、Opusが差分・UXを最終評価してからマージ。未実施はNOT TESTED。共有Playwright環境を勝手に再インストールしない。

## 開発・品質・リリース
- 1 PR = 独立してレビュー可能な1スライス。tf<phase>/<slug>。scope/allowed/Do NOT/expected state、再利用・統廃合、リスク・移行/復旧、実測をPR本文へ。mainへ直接pushしない（空repoの初期化を除く）。未完はdraft、停止時はcommit/pushし引継ぎを記録。
- 既存コードを先に検索し、再利用/統廃合。NovelExpander/NovelConverterは参考部品のみ、コードのライセンス・依存・効果を評価してから採用。個別例外の積み増しを避け、汎用化。機能の有効性、時間、CPU/RAM/VRAM、呼出回数を同入力の前後で測り、価値のない処理は入れない。
- 不明点は公式資料→コード/実測→コミュニティ。発生した障害はISSUES/PRへ記録し外部事例を調査（秘密を検索語にしない）。再発・発見困難な障害は診断と回帰テスト、重い検査はオンデマンド。
- テストは目的/評価/対象/根拠を明記し目録で重複確認。ControlDeck tools/testharness の版固定利用を優先し、testharness.tomlと単一入口 tf.sh を整備。囲い・タイムアウト・子プロセス清掃・結果台帳・main基準「新規失敗0」、期限付きtriage/quarantine。既知失敗の隠蔽禁止。GPU試験は既定suiteから除外。
- 自前Ubuntuの集中テスト→回帰→build→実機/browserを優先。GitHub Actionsはworkflow_dispatchのみ、文書PRは原則CIなし。実行ログ・実測・PASS/FAIL/NOT TESTEDを記録。CIで実機受入を代替しない。
- Opusを責任者とし、Sonnet/AIチーム/OpenCode等を適宜活用。Opus以外のコードはOpusが全差分・試験・実機証跡を評価。保護データはローカルだけ。MCPは必要な道具だけ探索し、結果を絞る。
- 対象実機で機能受入、契約/安全/品質確認後のみマージ。必要な手動CIを通し、強制マージしない。依存PRは先にマージし再検証。マイルストーン達成時は検証済みmainから署名付きReleaseを公開、タグSHAと公開を再確認。
- Ed25519 publisher署名manifestでfeature ID/version/platform/arch/ファイル名/SHA256/sizeを拘束。秘密鍵はrepo/runtime/通常CIに置かない。Hostの汎用trusted feature経由、署名不正・downgrade・安全展開・権限・healthを検査。明示更新のみ、last-known-good/DB/作品を保持、rollback手順を記録。
- 設計/計画を実装・実機完了と混同しない。公開契約はTF1の受入後凍結し、以後加法変更を優先。破壊変更は移行・影響・versionを先に設計。

## 要望を噛み砕いてから計画する（2026-12-18 利用者のルール）

利用者「私の要望を噛み砕いて計画する用の全てのルールとして」。人でも AI でも、どの仕事でも、計画や作業に入る前に要望を次の順で噛み砕く。

1. **言い直す**: 何を決めたい・作りたい・知りたいのかを、1〜2 文で言い直す。
2. **例は例として扱う**: 利用者が挙げた例は、要望の一つの姿にすぎない。例に合わせた作りにしない。例が表す一般の要求を取り出し、ほかの場面にも効く形で作る。
3. **ブレストする**: 次の候補を、立場を変えて（初めて使う人・詳しい人・反対の立場・運用する人）出す。
   - 書かれた要求と、言外の要求
   - 判断の基準
   - 前提と条件
   - 答え・成果物の形
   - 深く掘る点と、広く押さえる範囲
   - 聞かないと決まらないこと
4. **裏づける**: 分からない点や世の中の使われ方は、公式→コミュニティの順に調べて足す。
5. **計画に流し込む**: 候補に重要度を付け、計画・評価の物差し・完了の条件に入れる。聞かないと決まらない点は、ありそうな前提を置いて進め、その前提を報告に書く。前提しだいで結果が大きく変わり、取り返しがつかないときだけ尋ねる。
6. **報告で示す**: 噛み砕いた結果（言い直し・置いた前提・採った案・採らなかった案）を、計画や報告の冒頭に短く書く。子エージェントや AI チームへの指示にも、この結果を入れる。
