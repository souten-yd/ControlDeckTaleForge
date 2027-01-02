"""Tables of the CV studio (same SQLite file as the rest; every query is scoped by owner)."""
import sqlalchemy as sa

from ..store import meta

voices = sa.Table(
    "cv_voices", meta,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("owner", sa.String, nullable=False),
    sa.Column("name", sa.String, nullable=False),
    sa.Column("shelf", sa.String, nullable=False),          # library (shared by every series) | series
    sa.Column("series_id", sa.String),                      # set when shelf = series
    sa.Column("method", sa.String, nullable=False),         # description | reference | existing
    sa.Column("description", sa.Text, nullable=False, default=""),   # the caption the voice was designed from
    sa.Column("sample_text", sa.Text, nullable=False, default=""),   # what the sample says
    sa.Column("base_voice_id", sa.String),                  # method = existing: the SonicForge voice it points at
    sa.Column("voice_id", sa.String, nullable=False),       # SonicForge voice (the voice itself lives there)
    sa.Column("rev", sa.Integer, nullable=False, default=1),  # +1 each time this CV is given another voice
    sa.Column("seed", sa.Integer),
    sa.Column("engine", sa.String, nullable=False, default="tts.irodori"),
    sa.Column("rights_basis", sa.String, nullable=False),   # designed | own_voice | licensed | synthetic | sonicforge_voice
    sa.Column("rights_confirmed", sa.Integer, nullable=False, default=0),
    sa.Column("note", sa.Text, nullable=False, default=""),
    sa.Column("fake", sa.Integer, nullable=False, default=0),
    sa.Column("created", sa.Float, nullable=False),
    sa.Column("updated", sa.Float, nullable=False),
)

drafts = sa.Table(
    "cv_drafts", meta,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("owner", sa.String, nullable=False),
    sa.Column("state", sa.String, nullable=False),          # running | ready | failed | canceled
    sa.Column("method", sa.String, nullable=False),
    sa.Column("input", sa.Text, nullable=False),            # JSON: what the user asked for
    sa.Column("candidates", sa.Text, nullable=False),       # JSON list: what can be listened to
    sa.Column("voice_id", sa.String),                       # already registered in SonicForge (reference / existing)
    sa.Column("phase", sa.String, nullable=False, default=""),
    sa.Column("done", sa.Integer, nullable=False, default=0),
    sa.Column("total", sa.Integer, nullable=False, default=0),
    sa.Column("error", sa.String),
    sa.Column("created", sa.Float, nullable=False),
    sa.Column("updated", sa.Float, nullable=False),
)

# The cast. The key is series (or, for a book outside any series, the work) + the character's name: never the text
# revision, so fixing one character of the book keeps every voice (docs/06 §4).
cast = sa.Table(
    "cv_cast", meta,
    sa.Column("owner", sa.String, primary_key=True),
    sa.Column("scope", sa.String, primary_key=True),        # "series:<id>" | "work:<id>"
    sa.Column("name", sa.String, primary_key=True),
    sa.Column("cv_id", sa.String, nullable=False),
    sa.Column("updated", sa.Float, nullable=False),
)

# Which bindings the server chose by itself ("auto cast"). A binding with no row here, or whose row names another CV,
# was chosen by a person (so was every binding made before this table existed): a redo never replaces those unasked.
cast_auto = sa.Table(
    "cv_cast_auto", meta,
    sa.Column("owner", sa.String, primary_key=True),
    sa.Column("scope", sa.String, primary_key=True),
    sa.Column("name", sa.String, primary_key=True),
    sa.Column("cv_id", sa.String, nullable=False),
    sa.Column("at", sa.Float, nullable=False),
)

cast_history = sa.Table(
    "cv_cast_history", meta,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("owner", sa.String, nullable=False),
    sa.Column("scope", sa.String, nullable=False),
    sa.Column("name", sa.String, nullable=False),
    sa.Column("old_cv", sa.String),
    sa.Column("new_cv", sa.String),
    sa.Column("at", sa.Float, nullable=False),
)
