"""Speaker analysis (M1 back end): who spoke each line, the cast with aliases/disguises, what needs a human.

Flow (docs/06 §3, evaluated 2026-12-18 with Qwen4-35B-A3B): cast+merge (K3) -> speaking-style fingerprints (C8)
-> per-chunk attribution with widened re-judging (QL2/C5) -> disguise stage (D) -> exchange tracking (T)
-> low-confidence lines become "needs attention". Every LLM call goes through Host `ai.inference`
(local_only + provenance); this package never holds a GPU.
"""
