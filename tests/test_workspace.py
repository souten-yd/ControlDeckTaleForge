"""Workspace API (screen A): import -> marks -> "first chapter" -> progress -> listen -> M4B.

Purpose: the two-step path to sound works end to end over HTTP with the fake SonicForge, and
nothing in it is a gate (marks never block narration). Basis: docs/04-workspace-ux.md, AGENTS "UI".
Fixture text is self-written (Aozora notation); no real work is used.
"""
import json
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import Settings
from backend.delegation import FakeSonicForge
from backend.store import Store
from tests import flow_help

BOOK = """みなとの灯台
架空 作者

第一章　朝［＃「第一章　朝」は中見出し］

　灯台守《とうだいもり》の朝は早い。明日《あした》が鳴っていた。
「おはよう」と少女は言った。
　海は静かだった。
「いい天気」

第二章　夜［＃「第二章　夜」は中見出し］

　明日《あす》の音がやんだ。明日。※印の残る行。
「おやすみ」
"""
PLAIN = "区切りの印が無い文章です。\n" + "海は静かだった。\n" * 30


class Gate(FakeSonicForge):
    """Blocks every batch until released, so the running / stopping states can be observed."""

    def __init__(self):
        super().__init__()
        self.entered, self.release = threading.Event(), threading.Event()

    def call(self, *a, **k):
        self.entered.set()
        self.release.wait(10)
        return super().call(*a, **k)


class Api(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.settings = Settings(data_dir=Path(self.tmp.name), fake_sonic=True)
        self.fake = FakeSonicForge()
        self.app = create_app(self.settings, Store(self.settings.db_path), self.fake)
        self.ws = self.app.state.workspace
        self.c = TestClient(self.app)

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, text=BOOK, name="minato.txt", rights="true"):
        return self.c.put("/api/works/import", params={"name": name, "rights_confirmed": rights},
                          content=text.encode())

    def run_to_end(self, wid, scope="first", **body):
        r = flow_help.narrate(self.c, wid, {"first": "preview"}.get(scope, scope), **body)
        self.assertEqual(r.status_code, 202, r.text)
        flow_help.wait(self.app, wid)
        return self.c.get(f"/api/works/{wid}").json()

    def test_page_is_one_self_contained_document(self):
        page = self.c.get("/").text
        self.assertIn("ForgeKit", page)
        self.assertNotIn('<script src=', page)
        self.assertNotIn('rel="stylesheet"', page)
        self.assertIn('data-start-view="settings"', self.c.get("/settings").text)

    def test_import_needs_the_rights_check_once(self):
        r = self.put(rights="false")
        self.assertEqual((r.status_code, r.json()["detail"]["code"]), (422, "rights_required"))
        self.assertEqual(self.c.get("/api/works").json(), [])

    def test_import_reports_chapters_ruby_and_marks_without_blocking(self):
        d = self.put().json()
        self.assertEqual(d["title"], "みなとの灯台")
        self.assertEqual([c["title"] for c in d["chapters"]], ["冒頭", "第一章 朝", "第二章 夜"])
        self.assertEqual(d["ruby_count"], 3)
        kinds = {i["kind"]: i for i in d["attention_items"]}
        self.assertEqual(set(kinds), {"reading_conflict", "gaiji_unresolved"})
        self.assertEqual({r["reading"] for r in kinds["reading_conflict"]["readings"]}, {"あした", "あす"})
        self.assertEqual(kinds["gaiji_unresolved"]["context"]["mark"], "※")
        self.assertEqual(d["attention"], 2)
        self.assertEqual(d["progress"]["state"], "idle")
        # the marks are not a gate: narration starts with both still open
        self.assertEqual(self.run_to_end(d["id"])["chapters"][0]["state"], "done")

    def test_unsupported_and_empty_files_are_refused_with_a_code(self):
        self.assertEqual(self.put(name="a.pdf").json()["detail"]["code"], "unsupported_format")
        self.assertEqual(self.put(text="\n\n").json()["detail"]["code"], "no_text")

    def test_preview_reaches_next_cast_chapter_and_reuses_it_when_continuing(self):
        wid = self.put(BOOK.replace("架空 作者", "架空 作者" + "\n海の町。" * 6)).json()["id"]
        path = f"/api/works/{wid}"
        per = self.ws._plan(wid)["per"]
        line = next(u for u in per[1] if u["kind"] == "dialogue")
        self.assertEqual(self.ws.detail(wid)["preview_chapters"], 1)
        self.ws.voice_map_fn = lambda _: {line["id"]: "voice:actor"}
        self.assertEqual(self.ws.detail(wid)["preview_chapters"], 2)
        self.assertEqual(self.c.put(path + "/narration", json={"use_cast": False}).json()["preview_chapters"], 1)
        self.c.put(path + "/narration", json={"use_cast": True}).raise_for_status()
        preview = self.run_to_end(wid)
        self.assertEqual(preview["progress"]["chapters_target"], 2)
        self.assertEqual([ch["state"] for ch in preview["chapters"]], ["done", "done", "none"])
        sent = [item["input"] for call in self.fake.calls for item in call["body"]["items"]]
        self.assertEqual([x["text"] for x in sent if x["voice_id"] == "voice:actor"], [line["speak"]])
        self.fake.calls.clear()
        self.assertEqual(self.run_to_end(wid, "all")["state"], "done")
        self.assertEqual([it["input"]["text"] for b in self.fake.calls for it in b["body"]["items"]],
                         [u["speak"] for u in per[2]])

    def test_preview_does_not_expand_to_full_book_or_skip_narrated_chapters(self):
        from backend.generate import GenerateSettings
        from backend.workspace import first_target
        settings = GenerateSettings("voice:n", voices={"a": "voice:actor", "b": "voice:n"})
        intro = [{"id": "b", "kind": "dialogue"}] * 5
        scene = [{"id": "a", "kind": "dialogue"}] * 5
        self.assertEqual(first_target([intro, [], scene, intro], settings), [0, 2])
        self.assertEqual(first_target([intro, scene, []], settings), [0])
        self.assertEqual(first_target([intro, intro, scene, intro], settings), [0])
        self.assertEqual(first_target([scene, scene, scene], settings), [0])
        self.assertEqual(first_target([intro[:1]] * 20), [0, 1, 2, 3, 4])
        self.assertEqual(first_target([intro[:1], [], scene[:1]], settings), [0])
        self.assertEqual(first_target([intro[:1], scene[:1], intro[:1]], settings), [0, 1])
        self.assertEqual(first_target([[], scene[:1]]), [1])
        self.assertEqual(first_target([[], []]), [])

    def test_first_chapter_then_the_rest_then_m4b(self):
        wid = self.put().json()["id"]
        d = self.run_to_end(wid)
        # "first chapter" takes the short title block (冒頭) along with the first chapter that has a body
        self.assertEqual([c["state"] for c in d["chapters"]], ["done", "done", "none"])
        self.assertEqual((d["progress"]["state"], d["state"], d["m4b_ready"]), ("idle", "partial", True))
        audio = self.c.get(f"/api/works/{wid}/chapters/0/audio")
        self.assertEqual((audio.status_code, audio.content[:4]), (200, b"RIFF"))
        self.assertEqual(self.c.get(f"/api/works/{wid}/chapters/2/audio").status_code, 404)
        sent = len(self.fake.calls)
        d = self.run_to_end(wid, "all")
        self.assertEqual((d["progress"]["state"], d["state"]), ("done", "done"))
        self.assertEqual(len(self.fake.calls), sent + 1)  # finished chapters were not sent again
        # the M4B is built by a job; the download only serves the finished file
        self.assertEqual(self.c.get(f"/api/works/{wid}/m4b").json()["detail"]["code"], "m4b_not_ready")
        self.assertEqual(d["m4b"]["state"], "none")
        self.assertEqual(flow_help.export(self.c, wid).status_code, 202)
        flow_help.wait(self.app, wid)
        self.assertEqual(self.c.get(f"/api/works/{wid}").json()["m4b"]["state"], "ready")
        m4b = self.c.get(f"/api/works/{wid}/m4b")
        self.assertEqual(m4b.status_code, 200)
        self.assertEqual(m4b.content[4:8], b"ftyp")
        self.assertIn("attachment", m4b.headers["content-disposition"])
        self.assertTrue(all(c["local_only"] for c in self.fake.calls))

    def test_export_protects_its_inputs_until_finished(self):
        from unittest.mock import patch
        wid = self.put().json()["id"]
        self.run_to_end(wid)
        path = f"/api/works/{wid}"
        gate = threading.Event()
        with patch("backend.generate.export_m4b", side_effect=lambda *args: gate.wait(10)):
            self.ws.start_m4b(wid)
            try:
                self.assertEqual(self.c.put(path + "/chapters/1", json={"title": "変更"}).status_code, 409)
                self.assertEqual(flow_help.narrate(self.c, wid).status_code, 409)
                self.assertEqual(self.c.delete(path).status_code, 409)
            finally:
                gate.set()
                self.ws.wait_m4b(wid)
        self.assertEqual(self.c.delete(path).status_code, 200)

    def test_renamed_chapter_repackages_metadata_without_resynthesis(self):
        wid = self.put().json()["id"]
        self.run_to_end(wid, "all")
        path = f"/api/works/{wid}"
        sent = len(self.fake.calls)
        self.ws.start_m4b(wid)
        self.ws.wait_m4b(wid)
        self.assertEqual(self.c.put(path + "/chapters/1", json={"title": "新しい章題"}).status_code, 200)
        self.assertEqual(self.c.get(path + "/m4b").json()["detail"]["code"], "m4b_not_ready")
        self.ws.start_m4b(wid)
        self.ws.wait_m4b(wid)
        data = subprocess.check_output(["ffprobe", "-v", "error", "-show_chapters", "-of", "json", self.ws.m4b(wid)[0]])
        self.assertEqual(json.loads(data)["chapters"][1]["tags"]["title"], "新しい章題")
        self.assertEqual(len(self.fake.calls), sent)

    def test_stop_keeps_finished_batches_and_continue_skips_them(self):
        gate = Gate()
        app = create_app(self.settings, Store(self.settings.db_path), gate)
        ws, c = app.state.workspace, TestClient(app)
        wid = c.put("/api/works/import", params={"name": "p.txt", "rights_confirmed": "true"},
                    content=PLAIN.encode()).json()["id"]
        d = flow_help.narrate(c, wid, "preview", batch_size=10).json()
        self.assertEqual(d["run"]["state"], "running")
        self.assertTrue(gate.entered.wait(5))
        self.assertEqual(c.get(f"/api/works/{wid}").json()["progress"]["state"], "running")
        self.assertEqual(flow_help.narrate(c, wid, "preview").status_code, 409)
        self.assertEqual(c.post(f"/api/works/{wid}/flow/stop").json()["run"]["state"], "stopping")
        self.assertEqual(c.get(f"/api/works/{wid}").json()["progress"]["state"], "stopping")
        gate.release.set()
        flow_help.wait(app, wid)
        d = c.get(f"/api/works/{wid}").json()
        self.assertEqual(d["progress"]["state"], "paused")
        self.assertEqual(d["progress"]["utterances_done"], 10)   # the batch in flight was kept
        self.assertEqual(len(gate.calls), 1)
        flow_help.narrate(c, wid, "preview")
        flow_help.wait(app, wid)
        d = c.get(f"/api/works/{wid}").json()
        self.assertEqual(d["chapters"][0]["state"], "done")
        self.assertEqual(sum(len(x["body"]["items"]) for x in gate.calls), d["chapters"][0]["utterances"])
        self.assertIsNotNone(d["progress"]["rest_sec"] if d["progress"]["state"] != "done" else 0)

    def test_failure_is_shown_and_retry_sends_only_what_is_missing(self):
        self.fake.fail_marker = "おはよう"
        wid = self.put().json()["id"]
        d = self.run_to_end(wid, "all")
        self.assertEqual(d["progress"]["state"], "failed")
        self.assertEqual(d["progress"]["error"]["code"], "chapter_failed")
        self.assertEqual(d["chapters"][1]["state"], "failed")
        self.assertEqual(d["chapters"][2]["state"], "done")       # other chapters still finish
        self.fake.fail_marker = None
        sent = len(self.fake.calls)
        d = self.run_to_end(wid, "all")
        self.assertEqual(d["state"], "done")
        self.assertEqual([len(x["body"]["items"]) for x in self.fake.calls[sent:]], [1])

    def test_route_not_configured_is_a_named_failure(self):
        app = create_app(Settings(data_dir=Path(self.tmp.name) / "real", narrator_voice_id="v1"))
        ws, c = app.state.workspace, TestClient(app)
        wid = c.put("/api/works/import", params={"name": "m.txt", "rights_confirmed": "true"},
                    content=BOOK.encode()).json()["id"]
        flow_help.narrate(c, wid, "preview")
        flow_help.wait(app, wid)
        d = c.get(f"/api/works/{wid}").json()
        self.assertEqual((d["progress"]["state"], d["progress"]["error"]["code"]), ("failed", "not_configured"))
        run = flow_help.flow(c, wid)["run"]
        self.assertEqual((run["state"], run["step"], run["error"]), ("failed", "narration", {"code": "not_configured"}))
        self.assertFalse(d["fake_audio"])

    def test_voice_is_required_when_none_is_configured(self):
        app = create_app(Settings(data_dir=Path(self.tmp.name) / "novoice"))
        c = TestClient(app)
        self.assertEqual(c.get("/api/voices").json()["voices"], [])
        wid = c.put("/api/works/import", params={"name": "m.txt", "rights_confirmed": "true"},
                    content=BOOK.encode()).json()["id"]
        flow_help.narrate(c, wid, "preview")
        flow_help.wait(app, wid)
        self.assertEqual(flow_help.flow(c, wid)["run"]["error"], {"code": "voice_required"})

    def test_marks_are_fixed_one_at_a_time(self):
        d = self.put().json()
        wid = d["id"]
        d = self.c.post(f"/api/works/{wid}/attention", json={"id": "reading:明日", "reading": "あした"}).json()
        self.assertEqual(d["attention"], 1)
        self.assertEqual(next(i for i in d["attention_items"] if i["kind"] == "reading_conflict")["chosen"], "あした")
        bad = self.c.post(f"/api/works/{wid}/attention", json={"id": "reading:明日", "reading": "ちがう"})
        self.assertEqual(bad.status_code, 422)
        gaiji = next(i for i in d["attention_items"] if i["kind"] == "gaiji_unresolved")
        d = self.c.post(f"/api/works/{wid}/attention", json={"id": gaiji["id"]}).json()
        self.assertEqual(d["attention"], 0)

    def test_a_chosen_reading_reaches_the_unmarked_same_word_and_what_is_sent(self):
        """TF-I08 (c): the choice lands in the book's reading dictionary and the narration uses it where the
        book gave no ruby (ruby-marked places keep the book's own reading); a later choice replaces it."""
        text = "第一章　明日［＃「第一章　明日」は中見出し］\n\n　明日《あした》が鳴る。\n　明日《あす》の便り。\n　台明日と明日。\n"
        wid = self.put(text=text).json()["id"]
        self.c.post(f"/api/works/{wid}/attention", json={"id": "reading:明日", "reading": "あす"})
        self.c.post(f"/api/works/{wid}/attention", json={"id": "reading:明日", "reading": "あした"})
        book = self.ws.store.get_book("local", wid)
        self.assertEqual(book["reading_dict"], [{"surface": "明日", "reading": "あした", "source": "ruby_conflict",
                                                 "decided_by": "local"}])
        self.run_to_end(wid, "all")
        sent = [it["input"]["text"] for call in self.fake.calls for it in call["body"]["items"]]
        self.assertIn("台明日とあした。", sent)
        self.assertIn("あすの便り。", sent)
        self.assertIn("あしたが鳴る。", sent)

    def test_guessed_chapters_are_marked_and_can_be_renamed_or_joined(self):
        d = self.put(text="印の無い本文。\n" + "波の音がした。\n" * 2500, name="long.txt").json()
        wid = d["id"]
        self.assertEqual(d["attention_items"][0]["kind"], "chapters_guessed")
        n = len(d["chapters"])
        self.assertGreater(n, 1)
        d = self.c.post(f"/api/works/{wid}/chapters/1/merge").json()
        self.assertEqual(len(d["chapters"]), n - 1)
        self.assertEqual(sum(c["chars"] for c in d["chapters"]), d["chars"])  # still covers the whole text
        d = self.c.put(f"/api/works/{wid}/chapters/0", json={"title": "はじまり"}).json()
        self.assertEqual(d["chapters"][0]["title"], "はじまり")
        self.assertEqual(self.c.post(f"/api/works/{wid}/chapters/0/merge").status_code, 404)
        d = self.c.post(f"/api/works/{wid}/attention", json={"id": "chapters"}).json()
        self.assertEqual(d["attention"], 0)

    def test_library_rename_delete_and_owner_scope(self):
        wid = self.put().json()["id"]
        self.run_to_end(wid)
        works = self.c.get("/api/works").json()
        self.assertEqual([(w["title"], w["state"], w["chapters_done"]) for w in works], [("みなとの灯台", "partial", 2)])
        self.assertEqual(self.c.put(f"/api/works/{wid}/title", json={"title": "灯台\\の本"}).json()["title"], "灯台の本")
        other = create_app(Settings(data_dir=Path(self.tmp.name), owner="someone-else", fake_sonic=True),
                           Store(self.settings.db_path), self.fake)
        oc = TestClient(other)
        self.assertEqual(oc.get("/api/works").json(), [])
        self.assertEqual(oc.get(f"/api/works/{wid}").status_code, 404)
        self.assertEqual(oc.delete(f"/api/works/{wid}").status_code, 404)
        self.assertEqual(self.c.delete(f"/api/works/{wid}").status_code, 200)
        self.assertEqual(self.c.get("/api/works").json(), [])
        self.assertFalse((self.settings.works_dir / wid).exists())

    def test_listening_location_and_bookmarks_follow_the_text_across_restart_and_merge(self):
        wid = self.put().json()["id"]
        path = f"/api/works/{wid}"
        self.run_to_end(wid, "all")
        rows = self.c.get(path + "/chapters/2/script").json()["lines"]
        point = {"chapter": 2, "anchor": rows[-1]["anchor"], "seconds": rows[-1]["start"] + .1, "offset": .1}
        url = path + "/listening"
        self.assertEqual(self.c.put(url, json={"position": point, "marks": [point]}).status_code, 200)
        self.assertEqual(self.c.put(url, json={"speed": 1.5, "size": 26, "continuous": False}).status_code, 200)
        for invalid in ({"size": 90}, {"speed": -1}, {"position": dict(point, chapter=0)},
                        {"marks": [dict(point, anchor=-1)]}, {"marks": [point] * 201}):
            self.assertEqual(self.c.put(url, json=invalid).status_code, 422)
        other = TestClient(create_app(Settings(data_dir=Path(self.tmp.name), owner="another", fake_sonic=True),
                                      Store(self.settings.db_path), self.fake))
        self.assertEqual(other.put(url, json={"speed": 2}).status_code, 404)
        reopened = TestClient(create_app(self.settings, Store(self.settings.db_path), self.fake))
        self.assertEqual(reopened.get(path).json()["listening"],
                         {"speed": 1.5, "size": 26, "continuous": False, "position": point, "marks": [point]})
        saved = reopened.post(path + "/chapters/2/merge").json()["listening"]
        self.assertEqual(saved["position"], dict(point, chapter=1))
        self.assertEqual(saved["marks"], [saved["position"]])
        self.assertEqual(reopened.delete(path).status_code, 200)
        self.assertEqual(self.ws.store.get_prefs(self.ws.owner, f"listen:{wid}"), {})

    def test_preferences_live_on_the_server(self):
        self.assertEqual(self.c.get("/api/ui/preferences").json()["expert"], False)
        self.c.put("/api/ui/preferences", json={"expert": True, "locale": "en"})
        self.assertEqual(self.c.get("/api/ui/preferences").json(),
                         {"expert": True, "locale": "en", "narrator_voice_id": "", "llm_model": ""})

    def test_state_survives_a_restart(self):
        wid = self.put().json()["id"]
        self.run_to_end(wid)
        again = TestClient(create_app(self.settings, Store(self.settings.db_path), FakeSonicForge()))
        d = again.get(f"/api/works/{wid}").json()
        self.assertEqual([c["state"] for c in d["chapters"]], ["done", "done", "none"])


if __name__ == "__main__":
    unittest.main()
