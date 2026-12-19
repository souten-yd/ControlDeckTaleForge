# ControlDeck TaleForge

**物語に生命を吹き込む / Bring stories to life.**

第一弾は日本語のPDF小説をキャラクター別オーディオブックへ変換するControlDeck Add-on。LLM Gatewayで原文・人物・話者を分析し、CV Studioで配役を整え、SonicForgeのIrodori-TTSで音声化する。漫画・映像・MediaForge連携は後続段階。

現在はTF0の設計段階。稼働する機能はまだない。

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
