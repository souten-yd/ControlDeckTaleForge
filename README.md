# ControlDeck TaleForge

**物語に生命を吹き込む / Bring stories to life.**

日本語の小説（TXT・青空文庫形式・EPUB）から、人物ごとの声で章付きM4Bを作るControlDeck Add-onです。PDFは後続の予定です。

1. 「作る」で本を取り込み、ナレーターの声を選びます。CVスタジオで声を作るか、SonicForgeの声を保存し、棚の試聴で比べられます。
2. 「人物と声」で話者を解析し、人物ごとにCVを割り当てます。人物別モードでも未配役の台詞はナレーターが読みます。
3. 「同時発話だけ確認」で前後の声から2〜8声を選べます。ほかの台詞も話者の修正画面で「同時に話す声を選ぶ」を開けます。
4. 全編を一度に作れます。声を確かめたいときは冒頭だけ作り、台本で配役を直してから続きを作ります。最後に章付きM4Bを書き出します。

- [開発規約](AGENTS.md)
- [基本仕様](docs/00-master-spec.md)
- [境界・契約](docs/01-boundaries-and-contracts.md)
- [PRロードマップ](docs/02-roadmap.md)
- [品質・受入](docs/03-quality-and-acceptance.md)
- [UI/UX](docs/04-workspace-ux.md)
- [参照資産](docs/05-reference-audit.md)
- [第一弾 AudioBook / CV Studio 詳細設計](docs/06-audiobook-cv-studio.md)
- [実装状況](docs/implementation-status.md)
- [課題](docs/ISSUES.md)

## 別の機械が使えないとき（話者の判定）

話者の判定の LLM が別の機械（ゲーム PC など）へ回り、それが使えない間（ゲーム中・枠が埋まっている）は、ControlDeck が 503 と Retry-After を返します。TaleForge は Retry-After のとおりに待って同じ塊をやり直し（1 つの呼び出しにつき最長 6 時間）、「別の機械が使えないため待っています（あと N 秒で再試行）」を状況に出します。止めればすぐ止まります。400・401・403・422 は待たずに失敗にします。同時に呼ぶ数の既定は 1 です（別の機械や Strata は、同時に呼んでも合計が伸びないため。設定の「同時に呼ぶ数」で変えられます）。詳細は docs/implementation-status.md。
