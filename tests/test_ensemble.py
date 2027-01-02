"""Manual simultaneous lines, nearby casting and sample overlap. Fake Sonic and invented prose."""
import struct
import wave

from backend.generate import mix_voices
from tests.test_cv_studio import Base


class Ensemble(Base):
    def test_nearby_uncast_in_distance_order_then_assigned(self):
        w = self.book("港の朝\n架空 作者\n\n" + "「行こう」" * 10)
        self.person(w, "遠い", [0])
        first = self.person(w, "空", [2, 6])
        second = self.person(w, "澪", [4])
        uid = self.sv._doc(w)[1].quotes[7].utt_ids[0]

        def target():
            return next(p for p in self.sv.context(w, uid) if p.get("target"))

        self.assertEqual(target()["nearby_uncast"], [first, second])
        cv = self.designed(name="春")["id"]
        self.cv.assign(w, first, cv)
        self.assertEqual(target()["nearby_uncast"], [second])
        self.assertEqual(target()["nearby"], [cv])

    def test_nearby_and_generation(self):
        w = self.book("港の朝\n架空 作者\n\n「行こう」「うん」「せーの」「またね」")
        voices = [self.designed(name=n) for n in ("遥", "空", "澪")]
        ids = [v["id"] for v in voices]
        for i, index in enumerate((0, 1, 3)):
            self.cv.assign(w, self.person(w, voices[i]["name"], [index]), ids[i])
        uid = self.sv._doc(w)[1].quotes[2].utt_ids[0]
        q = self.sv._doc(w)[1].quotes[2]
        self.sv.repo.save_labels(w, [{"utt_id": uid, "qid": q.qid, "idx": q.idx,
                                     "speaker": "_multi", "source": "analysis", "conf": 1.0}])
        self.assertEqual(self.sv.attention(w)["lines"][0]["needs_attention"], "ensemble")
        self.assertEqual(self.sv.attention(w, limit=1)["ensembles"], 1)
        url = f"/api/works/{w}/speakers/lines/{uid}"
        pieces = self.ok(self.c.get(url + "/context"))["pieces"]
        self.assertEqual(next(p for p in pieces if p.get("target"))["nearby"], [ids[1], ids[2], ids[0]])
        for bad in (ids[:1], [ids[0]] * 2, [ids[0], "missing"]):
            self.assertEqual(self.c.put(url, json={"speaker": "_multi", "cv_ids": bad}).status_code, 422)
        result = self.ok(self.c.put(url, json={"speaker": "_multi", "cv_ids": ids}))
        self.assertEqual(set(result["line"]["cv_ids"]), set(ids))
        self.assertEqual(self.sv.attention(w)["quotes"], 0)
        self.assertEqual(self.sv.attention(w)["ensembles"], 0)
        self.assertIsNone(result["line"]["needs_attention"])
        self.assertEqual(self.c.delete("/api/cv/voices/" + ids[0]).status_code, 409)
        self.app.state.flow.start(w, {"from": "narration", "to": "narration", "options": {"batch_size": 2}})
        self.app.state.flow.wait(w)
        self.assertEqual(self.ws.detail(w)["state"], "done")
        self.assertTrue(all(len(b["body"]["items"]) <= 2 for b in self.batches()))
        sent = [i["input"]["voice_id"] for b in self.batches() for i in b["body"]["items"]
                if i["input"]["text"] == "せーの"]
        self.assertCountEqual(sent, [v["voice_id"] for v in voices])
        line = next(l for l in self.ws.script(w, 0)["lines"] if l["id"] == uid)
        self.assertCountEqual(line["voice"].split(" + "), ["遥", "空", "澪"])
        self.ws.set_narration(w, None, False)
        self.assertNotIn(uid, self.ws.gen_settings(w).voices)
        self.sv.revert(w, uid)
        self.assertFalse(self.sv.repo.ensembles(w))

    def test_pcm_starts_together_and_keeps_the_longest_tail(self):
        import io
        paths = []
        for i, samples in enumerate(([30000, -32000], [30000, 12000, 8000])):
            paths.append(self.settings.data_dir / f"{i}.wav")
            with wave.open(str(paths[-1]), "wb") as out:
                out.setparams((1, 2, 24000, 0, "NONE", ""))
                out.writeframes(struct.pack(f"<{len(samples)}h", *samples) + bytes(960))
        with wave.open(io.BytesIO(mix_voices(paths)), "rb") as clip:
            self.assertEqual(struct.unpack("<3h", clip.readframes(3)), (29200, -9733, 3893))

    def test_split_quote_only_cast_survives_reload_and_exports(self):
        import json
        import subprocess
        from backend.app import create_app
        from backend.store import Store

        w = self.book("夕日\n架空 作者\n\n「" + "海に向かって大きな声で一緒に叫ぼう。" * 16 + "」")
        ids = [self.designed(name=n)["id"] for n in ("青", "赤")]
        q = self.sv._doc(w)[1].quotes[0]
        self.assertGreater(len(q.utt_ids), 1)
        self.sv.correct(w, q.utt_ids[-1], speaker="_multi", cv_ids=ids)
        fresh = create_app(self.settings, Store(self.settings.db_path), self.fake).state
        self.assertEqual(set(fresh.cv.voice_map(w)), set(q.utt_ids))
        self.assertTrue(all(len(v) == 2 for v in fresh.cv.voice_map(w).values()))
        self.assertEqual(fresh.cv.cast_voices(w)["narrator_lines"], len(self.sv._state(w)[0]) - len(q.utt_ids))
        self.assertEqual([fresh.cv.get(i)["used_by"] for i in ids], [1, 1])
        ws = fresh.workspace
        fresh.flow.start(w, {"from": "narration", "to": "narration"})
        fresh.flow.wait(w)
        ws.start_m4b(w)
        ws.wait_m4b(w)
        path, _ = ws.m4b(w)
        result = subprocess.check_output(["ffprobe", "-v", "error", "-show_chapters", "-show_streams",
                                          "-of", "json", str(path)])
        meta = json.loads(result)
        self.assertEqual(len(meta["chapters"]), ws.detail(w)["chapters_total"])
        self.assertTrue(any(s["codec_name"] == "aac" and float(s["duration"]) > 0 for s in meta["streams"]))

    def test_joined_names_are_not_one_new_person(self):
        from backend.speakers.attrib import group_answer

        cast = [{"name": "遥", "aliases": ["ハル", "先生"]}, {"name": "澪", "aliases": ["先生"]}]
        for name in ("遥と澪", "ハル＆澪", "NEW:遥、澪"):
            self.assertEqual(group_answer(name, cast), "MULTI")
        for name in ("遥とハル", "先生と澪", "澪と誰か", "遥か澪"):
            self.assertEqual(group_answer(name, cast), name)
        self.assertEqual(group_answer("遥と澪", [*cast, {"name": "遥と澪"}]), "遥と澪")

    def test_merge_preserves_cast_and_mixed_audio_in_later_chapters(self):
        from tests.test_workspace import BOOK
        from backend.app import create_app
        from backend.store import Store

        w = self.book(BOOK)
        a, b = [self.designed(name=n) for n in ("杏", "澪")]
        self.cv.assign(w, self.person(w, "少女", [0, 1]), a["id"])
        uid = self.sv._doc(w)[1].quotes[2].utt_ids[0]
        self.sv.correct(w, uid, speaker="_multi", cv_ids=[a["id"], b["id"]])
        before = self.cv.voice_map(w)
        self.assertEqual(len(before), 3)
        self.app.state.flow.start(w, {"from": "narration", "to": "narration"})
        self.app.state.flow.wait(w)
        self.assertEqual(self.ws.detail(w)["state"], "done")
        self.fake.calls.clear()
        self.ws.merge_chapter(w, 1)
        self.assertEqual(self.cv.voice_map(w), before)
        self.assertEqual([l["chapter"] for l in self.sv.lines(w)["lines"]], [0, 0, 1])
        self.ws.merge_chapter(w, 1)
        fresh = create_app(self.settings, Store(self.settings.db_path), self.fake).state
        self.assertEqual(fresh.cv.voice_map(w), before)
        self.assertEqual(fresh.speakers.chapter_names(w, 0)[uid], "大勢")
        fresh.flow.start(w, {"from": "narration", "to": "narration"})
        fresh.flow.wait(w)
        self.assertEqual(fresh.workspace.detail(w)["state"], "done")
        self.assertEqual(self.batches(), [])
        rows = fresh.workspace.script(w, 0)["lines"]
        self.assertEqual([l["id"] for l in rows if l["ensemble"]], [uid])
