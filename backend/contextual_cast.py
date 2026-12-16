"""Offline local-only inference/review port; never authorizes its own inputs."""
from dataclasses import dataclass
from hashlib import sha256
from hmac import compare_digest
from typing import Literal, Protocol

from cv_store import Binding, CastStore, valid
from story_evidence import AccessDenied, Grant, InvalidEvidence, Scope, SourceChunk


@dataclass(frozen=True)
class Span:
    start: int
    end: int
    quote: str


@dataclass(frozen=True)
class Person:
    person_id: str
    canonical: str
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True)
class Proposal:
    kind: Literal['person', 'alias', 'speaker']
    surface: str
    person_id: str | None
    evidence: Span
    turn: Span | None = None
    delivery: str = 'neutral'


@dataclass(frozen=True)
class ReviewBatch:
    scope: Scope
    roster: tuple[Person, ...]
    page: int
    start: int
    digest: str
    proposals: tuple[Proposal, ...]


@dataclass(frozen=True)
class PlannedTurn:
    page: int
    start: int
    end: int
    person_id: str
    binding: Binding | None
    delivery: str


class LocalCastInference(Protocol):
    def infer_cast(self, *, passage: str, roster: tuple[Person, ...],
                   policy: Literal['local_only']) -> list[Proposal]:
        ...


def _span(passage, s):
    return (type(s) is Span and type(s.start) is int and type(s.end) is int
            and 0 <= s.start < s.end <= len(passage) and s.end-s.start <= 1000
            and type(s.quote) is str and s.quote == passage[s.start:s.end])


def _name(s):
    return type(s) is str and 1 <= len(s) <= 80 and s.strip() == s


def propose(*, actor: Scope, grant: Grant, chunk: SourceChunk, clock: int,
            roster: tuple[Person, ...], gateway: LocalCastInference) -> ReviewBatch:
    """Provide reviewed roster and whole contiguous window to a trusted local adapter."""
    if (actor != grant.scope or not all(valid(x) for x in
            (actor.owner, actor.project, actor.source_rev))
            or grant.audience != 'taleforge:contextual-cast'
            or grant.local_only is not True or clock >= grant.expiry
            or (chunk.page, chunk.start) != (grant.page, grant.start)
            or chunk.page < 1 or chunk.start < 0 or not 1 <= len(chunk.text) <= 4000
            or not compare_digest(sha256(chunk.text.encode()).hexdigest(), grant.text_digest)):
        raise AccessDenied('Invalid contextual-cast grant')
    if len(roster) > 64 or any(type(p) is not Person or not valid(p.person_id)
            or p.person_id in ('narrator', 'unknown') or not _name(p.canonical)
            or type(p.aliases) is not tuple or len(p.aliases) > 16
            or not all(map(_name, p.aliases)) for p in roster):
        raise InvalidEvidence('Invalid reviewed roster')
    ids = {p.person_id for p in roster}
    if len(ids) != len(roster):
        raise InvalidEvidence('Duplicate person ID')
    raw = gateway.infer_cast(passage=chunk.text, roster=roster, policy='local_only')
    if type(raw) is not list or len(raw) > 64:
        raise InvalidEvidence('Invalid proposals')
    for p in raw:
        if (type(p) is not Proposal or p.kind not in ('person', 'alias', 'speaker')
                or not _name(p.surface) or not _span(chunk.text, p.evidence)
                or p.surface not in p.evidence.quote
                or p.person_id is not None and (not valid(p.person_id) or p.person_id not in ids)
                or p.kind == 'person' and p.person_id is not None
                or p.kind == 'alias' and p.person_id is None
                or p.kind == 'speaker' and (not _span(chunk.text, p.turn)
                    or len(p.turn.quote) < 3 or dict(zip('「『“"', '」』”"')).get(p.turn.quote[0]) != p.turn.quote[-1])
                or p.kind != 'speaker' and p.turn is not None
                or p.delivery not in ('neutral', 'whisper', 'tense', 'warm')):
            raise InvalidEvidence('Invalid proposal evidence')
    return ReviewBatch(actor, roster, chunk.page, chunk.start, grant.text_digest, tuple(raw))


@dataclass(frozen=True)
class ReviewedTurn:
    source: SourceChunk
    batch: ReviewBatch
    turn: Span
    confirmed: Proposal | None


def plan_turns(*, actor: Scope, turns: tuple[ReviewedTurn, ...],
               cast: CastStore) -> tuple[PlannedTurn, ...]:
    if not 1 <= len(turns) <= 10000:
        raise InvalidEvidence('Invalid render batch size')
    if any(t.batch.scope != actor for t in turns):
        raise AccessDenied('Render batch scope mismatch')
    # Pin one revision/version snapshot for the whole render, including all scenes.
    bindings = {b.slot: b for b in cast.bindings(actor=actor, project=actor)}
    if any(t.batch.roster != turns[0].batch.roster for t in turns):
        raise InvalidEvidence('Use one reviewed roster throughout a render')
    planned = tuple(_plan(actor, t.source, t.batch, t.turn, t.confirmed, bindings) for t in turns)
    ordered = sorted(planned, key=lambda t: (t.page, t.start, t.end))
    if any(a.page == b.page and a.end > b.start for a, b in zip(ordered, ordered[1:])):
        raise InvalidEvidence('Duplicate or conflicting render spans')
    return planned


def _plan(actor, current, batch, turn, confirmed, bindings):
    """confirmed must be a trusted semantic review decision, not a model score or client input."""
    if (actor != batch.scope or (current.page, current.start) != (batch.page, batch.start)
            or not compare_digest(sha256(current.text.encode()).hexdigest(), batch.digest)
            or not _span(current.text, turn)):
        raise AccessDenied('Stale or mismatched reviewed turn')
    if confirmed is not None and (confirmed not in batch.proposals or confirmed.kind != 'speaker'
                                   or confirmed.turn != turn):
        raise InvalidEvidence('Decision is not a proposal for this turn')
    identity = confirmed.person_id if confirmed and confirmed.person_id is not None else 'unknown'
    binding = bindings.get(identity) if identity != 'unknown' else None
    return PlannedTurn(batch.page, batch.start+turn.start, batch.start+turn.end,
                       identity, binding, confirmed.delivery if confirmed else 'neutral')


def parse_proposals(payload: str) -> list[Proposal]:
    """Decode only bounded typed output after independently verified local inference."""
    import json

    def unique(entries):
        out = {}
        for key, value in entries:
            if key in out:
                raise InvalidEvidence('Duplicate output key')
            out[key] = value
        return out

    if type(payload) is not str or not 1 <= len(payload) <= 100_000:
        raise InvalidEvidence('Invalid encoded proposals')
    try:
        rows = json.loads(payload, object_pairs_hook=unique)
    except (ValueError, RecursionError):
        raise InvalidEvidence('Malformed proposal JSON') from None
    if type(rows) is not list or len(rows) > 64:
        raise InvalidEvidence('Invalid JSON proposal list')

    def decode_span(value):
        if type(value) is not dict or set(value) != {'start', 'end', 'quote'}:
            raise InvalidEvidence('Malformed JSON evidence')
        if type(value['start']) is not int or type(value['end']) is not int or type(value['quote']) is not str:
            raise InvalidEvidence('Invalid JSON evidence types')
        return Span(**value)

    result = []
    for row in rows:
        if type(row) is not dict or set(row) != {'kind', 'surface', 'person_id', 'evidence', 'turn', 'delivery'}:
            raise InvalidEvidence('Malformed JSON proposal')
        if (any(type(row[k]) is not str for k in ('kind', 'surface', 'delivery'))
                or (row['person_id'] is not None and type(row['person_id']) is not str)):
            raise InvalidEvidence('Invalid JSON proposal types')
        result.append(Proposal(row['kind'], row['surface'], row['person_id'], decode_span(row['evidence']),
                               decode_span(row['turn']) if row['turn'] is not None else None, row['delivery']))
    return result
