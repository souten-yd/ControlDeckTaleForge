"""Accuracy regression of the speaker-analysis pipeline.

Purpose: the pipeline (chunking, parsing, widening, the disguise stage with evidence checking, exchange tracking, ids, storage)
must not lose accuracy that the real model had in the evaluation. Target: the first 84 lines of 怪人二十面相 (Edogawa Ranpo,
public domain, Aozora Bunko) with hand-made gold; the model's answers are the recorded ones of the 2026-12-18 run
(Qwen4-35B-A3B, adopted flow), replayed through a fake AI. Basis: docs/06-audiobook-cv-studio.md §3, 評価 2026-12-18.
Not covered: prompt quality (needs the real model: docs/implementation-status.md).
"""
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import Settings
from backend.store import Store
from tests import speaker_replay as rp

TEXT = (rp.DATA / "nijumenso-excerpt.txt").read_bytes()


def accuracy(fx, lines, key="speaker"):
    gold_of = {c["name"]: c["gold"] for c in fx["cast"]}
    hit = n = 0
    for ln in lines:
        q = ln["qid"]
        name = (ln[key] or {}).get("name", "")
        name = gold_of.get(name, name)
        n += 1
        hit += name in fx["gold"][q] or (name == "台詞でない" and "NONE" in fx["gold"][q])
    return hit / n


class Replay(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.settings = Settings(data_dir=Path(self.tmp.name))
        self.fx = rp.load()
        self.ai, self.replay = rp.fake_ai(self.fx)
        self.app = create_app(self.settings, Store(self.settings.db_path), ai=self.ai)
        self.c = TestClient(self.app)
        r = self.c.put("/api/works/import", params={"name": "n.txt", "rights_confirmed": "true"}, content=TEXT)
        self.assertEqual(r.status_code, 201, r.text)
        self.wid = r.json()["id"]
        self.sv = self.app.state.speakers

    def tearDown(self):
        self.tmp.cleanup()

    def run_all(self, **cfg):
        r = self.c.post(f"/api/works/{self.wid}/speakers/analysis", json={"tracking": True, **cfg})
        self.assertEqual(r.status_code, 200, r.text)
        self.sv.wait(self.wid)
        st = self.c.get(f"/api/works/{self.wid}/speakers/analysis").json()
        self.assertEqual(st["state"], "succeeded", st)
        return st

    def lines(self):
        out = self.c.get(f"/api/works/{self.wid}/speakers/lines?limit=1000").json()["lines"]
        first = {}
        for ln in out:                      # one row per quote (a long quote has several pieces)
            first.setdefault(ln["qid"], ln)
        return list(first.values())

    def test_accuracy_does_not_drop(self):
        recorded = sum(
            {c["name"]: c["gold"] for c in self.fx["cast"]}.get(v["speaker"], v["speaker"]) in self.fx["gold"][q]
            for q, v in self.fx["recorded"].items()) / len(self.fx["recorded"])
        self.run_all()
        lines = self.lines()
        self.assertEqual(len(lines), 84)
        acc = accuracy(self.fx, lines)
        self.assertGreaterEqual(acc, recorded - 1e-9, f"replayed {acc:.3f} < recorded {recorded:.3f}")
        self.assertGreaterEqual(acc, 0.97)

    def test_disguise_is_read_by_the_true_person_with_evidence(self):
        self.run_all()
        by = {ln["qid"]: ln for ln in self.lines()}
        fake = [ln for ln in by.values() if ln["persona"]]
        self.assertTrue(fake)
        for ln in fake:
            self.assertEqual(ln["speaker"]["name"], "二十面相")
            self.assertEqual(ln["persona"]["name"], "壮一君")
            self.assertEqual(ln["voice_subject"], ln["speaker"]["id"])      # default policy: the true voice
            self.assertEqual(ln["reveal_utt"], by["q0077"]["utt_id"])
            self.assertTrue(ln["evidence"] and ln["evidence"][0]["pos"] > 0)
        # the lines of the real thief after the reveal are not disguised
        self.assertIsNone(by["q0078"]["persona"])

    def test_tracking_switch_changes_the_call_count(self):
        on = self.run_all()
        n_on = on["calls"]
        self.assertIn("T_track", on["per_stage"])
        self.c.post(f"/api/works/{self.wid}/speakers/analysis", json={"tracking": False, "fresh": True})
        self.sv.wait(self.wid)
        off = self.c.get(f"/api/works/{self.wid}/speakers/analysis").json()
        self.assertEqual(off["state"], "succeeded")
        self.assertNotIn("T_track", off["per_stage"])
        self.assertLess(off["calls"], n_on)

    def test_low_confidence_first_catches_recorded_errors(self):
        self.run_all()
        att = self.c.get(f"/api/works/{self.wid}/speakers/attention").json()
        confs = [ln["confidence"] for ln in att["lines"]]
        self.assertEqual(confs, sorted(confs))
        self.assertTrue(all(ln["needs_attention"] for ln in att["lines"]))
