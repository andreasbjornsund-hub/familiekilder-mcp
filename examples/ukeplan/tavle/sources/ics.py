"""Calendar feeds (ICS / webcal). Covers Google Calendar, iCloud, Outlook,
Spond's calendar sync and any club or school that publishes a calendar link."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import icalendar
import recurring_ical_events
import requests

from .. import classify, config

UA = "ukeplan/1.0 (private family dashboard)"


def _read(url: str, cfg: dict | None = None) -> bytes:
    if url == "demo":
        from . import demo

        return demo.ics([c['name'] for c in (cfg or {}).get('children', [])])
    if url.startswith("webcal://"):
        url = "https://" + url[len("webcal://") :]
    if url.startswith(("http://", "https://")):
        resp = requests.get(url, timeout=30, headers={"User-Agent": UA})
        resp.raise_for_status()
        return resp.content
    path = Path(url)
    if not path.is_absolute():
        path = config.ROOT / path
    return path.read_bytes()


def fetch(feed: dict, cfg: dict, days_ahead: int = 180) -> list[dict]:
    tz = ZoneInfo(cfg["timezone"])
    cal = icalendar.Calendar.from_ical(_read(feed["url"], cfg))
    today = datetime.now(tz).date()
    window_start = today - timedelta(days=14)
    window_end = today + timedelta(days=days_ahead)
    ignore = [s.lower() for s in cfg.get("ignore_titles", []) + feed.get("ignore_titles", [])]
    # the library stamps every occurrence, so look at the original events instead
    series = {str(e.get("UID", "")) for e in cal.walk("VEVENT") if e.get("RRULE")}
    items = []
    for ev in recurring_ical_events.of(cal).between(window_start, window_end):
        title = str(ev.get("SUMMARY", "")).strip()
        if not title or any(s in title.lower() for s in ignore):
            continue
        start = ev["DTSTART"].dt
        end = ev["DTEND"].dt if ev.get("DTEND") else None
        all_day = isinstance(start, date) and not isinstance(start, datetime)
        if all_day:
            # ICS end dates are exclusive; store the last day instead.
            last = (end - timedelta(days=1)) if end else start
            start_s = start.isoformat()
            end_s = last.isoformat() if last > start else None
        else:
            if start.tzinfo is None:
                start = start.replace(tzinfo=tz)
            start_s = start.astimezone(tz).isoformat(timespec="minutes")
            end_s = None
            if isinstance(end, datetime):
                if end.tzinfo is None:
                    end = end.replace(tzinfo=tz)
                end_s = end.astimezone(tz).isoformat(timespec="minutes")
        recurring = str(ev.get("UID", "")) in series
        status = str(ev.get("STATUS", "")).upper()
        item = {
            "id": f"{ev.get('UID', title)}@{start_s}",
            "title": title,
            "start": start_s,
            "end": end_s,
            "all_day": all_day,
            "location": str(ev.get("LOCATION", "")).strip() or None,
            "note": (str(ev.get("DESCRIPTION", "")).strip() or None),
            "url": str(ev.get("URL", "")).strip() or None,
            "recurring": recurring,
            "cancelled": status == "CANCELLED",
        }
        if item["note"]:
            item["note"] = item["note"][:600]
        items.append(classify.finish(item, cfg, feed.get("child"), feed.get("kind")))
    return items
