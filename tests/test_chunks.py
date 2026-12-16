import runpy
from pathlib import Path
import unittest

CHUNKS = runpy.run_path(str(Path(__file__).resolve().parents[1] / "backend" / "extract.py"))["source_chunks"]


class Chunks(unittest.TestCase):
    def test_offsets_roundtrip_with_japanese_combining_char_emoji_and_whitespace(self):
        original = ("  第一章\n  こんな話です。が🔖" * 40) + "   "
        entries = [{"text": original, "page": 2, "review": "check_reading_order"},
                   {"text": "", "page": 3, "review": "needs_ocr",
                    "ocr": {"candidate": "未承認"}},
                   {"text": "次", "page": 4, "review": "check_reading_order"}]
        chunks = list(CHUNKS(entries, 64))
        second = [item for item in chunks if item["page"] == 2]
        self.assertEqual("".join(item["text"] for item in second), original)
        self.assertEqual(second[0]["offset_start"], 0)
        self.assertEqual(second[-1]["offset_end"], len(original))
        for prev, current in zip(second, second[1:]):
            self.assertEqual(prev["offset_end"], current["offset_start"])
        for item in second:
            self.assertLessEqual(len(item["text"]), 64)
            self.assertEqual(item["text"], original[item["offset_start"]:item["offset_end"]])
        self.assertFalse(any(item["page"] == 3 for item in chunks))
        self.assertEqual(chunks[-1]["text"], "次")

    def test_prefers_paragraph_boundary(self):
        text = "a" * 50 + "\n\n" + "b" * 50
        chunks = list(CHUNKS([{"page": 1, "text": text, "review": "check_reading_order"}], 64))
        self.assertEqual(chunks[0]["offset_end"], 52)
