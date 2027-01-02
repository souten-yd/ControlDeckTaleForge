"""The evaluated flow end to end (2026-12-18, docs/06 §3). Pure with respect to the database: it takes the book, the
people known beforehand and the lines a person decided, and returns characters and labels. Every model call goes
through `call` (cached per run), so running it again after a stop continues where it stopped.

  1 cast        K1 per chunk, K3 disguise look per chunk, name merging over the whole book (up to 3 rounds)
  2 attribution C5: per-chunk attribution + wide re-judging of the unsure ones (up to 2 rounds)
  3 style       how each person speaks, from the sure lines (C8), then attribution again with it; the lines on which the
                two passes differ get a closer look
  4 disguise    K3 records, then the dedicated D stage
  5 tracking    exchange tracking with a 5-way vote (switch `tracking`, off by default)
  6 finish      confidences, evidence, "needs attention" (lowest confidence first)
"""
from dataclasses import dataclass, asdict

from .ai import AIError
from . import attrib, cast as C, disguise, doc as D, roster, tracking

STAGES = ("cast", "attribution", "style", "disguise", "tracking", "finish")
SPECIAL_IDS = {"UNKNOWN": "_unknown", "MULTI": "_multi", "NONE": "_none"}
T_CONF_CAP = 0.85        # a line the vote changed is never "sure"


@dataclass
class Config:
    # Exchange tracking: off by default. On 432 hand-labelled lines of a long novel it changed 12 and was right on 6, for about
    # five times the time (2027-01, docs/06 section 3). It stays for books that are mostly bare dialogue.
    tracking: bool = False
    attention_threshold: float = 0.9    # below this confidence a line needs attention (unknown always does)
    # 1 unless the user chose: a model on the other machine, and Strata on this one, do not add up with more calls at once
    # (measured 2026-12 in ControlDeck: parallel slots do not raise the total for Strata). The Host's model list tells no slots.
    parallel: int = 1
    rounds: int = 1                     # per pass; the pass with how people speak is the second look at every line
    merge_rounds: int = 3
    second: bool = True                 # a quick other model makes the first pass, when one is registered and measured

    @classmethod
    def from_dict(cls, d: dict | None):
        d = d or {}
        keep = {k: d[k] for k in asdict(cls()) if k in d}
        c = cls(**keep)
        c.parallel = max(1, min(int(c.parallel), 8))
        c.rounds = max(1, min(int(c.rounds), 3))
        c.attention_threshold = max(0.0, min(float(c.attention_threshold), 1.0))
        return c


PARTS = ("cast", "attribution", "style", "disguise", "tracking")      # the stages that call the model, in order


def part_of(stage: str) -> str:
    """The part a recorded call belongs to, from its stage name (K1, K3_merge, C5_r0, C8_C5_wide0, D_scan, T_track ...)."""
    return ("cast" if stage.startswith("K") else "style" if stage.startswith("C8") else "attribution" if stage.startswith("C5")
            else "disguise" if stage.startswith("D_") else "tracking")


def analyze(call, doc: D.Doc, cfg: Config, seeds: list, fixed: dict, progress=lambda stage: None,
            human_lines: dict | None = None, scope: set | None = None, trial: bool = False) -> dict:
    """seeds: known people (cast entries with `id`); fixed: qid -> seed name decided by a person.
    `scope`: the quotes to judge (a run over some chapters). The people are still looked for in the whole book; from the
    attribution on only the chunks that hold a quote of the scope are read, and only those quotes get a row. None (the
    whole book) makes exactly the calls it made before `scope` existed.
    `trial` (with a scope): the people are looked for only in the chunks that hold a quote of the scope too, so a first
    listen to the opening of a long book does not wait for the whole book. Its requests for those chunks are the ones a
    run over the whole book makes.
    Returns {cast, rows: qid -> row, evidence: qid -> list, records, stats}."""
    stats = {"quotes": len(doc.quotes)}
    chunks = D.chunks(doc)
    if not doc.quotes:
        return {"cast": [dict(s) for s in seeds], "rows": {}, "evidence": {}, "records": [], "stats": stats}
    par = cfg.parallel
    quote_text = {q.qid: q.text for q in doc.quotes}
    if trial and scope is not None:
        chunks = [ch for ch in chunks if scope.intersection(ch["ids"])]

    progress("cast")
    k1 = C.k1(call, doc, chunks, par)
    dcands = C.disguise_candidates(call, chunks, par)
    separate = C.separate_roles(k1, dcands)
    k1 = roster.tidy(k1)
    guard = roster.Guard(k1, doc.text)
    cast = C.merge(call, k1, seeds, cfg.merge_rounds, separate=separate, guard=guard)
    cast = [c for c in cast if c.get("speaks", True)]
    roster.clean_aliases(cast, guard, keep={s["name"]: s.get("aliases", []) for s in seeds})
    cast += [e for e in roster.extras() if all(c["name"] != e["name"] for c in cast)]
    for c in cast:
        c["style"] = C.style_text(c.get("fingerprint")) if c.get("fingerprint") else ""
    k3_records = C.consolidate_disguise(call, dcands)
    stats["cast_k3"] = len(cast)

    progress("attribution")
    spans = None
    if scope is not None:
        chunks = [{**ch, "ids": [q for q in ch["ids"] if q in scope]} for ch in chunks if scope.intersection(ch["ids"])]
        fixed = {q: n for q, n in fixed.items() if q in scope}
        spans = [(doc.by_qid[q].m_start, doc.by_qid[q].m_end) for q in sorted(scope) if q in doc.by_qid]
        stats["scope"] = len(scope)
    # Two models err in different places: where they agree 99.5% of the lines were right, and 12 of the better one's 18
    # mistakes were among the 4% on which they differ. So a quick model reads first, and the chosen one reads after it.
    quick = call.second_reader() if cfg.second and hasattr(call, "second_reader") else None
    try:
        first, cast, h1 = attrib.c5(quick or call, doc, chunks, cast, fixed, par, rounds=cfg.rounds, stage="C5")
    except AIError as e:
        if not quick:
            raise
        quick, stats["second_error"] = None, e.code      # a help, not a condition: the chosen model reads both times
        first, cast, h1 = attrib.c5(call, doc, chunks, cast, fixed, par, rounds=cfg.rounds, stage="C5")
    stats["readers"] = 2 if quick else 1

    progress("style")
    sure = {q: r for q, r in first.items() if r["speaker"] not in attrib.SPECIAL}
    stats["fingerprints"] = C.add_fingerprints(cast, sure, quote_text, human_lines=human_lines)
    rows, cast, h2 = attrib.c5(call, doc, chunks, cast, fixed, par, rounds=cfg.rounds, stage="C8_C5")
    stats["settled"] = attrib.settle(call, doc, cast, [first], rows, fixed, par)
    stats["attribution"] = {"pass1": h1, "pass2": h2}

    progress("disguise")
    with_k3 = disguise.apply_records(rows, cast, k3_records, doc)
    verdict, recs, dstats = disguise.run(call, doc, cast, rows, par, spans)
    final = disguise.apply_verdicts(with_k3, rows, verdict, recs)
    if scope is not None:          # a chunk cut in half names every quote it holds: only the ones asked for are kept
        final = {q: r for q, r in final.items() if q in scope}
    stats["disguise"] = {"k3_records": len(k3_records), "separate_roles": len(separate), **dstats}

    if cfg.tracking:
        progress("tracking")
        protected = set(fixed) | {q for q, r in final.items() if r.get("persona")}
        changes, conflicts, tstats = tracking.run(call, doc, cast, final, protected, par, scope)
        for q, name in changes.items():
            if q in final:
                final[q].update(speaker=name, persona=None, reason="T")
        for q in conflicts.union(changes):
            if q in final:
                final[q]["conf"] = min(final[q]["conf"], T_CONF_CAP)
        stats["tracking"] = tstats

    progress("finish")
    evidence = {}
    for r in recs:
        for q, row in final.items():
            if row.get("reason") == "D" and row.get("persona") == r["A"] and row["speaker"] == r["T"]:
                evidence[q] = r["evidence"]
    stats["unknown"] = sum(r["speaker"] == "UNKNOWN" for r in final.values())
    return {"cast": cast, "rows": final, "evidence": evidence, "records": recs, "stats": stats}
