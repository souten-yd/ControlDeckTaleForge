# 参照資産・ルールの出典

2026-12-16 GitHub接続で確認。blob SHAは確認時の内容の識別子であり、mainのcommit SHAではない。作業時には上流最新を再確認する。

| 正本 | 確認blob SHA |
|---|---|
| [ControlDeck AGENTS.md](https://github.com/souten-yd/ControlDeck/blob/main/AGENTS.md) | e6901d84a0a74fb86d7cb61662710dccb798ff70 |
| [ControlDeck 開発・リリース方針](https://github.com/souten-yd/ControlDeck/blob/main/docs/development-release-policy.md) | fd6b459ed17d278c2516dc34901f2664a1fdeded |
| [ControlDeck Add-on UX](https://github.com/souten-yd/ControlDeck/blob/main/docs/addon-ux-guidelines.md) | e5a0c158d9edeb07e9f55a3897fba0c27560b345 |
| [ControlDeck SDK](https://github.com/souten-yd/ControlDeck/blob/main/docs/plugin-sdk.md) | d687101a82f2941106cdd708c220ae06d5040291 |
| [MediaForge AGENTS.md](https://github.com/souten-yd/ControlDeckMediaForge/blob/main/AGENTS.md) | 949a3f348d261d485a4f661e1286a11b0b72d271 |
| [MediaForge integration](https://github.com/souten-yd/ControlDeckMediaForge/blob/main/docs/controldeck-integration-plan.md) | 2fd0b10183f1c885fc3b63168ac43291974292f9 |
| [SonicForge AGENTS.md](https://github.com/souten-yd/ControlDeckSonicForge/blob/main/AGENTS.md) | 4dc0d47cf3b838f5609354cfbbe8e009ed91abca |
| [SonicForge manifest](https://github.com/souten-yd/ControlDeckSonicForge/blob/main/addon.json) | d3f2c5747e590e51ee09a9764667384b403b1614 |
| [SonicForge gateway](https://github.com/souten-yd/ControlDeckSonicForge/blob/main/docs/18-controldeck-generic-ai-media-gateway.md) | 9df8fd9d23f8dd9627e7d6cca228db15aa3b500b |
| [SonicForge Irodori](https://github.com/souten-yd/ControlDeckSonicForge/blob/main/docs/22-irodori-only-speech.md) | 23a1ac707da6c84efd95bfdf0a249c1b5305d309 |

## 小説プロトタイプ
- [NovelExpander speaker_split](https://github.com/souten-yd/NovelExpander/tree/main/speaker_split): epub_ingest, html_normalize, unit_segmenter, scene_splitter, candidate_builder, llm_labeler, post_resolve, debug_view。testsのgolden/segmenter/EPUBなども候補。README無し、ライセンス確認待ち。コード転用は許諾確認後のみ。
- [NovelConverter](https://github.com/souten-yd/NovelConverter): default branch claude/audiobook-tts-prototype-VQVzP。READMEではMITと記載。services/ingest.py, character_builder.py, global_consistency.py, speaker_segmenter.py, llm_speaker_inference.py, ocr_cleaner.py, text_normalizer.py, audio_merger.pyが比較候補。ライセンス本文、各ファイル由来、依存/性能は採用前に確認。
- 両者を依存として丸ごと導入しない。Qwen3-TTS workers/独自LLM/GPU管理/UIは移植対象外。最小fixtureで共通interfaceに対して精度/時間/メモリを比較し優位な部品のみ移植または再実装。未比較で採用確定しない。

## 外部OSS候補（調査タスク）
Manga OCR/Mokuro、Magi系（モデルライセンスに注意）、manga-anim、Manga2Animate、人物分離/深度/補間モデル。現時点で導入・ライセンス適合・AMD実機動作を保証しない。公式repo/モデルカード/依存ライセンス/実測を確認、採用理由と代替・再配布条件を記録。公開アプリに研究限定重みを無断同梱しない。
