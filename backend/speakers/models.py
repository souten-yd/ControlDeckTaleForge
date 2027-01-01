"""Which of the listed LLMs judges speakers best, by measurement.

One table, one rule: a family nobody measured is never recommended, and the user's own choice always wins.
Share: of 1,162 hand-labelled lines of one modern novel, one reading with how people speak, the same people list
and prompts for all (2027-01-02, docs/06 section 3.5). Seconds: that whole reading on this machine's GPU.
"""
import re

# (what the alias or the display name contains, share of lines judged right, seconds). The first match counts.
MEASURED: tuple[tuple[str, float, int], ...] = (
    (r"qwen-?3\.8-flash|qwen-flash-next", 0.985, 503),
    (r"deepseek-v?4\.1-flash|deepseek-1214", 0.984, 2364),
    (r"glm-5\.3-flash.*derisked|glm-m-derisked", 0.904, 3140),
    (r"glm-5\.3-flash|glm-m\b", 0.982, 1292),
    (r"mistral-?\s?5-?\s?nano", 0.971, 157),
    (r"qwen-?4-35b", 0.966, 304),
    (r"mistral-?\s?5-?\s?flash", 0.853, 1396),
)
SECOND_MIN = 0.95      # a weaker reader marks lines at random


def _family(model: dict) -> tuple[str, float, int] | None:
    return next((row for row in MEASURED if re.search(row[0], f"{model['alias']} {model['display_name']}", re.I)), None)


def accuracy(model: dict) -> float | None:
    row = _family(model)
    return row[1] if row else None


def second(models: list[dict], first: str) -> dict | None:
    """Another measured family than `first` for the second reading: the quickest good one. Behind the best reader the
    slower and stronger ones pointed at no more of its mistakes (9 of 18) than the quickest (12 of 18)."""
    mine = [_family(m) for m in models if m["alias"] == first]
    rest = [m for m in models if mine and (row := _family(m)) and row != mine[0] and row[1] >= SECOND_MIN]
    return min(rest, key=lambda m: (_family(m)[2], not m["loaded"]), default=None)


def recommend(models: list[dict]) -> str:
    """The alias of the most accurate measured model ("" when none of them was measured); a running one wins a tie."""
    known = [(accuracy(m), m["loaded"], m["alias"]) for m in models]
    known = [k for k in known if k[0] is not None]
    return max(known, key=lambda k: k[:2])[2] if known else ""
