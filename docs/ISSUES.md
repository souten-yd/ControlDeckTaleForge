# 課題

| ID | 優先 | 内容 | 解決条件 |
|---|---|---|---|
| TF-I01 | Blocker（実機結合のみ） | Add-on間の委譲: 旧#9で「口が無い」と確認。ControlDeck側で `delegations` + `POST /addon/v1/delegate/...` を別PRで作成中。PDF抽出公開経路はM2/M3で再確認 | Host委譲PRのマージ後、installed Hostで正負の実HTTP（PR番号をここに記載）。それまでは偽のSonicForgeで試験 |
| TF-I02 | High | Irodori GPU/CPU・voice.cast・長文品質 | capability、試聴/ASR、実測、無断fallbackなし |
| TF-I03 | High | NovelExpander/Converterの再利用 | golden比較、権利と依存監査 |
| TF-I04 | High | Forge UI Kit/testharness/署名の版 | 正本とHost照合、隔離E2E |
| TF-I05 | High | PDF縦書き/ルビ/スキャンの抽出精度 | 人手正解fixture、順序・欠落・重複、負荷 |
| TF-I06 | High | 人物名寄せの過剰統合・話者誤確定 | alias/同名異人/時点fixture、可逆修正と根拠 |
| TF-I07 | Later | 漫画/動画モデルとFrameDeck/NAS | TF1後にライセンス・性能・公開契約を評価 |
| TF-I08 | High | 画面の未決: (a) ファイルの受け渡しは Host の `files.pick`/`files.export` の grant にするか、いまのブラウザ直接のままか (b) `sonic.voice.list` を委譲に足して声を選べるようにするか (c) 読みが割れた表記で選んだ読みを、ルビの無い所の音へどう効かせるか (d) 取り込みの規則の Python と TypeScript の写しの突き合わせ試験 | Opus の判断と、実 Host の中での確認 |
