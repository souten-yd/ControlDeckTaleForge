"""Shorthands for tests that need one step of the production flow (backend/flow.py) carried out.

The single starts of earlier versions (speaker analysis, auto cast, "generate first/all") are gone; a test that only
needs "the narration of this book" asks the flow for exactly that step. Each helper returns the HTTP response of the
start request; `wait` blocks until the book's run has ended (done, paused or failed)."""


def _post(c, work_id, body, headers):
    return c.post(f"/api/works/{work_id}/flow", json=body, headers=headers or {})


def analyse(c, work_id, *, fresh=False, part=None, chapters="all", headers=None, **options):
    """The `speakers` step alone. `fresh`: judge again (the earlier "fresh": true)."""
    body = {"from": "speakers", "to": "speakers", "mode": "redo" if fresh or part else "continue", "part": part,
            "chapters": chapters, "options": options or None}
    return _post(c, work_id, body, headers)


def autocast(c, work_id, *, people=None, redo=False, headers=None, **options):
    """The `voices` step alone."""
    return _post(c, work_id, {"from": "voices", "to": "voices", "mode": "redo" if redo else "continue", "people": people,
                              "options": options or None}, headers)


def narrate(c, work_id, chapters="all", *, redo=False, headers=None, **options):
    """The `narration` step alone. `chapters`: "all", "preview" (the earlier scope "first") or indexes."""
    return _post(c, work_id, {"from": "narration", "to": "narration", "mode": "redo" if redo else "continue",
                              "chapters": chapters, "options": options or None}, headers)


def export(c, work_id, *, redo=False, headers=None):
    """The `export` step alone (the M4B of the chapters there are)."""
    return _post(c, work_id, {"from": "export", "to": "export", "mode": "redo" if redo else "continue"}, headers)


def wait(app, work_id, timeout=60.0):
    app.state.flow.wait(work_id, timeout)


def flow(c, work_id):
    return c.get(f"/api/works/{work_id}/flow").json()
