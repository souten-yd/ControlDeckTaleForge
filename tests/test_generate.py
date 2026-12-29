"""Utterance splitting, narration jobs (resume / failed batch only / first chapter), delegation calls, export.
All text is invented for these tests; SonicForge is a fake."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

import httpx

from backend import generate, jobs, utterances
from backend.delegation import DelegationError, DelegationUnavailable, FakeSonicForge, HostDelegation
from backend.novel_import import import_bytes
from backend.store import Store

BOOK = (
    "第一章　はじまり\n\n"
    "　朝の港に霧が降りていた。｜灯台守《とうだいもり》は静かに階段を上った。\n"
    "「今日は船が来るだろうか」と彼は呟いた。『昔は「潮」の音だけが友だった』と続けた。\n"
    "「待って、まだ話が」\n"
    "…\n\n"
    "第二章　ひるま\n\n"
    "　昼になっても霧は晴れなかった。\n"
    "「そろそろ戻ろう」\n"
    "「ええ、そうしましょう」と彼女は答えた。\n"
)
LONG = "とても長い一文が続きます、" * 12 + "終わりです。次の短い文です。"


def book(text=BOOK):
    return import_bytes(text.encode("utf-8"), ".txt")


class Split(unittest.TestCase):
    def setUp(self):
        self.us = utterances.split_book(book())

    def test_kinds_and_text(self):
        c1 = [(u["kind"], u["text"]) for u in self.us if u["chapter"] == 0]
        self.assertEqual(c1[0], ("heading", "第一章　はじまり"))
        self.assertIn(("dialogue", "今日は船が来るだろうか"), c1)
        self.assertIn(("narration", "と彼は呟いた。"), c1)
        self.assertIn(("dialogue", "昔は「潮」の音だけが友だった"), c1)  # nested 「」 inside 『』 stays in one line
        self.assertIn(("dialogue", "待って、まだ話が"), c1)
        self.assertFalse([t for _, t in c1 if t == "…"])  # nothing readable -> not an utterance
        self.assertTrue(all(u["speaker"] == "narrator" for u in self.us))

    def test_ruby_reading_is_spoken_not_shown(self):
        u = next(u for u in self.us if "灯台守" in u["text"] or "とうだいもり" in u["speak"])
        self.assertIn("とうだいもり", u["speak"])
        self.assertNotIn("《", u["speak"] + u["text"])
        self.assertIn("灯台守", u["text"])

    def test_ids_stable_and_unique(self):
        again = utterances.split_book(book())
        self.assertEqual([u["id"] for u in self.us], [u["id"] for u in again])
        self.assertEqual(len({u["id"] for u in self.us}), len(self.us))
        self.assertTrue(all(b["start"] >= a["end"] for a, b in zip(self.us, self.us[1:])))

    def test_long_utterance_is_split_by_sentence_then_comma(self):
        b = book("第一章　長い\n\n" + LONG + "\n")
        us = utterances.split_book(b, max_chars=40)
        self.assertTrue(all(len(u["text"]) <= 40 for u in us))
        self.assertEqual("".join(u["text"] for u in us if u["kind"] != "heading"), LONG)

    def test_unclosed_quote_runs_to_line_end(self):
        us = utterances.split_book(book("第一章　a\n\n「終わらない台詞\n次の行。\n"))
        self.assertEqual([(u["kind"], u["text"]) for u in us][1:], [("dialogue", "終わらない台詞"), ("narration", "次の行。")])

    def test_readings_for_lists_entries_present(self):
        entries = [{"surface": "灯台守", "reading": "とうだいもり"}, {"surface": "月", "reading": "つき"}]
        u = next(u for u in self.us if "灯台守" in u["text"])
        self.assertEqual(utterances.readings_for(u, entries), entries[:1])


DICT_BOOK = (
    "第一章　風\n\n"
    "　風《かぜ》が鳴った。\n"
    "　台風が来た。風が止んだ。\n"
    "　風《ふう》の便りが届いた。\n"
)


class ReadingDictionary(unittest.TestCase):
    """TF-I08 (c): a reading settled for a conflicting surface also reaches the same surface where the
    book gave no ruby. Purpose: keep one word one sound across the book. Basis: Aozora marks only the
    first occurrence, and a person's choice must not stop at the ruby-marked ones."""
    ENTRY = {"surface": "風", "reading": "かぜ", "source": "ruby_conflict", "decided_by": "local"}

    def speak(self, entries):
        b = book(DICT_BOOK)
        if entries is not None:
            b["reading_dict"] = entries
        return {u["text"]: u["speak"] for u in utterances.split_book(b)}

    def test_conflicting_surface_without_ruby_follows_the_choice(self):
        said = self.speak([self.ENTRY])
        self.assertEqual(said["台風が来た。風が止んだ。"], "台風が来た。かぜが止んだ。")  # whole word only: 台風 untouched

    def test_ruby_wins_over_the_dictionary(self):
        said = self.speak([self.ENTRY])
        self.assertEqual(said["風が鳴った。"], "かぜが鳴った。")
        self.assertEqual(said["風の便りが届いた。"], "ふうの便りが届いた。")  # the book's own ruby, not the dictionary

    def test_no_dictionary_changes_nothing(self):
        said = self.speak(None)
        self.assertEqual(said["台風が来た。風が止んだ。"], "台風が来た。風が止んだ。")
        self.assertEqual(said, self.speak([]))

    def test_longest_surface_first_and_edge_cut_ruby_stays(self):
        b = book("第一章　a\n\n　風車《かざぐるま》が回る。風車と風。\n")
        b["reading_dict"] = [{"surface": "風", "reading": "かぜ"}, {"surface": "風車", "reading": "ふうしゃ"}]
        self.assertEqual([u["speak"] for u in utterances.split_book(b)][1:], ["かざぐるまが回る。ふうしゃとかぜ。"])
        # a ruby span cut by the edge of the utterance keeps its book text and gets no dictionary reading
        table = utterances.reading_dictionary(b["reading_dict"])
        self.assertEqual(utterances.speak_text("あ風車い", 0, 2, [{"surface": "風車", "reading": "x", "start": 1, "end": 3}], table), "あ風")

    def test_changing_the_dictionary_changes_the_cache_key(self):
        a = utterances.digest(utterances.split_book(book(DICT_BOOK)))
        b = book(DICT_BOOK)
        b["reading_dict"] = [self.ENTRY]
        self.assertNotEqual(a, utterances.digest(utterances.split_book(b)))


class Run(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name) / "works"
        self.store = Store(Path(d.name) / "db.sqlite3")
        self.work = self.store.create_work("local", "自作")["id"]
        self.store.save_book("local", self.work, book())
        self.fake = FakeSonicForge()
        self.s = generate.GenerateSettings(narrator_voice_id="narr-1", batch_size=3)

    def go(self, chapters="first"):
        return generate.run(self.store, "local", self.work, self.fake, FakeSonicForge.fetch_audio,
                            self.s, self.root, "host-job-1", chapters)

    def batches(self):
        return [j for j in self._all() if j["kind"] == "batch"]

    def _all(self):
        import sqlalchemy as sa
        from backend.store import jobs as t
        with self.store.engine.connect() as c:
            return [dict(r) for r in c.execute(sa.select(t)).mappings()]

    def test_default_is_first_chapter_only(self):
        r = self.go()
        self.assertEqual([c["chapter"] for c in r["chapters"]], [0])
        self.assertTrue(r["chapters"][0]["ok"])
        self.assertEqual(len([j for j in self._all() if j["kind"] == "chapter"]), 1)
        n_first = len([u for u in utterances.split_book(self.store.get_book("local", self.work)) if u["chapter"] == 0])
        self.assertEqual(sum(len(c["body"]["items"]) for c in self.fake.calls), n_first)
        self.assertTrue(Path(r["chapters"][0]["audio"]).exists())

    def test_every_call_is_a_local_only_delegation_with_job_and_voice(self):
        self.go("all")
        self.assertGreater(len(self.fake.calls), 2)
        for c in self.fake.calls:
            self.assertEqual((c["addon"], c["kind"], c["contribution"]), ("sonic-forge", "agent_tools", "sonic.generate.batch"))
            self.assertEqual(c["job_id"], "host-job-1")
            self.assertIs(c["local_only"], True)
            self.assertLessEqual(len(c["body"]["items"]), 3)
            for it in c["body"]["items"]:
                self.assertEqual(it["input"]["voice_id"], "narr-1")
                self.assertEqual(it["task"], "speech.tts.synthesize")
        jobs_by_kind = {k: [j for j in self._all() if j["kind"] == k] for k in ("book", "chapter", "batch")}
        self.assertEqual({j["state"] for k in jobs_by_kind.values() for j in k}, {"succeeded"})

    def test_rerun_after_success_sends_nothing(self):
        self.go("all")
        calls = len(self.fake.calls)
        r = self.go("all")
        self.assertEqual(len(self.fake.calls), calls)
        self.assertTrue(all(c["ok"] for c in r["chapters"]))

    def test_second_run_adds_only_the_other_chapter(self):
        self.go()
        before = len(self.fake.calls)
        self.go("all")
        texts = [it["input"]["text"] for c in self.fake.calls[before:] for it in c["body"]["items"]]
        self.assertTrue(texts)
        self.assertNotIn("第一章　はじまり", texts)
        self.assertIn("第二章　ひるま", texts)

    def test_failed_item_retries_only_that_batch_and_only_missing_items(self):
        self.fake.fail_marker = "そろそろ"
        r = self.go("all")
        self.assertFalse(r["chapters"][1]["ok"])
        self.assertTrue(r["chapters"][0]["ok"])
        failed = [j for j in self.batches() if j["state"] == "failed"]
        self.assertEqual(len(failed), 1)
        self.assertEqual(failed[0]["done"], failed[0]["total"] - 1)
        self.fake.fail_marker = None
        before = len(self.fake.calls)
        r = self.go("all")
        new = self.fake.calls[before:]
        self.assertEqual(len(new), 1)
        self.assertEqual([it["input"]["text"] for it in new[0]["body"]["items"]], ["そろそろ戻ろう"])
        self.assertTrue(all(c["ok"] for c in r["chapters"]))
        self.assertTrue(all(j["state"] == "succeeded" for j in self.batches()))

    def test_resume_after_restart_skips_done_batches(self):
        # the last batch of chapter 2 was running when the process died
        self.go("all")
        import sqlalchemy as sa
        from backend.store import jobs as t
        last = [j for j in self.batches()][-1]
        with self.store.engine.begin() as c:  # pretend it was mid-flight and its audio never landed
            c.execute(sa.update(t).where(t.c.id == last["id"]).values(state="running"))
        for p in (self.root / self.work / "audio").glob("c002-u00004*"):
            p.unlink()
        self.assertEqual(jobs.recover_after_restart(self.store), 1)
        before = len(self.fake.calls)
        r = self.go("all")
        self.assertEqual(len(self.fake.calls) - before, 1)
        self.assertTrue(all(c["ok"] for c in r["chapters"]))

    def test_ensemble_retries_only_invalid_voice_and_resamples_without_replacing_valid_source(self):
        import io
        import wave

        def wav(rate, sample):
            data = io.BytesIO()
            with wave.open(data, "wb") as out:
                out.setparams((1, 2, rate, 0, "NONE", ""))
                out.writeframes(sample * (rate // 10))
            return data.getvalue()

        self.store.save_book("local", self.work, book("「おーい」"))
        line, = utterances.split_book(self.store.get_book("local", self.work))
        first = wav(24000, b"\x00\x20")
        second = wav(48000, b"\x00\x10")
        for n, bad in enumerate([wav(48000, bytes(2)), second[:44], second[:-100]]):
            with self.subTest(case=n):
                voices = (f"a{n}", f"b{n}")
                self.s = generate.GenerateSettings("narrator", voices={line["id"]: voices})
                clips = iter([first, bad, second])

                def run():
                    return generate.run(self.store, "local", self.work, self.fake, lambda *_: next(clips),
                                        self.s, self.root, "host-job-1", "all")["chapters"][0]["ok"]

                self.assertFalse(run())
                dest = generate.audio_path(self.root, self.work, line, self.s)
                self.assertFalse(dest.exists())
                self.assertTrue(run())
                items = self.fake.calls[-1]["body"]["items"]
                self.assertEqual([x["input"]["voice_id"] for x in items], [voices[1]])
                with wave.open(str(dest)) as f:
                    self.assertEqual((f.getframerate(), f.getnframes()), (24000, 2400))
                for voice, source in zip(voices, (first, second)):
                    setting = generate.GenerateSettings(voice)
                    self.assertEqual(generate.audio_path(self.root, self.work, line, setting).read_bytes(), source)

    def test_ensemble_stop_between_host_requests_reuses_each_recording(self):
        # All eight takes belong to one quote and require three calls with batch_size=3.
        self.store.save_book("local", self.work, book("「いっしょに！」"))
        line, = utterances.split_book(self.store.get_book("local", self.work))
        voices = tuple(f"v{i}" for i in range(8))
        self.s = generate.GenerateSettings("narrator", batch_size=3, voices={line["id"]: voices})
        report = generate.run(self.store, "local", self.work, self.fake, FakeSonicForge.fetch_audio,
                              self.s, self.root, "host-job-1", "all", should_stop=lambda: bool(self.fake.calls))
        self.assertTrue(report["stopped"])
        self.assertEqual(len(self.fake.calls), 1)
        self.assertFalse(generate.audio_path(self.root, self.work, line, self.s).exists())
        self.assertEqual({j["state"] for j in self._all()}, {"interrupted"})
        self.assertTrue(self.go("all")["chapters"][0]["ok"])
        sent = [item["input"]["voice_id"] for call in self.fake.calls for item in call["body"]["items"]]
        self.assertEqual(sent, list(voices))
        self.assertTrue(generate.audio_path(self.root, self.work, line, self.s).exists())

    def test_unavailable_route_stops_the_run_and_marks_failed(self):
        self.fake.unavailable = True
        r = self.go("all")
        self.assertIn("not_configured", r["aborted"])
        self.assertFalse(any(c["ok"] for c in r["chapters"]))
        self.assertEqual([j["state"] for j in self._all() if j["kind"] == "book"], ["failed"])
        self.fake.unavailable = False
        self.assertTrue(all(c["ok"] for c in self.go("all")["chapters"]))  # failed jobs are retried

    def test_voice_is_required(self):
        with self.assertRaises(ValueError):
            generate.GenerateSettings(narrator_voice_id="")
        with self.assertRaises(ValueError):
            generate.GenerateSettings(narrator_voice_id="v", batch_size=51)

    def test_export_m4b_has_chapter_marks(self):
        self.go("all")
        out = self.root / "book.m4b"
        self.assertEqual(generate.export_m4b(self.store, "local", self.work, out, "自作", self.s, self.root), 2)
        info = json.loads(subprocess.run(
            ["/usr/bin/ffprobe", "-v", "error", "-print_format", "json", "-show_chapters", str(out)],
            capture_output=True, check=True).stdout)
        self.assertEqual([c["tags"]["title"] for c in info["chapters"]], ["第一章　はじまり", "第二章　ひるま"])

    def test_export_with_only_first_chapter(self):
        self.go()
        out = self.root / "one.m4b"
        self.assertEqual(generate.export_m4b(self.store, "local", self.work, out, "自作", self.s, self.root), 1)


class HostRoute(unittest.TestCase):
    def make(self, handler, creds=lambda: "Bearer tok"):
        return HostDelegation("http://host.invalid", creds, transport=httpx.MockTransport(handler))

    def test_url_headers_body(self):
        seen = {}

        def handler(req):
            seen.update(url=str(req.url), auth=req.headers["authorization"], addon=req.headers["x-control-deck-addon-id"],
                        body=json.loads(req.content))
            return httpx.Response(200, json={"result": {"items": []}, "delegation": {"local_only": True}})
        out = self.make(handler).call("sonic-forge", "agent_tools", "sonic.generate.batch", {"items": [1]},
                                      job_id="hj1", grant_ids=("grant:g",), local_only=False)  # caller cannot lower it
        self.assertEqual(out, {"items": []})
        self.assertEqual(seen["url"], "http://host.invalid/api/v1/addon-runtime/tale-forge/delegate/sonic-forge/agent_tools/sonic.generate.batch")
        self.assertEqual((seen["auth"], seen["addon"]), ("Bearer tok", "tale-forge"))
        self.assertEqual(seen["body"], {"job_id": "hj1", "input": {"items": [1]}, "local_only": True, "grant_ids": ["grant:g"]})

    def test_refusals(self):
        def deny(req):
            return httpx.Response(403, json={"detail": {"code": "delegation_not_approved", "message": "no"}})
        with self.assertRaises(DelegationUnavailable):
            self.make(deny).call("sonic-forge", "agent_tools", "sonic.generate.batch", {}, job_id="j")
        with self.assertRaises(DelegationUnavailable):
            HostDelegation().call("sonic-forge", "agent_tools", "sonic.generate.batch", {}, job_id="j")
        with self.assertRaises(DelegationError):
            self.make(deny).call("sonic-forge", "agent", "sonic.generate.batch", {}, job_id="j")  # not a Host kind
        with self.assertRaises(DelegationError):
            self.make(deny).call("sonic-forge", "agent_tools", "sonic.generate.batch", {}, job_id="")

    def test_local_only_must_be_echoed(self):
        def handler(req):
            return httpx.Response(200, json={"result": {}, "delegation": {"local_only": False}})
        with self.assertRaises(DelegationError):
            self.make(handler).call("sonic-forge", "agent_tools", "sonic.generate.batch", {}, job_id="j")


if __name__ == "__main__":
    unittest.main()
