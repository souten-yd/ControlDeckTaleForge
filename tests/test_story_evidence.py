from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from story_evidence import (AccessDenied, Candidate, Grant, InvalidEvidence, Scope,
                           SourceChunk, Suggested, analyze, review_same_name)


class SyntheticLocal:
    def __init__(self, result):
        self.calls = []
        self.result = result

    def infer(self, **request):
        self.calls.append(request)
        return self.result


class Story(unittest.TestCase):
    def setUp(self):
        self.scope = Scope("owner", "project", "rev")
        self.chunk = SourceChunk(7, 50, "澪は言った。")
        self.grant = Grant(self.scope, 7, 50, sha256(self.chunk.text.encode()).hexdigest(),
                           101, "taleforge:story-analysis", True)
        self.port = SyntheticLocal([Suggested("speaker", "澪", 0, 1, "澪")])

    def call(self, **overrides):
        values = dict(actor=self.scope, grant=self.grant, chunk=self.chunk, clock=100, gateway=self.port)
        return analyze(**(values | overrides))

    def test_exact_evidence_and_local_only(self):
        self.assertEqual(self.call(), (Candidate("speaker", "澪", 7, 50, 51, "澪"),))
        self.assertEqual(self.port.calls, [{"passage": "澪は言った。", "policy": "local_only"}])

    def test_rejects_foreign_expired_moved_and_modified_without_gateway(self):
        cases = [
            {"actor": replace(self.scope, **{key: "different"})}
            for key in ("owner", "project", "source_rev")
        ] + [
            {"clock": 101}, {"grant": replace(self.grant, audience="other")},
            {"grant": replace(self.grant, local_only=False)},
            {"chunk": replace(self.chunk, page=8)}, {"chunk": replace(self.chunk, start=51)},
            {"chunk": replace(self.chunk, text="別の内容")},
        ]
        for change in cases:
            with self.subTest(change=change), self.assertRaises(AccessDenied):
                self.call(**change)
        self.assertEqual(self.port.calls, [])

    def test_evidence_cannot_be_invented_and_list_is_bounded(self):
        for invalid in (
            [Suggested("speaker", "澪", 0, 1, "別")],
            [Suggested("speaker", "澪", -1, 1, "澪")],
            [Suggested("speaker", "", 0, 1, "澪")],
            [Suggested("speaker", "澪", 0, 1, "澪")] * 65,
        ):
            self.port.result = invalid
            with self.assertRaises(InvalidEvidence):
                self.call()

    def test_same_name_remains_distinct(self):
        a = Candidate("character", "Ａ", 7, 0, 1, "Ａ")
        b = Candidate("character", "A", 8, 0, 1, "A")
        voice = replace(b, category="speaker")
        self.assertEqual(review_same_name((a, a, b, voice)), {"a": (a, b)})
