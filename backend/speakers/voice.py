"""Which character's voice reads a line, given the voice policy of its (true) speaker.

identity                  the true person's voice, always (default: a disguised person is read by the real voice,
                          also before the reveal)
appearance_then_identity  the appearance's voice until the line where the identity is revealed, then the true person
per_persona               each appearance has its own voice (the persona is a character of its own)

Unknown / not-a-line lines are read by the narrator; a crowd is its own subject `_multi`.
"""
POLICIES = ("identity", "appearance_then_identity", "per_persona")
NARRATOR = "narrator"


def resolve_id(chars: dict, cid: str | None) -> str | None:
    seen = set()
    while cid in chars and chars[cid].get("merged_into") and cid not in seen:
        seen.add(cid)
        cid = chars[cid]["merged_into"]
    return cid


def subject(label: dict, chars: dict, order: dict) -> str:
    """label: a stored label row; chars: id -> character row; order: utt_id -> reading index."""
    sp = label["speaker"]
    if sp in ("_unknown", "_none"):
        return NARRATOR
    if sp == "_multi":
        return "_multi"
    spk = resolve_id(chars, sp)
    per = resolve_id(chars, label.get("persona"))
    if not per or per == spk:
        return spk
    policy = (chars.get(spk) or {}).get("voice_policy", "identity")
    if policy == "per_persona":
        return per
    if policy == "appearance_then_identity":
        rev = label.get("reveal_utt")
        if rev in order and order.get(label["utt_id"], 0) < order[rev]:
            return per
    return spk
