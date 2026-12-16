"""Local casting store; production authentication/catalog adapters not implemented."""
from dataclasses import dataclass
import re
import sqlite3

from story_evidence import Scope


class CastDenied(Exception):
    pass


class CastConflict(Exception):
    pass


@dataclass(frozen=True)
class Voice:
    voice_id: str
    revision: str
    engine: str
    language: str
    rights_approved: bool


@dataclass(frozen=True)
class Binding:
    slot: str
    voice_id: str
    voice_revision: str
    version: int


def valid(identifier):
    return isinstance(identifier, str) and bool(re.fullmatch(r"[A-Za-z0-9._:-]{1,120}", identifier))


class CastStore:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self.db.execute("""CREATE TABLE IF NOT EXISTS cast_binding (
            owner TEXT, project TEXT, source_rev TEXT, slot TEXT,
            voice_id TEXT NOT NULL, voice_revision TEXT NOT NULL, version INTEGER NOT NULL,
            PRIMARY KEY (owner, project, source_rev, slot)) WITHOUT ROWID""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS cast_history (
            owner TEXT, project TEXT, source_rev TEXT, slot TEXT, version INTEGER,
            voice_id TEXT NOT NULL, voice_revision TEXT NOT NULL,
            PRIMARY KEY (owner, project, source_rev, slot, version)) WITHOUT ROWID""")
        self.db.commit()

    def _scope(self, actor, project):
        if actor != project or not all(valid(v) for v in (actor.owner, actor.project, actor.source_rev)):
            raise CastDenied("Casting scope mismatch")
        return (actor.owner, actor.project, actor.source_rev)

    def bindings(self, *, actor: Scope, project: Scope):
        key = self._scope(actor, project)
        return tuple(Binding(*row) for row in self.db.execute("""SELECT slot, voice_id, voice_revision, version
            FROM cast_binding WHERE owner=? AND project=? AND source_rev=? ORDER BY slot""", key))

    def assign(self, *, actor: Scope, project: Scope, slot: str, expected_version: int,
               voice_id: str, catalog: dict[str, Voice], character_ids: frozenset[str]):
        """Catalog and character IDs must be provided by an authenticated adapter."""
        key = self._scope(actor, project)
        if not valid(slot) or (slot != "narrator" and slot not in character_ids):
            raise CastDenied("Unknown cast slot")
        if type(expected_version) is not int or not 0 <= expected_version < 2**31:
            raise CastDenied("Invalid expected version")
        if not valid(voice_id):
            raise CastDenied("Invalid voice")
        voice = catalog.get(voice_id)
        if (voice is None or voice.voice_id != voice_id or not valid(voice.revision)
                or voice.engine != "irodori" or voice.language != "ja" or voice.rights_approved is not True):
            raise CastDenied("Only rights-approved Japanese Irodori voices are eligible")
        result = Binding(slot, voice_id, voice.revision, expected_version + 1)
        cur = self.db
        cur.execute("BEGIN IMMEDIATE")
        try:
            prior = cur.execute("""SELECT version FROM cast_binding
                WHERE owner=? AND project=? AND source_rev=? AND slot=?""", (*key, slot)).fetchone()
            if (prior[0] if prior else 0) != expected_version:
                raise CastConflict("Binding changed; reload the current version")
            row = (*key, slot, result.voice_id, result.voice_revision, result.version)
            cur.execute("""INSERT INTO cast_binding VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(owner, project, source_rev, slot) DO UPDATE SET
                voice_id=excluded.voice_id, voice_revision=excluded.voice_revision, version=excluded.version""", row)
            cur.execute("""INSERT INTO cast_history
                (owner, project, source_rev, slot, voice_id, voice_revision, version)
                VALUES (?, ?, ?, ?, ?, ?, ?)""", row)
            cur.commit()
        except BaseException:
            cur.rollback()
            raise
        return result
