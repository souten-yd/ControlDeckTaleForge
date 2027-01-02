"""CV studio (TF3-3): make a voice -> listen -> keep it on a shelf -> cast it to a character -> the next volume gets it.

Purpose: the whole path works over HTTP with the Host and SonicForge replaced by fakes, and the rules hold:
a recording is refused without the rights check; every delegated call is local_only (a Host that does not confirm it
fails the draft); the cast is keyed by series + character name (not by the text revision), so another volume of the
series is cast without asking; changing a cast says how many lines are read again and only those are sent again.
Evaluation: FakeSonicForge (shapes of SonicForge 0.15.0 voice-cast / voice-create / voice-list) and a recording fake
Host (httpx.MockTransport). Target: backend/cv/, backend/generate.py (voice per utterance), backend/workspace.py.
Basis: docs/06 §4, docs/04 "画面 D", AGENTS "境界・安全". NOT covered: a real Host, a real SonicForge voice, a real
recording from a phone (see docs/implementation-status). Fixture text is self-written.
"""
import io
import json
import math
import struct
import tempfile
import time
import unittest
import wave
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import Settings
from backend.delegation import FakeSonicForge
from backend.store import Store
from tests import flow_help

BOOK1 = """灯台の一巻
架空 作者

第一章　朝［＃「第一章　朝」は中見出し］

　灯台守の朝は早い。
「おはよう、父さん」と汐里は言った。
　父は笑った。
「よく眠れたか」
　海は静かだった。
「うん、とても」
"""
BOOK2 = """灯台の二巻
架空 作者

第一章　嵐［＃「第一章　嵐」は中見出し］

　風が強くなった。
「窓を閉めて」と汐里は叫んだ。
　父はうなずいた。
「わかった」
"""
BASE = "/api/v1/addon-runtime/tale-forge"


def wav(seconds=3.0, rate=16000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", int(3000 * math.sin(i / 20))) for i in range(int(rate * seconds))))
    return buf.getvalue()


class Base(unittest.TestCase):
    fake_mode = True

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.settings = Settings(data_dir=Path(self.tmp.name), fake_sonic=self.fake_mode,
                                 host_url="" if self.fake_mode else "http://host.test", narrator_voice_id="voice:narrator")
        self.fake = FakeSonicForge()
        self.app = create_app(self.settings, Store(self.settings.db_path), self.fake if self.fake_mode else None)
        self.cv, self.ws, self.sv = self.app.state.cv, self.app.state.workspace, self.app.state.speakers
        self.c = TestClient(self.app)

    def ok(self, r, status=200):
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    def code(self, r, status, code):
        self.assertEqual((r.status_code, r.json()["detail"]["code"]), (status, code), r.text)

    def draft(self, **body):
        d = self.ok(self.c.post("/api/cv/drafts", json=body), 201)
        self.cv.wait(d["id"])
        return self.ok(self.c.get(f"/api/cv/drafts/{d['id']}"))

    def designed(self, caption="30歳の女性。落ち着いた低めの声。", **save):
        d = self.draft(method="description", description=caption)
        self.assertEqual(d["state"], "ready", d)
        return self.ok(self.c.post(f"/api/cv/drafts/{d['id']}/save", json={"name": "声", **save}), 201)

    def book(self, text=BOOK1):
        return self.ok(self.c.put("/api/works/import", params={"name": "b.txt", "rights_confirmed": "true"}, content=text.encode()), 201)["id"]

    def person(self, wid, name, quote_indexes):
        """A character with the given quotes (1 quote = 1 bracket), decided by hand: no model is needed."""
        cid = self.ok(self.c.post(f"/api/works/{wid}/speakers/characters", json={"name": name}), 201)["id"]
        quotes = self.sv._doc(wid)[1].quotes
        for i in quote_indexes:
            self.ok(self.c.put(f"/api/works/{wid}/speakers/lines/{quotes[i].utt_ids[0]}", json={"speaker": cid}))
        return cid

    def series(self, wid, title="灯台"):
        sid = self.ok(self.c.post("/api/series", json={"title": title}), 201)["id"]
        self.ok(self.c.put(f"/api/works/{wid}/series", json={"series_id": sid}))
        return sid

    def batches(self):
        return [c for c in self.fake.calls if c["contribution"] == "sonic.generate.batch"]


def profile_answer(**changes):
    return json.dumps({"age": "二十七歳", "gender": "女性", "tone": "澄んだ透明感のある声",
                       "pace": "軽快に話す", "style": "親しみやすい話し方", **changes}, ensure_ascii=False)


class Making(Base):
    def test_profile_rejects_unverified_traits_and_does_not_invent_age_or_gender(self):
        from backend.speakers.ai import FakeAI
        from backend.cv.profile import propose
        ai = FakeAI(lambda *_: profile_answer())
        for before in ("船が着いた。", "二十七歳の頃の話だ。", "二十七歳の頃から三十歳まで。"):
            result = propose(ai, "葵", [{"章": 1, "通番": 1, "前": before, "台詞": "はい", "後": ""}])
            self.assertNotIn("age", result)
            self.assertNotIn("gender", result)
        with self.assertRaises(ValueError):
            propose(FakeAI(lambda *_: profile_answer(style="無関係な指示")), "葵", [])

    def test_casting_is_separate_and_does_not_reuse_a_daughters_or_past_age(self):
        from backend.speakers.ai import FakeAI
        from backend.cv.profile import propose
        ai = FakeAI(lambda *_: profile_answer(voice_age=27, voice_gender="男性"))
        def sample(before):
            return {"章": 1, "通番": 1, "前": before, "台詞": "出発しましょう", "後": ""}
        for before in ("葵は二十七歳の頃を思い出した。", "娘の美葵は二十七歳だ。", "葵は二十七歳ではない。"):
            result = propose(ai, "葵", [sample(before)])
            self.assertNotIn("age", result)
            self.assertEqual(result["casting"], {"gender": "male"})
        conflict = propose(ai, "葵", [sample("葵は二十七歳だ。"), sample("葵は三十歳です。")])
        self.assertNotIn("age", conflict)
        self.assertEqual(propose(ai, "葵", [sample("")])["casting"], {"age": 27, "gender": "male"})
        explicit = propose(ai, "葵", [sample("二十七歳の女性、葵は立った。")])
        self.assertEqual(explicit["gender"], "female")
        self.assertNotIn("casting", explicit)

    def test_profile_context_stops_at_chapter_and_shared_name_is_not_identity(self):
        from backend.cv.profile import material, _evidence
        wid = self.book("灯り\n架空 作者\n\n第一章　春［＃「第一章　春」は中見出し］\n"
                        "二十七歳の女性、葵が言った。「またね」春の桜。\n"
                        "第二章　秋［＃「第二章　秋」は中見出し］\n秋の紅葉。「私は三十歳です」")
        cid = self.person(wid, "葵", [0, 1])
        name, samples = material(self.sv, wid, cid)
        a, b = samples
        self.assertNotEqual(a["章"], b["章"])
        self.assertIn("春の桜", a["後"])
        self.assertNotIn("秋の紅葉", a["後"])
        self.assertNotIn("春の桜", b["前"])
        self.assertIn("秋の紅葉", b["前"])
        self.assertIn("女性", _evidence(name, samples)["gender"])
        self.sv.create_character(wid, "青木", aliases=["葵"])
        name, samples = material(self.sv, wid, cid)
        evidence = _evidence(name, samples)
        self.assertFalse(evidence["gender"])
        self.assertEqual(list(evidence["age"]), ["三十歳"])

    def test_profile_skips_conflicting_attribution_but_respects_manual_and_persona(self):
        from backend.cv.profile import material
        from types import SimpleNamespace
        wid = self.book("旅\n架空 作者\n\n「おはよう」と先生が言った。\n「さようなら」")
        cid = self.person(wid, "葵", [0, 1])
        other = self.sv.create_character(wid, "青木", aliases=["先生"])["id"]
        state = self.sv._state(wid)
        snapshot = SimpleNamespace(_state=lambda _: state)
        def selected():
            return [s["通番"] for s in material(snapshot, wid, cid)[1]]
        self.assertEqual(selected(), [1, 2])
        row = next(r for r in state[3] if r["qid"] == state[1].quotes[0].qid)
        row.update(human=False, attention=None)
        self.assertEqual(selected(), [2])
        row["persona"] = other
        self.assertEqual(selected(), [1, 2])
        row["persona"] = None
        state[2][cid]["aliases"] = ["先生"]
        self.assertEqual(selected(), [1, 2])

    def test_profile_refuses_missing_context_and_no_reliable_speech(self):
        self.code(self.c.post("/api/cv/drafts", json={"method": "description", "suggest": True}), 422, "invalid_request")
        work = self.book()
        cid = self.person(work, "聞き手", [])
        d = self.draft(method="description", suggest=True, context={"for_person": {"id": cid, "work_id": work}})
        self.assertEqual(d["error"]["code"], "profile_no_lines")
        self.assertFalse(self.fake.calls)


    def test_voice_direction_uses_distinct_trusted_quotes_and_never_copies_text(self):
        from backend.cv.direction import directions
        sample = [("c1", str(i), "秘密です！", True) for i in range(4)]
        sample += [("c2", "1", "秘密です！", True)] * 5 + [("c2", str(i), "未確認", False) for i in range(8)]
        advice, _ = directions((*row, 0) for row in sample)
        self.assertEqual(set(advice), {"c1"})
        self.assertEqual(advice["c1"]["quotes"], 4)
        self.assertIn("丁寧", advice["c1"]["caption"])
        self.assertNotIn("秘密", advice["c1"]["caption"])

    def test_matching_directions_diverge_only_across_reliable_adjacent_turns(self):
        from backend.cv.direction import directions
        rows = [(person, str(i), "架空の台詞。", True, 1) for i, person in enumerate("abababab")]
        rows += [("c", str(i), "架空の台詞。", True, 2) for i in range(4)]
        rows += [("b", "x", "前", True, 2), ("b", "x", "後", False, 2), ("a", "y", "声", True, 2)]
        rows += [("a", "z", "前", True, 2), ("b", "z", "後", True, 2)]
        advice, pairs = directions(rows)
        self.assertEqual(pairs, {("a", "b"): 7})
        self.assertEqual(advice["a"], dict(caption=advice["c"]["caption"], quotes=5))
        self.assertEqual(advice["b"]["quotes"], 4)
        self.assertNotEqual(advice["a"]["caption"], advice["b"]["caption"])
        self.assertEqual(directions(rows), (advice, pairs))

    def test_save_narrator_from_studio_without_browser_followup(self):
        work = self.book()
        for target in ("default", work):
            d = self.draft(method="description", description="34歳の男性。深い低い声。", context={"narrator": target})
            self.assertEqual(d["context"]["narrator"], target)
            path = f"/api/cv/drafts/{d['id']}/save"
            other = work if target == "default" else "default"
            self.code(self.c.post(path, json={"name": "語り", "narrator": other}), 422, "invalid_request")
            saved = self.ok(self.c.post(path, json={"name": "語り", "narrator": target}), 201)
            self.assertEqual(self.ok(self.c.get("/api/works/" + work))["voice_id"], saved["voice_id"])
            self.assertEqual(self.ws.work_prefs(work)["voice_id"], saved["voice_id"] if target == work else "")

    def test_fake_offers_every_way_and_says_it_is_fake(self):
        caps = self.ok(self.c.get("/api/cv/capabilities"))
        self.assertTrue(caps["fake"])
        self.assertEqual({k: v["available"] for k, v in caps["methods"].items()},
                         {"description": True, "reference": True, "existing": True})

    def test_description_to_candidates_to_a_saved_voice_on_a_series_shelf(self):
        sid = self.ok(self.c.post("/api/series", json={"title": "灯台"}), 201)["id"]
        d = self.draft(method="description", description="30歳の女性。落ち着いた低めの声。", candidates=3)
        self.assertEqual((d["state"], len(d["candidates"])), ("ready", 3))
        self.assertEqual([c["recommended"] for c in d["candidates"]], [True, False, False])   # SonicForge's own choice
        a = self.c.get(f"/api/cv/drafts/{d['id']}/candidates/2/audio")
        self.assertEqual((a.status_code, a.content[:4]), (200, b"RIFF"))
        design = self.fake.calls[0]
        self.assertEqual((design["kind"], design["contribution"], design["body"]["stage"], design["local_only"]),
                         ("workflow_executors", "sonic.voice.cast", "design", True))
        self.assertEqual(self.ok(self.c.get("/api/cv/voices"))["voices"], [])                  # nothing is kept before saving
        cv = self.ok(self.c.post(f"/api/cv/drafts/{d['id']}/save",
                                 json={"name": "汐里の声", "shelf": "series", "series_id": sid, "candidate": 2}), 201)
        preset = self.fake.calls[-1]["body"]
        self.assertEqual((preset["stage"], preset["asset_id"], preset["voice_name"]),
                         ("preset", d["candidates"][1]["asset_id"], "汐里の声"))
        self.assertTrue(cv["voice_id"].startswith("voice:"))
        self.assertEqual((cv["shelf"], cv["series_id"], cv["rev"], cv["method"], cv["rights_basis"], cv["fake"], cv["has_sample"]),
                         ("series", sid, 1, "description", "designed", True, True))
        self.assertEqual(self.c.get(f"/api/cv/voices/{cv['id']}/sample").content[:4], b"RIFF")
        done = self.ok(self.c.get(f"/api/cv/drafts/{d['id']}"))                                # the draft ends as `saved`, naming the CV
        self.assertEqual((done["state"], done["cv_id"]), ("saved", cv["id"]))
        self.assertEqual(self.ok(self.c.get("/api/cv/drafts"))["drafts"], [])
        listed = self.ok(self.c.get("/api/cv/voices"))
        self.assertEqual(([v["id"] for v in listed["voices"]], [s["id"] for s in listed["series"]]), ([cv["id"]], [sid]))

    def test_design_seeds_follow_the_book_and_role_without_using_the_display_name(self):
        def candidates(context, variation=0):
            draft = self.draft(method="description", description="落ち着いた自然な声。", candidates=6,
                               context=context, variation=variation)
            seeds = [item["seed"] for item in draft["candidates"]]
            design = self.fake.calls[-1]["body"]
            self.assertEqual(design["seeds"], seeds)
            self.assertNotIn("private-role", json.dumps(design))
            self.assertEqual(len(set(seeds)), 6)
            self.assertTrue(all(0 <= seed < 2**31 for seed in seeds))
            return seeds

        person = {"work_id": "first", "id": "private-role", "name": "あかり"}
        base = candidates({"for_person": person})
        self.assertEqual(base, candidates({"for_person": dict(person, name="灯")}))
        for other in (dict(person, id="another"), dict(person, work_id="second")):
            self.assertTrue(set(base).isdisjoint(candidates({"for_person": other})))
        self.assertTrue(set(base).isdisjoint(candidates({"for_person": person}, 9999)))
        self.assertTrue(set(base).isdisjoint(candidates({}, 9999)))
        self.assertEqual(candidates({"narrator": "default"}), [1101, 2202, 3303, 4404, 5505, 6606])

    def test_pipe_wav_duration_and_existing_drafts(self):
        from backend.cv.service import _seconds
        from backend import generate
        data = bytearray(wav(6.76, rate=48000))
        data[4:8] = data[40:44] = b"\xff" * 4
        self.assertEqual(_seconds(data), 6.76)
        with self.assertRaises(ValueError):
            generate._check_wav(data[:44])
        d = self.draft(method="description", description="自然な声。", candidates=1)
        candidate = self.cv.candidate_audio(d["id"], 1)
        candidate.write_bytes(data)
        d["candidates"][0]["seconds"] = 44739.24
        self.cv._patch_draft(d["id"], only_running=False, candidates=d["candidates"])
        for row in (self.cv.get_draft(d["id"]), self.cv.drafts()[0]):
            self.assertEqual(row["candidates"][0]["seconds"], 6.76)
        self.assertEqual(candidate.read_bytes(), data)
        params = {"rights_basis": "licensed", "rights_confirmed": "true"}
        upload = self.ok(self.c.put("/api/cv/reference", params=params, content=bytes(data)), 201)
        self.assertEqual(upload["seconds"], 6.76)

    def test_other_candidates_use_other_seeds_and_a_failed_design_is_named(self):
        a = self.draft(method="description", description="40歳の男性。")
        b = self.draft(method="description", description="40歳の男性。", variation=1)
        self.assertNotEqual([c["seed"] for c in a["candidates"]], [c["seed"] for c in b["candidates"]])
        self.fake.fail_marker = "だめ"
        f = self.draft(method="description", description="だめな50歳の男性。")
        self.assertEqual((f["state"], f["error"]["code"]), ("failed", "voice_design_failed"))
        self.code(self.c.post(f"/api/cv/drafts/{f['id']}/save", json={"name": "x"}), 409, "draft_not_ready")

    def test_bad_requests_are_refused_with_a_code(self):
        self.code(self.c.post("/api/cv/drafts", json={"method": "description"}), 422, "description_required")
        self.code(self.c.post("/api/cv/drafts", json={"method": "description", "description": "a calm low voice"}), 422, "japanese_required")
        self.code(self.c.post("/api/cv/drafts", json={"method": "magic"}), 422, "invalid_request")
        d = self.draft(method="description", description="30歳の女性。")
        self.code(self.c.post(f"/api/cv/drafts/{d['id']}/save", json={"name": ""}), 422, "name_required")
        self.code(self.c.post(f"/api/cv/drafts/{d['id']}/save", json={"name": "x", "shelf": "series", "series_id": "nope"}), 404, "unknown_series")

    def test_rename_move_and_delete(self):
        cv = self.designed()
        sid = self.ok(self.c.post("/api/series", json={"title": "灯台"}), 201)["id"]
        moved = self.ok(self.c.put(f"/api/cv/voices/{cv['id']}", json={"name": "語り", "shelf": "series", "series_id": sid, "note": "低め"}))
        self.assertEqual((moved["name"], moved["shelf"], moved["series_id"], moved["note"]), ("語り", "series", sid, "低め"))
        self.assertEqual(self.ok(self.c.delete(f"/api/cv/voices/{cv['id']}", params={"dry_run": "true"}))["applied"], False)
        self.ok(self.c.get(f"/api/cv/voices/{cv['id']}"))
        self.ok(self.c.delete(f"/api/cv/voices/{cv['id']}"))
        self.code(self.c.get(f"/api/cv/voices/{cv['id']}"), 404, "unknown_cv")
        self.assertFalse((self.settings.data_dir / "cv" / "voices" / cv["id"]).exists())

    def test_a_saved_voice_can_be_heard_with_a_typed_line_and_read_as_narrator(self):
        cv = self.designed()
        self.code(self.c.get(f"/api/cv/voices/{cv['id']}/preview"), 404, "not_found")
        self.ok(self.c.post(f"/api/cv/voices/{cv['id']}/preview", json={"text": "試しに読みます。"}))
        self.assertEqual(self.c.get(f"/api/cv/voices/{cv['id']}/preview").content[:4], b"RIFF")
        item = self.batches()[-1]["body"]["items"][0]["input"]
        self.assertEqual((item["voice_id"], item["text"]), (cv["voice_id"], "試しに読みます。"))
        # "called up elsewhere": the saved voice is one of the narrator's choices
        self.assertIn(cv["voice_id"], [v["id"] for v in self.ok(self.c.get("/api/voices"))["voices"]])

    def test_an_existing_sonicforge_voice_goes_on_the_library_shelf(self):
        have = self.fake._voice("既にある声", "design", description="20歳の女性。")
        listed = self.ok(self.c.get("/api/cv/sonic-voices"))["voices"]
        self.assertEqual([(v["voice_id"], v["name"], v["on_shelf"]) for v in listed], [(have["voice_id"], "既にある声", False)])
        d = self.draft(method="existing", base_voice_id=have["voice_id"])
        self.assertEqual((d["state"], len(d["candidates"])), ("ready", 1))
        cv = self.ok(self.c.post(f"/api/cv/drafts/{d['id']}/save", json={"name": "借りた声"}), 201)
        self.assertEqual((cv["voice_id"], cv["shelf"], cv["method"]), (have["voice_id"], "library", "existing"))
        self.assertTrue(self.ok(self.c.get("/api/cv/sonic-voices"))["voices"][0]["on_shelf"])

    def test_remaking_a_cv_keeps_its_id_and_raises_its_rev(self):
        cv = self.designed()
        d = self.draft(method="description", description="30歳の女性。少し明るい声。")
        again = self.ok(self.c.post(f"/api/cv/drafts/{d['id']}/save", json={"replace": cv["id"]}), 201)
        self.assertEqual((again["id"], again["rev"], again["name"]), (cv["id"], 2, cv["name"]))
        self.assertNotEqual(again["voice_id"], cv["voice_id"])

    def test_cancel_keeps_nothing(self):
        d = self.draft(method="description", description="30歳の女性。")
        self.ok(self.c.delete(f"/api/cv/drafts/{d['id']}"))
        self.assertFalse((self.settings.data_dir / "cv" / "drafts" / d["id"]).exists())

    def test_a_draft_left_running_by_a_restart_is_failed_not_stuck(self):
        d = self.draft(method="description", description="30歳の女性。")
        self.cv._patch_draft(d["id"], only_running=False, state="running")
        app = create_app(self.settings, Store(self.settings.db_path), self.fake)
        got = TestClient(app).get(f"/api/cv/drafts/{d['id']}").json()
        self.assertEqual((got["state"], got["error"]["code"]), ("failed", "interrupted"))


class Rights(Base):
    def ref(self, **params):
        return self.c.put("/api/cv/reference", params=params, content=wav())

    def test_a_recording_is_refused_without_the_rights_check(self):
        self.code(self.ref(rights_basis="own_voice"), 422, "voice_rights_required")
        self.code(self.ref(rights_basis="own_voice", rights_confirmed="false"), 422, "voice_rights_required")
        self.code(self.ref(rights_basis="somebody_famous", rights_confirmed="true"), 422, "voice_rights_required")
        self.assertFalse((self.settings.data_dir / "cv" / "uploads").exists())                 # nothing was kept
        up = self.ok(self.ref(rights_basis="own_voice", rights_confirmed="true"), 201)
        self.code(self.c.post("/api/cv/drafts", json={"method": "reference", "upload_id": up["upload_id"]}), 422, "voice_rights_required")
        self.code(self.c.post("/api/cv/drafts", json={"method": "reference", "upload_id": "0" * 32, "rights_confirmed": True}), 404, "unknown_reference")
        self.assertEqual(self.fake.calls, [])                                                   # SonicForge was never asked

    def test_too_short_too_long_and_unreadable_recordings(self):
        p = {"rights_basis": "licensed", "rights_confirmed": "true"}
        self.code(self.c.put("/api/cv/reference", params=p, content=wav(0.5)), 422, "reference_too_short")
        self.code(self.c.put("/api/cv/reference", params=p, content=wav(61)), 422, "reference_too_long")
        self.code(self.c.put("/api/cv/reference", params=p, content=b"not audio at all"), 422, "reference_unreadable")

    def test_reference_with_rights_becomes_a_voice_and_the_recording_is_not_kept(self):
        up = self.ok(self.ref(rights_basis="licensed", rights_confirmed="true"), 201)
        self.assertEqual((up["seconds"], up["rights_basis"]), (3.0, "licensed"))
        d = self.draft(method="reference", upload_id=up["upload_id"], rights_confirmed=True, name="許諾の声")
        self.assertEqual(d["state"], "ready", d)
        create = next(c for c in self.fake.calls if c["contribution"] == "sonic.voice.create")
        self.assertEqual((create["kind"], create["body"]["method"], create["body"]["rights_confirmed"], create["local_only"]),
                         ("agent_tools", "clone", True, True))
        self.assertIn(create["body"]["reference_grant"], create["grant_ids"])                  # the recording travels as a grant only
        cv = self.ok(self.c.post(f"/api/cv/drafts/{d['id']}/save", json={"name": "許諾の声"}), 201)
        self.assertEqual((cv["method"], cv["rights_basis"], cv["rights_confirmed"]), ("reference", "licensed", True))
        self.assertEqual(list((self.settings.data_dir / "cv" / "uploads").iterdir()), [])
        self.assertNotIn(b"reference_grant", json.dumps(cv).encode())


class FakeHost:
    """ControlDeck's runtime routes, with SonicForge behind the delegation answered by FakeSonicForge."""

    def __init__(self, *, confirm_local_only=True, staging=True, stage_status=201):
        """`staging=False`: a ControlDeck older than the job staging route (the path does not exist: 404)."""
        self.sonic = FakeSonicForge()
        self.confirm, self.jobs, self.finished, self.payloads = confirm_local_only, [], [], []
        self.staging, self.stage_status = staging, stage_status
        self.staged: dict[str, dict] = {}      # grant id -> {job, auth, type, head}
        self.unstaged: list[str] = []
        self.probes = 0
        self.requests: list[tuple[str, str]] = []

    def __call__(self, r: httpx.Request) -> httpx.Response:
        path = r.url.path
        assert r.headers["x-control-deck-addon-id"] == "tale-forge"
        self.requests.append((r.method, path))
        if "/staged" in path:
            if not self.staging:
                return httpx.Response(404, json={"detail": "Not Found"})
            job = path.split("/jobs/")[1].split("/")[0]
            if job == "probe":                       # asked without a Job: the route exists, the made-up job is refused
                self.probes += 1
                return httpx.Response(403, json={"detail": "預けられるのは、その Job の資格を持つ Add-on 本人だけです"})
            if r.method == "DELETE":
                self.unstaged.append(path.rsplit("/", 1)[1])
                return httpx.Response(200, json={"deleted": True})
            if self.stage_status != 201:
                return httpx.Response(self.stage_status, json={"detail": "refused"})
            grant = f"grant:staged-{len(self.staged) + 1}"
            self.staged[grant] = {"job": job, "auth": r.headers["authorization"], "type": r.headers["content-type"], "head": r.content[:4]}
            return httpx.Response(201, json={"grant_id": grant, "kind": "read", "name": "staged.wav", "size": len(r.content),
                                             "expires_at": time.time() + 1800})
        if path == f"{BASE}/jobs" and r.method == "POST":
            body = json.loads(r.content)
            self.jobs.append(body)
            return httpx.Response(201, json={"created": True, "job": {"id": f"job-{len(self.jobs)}"}, "access_token": "tok",
                                             "expires_at": int(time.time()) + 3600})
        if r.method == "PATCH":
            body = json.loads(r.content)
            if body.get("status"):
                self.finished.append(body["status"])
            return httpx.Response(200, json={})
        if path.endswith("/control"):
            return httpx.Response(200, json={"cancel_requested": False})
        if "/delegate/sonic-forge/assets/" in path:
            return httpx.Response(200, content=wav(1.0, 24000))
        if "/delegate/sonic-forge/" in path:
            kind, contribution = path.split("/delegate/sonic-forge/")[1].split("/")
            body = json.loads(r.content)
            self.payloads.append((contribution, body))
            # like the Host: each listed grant becomes a copy for the target, and the caller's id inside the input
            # is replaced by that copy (the caller never learns it)
            swaps = {g: g.replace("grant:", "grant:copy-of-") for g in body.get("grant_ids", ())}
            if any(g not in self.staged or self.staged[g]["job"] != body["job_id"] for g in swaps):
                return httpx.Response(403, json={"detail": {"code": "delegation_grant_denied", "message": "no"}})
            given = {k: swaps.get(v, v) if isinstance(v, str) else v for k, v in body["input"].items()}
            out = self.sonic.call("sonic-forge", kind, contribution, given, job_id=body["job_id"],
                                  grant_ids=tuple(swaps.values()))
            return httpx.Response(200, json={"result": out, "delegation": {"local_only": True} if self.confirm else {}})
        return httpx.Response(404, json={"detail": {"code": "unexpected", "message": "?"}})


class RealHostPath(Base):
    fake_mode = False
    HEAD = {"authorization": "Bearer incoming", "x-control-deck-addon-id": "tale-forge"}

    def host(self, **kw):
        self.h = FakeHost(**kw)
        self.cv._host_transport = httpx.MockTransport(self.h)
        return self.h

    def start(self, **body):
        d = self.ok(self.c.post("/api/cv/drafts", json=body, headers=self.HEAD), 201)
        self.cv.wait(d["id"])
        return self.ok(self.c.get(f"/api/cv/drafts/{d['id']}"))

    def test_profile_uses_job_local_mistral_and_requires_evidence_without_registering_a_voice(self):
        h = self.host()
        wid = self.book("灯り\n架空 作者\n\n二十七歳の女性、葵が言った。「さあ、行こう」\n「他人の台詞」")
        cid = self.person(wid, "葵", [0])
        ctx = {"for_person": {"work_id": wid, "id": cid, "name": "別の名前"}}
        seen = []
        def answer(req):
            if not req.url.path.endswith("/ai/complete"):
                return h(req)
            seen.append((req.headers["authorization"], json.loads(req.content)))
            return httpx.Response(200, json={"content": profile_answer(), "execution_policy": "local_only",
                                             "provenance": {"model": "mistral-5-nano"}})
        self.cv._host_transport = httpx.MockTransport(answer)
        d = self.start(method="description", suggest=True, context=ctx)
        self.assertEqual(d["state"], "suggested", d)
        self.assertEqual(len(seen), 1)
        auth, body = seen[0]
        self.assertNotEqual(auth, self.HEAD["authorization"])
        self.assertTrue(body["local_only"] and body["require_provenance"])
        self.assertEqual(body["model"], "mistral-5-nano")
        prompt = body["messages"][1]["content"]
        self.assertIn("葵", prompt)
        self.assertNotIn("他人の台詞", prompt)
        self.assertNotIn("別の名前", prompt)
        self.assertEqual((d["profile"]["age"], d["profile"]["gender"]), (27, "female"))
        self.assertNotIn("行こう", json.dumps(d, ensure_ascii=False))
        self.assertEqual(self.cv.drafts()[0]["profile"], d["profile"])
        self.assertEqual(self.cv.activity_items()[0]["state"], "waiting_choice")
        self.assertFalse(h.sonic.calls)
        self.code(self.c.post("/api/cv/drafts/" + d["id"] + "/save", json={"name": "声"}), 409, "draft_not_ready")

    def test_description_through_the_host_is_local_only_end_to_end(self):
        h = self.host()
        d = self.start(method="description", description="30歳の女性。落ち着いた声。", candidates=2)
        self.assertEqual((d["state"], len(d["candidates"])), ("ready", 2), d)
        cv = self.ok(self.c.post(f"/api/cv/drafts/{d['id']}/save", json={"name": "声"}, headers=self.HEAD), 201)
        self.assertTrue(cv["voice_id"].startswith("voice:"))
        self.assertFalse(cv["fake"])
        self.assertEqual([j["local_only"] for j in h.jobs], [True, True])                      # one Host Job to design, one to register
        self.assertEqual([(c, p["local_only"]) for c, p in h.payloads], [("sonic.voice.cast", True)] * 2)
        self.assertEqual(h.finished, ["succeeded", "succeeded"])

    def test_a_host_that_does_not_confirm_local_only_fails_the_draft(self):
        self.host(confirm_local_only=False)
        d = self.start(method="description", description="30歳の女性。")
        self.assertEqual((d["state"], d["error"]["code"], d["candidates"]), ("failed", "local_only_not_confirmed", []))
        self.assertEqual(self.h.finished, ["failed"])

    def upload(self):
        return self.ok(self.c.put("/api/cv/reference", params={"rights_basis": "own_voice", "rights_confirmed": "true"}, content=wav()), 201)

    def test_reference_is_staged_delegated_with_its_grant_and_becomes_a_voice(self):
        h = self.host()
        caps = self.ok(self.c.get("/api/cv/capabilities", headers=self.HEAD))["methods"]
        self.assertEqual(caps["reference"], {"available": True, "reason": None})
        self.assertEqual(h.probes, 1)
        up = self.upload()
        d = self.start(method="reference", upload_id=up["upload_id"], rights_confirmed=True, name="自分の声")
        self.assertEqual((d["state"], len(d["candidates"])), ("ready", 1), d)
        (grant, kept), = h.staged.items()
        self.assertEqual((kept["job"], kept["auth"], kept["type"], kept["head"]), ("job-1", "Bearer tok", "audio/wav", b"RIFF"))
        contribution, body = next(p for p in h.payloads if p[0] == "sonic.voice.create")
        self.assertEqual((body["job_id"], body["grant_ids"], body["input"]["reference_grant"], body["local_only"]),
                         ("job-1", [grant], grant, True))
        self.assertEqual((body["input"]["method"], body["input"]["rights_confirmed"], body["input"]["name"]), ("clone", True, "自分の声"))
        got = h.sonic.calls[0]                                   # SonicForge saw the Host's copy, not TaleForge's id
        self.assertEqual((got["body"]["reference_grant"], got["grant_ids"]), (grant.replace("grant:", "grant:copy-of-"),) * 1 + ((grant.replace("grant:", "grant:copy-of-"),),))
        self.assertEqual(h.unstaged, [grant])                    # removed as soon as the voice exists
        order = [p for _m, p in h.requests]
        self.assertLess(order.index(f"{BASE}/jobs/job-1/staged"), order.index(f"{BASE}/delegate/sonic-forge/agent_tools/sonic.voice.create"))
        cv = self.ok(self.c.post(f"/api/cv/drafts/{d['id']}/save", json={"name": "自分の声"}, headers=self.HEAD), 201)
        self.assertEqual((cv["method"], cv["rights_basis"], cv["rights_confirmed"], cv["fake"]), ("reference", "own_voice", True, False))
        self.assertTrue(cv["voice_id"].startswith("voice:"))
        self.assertEqual([j["local_only"] for j in h.jobs], [True])
        self.assertEqual(list((self.settings.data_dir / "cv" / "uploads").iterdir()), [])

    def test_without_the_rights_check_nothing_reaches_the_host(self):
        h = self.host()
        self.code(self.c.put("/api/cv/reference", params={"rights_basis": "own_voice"}, content=wav(), headers=self.HEAD), 422, "voice_rights_required")
        up = self.upload()
        self.code(self.c.post("/api/cv/drafts", json={"method": "reference", "upload_id": up["upload_id"]}, headers=self.HEAD), 422, "voice_rights_required")
        self.assertEqual([p for _m, p in h.requests if "/staged" in p or p.endswith("/jobs") or "/delegate/" in p], [])

    def test_an_older_host_without_staging_names_the_reason_and_opens_no_job(self):
        h = self.host(staging=False)
        caps = self.ok(self.c.get("/api/cv/capabilities", headers=self.HEAD))["methods"]
        self.assertEqual((caps["description"]["available"], caps["reference"]), (True, {"available": False, "reason": "reference_route_missing"}))
        up = self.upload()
        self.code(self.c.post("/api/cv/drafts", json={"method": "reference", "upload_id": up["upload_id"], "rights_confirmed": True},
                              headers=self.HEAD), 409, "reference_route_missing")
        self.assertEqual(h.jobs, [])
        # the answer is remembered: a request without the Host token says the same
        self.assertFalse(self.ok(self.c.get("/api/cv/capabilities"))["methods"]["reference"]["available"])

    def test_a_404_met_inside_the_job_fails_the_draft_and_is_remembered(self):
        h = self.host()
        self.ok(self.c.get("/api/cv/capabilities", headers=self.HEAD))      # the Host has the route now…
        h.staging = False                                                    # …and is rolled back to an older one
        d = self.start(method="reference", upload_id=self.upload()["upload_id"], rights_confirmed=True)
        self.assertEqual((d["state"], d["error"]["code"]), ("failed", "reference_route_missing"))
        self.assertEqual((h.finished, [c for c, _b in h.payloads]), (["failed"], []))
        self.assertEqual(self.ok(self.c.get("/api/cv/capabilities"))["methods"]["reference"],
                         {"available": False, "reason": "reference_route_missing"})

    def test_a_recording_the_host_refuses_is_a_named_failure(self):
        h = self.host(stage_status=415)
        d = self.start(method="reference", upload_id=self.upload()["upload_id"], rights_confirmed=True)
        self.assertEqual((d["state"], d["error"]["code"]), ("failed", "reference_stage_refused"))
        self.assertEqual([c for c, _b in h.payloads], [])

    def test_without_the_host_token_nothing_starts(self):
        self.host()
        self.code(self.c.post("/api/cv/drafts", json={"method": "description", "description": "30歳の女性。"}), 503, "not_configured")
        self.code(self.c.get("/api/cv/sonic-voices"), 503, "not_configured")


class Casting(Base):
    def setUp(self):
        super().setUp()
        self.w1 = self.book()
        self.sid = self.series(self.w1)
        self.shiori = self.person(self.w1, "汐里", [0, 2])
        self.father = self.person(self.w1, "父", [1])
        self.cv1 = self.designed(shelf="series", series_id=self.sid)
        self.cv2 = self.designed("45歳の男性。低い声。")

    def assign(self, wid, cid, cv_id, **extra):
        return self.c.put(f"/api/works/{wid}/speakers/characters/{cid}/voice", json={"cv_id": cv_id, **extra})

    def cast(self, wid):
        return {r["name"]: r for r in self.ok(self.c.get(f"/api/works/{wid}/speakers/cast-voices"))["characters"]}

    def test_ambiguous_series_title_is_local_even_as_a_primary_name(self):
        for cid in (self.shiori, self.father):
            self.sv.update_character(self.w1, cid, aliases=["先生"])
        self.ok(self.c.post(f"/api/works/{self.w1}/speakers/ledger/sync"))

        def volume(name):
            wid = self.book(BOOK2.replace("二巻", name))
            self.ok(self.c.put(f"/api/works/{wid}/series", json={"series_id": self.sid}))
            return wid, self.person(wid, "先生", [0])

        a, x = volume("二巻")
        self.assertTrue(self.cast(a)["先生"]["book_only"])
        self.ok(self.assign(a, x, self.cv1["id"]))
        b, y = volume("三巻")
        self.assertIsNone(self.cast(b)["先生"]["cv"])
        self.ok(self.assign(b, y, self.cv2["id"]))
        self.assertEqual(self.cast(b)["先生"]["via"], "work")
        self.assertEqual(self.cast(a)["先生"]["cv"]["id"], self.cv1["id"])

    def test_preview_counts_only_effective_voice_changes(self):
        path = f"/api/works/{self.w1}/narration"
        self.ok(self.assign(self.w1, self.shiori, self.cv1["id"]))
        self.ok(self.c.put(path, json={"use_cast": False}))
        self.assertEqual(self.ok(self.assign(self.w1, self.shiori, self.cv2["id"], dry_run=True))["lines"], 0)
        self.ok(self.c.put(path, json={"use_cast": True, "voice_id": self.cv1["voice_id"]}))
        self.assertEqual(self.ok(self.assign(self.w1, self.shiori, None, dry_run=True))["lines"], 0)

    def test_dry_run_counts_the_lines_and_changes_nothing(self):
        r = self.ok(self.assign(self.w1, self.shiori, self.cv1["id"], dry_run=True))
        self.assertEqual((r["lines"], r["applied"]), (2, False))
        self.assertGreater(r["chars"], 0)
        self.assertIsNone(self.cast(self.w1)["汐里"]["cv"])
        self.assertEqual(self.ok(self.assign(self.w1, self.shiori, self.cv1["id"]))["applied"], True)
        got = self.cast(self.w1)["汐里"]
        self.assertEqual((got["cv"]["id"], got["via"], got["matched_by"]), (self.cv1["id"], "series", "name"))
        self.assertEqual(self.ok(self.assign(self.w1, self.shiori, self.cv1["id"], dry_run=True))["lines"], 0)   # same voice: nothing to redo
        self.code(self.assign(self.w1, "c999", self.cv1["id"]), 404, "unknown_character")
        self.code(self.assign(self.w1, self.shiori, "nope"), 404, "unknown_cv")
        self.code(self.assign(self.w1, self.shiori, self.cv2["id"], expected_cv_id=None), 409, "cast_conflict")

    def test_script_correction_loads_whole_quote_and_only_rebuilds_its_pieces(self):
        long_text = "海から風が吹いている。" * 60
        wid = self.book(BOOK1.replace("おはよう、父さん", long_text))
        path = f"/api/works/{wid}"
        one = self.person(wid, "汐里", [0, 2])
        two = self.person(wid, "父", [1])
        for cid, cv in [(one, self.cv1), (two, self.cv2)]:
            self.ok(self.assign(wid, cid, cv["id"]))
        def render(**extra):
            if extra:
                self.ok(self.c.post(path + "/generate", json=extra))
                self.ws.wait(wid)
            else:
                self.ok(flow_help.narrate(self.c, wid), 202)
                flow_help.wait(self.app, wid)
            return self.ok(self.c.get(path + "/chapters/1/script"))["lines"]
        lines = render()
        parts = [ln for ln in lines if ln["speaker"] == "汐里"][:-1]
        self.assertGreater(len(parts), 1)
        last = parts[-1]["id"]
        quote = self.ok(self.c.get(path + "/speakers/lines", params={"quote_utt": last}))
        self.assertEqual("".join(r["text"] for r in quote["lines"]), long_text)
        self.ok(self.c.put(path + "/speakers/lines/" + last, json={"speaker": two}))
        self.assertNotEqual(self.ok(self.c.get(path))["chapters"][1]["state"], "done")
        before = len(self.batches())
        self.code(self.c.post(path + "/generate", json={"rebuild_line": "missing"}), 404, "not_found")
        updated = render(rebuild_line=last)
        self.assertEqual(self.ok(self.c.get(path))["progress"]["chapters_target"], 1)
        self.assertEqual([ln["id"] for ln in updated if ln["speaker"] == "汐里"],
                         [ln["id"] for ln in lines if ln["speaker"] == "汐里"][-1:])
        calls = [i["input"] for b in self.batches()[before:] for i in b["body"]["items"]]
        self.assertEqual(calls, [{"voice_id": self.cv2["voice_id"], "text": ln["text"]} for ln in parts])

    def test_script_sync_and_line_retakes(self):
        path = f"/api/works/{self.w1}"
        self.ok(self.assign(self.w1, self.shiori, self.cv1["id"]))
        self.ok(flow_help.narrate(self.c, self.w1), 202)
        flow_help.wait(self.app, self.w1)
        script = path + "/chapters/1/script"
        first = self.ok(self.c.get(script))
        lines = first["lines"]
        with wave.open(io.BytesIO(self.c.get(path + "/chapters/1/audio").content)) as wav:
            duration = wav.getnframes() / wav.getframerate()
        cursor = 0
        from backend.generate import audio_path
        for line, u in zip(lines, self.ws._plan(self.w1)["per"][1], strict=True):
            self.assertAlmostEqual(line["start"], cursor, places=5)
            with wave.open(str(audio_path(self.ws.root, self.w1, u, self.ws.gen_settings(self.w1))), "rb") as clip:
                cursor += clip.getnframes() / clip.getframerate() + .35
        self.assertAlmostEqual(duration, cursor - .35, places=5)
        roles = [ln for ln in lines if ln["speaker"] == "汐里"]
        self.assertEqual(len(roles), 2)
        self.assertTrue(all(ln["can_correct"] for ln in roles))
        self.assertFalse(any(ln["can_correct"] for ln in lines if ln["kind"] == "narration"))
        url = path + "/speakers/lines"
        quote = self.ok(self.c.get(url, params={"quote_utt": roles[0]["id"]}))
        self.assertEqual([row["utt_id"] for row in quote["lines"]], [roles[0]["id"]])
        self.code(self.c.get(url, params={"quote_utt": "missing"}), 404, "not_a_line")
        audio = path + "/chapters/1/audio?rev=" + first["revision"]
        self.assertEqual(self.c.get(audio).status_code, 200)
        edit = {"chapter": 1, "line": roles[0]["id"], "revision": first["revision"], "voice_id": self.cv2["voice_id"]}
        for i in range(2):
            before = len(self.batches())
            self.ok(self.c.post(path + "/generate", json={"edit": edit}))
            self.ws.wait(self.w1)
            self.assertEqual([it["input"] for b in self.batches()[before:] for it in b["body"]["items"]],
                             [{"text": "おはよう、父さん", "voice_id": self.cv2["voice_id"]}])
            self.code(self.c.post(path + "/generate", json={"edit": edit}), 409, "cast_conflict")
            self.code(self.c.get(audio), 409, "cast_conflict")
            current = self.ok(self.c.get(script))
            self.assertEqual([ln["id"] for ln in current["lines"] if ln["edited"]], [edit["line"]])
            if i == 0:
                self.assertEqual(self.ok(self.assign(self.w1, self.shiori, self.cv2["id"], dry_run=True))["lines"], 1)
            edit.update(revision=current["revision"], voice_id=None)
        self.ok(self.c.post(path + "/generate", json={"edit": dict(edit, reset=True)}))
        self.ws.wait(self.w1)
        self.assertEqual(self.ok(self.c.get(script)), first)

    def test_book_mode_preserves_two_roles_and_reuses_narration(self):
        path = f"/api/works/{self.w1}"
        self.ok(self.assign(self.w1, self.shiori, self.cv1["id"]))
        self.ok(self.assign(self.w1, self.father, self.cv2["id"]))
        self.code(self.c.put(path + "/narration", json={"voice_id": "missing"}), 422, "voice_required")
        def choose(**body):
            return self.ok(self.c.put(path + "/narration", json=body))

        def render():
            before = len(self.batches())
            self.ok(flow_help.narrate(self.c, self.w1), 202)
            flow_help.wait(self.app, self.w1)
            return [i["input"]["voice_id"] for b in self.batches()[before:] for i in b["body"]["items"]]

        self.assertEqual(choose(use_cast=False)["cast_lines"], 0)
        self.assertEqual(set(render()), {"voice:narrator"})
        self.assertEqual(choose(use_cast=True)["cast_lines"], 3)
        self.assertTrue(self.ok(self.c.get(path))["use_cast"])
        self.assertCountEqual(render(), [self.cv1["voice_id"]] * 2 + [self.cv2["voice_id"]])
        self.assertEqual(choose(use_cast=False)["state"], "done")
        self.assertEqual(choose(voice_id=self.cv1["voice_id"], use_cast=True)["cast_lines"], 1)
        self.assertEqual(self.ok(self.c.get(path))["voice_id"], self.cv1["voice_id"])

    def test_narration_reads_cast_lines_in_their_voice_and_a_change_remakes_only_those(self):
        self.ok(self.assign(self.w1, self.shiori, self.cv1["id"]))
        self.ok(flow_help.narrate(self.c, self.w1), 202)
        flow_help.wait(self.app, self.w1)
        items = [i["input"] for b in self.batches() for i in b["body"]["items"]]
        by_voice = {}
        for i in items:
            by_voice.setdefault(i["voice_id"], []).append(i["text"])
        self.assertEqual(by_voice[self.cv1["voice_id"]], ["おはよう、父さん", "うん、とても"])
        self.assertEqual(set(by_voice), {self.cv1["voice_id"], "voice:narrator"})
        self.assertEqual(self.ok(self.c.get(f"/api/works/{self.w1}"))["state"], "done")
        sent = len(items)
        # another voice for the same person: the book is no longer complete, and only her two lines are sent again
        self.assertEqual(self.ok(self.assign(self.w1, self.shiori, self.cv2["id"]))["lines"], 2)
        self.assertNotEqual(self.ok(self.c.get(f"/api/works/{self.w1}"))["state"], "done")
        self.ok(flow_help.narrate(self.c, self.w1), 202)
        flow_help.wait(self.app, self.w1)
        again = [i["input"] for b in self.batches() for i in b["body"]["items"]][sent:]
        self.assertEqual([(i["voice_id"], i["text"]) for i in again],
                         [(self.cv2["voice_id"], "おはよう、父さん"), (self.cv2["voice_id"], "うん、とても")])
        self.assertEqual(self.ok(self.c.get(f"/api/works/{self.w1}"))["state"], "done")

    def test_shared_alias_does_not_steal_or_replace_another_voice(self):
        self.ok(self.assign(self.w1, self.shiori, self.cv1["id"]))
        self.sv.update_character(self.w1, self.father, aliases=["汐里", "先生"])
        self.sv.update_character(self.w1, self.shiori, aliases=["先生"])
        rows = self.cast(self.w1)
        self.assertIsNone(rows["父"]["cv"])
        self.assertIn("汐里", rows["父"]["shared_names"])
        self.ok(self.assign(self.w1, self.father, self.cv2["id"]))
        self.assertEqual(self.cast(self.w1)["汐里"]["cv"]["id"], self.cv1["id"])
        self.ok(self.c.post(f"/api/works/{self.w1}/speakers/ledger/sync"))
        w2 = self.book(BOOK2)
        self.ok(self.c.put(f"/api/works/{w2}/series", json={"series_id": self.sid}))
        self.person(w2, "先生", [0])
        self.assertIsNone(self.cast(w2)["先生"]["cv"])

    def test_the_next_volume_of_the_series_is_cast_without_asking(self):
        self.ok(self.assign(self.w1, self.shiori, self.cv1["id"]))
        self.ok(self.c.put(f"/api/works/{self.w1}/speakers/characters/{self.shiori}", json={"aliases": ["しおり"]}))
        self.ok(self.c.post(f"/api/works/{self.w1}/speakers/ledger/sync"))
        w2 = self.book(BOOK2)
        self.ok(self.c.put(f"/api/works/{w2}/series", json={"series_id": self.sid}))
        self.person(w2, "汐里", [0])
        got = self.cast(w2)["汐里"]
        self.assertEqual((got["cv"]["id"], got["via"]), (self.cv1["id"], "series"))
        self.ok(flow_help.narrate(self.c, w2), 202)
        flow_help.wait(self.app, w2)
        voices = {i["input"]["text"]: i["input"]["voice_id"] for b in self.batches() for i in b["body"]["items"]}
        self.assertEqual(voices["窓を閉めて"], self.cv1["voice_id"])
        # the same person under another spelling: found through the aliases the series ledger carries
        w3 = self.book(BOOK2.replace("二巻", "三巻"))
        self.ok(self.c.put(f"/api/works/{w3}/series", json={"series_id": self.sid}))
        self.person(w3, "しおり", [0])
        got = self.cast(w3)["しおり"]
        self.assertEqual((got["cv"]["id"], got["matched_by"]), (self.cv1["id"], "ledger"))
        # a book outside the series does not get it
        w4 = self.book(BOOK2.replace("二巻", "別の本"))
        self.person(w4, "汐里", [0])
        self.assertIsNone(self.cast(w4)["汐里"]["cv"])

    def test_the_cast_survives_an_edit_of_the_book(self):
        self.ok(self.assign(self.w1, self.shiori, self.cv1["id"]))
        self.ok(self.c.put(f"/api/works/{self.w1}/chapters/1", json={"title": "朝の灯台"}))   # the book's revision changes
        self.assertEqual(self.cast(self.w1)["汐里"]["cv"]["id"], self.cv1["id"])

    def test_taking_a_voice_away_deleting_a_cv_and_the_history(self):
        self.ok(self.assign(self.w1, self.shiori, self.cv1["id"]))
        self.ok(self.assign(self.w1, self.father, self.cv1["id"]))
        self.assertEqual(self.ok(self.c.get(f"/api/cv/voices/{self.cv1['id']}"))["used_by"], 2)
        self.assertEqual(self.ok(self.assign(self.w1, self.father, None))["lines"], 1)
        self.assertIsNone(self.cast(self.w1)["父"]["cv"])
        self.assertEqual(self.ok(self.c.delete(f"/api/cv/voices/{self.cv1['id']}", params={"dry_run": "true"}))["characters"], 1)
        self.ok(self.c.delete(f"/api/cv/voices/{self.cv1['id']}"))
        self.assertIsNone(self.cast(self.w1)["汐里"]["cv"])
        hist = self.ok(self.c.get(f"/api/works/{self.w1}/speakers/cast-voices/history"))["history"]
        self.assertEqual([(h["name"], h["new_cv"]) for h in hist][::-1],
                         [("汐里", self.cv1["id"]), ("父", self.cv1["id"]), ("父", None), ("汐里", None)])

    def test_a_book_without_a_series_keeps_its_own_cast(self):
        w = self.book(BOOK2)
        cid = self.person(w, "汐里", [0])
        self.ok(self.assign(w, cid, self.cv2["id"]))
        self.assertEqual(self.cast(w)["汐里"]["via"], "work")
        self.ok(self.c.delete(f"/api/works/{w}"))
        with self.app.state.cv.engine.connect() as c:
            from backend.cv import tables as t
            self.assertEqual(c.execute(t.cast.select().where(t.cast.c.scope == f"work:{w}")).all(), [])


if __name__ == "__main__":
    unittest.main()
