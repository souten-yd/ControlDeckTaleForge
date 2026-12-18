"""TF-M1 parity: the screen's demo (frontend/src/demo/cast.ts, a hand copy of the server) answers the same way as the real API.

Purpose: the demo is where the screen is tried and shown; if it drifts from backend/speakers the screen would promise what the
server does not do (this happened: context with narration existed only in the demo, 「AI の案のまま確定」 marked neighbours).
Evaluation: the same self-written story goes through the real API (scripted fake model) and the demo (node, esbuild bundle).
Compared exactly: the text around every line (kind, text, target), the progress rule (Python vs TypeScript on the same cases),
the keys of every answer the screen reads. Not compared: who the analysis says speaks (the demo's analysis is a stand-in).
Behaviour both must show: confirming the analysis answer marks no neighbours; changing the speaker does and counts them in
quotes. Basis: docs/06 §3.3, docs/04 "API に無く、画面が代わりにしていること". A difference is fixed in the demo; Python is the reference.
"""
import base64
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from backend.speakers import progress
from tests import speaker_story as S
from tests.test_speaker_pipeline import Base

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
ESBUILD = (ROOT / "node_modules" / "esbuild").exists()
STAGES = ["cast", "attribution", "style", "disguise", "tracking", "finish"]


def est(**seconds):
    return {"stages": [{"stage": s, "calls": 10, "seconds": seconds.get(s)} for s in STAGES[:5]]}


FULL = est(cast=10, attribution=20, style=20, disguise=30, tracking=40)
PROGRESS = [
    {"stages": STAGES, "stage": "cast", "tracking": True, "per_stage": {}, "estimate": FULL},
    {"stages": STAGES, "stage": "style", "tracking": True, "per_stage": {"style": {"calls": 4, "sec": 9}}, "estimate": FULL},
    {"stages": STAGES, "stage": "style", "tracking": False, "per_stage": {"style": {"calls": 40, "sec": 9}}, "estimate": FULL},
    {"stages": STAGES, "stage": "disguise", "tracking": True, "per_stage": {}, "estimate": est(disguise=30, tracking=None)},   # a stage with no number -> unknown
    {"stages": STAGES, "stage": "finish", "tracking": True, "per_stage": {}, "estimate": FULL},
    {"stages": STAGES, "stage": "attribution", "tracking": True, "per_stage": {}, "estimate": None},
]


@unittest.skipUnless(NODE and ESBUILD, "node and node_modules/esbuild are needed (symlink ControlDeck's frontend/node_modules)")
class CastParity(Base):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "in.json").write_text(json.dumps({"b64": base64.b64encode(S.TEXT.encode()).decode(), "progress": PROGRESS}))
            run = subprocess.run([NODE, str(ROOT / "tests" / "cast_parity_runner.mjs"), str(Path(d) / "in.json"), str(Path(d) / "out.json")],
                                 capture_output=True, text=True, timeout=120, cwd=d)
            if run.returncode != 0:
                raise AssertionError(f"cast parity runner failed:\n{run.stderr[-2000:]}")
            cls.ts = json.loads((Path(d) / "out.json").read_text())

    def setUp(self):
        super().setUp()
        self.analyse()
        self.mine = self.lines()

    def test_the_progress_rule_is_the_same_in_both(self):
        for case, ts in zip(PROGRESS, self.ts["progress"]):
            with self.subTest(case["stage"], tracking=case["tracking"]):
                py = progress.compute(case["stages"], case["stage"], case["tracking"], case["per_stage"], case["estimate"])
                self.assertEqual(py, ts)
        self.assertIsNone(self.ts["progress"][3]["rest_sec"])     # the fixtures hit "unknown", not only the plain sum
        self.assertIsNotNone(self.ts["progress"][1]["rest_sec"])

    def test_the_text_around_every_line_is_the_same(self):
        compared = 0
        for uid, theirs in self.ts["context"].items():
            first = next((ln for ln in self.mine.values() if ln["utt_id"] == uid), None)
            if first is None:
                continue
            mine = self.c.get(self.base() + f"/lines/{uid}/context").json()["pieces"]
            key = lambda ps: [(p["kind"], p["text"], p.get("target", False)) for p in ps]
            self.assertEqual(key(mine), key(theirs), uid)
            compared += 1
        self.assertGreater(compared, 15)
        self.assertTrue(any(p["kind"] == "narration" for ps in self.ts["context"].values() for p in ps))

    def test_the_answers_have_the_same_keys(self):
        ts, base = self.ts, self.base()
        got = lambda url: self.c.get(base + url).json()
        # a line, the list, the attention queue, a person, an estimate, a finished status, a running status
        self.assertEqual(set(self.mine["q0003"]), set(ts["lines_shape"]))
        self.assertEqual(set(got("/lines")), set(ts["lines_top"]))
        self.assertEqual(set(got("/attention")) - {"offset"}, set(ts["attention"]) - {"offset"})
        self.assertEqual(set(got("/characters")["characters"][0]), set(ts["characters"][0]))
        self.assertEqual(set(got("/analysis/estimate")) - {"note"}, set(ts["estimate"]))
        self.assertEqual(set(got("/analysis")) - {"provenance"}, set(ts["status"]))
        self.assertEqual(set(ts["status_none"]) - {"estimate_available"}, {"work_id", "state"})
        self.assertEqual(set(self.c.get("/api/works").json()[0]["speakers"]), set(ts["overview"]))
        # the running status: the keys the server adds while running are the demo's too
        self.assertIn("progress", ts["status_running"])
        self.assertIn("stop_requested", ts["status_running"])

    def test_confirming_the_answer_and_changing_it_behave_the_same(self):
        ts = self.ts
        self.assertEqual((ts["confirm"]["suspects"], ts["confirm"]["suspect_quotes"]), ([], 0))
        self.assertGreater(ts["change"]["suspect_quotes"], 0)
        self.assertEqual(set(ts["confirm"]), set(self.c.put(self.base() + f"/lines/{self.mine['q0003']['utt_id']}",
                                                            json={"speaker": self.mine["q0003"]["speaker"]["id"]}).json()))
        self.assertEqual(ts["after_attention"]["quotes"], len({l["qid"] for l in ts["after_attention"]["lines"]}))


if __name__ == "__main__":
    unittest.main()
