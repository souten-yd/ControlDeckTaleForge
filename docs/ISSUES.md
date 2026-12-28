# 課題

| ID | 優先 | 内容 | 解決条件 |
|---|---|---|---|
| TF-I01 | Blocker（実機結合のみ。Host 側: 委譲 #1116 マージ済み・成果物の受け取り口と catalog は別 PR） | Add-on間の委譲: 旧#9で「口が無い」と確認。ControlDeck側で `delegations` + `POST /addon/v1/delegate/...` を別PRで作成中。PDF抽出公開経路はM2/M3で再確認 | Host委譲PRのマージ後、installed Hostで正負の実HTTP（PR番号をここに記載）。それまでは偽のSonicForgeで試験 |
| TF-I02 | High | Irodori GPU/CPU・voice.cast・長文品質 | capability、試聴/ASR、実測、無断fallbackなし |
| TF-I03 | High | NovelExpander/Converterの再利用 | golden比較、権利と依存監査 |
| TF-I04 | High | Forge UI Kit/testharness/署名の版 | 正本とHost照合、隔離E2E |
| TF-I05 | High | PDF縦書き/ルビ/スキャンの抽出精度 | 人手正解fixture、順序・欠落・重複、負荷 |
| TF-I06 | High | 人物名寄せの過剰統合・話者誤確定 | alias/同名異人/時点fixture、可逆修正と根拠。**TF3 で裏側を実装**（名寄せは `merged_into` のつなぎ替えで可逆・統合分離ごとに作り直し数・根拠は原文と照合。同名異人と時点は別の変装ものでの実測が残る） |
| TF-I07 | Later | 漫画/動画モデルとFrameDeck/NAS | TF1後にライセンス・性能・公開契約を評価 |
| TF-I08 | 決定・実装済み（残: 実 Host での確認、M1/M2 の移行） | 画面の未決 4 点を 2026-12-18 に Opus が決定。(a) ファイルの受け渡し: M0 は今のまま、ブラウザから Add-on 自身の API へ直接送る（本は常に local_only で外へ出ない）。Host の `files.pick`/`files.export` の grant への移行は M2 で、そのとき改めて評価する。(b) `sonic.voice.list` の委譲: M1（人物の声）で足す。M0 はナレーター 1 声で、声は設定の既定を使う。(c) 読みが割れた表記で選んだ読み: 本の「読みの辞書」`reading_dict`（表記・読み・出典 `source`・決めた人 `decided_by`。後でシリーズの台帳へ持ち越せる形）に入れ、ルビの無い同じ表記にも本全体で効かせる。ルビのある所はルビが優先。同じ文字種に挟まれた表記は対象外（「台風」の中の「風」は読み替えない）。実装は backend/utterances.py（試験 tests/test_generate.py ReadingDictionary・tests/test_workspace.py）。(d) Python と TypeScript の取り込み規則の写し: 同じ入力（TXT・EPUB の fixture）を両方に通して一致を確かめる試験を足した（tests/test_parity.py と tests/parity_runner.mjs。TXT は node、EPUB は headless Chrome で動かし、Chrome が無いと EPUB は skip と表示）。食い違いは Python を正として TypeScript を直した: 読みの辞書の並びが BMP 外の字（𠮷）で UTF-16 順になっていたのをコードポイント順へ。残る既知の差: TypeScript の本文の位置は UTF-16 単位、Python はコードポイント単位（BMP 外の字の後ろだけずれる。試し版の発話 ID の `-p<位置>` と警告 ID の `@位置` に出る。サーバーの動作には影響しない。試験は位置を換算して比べる） | 実 Host の中での確認（M1 の声・M2 のファイル grant）。位置の単位をそろえるかどうかは Opus の判断 |
| TF-I09 | Medium | 作品・所有者が Host の利用者に結ばれていない（M0 は単一の `local`）。Host 経由なら誰でも同じ本棚。 | Host の `/token/introspect` の `actor_subject`（`user:N`）を owner にし、所有者違いの 404 を試験。複数人で使う前に必須 |
| TF-I10 | High（残: 実機） | 参照音声から声を作る道。0.2.2 で ControlDeck の「Job に閉じた預かり物」（`PUT …/jobs/{id}/staged`。feat/addon-job-staging）に結んだ: 預ける → `sonic.voice.create`（clone）へ `grant_ids`＋`reference_grant` → 消す。口の無い ControlDeck では理由つきで押せない（06 §4.2）。偽の Host で通し済み | ControlDeck 側のマージと導入後、実機で録音から声を作る正負の試験（権利なし・古い Host・Job 外の grant） |
| TF-I11 | Medium | `addon.json` に委譲（`sonic.voice.list`・`sonic.voice.create`）と `audio.capture` を足した。Host で許可し直すまで、SonicForge の声の一覧と録音は使えない（名前つきの失敗になる） | 実 Host で許可 → 一覧・録音の実機確認。既存の許可（`voice.cast`・`generate.batch`）が宣言の変更で外れないかも確認 |

### TF-I06 追記（2026-12-28）
- 同じ姓・役職の先勝ちや、別名からの曖昧な CV 継承を抑制。判定の工程別にヒントを与える。小型モデルが区切りを文字列で返す、区切りを省略する、合唱を人名と MULTI の併記で返す事例は自作例で再現し、回帰試験を追加。
- 未解決の例は同じ人の連続発言、電話の応答、発声しない題名。確信度が高くても誤る。受入には Host での新旧モデル条件固定の比較、別名・同名異人・場面転換を含む正解付き資料での再評価と、実音声の前後試聴が必要。

### 2026-12-29 鑑賞モードの受入
- Host iframe のポリシーがネイティブ全画面を許さない構成ではアプリ内表示を使う。実 Host および iOS で再生・一時停止・復帰・章間自動再生を確認する。背景タブのタイマーはブラウザの制御を受ける。
- 発話の再収録や章統合で時刻表示がずれる場合でも、再開時には保存した原文の位置を優先する。しおりに記録した時刻は作成時の値。作品の削除と一緒に消える。

### 2026-12-29 PR #34 代替レビュー

- 高。複数人の別名「先生」を別巻で主名にすると、完全一致経路で他巻の声を継承した。台帳の正規化名が複数人に対応する場合は当巻の配役だけを参照・更新する。3巻で再現と回帰を確認。
- 中。ナレーターのみの作品で人物の声を変えると、音声変更が0行でも2行と表示した。個別収録とナレーターを反映した生成設定で比較する。
- 中。章名変更だけでは古い目次のM4Bが残った。音声と章名の組を識別し、書き出し中の入力変更と削除を防ぐ。既存M4Bは再書き出しを要する。音声は再利用可能。
- 試験の不安定さ。個別収録ラベルの表示直後、音声の長さが未確定のまま試験が末尾に移動して失敗した。長さ確定を待ってから移動し、次章・読了・再読を検証する。
- 埋め込み表示でも読み込み途中の移動を検査して失敗した。台詞を先に選んだ場合は再開位置より優先し、試験側はメタデータと移動完了を待つ。別作品を開いた場合は古い進捗応答や操作結果で作品を差し戻さない。
