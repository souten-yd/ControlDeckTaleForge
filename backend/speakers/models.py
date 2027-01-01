"""Which of the listed LLMs judges speakers best, by measurement.

One table, one rule: a family nobody measured is never recommended, and the user's own choice always wins. The share is
of 1,543 hand-labelled lines of five books under the same prompts (docs/06 section 3.5); it moves only with a new measurement.
"""
import re

# (what the alias or the display name contains, share of lines judged right)
MEASURED: tuple[tuple[str, float], ...] = ()


def accuracy(model: dict) -> float | None:
    for pattern, share in MEASURED:
        if re.search(pattern, f"{model['alias']} {model['display_name']}", re.I):
            return share
    return None


def recommend(models: list[dict]) -> str:
    """The alias of the most accurate measured model ("" when none of them was measured); a running one wins a tie."""
    known = [(accuracy(m), m["loaded"], m["alias"]) for m in models]
    known = [k for k in known if k[0] is not None]
    return max(known, key=lambda k: k[:2])[2] if known else ""
