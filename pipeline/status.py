#!/usr/bin/env python3
"""AI Nieuws — staat de podcast aan of op pauze?

De app schrijft status.json (repo-root):
  {"paused": true, "until": "2026-12-14" | null, "updatedAt": "..."}
`until` is de eerste dag waarop er weer gemaakt mag worden; null = tot hervatten.

Gebruik:  python3 status.py   → exit 0 en 'ACTIEF', of exit 3 en 'GEPAUZEERD …'
"""

import datetime as dt
import json
import sys
from pathlib import Path

STATUS_PATH = Path(__file__).resolve().parent.parent / "status.json"


def pause_reason(today: dt.date | None = None) -> str | None:
    """Geeft een omschrijving terug als de podcast gepauzeerd is, anders None."""
    today = today or dt.date.today()
    try:
        status = json.loads(STATUS_PATH.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return None
    if not status.get("paused"):
        return None
    until = status.get("until")
    if not until:
        return "gepauzeerd tot hervatten"
    try:
        until_date = dt.date.fromisoformat(until[:10])
    except ValueError:
        return f"gepauzeerd (ongeldige einddatum '{until}')"
    if today >= until_date:
        return None
    return f"gepauzeerd tot {until_date.isoformat()}"


if __name__ == "__main__":
    reason = pause_reason()
    if reason:
        print(f"GEPAUZEERD: {reason}")
        sys.exit(3)
    print("ACTIEF")
