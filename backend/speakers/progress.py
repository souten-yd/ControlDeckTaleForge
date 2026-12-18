"""How far a running analysis is, and how long it still takes. The one rule (the screen's demo has a copy in
frontend/src/cast/progress.ts, kept equal by tests/test_cast_parity.py).

Position = (stage number + the share of that stage's estimated calls already made) / number of stages. The rest is the
sum of the estimated seconds of the stages not yet finished (the current one only for its unfinished share). A stage with
no number makes the rest unknown (None), never a guess.
"""


def compute(stages: list, stage: str | None, tracking: bool, per_stage: dict, estimate: dict | None) -> dict:
    active = [s for s in stages if s != "tracking" or tracking]
    now = max(0, active.index(stage)) if stage in active else 0
    plan = {s["stage"]: s for s in (estimate or {}).get("stages", [])}

    def inside(s):
        target = (plan.get(s) or {}).get("calls") or 0
        made = (per_stage.get(s) or {}).get("calls") or 0
        return min(0.95, made / target) if target > 0 else 0.0

    current = active[now] if active else None
    value = min(0.99, (now + (inside(current) if current else 0.0)) / len(active)) if active else None
    rest = 0.0
    for s in active[now:]:
        if s == "finish":
            continue
        seconds = (plan.get(s) or {}).get("seconds")
        if seconds is None:
            rest = None
            break
        rest += seconds * (1 - inside(s)) if s == current else seconds
    return {"value": value, "rest_sec": None if estimate is None or rest is None else round(rest), "step": now + 1, "steps": len(active)}
