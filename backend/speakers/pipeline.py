"""The evaluated flow end to end (2026-12-18, docs/06 §3). Pure with respect to the database: it takes the book, the
people known beforehand and the lines a person decided, and returns characters and labels. Every model call goes
through `call` (cached per run), so running it again after a stop continues where it stopped.

  1 cast        K1 per chunk, K3 disguise look per chunk, name merging over the whole book (up to 3 rounds)
  2 attribution C5: per-chunk attribution + wide re-judging of the unsure ones (up to 2 rounds)
  3 style       fingerprints from the sure lines (C8), then attribution again with them
  4 disguise    K3 records, then the dedicated D stage
  5 tracking    exchange tracking with a 5-way vote (switch `tracking`)
  6 finish      confidences, evidence, "needs attention" (lowest confidence first)
"""
from dataclasses import dataclass, asdict

from . import attrib, cast as C, disguise, doc as D, roster, tracking

STAGES = ("cast", "attribution", "style", "disguise", "tracking", "finish")
SPECIAL_IDS = {"UNKNOWN": "_unknown", "MULTI": "_multi", "NONE": "_none"}
T_CONF_CAP = 0.85        # a line the vote changed is never "sure"


@dataclass
class Config:
    tracking: bool = True               # exchange tracking: on by default; the estimate is shown before starting
    attention_threshold: float = 0.9    # below this confidence a line needs attention (unknown always does)
    # 1 unless the user chose: a model on the other machine, and Strata on this one, do not add up with more calls at once
    # (measured 2026-12 in ControlDeck: parallel slots do not raise the total for Strata). The Host's model list tells no slots.
    parallel: int = 1
    rounds: int = 2                     # attribution passes with wide re-judging (evaluated: 2)
    merge_rounds: int = 3

    @classmethod
    def from_dict(cls, d: dict | None):
        d = d or {}
        keep = {k: d[k] for k in asdict(cls()) if k in d}
        c = cls(**keep)
        c.parallel = max(1, min(int(c.parallel), 8))
        c.rounds = max(1, min(int(c.rounds), 3))
        c.attention_threshold = max(0.0, min(float(c.attention_threshold), 1.0))
        return c


def analyze(call, doc: D.Doc, cfg: Config, seeds: list, fixed: dict, progress=lambda stage: None,
            human_lines: dict | None = None) -> dict:
    """seeds: known people (cast entries with `id`); fixed: qid -> seed name decided by a person.
    Returns {cast, rows: qid -> row, evidence: qid -> list, records, stats}."""
    stats = {"quotes": len(doc.quotes)}
    chunks = D.chunks(doc)
    if not doc.quotes:
        return {"cast": [dict(s) for s in seeds], "rows": {}, "evidence": {}, "records": [], "stats": stats}
    par = cfg.parallel
    quote_text = {q.qid: q.text for q in doc.quotes}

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
    rows, cast, h1 = attrib.c5(call, doc, chunks, cast, fixed, par, rounds=cfg.rounds, stage="C5")

    progress("style")
    sure = {q: r for q, r in rows.items() if r["speaker"] not in attrib.SPECIAL}
    stats["fingerprints"] = C.add_fingerprints(cast, sure, quote_text, human_lines=human_lines)
    rows, cast, h2 = attrib.c5(call, doc, chunks, cast, fixed, par, rounds=cfg.rounds, stage="C8_C5")
    stats["attribution"] = {"pass1": h1, "pass2": h2}

    progress("disguise")
    with_k3 = disguise.apply_records(rows, cast, k3_records, doc)
    verdict, recs, dstats = disguise.run(call, doc, cast, rows, par)
    final = disguise.apply_verdicts(with_k3, rows, verdict, recs)
    stats["disguise"] = {"k3_records": len(k3_records), "separate_roles": len(separate), **dstats}

    if cfg.tracking:
        progress("tracking")
        protected = set(fixed) | {q for q, r in final.items() if r.get("persona")}
        changes, conflicts, tstats = tracking.run(call, doc, cast, final, protected, par)
        for q, name in changes.items():
            final[q].update(speaker=name, persona=None, reason="T")
        for q in conflicts.union(changes):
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
