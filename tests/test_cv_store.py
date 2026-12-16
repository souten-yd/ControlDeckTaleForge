from dataclasses import replace
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from cv_store import CastConflict, CastDenied, CastStore, Scope, Voice


class CastTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dbfile = Path(tmp.name) / "cast.sqlite"
        self.conn = sqlite3.connect(self.dbfile)
        self.addCleanup(self.conn.close)
        self.store = CastStore(self.conn)
        self.scope = Scope("u1", "p1", "r1")
        self.voice = Voice("synth-fixture-jp", "r2", "irodori", "ja", True)

    def assign(self, **overrides):
        return self.store.assign(**(dict(actor=self.scope, project=self.scope, slot="narrator",
                                         expected_version=0, voice_id=self.voice.voice_id,
                                         catalog={self.voice.voice_id: self.voice},
                                         character_ids=frozenset(["char:1"])) | overrides))

    def test_persists_two_separate_slots_and_reopens(self):
        one = self.assign()
        two = self.assign(slot="char:1")
        other = sqlite3.connect(self.dbfile)
        self.addCleanup(other.close)
        self.assertEqual(CastStore(other).bindings(actor=self.scope, project=self.scope), (two, one))

    def test_scope_rejections(self):
        for key in ("owner", "project", "source_rev"):
            with self.assertRaises(CastDenied):
                self.assign(actor=replace(self.scope, **{key: "other"}))
        with self.assertRaises(CastDenied):
            self.store.bindings(actor=replace(self.scope, owner="other"), project=self.scope)
        self.assertEqual(self.store.bindings(actor=self.scope, project=self.scope), ())

    def test_voice_and_slot_validation(self):
        for change in (dict(engine="other"), dict(language="en"), dict(rights_approved=False)):
            with self.assertRaises(CastDenied):
                self.assign(catalog={self.voice.voice_id: replace(self.voice, **change)})
        with self.assertRaises(CastDenied):
            self.assign(slot="unreviewed-character")
        with self.assertRaises(CastDenied):
            self.assign(voice_id="no-such-voice")

    def test_optimistic_conflict_and_history(self):
        self.assign()
        with self.assertRaises(CastConflict):
            self.assign()
        updated = self.assign(expected_version=1, catalog={self.voice.voice_id: replace(self.voice, revision="r3")})
        self.assertEqual(updated.version, 2)
        self.assertEqual(self.conn.execute("SELECT voice_revision FROM cast_history ORDER BY version").fetchall(),
                         [("r2",), ("r3",)])
