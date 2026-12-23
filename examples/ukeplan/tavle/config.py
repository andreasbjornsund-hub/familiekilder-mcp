"""Configuration: one JSON document, from a file or from an environment variable.

Order: env TAVLE_CONFIG_JSON (a Fly secret, so feed addresses never sit in the
image) -> file at env TAVLE_CONFIG -> /data/config.json -> ./config.json ->
sample/config.json (demo data, so the app always starts).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DEFAULTS = {
    "family_name": "Familien",
    "timezone": "Europe/Oslo",
    "children": [],  # [{"name": "Alida", "color": "#8e44ad", "aliases": ["J2017"]}]
    "weather": None,  # {"lat": 60.39, "lon": 5.32, "place": "Bergen"}
    "feeds": [],  # calendar feeds, see sample/config.json
    "spond": {"enabled": False},
    "kidplan": {"enabled": False},
    "refresh_minutes": 30,
    "ignore_titles": [],
    "allowed_emails": [],  # Google accounts that may sign in
    "calendar_account": None,  # the one account that connects Google Calendar
    "google_calendars": [],  # [{"id": "x@gmail.com", "name": "mor", "label": "Mors kalender", "routine": "regex", "skip_titles": []}]
    "allow_replies": False,  # True lets family members answer KidPlan and Spond conversations from the page
    "school_calendars": [],  # [{"key": "skole", "name": "X skole", "url": "https://x.osloskolen.no/kalender/", "from": "2027-08-01"}]
    "planned_sources": [],  # names shown as "prepared, not connected"
}


def load() -> dict:
    raw = os.environ.get("TAVLE_CONFIG_JSON")
    source = "env TAVLE_CONFIG_JSON"
    if not raw:
        candidates = [
            os.environ.get("TAVLE_CONFIG"),
            "/data/config.json",
            str(ROOT / "config.json"),
            str(ROOT / "sample" / "config.json"),
        ]
        for path in candidates:
            if path and Path(path).is_file():
                raw = Path(path).read_text(encoding="utf-8")
                source = path
                break
    cfg = dict(DEFAULTS)
    if raw:
        cfg.update(json.loads(raw))
    cfg["_source"] = source
    cfg["_demo"] = source.endswith("sample/config.json")
    return cfg


def data_dir() -> Path:
    path = Path(os.environ.get("TAVLE_DATA", "/data" if Path("/data").is_dir() else ROOT / "data"))
    path.mkdir(parents=True, exist_ok=True)
    return path
