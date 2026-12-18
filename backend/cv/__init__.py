"""CV studio (docs/06 §4): voices made through SonicForge, kept on shelves (library / one series), and cast to
characters by series + character name.

  tables.py   the voice ledger, the drafts (a voice being made), the cast (series/work + name -> voice) and its history
  service.py  making (Host Job + delegation), listening, saving, the shelves, casting and what a change costs
  routes.py   HTTP API (`/api/cv/…`, `/api/works/{id}/speakers/cast-voices`)
"""
