"""Offline character/speaker candidate contract; no production adapter."""
from dataclasses import dataclass
from hashlib import sha256
from hmac import compare_digest
from typing import Literal, Protocol
import unicodedata


@dataclass(frozen=True)
class Scope:
    owner: str
    project: str
    source_rev: str


@dataclass(frozen=True)
class SourceChunk:
    page: int
    start: int
    text: str


@dataclass(frozen=True)
class Grant:
    scope: Scope
    page: int
    start: int
    text_digest: str
    expiry: int
    audience: str
    local_only: bool


@dataclass(frozen=True)
class Suggested:
    category: Literal["character", "speaker"]
    name: str
    start: int
    end: int
    quote: str


@dataclass(frozen=True)
class Candidate:
    category: Literal["character", "speaker"]
    name: str
    page: int
    start: int
    end: int
    quote: str


class AccessDenied(Exception):
    pass


class InvalidEvidence(Exception):
    pass


class LocalInference(Protocol):
    def infer(self, *, passage: str, policy: Literal["local_only"]) -> list[Suggested]:
        ...


def analyze(
    *, actor: Scope, grant: Grant, chunk: SourceChunk, clock: int, gateway: LocalInference
) -> tuple[Candidate, ...]:
    # Grant, clock and actor must come from an independently trusted adapter.
    # Never construct them from a JSON request.
    if (actor != grant.scope or grant.audience != "taleforge:story-analysis"
            or grant.local_only is not True or clock >= grant.expiry
            or not actor.owner or not actor.project or not actor.source_rev):
        raise AccessDenied("Invalid analysis scope")
    if (chunk.page < 1 or chunk.start < 0 or not 1 <= len(chunk.text) <= 4000
            or (chunk.page, chunk.start) != (grant.page, grant.start)
            or not compare_digest(sha256(chunk.text.encode()).hexdigest(), grant.text_digest)):
        raise AccessDenied("Source chunk does not match grant")
    proposals = gateway.infer(passage=chunk.text, policy="local_only")
    if type(proposals) is not list or len(proposals) > 64:
        raise InvalidEvidence("Invalid candidate list")
    result = []
    for item in proposals:
        if (
            type(item) is not Suggested or item.category not in ("character", "speaker")
            or type(item.start) is not int or type(item.end) is not int
            or not 0 <= item.start < item.end <= len(chunk.text)
            or item.end - item.start > 500
            or not isinstance(item.name, str) or not 1 <= len(item.name.strip()) <= 80
            or not isinstance(item.quote, str)
            or chunk.text[item.start:item.end] != item.quote
        ):
            raise InvalidEvidence("Expected verbatim evidence within source chunk")
        result.append(Candidate(item.category, item.name.strip(), chunk.page,
                                chunk.start + item.start, chunk.start + item.end, item.quote))
    return tuple(dict.fromkeys(result))


def review_same_name(candidates: tuple[Candidate, ...]) -> dict[str, tuple[Candidate, ...]]:
    """Return review buckets, never merge identities or resolve speakers."""
    groups: dict[str, list[Candidate]] = {}
    if len(candidates) > 4096:
        raise InvalidEvidence("Too many candidates in one review")
    for item in candidates:
        if item.category == "character":
            key = unicodedata.normalize("NFKC", item.name).casefold()
            groups.setdefault(key, []).append(item)
    return {name: tuple(dict.fromkeys(items)) for name, items in groups.items()
            if len(set(items)) > 1}
