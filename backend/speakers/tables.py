"""Tables of speaker analysis (same SQLite file as the rest; every query is scoped by owner)."""
import sqlalchemy as sa

from ..store import meta

runs = sa.Table(
    "speaker_runs", meta,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("owner", sa.String, nullable=False),
    sa.Column("work_id", sa.String, nullable=False),
    sa.Column("job_id", sa.String, nullable=False),       # the durable job (state, progress)
    sa.Column("config", sa.Text, nullable=False),         # JSON: switches fixed when the run starts (resume reuses them)
    sa.Column("input_rev", sa.String, nullable=False),    # digest of the utterances analysed
    sa.Column("stage", sa.String, nullable=False, default=""),
    sa.Column("summary", sa.Text),                        # JSON: counts when finished
    sa.Column("created", sa.Float, nullable=False),
    sa.Column("updated", sa.Float, nullable=False),
)

calls = sa.Table(
    "speaker_calls", meta,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("owner", sa.String, nullable=False),
    sa.Column("work_id", sa.String, nullable=False),
    sa.Column("run_id", sa.String, nullable=False),
    sa.Column("key", sa.String, nullable=False),
    sa.Column("stage", sa.String, nullable=False),
    sa.Column("label", sa.String, nullable=False, default=""),
    sa.Column("response", sa.Text, nullable=False),
    sa.Column("sec", sa.Float, nullable=False),
    sa.Column("chars_in", sa.Integer, nullable=False),
    sa.Column("chars_out", sa.Integer, nullable=False),
    sa.Column("thinking", sa.Integer, nullable=False),
    sa.Column("provenance", sa.Text),
    sa.Column("created", sa.Float, nullable=False),
    sa.UniqueConstraint("run_id", "key"),
)

characters = sa.Table(
    "speaker_characters", meta,
    sa.Column("work_id", sa.String, primary_key=True),
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("owner", sa.String, nullable=False),
    sa.Column("name", sa.String, nullable=False),
    sa.Column("aliases", sa.Text, nullable=False),         # JSON list
    sa.Column("note", sa.Text, nullable=False, default=""),
    sa.Column("fingerprint", sa.Text),                     # JSON: first person, endings, example, human examples
    sa.Column("voice_policy", sa.String, nullable=False, default="identity"),
    sa.Column("merged_into", sa.String),                   # reversible merge: set / cleared, nothing is deleted
    sa.Column("origin", sa.String, nullable=False),        # auto | human | ledger
    sa.Column("created", sa.Float, nullable=False),
)

labels = sa.Table(
    "speaker_labels", meta,
    sa.Column("work_id", sa.String, primary_key=True),
    sa.Column("utt_id", sa.String, primary_key=True),
    sa.Column("owner", sa.String, nullable=False),
    sa.Column("qid", sa.String, nullable=False),
    sa.Column("idx", sa.Integer, nullable=False),          # reading order of the quote
    sa.Column("speaker", sa.String, nullable=False),       # character id, or _unknown / _multi / _none
    sa.Column("surface", sa.String, nullable=False, default=""),  # the name the model wrote (for splitting a merge)
    sa.Column("persona", sa.String),                       # character id of the appearance when disguised
    sa.Column("reveal_utt", sa.String),                    # first utterance after the identity is revealed
    sa.Column("conf", sa.Float, nullable=False),
    sa.Column("source", sa.String, nullable=False),        # stage that decided it, or "human"
    sa.Column("evidence", sa.Text),                        # JSON list of {quote, pos}: verified against the text
    sa.Column("attention", sa.String),                     # null | unknown | low_confidence | neighbor_of_correction
    sa.Column("suspect_from", sa.String),                  # utt id of the correction that made this a candidate
    sa.Column("human", sa.Integer, nullable=False, default=0),
    sa.Column("auto_speaker", sa.String),                  # what the analysis said before a person changed it
    sa.Column("auto_persona", sa.String),
    sa.Column("run_id", sa.String),
    sa.Column("updated", sa.Float, nullable=False),
)

corrections = sa.Table(
    "speaker_corrections", meta,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("owner", sa.String, nullable=False),
    sa.Column("work_id", sa.String, nullable=False),
    sa.Column("utt_id", sa.String, nullable=False),
    sa.Column("old_speaker", sa.String),
    sa.Column("new_speaker", sa.String),
    sa.Column("old_persona", sa.String),
    sa.Column("new_persona", sa.String),
    sa.Column("text", sa.String, nullable=False),          # the line (first 40 characters): a fingerprint example
    sa.Column("at", sa.Float, nullable=False),
)

series = sa.Table(
    "series", meta,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("owner", sa.String, nullable=False),
    sa.Column("title", sa.String, nullable=False),
    sa.Column("author", sa.String, nullable=False, default=""),
    sa.Column("created", sa.Float, nullable=False),
)

series_works = sa.Table(
    "series_works", meta,
    sa.Column("work_id", sa.String, primary_key=True),
    sa.Column("owner", sa.String, nullable=False),
    sa.Column("series_id", sa.String, nullable=False),
)

series_characters = sa.Table(
    "series_characters", meta,
    sa.Column("series_id", sa.String, primary_key=True),
    sa.Column("name", sa.String, primary_key=True),
    sa.Column("owner", sa.String, nullable=False),
    sa.Column("aliases", sa.Text, nullable=False),
    sa.Column("note", sa.Text, nullable=False, default=""),
    sa.Column("fingerprint", sa.Text),
    sa.Column("voice_policy", sa.String, nullable=False, default="identity"),
    sa.Column("personas", sa.Text, nullable=False),        # JSON: names this person has appeared as in disguise
    sa.Column("corrections", sa.Integer, nullable=False, default=0),
    sa.Column("history", sa.Text, nullable=False),        # JSON: [{work_id, text, from, to, at}] (what people fixed)
    sa.Column("updated", sa.Float, nullable=False),
)

ensemble = sa.Table(
    "speaker_ensemble", meta,
    sa.Column("owner", sa.String, primary_key=True),
    sa.Column("work_id", sa.String, primary_key=True),
    sa.Column("utt_id", sa.String, primary_key=True),
    sa.Column("cv_id", sa.String, primary_key=True),
)
